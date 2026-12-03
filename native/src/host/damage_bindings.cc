// native/src/host/damage_bindings.cc -- see damage_bindings.h.
//
// The damage family, moved out of host_bindings.cc unchanged (C runtime
// phase 2 hygiene, Task 3 slice 3.2): native damage's helpers, THE FAST
// DAMAGE ENTRIES and THE DAMAGE ENTRY, and the entries' three
// registrations (install, called at their old place inside the combat
// mirror scope). Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as
// host_bindings.cc is not.
#include "damage_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <exception>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include "app_rows.h"              // dmg_fast_handle
#include "collision_stops.h"       // collision_stops::apply_hit_native
#include "combat_effect_queue.h"
#include "combat_write_apply.h"
#include "cxx_errors.h"            // THE GUARD: every raw entry registered through it
#include "debris_chunks.h"         // debris_chunks::is_chunk
#include "host_bindings_shared.h"  // main_first
#include "native_base.h"
#include "torpedoes_native.h"      // torpedoes::is_torpedo
#include "dauntless/combat/damage.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

// ── Native damage (spec 2026-11-02-native-damage-design.md §4.2) ─────────
// damage.h computes a hit or a condition write on the mirror; these turn
// its result into Python's: the entries appended to the effect queue under
// THE FROZEN ENTRY CONTRACT (combat_effect_queue.h, effect_queue.py), their
// operands resolved by the session's applier context (combat_write_apply.h).
// No write is applied: the rows own every value it writes (Stage 3d).

namespace {

// The combat library's damage kinds and codes are the queue's.
static_assert(dauntless::combat::kWatchCondition ==
                  static_cast<int>(dauntless::host::CondWatch::CONDITION) &&
              dauntless::combat::kWatchCombined ==
                  static_cast<int>(dauntless::host::CondWatch::COMBINED));
static_assert(
    dauntless::combat::kSubsysDestroyed ==
        static_cast<int>(dauntless::host::SubsysEvent::DESTROYED) &&
    dauntless::combat::kSubsysDisabled ==
        static_cast<int>(dauntless::host::SubsysEvent::DISABLED) &&
    dauntless::combat::kSubsysOperational ==
        static_cast<int>(dauntless::host::SubsysEvent::OPERATIONAL));
static_assert(
    dauntless::combat::kTransitionNone ==
        static_cast<int>(dauntless::host::HitTransition::NONE) &&
    dauntless::combat::kTransitionDisabled ==
        static_cast<int>(dauntless::host::HitTransition::DISABLED) &&
    dauntless::combat::kTransitionDestroyed ==
        static_cast<int>(dauntless::host::HitTransition::DESTROYED));

dauntless::host::EffectKind damage_effect_kind(dauntless::combat::DamageKind k) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    switch (k) {
        case cb::DamageKind::COND_WATCH: return hq::EffectKind::COND_WATCH;
        case cb::DamageKind::SUBSYS_EVENT: return hq::EffectKind::SUBSYS_EVENT;
        case cb::DamageKind::REPAIR_ADD: return hq::EffectKind::REPAIR_ADD;
        case cb::DamageKind::ZERO_CROSS: return hq::EffectKind::ZERO_CROSS;
        case cb::DamageKind::HIT_PRESENT: return hq::EffectKind::HIT_PRESENT;
        case cb::DamageKind::WEAPON_HIT: return hq::EffectKind::WEAPON_HIT;
        case cb::DamageKind::kCount: break;
    }
    throw std::logic_error("combat damage: unknown entry kind");
}

}  // namespace

// A native damage call's entries into the effect queue, in order. Each R
// operand is held as the object its handle names now (K1Held: the entry
// holds its subject from emission, as the Python reference's does, so a
// row freed before the boundary loses nothing); every H operand is the
// call's `held` object (damage.h, Held: the hit's source, the write's
// killer), or -1 for None; a Target operand is `target`, the row-less
// hit's target object (damage.h apply_hit_rowless).
void damage_append_entries(const std::vector<dauntless::combat::DamageEntry>& entries,
                           PyObject* held, PyObject* target) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    // Each entry is built in place (append_native_entry): the operands a
    // NativeOperand span would carry, typed as append_native_span types
    // them, without building a std::variant per operand (at -O0 that was
    // half of a native condition write). The references taken for one
    // entry are released if it cannot be completed; the queue owns them
    // once it is appended.
    hq::WriteApplier& applier = hq::write_applier();
    hq::EffectEntry out;
    for (const cb::DamageEntry& e : entries) {
        PyObject* owned[cb::DamageEntry::kMaxOperands];
        int n_owned = 0;
        struct Release {
            PyObject** refs;
            int& n;
            ~Release() {
                for (int i = 0; i < n; ++i) Py_DECREF(refs[i]);
            }
        } release{owned, n_owned};
        out.kind = damage_effect_kind(e.kind);
        out.count = e.count;
        for (int i = 0; i < e.count; ++i) {
            const cb::DamageOperand& o = e.ops[i];
            hq::EffectOperand& x = out.ops[i];
            switch (o.type) {
                case cb::DamageOperand::Type::Handle: {
                    // K1Held(h, false): the object the handle names now,
                    // else the handle (skipped at delivery if gone).
                    x.type = hq::EffectOperand::Type::Handle;
                    x.handle = o.handle;
                    if (o.handle == -1 || !applier.has_context()) break;
                    PyObject* obj = applier.live(o.handle);
                    if (obj == nullptr) throw py::error_already_set();
                    if (obj == Py_None) {
                        Py_DECREF(obj);
                        break;
                    }
                    owned[n_owned++] = obj;
                    x.type = hq::EffectOperand::Type::Object;
                    x.object = obj;
                    break;
                }
                case cb::DamageOperand::Type::Held:
                    if (held == nullptr || held == Py_None) {
                        x.type = hq::EffectOperand::Type::Handle;
                        x.handle = -1;
                    } else {
                        owned[n_owned++] = Py_NewRef(held);
                        x.type = hq::EffectOperand::Type::Object;
                        x.object = held;
                    }
                    break;
                case cb::DamageOperand::Type::Target:
                    if (target == nullptr)
                        throw std::logic_error(
                            "combat damage: a Target operand with no target");
                    owned[n_owned++] = Py_NewRef(target);
                    x.type = hq::EffectOperand::Type::Object;
                    x.object = target;
                    break;
                case cb::DamageOperand::Type::Number:
                    x.type = hq::EffectOperand::Type::Number;
                    x.number = o.number;
                    break;
                case cb::DamageOperand::Type::Int:
                    x.type = hq::EffectOperand::Type::Int;
                    x.integer = o.integer;
                    break;
                case cb::DamageOperand::Type::Bool:
                    x.type = hq::EffectOperand::Type::Bool;
                    x.boolean = o.boolean;
                    break;
            }
        }
        hq::effect_queue().append_native_entry(out);
        n_owned = 0;   // the queue owns every reference now
    }
}

DamageOutPool& damage_out_pool() {
    static DamageOutPool p;
    return p;
}

// The reason a non-kernel damage call fell back, as native_combat counts
// it: an interned str (a new reference), or True for done.
PyObject* dmg_answer(DmgRun r) {
    static PyObject* unrep = PyUnicode_InternFromString("unrepresentable");
    static PyObject* no_row = PyUnicode_InternFromString("no_row");
    if (r == DmgRun::Done) return Py_NewRef(Py_True);
    return Py_NewRef(r == DmgRun::NoRow ? no_row : unrep);
}

namespace {

// A target with no row (of its kind): native_combat counts it as a
// refusal and the call does nothing (native App layer Stage 3e Task 6; our
// design). Only a test's forget_rows or an unregistered fake makes one. A
// None target is not row-less: it answers unrepresentable (the caller's
// Python body runs, and raises as the reference does).
PyObject* dmg_reason_no_row() {
    static PyObject* s = PyUnicode_InternFromString("no_row");
    return Py_NewRef(s);
}

PyObject* dmg_reason_unrepresentable() {
    return dmg_answer(DmgRun::Unrepresentable);
}

}  // namespace

// A kernel's damage entries (K2's pulse, K3's hit: native damage Task 4):
// every H operand is the object handle `held` names now, resolved through
// the session's applier (the firing ship, the torpedo's source ship; -1
// None), as K1Held resolves a launch's.
void damage_append_held(const std::vector<dauntless::combat::DamageEntry>& entries,
                        std::int64_t held) {
    namespace hq = dauntless::host;
    if (held == -1) {
        damage_append_entries(entries, nullptr);
        return;
    }
    PyObject* o = hq::write_applier().live(held);
    if (o == nullptr) throw py::error_already_set();
    struct Drop {
        PyObject* o;
        ~Drop() { Py_DECREF(o); }
    } drop{o};
    damage_append_entries(entries, o);
}

// A kernel's damage context (k2_beams.h K2PulseCtx: THE DAMAGE PULSE; K3's
// THE HITS), from the driver's dict: "ok", "player", "god_mode",
// "double_damage", "npc_shields_off", "intensity" (3 floats),
// "default_radius", "pp_low", "hit_weapon", "weapon_hit_type",
// "has_instances". No target list and no hand-back list: the kernels ask
// the mirror whether a target is representable (damage.h
// dmg_target_representable), and a patched method is not obeyed (spec
// Part A).
dauntless::combat::K2PulseCtx k2_pulse_ctx(const py::dict& d) {
    dauntless::combat::K2PulseCtx p;
    p.ok = d["ok"].cast<bool>();
    p.dc.player = d["player"].cast<std::int64_t>();
    p.dc.god_mode = d["god_mode"].cast<bool>();
    p.dc.double_damage = d["double_damage"].cast<bool>();
    p.dc.npc_shields_off = d["npc_shields_off"].cast<bool>();
    p.intensity = d["intensity"].cast<std::array<double, 3>>();
    p.default_radius = d["default_radius"].cast<double>();
    p.pp_low = d["pp_low"].cast<std::int64_t>();
    p.hit_weapon = d["hit_weapon"].cast<std::int64_t>();
    p.weapon_hit_type = d["weapon_hit_type"].cast<std::int64_t>();
    p.has_instances = d["has_instances"].cast<bool>();
    return p;
}


// An optional point argument: None, or three floats.
void damage_point(const py::object& o, bool& has, dauntless::combat::Vec3& v) {
    has = !o.is_none();
    if (has) {
        const auto a = o.cast<std::array<double, 3>>();
        v = {a[0], a[1], a[2]};
    }
}


// ── THE FAST DAMAGE ENTRIES (native damage perf fix) ─────────────────────
// native_combat.set_condition / damage_system / set_max_condition's whole
// common case in one raw METH_FASTCALL call (pybind11's dispatch, at -O0,
// cost more than the native condition write itself): the handles,
// float(value), the applier context and the native chain. No patch of any
// kind is looked for, module, class or instance (spec Part A, phase 6 A3;
// Stage 3d spec §4.3 deleted the instance-patch check: the Appc contract).
// Answers True (done natively), a refusal's reason, counted by
// native_combat (Stage 3d spec §4.4; our design): "no_row" (an object the
// mirror cannot name: since Stage 3e Task 6 a refusal,
// native_combat.damage_refusals, nothing runs), "unrepresentable" (a value
// float() refuses: damage_python_calls; the caller raises float()'s error)
// -- nothing changed -- or None: the reused context already in use by an
// enclosing call, which the Python wrapper retries with a fresh context (a
// second None, for a fresh context no call installed, is the wrapper's
// RuntimeError: T20 slice 20-Xb X-8). (DamageSystem also answers False: not
// a ShipSubsystem, the C body's own branch.)
//
// THE REUSED CONTEXT. `ctx` is native_combat's one damage applier context
// (_dmg_context: a _K1Walk's pins and the registry, the resolver of the
// entries' operands; combat_write_apply.h), installed for
// the call and the caller's restored after, as _dmg_call does; its pins
// are emptied after every call, so it holds nothing alive between calls
// and every call resolves its handles afresh, as a fresh walk would.

namespace {

// _dmg_handle(o, kind): app_rows.h.
using dauntless::host::dmg_fast_handle;

// An H operand's handle: 1 with `*h` (-1 None, the row handle `o` carries, -2
// unnamed: no row). Always decided here since the handle lives in the
// native base (native_base.h).
int dmg_fast_held(PyObject* o, std::int64_t* h) {
    if (o == Py_None) {
        *h = -1;
        return 1;
    }
    const std::int64_t v = dauntless::host::native_base::handle_of(o);
    *h = v >= 0 ? v : dauntless::combat::kRefUnrepresentable;
    return 1;
}

// float(value) as set_condition's `float(value)`: 1 with `*v`; 0 it
// refused (TypeError / ValueError / OverflowError: the caller hands back,
// the reference raises it); -1 another error, set (it propagates).
int dmg_fast_float(PyObject* value, double* v) {
    if (PyFloat_CheckExact(value)) {
        *v = PyFloat_AS_DOUBLE(value);
        return 1;
    }
    PyObject* f = PyNumber_Float(value);
    if (f == nullptr) {
        if (PyErr_ExceptionMatches(PyExc_TypeError) ||
            PyErr_ExceptionMatches(PyExc_ValueError) ||
            PyErr_ExceptionMatches(PyExc_OverflowError)) {
            PyErr_Clear();
            return 0;
        }
        return -1;
    }
    *v = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 1;
}

}  // namespace

bool dmg_fast_ctx_ok(PyObject* ctx) {
    return PyTuple_CheckExact(ctx) && PyTuple_GET_SIZE(ctx) == 2 &&
           PyDict_CheckExact(PyTuple_GET_ITEM(ctx, 0)) &&
           dauntless::host::write_applier().context() != ctx;
}

namespace {

// THE MAIN-THREAD RULE for the three entries below (CPA-53; the hygiene
// phase's slice 1.2): main_first (host_bindings_shared.h), the first
// statement, before the arity check and any conversion. native_combat's
// callers defer an off-main call before they reach the binding (OFF THE
// MAIN THREAD), so only a direct off-main call is refused.
// combat_dmg_set_condition(sub, value, killer, ship, ctx):
// native_combat.set_condition(sub, value, killer, ship).
PyObject* combat_dmg_set_condition(PyObject*, PyObject* const* args,
                                   Py_ssize_t nargs) {
    if (!main_first("combat_dmg_set_condition")) return nullptr;
    namespace cb = dauntless::combat;
    if (nargs != 5) {
        PyErr_Format(PyExc_SystemError,
                     "combat_dmg_set_condition() takes 5 arguments (%zd "
                     "given)",
                     nargs);
        return nullptr;
    }
    PyObject *sub = args[0], *value = args[1], *killer = args[2],
             *ship = args[3], *ctx = args[4];
    if (!dmg_fast_ctx_ok(ctx)) Py_RETURN_NONE;
    std::int64_t sub_h = -1, ship_h = -1, killer_h = -1;
    const int sh = dmg_fast_handle(sub, cb::Kind::Subsystem, &sub_h);
    const int oh = dmg_fast_handle(ship, cb::Kind::Object, &ship_h);
    const int kh = dmg_fast_held(killer, &killer_h);
    if (sh < 0 || oh < 0 || kh < 0) Py_RETURN_NONE;
    double v = 0.0;
    const int f = dmg_fast_float(value, &v);
    if (f < 0) return nullptr;
    if (f == 0) return dmg_reason_unrepresentable();
    if (sh == 0 || oh == 0) return dmg_reason_no_row();
    if (sub_h == -1) return dmg_reason_unrepresentable();
    return dmg_fast_run(ctx, [&] {
        return damage_run_why(
            [&](cb::DamageOut& out) {
                cb::set_condition(cb::mirror(), sub_h, v, killer_h, ship_h,
                                  out);
            },
            killer);
    });
}

PyMethodDef g_dmg_set_condition_def = {
    "combat_dmg_set_condition",
    cxx_errors::meth<&combat_dmg_set_condition>(),
    METH_FASTCALL,
    "combat_dmg_set_condition(sub, value, killer, ship, ctx): "
    "native_combat.set_condition's common case in one call (THE FAST "
    "DAMAGE ENTRIES). True done, a reason str: hand back, None: decide "
    "in Python."};

// combat_dmg_damage_system(ship, sub, amount, source, ctx, ship_subsystem):
// native_combat.damage_system(ship, sub, amount, source).
PyObject* combat_dmg_damage_system(PyObject*, PyObject* const* args,
                                   Py_ssize_t nargs) {
    if (!main_first("combat_dmg_damage_system")) return nullptr;
    namespace cb = dauntless::combat;
    if (nargs != 6) {
        PyErr_Format(PyExc_SystemError,
                     "combat_dmg_damage_system() takes 6 arguments (%zd "
                     "given)",
                     nargs);
        return nullptr;
    }
    PyObject *ship = args[0], *sub = args[1], *amount = args[2],
             *source = args[3], *ctx = args[4], *ship_subsystem = args[5];
    if (!dmg_fast_ctx_ok(ctx) || !PyFloat_CheckExact(amount) ||
        !PyType_Check(ship_subsystem))
        Py_RETURN_NONE;
    // isinstance(sub, ShipSubsystem): an object of another class (an SDK
    // call can pass anything) is not the chain's: False, uncounted (C runtime
    // phase 2 Task 12 deleted the `class` reason), and DamageableObject.
    // DamageSystem's C body writes it (death_native.h THE CONDITION WRITE,
    // its refusal branch). The
    // type's MRO answers the common case without calling Python.
    if (!PyObject_TypeCheck(sub,
                            reinterpret_cast<PyTypeObject*>(ship_subsystem))) {
        const int is_sub = PyObject_IsInstance(sub, ship_subsystem);
        if (is_sub < 0) return nullptr;
        if (is_sub == 0) Py_RETURN_FALSE;
    }
    std::int64_t ship_h = -1, sub_h = -1, source_h = -1;
    const int oh = dmg_fast_handle(ship, cb::Kind::Object, &ship_h);
    const int sh = dmg_fast_handle(sub, cb::Kind::Subsystem, &sub_h);
    const int kh = dmg_fast_held(source, &source_h);
    if (sh < 0 || oh < 0 || kh < 0) Py_RETURN_NONE;
    if (oh == 0 || sh == 0) return dmg_reason_no_row();
    if (ship_h == -1) return dmg_reason_unrepresentable();
    const double amt = PyFloat_AS_DOUBLE(amount);
    return dmg_fast_run(ctx, [&] {
        return damage_run_why(
            [&](cb::DamageOut& out) {
                cb::damage_system(cb::mirror(), ship_h, sub_h, amt,
                                  source_h, out);
            },
            source);
    });
}

PyMethodDef g_dmg_damage_system_def = {
    "combat_dmg_damage_system",
    cxx_errors::meth<&combat_dmg_damage_system>(),
    METH_FASTCALL,
    "combat_dmg_damage_system(ship, sub, amount, source, ctx, "
    "ship_subsystem): native_combat.damage_system's common case in one "
    "call (THE FAST DAMAGE ENTRIES). True done, a reason str: hand back, "
    "None: decide in Python."};

// combat_dmg_set_max_condition(sub, value, ctx):
// native_combat.set_max_condition(sub, value) -- ShipSubsystem.
// SetMaxCondition's body natively (Stage 3d spec §3.4).
PyObject* combat_dmg_set_max_condition(PyObject*, PyObject* const* args,
                                       Py_ssize_t nargs) {
    if (!main_first("combat_dmg_set_max_condition")) return nullptr;
    namespace cb = dauntless::combat;
    if (nargs != 3) {
        PyErr_Format(PyExc_SystemError,
                     "combat_dmg_set_max_condition() takes 3 arguments (%zd "
                     "given)",
                     nargs);
        return nullptr;
    }
    PyObject *sub = args[0], *value = args[1], *ctx = args[2];
    if (!dmg_fast_ctx_ok(ctx)) Py_RETURN_NONE;
    std::int64_t sub_h = -1;
    const int sh = dmg_fast_handle(sub, cb::Kind::Subsystem, &sub_h);
    if (sh < 0) Py_RETURN_NONE;
    double v = 0.0;
    const int f = dmg_fast_float(value, &v);
    if (f < 0) return nullptr;
    if (f == 0) return dmg_reason_unrepresentable();
    if (sh == 0) return dmg_reason_no_row();
    if (sub_h == -1) return dmg_reason_unrepresentable();
    return dmg_fast_run(ctx, [&] {
        return damage_run_why(
            [&](cb::DamageOut& out) {
                cb::set_max_condition(cb::mirror(), sub_h, v, out);
            },
            nullptr);
    });
}

PyMethodDef g_dmg_set_max_condition_def = {
    "combat_dmg_set_max_condition",
    cxx_errors::meth<&combat_dmg_set_max_condition>(),
    METH_FASTCALL,
    "combat_dmg_set_max_condition(sub, value, ctx): "
    "native_combat.set_max_condition in one call (THE FAST DAMAGE "
    "ENTRIES). True done, a reason str: hand back, None: decide in "
    "Python."};

}  // namespace

// THE DAMAGE ENTRY (combat.apply_hit's whole hit; C runtime phase 2 Task 12:
// the deleted combat._apply_hit has no Python body left). The ROW-LESS
// TYPES first: a debris chunk or a torpedo never has an Object row, so its
// hit is damage.h apply_hit_rowless (the report alone, its target the
// object). Otherwise the target's Object row: none is a row-less target
// (NoRow: nothing runs, native_combat counts it); None raises the
// AttributeError the deleted body raised; a row the mirror cannot name
// whole (dmg_target_representable) and a fallback inside damage.h raise a
// RuntimeError naming why. `in.ship` is set here; `source` is the Held
// operand, `target` the object.
DmgRun hit_entry(dauntless::combat::HitInput in,
                 const dauntless::combat::DamageContext& dc, PyObject* target,
                 PyObject* source) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    const bool rowless = hq::debris_chunks::is_chunk(target) ||
                         hq::torpedoes::is_torpedo(target);
    if (!rowless) {
        std::int64_t h = -1;
        if (dmg_fast_handle(target, cb::Kind::Object, &h) == 0)
            return DmgRun::NoRow;
        if (h == -1) {
            PyErr_SetString(PyExc_AttributeError,
                            "'NoneType' object has no attribute 'GetHull'");
            throw py::error_already_set();
        }
        in.ship = h;
        // A shield generator the mirror cannot name (and nothing else):
        // the generator is asked as the deleted body asked it, through
        // combat.shields_block (Python, the HUD's too); one that would not
        // absorb leaves a hit without shields, which the chain answers; one
        // that would has no native face to drain, and raises.
        if (!cb::dmg_target_representable(cb::mirror(), h) &&
            cb::dmg_target_unnamed_shields_only(cb::mirror(), h)) {
            py::object block =
                py::module_::import("engine.appc.combat").attr("shields_block")(
                    py::handle(target));
            const int absorbs = PyObject_IsTrue(block.ptr());
            if (absorbs < 0) throw py::error_already_set();
            if (absorbs)
                throw std::runtime_error(
                    "combat.apply_hit: a shield generator the mirror cannot "
                    "name would absorb the hit");
            in.bypass_shields = true;
        } else if (!cb::dmg_target_representable(cb::mirror(), h))
            throw std::runtime_error(
                "combat.apply_hit: the target's hull, shields or mounted "
                "subsystems are not all live rows "
                "(dmg_target_representable)");
    }
    std::string why;
    const DmgRun r = damage_run_why(
        [&](cb::DamageOut& out) {
            if (rowless)
                cb::apply_hit_rowless(cb::mirror(), in, dc, out);
            else
                cb::apply_hit(cb::mirror(), in, dc, out);
        },
        source, rowless ? target : nullptr, &why);
    if (r != DmgRun::Done)
        throw std::runtime_error(
            "combat.apply_hit: the native hit cannot answer it (" + why + ")");
    return r;
}

// The damage entry for a C caller (collision_stops.h: the collision walk's
// damage entries, Stage 11+12 Task C4), under the applier context `ctx`
// (dmg_fast_run: installed, the previous one restored and the pins emptied
// after). True or "no_row"; nullptr with an error set.
PyObject* dauntless::host::collision_stops::apply_hit_native(
    const dauntless::combat::HitInput& in,
    const dauntless::combat::DamageContext& dc, PyObject* target,
    PyObject* source, PyObject* ctx) {
    return dmg_fast_run(ctx, [&] { return hit_entry(in, dc, target, source); });
}

namespace damage_bindings {

void install(py::module_& m) {
        m.add_object("combat_dmg_set_condition",
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         &g_dmg_set_condition_def, nullptr,
                         m.attr("__name__").ptr())));
        m.add_object("combat_dmg_damage_system",
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         &g_dmg_damage_system_def, nullptr,
                         m.attr("__name__").ptr())));
        m.add_object("combat_dmg_set_max_condition",
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         &g_dmg_set_max_condition_def, nullptr,
                         m.attr("__name__").ptr())));
}

}  // namespace damage_bindings
