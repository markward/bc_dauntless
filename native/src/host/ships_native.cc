// native/src/host/ships_native.cc -- see ships_native.h.
#include "ships_native.h"
#include "refusals.h"
#include "rocks_native.h"

#include "ai_native_objects.h"
#include "ai_teardown_native.h"
#include "aitree.h"
#include "app_rows.h"
#include "callout.h"
#include "combat_write_apply.h"
#include "cxx_errors.h"
#include "dev_log.h"
#include "event_bus.h"
#include "method_table.h"
#include "native_base.h"
#include "object_ids.h"
#include "part_slots.h"
#include "objects_native.h"
#include "set_index.h"
#include "ship_motion_native.h"
#include "store_offmain.h"
#include "subsystems_native.h"
#include "subsystems_native_fns.h"
#include "tick_queues.h"
#include "travel_native.h"

#include "dauntless/combat/mirror.h"

#include <cmath>
#include <cstdint>
#include <initializer_list>
#include <stdexcept>
#include <vector>

namespace dauntless::host::ships {
namespace {

namespace cb = dauntless::combat;
namespace mt = dauntless::host::method_table;
using Row = cb::ObjectRow;

// ── A strong reference ─────────────────────────────────────────────────────
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    ~Ref() { Py_XDECREF(p); }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p(o.p) { o.p = nullptr; }
    Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            Py_XDECREF(p);
            p = o.p;
            o.p = nullptr;
        }
        return *this;
    }
    explicit operator bool() const { return p != nullptr; }
    PyObject* get() const { return p; }
    PyObject* release() {
        PyObject* r = p;
        p = nullptr;
        return r;
    }
    void reset(PyObject* o) {
        Py_XDECREF(p);
        p = o;
    }
};

// ── Interned names ──────────────────────────────────────────────────────────

// The twelve subsystem slots, in GetSubsystems' order.
enum Slot : int {
    kSensor, kImpulse, kWarp, kTorpedo, kPhaser, kPulse, kTractor,
    kShield, kPower, kRepair, kCloak, kHull, kSlotCount
};

struct SlotDef {
    const char* attr;
    std::int64_t Row::*field;
};

constexpr SlotDef kSlots[kSlotCount] = {
    {"_sensor_subsystem", &Row::_sensor_subsystem},
    {"_impulse_engine_subsystem", &Row::_impulse_engine_subsystem},
    {"_warp_engine_subsystem", &Row::_warp_engine_subsystem},
    {"_torpedo_system", &Row::_torpedo_system},
    {"_phaser_system", &Row::_phaser_system},
    {"_pulse_weapon_system", &Row::_pulse_weapon_system},
    {"_tractor_beam_system", &Row::_tractor_beam_system},
    {"_shield_subsystem", &Row::_shield_subsystem},
    {"_power_subsystem", &Row::_power_subsystem},
    {"_repair_subsystem", &Row::_repair_subsystem},
    {"_cloaking_subsystem", &Row::_cloaking_subsystem},
    {"_hull", &Row::_hull},
};

struct Names {
    PyObject* slot_name[kSlotCount];
    PyObject* slot_keep[kSlotCount];
    PyObject *target, *target_keep, *target_subsystem, *target_subsystem_keep, *ai, *ai_keep,
        *consumers, *consumers_keep, *consumers_unnamed, *use_offset, *manual_offset,
        *hurtable, *invincible, *stationary, *alert_level, *ship_name, *ai_string,
        *model_filename, *death_explosion_sound, *death_script, *net_type, *object_emitters,
        *chain_passed, *ships_module, *ship_class, *hull_box, *walk_due;
} n{};

PyObject* intern(const char* s) { return PyUnicode_InternFromString(s); }

// ── Calls ───────────────────────────────────────────────────────────────────

// `module.attr` / `module.fn(*args)`, NEW, read at each call (callout.h).
using callout::call_mod;
using callout::mod_attr;

PyObject* vcall(PyObject* f, std::initializer_list<PyObject*> args, PyObject* kwnames = nullptr) {
    std::vector<PyObject*> v(args);
    const Py_ssize_t pos = static_cast<Py_ssize_t>(v.size()) -
                           (kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0);
    return PyObject_Vectorcall(f, v.data(), static_cast<size_t>(pos), kwnames);
}

// `obj.<name>(*args)` by attribute, NEW (a callout).
PyObject* call_attr(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref f(PyObject_GetAttrString(obj, name));
    return f ? vcall(f.get(), args) : nullptr;
}

// hasattr(obj, name): 1, 0, -1 (an error other than AttributeError).
int has_attr(PyObject* obj, const char* name) {
    PyObject* v = nullptr;
    PyObject* s = PyUnicode_FromString(name);
    if (s == nullptr) return -1;
    const int rc = _PyObject_LookupAttr(obj, s, &v);
    Py_DECREF(s);
    Py_XDECREF(v);
    return rc;
}

// A method-table entry's C function called with `args` (NEW).
PyObject* call_entry(const mt::Entry* e, PyObject* obj, std::vector<PyObject*>& v) {
    const Py_ssize_t nargs = static_cast<Py_ssize_t>(v.size());
    switch (e->flags) {
        case METH_NOARGS:
            if (nargs != 0) {
                PyErr_Format(PyExc_TypeError, "%s() takes no arguments (%zd given)", e->id,
                             nargs);
                return nullptr;
            }
            return e->impl.fn(obj, nullptr);
        case METH_O:
            if (nargs != 1) {
                PyErr_Format(PyExc_TypeError, "%s() takes exactly one argument (%zd given)",
                             e->id, nargs);
                return nullptr;
            }
            return e->impl.fn(obj, v[0]);
        case METH_FASTCALL | METH_KEYWORDS:
            return reinterpret_cast<Fast>(reinterpret_cast<void (*)()>(e->impl.fn))(
                obj, v.data(), nargs, nullptr);
        case METH_FASTCALL:
            return reinterpret_cast<_PyCFunctionFast>(reinterpret_cast<void (*)()>(e->impl.fn))(
                obj, v.data(), nargs);
        default: {
            Ref t(PyTuple_New(nargs));
            if (!t) return nullptr;
            for (Py_ssize_t i = 0; i < nargs; ++i) PyTuple_SET_ITEM(t.get(), i, Py_NewRef(v[i]));
            if (e->flags & METH_KEYWORDS)
                return reinterpret_cast<PyCFunctionWithKeywords>(
                    reinterpret_cast<void (*)()>(e->impl.fn))(obj, t.get(), nullptr);
            return e->impl.fn(obj, t.get());
        }
    }
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (ships_native.h NATIVE CALLS):
// the C function installed on the first App class of `obj`'s MRO (a weapon's
// too since C runtime phase 2 Task 11c: the weapon join is gone); an object
// no App class of whose declares the name, by attribute. NEW.
PyObject* ccall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    if (const mt::Entry* e = mt::resolve_fixed(obj, name)) {
        std::vector<PyObject*> v(args);
        return call_entry(e, obj, v);
    }
    return call_attr(obj, name, args);
}

int ccall_void(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref r(ccall(obj, name, args));
    return r ? 0 : -1;
}

// `v = prop.<get>(); if v is not None: recv.<set>(v)`. 0, or -1.
int copy_pair(PyObject* prop, const char* get, PyObject* recv, const char* set) {
    Ref v(ccall(prop, get, {}));
    if (!v) return -1;
    if (v.get() == Py_None) return 0;
    return ccall_void(recv, set, {v.get()});
}

// `x or dflt` for a string default, NEW.
PyObject* or_default(PyObject* x, const char* dflt) {
    const int t = PyObject_IsTrue(x);
    if (t < 0) return nullptr;
    if (t) return Py_NewRef(x);
    return PyUnicode_FromString(dflt);
}

// dev_mode.log_swallowed(what, <the pending exception>): the exception is
// cleared first (Exception only; anything else propagates). The C log
// (dev_log.h; Ruling OVR-1 slice 4f: no lookup). 0, or -1.
int swallow(PyObject* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);
    PyErr_NormalizeException(&type, &value, &tb);
    if (tb != nullptr && value != nullptr) PyException_SetTraceback(value, tb);
    const int rc = value != nullptr ? dauntless::host::dev_log::log_swallowed(what, value) : 0;
    Py_XDECREF(type);
    Py_XDECREF(value);
    Py_XDECREF(tb);
    return rc;
}

int swallow(const char* what) {
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);
    Ref w(PyUnicode_FromString(what));
    PyErr_Restore(type, value, tb);
    if (!w) return -1;
    return swallow(w.get());
}

// ── The record ──────────────────────────────────────────────────────────────

cb::Mirror& mirror() { return cb::mirror(); }

std::int64_t handle(PyObject* self) {
    const std::int64_t h = reinterpret_cast<native_base::Object*>(self)->h;
    return h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object)) ? h
                                                                                         : -1;
}

void* no_record(PyObject* self, const char* method) {
    PyErr_Format(PyExc_RuntimeError, "%.200s.%s: the ship has no native record",
                 Py_TYPE(self)->tp_name, method);
    return nullptr;
}

// The ship's native record for a reader: its Object row, else THE PARKED
// RECORD (objects_native.h; Task 13 fix round 1: the row-backed state parks
// with it, its references as their keeps); never an attribute (ruling
// T14-1). nullptr with RuntimeError for a stale handle (a row freed behind a
// live ship).
const Row* rrow(PyObject* self, const char* method) {
    const std::int64_t h = handle(self);
    if (h < 0) return objects::member_record_read(self);
    const Row* r = mirror().object(h);
    if (r == nullptr) return static_cast<const Row*>(no_record(self, method));
    return r;
}

// The record now (a writer that already passed wrow), or nullptr.
Row* rec_now(PyObject* self) {
    const std::int64_t h = handle(self);
    return h >= 0 ? mirror().object_mut(h) : objects::member_record_read(self);
}

// For a writer: THE MAIN-THREAD RULE first, then the record, then THE
// COMPUTE TRIPWIRE. The caller writes, then bump()s, and touches no Python
// between the two (a callout could move the row table).
Row* wrow(PyObject* self, const char* method) {
    if (objects::main_only(self, method) < 0) return nullptr;
    const std::int64_t h = handle(self);
    if (h < 0) return objects::member_record_read(self);  // parked: no kernel reads it
    Row* r = mirror().object_mut(h);
    if (r == nullptr) return static_cast<Row*>(no_record(self, method));
    try {
        cb::refuse_during_compute(method);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    }
    return r;
}

void bump() { mirror().bump_epoch(); }

// The ship's member record (row or parked): writer (thread first) / reader.
Row* mrec(PyObject* self, const char* method) { return objects::member_record(self, method); }
Row* mread(PyObject* self) { return objects::member_record_read(self); }

// The instance dict's `name`, BORROWED, or nullptr (absent, no error).
PyObject* dict_get(PyObject* self, PyObject* name) {
    PyObject** dp = _PyObject_GetDictPtr(self);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    return d != nullptr ? PyDict_GetItemWithError(d, name) : nullptr;
}

// `self.__dict__[name] = v`, v nullptr pops it (absent is fine). 0, or -1.
int dict_set(PyObject* self, PyObject* name, PyObject* v) {
    if (v != nullptr) return PyObject_GenericSetAttr(self, name, v);
    PyObject* had = dict_get(self, name);
    if (had == nullptr) return PyErr_Occurred() ? -1 : 0;
    return PyObject_GenericSetAttr(self, name, nullptr);
}

// A Python-object slot's value, NEW; AttributeError when absent.
PyObject* slot_read(PyObject* self, PyObject* name) {
    PyObject* v = dict_get(self, name);
    if (v != nullptr) return Py_NewRef(v);
    if (!PyErr_Occurred()) PyErr_SetObject(PyExc_AttributeError, name);
    return nullptr;
}

// ── References (the row's handle; the referent kept in `<name>_keep`) ──────

// A handle's live shadow (None for a collected one), None for -1, the kept
// referent for -2. NEW.
PyObject* ref_read(PyObject* self, std::int64_t h, PyObject* keep) {
    if (h >= 0) {
        PyObject* o = rowobj::borrowed(h);
        return Py_NewRef(o != nullptr ? o : Py_None);
    }
    if (h == -1) Py_RETURN_NONE;
    PyObject* k = dict_get(self, keep);
    if (k != nullptr) return Py_NewRef(k);
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

std::int64_t ref_handle(PyObject* value, cb::Kind kind);

// The handle a ref field of `self`'s record holds for `value`: -1 None; in a
// parked record -2 (the keep answers: the referent's handle can go stale
// while the ship has no row); else ref_handle.
std::int64_t enc_ref(PyObject* self, PyObject* value, cb::Kind kind) {
    if (value == Py_None) return -1;
    if (handle(self) < 0) return cb::kRefUnrepresentable;
    return ref_handle(value, kind);
}

std::int64_t ref_handle(PyObject* value, cb::Kind kind) {
    if (value == Py_None) return -1;
    const std::int64_t h = native_base::handle_of(value, kind);
    return h >= 0 ? h : cb::kRefUnrepresentable;
}

bool ref_live(std::int64_t h, cb::Kind kind) {
    if (h < 0) return true;
    switch (kind) {
        case cb::Kind::Object: return mirror().object(h) != nullptr;
        case cb::Kind::Subsystem: return mirror().subsystem(h) != nullptr;
        case cb::Kind::AiNode: return mirror().ai_node(h) != nullptr;
        default: return true;
    }
}

int stale_referent(PyObject* self, const char* method, std::int64_t h) {
    PyErr_Format(PyExc_ValueError, "%.200s.%s: the referent's row %lld is gone",
                 Py_TYPE(self)->tp_name, method, static_cast<long long>(h));
    return -1;
}

// After a ref field's row write: the dict's leftover copy dropped and the
// keep set (liveness; the -2 read). 0, or -1.
int ref_keep(PyObject* self, PyObject* name, PyObject* keep, PyObject* value) {
    if (dict_set(self, name, nullptr) < 0) return -1;
    return dict_set(self, keep, value == Py_None ? nullptr : value);
}

PyObject* slot_value(PyObject* self, Slot s, const char* method) {
    const Row* r = rrow(self, method);
    return r ? ref_read(self, r->*kSlots[s].field, n.slot_keep[s]) : nullptr;
}

// `self.<slot> = value` (the deleted OwnedMountRef's assignment): the row's
// handle and the keep, then the mount order re-pushed when the slot's
// identity changed, and the warp slot's arriving flag on every write. 0, -1.
int slot_write(PyObject* self, Slot s, PyObject* value, const char* method) {
    Row* r = wrow(self, method);
    if (r == nullptr) return -1;
    Ref old(ref_read(self, r->*kSlots[s].field, n.slot_keep[s]));
    if (!old) return -1;
    const std::int64_t h = enc_ref(self, value, cb::Kind::Subsystem);
    if (!ref_live(h, cb::Kind::Subsystem)) return stale_referent(self, method, h);
    r = rec_now(self);
    if (r == nullptr) return -1;
    r->*kSlots[s].field = h;
    bump();
    if (ref_keep(self, n.slot_name[s], n.slot_keep[s], value) < 0) return -1;
    // The mount order: the part state's C body (part_slots.h; T20 slice
    // 20-I3a), never the module attribute.
    if (old.get() != value && part_slots::push_mount_order_c(self) < 0) return -1;
    // The warp slot's arriving flag: its C body (Ruling CPA-76; T20 slice
    // 20-WE: travel_native.h push_arriving), never the module attribute.
    if (s == kWarp && travel::push_arriving(self) < 0) return -1;
    return 0;
}

// The powered consumers as objects (the deleted OwnedRefList's read): a
// handle's live shadow (a collected one left out), each -2 the next of the
// side list; a side list whose count differs leaves every -2 out. NEW tuple.
PyObject* consumers_read(PyObject* self, const char* method) {
    const Row* r = rrow(self, method);
    if (r == nullptr) return nullptr;
    const std::vector<std::int64_t> ids = r->_powered_consumers;
    PyObject* side = dict_get(self, n.consumers_unnamed);
    if (side == nullptr && PyErr_Occurred()) return nullptr;
    Ref unnamed(side != nullptr ? PySequence_Fast(side, "the unnamed consumers")
                                : PyTuple_New(0));
    if (!unnamed) return nullptr;
    Py_ssize_t n_unnamed = 0;
    for (std::int64_t t : ids) n_unnamed += t == cb::kRefUnrepresentable;
    const Py_ssize_t have = PySequence_Fast_GET_SIZE(unnamed.get());
    const bool ok = n_unnamed == have || n_unnamed == 0;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    Py_ssize_t next = 0;
    for (std::int64_t t : ids) {
        PyObject* x;
        if (t == cb::kRefUnrepresentable) {
            if (!ok || next >= have) continue;
            x = PySequence_Fast_GET_ITEM(unnamed.get(), next++);
        } else {
            x = rowobj::borrowed(t);
            if (x == nullptr) continue;
        }
        if (PyList_Append(out.get(), x) < 0) return nullptr;
    }
    return PyList_AsTuple(out.get());
}

// `self._powered_consumers = values` (the deleted OwnedRefList's write). 0, -1.
int consumers_write(PyObject* self, PyObject* values, const char* method) {
    Ref seq(PySequence_Fast(values, "the powered consumers"));
    if (!seq) return -1;
    const Py_ssize_t count = PySequence_Fast_GET_SIZE(seq.get());
    std::vector<std::int64_t> ids;
    ids.reserve(static_cast<size_t>(count));
    Ref unnamed(PyList_New(0));
    if (!unnamed) return -1;
    for (Py_ssize_t i = 0; i < count; ++i) {
        PyObject* v = PySequence_Fast_GET_ITEM(seq.get(), i);
        const std::int64_t h =
            handle(self) < 0 ? -1 : native_base::handle_of(v, cb::Kind::Subsystem);
        ids.push_back(h >= 0 ? h : cb::kRefUnrepresentable);
        if (h < 0 && PyList_Append(unnamed.get(), v) < 0) return -1;
    }
    Row* r = wrow(self, method);
    if (r == nullptr) return -1;
    r->_powered_consumers = std::move(ids);
    bump();
    if (dict_set(self, n.consumers, nullptr) < 0) return -1;
    if (dict_set(self, n.consumers_unnamed,
                 PyList_GET_SIZE(unnamed.get()) ? unnamed.get() : nullptr) < 0)
        return -1;
    Ref keep(count ? PySequence_Tuple(seq.get()) : nullptr);
    if (count && !keep) return -1;
    return dict_set(self, n.consumers_keep, keep.get());
}

// ── Coercions ───────────────────────────────────────────────────────────────

// int(v) as an int64 (OverflowError past it). 0, or -1.
int as_int(PyObject* v, std::int64_t* out) {
    Ref i(PyNumber_Long(v));
    if (!i) return -1;
    const long long x = PyLong_AsLongLong(i.get());
    if (x == -1 && PyErr_Occurred()) return -1;
    *out = x;
    return 0;
}

// The deleted owned descriptors' refusal: refusals.h's (the one copy).
using refusals::cannot_hold;

// A row-backed int field's App setter (SetAlertLevel, SetStationary): int(v)
// with int()'s own error, then the int64 check of the deleted
// OwnedScalar(int), refused counted under `name`. 0, or -1.
int as_int_field(const char* name, PyObject* v, std::int64_t* out) {
    Ref i(PyNumber_Long(v));
    if (!i) return -1;
    int overflow = 0;
    const long long x = PyLong_AsLongLongAndOverflow(i.get(), &overflow);
    if (x == -1 && PyErr_Occurred()) return -1;
    if (overflow != 0) return cannot_hold(name, i.get(), "does not fit the int64 row");
    *out = x;
    return 0;
}

int as_float(PyObject* v, double* out) {
    Ref f(PyNumber_Float(v));
    if (!f) return -1;
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

PyObject* new_point(double x, double y, double z) { return ::make_point_nothrow(x, y, z); }

// A Python-object slot write of str(v).
PyObject* set_str_slot(PyObject* self, PyObject* name, PyObject* v, const char* method) {
    if (objects::main_only(self, method) < 0) return nullptr;
    Ref s(PyObject_Str(v));
    if (!s || PyObject_GenericSetAttr(self, name, s.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── AI ──────────────────────────────────────────────────────────────────────

// `self._ai = ai` (the deleted OwnedAiRoot's write): ai_root, has_ai, keep.
int ai_write(PyObject* self, PyObject* ai, const char* method) {
    Row* r = wrow(self, method);
    if (r == nullptr) return -1;
    const std::int64_t h = enc_ref(self, ai, cb::Kind::AiNode);
    // A stale root raises, nothing written (the deleted OwnedAiRoot's
    // combat_set_ref rule; review M11).
    if (!ref_live(h, cb::Kind::AiNode)) return stale_referent(self, method, h);
    r->ai_root = h;
    r->has_ai = ai == Py_None ? 0 : 1;
    bump();
    return ref_keep(self, n.ai, n.ai_keep, ai);
}

// `old` stopped being this ship's AI: deactivated, ET_AI_DONE announced, and
// released as BC deletes it unless `release` is false (the C release_tree,
// sparing what `spare` reaches). 0, or -1.
int retire_ai_tree(PyObject* self, PyObject* old, bool release, PyObject* spare) {
    if (aitree::deactivate_tree(old) < 0) return -1;
    // The C function directly (Ruling OVR-1, slice 2b): a patched
    // `ai_driver.fire_ai_done` is not consulted (ai_native_objects.h; the
    // AI walk recorder observes through its TEST-ONLY observer).
    if (ai_objects::fire_ai_done(self, old) < 0) return -1;
    if (!release) return 0;
    // The C release_tree directly (Ruling OVR-1 slice 4e-ii,
    // ai_teardown_native.h): a patched ai_teardown.release_tree is not
    // called (its TEST-ONLY observer sees this call).
    return ai_teardown::release_tree(old, spare);
}

// The in-system flight's end: Task 15's C function (travel_native.h
// end_in_system_warp), called directly (Ruling OVR-1, AUD-4; no lookup of
// the `_dauntless_host.warp_end_in_system_warp` binding):
// ET_IN_SYSTEM_WARP False announced, at most once, and nothing without a
// flight. THE COMPUTE TRIPWIRE first, as the binding checked it (the
// caller has checked the main thread). 0, or -1 with the Python error.
// SetAI / ClearAI are raw CPython methods, so EVERY C++ exception the
// travel body throws (error_already_set, a pybind type_error / cast_error,
// bad_alloc, a mirror's) becomes the Python error pybind's dispatcher made
// of it (cxx_errors.h; OVR-1 fix round 1 F2), never std::terminate.
int end_in_system_warp(PyObject* self) {
    try {
        cb::refuse_during_compute("warp_end_in_system_warp");
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    try {
        travel::end_in_system_warp(self, "aborted");
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    return 0;
}

// ── Torpedo ammo (SetupProperties' pass 2) ──────────────────────────────────

constexpr double kPhotonLaunchSpeed = 19.0;
constexpr double kPhotonPowerCost = 20.0;

// TorpedoAmmoType(name, launch_speed=, power_cost=, max_torpedoes=, script=).
PyObject* ammo_type(PyObject* name, double speed, double cost, PyObject* max, PyObject* script) {
    Ref cls(mod_attr("engine.appc.subsystems", "TorpedoAmmoType"));
    if (!cls) return nullptr;
    Ref s(PyFloat_FromDouble(speed));
    Ref c(PyFloat_FromDouble(cost));
    Ref kw(Py_BuildValue("(ssss)", "launch_speed", "power_cost", "max_torpedoes", "script"));
    if (!s || !c || !kw) return nullptr;
    return vcall(cls.get(), {name, s.get(), c.get(), max, script}, kw.get());
}

// The deleted ships._resolve_torpedo_ammo(ts_prop, slot), operand for
// operand: the slot's projectile module named by its GetName(), with its
// launch speed and power cost; a slot with no script names the slot-0
// script; an unimportable module the stock photon. NEW.
PyObject* resolve_torpedo_ammo(PyObject* ts_prop, PyObject* slot) {
    Ref script(Py_NewRef(Py_None));
    Ref declared(Py_NewRef(Py_None));
    if (ts_prop != Py_None) {
        int h = has_attr(ts_prop, "GetTorpedoScript");
        if (h < 0) return nullptr;
        if (h) {
            script.reset(ccall(ts_prop, "GetTorpedoScript", {slot}));
            if (!script) return nullptr;
        }
        h = has_attr(ts_prop, "GetMaxTorpedoes");
        if (h < 0) return nullptr;
        if (h) {
            declared.reset(ccall(ts_prop, "GetMaxTorpedoes", {slot}));
            if (!declared) return nullptr;
        }
    }
    Ref photon(PyUnicode_FromString("Photon"));
    if (!photon) return nullptr;
    const int named = PyObject_IsTrue(script.get());
    if (named < 0) return nullptr;
    if (!named) {
        Ref fallback(Py_NewRef(Py_None));
        if (ts_prop != Py_None) {
            const int h = has_attr(ts_prop, "GetTorpedoScript");
            if (h < 0) return nullptr;
            if (h) {
                Ref zero(PyLong_FromLong(0));
                if (!zero) return nullptr;
                fallback.reset(ccall(ts_prop, "GetTorpedoScript", {zero.get()}));
                if (!fallback) return nullptr;
            }
        }
        PyObject* use = Py_None;
        if (PyUnicode_Check(fallback.get())) {
            const int t = PyObject_IsTrue(fallback.get());
            if (t < 0) return nullptr;
            if (t) use = fallback.get();
        }
        return ammo_type(photon.get(), kPhotonLaunchSpeed, kPhotonPowerCost, declared.get(), use);
    }
    // try: the module's own answers.
    auto body = [&]() -> PyObject* {
        Ref dot(PyUnicode_FromString("."));
        if (!dot) return nullptr;
        Ref parts(call_attr(script.get(), "split", {dot.get()}));
        if (!parts) return nullptr;
        Ref leaf(PySequence_GetItem(parts.get(), -1));
        if (!leaf) return nullptr;
        Ref imp(mod_attr("builtins", "__import__"));
        if (!imp) return nullptr;
        Ref fromlist(PyList_New(1));
        if (!fromlist) return nullptr;
        PyList_SET_ITEM(fromlist.get(), 0, Py_NewRef(leaf.get()));
        Ref mod(vcall(imp.get(), {script.get(), Py_None, Py_None, fromlist.get()}));
        if (!mod) return nullptr;
        Ref name;
        int h = has_attr(mod.get(), "GetName");
        if (h < 0) return nullptr;
        if (h) {
            name.reset(call_attr(mod.get(), "GetName", {}));
        } else {
            Ref suffix(PyUnicode_FromString("Torpedo"));
            if (!suffix) return nullptr;
            Ref ends(call_attr(leaf.get(), "endswith", {suffix.get()}));
            if (!ends) return nullptr;
            const int e = PyObject_IsTrue(ends.get());
            if (e < 0) return nullptr;
            if (e) {
                Ref stop(PyLong_FromSsize_t(-PyUnicode_GET_LENGTH(suffix.get())));
                Ref sl(stop ? PySlice_New(nullptr, stop.get(), nullptr) : nullptr);
                name.reset(sl ? PyObject_GetItem(leaf.get(), sl.get()) : nullptr);
            } else {
                name.reset(Py_NewRef(leaf.get()));
            }
        }
        if (!name) return nullptr;
        double speed = kPhotonLaunchSpeed, cost = 0.0;
        h = has_attr(mod.get(), "GetLaunchSpeed");
        if (h < 0) return nullptr;
        if (h) {
            Ref v(call_attr(mod.get(), "GetLaunchSpeed", {}));
            if (!v || as_float(v.get(), &speed) < 0) return nullptr;
        }
        h = has_attr(mod.get(), "GetPowerCost");
        if (h < 0) return nullptr;
        if (h) {
            Ref v(call_attr(mod.get(), "GetPowerCost", {}));
            if (!v || as_float(v.get(), &cost) < 0) return nullptr;
        }
        return ammo_type(name.get(), speed, cost, declared.get(), script.get());
    };
    PyObject* got = body();
    if (got != nullptr) return got;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);
    PyErr_NormalizeException(&type, &value, &tb);
    Ref fb(mod_attr("engine.appc.weapon_subsystems", "_FALLBACK_PROJECTILE"));
    Ref what(fb ? PyUnicode_FromFormat("torpedo ammo script %R unimportable; ammo type uses %S",
                                       script.get(), fb.get())
                : nullptr);
    const int rc = what && value ? dauntless::host::dev_log::log_swallowed(what.get(), value) : -1;   // the C log
    Py_XDECREF(type);
    Py_XDECREF(value);
    Py_XDECREF(tb);
    if (rc < 0) return nullptr;
    return ammo_type(photon.get(), kPhotonLaunchSpeed, kPhotonPowerCost, declared.get(), fb.get());
}

PyObject* py_resolve_torpedo_ammo(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "_resolve_torpedo_ammo(ts_prop, slot)");
        return nullptr;
    }
    return resolve_torpedo_ammo(args[0], args[1]);
}

PyMethodDef kModuleMethods[] = {
    {"ship_resolve_torpedo_ammo",
     cxx_errors::meth<&py_resolve_torpedo_ammo>(),
     METH_FASTCALL,
     "ship_resolve_torpedo_ammo(ts_prop, slot): the TorpedoAmmoType of a declared ammo slot "
     "(SetupProperties' pass 2; the deleted ships._resolve_torpedo_ammo)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

namespace {

constexpr const char* kSlotGetters[kSlotCount] = {
    "GetSensorSubsystem", "GetImpulseEngineSubsystem", "GetWarpEngineSubsystem",
    "GetTorpedoSystem", "GetPhaserSystem", "GetPulseWeaponSystem", "GetTractorBeamSystem",
    "GetShieldSubsystem", "GetPowerSubsystem", "GetRepairSubsystem", "GetCloakingSubsystem",
    "GetHull"};

bool slot_index_ok(int i) {
    if (i >= 0 && i < kSlotCount) return true;
    PyErr_Format(PyExc_IndexError, "ship slot %d (0..11)", i);
    return false;
}

// ship_detach_ai(ship), ship_set_slot(ship, i, value),
// ship_powered_consumers(ship): the C writers and reader the engine Python
// that does not move here (ai_teardown, rocks, native_subsystems) calls
// instead of the bridge's owned descriptors.
PyObject* py_detach_ai(PyObject*, PyObject* ship) {
    if (detach_ai(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_set_slot(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyLong_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "ship_set_slot(ship, slot_index, value)");
        return nullptr;
    }
    const long i = PyLong_AsLong(args[1]);
    if (i == -1 && PyErr_Occurred()) return nullptr;
    if (write_slot(args[0], static_cast<int>(i), args[2]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_consumers(PyObject*, PyObject* ship) { return powered_consumers_of(ship); }

PyMethodDef kExportMethods[] = {
    {"ship_detach_ai", cxx_errors::meth<&py_detach_ai>(), METH_O,
     "ship_detach_ai(ship): the AI root cleared, no retirement, no ET_AI_DONE "
     "(ai_teardown.tear_down's and a rock's detach)."},
    {"ship_set_slot",
     cxx_errors::meth<&py_set_slot>(),
     METH_FASTCALL,
     "ship_set_slot(ship, i, value): slot i (GetSubsystems' order) written, no attach "
     "(a rock's hull)."},
    {"ship_powered_consumers", cxx_errors::meth<&py_consumers>(), METH_O,
     "ship_powered_consumers(ship): the power pump's consumers, a tuple in attach order."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// ── THE PARKED RECORD's references (Task 13 fix round 1) ──────────────────

namespace {

struct RefDef {
    std::int64_t Row::*field;
    PyObject** keep;
    cb::Kind kind;
};

// Every single-referent field of the row-backed state, with its keep.
std::vector<RefDef> ref_defs() {
    std::vector<RefDef> v;
    for (int i = 0; i < kSlotCount; ++i)
        v.push_back({kSlots[i].field, &n.slot_keep[i], cb::Kind::Subsystem});
    v.push_back({&Row::ship_target, &n.target_keep, cb::Kind::Object});
    v.push_back({&Row::_target_subsystem, &n.target_subsystem_keep, cb::Kind::Subsystem});
    v.push_back({&Row::ai_root, &n.ai_keep, cb::Kind::AiNode});
    return v;
}

PyObject* exact_dict(PyObject* o) {
    PyObject** dp = _PyObject_GetDictPtr(o);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    return d != nullptr && PyDict_CheckExact(d) ? d : nullptr;
}

// Is `o` a ShipClass by its REAL type (Py_TYPE; a `__class__` claim does
// not count)? engine.appc.ships not imported, or its class not made yet,
// means no ship exists. Runs no Python beyond a module attribute read; an
// error reads "no" and is cleared.
bool real_ship(PyObject* o) {
    Ref ships(PyImport_GetModule(n.ships_module));
    if (!ships) {
        PyErr_Clear();
        return false;
    }
    Ref cls(PyObject_GetAttr(ships.get(), n.ship_class));
    if (!cls) {
        PyErr_Clear();
        return false;
    }
    return PyType_Check(cls.get()) &&
           PyType_IsSubtype(Py_TYPE(o), reinterpret_cast<PyTypeObject*>(cls.get()));
}

void park_refs_body(PyObject* o, const Row& row, Row& parked);
void unpark_refs_body(PyObject* o, std::int64_t h);

}  // namespace

// Only a ShipClass's row holds these references: any other Object row is
// left alone (R-t13rr-4). noexcept: an error is cleared and the caller's
// restored; a C++ exception (an allocation's) loses the references, as
// park loses the members on one.
void park_refs(PyObject* o, const Row& row, Row& parked) noexcept {
    if (n.ai_keep == nullptr) return;  // install() never ran
    PyObject *et, *ev, *tb;
    PyErr_Fetch(&et, &ev, &tb);
    try {
        if (real_ship(o)) park_refs_body(o, row, parked);
    } catch (...) {
    }
    PyErr_Clear();
    PyErr_Restore(et, ev, tb);
}

void unpark_refs(PyObject* o, std::int64_t h) noexcept {
    if (n.ai_keep == nullptr) return;
    PyObject *et, *ev, *tb;
    PyErr_Fetch(&et, &ev, &tb);
    try {
        if (real_ship(o)) unpark_refs_body(o, h);
    } catch (...) {
    }
    PyErr_Clear();
    PyErr_Restore(et, ev, tb);
}

namespace {

// `d` read again from `o` (exact_dict), held. A replaced hold is retired,
// not released: its release may drop the old dict's last reference and run
// Python (its values' deallocs) before the caller's next store.
void reread_dict(PyObject* o, Ref& d, std::vector<Ref>& retired) {
    PyObject* now = exact_dict(o);
    if (now == d.get()) return;
    retired.push_back(std::move(d));
    d = Ref(Py_XNewRef(now));
}

void park_refs_body(PyObject* o, const Row& live, Row& parked) {
    // `d` held: a keep's store below may drop the last reference to its
    // old value, whose dealloc may run Python that replaces `o.__dict__`
    // (the old dict's last owner gone). Held, no store meets a freed dict
    // (checkpoint A sweep A6-1's I2 shape; CPA borrowed-across-Python;
    // 20-M M3). And `d` is read again after each store or allocation that
    // can run Python, as unpark_refs_body does, so the later stores land in
    // the dict the object has then (hygiene 5.1, 20-M m-3). The holds a
    // re-read replaces are released at the end, after the last store.
    std::vector<Ref> retired;
    Ref d(Py_XNewRef(exact_dict(o)));
    // A keep's store below replaces its old value: dropping the last
    // reference to it may run Python (a dealloc) that grows the object
    // table and moves the row (OD-R7), so the row is fetched again after
    // each store (checkpoint A sweep A6-1 fix round 1, I2).
    const std::int64_t oh = handle(o);
    const Row* rp = &live;
    for (const RefDef& r : ref_defs()) {
        const Row& row = *rp;
        const std::int64_t h = row.*r.field;
        std::int64_t p = h;
        if (h >= 0) {
            // A kernel-written referent (a K1 lock) has no keep yet: the
            // keep now holds it, so the parked read answers it.
            // A referent whose row went first (a reset drops every row) is
            // answered by the keep its write left.
            PyObject* obj = rowobj::borrowed(h);
            p = -1;
            if (obj != nullptr && d && PyDict_SetItem(d.get(), *r.keep, obj) == 0)
                p = -2;
            else if (d && PyDict_GetItemWithError(d.get(), *r.keep) != nullptr)
                p = -2;
            reread_dict(o, d, retired);
            rp = oh >= 0 ? mirror().object(oh) : nullptr;
            if (rp == nullptr) return;  // the row went with the dealloc: nothing more to keep
        }
        parked.*r.field = p;
    }
    const Row& row = *rp;
    parked.has_target = row.has_target;
    parked.has_ai = row.has_ai;
    // The consumers: every member unnamed (-2), in order. Their keep holds
    // every member its last write wrote (a member's row may go first).
    // `side` and `kept` held before the list's allocation: a collection
    // there may run a finaliser that drops their dict entries (CPA-66).
    const std::vector<std::int64_t> ids = row._powered_consumers;
    Ref side(d ? Py_XNewRef(PyDict_GetItemWithError(d.get(), n.consumers_unnamed)) : nullptr);
    Ref kept(d ? Py_XNewRef(PyDict_GetItemWithError(d.get(), n.consumers_keep)) : nullptr);
    PyObject* members = kept && PyTuple_Check(kept.get()) &&
                                PyTuple_GET_SIZE(kept.get()) == static_cast<Py_ssize_t>(ids.size())
                            ? PySequence_List(kept.get())
                            : PyList_New(0);
    Py_ssize_t next = 0;
    const bool whole = members != nullptr && PyList_GET_SIZE(members) > 0;  // side unread
    for (std::int64_t t : ids) {
        if (members == nullptr || whole) break;
        PyObject* x = nullptr;
        if (t == cb::kRefUnrepresentable) {
            if (side && PyList_Check(side.get()) && next < PyList_GET_SIZE(side.get()))
                x = PyList_GET_ITEM(side.get(), next++);
        } else {
            x = rowobj::borrowed(t);
        }
        if (x != nullptr && PyList_Append(members, x) < 0) Py_CLEAR(members);
    }
    parked._powered_consumers.assign(
        members != nullptr ? static_cast<size_t>(PyList_GET_SIZE(members)) : 0,
        cb::kRefUnrepresentable);
    if (members != nullptr && PyList_GET_SIZE(members) > 0) {
        Ref t(PyList_AsTuple(members));
        reread_dict(o, d, retired);  // after the allocations, which may collect
        if (d) PyDict_SetItem(d.get(), n.consumers_unnamed, members);
        // Read again: the store may drop a side list `side` does not hold
        // (the entry of a dict the collection above put in place), and
        // that drop may run Python. `side`'s own list drops at exit.
        reread_dict(o, d, retired);
        if (d && t) PyDict_SetItem(d.get(), n.consumers_keep, t.get());
    }
    Py_XDECREF(members);
}

void unpark_refs_body(PyObject* o, std::int64_t oh) {
    PyObject* d = exact_dict(o);
    // The target's truth FIRST, its keep held across it: the test runs the
    // target's __bool__ / __len__, Python that can grow the object table
    // and move the row (OD-R7) or drop the keep. The row is fetched only
    // after it (and after the hold's release), and nothing below runs
    // Python before the row's last write (checkpoint A sweep A9a item 2).
    // The same Python can replace the object's instance dict: `d` is
    // BORROWED, so it is read again after the test too; a failed test reads
    // "no target" and its error is cleared at once (fix round 1, M1).
    int has_target = 0;
    {
        Ref held;
        if (PyObject* keep = d != nullptr ? PyDict_GetItemWithError(d, n.target_keep) : nullptr) {
            Py_INCREF(keep);
            held = Ref(keep);
            const int truth = PyObject_IsTrue(keep);
            if (truth < 0) PyErr_Clear();
            has_target = truth > 0 ? 1 : 0;
        }
    }
    d = exact_dict(o);
    Row* rp = mirror().object_mut(oh);
    if (rp == nullptr) return;  // the row went with the truth test
    Row& row = *rp;
    for (const RefDef& r : ref_defs()) {
        PyObject* keep = d != nullptr ? PyDict_GetItemWithError(d, *r.keep) : nullptr;
        row.*r.field = keep != nullptr ? ref_handle(keep, r.kind) : -1;
        if (r.field == &Row::ship_target) {
            row.has_target = keep != nullptr ? has_target : 0;
        } else if (r.field == &Row::ai_root) {
            row.has_ai = keep != nullptr ? 1 : 0;
        }
    }
    // The consumers from their keep (every member, in order; the side list
    // holds only the unnamed ones, and a second refresh finds it dropped).
    PyObject* kept = d != nullptr ? PyDict_GetItemWithError(d, n.consumers_keep) : nullptr;
    PyObject* all = kept != nullptr && PyTuple_Check(kept) ? PySequence_List(kept) : nullptr;
    if (all == nullptr) PyErr_Clear();
    row._powered_consumers.clear();
    PyObject* side = all;
    if (side != nullptr && PyList_Check(side)) {
        PyObject* still = PyList_New(0);
        for (Py_ssize_t i = 0; still != nullptr && i < PyList_GET_SIZE(side); ++i) {
            PyObject* x = PyList_GET_ITEM(side, i);
            const std::int64_t h = native_base::handle_of(x, cb::Kind::Subsystem);
            row._powered_consumers.push_back(h >= 0 ? h : cb::kRefUnrepresentable);
            if (h < 0 && PyList_Append(still, x) < 0) Py_CLEAR(still);
        }
        if (still != nullptr) {
            if (PyList_GET_SIZE(still) > 0)
                PyDict_SetItem(d, n.consumers_unnamed, still);
            else if (PyDict_GetItemWithError(d, n.consumers_unnamed) != nullptr)
                PyDict_DelItem(d, n.consumers_unnamed);
        }
        Py_XDECREF(still);
    }
    Py_XDECREF(all);
}

}  // namespace

// ── The shield hull box and the AI due stamp (T20 slice 20-M2) ─────────────
// The deleted ShipClass owned descriptors' state, the record's members:
// `_shield_hull_box` (OwnedHullBox: _shield_hull_box_center / _half with
// hull_box_set, the K2 face rule's and the collision's input) and
// `_ai_next_walk_due` (the roster's absolute due time, NaN = no stamp;
// aitree.cc reads and writes the row).

namespace {

// `v` as three floats: exactly a list or tuple of three ints and floats
// (never a str or bytes), the deleted native_combat._numbers. 0, or -1
// with the refusal (counted, TypeError, nothing written).
int box_numbers(PyObject* whole, PyObject* v, const char* why, cb::Vec3* out) {
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v)) || PySequence_Fast_GET_SIZE(v) != 3)
        return refusals::cannot_hold(n.hull_box, whole, why);
    Ref keep(Py_NewRef(v));  // a float() below may run Python
    for (int k = 0; k < 3; ++k) {
        if (PySequence_Fast_GET_SIZE(v) != 3) return refusals::cannot_hold(n.hull_box, whole, why);
        Ref x(Py_NewRef(PySequence_Fast_GET_ITEM(v, k)));
        if (!PyLong_Check(x.get()) && !PyFloat_Check(x.get()))
            return refusals::cannot_hold(n.hull_box, whole, "not a number");
        const double d = PyFloat_AsDouble(x.get());
        if (d == -1.0 && PyErr_Occurred()) {
            if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
                !PyErr_ExceptionMatches(PyExc_OverflowError))
                return -1;
            PyErr_Clear();
            return refusals::cannot_hold(n.hull_box, whole, "not a number");
        }
        (*out)[k] = d;
    }
    return 0;
}

// `ship._shield_hull_box = box` as the deleted OwnedHullBox wrote it: THE
// MAIN-THREAD RULE first (before `box` is read), then None, or exactly a
// list or tuple of (centre, half extents), each a list or tuple of three
// ints and floats; anything else is refused (TypeError, counted under
// `_shield_hull_box`, nothing written). The record after every conversion
// (each may run Python). 0, or -1.
int hull_box_write(PyObject* self, PyObject* box, const char* method) {
    if (objects::main_only(self, method) < 0) return -1;
    cb::Vec3 c{0.0, 0.0, 0.0}, hh{0.0, 0.0, 0.0};
    const bool set = box != Py_None;
    if (set) {
        if (!(PyList_CheckExact(box) || PyTuple_CheckExact(box)) ||
            PySequence_Fast_GET_SIZE(box) != 2)
            return refusals::cannot_hold(n.hull_box, box, "needs (centre, half extents)");
        Ref keep(Py_NewRef(box));
        Ref centre(Py_NewRef(PySequence_Fast_GET_ITEM(box, 0)));
        Ref half(Py_NewRef(PySequence_Fast_GET_ITEM(box, 1)));
        if (box_numbers(box, centre.get(), "a hull box centre needs 3 numbers", &c) < 0 ||
            box_numbers(box, half.get(), "a hull box half extent needs 3 numbers", &hh) < 0)
            return -1;
    }
    Row* r = wrow(self, method);
    if (r == nullptr) return -1;
    r->_shield_hull_box_center = c;
    r->_shield_hull_box_half = hh;
    r->hull_box_set = set ? 1 : 0;
    bump();
    return 0;
}

// The box as the deleted descriptor read it: None, or ((cx, cy, cz), (hx,
// hy, hz)) as floats. NEW.
PyObject* hull_box_read(const Row& r) {
    if (!r.hull_box_set) Py_RETURN_NONE;
    const cb::Vec3 c = r._shield_hull_box_center, h = r._shield_hull_box_half;
    return Py_BuildValue("((ddd)(ddd))", c[0], c[1], c[2], h[0], h[1], h[2]);
}

// ship_shield_hull_box(ship) -> the box or None: combat._hull_box_for's
// read of a ShipClass's cached box (the deleted `getattr(ship,
// "_shield_hull_box", None)`). What is no ObjectClass is refused
// (TypeError): its caller routes by type. A read: no thread check.
PyObject* py_shield_hull_box(PyObject*, PyObject* ship) {
    if (objects::is_object_class(ship) != 1) {
        PyErr_Format(PyExc_TypeError, "ship_shield_hull_box: no native record (%.200s)",
                     Py_TYPE(ship)->tp_name);
        return nullptr;
    }
    const Row* r = rrow(ship, "ship_shield_hull_box");
    return r ? hull_box_read(*r) : nullptr;
}

// ship_ai_walk_due(ship) -> the roster's due stamp (an absolute game time),
// or None with no stamp (the row's NaN): the AI inspector's read (the
// deleted `getattr(ship, "_ai_next_walk_due", None)`). What is no
// ObjectClass is refused (TypeError). A read: no thread check.
PyObject* py_ai_walk_due(PyObject*, PyObject* ship) {
    if (objects::is_object_class(ship) != 1) {
        PyErr_Format(PyExc_TypeError, "ship_ai_walk_due: no native record (%.200s)",
                     Py_TYPE(ship)->tp_name);
        return nullptr;
    }
    const Row* r = rrow(ship, "ship_ai_walk_due");
    if (r == nullptr) return nullptr;
    if (std::isnan(r->ai_next_walk_due)) Py_RETURN_NONE;
    return PyFloat_FromDouble(r->ai_next_walk_due);
}

PyMethodDef kBoxMethods[] = {
    {"ship_shield_hull_box", cxx_errors::meth<&py_shield_hull_box>(), METH_O,
     "ship_shield_hull_box(ship): its cached hull box ((cx, cy, cz), (hx, hy, hz)), or "
     "None."},
    {"ship_ai_walk_due", cxx_errors::meth<&py_ai_walk_due>(), METH_O,
     "ship_ai_walk_due(ship): the AI roster's due stamp (game time), or None with no stamp."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// ShipClass._set_shield_hull_box(box) (methods/ship.def, an EXTENSION): the
// realize step's cache of the hull AABB (host_loop._cache_shield_hull_box).
PyObject* set_shield_hull_box(PyObject* self, PyObject* box) {
    if (hull_box_write(self, box, "_set_shield_hull_box") < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── The test-only read and write (ruling T13-1; T20 slice 20-S) ───────────
// ship_members / ship_set_members: a row-backed ship field by its old
// attribute name, the raw read and write tests/helpers/ship_members.py
// makes (the deleted ships._ShipField bridge's). Production never calls them.

namespace {

int field_slot(PyObject* name) {
    for (int i = 0; i < kSlotCount; ++i)
        if (name == n.slot_name[i]) return i;
    return -1;
}

PyObject* unknown_field(PyObject* name) {
    PyErr_Format(PyExc_AttributeError, "no row-backed ship field %R", name);
    return nullptr;
}

// What is no ObjectClass (its REAL type) has no ship record: refused
// before rrow / wrow cast it (T20 slice 20-Xa; 20-M2 review X m3: a
// subsystem got a stray Object record, a non-native look-alike was read as
// a native base). 0 when `ship` is one, -1 with a TypeError (or the
// check's own error) when not.
int require_object_class(PyObject* ship, const char* what) {
    const int oc = objects::is_object_class(ship);
    if (oc < 0) return -1;
    if (oc == 0) {
        PyErr_Format(PyExc_TypeError, "%s: no native record (%.200s)", what,
                     Py_TYPE(ship)->tp_name);
        return -1;
    }
    return 0;
}

PyObject* field_get(PyObject* ship, PyObject* name) {
    // The five motion names (T20 slice 20-M1): ship_motion_native.h.
    PyObject* motion = nullptr;
    if (const int k = ship_motion::member_get(ship, name, &motion)) return k > 0 ? motion : nullptr;
    if (require_object_class(ship, "ship_members") < 0) return nullptr;
    const int i = field_slot(name);
    if (i >= 0) return slot_value(ship, static_cast<Slot>(i), "ship_members");
    if (name == n.consumers) return consumers_read(ship, "ship_members");
    if (name == n.target) return get_target(ship, nullptr);
    if (name == n.target_subsystem) return get_target_subsystem(ship, nullptr);
    if (name == n.ai) return get_ai(ship, nullptr);
    const Row* r = rrow(ship, "ship_members");
    if (r == nullptr) return nullptr;
    if (name == n.hull_box) return hull_box_read(*r);
    // The due stamp as the deleted OwnedScalar read the row: a float, NaN
    // with no stamp.
    if (name == n.walk_due) return PyFloat_FromDouble(r->ai_next_walk_due);
    if (name == n.use_offset) return PyBool_FromLong(r->_use_target_offset != 0);
    if (name == n.manual_offset) {
        if (!r->manual_offset_set) Py_RETURN_NONE;
        return new_point(r->_manual_target_offset[0], r->_manual_target_offset[1],
                         r->_manual_target_offset[2]);
    }
    if (name == n.hurtable) return PyBool_FromLong(r->_hurtable != 0);
    if (name == n.invincible) return PyBool_FromLong(r->_invincible != 0);
    if (name == n.stationary) return PyLong_FromLongLong(r->_stationary);
    if (name == n.alert_level) return PyLong_FromLongLong(r->alert_level);
    return unknown_field(name);
}

// The caller (py_set_members) has refused off the main thread first.
int field_set(PyObject* ship, PyObject* name, PyObject* v) {
    if (const int k = ship_motion::member_set(ship, name, v)) return k > 0 ? 0 : -1;
    if (require_object_class(ship, "ship_set_members") < 0) return -1;
    const int i = field_slot(name);
    if (i >= 0) return slot_write(ship, static_cast<Slot>(i), v, "ship_set_members");
    if (name == n.consumers) return consumers_write(ship, v, "ship_set_members");
    if (name == n.ai) return ai_write(ship, v, "ship_set_members");
    if (name == n.target_subsystem) {
        Ref r(set_target_subsystem(ship, v));
        return r ? 0 : -1;
    }
    if (name == n.target) {
        const int truth = PyObject_IsTrue(v);
        if (truth < 0) return -1;
        const std::int64_t h = enc_ref(ship, v, cb::Kind::Object);
        if (!ref_live(h, cb::Kind::Object)) return stale_referent(ship, "ship_set_members", h);
        Row* r = wrow(ship, "ship_set_members");
        if (r == nullptr) return -1;
        r->ship_target = h;
        r->has_target = truth;
        bump();
        return ref_keep(ship, n.target, n.target_keep, v);
    }
    if (name == n.hull_box) return hull_box_write(ship, v, "ship_set_members");
    if (name == n.walk_due) {
        // The deleted OwnedScalar(float): what float() takes but a string.
        if (PyUnicode_Check(v) || PyBytes_Check(v))
            return refusals::cannot_hold(name, v, "not a number");
        const double due = PyFloat_AsDouble(v);
        if (due == -1.0 && PyErr_Occurred()) {
            if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
                !PyErr_ExceptionMatches(PyExc_ValueError) &&
                !PyErr_ExceptionMatches(PyExc_OverflowError))
                return -1;
            PyErr_Clear();
            return refusals::cannot_hold(name, v, "not a number");
        }
        Row* r = wrow(ship, "ship_set_members");
        if (r == nullptr) return -1;
        r->ai_next_walk_due = due;
        bump();
        return 0;
    }
    if (name == n.manual_offset) {
        double x = 0, y = 0, z = 0;
        PyTypeObject* pt = registered_point_type();
        const int is_point =
            v != Py_None && pt != nullptr ? PyObject_IsInstance(v, reinterpret_cast<PyObject*>(pt)) : 0;
        if (is_point < 0) return -1;
        if (is_point) {
            Ref px(PyObject_GetAttrString(v, "x"));
            Ref py(px ? PyObject_GetAttrString(v, "y") : nullptr);
            Ref pz(py ? PyObject_GetAttrString(v, "z") : nullptr);
            if (!pz || as_float(px.get(), &x) < 0 || as_float(py.get(), &y) < 0 ||
                as_float(pz.get(), &z) < 0)
                return -1;
        }
        Row* r = wrow(ship, "ship_set_members");
        if (r == nullptr) return -1;
        r->manual_offset_set = is_point != 0;
        r->_manual_target_offset = cb::Vec3{x, y, z};
        bump();
        return 0;
    }
    std::int64_t iv = 0;
    int truth = 0;
    const bool is_bool = name == n.use_offset || name == n.hurtable || name == n.invincible;
    if (is_bool) {
        truth = PyObject_IsTrue(v);
        if (truth < 0) return -1;
    } else if (name == n.stationary || name == n.alert_level) {
        if (as_int(v, &iv) < 0) return -1;
    } else {
        return unknown_field(name), -1;
    }
    Row* r = wrow(ship, "ship_set_members");
    if (r == nullptr) return -1;
    if (name == n.use_offset) r->_use_target_offset = truth;
    else if (name == n.hurtable) r->_hurtable = truth;
    else if (name == n.invincible) r->_invincible = truth;
    else if (name == n.stationary) r->_stationary = iv;
    else r->alert_level = iv;
    bump();
    return 0;
}

PyObject* py_members(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "ship_members(ship, name)");
        return nullptr;
    }
    PyObject* name = args[1];
    Py_INCREF(name);
    PyUnicode_InternInPlace(&name);
    PyObject* r = field_get(args[0], name);
    Py_DECREF(name);
    return r;
}

// ship_set_members(ship, **members): each member's raw write, in keyword
// order; off the main thread refused first, before any argument is read.
PyObject* py_set_members(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "ship_set_members(ship, **members)");
        return nullptr;
    }
    if (objects::main_only(args[0], "ship_set_members") < 0) return nullptr;
    const Py_ssize_t nk = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nk; ++k) {
        PyObject* name = PyTuple_GET_ITEM(kwnames, k);
        Py_INCREF(name);
        PyUnicode_InternInPlace(&name);
        const int rc = field_set(args[0], name, args[nargs + k]);
        Py_DECREF(name);
        if (rc < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

// ship_refresh_refs(obj): the ship's references re-derived from their keeps
// on its live row, once every pending row exists (THE PUSH, row_register.h,
// as object_refresh_containing_set / subsystem_refresh_refs): a row bound
// before its referents' read -2. A non-ship or row-less object: nothing.
PyObject* py_refresh_refs(PyObject*, PyObject* o) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): a ship's row is
    // re-derived, so off the main thread nothing is read or written.
    store_offmain::require_main("ship_refresh_refs");
    if (!native_base::check(o)) Py_RETURN_NONE;
    // Only a ship's: every other Object row's fields are not this record's
    // to re-derive (a ShipClass instance, by type; engine.appc.ships not
    // imported yet means no ship exists).
    Ref ships(PyImport_GetModule(n.ships_module));
    if (!ships) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    Ref cls(PyObject_GetAttr(ships.get(), n.ship_class));
    if (!cls) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
        PyErr_Clear();  // still importing: its class does not exist yet
        Py_RETURN_NONE;
    }
    if (!PyType_Check(cls.get()) ||
        !PyType_IsSubtype(Py_TYPE(o), reinterpret_cast<PyTypeObject*>(cls.get())))
        Py_RETURN_NONE;
    const std::int64_t h = handle(o);
    Row* r = h >= 0 ? mirror().object_mut(h) : nullptr;
    if (r == nullptr) Py_RETURN_NONE;
    unpark_refs(o, h);
    bump();
    Py_RETURN_NONE;
}

PyMethodDef kFieldMethods[] = {
    {"ship_refresh_refs", cxx_errors::meth<&py_refresh_refs>(), METH_O,
     "ship_refresh_refs(obj): the ship's row references from their keeps (the push)."},
    {"ship_members", cxx_errors::meth<&py_members>(), METH_FASTCALL,
     "ship_members(ship, name): a row-backed ship field by its old attribute name, the "
     "record's raw read (TEST ONLY: tests/helpers/ship_members.py)."},
    {"ship_set_members", cxx_errors::meth<&py_set_members>(), METH_FASTCALL | METH_KEYWORDS,
     "ship_set_members(ship, **members): their raw writes (no attach, no event; off the "
     "main thread refused) (TEST ONLY: tests/helpers/ship_members.py)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

PyObject* slot_of(PyObject* ship, int i) {
    if (!slot_index_ok(i)) return nullptr;
    return slot_value(ship, static_cast<Slot>(i), kSlotGetters[i]);
}

PyObject* powered_consumers_of(PyObject* ship) {
    return consumers_read(ship, "_powered_consumers");
}

int detach_ai(PyObject* ship) {
    if (objects::main_only(ship, "ClearAI") < 0) return -1;
    return ai_write(ship, Py_None, "ClearAI");
}

int write_slot(PyObject* ship, int i, PyObject* value) {
    if (!slot_index_ok(i)) return -1;
    if (objects::main_only(ship, kSlotGetters[i]) < 0) return -1;
    return slot_write(ship, static_cast<Slot>(i), value, kSlotGetters[i]);
}

namespace {

// subsystem_belongs_to's "no" for an Exception (the deleted
// _subsystem_belongs_to's `except Exception: return False`): 0, else -1
// with the error kept.
int exception_reads_no() {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyErr_Clear();
    return 0;
}

// `sub in target.GetSubsystems()` for a parentless `sub` (THE LOCK-OWNERSHIP
// RULE, ships_native.h). 1, 0, or -1.
int slot_holds(PyObject* sub, PyObject* target, bool ask_other) {
    if (real_ship(target)) {
        // GetSubsystems' list: every slot read, then the Nones left out.
        Ref values[kNumSlots];
        for (int i = 0; i < kNumSlots; ++i) {
            values[i].reset(slot_of(target, i));
            if (!values[i]) return exception_reads_no();
        }
        for (const Ref& v : values) {
            if (v.get() == Py_None) continue;
            const int eq = PyObject_RichCompareBool(v.get(), sub, Py_EQ);
            if (eq < 0) return exception_reads_no();
            if (eq == 1) return 1;
        }
        return 0;
    }
    if (!ask_other) return 0;
    static PyObject* const get_subsystems = PyUnicode_InternFromString("GetSubsystems");
    if (get_subsystems == nullptr) return -1;
    Ref subs(PyObject_CallMethodNoArgs(target, get_subsystems));
    if (!subs) return exception_reads_no();
    const int in = PySequence_Contains(subs.get(), sub);
    return in < 0 ? exception_reads_no() : in;
}

}  // namespace

int subsystem_belongs_to(PyObject* sub, PyObject* target, bool ask_other) {
    Ref owner(subsystems::get_parent_ship(sub, nullptr));
    if (!owner) return -1;
    if (owner.get() != Py_None) return owner.get() == target ? 1 : 0;
    return slot_holds(sub, target, ask_other);
}

int install(PyObject* module) {
    for (int s = 0; s < kSlotCount; ++s) {
        if ((n.slot_name[s] = intern(kSlots[s].attr)) == nullptr) return -1;
        PyObject* k = PyUnicode_FromFormat("%s_keep", kSlots[s].attr);
        if (k == nullptr) return -1;
        PyUnicode_InternInPlace(&k);
        n.slot_keep[s] = k;
    }
    struct {
        PyObject** slot;
        const char* s;
    } names[] = {
        {&n.target, "_target"},
        {&n.target_keep, "_target_keep"},
        {&n.target_subsystem, "_target_subsystem"},
        {&n.target_subsystem_keep, "_target_subsystem_keep"},
        {&n.ai, "_ai"},
        {&n.ai_keep, "_ai_keep"},
        {&n.consumers, "_powered_consumers"},
        {&n.consumers_keep, "_powered_consumers_keep"},
        {&n.consumers_unnamed, "_powered_consumers_unnamed"},
        {&n.use_offset, "_use_target_offset"},
        {&n.manual_offset, "_manual_target_offset"},
        {&n.hurtable, "_hurtable"},
        {&n.invincible, "_invincible"},
        {&n.stationary, "_stationary"},
        {&n.alert_level, "_alert_level"},
        {&n.ship_name, "_ship_name"},
        {&n.ai_string, "_ai_string"},
        {&n.model_filename, "_model_filename"},
        {&n.death_explosion_sound, "_death_explosion_sound"},
        {&n.death_script, "_death_script"},
        {&n.net_type, "_net_type"},
        {&n.object_emitters, "_object_emitters"},
        {&n.chain_passed, "_chain_passed"},
        {&n.ships_module, "engine.appc.ships"},
        {&n.ship_class, "ShipClass"},
        {&n.hull_box, "_shield_hull_box"},
        {&n.walk_due, "_ai_next_walk_due"},
    };
    for (auto& e : names)
        if ((*e.slot = intern(e.s)) == nullptr) return -1;
    if (PyModule_AddFunctions(module, kModuleMethods) < 0) return -1;
    if (PyModule_AddFunctions(module, kFieldMethods) < 0) return -1;
    if (PyModule_AddFunctions(module, kBoxMethods) < 0) return -1;
    // ship_set_slot's index for the hull, so no Python caller spells the
    // number (a rock's hull, engine/rocks/rock.py).
    if (PyModule_AddIntConstant(module, "SHIP_SLOT_HULL", kHull) < 0) return -1;
    return PyModule_AddFunctions(module, kExportMethods);
}

// ── Identity and flags (the member record: row, else parked) ───────────────

#define SHIP_INT_MEMBER(get, set, member, method)                       \
    PyObject* get(PyObject* self, PyObject*) {                          \
        const Row* r = mread(self);                                     \
        return r ? PyLong_FromLongLong(r->members.member) : nullptr;    \
    }                                                                   \
    PyObject* set(PyObject* self, PyObject* v) {                        \
        if (objects::main_only(self, method) < 0) return nullptr;       \
        std::int64_t x;                                                 \
        if (as_int(v, &x) < 0) return nullptr;                          \
        Row* r = mrec(self, method);                                    \
        if (r == nullptr) return nullptr;                               \
        r->members.member = x;                                          \
        Py_RETURN_NONE;                                                 \
    }

SHIP_INT_MEMBER(get_genus, set_genus, genus, "SetGenus")
SHIP_INT_MEMBER(get_species, set_species, species, "SetSpecies")
SHIP_INT_MEMBER(get_affiliation, set_affiliation, affiliation, "SetAffiliation")
SHIP_INT_MEMBER(get_net_player_id, set_net_player_id, net_player_id, "SetNetPlayerID")
#undef SHIP_INT_MEMBER

#define SHIP_BOOL_MEMBER(get, set, member, method)                      \
    PyObject* get(PyObject* self, PyObject*) {                          \
        const Row* r = mread(self);                                     \
        return r ? PyLong_FromLong(r->members.member ? 1 : 0) : nullptr; \
    }                                                                   \
    PyObject* set(PyObject* self, PyObject* v) {                        \
        if (objects::main_only(self, method) < 0) return nullptr;       \
        const int t = PyObject_IsTrue(v);                               \
        if (t < 0) return nullptr;                                      \
        Row* r = mrec(self, method);                                    \
        if (r == nullptr) return nullptr;                               \
        r->members.member = t != 0;                                     \
        Py_RETURN_NONE;                                                 \
    }

SHIP_BOOL_MEMBER(is_docked, set_docked, docked, "SetDocked")
SHIP_BOOL_MEMBER(is_destroy_broken_systems, set_destroy_broken_systems, destroy_broken_systems,
                 "SetDestroyBrokenSystems")
#undef SHIP_BOOL_MEMBER

#define SHIP_STR_SLOT(get, set, slot, method)                           \
    PyObject* get(PyObject* self, PyObject*) { return slot_read(self, n.slot); } \
    PyObject* set(PyObject* self, PyObject* v) { return set_str_slot(self, n.slot, v, method); }

SHIP_STR_SLOT(get_ship_name, set_ship_name, ship_name, "SetShipName")
SHIP_STR_SLOT(get_ai_string, set_ai_string, ai_string, "SetAIString")
SHIP_STR_SLOT(get_model_filename, set_model_filename, model_filename, "SetModelFilename")
SHIP_STR_SLOT(get_death_explosion_sound, set_death_explosion_sound, death_explosion_sound,
              "SetDeathExplosionSound")
#undef SHIP_STR_SLOT

PyObject* get_damage_resolution(PyObject* self, PyObject*) {
    const Row* r = mread(self);
    return r ? PyFloat_FromDouble(r->members.damage_resolution) : nullptr;
}

PyObject* set_damage_resolution(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "SetDamageResolution") < 0) return nullptr;
    double d;
    if (as_float(v, &d) < 0) return nullptr;
    Row* r = mrec(self, "SetDamageResolution");
    if (r == nullptr) return nullptr;
    r->members.damage_resolution = d;
    Py_RETURN_NONE;
}

PyObject* get_specular_ks(PyObject* self, PyObject*) {
    const Row* r = mread(self);
    if (r == nullptr) return nullptr;
    if (!r->members.specular_ks_set) Py_RETURN_NONE;
    return PyFloat_FromDouble(r->members.specular_ks);
}

PyObject* set_specular_ks(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "SetSpecularKs") < 0) return nullptr;
    double d;
    if (as_float(v, &d) < 0) return nullptr;
    Row* r = mrec(self, "SetSpecularKs");
    if (r == nullptr) return nullptr;
    r->members.specular_ks = d;
    r->members.specular_ks_set = true;
    Py_RETURN_NONE;
}

// SetNetType stores what it is given (the deleted body did no int()).
PyObject* set_net_type(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "SetNetType") < 0) return nullptr;
    if (PyObject_GenericSetAttr(self, n.net_type, v) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_net_type(PyObject* self, PyObject*) { return slot_read(self, n.net_type); }

PyObject* is_player_ship(PyObject* self, PyObject*) {
    // try: game = App.Game_GetCurrentGame() ...; player = game.GetPlayer()
    // except Exception: player = None
    auto player_of = [&]() -> PyObject* {
        Ref app(PyImport_ImportModule("App"));
        if (!app) return nullptr;
        const int h = has_attr(app.get(), "Game_GetCurrentGame");
        if (h < 0) return nullptr;
        Ref game(h ? call_attr(app.get(), "Game_GetCurrentGame", {}) : Py_NewRef(Py_None));
        if (!game) return nullptr;
        if (game.get() == Py_None) Py_RETURN_NONE;
        const int g = has_attr(game.get(), "GetPlayer");
        if (g < 0) return nullptr;
        if (!g) Py_RETURN_NONE;
        return call_attr(game.get(), "GetPlayer", {});
    };
    Ref player(player_of());
    if (!player) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
        PyErr_Clear();
        return PyLong_FromLong(0);
    }
    return PyLong_FromLong(player.get() == self ? 1 : 0);
}

PyObject* get_ship_property(PyObject* self, PyObject*) {
    Ref ps(objects::get_property_set(self, nullptr));
    if (!ps) return nullptr;
    if (ps.get() == Py_None) Py_RETURN_NONE;
    Ref cls(mod_attr("engine.appc.properties", "ShipProperty"));
    Ref list(cls ? call_attr(ps.get(), "GetPropertyList", {}) : nullptr);
    Ref it(list ? PyObject_GetIter(list.get()) : nullptr);
    if (!it) return nullptr;
    while (PyObject* p = PyIter_Next(it.get())) {
        Ref prop(p);
        const int is = PyObject_IsInstance(p, cls.get());
        if (is < 0) return nullptr;
        if (is) return prop.release();
    }
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

// ── Row-backed flags ────────────────────────────────────────────────────────

#define SHIP_ROW_BOOL(get, set, field, name_, getname, method)          \
    PyObject* get(PyObject* self, PyObject*) {                          \
        const Row* r = rrow(self, getname);                             \
        return r ? PyLong_FromLong(r->field ? 1 : 0) : nullptr;         \
    }                                                                   \
    PyObject* set(PyObject* self, PyObject* v) {                        \
        if (objects::main_only(self, method) < 0) return nullptr;       \
        const int t = PyObject_IsTrue(v);                               \
        if (t < 0) return nullptr;                                      \
        Row* r = wrow(self, method);                                    \
        if (r == nullptr) return nullptr;                               \
        r->field = t ? 1 : 0;                                           \
        bump();                                                         \
        if (dict_set(self, n.name_, nullptr) < 0) return nullptr;       \
        Py_RETURN_NONE;                                                 \
    }

SHIP_ROW_BOOL(is_invincible, set_invincible, _invincible, invincible, "IsInvincible",
              "SetInvincible")
SHIP_ROW_BOOL(is_hurtable, set_hurtable, _hurtable, hurtable, "IsHurtable", "SetHurtable")
#undef SHIP_ROW_BOOL

PyObject* is_immune_to_damage(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "IsImmuneToDamage");
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->_hurtable ? 0 : 1);
}

PyObject* is_stationary(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "IsStationary");
    return r ? PyLong_FromLongLong(r->_stationary) : nullptr;
}

PyObject* set_stationary(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "SetStationary") < 0) return nullptr;
    std::int64_t x;
    if (as_int_field("_stationary", v, &x) < 0) return nullptr;
    Row* r = wrow(self, "SetStationary");
    if (r == nullptr) return nullptr;
    r->_stationary = x;
    bump();
    if (dict_set(self, n.stationary, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* is_immobile(PyObject* self, PyObject*) {
    Ref st(objects::is_static(self, nullptr));
    if (!st) return nullptr;
    const int t = PyObject_IsTrue(st.get());
    if (t < 0) return nullptr;
    if (t) Py_RETURN_TRUE;
    const Row* r = rrow(self, "IsImmobile");
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->_stationary != 0);
}

// ── Death script ────────────────────────────────────────────────────────────

PyObject* set_death_script(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "SetDeathScript") < 0) return nullptr;
    if (PyObject_GenericSetAttr(self, n.death_script, v) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_death_script(PyObject* self, PyObject*) {
    PyObject* v = dict_get(self, n.death_script);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

PyObject* run_death_script(PyObject* self, PyObject*) {
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "RunDeathScript") < 0) return nullptr;
    PyObject* name = dict_get(self, n.death_script);
    if (name == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    Ref keep(Py_NewRef(name));
    const int t = PyObject_IsTrue(name);
    if (t < 0) return nullptr;
    if (!t || !PyUnicode_Check(name)) Py_RETURN_NONE;
    Ref fn(call_mod("engine.appc.events", "_resolve_handler", {name}));
    if (!fn) return nullptr;
    if (fn.get() == Py_None) Py_RETURN_NONE;
    Ref r(vcall(fn.get(), {self}));
    if (r) Py_RETURN_NONE;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);
    Ref what(PyUnicode_FromFormat("run death script %U", name));
    PyErr_Restore(type, value, tb);
    if (!what) return nullptr;
    if (swallow(what.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── Alert level ─────────────────────────────────────────────────────────────

PyObject* get_alert_level(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "GetAlertLevel");
    return r ? PyLong_FromLongLong(r->alert_level) : nullptr;
}

// The alert -> power policy (the deleted body): weapons on only at red, the
// shields up at yellow or red; the stored charge untouched.
PyObject* set_alert_level(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "SetAlertLevel") < 0) return nullptr;
    std::int64_t level;
    if (as_int_field("_alert_level", v, &level) < 0) return nullptr;
    Row* r = wrow(self, "SetAlertLevel");
    if (r == nullptr) return nullptr;
    r->alert_level = level;
    bump();
    if (dict_set(self, n.alert_level, nullptr) < 0) return nullptr;
    const bool weapons_on = level == 2;
    Ref weapons[3];
    const Slot ws[3] = {kPhaser, kTorpedo, kPulse};
    for (int i = 0; i < 3; ++i) {
        weapons[i].reset(slot_value(self, ws[i], "SetAlertLevel"));
        if (!weapons[i]) return nullptr;
    }
    Ref one(PyFloat_FromDouble(1.0)), zero(PyFloat_FromDouble(0.0));
    if (!one || !zero) return nullptr;
    for (Ref& w : weapons) {
        if (w.get() == Py_None) continue;
        if (ccall_void(w.get(), weapons_on ? "TurnOn" : "TurnOff", {}) < 0 ||
            ccall_void(w.get(), "SetPowerPercentageWanted", {weapons_on ? one.get() : zero.get()}) <
                0)
            return nullptr;
    }
    Ref shields(slot_value(self, kShield, "SetAlertLevel"));
    if (!shields) return nullptr;
    if (shields.get() != Py_None) {
        const bool on = level == 1 || level == 2;
        if (ccall_void(shields.get(), on ? "TurnOn" : "TurnOff", {}) < 0 ||
            ccall_void(shields.get(), "SetPowerPercentageWanted", {on ? one.get() : zero.get()}) <
                0)
            return nullptr;
    }
    Py_RETURN_NONE;
}

// Script handlers first, then the ship's own ET_SET_ALERT_LEVEL step, queued
// for the next tick only when the instance chain passes (the deleted body).
PyObject* process_event(PyObject* self, PyObject* event) {
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "ProcessEvent") < 0) return nullptr;
    // The type as the bus reads it (event_bus.h event_type_of; T20 slice
    // 20-Xa): ccall resolves FIXED entries only, and GetEventType is a SLOT
    // entry, so it went by attribute (20-L review X M4).
    Ref et(event_bus::event_type_of(event));
    if (!et) return nullptr;
    Ref want(mod_attr("App", "ET_SET_ALERT_LEVEL"));
    if (!want) return nullptr;
    const int is = PyObject_RichCompareBool(et.get(), want.get(), Py_NE);
    if (is < 0) return nullptr;
    if (is) return event_bus::process_event(self, event);
    if (PyObject_SetAttr(event, n.chain_passed, Py_True) < 0) return nullptr;
    Ref r(event_bus::process_event(self, event));
    if (!r) return nullptr;
    Ref passed(PyObject_GetAttr(event, n.chain_passed));
    if (!passed) return nullptr;
    if (passed.get() != Py_True) Py_RETURN_NONE;
    Ref got(ccall(event, "GetInt", {}));
    Ref level(got ? PyNumber_Long(got.get()) : nullptr);
    if (!level) return nullptr;
    tickq::post_alert_level(self, level.get());
    Py_RETURN_NONE;
}

// ── AI attachment ───────────────────────────────────────────────────────────

PyObject* get_ai(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "GetAI");
    return r ? ref_read(self, r->ai_root, n.ai_keep) : nullptr;
}

PyObject* set_ai(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames)) {
        PyErr_SetString(PyExc_TypeError, "SetAI() takes no keyword arguments");
        return nullptr;
    }
    if (nargs < 1) {
        PyErr_SetString(PyExc_TypeError, "SetAI() missing 1 required positional argument: 'ai'");
        return nullptr;
    }
    PyObject* ai = args[0];
    // A rock takes no AI (rocks_native.h THE ROCK METHODS).
    if (rocks::is_rock(self)) {
        if (ai != Py_None && rocks::log_set_ai_ignored(self) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    if (objects::main_only(self, "SetAI") < 0) return nullptr;
    Ref old(get_ai(self, nullptr));
    if (!old) return nullptr;
    if (ai_write(self, ai, "SetAI") < 0) return nullptr;
    if (end_in_system_warp(self) < 0) return nullptr;
    if (old.get() != Py_None && old.get() != ai &&
        retire_ai_tree(self, old.get(), true, ai) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* clear_ai(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames)) {
        PyErr_SetString(PyExc_TypeError, "ClearAI() takes no keyword arguments");
        return nullptr;
    }
    // A rock's root is only detached (rocks_native.h THE ROCK METHODS).
    if (rocks::is_rock(self)) {
        if (detach_ai(self) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    if (objects::main_only(self, "ClearAI") < 0) return nullptr;
    Ref old(get_ai(self, nullptr));
    if (!old) return nullptr;
    if (ai_write(self, Py_None, "ClearAI") < 0) return nullptr;
    if (end_in_system_warp(self) < 0) return nullptr;
    if (old.get() != Py_None) {
        bool release = true;
        if (nargs > 0) {
            const int t = PyObject_IsTrue(args[0]);
            if (t < 0) return nullptr;
            release = t != 0;
        }
        if (retire_ai_tree(self, old.get(), release, Py_None) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

// ── Targets ─────────────────────────────────────────────────────────────────

PyObject* get_target(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "GetTarget");
    return r ? ref_read(self, r->ship_target, n.target_keep) : nullptr;
}

namespace {

// The set index's targeter count for `self`'s new target (the deleted
// set_index.on_target_changed: `_h.set_index_set_target(ship,
// target_id(_GET_TARGET(ship)))`), in C (checkpoint A sweep A8c-3; Ruling
// OVR-1 option A: neither the Python name nor the binding is looked up). The
// target is the record's (this file's C GetTarget); its count key is -1 for
// none, an ObjectClass's GetObjID() as native code calls it
// (object_ids::obj_id), and for any other referent set_index.target_id's
// rule, a Python callee (fallback: no ObjectClass). 0, or -1 with the error.
int index_target(PyObject* self) {
    Ref target(get_target(self, nullptr));
    if (!target) return -1;
    long long id = -1;
    if (target.get() != Py_None) {
        const int oc = objects::is_object_class(target.get());
        if (oc < 0) return -1;
        Ref key(oc ? object_ids::obj_id(target.get())
                   : call_mod("engine.appc.set_index", "target_id", {target.get()}));
        Ref as_int(key ? PyNumber_Long(key.get()) : nullptr);
        if (!as_int) return -1;
        id = PyLong_AsLongLong(as_int.get());
        if (id == -1 && PyErr_Occurred()) return -1;
    }
    return set_index::set_target(self, id);
}

// SetTarget's headless fallback: the target menu's ship rows by name
// (swallowed and logged, as the deleted body). NEW (None when unresolved).
PyObject* target_from_menu(PyObject* name) {
    auto body = [&]() -> PyObject* {
        Ref menu(call_mod("engine.appc.target_menu", "STTargetMenu_GetTargetMenu", {}));
        if (!menu) return nullptr;
        if (menu.get() == Py_None) Py_RETURN_NONE;
        Ref child(call_attr(menu.get(), "GetFirstChild", {}));
        while (child && child.get() != Py_None) {
            const int h = has_attr(child.get(), "GetShip");
            if (h < 0) return nullptr;
            if (h) {
                // The row's GetShip as native code calls it (method_table.h
                // call_native; Ruling OVR-1 slice 4g): an App class's C
                // function where one declares it, else the attribute (a
                // target menu row, STSubsystemMenu, is engine Python).
                static PyObject* const get_ship = PyUnicode_InternFromString("GetShip");
                if (get_ship == nullptr) return nullptr;
                Ref cand(dauntless::host::method_table::call_native(child.get(), "GetShip",
                                                                    get_ship, nullptr, 0));
                if (!cand) return nullptr;
                if (cand.get() != Py_None) {
                    // The candidate's GetName as native code calls it
                    // (call_native; T20 slice 20-L, commit L-A-C1): a
                    // ship's is ObjectClass's C function, a patch or
                    // override never consulted; an object no App class
                    // declares it on, by attribute.
                    static PyObject* const get_name = PyUnicode_InternFromString("GetName");
                    if (get_name == nullptr) return nullptr;
                    Ref cn(dauntless::host::method_table::call_native(cand.get(), "GetName",
                                                                      get_name, nullptr, 0));
                    if (!cn) return nullptr;
                    const int eq = PyObject_RichCompareBool(cn.get(), name, Py_EQ);
                    if (eq < 0) return nullptr;
                    if (eq) return cand.release();
                }
            }
            child.reset(call_attr(menu.get(), "GetNextChild", {child.get()}));
        }
        if (!child) return nullptr;
        Py_RETURN_NONE;
    };
    PyObject* got = body();
    if (got != nullptr) return got;
    if (swallow("resolve target via target menu") < 0) return nullptr;
    Py_RETURN_NONE;
}

// The manual aim pair cleared (UseTargetOffsetTG(0) / a new target): 0, -1.
int clear_manual(PyObject* self, const char* method) {
    Row* r = wrow(self, method);
    if (r == nullptr) return -1;
    r->_use_target_offset = 0;
    r->manual_offset_set = false;
    r->_manual_target_offset = cb::Vec3{0, 0, 0};
    bump();
    if (dict_set(self, n.use_offset, nullptr) < 0) return -1;
    return dict_set(self, n.manual_offset, nullptr);
}

// A change of target to a ship drops a subsystem lock that is not on it
// (SetTargetSubsystem(None), the target list's ship-click clear): the SDK's
// keyboard retargets (CycleTarget, TargetNearest, TargetNextEnemy) and
// missions call only SetTarget, and a lock left on the old ship would aim
// the beams (K2's lock is ship-wide), the reticle and GetTargetOffsetTG at
// it. A lock already on the new target is kept: THE LOCK-OWNERSHIP RULE
// (subsystem_belongs_to, by the lock's REAL type), a target that is no
// ShipClass never asked GetSubsystems() (a parentless lock is not its); a
// lock that is no ShipSubsystem has no ship to be kept on. SetTarget(None)
// keeps it: the player's reconcile_subsystem_lock drops a lock with no
// target, and a later target that is not its ship drops it here. 0, or -1.
int drop_foreign_lock(PyObject* self, PyObject* target) {
    if (target == Py_None) return 0;
    const Row* r = rrow(self, "SetTarget");
    if (r == nullptr) return -1;
    Ref lock(ref_read(self, r->_target_subsystem, n.target_subsystem_keep));
    if (!lock) return -1;
    if (lock.get() == Py_None) return 0;
    if (subsystems::is_subsystem(lock.get())) {
        const int on = subsystem_belongs_to(lock.get(), target, false);
        if (on < 0) return -1;
        if (on == 1) return 0;
    }
    Ref done(set_target_subsystem(self, Py_None));
    return done ? 0 : -1;
}

}  // namespace

PyObject* set_target(PyObject* self, PyObject* target) {
    if (objects::main_only(self, "SetTarget") < 0) return nullptr;
    Ref old(get_target(self, nullptr));
    if (!old) return nullptr;
    Ref resolved;
    if (PyUnicode_Check(target)) {
        Ref set(objects::get_containing_set(self, nullptr));
        if (!set) return nullptr;
        if (set.get() != Py_None)
            resolved.reset(ccall(set.get(), "GetObject", {target}));
        else
            resolved.reset(target_from_menu(target));
    } else {
        resolved.reset(Py_NewRef(target));
    }
    if (!resolved) return nullptr;
    // ONE write: ship_target, has_target (the truth first), the keep. A
    // referent with no truth value is refused as the deleted OwnedTargetRef
    // refused it: TypeError, counted, nothing written.
    const int truth = PyObject_IsTrue(resolved.get());
    if (truth < 0) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
            !PyErr_ExceptionMatches(PyExc_ValueError) &&
            !PyErr_ExceptionMatches(PyExc_OverflowError))
            return nullptr;
        PyErr_Clear();
        return cannot_hold("_target", resolved.get(), "no truth value"), nullptr;
    }
    const std::int64_t h = enc_ref(self, resolved.get(), cb::Kind::Object);
    if (!ref_live(h, cb::Kind::Object)) return stale_referent(self, "SetTarget", h), nullptr;
    Row* r = wrow(self, "SetTarget");
    if (r == nullptr) return nullptr;
    r->ship_target = h;
    r->has_target = truth;
    bump();
    if (ref_keep(self, n.target, n.target_keep, resolved.get()) < 0) return nullptr;
    if (resolved.get() == old.get()) Py_RETURN_NONE;
    // The set index's targeter count BEFORE the event; the manual offset was
    // in the old target's frame, and a lock that is not on the new ship is
    // dropped; then the unguarded post.
    if (index_target(self) < 0) return nullptr;
    if (clear_manual(self, "SetTarget") < 0) return nullptr;
    if (drop_foreign_lock(self, resolved.get()) < 0) return nullptr;
    Ref app(PyImport_ImportModule("App"));
    if (!app) return nullptr;
    Ref evt(call_attr(app.get(), "TGEvent_Create", {}));
    Ref et(evt ? PyObject_GetAttrString(app.get(), "ET_TARGET_WAS_CHANGED") : nullptr);
    if (!et) return nullptr;
    Ref r1(call_attr(evt.get(), "SetEventType", {et.get()}));
    Ref r2(r1 ? call_attr(evt.get(), "SetSource", {self}) : nullptr);
    Ref r3(r2 ? call_attr(evt.get(), "SetDestination", {self}) : nullptr);
    Ref em(r3 ? PyObject_GetAttrString(app.get(), "g_kEventManager") : nullptr);
    Ref r4(em ? event_bus::post(em.get(), evt.get()) : nullptr);
    if (!r4) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_target_subsystem(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "GetTargetSubsystem");
    return r ? ref_read(self, r->_target_subsystem, n.target_subsystem_keep) : nullptr;
}

PyObject* set_target_subsystem(PyObject* self, PyObject* s) {
    if (objects::main_only(self, "SetTargetSubsystem") < 0) return nullptr;
    const std::int64_t h = enc_ref(self, s, cb::Kind::Subsystem);
    if (!ref_live(h, cb::Kind::Subsystem))
        return stale_referent(self, "SetTargetSubsystem", h), nullptr;
    Row* r = wrow(self, "SetTargetSubsystem");
    if (r == nullptr) return nullptr;
    r->_target_subsystem = h;
    bump();
    if (ref_keep(self, n.target_subsystem, n.target_subsystem_keep, s) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_target_offset_tg(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "GetTargetOffsetTG");
    if (r == nullptr) return nullptr;
    if (r->_use_target_offset && r->manual_offset_set) {
        const cb::Vec3 m = r->_manual_target_offset;
        return new_point(m[0], m[1], m[2]);
    }
    Ref sub(ref_read(self, r->_target_subsystem, n.target_subsystem_keep));
    if (!sub) return nullptr;
    if (sub.get() != Py_None) {
        const int h = has_attr(sub.get(), "GetPositionTG");
        if (h < 0) return nullptr;
        if (h) {
            Ref pos(ccall(sub.get(), "GetPositionTG", {}));
            if (!pos) return nullptr;
            PyTypeObject* pt = registered_point_type();
            const int is = pt ? PyObject_IsInstance(pos.get(), reinterpret_cast<PyObject*>(pt)) : 0;
            if (is < 0) return nullptr;
            if (is) {
                double x, y, z;
                Ref px(PyObject_GetAttrString(pos.get(), "x"));
                Ref py(px ? PyObject_GetAttrString(pos.get(), "y") : nullptr);
                Ref pz(py ? PyObject_GetAttrString(pos.get(), "z") : nullptr);
                if (!pz || as_float(px.get(), &x) < 0 || as_float(py.get(), &y) < 0 ||
                    as_float(pz.get(), &z) < 0)
                    return nullptr;
                return new_point(x, y, z);
            }
        }
    }
    return new_point(0.0, 0.0, 0.0);
}

PyObject* use_target_offset_tg(PyObject* self, PyObject* v) {
    if (objects::main_only(self, "UseTargetOffsetTG") < 0) return nullptr;
    Ref i(PyNumber_Long(v));
    if (!i) return nullptr;
    const int t = PyObject_IsTrue(i.get());
    if (t < 0) return nullptr;
    if (!t) {
        if (clear_manual(self, "UseTargetOffsetTG") < 0) return nullptr;
        Py_RETURN_NONE;
    }
    Row* r = wrow(self, "UseTargetOffsetTG");
    if (r == nullptr) return nullptr;
    r->_use_target_offset = 1;
    bump();
    if (dict_set(self, n.use_offset, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_manual_target_offset(PyObject* self, PyObject* offset) {
    if (objects::main_only(self, "set_manual_target_offset") < 0) return nullptr;
    double x, y, z;
    Ref px(PyObject_GetAttrString(offset, "x"));
    Ref py(px ? PyObject_GetAttrString(offset, "y") : nullptr);
    Ref pz(py ? PyObject_GetAttrString(offset, "z") : nullptr);
    if (!pz || as_float(px.get(), &x) < 0 || as_float(py.get(), &y) < 0 ||
        as_float(pz.get(), &z) < 0)
        return nullptr;
    Row* r = wrow(self, "set_manual_target_offset");
    if (r == nullptr) return nullptr;
    r->_manual_target_offset = cb::Vec3{x, y, z};
    r->manual_offset_set = true;
    r->_use_target_offset = 1;
    bump();
    if (dict_set(self, n.manual_offset, nullptr) < 0 || dict_set(self, n.use_offset, nullptr) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* is_using_target_offset(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "is_using_target_offset");
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->_use_target_offset && r->manual_offset_set);
}

// ── Subsystem slots ─────────────────────────────────────────────────────────

// _attach_subsystem(s): the parent ship wired; a powered subsystem joins
// the consumer list in attach order (the pump serves the sensors first).
// NEW: `s`.
PyObject* attach_subsystem(PyObject* self, PyObject* s) {
    if (objects::main_only(self, "_attach_subsystem") < 0) return nullptr;
    if (rrow(self, "_attach_subsystem") == nullptr) return nullptr;  // nothing written
    if (s != Py_None) {
        const int h = has_attr(s, "SetParentShip");
        if (h < 0) return nullptr;
        if (h && ccall_void(s, "SetParentShip", {self}) < 0) return nullptr;
    }
    Ref powered(mod_attr("engine.appc.subsystems", "PoweredSubsystem"));
    if (!powered) return nullptr;
    const int is = PyObject_IsInstance(s, powered.get());
    if (is < 0) return nullptr;
    if (is) {
        Ref cur(consumers_read(self, "_attach_subsystem"));
        if (!cur) return nullptr;
        const int in = PySequence_Contains(cur.get(), s);
        if (in < 0) return nullptr;
        if (!in) {
            Ref list(PySequence_List(cur.get()));
            if (!list || PyList_Append(list.get(), s) < 0 ||
                consumers_write(self, list.get(), "_attach_subsystem") < 0)
                return nullptr;
        }
    }
    return Py_NewRef(s);
}

PyObject* add_powered_consumer(PyObject* self, PyObject* s) {
    Ref r(attach_subsystem(self, s));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

namespace {

// Set<Slot>(s): `self.<slot> = self._attach_subsystem(s)`.
PyObject* set_slot(PyObject* self, Slot slot, PyObject* s, const char* method) {
    if (objects::main_only(self, method) < 0) return nullptr;
    if (rrow(self, method) == nullptr) return nullptr;  // nothing written
    Ref a(attach_subsystem(self, s));
    if (!a || slot_write(self, slot, a.get(), method) < 0) return nullptr;
    Py_RETURN_NONE;
}

}  // namespace

#define SHIP_SLOT(get, set, slot, getname, setname)                                 \
    PyObject* get(PyObject* self, PyObject*) { return slot_value(self, slot, getname); } \
    PyObject* set(PyObject* self, PyObject* s) { return set_slot(self, slot, s, setname); }

SHIP_SLOT(get_sensor, set_sensor, kSensor, "GetSensorSubsystem", "SetSensorSubsystem")
SHIP_SLOT(get_impulse, set_impulse, kImpulse, "GetImpulseEngineSubsystem",
          "SetImpulseEngineSubsystem")
SHIP_SLOT(get_warp, set_warp, kWarp, "GetWarpEngineSubsystem", "SetWarpEngineSubsystem")
SHIP_SLOT(get_torpedo, set_torpedo, kTorpedo, "GetTorpedoSystem", "SetTorpedoSystem")
SHIP_SLOT(get_phaser, set_phaser, kPhaser, "GetPhaserSystem", "SetPhaserSystem")
SHIP_SLOT(get_pulse, set_pulse, kPulse, "GetPulseWeaponSystem", "SetPulseWeaponSystem")
SHIP_SLOT(get_shield, set_shield, kShield, "GetShieldSubsystem", "SetShieldSubsystem")
SHIP_SLOT(get_power, set_power, kPower, "GetPowerSubsystem", "SetPowerSubsystem")
SHIP_SLOT(get_repair, set_repair, kRepair, "GetRepairSubsystem", "SetRepairSubsystem")
SHIP_SLOT(get_cloak, set_cloak, kCloak, "GetCloakingSubsystem", "SetCloakingSubsystem")
SHIP_SLOT(get_hull, set_hull, kHull, "GetHull", "SetHull")
#undef SHIP_SLOT

PyObject* get_tractor(PyObject* self, PyObject*) {
    return slot_value(self, kTractor, "GetTractorBeamSystem");
}

// The tractor is a manual toggle at every alert level: powered on when
// equipped (StartFiring / StopFiring is its on/off).
PyObject* set_tractor(PyObject* self, PyObject* s) {
    Ref r(set_slot(self, kTractor, s, "SetTractorBeamSystem"));
    if (!r) return nullptr;
    Ref t(slot_value(self, kTractor, "SetTractorBeamSystem"));
    if (!t) return nullptr;
    if (t.get() != Py_None) {
        const int h = has_attr(t.get(), "TurnOn");
        if (h < 0) return nullptr;
        if (h && ccall_void(t.get(), "TurnOn", {}) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* get_weapon_system_group(PyObject* self, PyObject* group) {
    auto is = [&](long k) -> int {
        Ref kk(PyLong_FromLong(k));
        return kk ? PyObject_RichCompareBool(group, kk.get(), Py_EQ) : -1;
    };
    int g = is(1);  // WG_PRIMARY
    if (g < 0) return nullptr;
    if (g) {
        // Primary is phasers; a ship with no banks (the Bird of Prey) fires
        // its pulse weapons there.
        Ref phasers(slot_value(self, kPhaser, "GetWeaponSystemGroup"));
        if (!phasers) return nullptr;
        bool no_banks = phasers.get() == Py_None;
        if (!no_banks) {
            Ref nw(ccall(phasers.get(), "GetNumWeapons", {}));
            Ref zero(PyLong_FromLong(0));
            if (!nw || !zero) return nullptr;
            const int e = PyObject_RichCompareBool(nw.get(), zero.get(), Py_EQ);
            if (e < 0) return nullptr;
            no_banks = e != 0;
        }
        if (no_banks) {
            Ref pulse(slot_value(self, kPulse, "GetWeaponSystemGroup"));
            if (!pulse) return nullptr;
            if (pulse.get() != Py_None) {
                Ref nw(ccall(pulse.get(), "GetNumWeapons", {}));
                Ref zero(PyLong_FromLong(0));
                if (!nw || !zero) return nullptr;
                const int gt = PyObject_RichCompareBool(nw.get(), zero.get(), Py_GT);
                if (gt < 0) return nullptr;
                if (gt) return pulse.release();
            }
        }
        return phasers.release();
    }
    const Slot rest[3] = {kTorpedo, kPulse, kTractor};
    for (int i = 0; i < 3; ++i) {
        g = is(2 + i);  // WG_SECONDARY, WG_TERTIARY, WG_TRACTOR
        if (g < 0) return nullptr;
        if (g) return slot_value(self, rest[i], "GetWeaponSystemGroup");
    }
    Py_RETURN_NONE;
}

// Cease fire on every weapon system; each raise-safe.
PyObject* stop_firing_weapons(PyObject* self, PyObject*) {
    // THE MAIN-THREAD RULE first: each StopFiring below refuses off the main
    // thread, and the swallow would drop that refusal (hygiene Task 1b, Mark).
    if (objects::main_only(self, "StopFiringWeapons") < 0) return nullptr;
    const Slot which[4] = {kPhaser, kTorpedo, kPulse, kTractor};
    Ref systems[4];
    for (int i = 0; i < 4; ++i) {
        systems[i].reset(slot_value(self, which[i], "StopFiringWeapons"));
        if (!systems[i]) return nullptr;
    }
    for (Ref& s : systems) {
        if (s.get() == Py_None) continue;
        PyObject* stop = nullptr;
        Ref name(PyUnicode_FromString("StopFiring"));
        if (!name || _PyObject_LookupAttr(s.get(), name.get(), &stop) < 0) return nullptr;
        Ref st(stop);
        if (!st || !PyCallable_Check(st.get())) continue;
        Ref r(ccall(s.get(), "StopFiring", {}));
        if (!r && swallow("StopFiringWeapons") < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* is_trying_to_cloak(PyObject* self, PyObject*) {
    Ref cloak(slot_value(self, kCloak, "IsTryingToCloak"));
    if (!cloak) return nullptr;
    if (cloak.get() == Py_None) return PyLong_FromLong(0);
    Ref r(ccall(cloak.get(), "IsTryingToCloak", {}));
    if (!r) return nullptr;
    const int t = PyObject_IsTrue(r.get());
    if (t < 0) return nullptr;
    return PyLong_FromLong(t ? 1 : 0);
}

PyObject* get_subsystems(PyObject* self, PyObject*) {
    const Row* r = rrow(self, "GetSubsystems");
    if (r == nullptr) return nullptr;
    std::int64_t hs[kSlotCount];
    for (int s = 0; s < kSlotCount; ++s) hs[s] = r->*kSlots[s].field;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (int s = 0; s < kSlotCount; ++s) {
        Ref v(ref_read(self, hs[s], n.slot_keep[s]));
        if (!v) return nullptr;
        if (v.get() != Py_None && PyList_Append(out.get(), v.get()) < 0) return nullptr;
    }
    return out.release();
}

PyObject* get_object_emitters(PyObject* self, PyObject*) {
    Ref e(slot_read(self, n.object_emitters));
    return e ? PySequence_List(e.get()) : nullptr;
}

PyObject* get_subsystem_by_property(PyObject* self, PyObject* prop) {
    Ref subs(get_subsystems(self, nullptr));
    if (!subs) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(subs.get()); ++i) {
        PyObject* sub = PyList_GET_ITEM(subs.get(), i);
        Ref p(ccall(sub, "GetProperty", {}));
        if (!p) return nullptr;
        if (p.get() == prop) return Py_NewRef(sub);
    }
    Py_RETURN_NONE;
}

// ── SetupProperties ─────────────────────────────────────────────────────────

namespace {

// What SetupProperties' passes name, imported at the call (the deleted
// body's function-level imports).
struct Setup {
    Ref ShipProperty, ImpulseEngineProperty, WarpEngineProperty, HullProperty, SensorProperty,
        ShieldProperty, WeaponSystemProperty, TorpedoTubeProperty, PowerProperty,
        RepairSubsystemProperty, CloakingSubsystemProperty, PhaserProperty, PulseWeaponProperty,
        TractorBeamProperty, EngineProperty, ObjectEmitterProperty;
    Ref HullSubsystem, CloakingSubsystem, ShipSubsystem, PhaserBank, PulseWeapon, TractorBeam,
        TorpedoTube, ObjectEmitter, cloak_duration;
    int load() {
        struct {
            Ref* r;
            const char* mod;
            const char* name;
        } want[] = {
            {&ShipProperty, "engine.appc.properties", "ShipProperty"},
            {&ImpulseEngineProperty, "engine.appc.properties", "ImpulseEngineProperty"},
            {&WarpEngineProperty, "engine.appc.properties", "WarpEngineProperty"},
            {&HullProperty, "engine.appc.properties", "HullProperty"},
            {&SensorProperty, "engine.appc.properties", "SensorProperty"},
            {&ShieldProperty, "engine.appc.properties", "ShieldProperty"},
            {&WeaponSystemProperty, "engine.appc.properties", "WeaponSystemProperty"},
            {&TorpedoTubeProperty, "engine.appc.properties", "TorpedoTubeProperty"},
            {&PowerProperty, "engine.appc.properties", "PowerProperty"},
            {&RepairSubsystemProperty, "engine.appc.properties", "RepairSubsystemProperty"},
            {&CloakingSubsystemProperty, "engine.appc.properties", "CloakingSubsystemProperty"},
            {&PhaserProperty, "engine.appc.properties", "PhaserProperty"},
            {&PulseWeaponProperty, "engine.appc.properties", "PulseWeaponProperty"},
            {&TractorBeamProperty, "engine.appc.properties", "TractorBeamProperty"},
            {&EngineProperty, "engine.appc.properties", "EngineProperty"},
            {&ObjectEmitterProperty, "engine.appc.properties", "ObjectEmitterProperty"},
            {&HullSubsystem, "engine.appc.subsystems", "HullSubsystem"},
            {&CloakingSubsystem, "engine.appc.subsystems", "CloakingSubsystem"},
            {&ShipSubsystem, "engine.appc.subsystems", "ShipSubsystem"},
            {&PhaserBank, "engine.appc.subsystems", "PhaserBank"},
            {&PulseWeapon, "engine.appc.subsystems", "PulseWeapon"},
            {&TractorBeam, "engine.appc.subsystems", "TractorBeam"},
            {&TorpedoTube, "engine.appc.subsystems", "TorpedoTube"},
            {&ObjectEmitter, "engine.appc.object_emitter", "ObjectEmitter"},
            {&cloak_duration, "engine.appc.subsystems", "CLOAK_TRANSITION_DURATION"},
        };
        for (auto& w : want) {
            w.r->reset(mod_attr(w.mod, w.name));
            if (!*w.r) return -1;
        }
        return 0;
    }
};

// The property list, a NEW list.
PyObject* property_list(PyObject* self) {
    Ref ps(objects::get_property_set(self, nullptr));
    Ref l(ps ? call_attr(ps.get(), "GetPropertyList", {}) : nullptr);
    return l ? PySequence_List(l.get()) : nullptr;
}

// `n = prop.GetName(); if n: receiver.SetName(n)`.
int copy_name(PyObject* prop, PyObject* recv) {
    if (recv == Py_None) return 0;
    Ref name(ccall(prop, "GetName", {}));
    if (!name) return -1;
    const int t = PyObject_IsTrue(name.get());
    if (t < 0) return -1;
    return t ? ccall_void(recv, "SetName", {name.get()}) : 0;
}

// The deleted _copy_powered_subsystem_fields(prop, subsystem).
int copy_powered(PyObject* prop, PyObject* sub) {
    if (sub == Py_None) return 0;
    if (copy_pair(prop, "GetMaxCondition", sub, "SetMaxCondition") < 0 ||
        copy_pair(prop, "GetTargetable", sub, "SetTargetable") < 0 ||
        copy_pair(prop, "GetNormalPowerPerSecond", sub, "SetNormalPowerPerSecond") < 0 ||
        copy_pair(prop, "GetDisabledPercentage", sub, "SetDisabledPercentage") < 0 ||
        copy_pair(prop, "GetRepairComplexity", sub, "SetRepairComplexity") < 0)
        return -1;
    // 0.0 = "not set": a subsystem with no authored radius keeps its own.
    Ref rad(ccall(prop, "GetRadius", {}));
    if (!rad) return -1;
    const int t = PyObject_IsTrue(rad.get());
    if (t < 0) return -1;
    return t ? ccall_void(sub, "SetRadius", {rad.get()}) : 0;
}

// The seven pairs a hull and an engine pod copy.
int copy_hull_fields(PyObject* prop, PyObject* recv) {
    static const char* const kPairs[7][2] = {
        {"GetMaxCondition", "SetMaxCondition"},
        {"GetCritical", "SetCritical"},
        {"GetTargetable", "SetTargetable"},
        {"GetPrimary", "SetPrimary"},
        {"GetRadius", "SetRadius"},
        {"GetDisabledPercentage", "SetDisabledPercentage"},
        {"GetRepairComplexity", "SetRepairComplexity"},
    };
    for (const auto& p : kPairs)
        if (copy_pair(prop, p[0], recv, p[1]) < 0) return -1;
    return 0;
}

// SetupProperties' pass 4 writes (C runtime phase 2 Task 11c): each value
// into the child weapon's record through the weapon member's own C setter
// (subsystems_native_fns.h: THE MAIN-THREAD RULE first, `float(v)` /
// `int(v)` as the deleted Owned* descriptors took it), never an attribute.
using Setter = PyObject* (*)(PyObject*, PyObject*);

// `child.<member> = conv(prop.<get>())` when that is not None. 0, or -1.
int copy_weapon_field(PyObject* prop, const char* get, PyObject* child, Setter set) {
    Ref v(ccall(prop, get, {}));
    if (!v) return -1;
    if (v.get() == Py_None) return 0;
    Ref r(set(child, v.get()));
    return r ? 0 : -1;
}

namespace ws = dauntless::host::subsystems;

int copy_energy_weapon_fields(PyObject* child, PyObject* prop) {
    if (copy_weapon_field(prop, "GetMaxCharge", child,
                          ws::set_f<&ws::Energy::_max_charge, "SetupProperties">) < 0 ||
        copy_weapon_field(prop, "GetMinFiringCharge", child,
                          ws::set_f<&ws::Energy::_min_firing_charge, "SetupProperties">) < 0 ||
        copy_weapon_field(prop, "GetNormalDischargeRate", child,
                          ws::set_f<&ws::Energy::_normal_discharge_rate, "SetupProperties">) <
            0 ||
        copy_weapon_field(prop, "GetRechargeRate", child,
                          ws::set_f<&ws::Energy::_recharge_rate, "SetupProperties">) < 0)
        return -1;
    // Fresh ships spawn fully charged: `_charge_level = _max_charge`.
    Ref mx(ws::get_f<&ws::Energy::_max_charge>(child, nullptr));
    Ref r(mx ? ws::set_f<&ws::Energy::_charge_level, "SetupProperties">(child, mx.get())
             : nullptr);
    return r ? 0 : -1;
}

int copy_torpedo_tube_fields(PyObject* tube, PyObject* prop) {
    if (copy_weapon_field(prop, "GetImmediateDelay", tube,
                          ws::set_f<&ws::Tube::_immediate_delay, "SetupProperties">) < 0 ||
        copy_weapon_field(prop, "GetReloadDelay", tube,
                          ws::set_f<&ws::Tube::_reload_delay, "SetupProperties">) < 0 ||
        copy_weapon_field(prop, "GetMaxReady", tube,
                          ws::set_i<&ws::Tube::_max_ready, "SetupProperties">) < 0)
        return -1;
    // `_num_ready = _max_ready`, then one reload slot per MaxReady, all
    // loaded (the tube's C _resize_slots: it rebuilds both slot lists, so the
    // deleted OwnedMaxReady's fit at the `_max_ready` write is subsumed).
    Ref mr(ws::get_i<&ws::Tube::_max_ready>(tube, nullptr));
    Ref n(mr ? ws::set_i<&ws::Tube::_num_ready, "SetupProperties">(tube, mr.get()) : nullptr);
    if (!n) return -1;
    Ref r(ccall(tube, "_resize_slots", {}));
    return r ? 0 : -1;
}

// `cls(name)`, NEW.
PyObject* make(PyObject* cls, PyObject* name) { return vcall(cls, {name}); }

// isinstance / exact type.
int isa(PyObject* o, const Ref& cls) { return PyObject_IsInstance(o, cls.get()); }
// A native object whose REAL type is `cls` or a subclass (F3's is_object
// shape), for a gate a record read follows: never PyObject_IsInstance,
// which honours a `__class__` claiming the class (a Mock(spec=PhaserBank)
// has no record, and the record functions reinterpret_cast its memory).
// Checkpoint A sweep A7-X6 (memory safety). No error set.
bool is_native(PyObject* o, const Ref& cls) {
    return PyType_Check(cls.get()) && native_base::check(o) &&
           PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(cls.get()));
}
bool exact(PyObject* o, const Ref& cls) {
    return reinterpret_cast<PyObject*>(Py_TYPE(o)) == cls.get();
}

// A class attribute (ShieldProperty.NUM_SHIELDS, WST_*, EP_*), NEW.
PyObject* cattr(const Ref& cls, const char* name) {
    return PyObject_GetAttrString(cls.get(), name);
}

int pass1(PyObject* self, Setup& k) {
    Ref props(property_list(self));
    if (!props) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(props.get()); ++i) {
        PyObject* prop = PyList_GET_ITEM(props.get(), i);
        Ref hold(Py_NewRef(prop));
        int is;
        if ((is = isa(prop, k.ShipProperty)) != 0) {
            if (is < 0) return -1;
            struct {
                const char* get;
                PyCFunction set;
            } pairs[] = {
                {"GetMass", &objects::set_mass},
                {"GetRotationalInertia", &objects::set_rotational_inertia},
                {"GetGenus", &set_genus},
                {"GetSpecies", &set_species},
                {"GetAffiliation", &set_affiliation},
                {"GetShipName", &set_ship_name},
                {"GetAIString", &set_ai_string},
                {"GetDamageResolution", &set_damage_resolution},
                {"GetModelFilename", &set_model_filename},
                {"GetStationary", &set_stationary},
                {"GetDeathExplosionSound", &set_death_explosion_sound},
            };
            for (auto& p : pairs) {
                Ref v(ccall(prop, p.get, {}));
                if (!v) return -1;
                if (v.get() == Py_None) continue;
                Ref r(p.set(self, v.get()));
                if (!r) return -1;
            }
        } else if ((is = isa(prop, k.ImpulseEngineProperty)) != 0) {
            if (is < 0) return -1;
            Ref ies(slot_value(self, kImpulse, "SetupProperties"));
            if (!ies || copy_powered(prop, ies.get()) < 0) return -1;
            ies.reset(slot_value(self, kImpulse, "SetupProperties"));
            if (!ies) return -1;
            if (ies.get() != Py_None) {
                if (copy_name(prop, ies.get()) < 0 ||
                    ccall_void(ies.get(), "SetProperty", {prop}) < 0 ||
                    copy_pair(prop, "GetMaxSpeed", ies.get(), "SetMaxSpeed") < 0 ||
                    copy_pair(prop, "GetMaxAccel", ies.get(), "SetMaxAccel") < 0 ||
                    copy_pair(prop, "GetMaxAngularVelocity", ies.get(), "SetMaxAngularVelocity") <
                        0 ||
                    copy_pair(prop, "GetMaxAngularAccel", ies.get(), "SetMaxAngularAccel") < 0)
                    return -1;
            }
        } else if ((is = isa(prop, k.WarpEngineProperty)) != 0) {
            if (is < 0) return -1;
            Ref wes(slot_value(self, kWarp, "SetupProperties"));
            if (!wes || copy_powered(prop, wes.get()) < 0) return -1;
            wes.reset(slot_value(self, kWarp, "SetupProperties"));
            if (!wes) return -1;
            if (wes.get() != Py_None &&
                (copy_name(prop, wes.get()) < 0 ||
                 ccall_void(wes.get(), "SetProperty", {prop}) < 0))
                return -1;
        } else if ((is = isa(prop, k.HullProperty)) != 0) {
            if (is < 0) return -1;
            // The FIRST HullProperty is the primary hull (GetHull); more
            // attach as its children.
            Ref hull(slot_value(self, kHull, "SetupProperties"));
            if (!hull) return -1;
            bool bound = false;
            if (hull.get() != Py_None) {
                Ref p(ccall(hull.get(), "GetProperty", {}));
                if (!p) return -1;
                bound = p.get() == prop;
            }
            if (bound) continue;  // a re-run: the primary is bound to it
            Ref receiver(Py_NewRef(Py_None));
            Ref pname(ccall(prop, "GetName", {}));
            if (!pname) return -1;
            if (hull.get() == Py_None) {
                Ref nm(or_default(pname.get(), "Hull"));
                Ref h(nm ? make(k.HullSubsystem.get(), nm.get()) : nullptr);
                if (!h) return -1;
                Ref r(set_hull(self, h.get()));
                if (!r) return -1;
                receiver.reset(slot_value(self, kHull, "SetupProperties"));
                if (!receiver || ccall_void(receiver.get(), "SetProperty", {prop}) < 0) return -1;
            } else {
                Ref child(ccall(hull.get(), "GetChildSubsystem", {pname.get()}));
                if (!child) return -1;
                if (child.get() == Py_None) {
                    Ref nm(or_default(pname.get(), "Bridge"));
                    Ref h(nm ? make(k.HullSubsystem.get(), nm.get()) : nullptr);
                    if (!h || ccall_void(h.get(), "SetProperty", {prop}) < 0 ||
                        ccall_void(hull.get(), "AddChildSubsystem", {h.get()}) < 0)
                        return -1;
                    receiver = std::move(h);
                }
            }
            if (receiver.get() != Py_None && copy_hull_fields(prop, receiver.get()) < 0) return -1;
        } else if ((is = isa(prop, k.SensorProperty)) != 0) {
            if (is < 0) return -1;
            Ref sens(slot_value(self, kSensor, "SetupProperties"));
            if (!sens || copy_powered(prop, sens.get()) < 0) return -1;
            sens.reset(slot_value(self, kSensor, "SetupProperties"));
            if (!sens) return -1;
            if (sens.get() != Py_None) {
                if (copy_name(prop, sens.get()) < 0 ||
                    ccall_void(sens.get(), "SetProperty", {prop}) < 0 ||
                    copy_pair(prop, "GetBaseSensorRange", sens.get(), "SetBaseSensorRange") < 0 ||
                    copy_pair(prop, "GetMaxProbes", sens.get(), "SetMaxProbes") < 0)
                    return -1;
                // BC SetProperty seeds NumProbes from MaxProbes.
                Ref mp(ccall(sens.get(), "GetMaxProbes", {}));
                if (!mp || ccall_void(sens.get(), "SetNumProbes", {mp.get()}) < 0) return -1;
            }
        } else if ((is = isa(prop, k.ShieldProperty)) != 0) {
            if (is < 0) return -1;
            Ref ss(slot_value(self, kShield, "SetupProperties"));
            if (!ss || copy_powered(prop, ss.get()) < 0) return -1;
            ss.reset(slot_value(self, kShield, "SetupProperties"));
            if (!ss) return -1;
            if (ss.get() != Py_None) {
                if (copy_name(prop, ss.get()) < 0 ||
                    ccall_void(ss.get(), "SetProperty", {prop}) < 0)
                    return -1;
                Ref nf(cattr(k.ShieldProperty, "NUM_SHIELDS"));
                Ref faces(nf ? PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyRange_Type),
                                                   nf.get())
                             : nullptr);
                Ref it(faces ? PyObject_GetIter(faces.get()) : nullptr);
                if (!it) return -1;
                while (PyObject* f = PyIter_Next(it.get())) {
                    Ref face(f);
                    Ref mx(ccall(prop, "GetMaxShields", {f}));
                    if (!mx) return -1;
                    if (mx.get() != Py_None && ccall_void(ss.get(), "SetMaxShields", {f, mx.get()}) < 0)
                        return -1;
                    Ref cr(ccall(prop, "GetShieldChargePerSecond", {f}));
                    if (!cr) return -1;
                    if (cr.get() != Py_None &&
                        ccall_void(ss.get(), "SetShieldChargePerSecond", {f, cr.get()}) < 0)
                        return -1;
                }
                if (PyErr_Occurred()) return -1;
            }
        } else if ((is = isa(prop, k.WeaponSystemProperty)) != 0) {
            if (is < 0) return -1;
            Ref wst(ccall(prop, "GetWeaponSystemType", {}));
            if (!wst) return -1;
            Ref receiver(Py_NewRef(Py_None));
            if (wst.get() != Py_None) {
                const struct {
                    const char* name;
                    Slot slot;
                } map[] = {{"WST_PHASER", kPhaser},
                           {"WST_TORPEDO", kTorpedo},
                           {"WST_PULSE", kPulse},
                           {"WST_TRACTOR", kTractor}};
                // The deleted dict literal: a later equal key wins.
                for (const auto& m : map) {
                    Ref c(cattr(k.WeaponSystemProperty, m.name));
                    if (!c) return -1;
                    const int eq = PyObject_RichCompareBool(wst.get(), c.get(), Py_EQ);
                    if (eq < 0) return -1;
                    if (eq) {
                        receiver.reset(slot_value(self, m.slot, "SetupProperties"));
                        if (!receiver) return -1;
                    }
                }
            }
            if (receiver.get() == Py_None) continue;
            PyObject* rv = receiver.get();
            if (copy_name(prop, rv) < 0 || copy_powered(prop, rv) < 0 ||
                ccall_void(rv, "SetProperty", {prop}) < 0)
                return -1;
            if (ccall_void(rv, "SetWeaponSystemType", {wst.get()}) < 0) return -1;
            const int h = has_attr(rv, "SetSingleFire");
            if (h < 0) return -1;
            if (h && copy_pair(prop, "GetSingleFire", rv, "SetSingleFire") < 0) return -1;
            Ref ph(cattr(k.WeaponSystemProperty, "WST_PHASER"));
            if (!ph) return -1;
            const int eq = PyObject_RichCompareBool(wst.get(), ph.get(), Py_EQ);
            if (eq < 0) return -1;
            if (eq && copy_pair(prop, "GetAimedWeapon", rv, "SetAimedWeapon") < 0) return -1;
        } else if ((is = isa(prop, k.PowerProperty)) != 0) {
            if (is < 0) return -1;
            Ref ps(slot_value(self, kPower, "SetupProperties"));
            if (!ps) return -1;
            if (ps.get() == Py_None) continue;
            if (copy_name(prop, ps.get()) < 0 || ccall_void(ps.get(), "SetProperty", {prop}) < 0 ||
                copy_pair(prop, "GetMaxCondition", ps.get(), "SetMaxCondition") < 0 ||
                copy_pair(prop, "GetTargetable", ps.get(), "SetTargetable") < 0)
                return -1;
            // The battery pools seeded full (a fresh ship can fire at once).
            const char* const pools[2][2] = {
                {"GetMainBatteryLimit", "SetMainBatteryPower"},
                {"GetBackupBatteryLimit", "SetBackupBatteryPower"}};
            for (const auto& p : pools) {
                Ref v(ccall(prop, p[0], {}));
                if (!v) return -1;
                if (v.get() == Py_None) continue;
                Ref f(PyNumber_Float(v.get()));
                if (!f || ccall_void(ps.get(), p[1], {f.get()}) < 0) return -1;
            }
        } else if ((is = isa(prop, k.RepairSubsystemProperty)) != 0) {
            if (is < 0) return -1;
            Ref rs(slot_value(self, kRepair, "SetupProperties"));
            if (!rs) return -1;
            if (rs.get() == Py_None) continue;
            if (copy_name(prop, rs.get()) < 0 || copy_powered(prop, rs.get()) < 0 ||
                ccall_void(rs.get(), "SetProperty", {prop}) < 0)
                return -1;
        } else if ((is = isa(prop, k.CloakingSubsystemProperty)) != 0) {
            if (is < 0) return -1;
            // Create-on-demand; a re-run reuses the device bound to it.
            Ref cl(slot_value(self, kCloak, "SetupProperties"));
            if (!cl) return -1;
            bool fresh = cl.get() == Py_None;
            if (!fresh) {
                Ref p(ccall(cl.get(), "GetProperty", {}));
                if (!p) return -1;
                fresh = p.get() != prop;
            }
            if (fresh) {
                Ref pname(ccall(prop, "GetName", {}));
                Ref nm(pname ? or_default(pname.get(), "Cloaking Device") : nullptr);
                cl.reset(nm ? make(k.CloakingSubsystem.get(), nm.get()) : nullptr);
                if (!cl) return -1;
                Ref r(set_cloak(self, cl.get()));
                if (!r) return -1;
            }
            if (copy_name(prop, cl.get()) < 0 || copy_powered(prop, cl.get()) < 0 ||
                ccall_void(cl.get(), "SetProperty", {prop}) < 0)
                return -1;
            // CloakStrength -> transition duration: 100 = the canonical
            // length, inversely with strength.
            Ref strength(ccall(prop, "GetCloakStrength", {}));
            if (!strength) return -1;
            if (strength.get() != Py_None) {
                double s, base;
                if (as_float(strength.get(), &s) < 0) return -1;
                if (s > 0.0) {
                    if (as_float(k.cloak_duration.get(), &base) < 0) return -1;
                    Ref d(PyFloat_FromDouble(base * 100.0 / s));
                    if (!d) return -1;
                    Ref r(subsystems::cl_set_transition_duration(cl.get(), d.get()));
                    if (!r) return -1;
                }
            }
        }
    }
    return 0;
}

// Pass 2: one torpedo ammo type per DECLARED ammo slot (idempotent).
int pass2(PyObject* self, Setup& k) {
    Ref ts(slot_value(self, kTorpedo, "SetupProperties"));
    if (!ts) return -1;
    if (ts.get() == Py_None) return 0;
    Ref na(ccall(ts.get(), "GetNumAmmoTypes", {}));
    Ref zero(PyLong_FromLong(0));
    if (!na || !zero) return -1;
    const int empty = PyObject_RichCompareBool(na.get(), zero.get(), Py_EQ);
    if (empty <= 0) return empty;
    Ref props(property_list(self));
    if (!props) return -1;
    long tubes = 0;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(props.get()); ++i) {
        const int is = isa(PyList_GET_ITEM(props.get(), i), k.TorpedoTubeProperty);
        if (is < 0) return -1;
        tubes += is;
    }
    Ref ts_prop(ccall(ts.get(), "GetProperty", {}));
    if (!ts_prop) return -1;
    Ref declared(ts_prop.get() != Py_None ? ccall(ts_prop.get(), "GetNumAmmoTypes", {})
                                          : Py_NewRef(Py_None));
    if (!declared) return -1;
    int fall = PyObject_Not(declared.get());
    if (fall < 0) return -1;
    if (!fall) {
        fall = PyObject_RichCompareBool(declared.get(), zero.get(), Py_LE);
        if (fall < 0) return -1;
    }
    if (fall) declared.reset(PyLong_FromLong(tubes > 0 ? 1 : 0));
    Ref range(declared ? PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyRange_Type),
                                             declared.get())
                       : nullptr);
    Ref it(range ? PyObject_GetIter(range.get()) : nullptr);
    if (!it) return -1;
    while (PyObject* s = PyIter_Next(it.get())) {
        Ref slot(s);
        Ref ammo(resolve_torpedo_ammo(ts_prop.get(), s));
        if (!ammo || ccall_void(ts.get(), "AddAmmoType", {ammo.get()}) < 0) return -1;
    }
    return PyErr_Occurred() ? -1 : 0;
}

// Pass 3: the slots the hardpoint never claimed dropped (no attach).
int pass3(PyObject* self) {
    for (int s = kSensor; s <= kRepair; ++s) {
        Ref sub(slot_value(self, static_cast<Slot>(s), "SetupProperties"));
        if (!sub) return -1;
        if (sub.get() == Py_None) continue;
        Ref p(ccall(sub.get(), "GetProperty", {}));
        if (!p) return -1;
        if (p.get() == Py_None &&
            slot_write(self, static_cast<Slot>(s), Py_None, "SetupProperties") < 0)
            return -1;
    }
    return 0;
}

// Pass 4: the child weapons, under their parent system (idempotent).
int pass4(PyObject* self, Setup& k) {
    struct Dispatch {
        Ref* prop_cls;
        Slot parent;
        Ref* child_cls;
        bool seeded;
    } dispatch[] = {
        {&k.PhaserProperty, kPhaser, &k.PhaserBank, false},
        {&k.PulseWeaponProperty, kPulse, &k.PulseWeapon, false},
        {&k.TractorBeamProperty, kTractor, &k.TractorBeam, false},
        {&k.TorpedoTubeProperty, kTorpedo, &k.TorpedoTube, false},
    };
    Ref zero(PyLong_FromLong(0));
    if (!zero) return -1;
    for (Dispatch& d : dispatch) {
        Ref p(slot_value(self, d.parent, "SetupProperties"));
        if (!p) return -1;
        if (p.get() == Py_None) continue;
        Ref nc(ccall(p.get(), "GetNumChildSubsystems", {}));
        if (!nc) return -1;
        const int gt = PyObject_RichCompareBool(nc.get(), zero.get(), Py_GT);
        if (gt < 0) return -1;
        d.seeded = gt != 0;
    }
    Ref props(property_list(self));
    if (!props) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(props.get()); ++i) {
        PyObject* prop = PyList_GET_ITEM(props.get(), i);
        Ref hold(Py_NewRef(prop));
        for (Dispatch& d : dispatch) {
            if (!exact(prop, *d.prop_cls)) continue;
            if (d.seeded) break;
            Ref parent(slot_value(self, d.parent, "SetupProperties"));
            if (!parent) return -1;
            if (parent.get() == Py_None) break;  // scrubbed: an orphan property
            Ref pname(ccall(prop, "GetName", {}));
            Ref nm(pname ? or_default(pname.get(), "") : nullptr);
            Ref child(nm ? make(d.child_cls->get(), nm.get()) : nullptr);
            if (!child || ccall_void(child.get(), "SetProperty", {prop}) < 0 ||
                copy_pair(prop, "GetMaxCondition", child.get(), "SetMaxCondition") < 0 ||
                copy_pair(prop, "GetTargetable", child.get(), "SetTargetable") < 0)
                return -1;
            // The writes go into the child's record: by its REAL type
            // (is_native; A7-X6). A lookalike gets none.
            if (is_native(child.get(), k.PhaserBank)) {
                if (copy_energy_weapon_fields(child.get(), prop) < 0) return -1;
            } else if (is_native(child.get(), k.PulseWeapon)) {
                if (copy_energy_weapon_fields(child.get(), prop) < 0 ||
                    copy_weapon_field(prop, "GetCooldownTime", child.get(),
                                      ws::set_f<&ws::Pulse::_cooldown_time, "SetupProperties">) <
                        0)
                    return -1;
            } else if (is_native(child.get(), k.TractorBeam)) {
                if (copy_energy_weapon_fields(child.get(), prop) < 0) return -1;
            } else if (is_native(child.get(), k.TorpedoTube)) {
                if (copy_torpedo_tube_fields(child.get(), prop) < 0) return -1;
            }
            if (ccall_void(parent.get(), "AddChildSubsystem", {child.get()}) < 0) return -1;
            break;
        }
    }
    return 0;
}

// Pass 5: the engine pods under their powered aggregator (idempotent).
int pass5(PyObject* self, Setup& k) {
    Ref ep_imp(cattr(k.EngineProperty, "EP_IMPULSE"));
    Ref ep_warp(ep_imp ? cattr(k.EngineProperty, "EP_WARP") : nullptr);
    if (!ep_warp) return -1;
    Ref parents[2] = {Ref(slot_value(self, kImpulse, "SetupProperties")),
                      Ref(slot_value(self, kWarp, "SetupProperties"))};
    if (!parents[0] || !parents[1]) return -1;
    Ref zero(PyLong_FromLong(0));
    if (!zero) return -1;
    std::vector<PyObject*> seeded;
    for (Ref& p : parents) {
        if (p.get() == Py_None) continue;
        Ref nc(ccall(p.get(), "GetNumChildSubsystems", {}));
        if (!nc) return -1;
        const int gt = PyObject_RichCompareBool(nc.get(), zero.get(), Py_GT);
        if (gt < 0) return -1;
        if (gt) seeded.push_back(p.get());
    }
    Ref props(property_list(self));
    if (!props) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(props.get()); ++i) {
        PyObject* prop = PyList_GET_ITEM(props.get(), i);
        Ref hold(Py_NewRef(prop));
        if (!exact(prop, k.EngineProperty)) continue;
        Ref type(ccall(prop, "GetEngineType", {}));
        if (!type) return -1;
        // The deleted dict lookup {EP_IMPULSE: ies, EP_WARP: wes}.get(type).
        PyObject* parent = Py_None;
        const int hi = PyObject_RichCompareBool(type.get(), ep_imp.get(), Py_EQ);
        if (hi < 0) return -1;
        const int hw = PyObject_RichCompareBool(type.get(), ep_warp.get(), Py_EQ);
        if (hw < 0) return -1;
        if (hw) parent = parents[1].get();
        else if (hi) parent = parents[0].get();
        if (parent == Py_None) continue;
        bool done = false;
        for (PyObject* s : seeded) done = done || s == parent;
        if (done) continue;
        Ref pname(ccall(prop, "GetName", {}));
        Ref nm(pname ? or_default(pname.get(), "") : nullptr);
        Ref pod(nm ? make(k.ShipSubsystem.get(), nm.get()) : nullptr);
        if (!pod || ccall_void(pod.get(), "SetProperty", {prop}) < 0 ||
            copy_hull_fields(prop, pod.get()) < 0 ||
            ccall_void(parent, "AddChildSubsystem", {pod.get()}) < 0)
            return -1;
    }
    return 0;
}

// Pass 6: the object emitters (shuttle bay, probe launcher), idempotent by
// name.
int pass6(PyObject* self, Setup& k) {
    Ref emitters(slot_read(self, n.object_emitters));
    if (!emitters) return -1;
    Ref existing(PySet_New(nullptr));
    Ref it(existing ? PyObject_GetIter(emitters.get()) : nullptr);
    if (!it) return -1;
    while (PyObject* e = PyIter_Next(it.get())) {
        Ref em(e);
        // As native code calls it (T20 slice 20-Xb; the 20-L carry): the
        // emitter's installed C GetName, else (CC-7 census: ObjectEmitter,
        // engine/appc/object_emitter.py, is a plain class, no App class on
        // its MRO) its attribute.
        Ref name(ccall(e, "GetName", {}));
        if (!name || PySet_Add(existing.get(), name.get()) < 0) return -1;
    }
    if (PyErr_Occurred()) return -1;
    Ref props(property_list(self));
    if (!props) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(props.get()); ++i) {
        PyObject* prop = PyList_GET_ITEM(props.get(), i);
        Ref hold(Py_NewRef(prop));
        const int is = isa(prop, k.ObjectEmitterProperty);
        if (is < 0) return -1;
        if (!is) continue;
        Ref pname(ccall(prop, "GetName", {}));
        Ref nm(pname ? or_default(pname.get(), "") : nullptr);
        if (!nm) return -1;
        const int has = PySet_Contains(existing.get(), nm.get());
        if (has < 0) return -1;
        if (has) continue;
        Ref emitter(vcall(k.ObjectEmitter.get(), {prop}));
        if (!emitter) return -1;
        Ref r(call_attr(emitter.get(), "SetParentShip", {self}));
        if (!r) return -1;
        Ref list(slot_read(self, n.object_emitters));
        if (!list) return -1;
        Ref r2(call_attr(list.get(), "append", {emitter.get()}));
        if (!r2) return -1;
        Ref pname2(ccall(prop, "GetName", {}));
        Ref nm2(pname2 ? or_default(pname2.get(), "") : nullptr);
        if (!nm2 || PySet_Add(existing.get(), nm2.get()) < 0) return -1;
    }
    return 0;
}

}  // namespace

PyObject* setup_properties(PyObject* self, PyObject*) {
    if (objects::main_only(self, "SetupProperties") < 0) return nullptr;
    if (rrow(self, "SetupProperties") == nullptr) return nullptr;
    Setup k;
    if (k.load() < 0) return nullptr;
    if (pass1(self, k) < 0 || pass2(self, k) < 0 || pass3(self) < 0 || pass4(self, k) < 0 ||
        pass5(self, k) < 0 || pass6(self, k) < 0)
        return nullptr;
    // The alert level a ship spawns with reaches the subsystems that now
    // exist (bible §13 N2).
    Ref level(get_alert_level(self, nullptr));
    if (!level) return nullptr;
    Ref r(set_alert_level(self, level.get()));
    if (!r) return nullptr;
    // Genus GENUS_ASTEROID -> a rock (rocks_native.h MAYBE BECOME); then
    // whether the hull has posed parts (part_slots.h's push; T20 slice 20-I3a).
    if (rocks::maybe_become_rock(self) < 0 || part_slots::push_posed_c(self) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

// py_refresh_refs(obj) as native code calls it (row_register.h's push_all; T20 slice
// 20-Z): 0, or -1 with the error.
int refresh_refs_c(PyObject* o) {
    try {
        PyObject* r = py_refresh_refs(nullptr, o);
        if (r == nullptr) return -1;
        Py_DECREF(r);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace dauntless::host::ships
