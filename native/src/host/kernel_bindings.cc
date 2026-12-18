// native/src/host/kernel_bindings.cc
//
// THE KERNEL BINDINGS (C runtime phase 2 hygiene, Task 3 slice 3.1): moved
// out of host_bindings.cc unchanged --
//   * their helpers: combat_k2_scan_rows's and combat_step_scan's bodies,
//     K2's post-walk delivery guard and last hits, THE K1 LAUNCH MODULES,
//     the K1, K0 and subsystem-stage queue appends and the K0 session's
//     begin;
//   * K1's step (k1_step.h; combat_k1_next and the C K1 session);
//   * THE KERNEL BINDINGS' BODIES (namespace dauntless::host::kbind,
//     declared in kernel_drivers.h), the step scan's and K3's included.
// Their m.defs are in the combat mirror scope's per-system files (slice 3.12).
// What other files call is declared in kernel_bindings.h; the renderer
// feeds the bodies write are the renderer host's (render_host_state.h).
//
// Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not (the
// drivers that call kbind, kernel_drivers.cc, are).
#include "kernel_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <iterator>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

#include "combat_effect_queue.h"   // effect_queue, EffectKind, NativeOperand
#include "combat_write_apply.h"    // write_applier (K1Held)
#include "compute_release.h"       // released_compute (THE COMPUTE RELEASE)
#include "damage_bindings.h"       // k2_pulse_ctx, damage_append_held
#include "frames_rows.h"
#include "gil_guard.h"             // DAUNTLESS_REQUIRE_GIL
#include "instance_dict.h"         // k0_dict_of
#include "k1_step.h"               // K1Step, k1_step, k1_no_fire_names
#include "k2_present.h"
#include "kernel_drivers.h"        // namespace kbind's declarations
#include "method_getters.h"
#include "native_base.h"           // native_base::handle_of
#include "objects_native.h"
#include "pyhelp.h"                // pyhelp::Ref, K0_INLINE
#include "render_host_state.h"     // the beam, torpedo and dynamic-light feeds
#include "set_index_bindings.h"    // si, roster, cset
#include "store_offmain.h"         // store_offmain::require_main
#include "vfx_bindings.h"          // vfx::explosion_light_descriptors
#include "dauntless/combat/beam_feed.h"
#include "dauntless/combat/k0_charging.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/k3_projectiles.h"
#include "dauntless/combat/k4_eligibility.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/step_scan.h"
#include "dauntless/combat/subsystem_step.h"
#include "dauntless/combat/torpedo_feed.h"
#include "dauntless/combat/tractor_force.h"

namespace py = pybind11;

// ── combat_k2_scan_rows ──────────────────────────────────────────────────────
// The K2 driver's per-ship read before begin (native_combat._k2_ship_handles),
// a C loop: it runs every tick over every ship. It reads each ship's row
// handle from its native base (native_base.h; C runtime phase 2 Task 5: it
// was the instance dict's "_nslot"). Returns each ship's handle when that
// is an Object handle (`(h >> kind_shift) == obj_kind`), else -1 (no row:
// the kernel refuses that ship, k2_beams.h). Nothing else is read: what the
// mirror cannot represent is the kernel's refusal, and a class override is
// not honoured (the Appc contract; Stage 3b deleted the "unclean" list and
// the k2_stock class flag, which nothing acted on).
PyObject* k2_scan_rows(PyObject* ships, PyObject* obj_kind,
                       PyObject* kind_shift) {
    PyObject* seq = PySequence_Fast(ships, "ships must be iterable");
    if (seq == nullptr) return nullptr;
    const long shift = PyLong_AsLong(kind_shift);
    if (shift == -1 && PyErr_Occurred()) {
        Py_DECREF(seq);
        return nullptr;
    }
    if (shift < 0 || shift > 63) {
        PyErr_SetString(PyExc_ValueError,
                        "combat_k2_scan_rows: kind_shift must be 0..63");
        Py_DECREF(seq);
        return nullptr;
    }
    const long long want = PyLong_AsLongLong(obj_kind);
    if (want == -1 && PyErr_Occurred()) {
        Py_DECREF(seq);
        return nullptr;
    }
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    PyObject* const* items = PySequence_Fast_ITEMS(seq);
    PyObject* handles = PyList_New(n);
    PyObject* none_ref = PyLong_FromLong(-1);
    bool failed = handles == nullptr || none_ref == nullptr;
    for (Py_ssize_t i = 0; i < n && !failed; ++i) {
        const std::int64_t h = dauntless::host::native_base::handle_of(items[i]);
        PyObject* v = nullptr;
        if (h >= 0 && (h >> shift) == want) {
            v = PyLong_FromLongLong(h);
            if (v == nullptr) {
                failed = true;
                break;
            }
        } else {
            v = Py_NewRef(none_ref);
        }
        PyList_SET_ITEM(handles, i, v);
    }
    Py_XDECREF(none_ref);
    Py_DECREF(seq);
    if (failed) {
        Py_XDECREF(handles);
        return nullptr;
    }
    return handles;
}

namespace {

// ── combat_step_scan ─────────────────────────────────────────────────────────
// The per-step scan K4 and K3 share (step_scan.h; spec 2026-11-01 §4.1),
// over the tick's Ships roster read (native App layer Stage 11+12 Task B2):
// no Python list. cb::gather_roster fills cb::step_scan().ships / .index
// from the held roster's handles, in roster order, each member's roster
// index (a member with no Object handle is left out: no_row, counted);
// cb::check_rows then checks the rows (and leaves out what it cannot
// represent). Returns ([set handle, ...], [ScanWhy name counted for the
// first time, ...]). RuntimeError when no roster is held (the driver,
// native_combat.step_scan, reads one first).
PyObject* step_scan_ships(long long obj_kind, int kind_shift) {
    namespace cb = dauntless::combat;
    cb::StepScan& s = cb::step_scan();
    if (!s.roster_held) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat_step_scan: no tick roster held "
                        "(native_combat.tick_ships reads it)");
        return nullptr;
    }
    s.begin();
    cb::gather_roster(s, obj_kind, kind_shift);
    cb::check_rows(cb::mirror(), s);
    PyObject* sets = PyList_New(static_cast<Py_ssize_t>(s.sets.size()));
    if (sets == nullptr) return nullptr;
    for (size_t i = 0; i < s.sets.size(); ++i) {
        PyObject* v = PyLong_FromLongLong(s.sets[i]);
        if (v == nullptr) {
            Py_DECREF(sets);
            return nullptr;
        }
        PyList_SET_ITEM(sets, static_cast<Py_ssize_t>(i), v);
    }
    PyObject* fresh = PyList_New(0);
    if (fresh == nullptr) {
        Py_DECREF(sets);
        return nullptr;
    }
    for (size_t i = 0; i < static_cast<size_t>(cb::ScanWhy::kCount); ++i) {
        if (!(s.fresh & (std::uint32_t{1} << i))) continue;
        PyObject* name =
            PyUnicode_FromString(cb::scan_why_name(static_cast<cb::ScanWhy>(i)));
        if (name == nullptr || PyList_Append(fresh, name) < 0) {
            Py_XDECREF(name);
            Py_DECREF(fresh);
            Py_DECREF(sets);
            return nullptr;
        }
        Py_DECREF(name);
    }
    s.fresh = 0;
    PyObject* result = PyTuple_Pack(2, sets, fresh);
    Py_DECREF(sets);
    Py_DECREF(fresh);
    return result;
}

// ── K2's post-walk delivery ──────────────────────────────────────────────
// True while combat_k2_next appends a record's queue entries: resolving
// their operands (combat_write_apply.h, WriteApplier::live) may run Python
// (a registry that is not an exact WeakValueDictionary is asked through
// `.get`), which must not reach combat_k2_next / _end / _abandon / _drain,
// which would step, free or drain the session under the append -- each
// throws instead (K0's delivery guard, k0_charging.h THE DELIVERY). Until
// Stage 3d this covered the damage pulses' write apply; the rows own those
// values now (spec 2026-11-14 §4.1), and the entry append is the delivery
// left.
bool& k2_delivering() {
    static bool delivering = false;
    return delivering;
}

}  // namespace

// The (bank, target, bubble entry, trace tier) of each damage pulse the last
// combat_k2_next record carried (k2_beams.h THE DAMAGE PULSE;
// combat_k2_last_hits).
std::vector<K2LastHit>& k2_last_hits() {
    static std::vector<K2LastHit> hits;
    return hits;
}

namespace {

void k2_not_delivering(const char* call) {
    if (k2_delivering())
        throw std::runtime_error(
            std::string("combat K2: ") + call +
            " while a record's entries are being delivered (re-entered from "
            "the Python their resolution runs)");
}

// ── K2's presentation at the drain: k2_present.h (Stage 9+10 Task E1) ────
// Every drained rest is presented natively there (the shield splash, or the
// hull flash and sparks); combat_k2_counts reads its counts.

// Marks the delivery for its scope (cleared on a throw too).
struct K2Delivering {
    K2Delivering() { k2_delivering() = true; }
    ~K2Delivering() { k2_delivering() = false; }
    K2Delivering(const K2Delivering&) = delete;
    K2Delivering& operator=(const K2Delivering&) = delete;
};

// The module each row's launch resolved to (launch deferral, M1): an OWNED
// reference per row handle -- an Ammo row's (native_combat.push_ammo_launch,
// beside its cached state) or a pulse cannon's (launch_cache.h push_pulse, beside
// its P6 params, Task 3) -- set by kernel_drivers.h set_launch_module (the
// launch cache's pushes), so a kernel
// SPAWN carries the module resolved at fire time, as Python's own SPAWN
// does. Released when its row is unregistered (combat_unregister), by
// combat_clear and by a None set.
std::unordered_map<std::int64_t, PyObject*>& k1_launch_modules() {
    DAUNTLESS_REQUIRE_GIL("k1_launch_modules");
    static auto* m = new std::unordered_map<std::int64_t, PyObject*>();
    return *m;  // never destroyed: it may own references at exit
}

}  // namespace

void k1_launch_modules_clear(bool keep_properties) {
    std::unordered_map<std::int64_t, PyObject*> old;
    old.swap(k1_launch_modules());
    std::vector<PyObject*> drop;
    for (auto& [h, o] : old) {
        if (keep_properties &&
            dauntless::combat::handle_is_kind(
                h, static_cast<std::int64_t>(dauntless::combat::Kind::Property))) {
            k1_launch_modules()[h] = o;  // the template's, kept with its record
            continue;
        }
        drop.push_back(o);
    }
    for (PyObject* o : drop) Py_DECREF(o);  // the map consistent first
}

// Drop row `h`'s module, if it has one (the map is consistent before the
// reference goes: a module's finaliser may re-enter).
void k1_launch_module_release(std::int64_t h) {
    auto& t = k1_launch_modules();
    const auto it = t.find(h);
    if (it == t.end()) return;
    PyObject* const old = it->second;
    t.erase(it);
    Py_DECREF(old);
}

namespace {

// The objects a launch's queue entries hold from fire time (final review
// 1): each operand the object its handle names now, when the session's
// applier can name it (WriteApplier::live), owned here until the queue
// takes it (release()), else dropped with this. So a row freed between the
// fire and the boundary loses neither the spawn nor its events, whose
// launcher writes already applied: the launcher, ship and set as the
// target and the shot's target always were (Review Focus 5).
class K1Held {
public:
    K1Held() { DAUNTLESS_REQUIRE_GIL("K1Held"); }
    K1Held(const K1Held&) = delete;
    K1Held& operator=(const K1Held&) = delete;
    ~K1Held() {
        if (owned_.empty()) return;
        DAUNTLESS_REQUIRE_GIL("~K1Held");
        for (PyObject* o : owned_) Py_DECREF(o);
    }

    // `h` (-1 kept). A handle naming no live object: -1 (None) for a
    // target (`none_ok`: the torpedo's target is None, not a skipped
    // spawn), else the handle (skipped at delivery if gone).
    dauntless::host::NativeOperand operator()(std::int64_t h, bool none_ok) {
        namespace hq = dauntless::host;
        hq::WriteApplier& applier = hq::write_applier();
        if (h == -1 || !applier.has_context()) return h;
        PyObject* o = applier.live(h);
        if (o == nullptr) throw py::error_already_set();
        if (o == Py_None) {
            Py_DECREF(o);
            return none_ok ? std::int64_t{-1} : h;
        }
        owned_.push_back(o);
        return hq::OwnedObject{o};
    }

    // The queue took every reference handed out.
    void release() { owned_.clear(); }

private:
    std::vector<PyObject*> owned_;
};

// A SPAWN's operands (combat_effect_queue.h; effect_queue._spawn): the
// record in order, flags and the kind as numbers (a handle is an int), the
// launcher, ship, set, target and the shot's target held (K1Held).
void k1_append_spawn(const dauntless::combat::K1Entry& e) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    const cb::K1Spawn& s = *e.spawn;
    // The module the launch resolved to (k1_launch_modules): an ammo
    // type's, or a cannon's own (K1Spawn::ammo names the row), set with the
    // cached state the kernel launched on, so always present.
    const auto mi = k1_launch_modules().find(s.ammo);
    if (mi == k1_launch_modules().end())
        throw std::logic_error(
            "combat K1: a SPAWN's row has no module (launch_push_ammo, "
            "launch_push_pulse)");
    PyObject* const module = mi->second;
    K1Held held;
    const hq::NativeOperand launcher = held(e.a, false);
    const hq::NativeOperand ship = held(s.ship, false);
    const hq::NativeOperand set = held(s.set, false);
    // The shot's target (a pulse's ET_WEAPON_FIRED pointer) too.
    const hq::NativeOperand target = held(s.target, true);
    const hq::NativeOperand fired_at = held(s.fired_at, true);
    const hq::NativeOperand ops[] = {
        launcher,
        static_cast<double>(static_cast<int32_t>(s.kind)),
        ship,
        set,
        hq::OwnedObject{Py_NewRef(module)},
        target,
        s.position[0], s.position[1], s.position[2],
        s.has_velocity ? 1.0 : 0.0,
        s.velocity[0], s.velocity[1], s.velocity[2],
        s.has_offset ? 1.0 : 0.0,
        s.offset[0], s.offset[1], s.offset[2],
        s.drf_override,
        s.damage_scale,
        fired_at,
    };
    static_assert(std::size(ops) <= hq::EffectEntry::kMaxOperands);
    hq::effect_queue().append_native_span(hq::EffectKind::SPAWN, ops);
    held.release();  // the queue owns the module and every held reference
}

// A K1 record's queue entries (k1_fire_control.h, THE EFFECT QUEUE) into
// the combat effect queue, in walk order: K1Effect names the kinds of the
// same names (the combat library does not link the host layer).
void k1_append_entries(std::span<const dauntless::combat::K1Entry> entries) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    for (const cb::K1Entry& e : entries) {
        switch (e.kind) {
            case cb::K1Effect::SPAWN:
                if (!e.spawn) throw std::logic_error("combat K1: SPAWN, no record");
                k1_append_spawn(e);
                break;
            case cb::K1Effect::AMMO_CONSUMED: {
                // A launch's event: held like its SPAWN (K1Held).
                K1Held held;
                hq::effect_queue().append_native(hq::EffectKind::AMMO_CONSUMED,
                                                 held(e.a, false));
                held.release();
                break;
            }
            case cb::K1Effect::FIRE_SOUND:
                hq::effect_queue().append_native(hq::EffectKind::FIRE_SOUND, e.a);
                break;
            case cb::K1Effect::LOOP_STOP:
                hq::effect_queue().append_native(hq::EffectKind::LOOP_STOP, e.a);
                break;
            case cb::K1Effect::WEAPON_FIRED: {
                // A launch's (or an edge's) event: held like a SPAWN.
                K1Held held;
                const hq::NativeOperand weapon = held(e.a, false);
                const hq::NativeOperand target = held(e.b, true);
                hq::effect_queue().append_native(hq::EffectKind::WEAPON_FIRED,
                                                 weapon, target);
                held.release();
                break;
            }
            case cb::K1Effect::WEAPON_FIRE_FAILED:
                hq::effect_queue().append_native(
                    hq::EffectKind::WEAPON_FIRE_FAILED, e.a);
                break;
            case cb::K1Effect::TRACTOR_STARTED:
                hq::effect_queue().append_native(
                    hq::EffectKind::TRACTOR_STARTED, e.a, e.b);
                break;
            case cb::K1Effect::TRACTOR_STOPPED:
                hq::effect_queue().append_native(
                    hq::EffectKind::TRACTOR_STOPPED, e.a, e.b);
                break;
            case cb::K1Effect::kCount:
                throw std::logic_error("combat K1: unknown queue entry");
        }
    }
}

// A K0 record's queue entries (k0_charging.h, THE EFFECT QUEUE) into the
// combat effect queue, in walk order: K0Effect names the kinds of the same
// names. A WATCH names the WEAPON (delivery fires its charge watcher).
void k0_append_entries(std::span<const dauntless::combat::K0Entry> entries) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    for (const cb::K0Entry& e : entries) {
        switch (e.kind) {
            case cb::K0Effect::LOOP_STOP:
                hq::effect_queue().append_native(hq::EffectKind::LOOP_STOP, e.a);
                break;
            case cb::K0Effect::TORPEDO_RELOAD:
                hq::effect_queue().append_native(
                    hq::EffectKind::TORPEDO_RELOAD, e.a);
                break;
            case cb::K0Effect::WATCH:
                hq::effect_queue().append_native(hq::EffectKind::WATCH, e.a,
                                                 e.old_value, e.new_value);
                break;
            case cb::K0Effect::kCount:
                throw std::logic_error("combat K0: unknown queue entry");
        }
    }
}

}  // namespace

// The subsystem stage's entries (subsystem_step.h THE ENTRIES), in walk
// order, as the effect queue's kinds of the same names (their layouts:
// effect_kind_operands).
void subsys_append_entries(
    std::span<const dauntless::combat::SubsystemEntry> entries) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    hq::EffectQueue& q = hq::effect_queue();
    for (const cb::SubsystemEntry& e : entries) {
        switch (e.kind) {
            case cb::SubsystemEffect::SHIELD_CROSS:
                q.append_native(hq::EffectKind::SHIELD_CROSS, e.sub,
                                hq::EffectInt{e.code}, e.old_value,
                                e.new_value);
                break;
            case cb::SubsystemEffect::BATTERY_CROSS:
                q.append_native(hq::EffectKind::BATTERY_CROSS, e.sub,
                                hq::EffectInt{e.code}, e.old_value,
                                e.new_value);
                break;
            case cb::SubsystemEffect::BREACH:
                q.append_native(hq::EffectKind::BREACH, e.sub);
                break;
            case cb::SubsystemEffect::DECLOAK:
                q.append_native(hq::EffectKind::DECLOAK, e.sub,
                                hq::EffectBool{e.code != 0});
                break;
            case cb::SubsystemEffect::CLOAK_DONE:
                q.append_native(hq::EffectKind::CLOAK_DONE, e.sub,
                                hq::EffectBool{e.code != 0});
                break;
            case cb::SubsystemEffect::REPAIR_CANNOT:
                q.append_native(hq::EffectKind::REPAIR_CANNOT, e.sub, e.code);
                break;
            case cb::SubsystemEffect::REPAIR_DONE:
                q.append_native(hq::EffectKind::REPAIR_DONE, e.sub, e.code);
                break;
            case cb::SubsystemEffect::kCount:
                throw std::logic_error("subsystem stage: unknown queue entry");
        }
    }
}

namespace {

// ── The K0 session's begin (combat_k0_begin; k0_charging.h) ───────────────
// One pass over the Python ship list, made before the kernel's begin: each
// ship's Object handle (native_base.h; -1 without one). There is no override
// guard (phase 6 A2; spec 2026-11-05-phase6-engine-stages-native-design.md
// §3, Part A: a stage never falls back to Python because an App method was
// patched), so nothing else is read. No Python code runs and nothing
// GC-tracked is allocated.
//
// What follows is also K1's, K2's and native damage's: the instance-dict
// read (k0_dict_of). A type's version tag (k0_type_tag) is the AI memos'
// (ai_memo_bindings.cc), its only readers.

// The per-object helpers are forced inline: the scans run every tick over
// every object, and a Debug (-O0) build otherwise pays a call for each
// helper and each CPython accessor (Py_TYPE, PyType_HasFeature are calls
// there too, so fields are read directly).
#ifndef K0_INLINE   // pyhelp.h's, the same
#if defined(__clang__) || defined(__GNUC__)
#define K0_INLINE inline __attribute__((always_inline))
#else
#define K0_INLINE inline
#endif
#endif

// k1_built_dict, the managed-dict case read in place: instance_dict.h.
using dauntless::host::k0_dict_of;

// The begin's ship handles: each ship's Object handle (native_base.h), -1
// for a ship with no row (the kernel's no_row). `ships` a list or tuple;
// false: a Python error is set.
bool k0_ship_handles(PyObject* ships, std::vector<std::int64_t>& out) {
    namespace cb = dauntless::combat;
    if (!PyList_CheckExact(ships) && !PyTuple_CheckExact(ships)) {
        PyErr_SetString(PyExc_TypeError, "combat_k0_begin: ships: a list");
        return false;
    }
    PyObject* const* items =
        ships->ob_type == &PyList_Type
            ? reinterpret_cast<PyListObject*>(ships)->ob_item
            : reinterpret_cast<PyTupleObject*>(ships)->ob_item;
    const Py_ssize_t count = reinterpret_cast<PyVarObject*>(ships)->ob_size;
    out.assign(static_cast<size_t>(count), -1);
    for (Py_ssize_t i = 0; i < count; ++i)
        out[static_cast<size_t>(i)] =
            dauntless::host::native_base::handle_of(items[i], cb::Kind::Object);
    return true;
}

}  // namespace

// ── K1's step: one session whole (combat_k1_next and the C K1 session) ─────
// The kernel's compute runs with the GIL released, and only it (THE GIL
// RELEASE): it makes no CPython call. The appends after it (their operands
// resolved through the session's applier context, K1Held) keep the lock.
// No write goes to Python (native App layer Stage 3b: the rows own every
// field K1 writes, k1_fire_control.h THE TRACE).
// tests/unit/test_native_k1_holds_gil.py guards it.
// The step's record, K1Step: k1_step.h.

K1Step k1_step() {
    namespace cb = dauntless::combat;
    const cb::K1Record r = released_compute(ComputeSite::K1, [] {
        return cb::k1_kernel().next();
    });
    k1_append_entries(r.entries);
    return {static_cast<int>(r.kind), r.no_fire_new};
}

// The K1NoFire names of `bits`, in order, as a tuple (owned).
pyhelp::Ref k1_no_fire_names(std::uint64_t bits) {
    namespace cb = dauntless::combat;
    pyhelp::Ref names = pyhelp::own(PyList_New(0));
    for (std::size_t i = 0; i < static_cast<std::size_t>(cb::K1NoFire::kCount); ++i) {
        if (((bits >> i) & 1u) == 0) continue;
        pyhelp::Ref s =
            pyhelp::own(PyUnicode_FromString(cb::k1_no_fire_name(static_cast<cb::K1NoFire>(i))));
        if (PyList_Append(names.p, s.p) < 0) throw py::error_already_set();
    }
    return pyhelp::own(PyList_AsTuple(names.p));
}

// ── THE KERNEL BINDINGS' BODIES (kernel_drivers.h) ─────────────────────
// Each was its binding's lambda; moved out unchanged (T20 slice 20-I1a)
// so the native drivers (kernel_drivers.cc) call the C body directly,
// never the binding by its Python name. The binding is this function.
namespace dauntless::host::kbind {

namespace cb = dauntless::combat;

// _k2_ship_handles(ships): combat_k2_scan_rows(ships, _kind("Object"),
// _KIND_SHIFT), a new reference (nullptr with the Python error set).
PyObject* k2_ship_handles(PyObject* ships) {
    PyObject* kind = PyLong_FromLong(static_cast<long>(cb::Kind::Object));
    if (kind == nullptr) return nullptr;
    PyObject* shift = PyLong_FromLong(cb::kHandleKindShift);
    if (shift == nullptr) {
        Py_DECREF(kind);
        return nullptr;
    }
    PyObject* r = k2_scan_rows(ships, kind, shift);
    Py_DECREF(shift);
    Py_DECREF(kind);
    return r;
}

namespace {

// K2's per-step context dict, parsed into the kernel's K2Context
// (combat_k2_begin, combat_beam_feed and combat_k3_begin share it).
void k2_apply_ctx(cb::K2Context& c, const py::dict& d) {
    if (d.contains("npc_shields_off"))
        c.npc_shields_off = d["npc_shields_off"].cast<bool>();
    if (d.contains("player"))
        c.player = d["player"].cast<std::int64_t>();
    if (d.contains("view_offsets")) {
        c.view_offsets.clear();
        for (auto kv : d["view_offsets"].cast<py::dict>()) {
            std::optional<cb::Vec3> off;
            if (!kv.second.is_none())
                off = kv.second.cast<std::array<double, 3>>();
            c.view_offsets[kv.first.cast<std::int64_t>()] = off;
        }
    }
    if (d.contains("iids")) {
        c.iids.clear();
        for (auto kv : d["iids"].cast<py::dict>()) {
            if (kv.second.is_none()) continue;  // dict.get -> None
            cb::K2Context::Iid e;
            if (py::isinstance<scenegraph::InstanceId>(kv.second)) {
                const auto id = kv.second.cast<scenegraph::InstanceId>();
                e.id = cb::InstanceId{id.index, id.generation};
            } else {
                e.bad = true;
            }
            c.iids[kv.first.cast<std::int64_t>()] = e;
        }
    }
    if (d.contains("trace"))
        c.hooks = d["trace"].cast<bool>() ? cb::installed_trace_hooks()
                                          : cb::TraceHooks{};
    // THE DAMAGE PULSE (k2_beams.h; k2_pulse_ctx's keys).
    if (d.contains("pulse"))
        c.pulse = k2_pulse_ctx(d["pulse"].cast<py::dict>());
    // THE BLOCKER (k2_beams.h; combat_k2_planets' rows).
    if (d.contains("planets")) {
        std::vector<cb::BeamPlanet> planets;
        for (auto row : d["planets"]) {
            const auto t = row.cast<py::tuple>();
            if (t.size() != 8)
                throw py::value_error(
                    "combat K2: a planet row is (set, handle, cx, "
                    "cy, cz, radius, iid, hidden)");
            cb::BeamPlanet p;
            p.set = t[0].cast<std::int64_t>();
            p.handle = t[1].cast<std::int64_t>();
            p.centre = {t[2].cast<double>(), t[3].cast<double>(),
                        t[4].cast<double>()};
            p.radius = t[5].cast<double>();
            const py::handle iid = t[6];
            if (!iid.is_none()) {
                if (py::isinstance<scenegraph::InstanceId>(iid)) {
                    const auto id = iid.cast<scenegraph::InstanceId>();
                    p.iid = cb::InstanceId{id.index, id.generation};
                } else {
                    p.iid_bad = true;
                }
            }
            p.hidden = t[7].cast<bool>();
            planets.push_back(p);
        }
        c.planets = std::move(planets);
    }
}

}  // namespace

// THE BLOCKER's planets: (sets, rows) (the binding combat_k2_planets).
py::tuple k2_planets(py::handle ships, py::handle planet_instances) {
    namespace mg = dauntless::host::method_getters;
    const long long set_kind = static_cast<long long>(cb::Kind::Set);
    const long long obj_kind = static_cast<long long>(cb::Kind::Object);
    // `_slot_of(o)` kept when it names a row of `kind`: the
    // handle `o` carries (native_base.h) as an int, or None
    // (a null object: no such row).
    auto kind_handle = [](PyObject* o, long long kind) -> py::object {
        const std::int64_t v = dauntless::host::native_base::handle_of(
            o, static_cast<cb::Kind>(kind));
        if (v < 0) return py::object();
        return py::int_(v);
    };
    // The step's sets.
    py::list sets;
    std::vector<std::pair<py::object, py::object>> step;
    std::vector<py::object> seen;  // owned: identities stay unique
    py::object seq = py::reinterpret_steal<py::object>(
        PySequence_Fast(ships.ptr(), "ships must be iterable"));
    if (!seq) throw py::error_already_set();
    static PyObject* s_cset = PyUnicode_InternFromString("_containing_set");
    if (s_cset == nullptr) throw py::error_already_set();
    // The size is read per step: the descriptor read below may
    // run Python, and a list is walked live, as the walk did.
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq.ptr()); ++i) {
        py::object ship = py::reinterpret_borrow<py::object>(
            PySequence_Fast_GET_ITEM(seq.ptr(), i));
        PyObject* ps = nullptr;
        std::int64_t prow = -1;
        py::object read;  // the descriptor read's value, owned
        if (cset::read(ship.ptr(), &ps, &prow) != 1) {
            // Not answered from the row (a row-less object, a
            // dict cset::read cannot read in place, an owned
            // write pending off the main thread, a row whose
            // object entry is gone): the attribute itself, so
            // the OwnedRef descriptor (or a plain attribute)
            // answers. AttributeError reads None, as the
            // walk's dict .get did.
            PyObject* v = dauntless::host::objects::containing_set_of(ship.ptr());
            if (v == nullptr) {
                if (!PyErr_ExceptionMatches(PyExc_AttributeError))
                    throw py::error_already_set();
                PyErr_Clear();
                continue;
            }
            read = py::reinterpret_steal<py::object>(v);
            ps = v;
        }
        if (ps == Py_None) continue;
        bool dup = false;
        for (const py::object& o : seen)
            if (o.ptr() == ps) dup = true;
        if (dup) continue;
        seen.push_back(py::reinterpret_borrow<py::object>(ps));
        py::object h = kind_handle(ps, set_kind);
        if (!h) continue;
        step.emplace_back(std::move(h),
                          py::reinterpret_borrow<py::object>(ps));
    }
    for (auto& [h, ps] : step) sets.append(py::make_tuple(h, ps));
    // `pi = planet_instances or {}`.
    int pi_truth = 0;
    if (!planet_instances.is_none()) {
        pi_truth = PyObject_IsTrue(planet_instances.ptr());
        if (pi_truth < 0) throw py::error_already_set();
    }
    py::list rows;
    py::object none_handle = py::int_(-1);
    for (auto& [h, ps] : step) {
        // The set's members, owned as read (no Python runs
        // between the index read and these INCREFs).
        std::vector<py::object> planets;
        {
            auto& sh = si::host();
            const std::vector<si::Key> keys = sh.ix.members(si::key_of(ps));
            planets.reserve(keys.size());
            for (si::Key k : keys) {
                const auto r = sh.ix.record(k);
                if (r && r->is_planet)
                    planets.push_back(py::reinterpret_borrow<py::object>(
                        si::member(k)));
            }
        }
        for (const py::object& obj : planets) {
            const int in = mg::k2_planet_contained(obj.ptr(), ps.ptr());
            if (in < 0) throw py::error_already_set();
            if (in == 0) continue;
            py::object ph = kind_handle(obj.ptr(), obj_kind);
            py::object handle = ph ? ph : none_handle;
            PyObject* xyz[3];
            if (mg::k2_planet_location(obj.ptr(), xyz) < 0)
                throw py::error_already_set();
            py::object cx = py::reinterpret_steal<py::object>(xyz[0]);
            py::object cy = py::reinterpret_steal<py::object>(xyz[1]);
            py::object cz = py::reinterpret_steal<py::object>(xyz[2]);
            py::object radius = py::reinterpret_steal<py::object>(
                mg::k2_planet_world_radius(obj.ptr()));
            if (!radius) throw py::error_already_set();
            py::object iid = py::none();
            if (pi_truth) {
                PyObject* v;
                if (PyDict_CheckExact(planet_instances.ptr())) {
                    v = PyDict_GetItemWithError(planet_instances.ptr(),
                                                obj.ptr());
                    if (v == nullptr && PyErr_Occurred())
                        throw py::error_already_set();
                    v = v ? Py_NewRef(v) : Py_NewRef(Py_None);
                } else {
                    static PyObject* s_get = PyUnicode_InternFromString("get");
                    if (s_get == nullptr) throw py::error_already_set();
                    v = PyObject_CallMethodOneArg(planet_instances.ptr(),
                                                  s_get, obj.ptr());
                    if (v == nullptr) throw py::error_already_set();
                }
                iid = py::reinterpret_steal<py::object>(v);
            }
            const int hidden = mg::k2_planet_hidden(obj.ptr());
            if (hidden < 0) throw py::error_already_set();
            rows.append(py::make_tuple(h, handle, cx, cy, cz, radius, iid,
                                       py::bool_(hidden != 0)));
        }
    }
    return py::make_tuple(sets, rows);
}

// Begin the cb.phasers walk over Object handles (the binding combat_k2_begin).
void k2_begin(std::vector<std::int64_t> ships, double dt, double now, bool use_memo, double drift_now, const py::dict& ctx) {
    cb::K2Context c;
    c.hooks = cb::installed_trace_hooks();
    k2_apply_ctx(c, ctx);
    // No "iids": the last session's table stands (the driver
    // sends it only when its key changed).
    cb::k2_kernel().begin(std::move(ships), dt, now, use_memo,
                          drift_now, std::move(c),
                          !ctx.contains("iids"));
    dauntless::host::k2_present::begin(dt);
}

// The session's walk: (DONE, refused_new) (the binding combat_k2_next).
py::tuple k2_next() {
    // Compute with the GIL released (THE GIL RELEASE), as
    // combat_k1_next: the kernel and the trace hooks touch no Python
    // object.
    k2_not_delivering("next()");
    cb::K2Record r = released_compute(ComputeSite::K2, [] {
        return cb::k2_kernel().next();
    });
    // No write goes to Python (native App layer Stage 3b: the rows
    // own every field K2 writes, k2_beams.h THE TRACE; Stage 3d:
    // and every value a damage pulse writes, spec 2026-11-14 §4.1).
    // The queue entries resolve their operands through the
    // session's applier context.
    if (!r.hits.empty() &&
        !dauntless::host::write_applier().has_context())
        throw std::logic_error(
            "combat K2: a damage pulse needs the applier context");
    k2_last_hits().clear();
    for (const cb::K2Hit& h : r.hits) {
        // HIT_PRESENT's has_shield_point (op 20): a bubble entry.
        bool bubble = false;
        for (const cb::DamageEntry& e : h.out.entries)
            if (e.kind == cb::DamageKind::HIT_PRESENT)
                bubble = e.ops[20].boolean;
        k2_last_hits().push_back(
            {h.bank, h.target, bubble, static_cast<int>(h.tier)});
    }
    // The queue entries in walk order (a firing bank's LOOP_STOP:
    // k2_beams.h, THE EFFECT QUEUE), each damage pulse's after the
    // entries made before it. Their resolution may run Python (a
    // test's registry): THE DELIVERY guard is up meanwhile.
    {
        const K2Delivering delivering;
        const std::span<const cb::K1Entry> all(r.entries);
        size_t done = 0;
        for (const cb::K2Hit& h : r.hits) {
            k1_append_entries(all.subspan(done, h.at_entry - done));
            damage_append_held(h.out.entries, h.source);
            done = h.at_entry;
        }
        k1_append_entries(all.subspan(done));
    }
    py::list fresh;
    for (size_t i = 0; i < static_cast<size_t>(cb::K2Refusal::kCount);
         ++i)
        if (r.refused_new & (std::uint32_t{1} << i))
            fresh.append(
                cb::k2_refusal_name(static_cast<cb::K2Refusal>(i)));
    return py::make_tuple(static_cast<int>(r.kind), fresh);
}

// Present the queued resting contacts; the presentation refusals new (the
// binding combat_k2_drain).
py::list k2_drain() {
    k2_not_delivering("drain()");
    // Every queued rest is presented here, in queue order
    // (k2_present.h: the shield splash, or the hull flash and
    // sparks; a rest naming a freed object skipped and
    // counted gone). What comes back: the presentation
    // refusals counted for the first time (E1 review M2).
    const std::vector<cb::K2Rest> rests =
        cb::k2_kernel().take_rests();
    dauntless::host::k2_present::present_all(rests);
    py::list fresh;
    for (const char* name :
         dauntless::host::k2_present::take_fresh())
        fresh.append(name);
    return fresh;
}

// End the session (it returned DONE) (the binding combat_k2_end).
void k2_end() {
    k2_not_delivering("end()");
    cb::k2_kernel().end();
}

// End the session whatever its state (the binding combat_k2_abandon).
void k2_abandon() {
    k2_not_delivering("abandon()");
    cb::k2_kernel().abandon();
}

// Whether a K2 session is open (the binding combat_k2_open).
bool k2_open() { return cb::k2_kernel().open(); }

// The K2 counts (the binding combat_k2_counts).
py::dict k2_counts() {
    const auto& c = cb::k2_kernel().counts();
    py::dict d;
    d["k2_records"] = c.records;
    // REFUSALS (k2_beams.h), every reason, zeros included.
    py::dict refusals;
    for (size_t i = 0; i < c.refusals.size(); ++i)
        refusals[cb::k2_refusal_name(static_cast<cb::K2Refusal>(i))] =
            c.refusals[i];
    d["k2_refusals"] = refusals;
    py::dict posed;
    posed["banks"] = c.posed_banks;
    posed["lock_aims"] = c.posed_lock_aims;
    d["k2_posed"] = posed;
    // What used to be records of their own (round trips): resting
    // contacts queued for the drain, offline stops logged as writes.
    d["k2_batched_contacts"] = c.batched_contacts;
    d["k2_logged_system_stop"] = c.logged_system_stop;
    // ... and (combat fire events §4.3) the logged system stops that
    // stopped a firing bank, firing banks' stops logged, and the
    // queue entries they produced.
    d["k2_logged_firing_system_stop"] = c.logged_firing_system_stop;
    d["k2_logged_bank_stop"] = c.logged_bank_stop;
    py::dict entries;
    for (size_t i = 0; i < c.entries.size(); ++i)
        entries[cb::k1_effect_name(static_cast<cb::K1Effect>(i))] =
            c.entries[i];
    d["k2_entries"] = entries;
    // Drained rests the drain presented, skipped as gone, and could
    // not present (k2_present.h).
    const auto& pc = dauntless::host::k2_present::counts();
    d["k2_present_native"] = pc.presented;
    d["k2_present_gone"] = pc.gone;
    d["k2_present_unpresentable"] = pc.unpresentable;
    // THE DAMAGE PULSE: pulses applied in the walk.
    d["k2_native_pulses"] = c.native_pulses;
    // THE BLOCKER: contacts a ship in the way took, banks a planet
    // stopped.
    py::dict blocked;
    blocked["ship"] = c.blocked_ship;
    blocked["planet"] = c.blocked_planet;
    d["k2_blocked"] = blocked;
    return d;
}

// The damage pulses returned since the last take (the binding combat_k2_take_hits).
std::int64_t k2_take_hits() { return cb::k2_kernel().take_hits(); }

// Begin _advance_weapons(ships, dt) for one tick (the binding combat_k0_begin).
void k0_begin(py::handle ships, double dt, double now) {
    // No override guard (phase 6 A2, Part A): each ship's
    // Object handle, then the kernel's plan.
    std::vector<std::int64_t> handles;
    if (!k0_ship_handles(ships.ptr(), handles))
        throw py::error_already_set();
    cb::K0Session& k = cb::k0_session();
    if (k.open())
        throw std::logic_error(
            "combat K0: a session is already open");
    k.begin(std::move(handles), dt, now);
}

// The K0 session's record, the whole walk: (DONE, refused_new) (the binding combat_k0_next).
py::tuple k0_next() {
    // Compute with the GIL released (THE GIL RELEASE), as
    // combat_k1_next: no CPython call inside the walk.
    cb::K0Record r = released_compute(ComputeSite::K0, [] {
        return cb::k0_session().next();
    });
    // No write goes to Python (native App layer Stage 3b: the rows
    // own every field K0 writes, k0_charging.h THE WRITES). Its
    // queue entries: THE EFFECT QUEUE, k0_charging.h.
    k0_append_entries(r.entries);
    py::list fresh;
    for (size_t i = 0; i < static_cast<size_t>(cb::K0Reason::kCount);
         ++i)
        if ((r.refused_new >> i) & 1u)
            fresh.append(
                cb::k0_reason_name(static_cast<cb::K0Reason>(i)));
    return py::make_tuple(static_cast<int>(r.kind), py::tuple(fresh));
}

// Close the K0 session (it returned DONE) (the binding combat_k0_end).
void k0_end() { cb::k0_session().end(); }

// Close the K0 session whatever its state (the binding combat_k0_abandon).
void k0_abandon() { cb::k0_session().abandon(); }

// Whether a K0 session is open (the binding combat_k0_open).
bool k0_open() { return cb::k0_session().open(); }

// The K0 counts (the binding combat_k0_counts).
py::dict k0_counts() {
    const auto& c = cb::k0_session().counts();
    py::dict d;
    d["k0_steps"] = c.steps;
    py::dict rec, why;
    for (size_t i = 0; i < c.records.size(); ++i)
        rec[cb::k0_kind_name(static_cast<cb::K0Kind>(i))] =
            c.records[i];
    for (size_t i = 0; i < c.refusals.size(); ++i)
        why[cb::k0_reason_name(static_cast<cb::K0Reason>(i))] =
            c.refusals[i];
    d["k0_records"] = rec;
    // What K0 refused (k0_charging.h REFUSALS): not charged or
    // reloaded that tick.
    d["k0_refusals"] = why;
    d["k0_logged_writes"] = c.logged_writes;
    // Watcher lines the mirror already held (phase 6 A2).
    d["k0_identical_writes"] = c.identical_writes;
    // Records K0 no longer returns (combat fire events §4.3): a firing
    // bank drained dry, a reload, a watcher line with checks -- and
    // the queue entries they produced, by kind.
    py::dict logged, entries;
    logged["deplete_stop"] = c.logged_deplete_stop;
    logged["reload"] = c.logged_reload;
    logged["watch"] = c.logged_watch;
    // ... and a holding tractor's stop (fire control native only).
    logged["hold_stop"] = c.logged_hold_stop;
    d["k0_logged"] = logged;
    for (size_t i = 0; i < c.entries.size(); ++i)
        entries[cb::k0_effect_name(static_cast<cb::K0Effect>(i))] =
            c.entries[i];
    d["k0_entries"] = entries;
    return d;
}

// One tractor force step over these Object handles, or the roster's (the
// binding combat_tractor_force_step).
py::tuple tractor_force_step(const std::optional<std::vector<std::int64_t>>& handles,
                             double dt) {
    roster::Handles ships;
    if (handles)
        ships.rows = *handles;
    else
        ships = roster::handles_of(roster::Kind::Ships, true);
    const cb::TractorForceResult r =
        released_compute(ComputeSite::Tractors, [&] {
            return cb::tractor_force_step(
                cb::mirror(), dauntless::transform_store(),
                ships.rows, dt);
        });
    py::list captures;
    for (const cb::TractorEngageCapture& c : r.captures)
        captures.append(py::make_tuple(
            c.system, c.kind,
            py::make_tuple(c.point[0], c.point[1], c.point[2])));
    return py::make_tuple(r.zero_velocity, captures, r.applied,
                          r.skipped, ships.row_less);
}

// The native per-frame beam feed (the binding combat_beam_feed; its ctx
// at the binding).
py::tuple beam_feed(py::handle ships, const py::dict& ctx) {
    // CPA-53: the main-thread check FIRST, before any argument is read or
    // anything written (T20 slice 20-Xa P4).
    dauntless::host::store_offmain::require_main("combat_beam_feed");
    static std::unordered_map<std::int64_t,
                              cb::K2Context::Iid> iids;
    std::vector<std::int64_t> handles;
    if (!k0_ship_handles(ships.ptr(), handles))
        throw py::error_already_set();
    dauntless::host::frames_rows::sync_manager();
    cb::K2Context k2;
    k2.hooks = cb::installed_trace_hooks();
    k2_apply_ctx(k2, ctx);
    if (ctx.contains("iids")) iids = std::move(k2.iids);
    cb::BeamFeedCtx c;
    c.view = ctx["view"].cast<std::int64_t>();
    c.origin = ctx["origin"].cast<std::array<double, 3>>();
    c.hooks = k2.hooks;
    c.npc_shields_off = k2.npc_shields_off;
    c.player = k2.player;
    c.use_memo = ctx["use_memo"].cast<bool>();
    c.width_mutator = ctx["width_mutator"].cast<double>();
    c.phaser_brightness = ctx["phaser_brightness"].cast<double>();
    c.tractor_brightness =
        ctx["tractor_brightness"].cast<double>();
    c.tractor_end_width_scale =
        ctx["tractor_end_width_scale"].cast<double>();
    // THE BLOCKER (beam_feed.h): K2's "planets", per call
    // (k2_apply_ctx's parse).
    c.planets = std::move(k2.planets);
    // The table is lent to the call and handed back, thrown
    // or not.
    std::vector<cb::BeamOut> phasers, tractors;
    cb::BeamSkips skips{};
    c.iids.swap(iids);
    try {
        cb::build_beam_feed(cb::mirror(), handles, c, phasers,
                            tractors, skips);
    } catch (...) {
        c.iids.swap(iids);
        throw;
    }
    c.iids.swap(iids);
    // beam_from_dict's conversions: every double through
    // float (pybind's float caster), num_sides an int.
    auto convert = [](const std::vector<cb::BeamOut>& in) {
        std::vector<renderer::PhaserBeamDescriptor> out;
        out.reserve(in.size());
        for (const cb::BeamOut& o : in) {
            renderer::PhaserBeamDescriptor b;
            auto f = [](double x) {
                return static_cast<float>(x);
            };
            b.emitter_world = {f(o.emitter[0]), f(o.emitter[1]),
                               f(o.emitter[2])};
            b.target_world = {f(o.target[0]), f(o.target[1]),
                              f(o.target[2])};
            b.color = {f(o.color[0]), f(o.color[1]),
                       f(o.color[2]), f(o.color[3])};
            b.width = f(o.width);
            b.u_tiles = f(o.u_tiles);
            b.num_sides = static_cast<int>(o.num_sides);
            b.taper_radius = f(o.taper_radius);
            b.taper_ratio = f(o.taper_ratio);
            b.taper_min_length = f(o.taper_min_length);
            b.taper_max_length = f(o.taper_max_length);
            b.perimeter_tile = f(o.perimeter_tile);
            b.texture_speed = f(o.texture_speed);
            b.end_width_scale = f(o.end_width_scale);
            out.push_back(b);
        }
        return out;
    };
    auto p = convert(phasers);
    auto t = convert(tractors);
    g_phaser_beams = std::move(p);
    g_tractor_beams = std::move(t);
    py::dict skipped;
    for (std::size_t i = 0; i < skips.size(); ++i)
        if (skips[i] != 0)
            skipped[cb::beam_skip_name(
                static_cast<cb::BeamSkip>(i))] = skips[i];
    return py::make_tuple(g_phaser_beams.size(),
                          g_tractor_beams.size(), skipped);
}

// The native per-frame torpedo feed (the binding combat_torpedo_feed; its
// ctx at the binding).
py::tuple torpedo_feed(const py::dict& ctx) {
    // CPA-53: the main-thread check FIRST (T20 slice 20-Xa P4).
    dauntless::host::store_offmain::require_main("combat_torpedo_feed");
    g_torpedo_lights_ready = false;
    dauntless::host::frames_rows::sync_manager();
    cb::TorpedoFeedCtx c;
    c.view = ctx["view"].cast<std::int64_t>();
    c.origin = ctx["origin"].cast<std::array<double, 3>>();
    c.brightness = ctx["brightness"].cast<double>();
    c.light_radius_scale =
        ctx["light_radius_scale"].cast<double>();
    c.light_intensity = ctx["light_intensity"].cast<double>();
    c.fade_start = ctx["fade_start"].cast<double>();
    c.cull = ctx["cull"].cast<double>();
    const py::object eye = ctx["eye"];
    if (!eye.is_none())
        c.eye = eye.cast<std::array<double, 3>>();
    c.expected_rows = ctx["expected_rows"].cast<std::int64_t>();
    std::vector<cb::TorpedoOut> torps;
    std::vector<cb::TorpedoLightOut> lights;
    cb::TorpedoSkips skips{};
    cb::build_torpedo_feed(cb::mirror(), c, torps, lights,
                           skips);
    // set_torpedoes' / set_dynamic_lights' conversions: every
    // double through float (pybind's float caster), the ints
    // (range-checked by the feed) and bool as they are.
    auto f = [](double x) { return static_cast<float>(x); };
    auto v3 = [&](const cb::Vec3& a) {
        return glm::vec3(f(a[0]), f(a[1]), f(a[2]));
    };
    auto v4 = [&](const std::array<double, 4>& a) {
        return glm::vec4(f(a[0]), f(a[1]), f(a[2]), f(a[3]));
    };
    std::vector<renderer::TorpedoDescriptor> out;
    out.reserve(torps.size());
    for (const cb::TorpedoOut& o : torps) {
        const cb::TorpedoVisual& v = *o.visual;
        renderer::TorpedoDescriptor t;
        t.world_pos = v3(o.position);
        t.core_texture = v.core_texture;
        t.core_color = v4(o.core_color);
        t.core_size_a = f(v.core_size_a);
        t.core_size_b = f(v.core_size_b);
        t.glow_texture = v.glow_texture;
        t.glow_color = v4(o.glow_color);
        t.glow_size_a = f(v.glow_size_a);
        t.glow_size_b = f(v.glow_size_b);
        t.glow_size_c = f(v.glow_size_c);
        t.flares_texture = v.flares_texture;
        t.flares_color = v4(o.flares_color);
        t.num_flares = static_cast<int>(v.num_flares);
        t.flares_size_a = f(v.flares_size_a);
        t.flares_size_b = f(v.flares_size_b);
        t.age = f(o.age);
        t.id = static_cast<int>(v.id);
        t.is_disruptor = v.is_disruptor;
        t.forward = v3(o.forward);
        t.shell_color = v4(v.shell_color);
        t.bolt_core_color = v4(v.bolt_core_color);
        t.bolt_length = f(v.bolt_length);
        t.bolt_width = f(v.bolt_width);
        out.push_back(std::move(t));
    }
    std::vector<renderer::DynamicLightDescriptor> lout;
    lout.reserve(lights.size());
    for (const cb::TorpedoLightOut& o : lights) {
        renderer::DynamicLightDescriptor l;
        l.pos_a = v3(o.position);
        l.pos_b = l.pos_a;  // a point light
        l.color = glm::vec3(f(o.color[0]), f(o.color[1]),
                            f(o.color[2]));
        l.radius = f(o.radius);
        l.intensity = f(o.intensity);
        lout.push_back(l);
    }
    // The explosion lights, from the native table in the
    // same frame space (vfx_bindings.h), for the blend.
    dauntless::host::vfx::explosion_light_descriptors(
        c.view, c.origin, g_explosion_lights_pending);
    g_torpedoes = std::move(out);
    g_torpedo_lights_pending = std::move(lout);
    g_torpedo_lights_ready = true;
    py::dict skipped;
    for (std::size_t i = 0; i < skips.size(); ++i)
        if (skips[i] != 0)
            skipped[cb::torpedo_skip_name(
                static_cast<cb::TorpedoSkip>(i))] = skips[i];
    return py::make_tuple(g_torpedoes.size(),
                          g_torpedo_lights_pending.size(),
                          skipped);
}

// The per-category light budget + set_dynamic_lights (the binding
// set_dynamic_lights_budgeted; its contract at the binding).
std::size_t set_dynamic_lights_budgeted(const py::list& emitters, const py::tuple& caps) {
    // CPA-53: the main-thread check FIRST (T20 slice 20-Xa P4).
    dauntless::host::store_offmain::require_main("set_dynamic_lights_budgeted");
    if (!g_torpedo_lights_ready)
        throw py::value_error(
            "set_dynamic_lights_budgeted: no torpedo feed "
            "pending (combat_torpedo_feed first)");
    g_torpedo_lights_ready = false;
    const auto c = caps.cast<std::tuple<std::int64_t,
        std::int64_t, std::int64_t, std::int64_t>>();
    const cb::LightBudget b{std::get<0>(c), std::get<1>(c),
                            std::get<2>(c), std::get<3>(c)};
    const std::vector<cb::LightPick> picks = cb::budget_lights(
        g_explosion_lights_pending.size(),
        g_torpedo_lights_pending.size(), emitters.size(), b);
    const std::size_t n = std::min(
        picks.size(), static_cast<std::size_t>(
                          renderer::kMaxDynamicLightsPerFrame));
    auto parse = [](const py::list& l, std::size_t i) {
        py::handle h = l[i];
        if (!py::isinstance<py::dict>(h))
            throw py::type_error(
                "set_dynamic_lights_budgeted: a light is not a "
                "dict");
        return dynamic_light_from_dict(
            py::reinterpret_borrow<py::dict>(h));
    };
    std::vector<renderer::DynamicLightDescriptor> out;
    out.reserve(n);
    for (std::size_t k = 0; k < n; ++k) {
        const cb::LightPick& p = picks[k];
        if (p.group == 0)
            out.push_back(g_explosion_lights_pending[p.index]);
        else if (p.group == 1)
            out.push_back(g_torpedo_lights_pending[p.index]);
        else
            out.push_back(parse(emitters, p.index));
    }
    g_dynamic_lights = std::move(out);
    return g_dynamic_lights.size();
}

// set_launch_module(row, module) (kernel_drivers.h; its Python binding
// combat_set_launch_module is deleted, T20 slice 20-G5b): the module a
// row's launch resolved to (k1_launch_modules), None dropping it; a handle no longer live is
// ignored (nothing would ever release its entry: combat_unregister has
// run). The launch cache (launch_cache.h) calls this body directly (T20
// slice 20-I2a).
void set_launch_module(std::int64_t row, PyObject* module) {
    if (!cb::mirror().valid(row)) return;
    auto& t = k1_launch_modules();
    PyObject* old = nullptr;
    if (auto it = t.find(row); it != t.end()) {
        old = it->second;
        t.erase(it);
    }
    if (module != Py_None) t[row] = Py_NewRef(module);
    Py_XDECREF(old);
}

// The hit tiers' names (kK2Tiers): kernel_bindings.h.

// ── The step scan's bindings (step_scan.h; T20 slice 20-I2b) ──────────────
// Each was its binding's lambda; moved out unchanged so the native step
// drivers (step_drivers.cc) call the C body, never the binding by name.

// A native roster, whole, for a walk that runs no Python between its
// members (Stage 4c, spec 2026-11-15-native-app-stage4c-rosters section
// 2.1): [(object, handle or -1)], kind by roster::parse_kind. The keys are
// owned as each set is read: no Python runs between a set's snapshot and
// those INCREFs, so every key is a live member. (The module's local
// roster_rows, moved here unchanged.)
std::vector<std::pair<py::object, std::int64_t>> roster_rows(roster::Kind kind) {
    roster::Cursor c;
    c.begin(kind);
    std::vector<std::pair<py::object, std::int64_t>> rows;
    while (c.next_set())
        for (std::size_t i = 0; i < c.pos.size(); ++i)
            rows.emplace_back(py::reinterpret_borrow<py::object>(si::member(c.members[c.pos[i]].key)),
                              c.handles[i]);
    c.clear();
    return rows;
}

// combat_step_roster(): the tick's Ships roster read, its handles held for
// the step scan.
py::list step_roster() {
    // Main thread only (ruling AB-2): released K3/K4 read the step state
    // this writes.
    dauntless::host::store_offmain::require_main("combat_step_roster");
    auto rows = roster_rows(roster::Kind::Ships);
    std::vector<std::int64_t> handles;
    handles.reserve(rows.size());
    py::list out;
    for (auto& [o, h] : rows) {
        out.append(std::move(o));
        handles.push_back(h);
    }
    cb::step_scan().hold_roster(std::move(handles));
    return out;
}

// combat_step_scan(obj_kind, kind_shift).
py::tuple step_scan(long long obj_kind, int kind_shift) {
    // Main thread only (ruling AB-2), as combat_step_roster.
    dauntless::host::store_offmain::require_main("combat_step_scan");
    PyObject* r = step_scan_ships(obj_kind, kind_shift);
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::tuple>(r);
}

bool step_roster_held() { return cb::step_scan().roster_held; }

std::uint64_t step_serial() { return cb::step_scan().serial; }

// combat_step_reset().
void step_reset() {
    // Main thread only (ruling AB-2), as combat_step_roster.
    dauntless::host::store_offmain::require_main("combat_step_reset");
    cb::step_scan().begin();
    cb::step_scan().drop_roster();
}

// ── The K3 kernel's bindings (k3_projectiles.h; T20 slice 20-I2b) ─────────
// Each was its binding's lambda; moved out unchanged so the native K3
// driver (step_drivers.cc) calls the C body, never the binding by name.

// combat_k3_begin(dt, clocks, use_memo, ctx).
void k3_begin(double dt, const std::array<double, 2>& clocks, bool use_memo,
              const py::dict& ctx) {
    if (!ctx.contains("n_active"))
        throw py::value_error("combat K3: ctx needs \"n_active\"");
    cb::K2Context c;
    c.hooks = cb::installed_trace_hooks();
    k2_apply_ctx(c, ctx);
    std::optional<std::uint64_t> serial;
    if (ctx.contains("scan_serial")) serial = ctx["scan_serial"].cast<std::uint64_t>();
    cb::k3_kernel().begin(dt, cb::GuideClocks{clocks[1], clocks[0]}, use_memo, std::move(c),
                          ctx["n_active"].cast<std::int64_t>(), !ctx.contains("iids"), serial);
}

// combat_k3_next(trace=False): (DONE, writes, expired, hits, refused_new).
py::tuple k3_next(bool trace) {
    // Compute with the GIL released (THE GIL RELEASE), as
    // combat_k2_next.
    cb::K3Record r = released_compute(ComputeSite::K3, [] {
        return cb::k3_kernel().next();
    });
    auto vec = [](const cb::Vec3& v) { return py::make_tuple(v[0], v[1], v[2]); };
    auto opt = [&vec](const std::optional<cb::Vec3>& v) -> py::object {
        return v ? py::object(vec(*v)) : py::object(py::none());
    };
    py::list expired, hits, fresh;
    // The write log, as Python objects, only when traced (the tests' seam,
    // as kernel M's `trace`): the kernel committed every write at DONE and
    // production reads none of it (the K3 driver, step_drivers.cc).
    // Untraced it is None.
    py::object writes_out = py::none();
    if (trace) {
        py::list writes;
        for (const cb::K3TorpWrite& w : r.writes)
            writes.append(py::make_tuple(
                w.torp, w.age, opt(w.last_seen), opt(w.last_tvel), opt(w.vel),
                w.mount ? py::object(py::make_tuple(w.mount->target, vec(w.mount->offset),
                                                    w.mount->sub))
                        : py::object(py::none())));
        writes_out = std::move(writes);
    }
    for (const std::int64_t t : r.expired) expired.append(t);
    for (const cb::K3Hit& h : r.hits)
        hits.append(py::make_tuple(h.torp, h.ship, vec(h.hit.point),
                                   kK2Tiers[static_cast<int>(h.hit.tier)], opt(h.hit.normal),
                                   opt(h.bubble), h.hit_is_bubble));
    for (size_t i = 0; i < static_cast<size_t>(cb::K3Refusal::kCount); ++i)
        if (r.refused_new & (std::uint32_t{1} << i))
            fresh.append(cb::k3_refusal_name(static_cast<cb::K3Refusal>(i)));
    return py::make_tuple(static_cast<int>(r.kind), writes_out, expired, hits, fresh);
}

void k3_end() { cb::k3_kernel().end(); }

// combat_k3_apply_hits(pulse): (hits applied, [refusal new, ...]).
py::tuple k3_apply_hits(const py::dict& pulse) {
    // THE HITS (k3_projectiles.h): every hit of the last DONE, computed
    // natively (a hit the chain cannot apply is refused); the rows own
    // every value a hit writes (Stage 3d, spec 2026-11-14 §4.1), so what
    // follows is the hits' entries, in order, their operands resolved
    // through the session's applier context. Returns the K3Refusal names
    // counted for the first time.
    cb::K2PulseCtx p = k2_pulse_ctx(pulse);
    std::vector<cb::K3Applied> out;
    // Its compute released and timed as K3's (k3.compute).
    const std::uint32_t fresh_bits = released_compute(ComputeSite::K3Hits, [&] {
        return cb::k3_kernel().apply_hits(p, out);
    });
    if (!out.empty() && !dauntless::host::write_applier().has_context())
        throw std::logic_error("combat K3: applying hits needs the applier context");
    for (const cb::K3Applied& a : out) damage_append_held(a.out.entries, a.source);
    py::list fresh;
    for (size_t i = 0; i < static_cast<size_t>(cb::K3Refusal::kCount); ++i)
        if (fresh_bits & (std::uint32_t{1} << i))
            fresh.append(cb::k3_refusal_name(static_cast<cb::K3Refusal>(i)));
    return py::make_tuple(out.size(), fresh);
}

void k3_abandon() { cb::k3_kernel().abandon(); }

bool k3_open() { return cb::k3_kernel().open(); }

py::dict k3_counts() {
    const auto& c = cb::k3_kernel().counts();
    py::dict d, refusals, guide, steer;
    d["k3_runs"] = c.runs;
    d["k3_records"] = c.records;
    // REFUSALS (k3_projectiles.h), every reason, zeros included.
    for (size_t i = 0; i < c.refusals.size(); ++i)
        refusals[cb::k3_refusal_name(static_cast<cb::K3Refusal>(i))] = c.refusals[i];
    d["k3_refusals"] = refusals;
    // The guide and steer_point refusals by detail (steer: every SteerWhy,
    // zeros included).
    for (const auto& [k, n] : c.guide_why) guide[py::str(k)] = n;
    for (size_t i = 0; i < c.steer_why.size(); ++i)
        steer[cb::steer_why_name(static_cast<cb::SteerWhy>(i))] = c.steer_why[i];
    d["k3_guide_reasons"] = guide;
    d["k3_steer_reasons"] = steer;
    d["k3_posed_steers"] = c.posed_steers;
    d["k3_native_attributions"] = c.native_attributions;
    // THE HITS: hits applied natively.
    d["k3_native_hits"] = c.native_hits;
    return d;
}

// combat_k4_eligible(player, max_count, prox_w, size_w) (k4_eligibility.h;
// moved out of its lambda unchanged, T20 slice 20-I2b): (indices or None,
// the refusal's name the first time it is counted or None).
py::object k4_eligible(std::int64_t player, std::int64_t max_count, double prox_w,
                       double size_w) {
    const cb::K4Result r = released_compute(ComputeSite::K4, [&] {
        return cb::k4_eligible(cb::mirror(), cb::step_scan(), player, max_count, prox_w, size_w);
    });
    auto& c = cb::k4_counts();
    ++c.runs;
    if (!r.ok) {
        // A refusal: nothing eligible (hull only), indices None. The reason
        // as a str the first time it is counted, else None.
        const auto i = static_cast<size_t>(r.why);
        ++c.refusals[i];
        const std::uint32_t bit = std::uint32_t{1} << i;
        const bool first = !(c.reported & bit);
        c.reported |= bit;
        return py::make_tuple(py::none(), first ? py::object(py::str(cb::k4_refusal_name(r.why)))
                                                : py::object(py::none()));
    }
    PyObject* l = PyList_New(static_cast<Py_ssize_t>(r.indices.size()));
    if (l == nullptr) throw py::error_already_set();
    for (size_t i = 0; i < r.indices.size(); ++i) {
        PyObject* v = PyLong_FromLongLong(r.indices[i]);
        if (v == nullptr) {
            Py_DECREF(l);
            throw py::error_already_set();
        }
        PyList_SET_ITEM(l, static_cast<Py_ssize_t>(i), v);
    }
    return py::make_tuple(py::reinterpret_steal<py::object>(l), py::none());
}

}  // namespace dauntless::host::kbind
