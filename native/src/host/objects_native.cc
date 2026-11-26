// native/src/host/objects_native.cc -- see objects_native.h.
//
// The deleted Python (engine/appc/objects.py before C runtime phase 2 Task
// 8) is this file's specification, body for body: each conversion is the
// builtin the body called (PyNumber_Float for float(), PyObject_IsTrue for
// bool(), PyNumber_Long for int(), PyObject_Str for str()), made in the
// body's order; each value lands where the body's read would have found it.
// The floats here (AlignToVectors, RandomOrientation, LineCollides,
// GetRandomPointOnModel) are on the exact-FP list (-ffp-contract=off), so
// they round as Python's.
#include "objects_native.h"
#include "ai_teardown_native.h"
#include "countdown_walks.h"
#include "callout.h"
#include "cxx_errors.h"
#include "damage_queues.h"
#include "event_bus.h"
#include "game_rng.h"
#include "is_type_of.h"
#include "method_table.h"
#include "presentation_rng.h"
#include "set_index.h"
#include "tick_queues.h"
#include "torpedoes_native.h"
#include "debris_chunks.h"
#include "dev_log.h"
#include "ships_native.h"

#include "instance_dict.h"
#include "object_ids.h"
#include "subsystems_native.h"

#include "getters_internal.h"  // get_world_location, get_radius, read_xform, exact_handle
#include "native_base.h"
#include "store_offmain.h"

#include "dauntless/combat/nebula_density.h"
#include "dauntless/transform_store.h"
#include "refusals.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <initializer_list>
#include <cstdint>
#include <cstring>
#include <functional>
#include <exception>
#include <string>
#include <string_view>
#include <stdexcept>
#include <vector>

namespace dauntless::host::objects {
namespace {

namespace cb = dauntless::combat;
namespace mg = dauntless::host::method_getters::detail;
namespace so = dauntless::host::store_offmain;

// ── Held objects ────────────────────────────────────────────────────────────

PyObject* g_object_cls = nullptr;  // ObjectClass (object_install)
PyObject* g_group_cls = nullptr;   // ObjectGroup (object_install)
PyObject* g_damageable_cls = nullptr;  // DamageableObject (object_install)

// Interned names (install()).
struct Names {
    PyObject *name, *display_name, *script, *keep, *property_set, *names, *event_flags,
        *default_flags, *info, *x, *y, *z, *as_tuple, *get_name, *get_object, *anchor,
        *GROUP_CHANGED, *setdefault, *update, *discard, *add, *pop, *get, *values, *union_,
        *GetObjID, *sets;
} n{};

PyObject* intern(const char* s) { return PyUnicode_InternFromString(s); }

// `module.attr` / `module.fn(*args)`, NEW, read at each call (callout.h).
using callout::call_mod;
using callout::mod_attr;

// call_mod for a body that discards the result: None, or nullptr.
PyObject* call_mod_none(const char* module, const char* fn,
                        std::initializer_list<PyObject*> args) {
    PyObject* r = call_mod(module, fn, args);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    Py_RETURN_NONE;
}

// `obj.meth(*args)`, a NEW reference.
PyObject* call_meth(PyObject* obj, const char* meth, std::initializer_list<PyObject*> args) {
    PyObject* f = PyObject_GetAttrString(obj, meth);
    if (f == nullptr) return nullptr;
    std::vector<PyObject*> v(args);
    PyObject* r = PyObject_Vectorcall(f, v.data(), v.size(), nullptr);
    Py_DECREF(f);
    return r;
}

int call_meth_void(PyObject* obj, const char* meth, std::initializer_list<PyObject*> args) {
    PyObject* r = call_meth(obj, meth, args);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (method_table.h THE RULE;
// checkpoint A sweep A8c-4): the C function of the first App class on
// obj's MRO that declares `name`, else (none does: a test double) the
// attribute. A patch or a subclass override is seen by Python callers only.
// NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    PyObject* pyname = PyUnicode_InternFromString(name);
    if (pyname == nullptr) return nullptr;
    PyObject* r = method_table::call_native(obj, name, pyname, args.begin(),
                                            static_cast<Py_ssize_t>(args.size()));
    Py_DECREF(pyname);
    return r;
}

// No keyword is accepted (the deleted methods took none by keyword where the
// SDK passes none): TypeError naming the first.
bool no_kwargs(const char* qual, PyObject* kwnames) {
    if (kwnames == nullptr || PyTuple_GET_SIZE(kwnames) == 0) return true;
    PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", qual,
                 PyTuple_GET_ITEM(kwnames, 0));
    return false;
}

bool nargs_is(const char* qual, Py_ssize_t nargs, Py_ssize_t lo, Py_ssize_t hi) {
    if (nargs >= lo && nargs <= hi) return true;
    if (lo == hi)
        PyErr_Format(PyExc_TypeError, "%s() takes %zd positional arguments but %zd were given",
                     qual, lo + 1, nargs + 1);
    else
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from %zd to %zd positional arguments but %zd were given", qual,
                     lo + 1, hi + 1, nargs + 1);
    return false;
}

// float(v) as a double: 0, or -1 with float()'s error.
int as_float(PyObject* v, double* out) {
    PyObject* f = PyNumber_Float(v);
    if (f == nullptr) return -1;
    *out = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 0;
}

// float(getattr(o, a)): 0, or -1.
int attr_float(PyObject* o, PyObject* a, double* out) {
    PyObject* v = PyObject_GetAttr(o, a);
    if (v == nullptr) return -1;
    const int rc = as_float(v, out);
    Py_DECREF(v);
    return rc;
}

bool unheld() {
    return PyErr_ExceptionMatches(PyExc_TypeError) || PyErr_ExceptionMatches(PyExc_ValueError);
}

PyObject* tgpoint3(double x, double y, double z) {
    return ::make_point_nothrow(x, y, z);
}

// ── The record ──────────────────────────────────────────────────────────────

cb::Mirror& mirror() { return cb::mirror(); }

native_base::Object* base(PyObject* o) { return reinterpret_cast<native_base::Object*>(o); }

bool has_row(PyObject* self) {
    const std::int64_t h = base(self)->h;
    return h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object));
}

// `self`'s record, made (parked, every family default) when it has none (a
// subclass whose __init__ never reached ObjectClass's); nullptr with
// ValueError for a stale handle (a row freed behind a live object: tests).
cb::ObjectRow* rec(PyObject* self) {
    native_base::Object* b = base(self);
    if (has_row(self)) {
        cb::ObjectRow* r = mirror().object_mut(b->h);
        if (r == nullptr)
            PyErr_Format(PyExc_ValueError, "%.200s's Object row %lld is gone (a stale handle)",
                         Py_TYPE(self)->tp_name, static_cast<long long>(b->h));
        return r;
    }
    if (b->parked == nullptr) {
        try {
            b->parked = new cb::ObjectRow();
        } catch (const std::bad_alloc&) {
            PyErr_NoMemory();
            return nullptr;
        }
        // The family default the struct's 0.0 does not carry: object_init
        // writes LIFETIME_UNSET, and 0.0 would read IsDying() == 1.
        b->parked->_life_time = 1.0e30;  // objects.LIFETIME_UNSET
    }
    return b->parked;
}

// A write of a value a kernel reads: the record, or nullptr (a stale handle,
// or THE COMPUTE TRIPWIRE while a released compute runs). `done()` after.
struct Write {
    cb::ObjectRow* r = nullptr;
    bool row = false;
    void done() const {
        if (row) mirror().bump_epoch();
    }
};

// THE MAIN-THREAD RULE (Task 8 fix round 1; Stage 11+12 A2-1 / AB-2, as
// Task 7's templates): an object's record is read by the kernels, which a
// released compute runs on other threads, so a write to it -- and its
// making in object_init -- happens on the main thread only. Checked FIRST,
// before anything is written: off the main thread RuntimeError
// "<Class>.<method>: ..." and nothing changed (the deleted owned
// descriptors queued such a write; no engine caller makes one). `method`
// may be qualified ("ObjectClass.SetRadius"): its last part is named. 0, or
// -1 with the error.
int refuse_off_main(PyObject* self, const char* method) {
    const int main = so::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    if (const char* dot = std::strrchr(method, '.')) method = dot + 1;
    PyObject* cls = PyType_GetName(Py_TYPE(self));
    if (cls == nullptr) return -1;
    PyErr_Format(PyExc_RuntimeError,
                 "%U.%s: an object's record is written on the main thread only "
                 "(the main thread); nothing was written",
                 cls, method);
    Py_DECREF(cls);
    return -1;
}

// THE MAIN-THREAD RULE, then the record: no tripwire and no epoch bump
// here. nullptr with the error. Most callers write a member no kernel
// reads (the flags, the inertia, the visible-damage modifiers). Two write
// a field the kernels do read, and bump the epoch themselves when the
// object has a row: py_refresh_containing_set (_containing_set) and
// py_mark_deleted (obj_deleted).
cb::ObjectRow* mrec(PyObject* self, const char* method) {
    if (refuse_off_main(self, method) < 0) return nullptr;
    return rec(self);
}

bool wrec(PyObject* self, Write* w, const char* what) {
    if (refuse_off_main(self, what) < 0) return false;  // first: nothing written
    w->row = has_row(self);
    if (w->row) {
        try {
            cb::refuse_during_compute(what);
        } catch (const std::logic_error& e) {
            PyErr_SetString(PyExc_RuntimeError, e.what());
            return false;
        }
    }
    w->r = rec(self);
    return w->r != nullptr;
}

// Is `o` an ObjectClass? 1, 0 (never an error). Its REAL type decides --
// a native object whose type is ObjectClass or a subclass -- never
// PyObject_IsInstance, which honours a `__class__` that claims the class
// or a metaclass `__instancecheck__`: such an object (a Mock(spec=Planet))
// has no record, and every caller reads one through rec() (a
// reinterpret_cast of its memory). OVR-1 fix round 1 F3 (Ruling OVR-16,
// memory safety). A real object whose `__class__` is reassigned to
// another ObjectClass (reclassify) changes Py_TYPE, so it stays one.
int is_object(PyObject* o) {
    if (g_object_cls == nullptr || !PyType_Check(g_object_cls)) return 0;
    return native_base::check(o) &&
                   PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(g_object_cls))
               ? 1
               : 0;
}

// The family's fields a kernel reads (the row's) and the members, copied.
void copy_family(const cb::ObjectRow& f, cb::ObjectRow& t) {
    t._hidden = f._hidden;
    // The rock flag (rocks_native.h THE FLAG; C runtime phase 2 Task 12).
    t.is_rock = f.is_rock;
    t._radius = f._radius;
    t._scale = f._scale;
    t._containing_set = f._containing_set;
    t._velocity = f._velocity;
    t._velocity_state = f._velocity_state;
    t._mass = f._mass;
    t._angular_velocity = f._angular_velocity;
    t._angular_velocity_state = f._angular_velocity_state;
    t._angular_space = f._angular_space;
    t._angular_space_set = f._angular_space_set;
    t._static = f._static;
    t._dead = f._dead;
    t._dying = f._dying;
    t._life_time = f._life_time;
    t._splash_damage = f._splash_damage;
    t._splash_damage_radius = f._splash_damage_radius;
    t.obj_deleted = f.obj_deleted;
    t.members = f.members;
    // The ship's row-backed scalars (Task 13 fix round 1): object_init's
    // defaults reach a row made after it (a ship built before configure()).
    // Its references are re-derived from their keeps when the row is made
    // (the bridge's hand-back and push, until Task 20), never copied: a
    // parked handle can be stale.
    t._hurtable = f._hurtable;
    t._invincible = f._invincible;
    t._stationary = f._stationary;
    t.alert_level = f.alert_level;
    t._use_target_offset = f._use_target_offset;
    t.manual_offset_set = f.manual_offset_set;
    t._manual_target_offset = f._manual_target_offset;
    // A ship's nebula sensor scale (nebula_sensor.h, Task 16).
    t.nebula_sensor_saved = f.nebula_sensor_saved;
    t.nebula_sensor_base = f.nebula_sensor_base;
    // (Its in-system warp flight's presence is not copied: unpark derives
    // it from the flight in the instance dict, travel_native.h.)
    // Its articulation state (articulation_native.h, Task 16; the leaf is
    // a member, its row id re-derived at unpark).
    t.art = f.art;
    // Its motion record members no descriptor carries since T20 slice
    // 20-M1 (the speed record, the setpoints, the turn goal and its flag;
    // ship_motion_native.h): a row made after the record keeps them, as the
    // deleted descriptors' hand-back and push did.
    t._current_speed = f._current_speed;
    t._speed_setpoint = f._speed_setpoint;
    t._target_angular_velocity_setpoint = f._target_angular_velocity_setpoint;
    t._target_angular_velocity_setpoint_state = f._target_angular_velocity_setpoint_state;
    t._turn_goal = f._turn_goal;
    t.turn_goal_owns_setpoint = f.turn_goal_owns_setpoint;
    // ... and since T20 slice 20-M2 (the body rate, the drift snapshot, the
    // keyboard turn fraction, the law's velocity vector and its commanded
    // acceleration).
    t._current_angular_velocity = f._current_angular_velocity;
    t._current_angular_velocity_state = f._current_angular_velocity_state;
    t._drift_velocity = f._drift_velocity;
    t._drift_velocity_state = f._drift_velocity_state;
    t._target_angular_velocity_fraction = f._target_angular_velocity_fraction;
    t._target_angular_velocity_fraction_state = f._target_angular_velocity_fraction_state;
    t._motion_vel = f._motion_vel;
    t._acceleration = f._acceleration;
    // The cached shield hull box and the AI roster's due stamp (20-M2).
    t._shield_hull_box_center = f._shield_hull_box_center;
    t._shield_hull_box_half = f._shield_hull_box_half;
    t.hull_box_set = f.hull_box_set;
    t.ai_next_walk_due = f.ai_next_walk_due;
    // A MetaNebula's spheres, damage, fbm dials and seed (T20 slice 20-NC:
    // no descriptor hands them back at a drop any more).
    t.spheres = f.spheres;
    t._damage = f._damage;
    t._fbm = f._fbm;
    t.fbm_set = f.fbm_set;
    t._seed = f._seed;
    t.seed_set = f.seed_set;
}

// The set handle `set` is named by in a row: its Set row's handle, -2 for a
// set with no row (REF_UNREPRESENTABLE: the keep answers), -1 for None.
std::int64_t set_ref(PyObject* set) {
    if (set == Py_None || set == nullptr) return -1;
    const std::int64_t h = native_base::handle_of(set, cb::Kind::Set);
    return h >= 0 ? h : -2;
}

// ── Events (App.g_kEventManager read at each post; the C AddEvent) ────────

// evt = App.<create>(); evt.SetEventType(App.<et>): a NEW reference (*app
// too), or nullptr.
PyObject* new_event(const char* create, const char* et, PyObject** app) {
    *app = PyImport_ImportModule("App");
    if (*app == nullptr) return nullptr;
    PyObject* evt = call_meth(*app, create, {});
    if (evt == nullptr) {
        Py_CLEAR(*app);
        return nullptr;
    }
    PyObject* t = PyObject_GetAttrString(*app, et);
    const int rc = t == nullptr ? -1 : call_meth_void(evt, "SetEventType", {t});
    Py_XDECREF(t);
    if (rc < 0) {
        Py_DECREF(evt);
        Py_CLEAR(*app);
        return nullptr;
    }
    return evt;
}

// App.g_kEventManager.AddEvent(evt), the C function (event_bus.h post;
// Ruling OVR-1): 0, or -1.
int add_event(PyObject* app, PyObject* evt) {
    PyObject* em = PyObject_GetAttrString(app, "g_kEventManager");
    if (em == nullptr) return -1;
    PyObject* r = event_bus::post(em, evt);
    Py_DECREF(em);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// The guarded posts' except branch: App.g_kEventManager.
// The raised exception, normalised with its traceback on it (what an
// `except` clause holds), taken off the thread: NEW, never nullptr while one
// is set.
PyObject* take_raised() {
    PyObject *t, *e, *tb;
    PyErr_Fetch(&t, &e, &tb);
    PyErr_NormalizeException(&t, &e, &tb);
    if (tb != nullptr && e != nullptr) PyException_SetTraceback(e, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    return e;
}

// _log_broadcast_failure(text, evt) with `exc` (take_raised's, the post's
// exception) as the exception being handled for the call, so its
// traceback.print_exc prints the handler's traceback, not `NoneType: None`
// (checkpoint A sweep 8f-1); the handled exception is restored after.
// 0, or -1.
int log_broadcast_failure(PyObject* app, PyObject* text, PyObject* evt, PyObject* exc) {
    PyObject* em = PyObject_GetAttrString(app, "g_kEventManager");
    if (em == nullptr) return -1;
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(exc);
    const int rc = call_meth_void(em, "_log_broadcast_failure", {text, evt});
    // Not an exact inverse in one corner: PyErr_GetHandledException answers
    // the topmost NON-EMPTY exc_info item, PyErr_SetHandledException writes
    // the TOP item, so a handled exception of an outer item (an enclosing
    // generator's) is left on the top item too. sys.exception() answers the
    // same object either way (A6-1 fix round 1, M3).
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    Py_DECREF(em);
    return rc;
}

// A raised Exception (not a BaseException): 1 matched (left set), 0 not.
bool exception_raised() { return PyErr_ExceptionMatches(PyExc_Exception); }

// ── The transform store's writes (the facade's set_position / set_rotation)

// `self._xform`'s handle: 1 with *i, *g; 0 for a handle that is not an exact
// (int, int) (*x the value, NEW: the facade call takes it); -1.
int xform(PyObject* self, std::uint32_t* i, std::uint32_t* g, PyObject** x) {
    *x = mg::read_xform(self);
    if (*x == nullptr) return -1;
    if (mg::exact_handle(*x, i, g)) {
        Py_CLEAR(*x);
        return 1;
    }
    return 0;
}

int main_thread() { return so::on_main_thread(); }

// ── THE FACADE'S HANDLE (checkpoint A sweep A8c-4, M21; OD-C6) ──────────
// A `_xform` that is no exact (int, int) handle once went through
// `transform_store.get_store().set_position(*xf, x, y, z)` (set_rotation
// alike), looked up by name. It is now read here, against the C store, with
// NativeTransformStore's unpack and errors reproduced: CALL_FUNCTION_EX's
// "Value after *" TypeError, the method's arity TypeError, and the
// binding's argument TypeError (pybind11's uint32_t conversion) or the
// store's RuntimeError re-raised as StaleHandleError(str(exc)) from exc
// (app_rows.h set_stale_from_pending; tests/unit/
// test_checkpoint_a_c_lookups_a8c4.py pins each message against the facade).

struct FacadeMethod {
    const char* method;      // NativeTransformStore.<method>
    const char* binding;     // the _dauntless_host function it calls
    const char* signature;   // pybind11's line for that binding
    const char* params[3];   // after index, generation
    Py_ssize_t extra;        // how many
};
const FacadeMethod kSetPosition{
    "set_position", "transform_set_position",
    "(index: int, generation: int, x: float, y: float, z: float) -> None",
    {"x", "y", "z"}, 3};
const FacadeMethod kSetRotation{
    "set_rotation", "transform_set_rotation",
    "(index: int, generation: int, rot9: Annotated[list[float], FixedSize(9)]) -> None",
    {"t9", nullptr, nullptr}, 1};

// pybind11's uint32_t argument conversion (its convert pass included: an
// int, an __index__ object, else a non-float number through int()): true
// with *out, false (no error set) for an argument it refuses.
bool facade_u32(PyObject* v, std::uint32_t* out) {
    if (PyFloat_Check(v)) return false;
    PyObject* n = nullptr;
    if (PyLong_Check(v)) n = Py_NewRef(v);
    else if (PyIndex_Check(v)) n = PyNumber_Index(v);
    else if (PyNumber_Check(v)) n = PyNumber_Long(v);
    if (n == nullptr) {
        PyErr_Clear();
        return false;
    }
    const unsigned long long u = PyLong_AsUnsignedLongLong(n);
    Py_DECREF(n);
    if (PyErr_Occurred()) {
        PyErr_Clear();
        return false;
    }
    if (u > 0xFFFFFFFFULL) return false;
    *out = static_cast<std::uint32_t>(u);
    return true;
}

// `NativeTransformStore.<m.method>(*xf, *tail)`'s unpack and argument
// checks: 0 with *i, *g, or -1 with the facade's error set. The error TEXT
// is written out here, copied from what CPython's `*` unpack and pybind11's
// dispatcher say today ("Value after * must be an iterable", the arity
// wording, pybind's "incompatible function arguments" block with its
// signature strings): a CPython or pybind11 upgrade can change theirs and
// leave these behind. The types are the contract; the text is pinned by
// tests/unit/test_checkpoint_a_c_lookups_a8c4.py, which catches the drift
// (checkpoint A sweep A8c-4, M21 / m7).
int facade_handle(PyObject* xf, const FacadeMethod& m, PyObject* tail, std::uint32_t* i,
                  std::uint32_t* g) {
    PyObject* items = PyTuple_CheckExact(xf) ? Py_NewRef(xf) : PySequence_Tuple(xf);
    if (items == nullptr) {
        if (PyErr_ExceptionMatches(PyExc_TypeError) && Py_TYPE(xf)->tp_iter == nullptr &&
            !PySequence_Check(xf)) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError, "Value after * must be an iterable, not %.200s",
                         Py_TYPE(xf)->tp_name);
        }
        return -1;
    }
    const Py_ssize_t n = PyTuple_GET_SIZE(items);
    if (n != 2) {
        const Py_ssize_t given = n + m.extra;  // positional, after self
        if (n > 2) {
            PyErr_Format(PyExc_TypeError,
                         "NativeTransformStore.%s() takes %zd positional arguments but %zd "
                         "were given",
                         m.method, 3 + m.extra, given + 1);
        } else {
            // The unfilled parameters are the last 2 - n of (index,
            // generation, *params).
            const char* all[5] = {"index", "generation", m.params[0], m.params[1],
                                  m.params[2]};
            const Py_ssize_t total = 2 + m.extra;
            const Py_ssize_t missing = total - given;
            if (missing == 1)
                PyErr_Format(PyExc_TypeError,
                             "NativeTransformStore.%s() missing 1 required positional argument: "
                             "'%s'",
                             m.method, all[total - 1]);
            else
                PyErr_Format(PyExc_TypeError,
                             "NativeTransformStore.%s() missing 2 required positional "
                             "arguments: '%s' and '%s'",
                             m.method, all[total - 2], all[total - 1]);
        }
        Py_DECREF(items);
        return -1;
    }
    if (facade_u32(PyTuple_GET_ITEM(items, 0), i) && facade_u32(PyTuple_GET_ITEM(items, 1), g)) {
        Py_DECREF(items);
        return 0;
    }
    // pybind11's refusal, as the binding raises it, then the facade's wrap.
    PyObject* all = PySequence_Concat(items, tail);
    Py_DECREF(items);
    if (all == nullptr) return -1;
    PyObject* sep = PyUnicode_FromString(", ");
    PyObject* reprs = sep ? PyList_New(PyTuple_GET_SIZE(all)) : nullptr;
    for (Py_ssize_t k2 = 0; reprs != nullptr && k2 < PyTuple_GET_SIZE(all); ++k2) {
        PyObject* r = PyObject_Repr(PyTuple_GET_ITEM(all, k2));
        if (r == nullptr) Py_CLEAR(reprs);
        else PyList_SET_ITEM(reprs, k2, r);
    }
    Py_DECREF(all);
    PyObject* joined = reprs ? PyUnicode_Join(sep, reprs) : nullptr;
    Py_XDECREF(reprs);
    Py_XDECREF(sep);
    if (joined == nullptr) return -1;
    PyErr_Format(PyExc_TypeError,
                 "%s(): incompatible function arguments. The following argument types are "
                 "supported:\n    1. %s\n\nInvoked with: %U",
                 m.binding, m.signature, joined);
    Py_DECREF(joined);
    set_stale_from_pending();
    return -1;
}

// The binding's body for a handle the facade unpacked: off the main thread
// queued, else written; a C++ exception as pybind11 translates it, then the
// facade's wrap (RuntimeError -> StaleHandleError). None, or nullptr.
template <class Queue, class Write>
PyObject* store_write(std::uint32_t, std::uint32_t, Queue&& queue, Write&& write) {
    const int main = main_thread();
    if (main < 0) return nullptr;
    try {
        if (main == 0) queue();
        else write();
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        set_stale_from_pending();
        return nullptr;
    }
    Py_RETURN_NONE;
}

// get_store().set_position(*self._xform, x, y, z).
PyObject* store_position(PyObject* self, double x, double y, double z) {
    std::uint32_t i, g;
    PyObject* xf;
    const int k = xform(self, &i, &g, &xf);
    if (k < 0) return nullptr;
    if (k == 0) {
        // Not a plain handle: the facade's unpack and errors, against the C
        // store (no get_store; checkpoint A sweep A8c-4, M21).
        PyObject* xyz = Py_BuildValue("(ddd)", x, y, z);
        const int ok = xyz ? facade_handle(xf, kSetPosition, xyz, &i, &g) : -1;
        Py_XDECREF(xyz);
        Py_DECREF(xf);
        if (ok < 0) return nullptr;
        return store_write(i, g, [&] { return so::queue_position(i, g, x, y, z); },
                           [&] {
                               cb::refuse_during_compute("transform_set_position");
                               dauntless::transform_store().set_position(i, g, x, y, z);
                               so::note_main_position(i);
                           });
    }
    const int main = main_thread();
    if (main < 0) return nullptr;
    try {
        if (main == 0) {
            so::queue_position(i, g, x, y, z);
        } else {
            cb::refuse_during_compute("transform_set_position");
            dauntless::transform_store().set_position(i, g, x, y, z);
            so::note_main_position(i);
        }
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    } catch (const std::exception& e) {
        return mg::store_failed(e);
    }
    Py_RETURN_NONE;
}

// get_store().set_rotation(*self._xform, t9).
PyObject* store_rotation(PyObject* self, const std::array<double, 9>& r9) {
    std::uint32_t i, g;
    PyObject* xf;
    const int k = xform(self, &i, &g, &xf);
    if (k < 0) return nullptr;
    if (k == 0) {
        // As store_position (checkpoint A sweep A8c-4, M21): the facade's
        // `[float(v) for v in t9]`, a list, is the binding's argument.
        PyObject* rot = PyList_New(9);
        for (int k9 = 0; rot != nullptr && k9 < 9; ++k9) {
            PyObject* f = PyFloat_FromDouble(r9[static_cast<std::size_t>(k9)]);
            if (f == nullptr) Py_CLEAR(rot);
            else PyList_SET_ITEM(rot, k9, f);
        }
        PyObject* tail = rot ? PyTuple_Pack(1, rot) : nullptr;
        Py_XDECREF(rot);
        const int ok = tail ? facade_handle(xf, kSetRotation, tail, &i, &g) : -1;
        Py_XDECREF(tail);
        Py_DECREF(xf);
        if (ok < 0) return nullptr;
        return store_write(i, g, [&] { return so::queue_rotation(i, g, r9); },
                           [&] {
                               cb::refuse_during_compute("transform_set_rotation");
                               dauntless::transform_store().set_rotation(i, g, r9);
                               so::note_main_rotation(i);
                           });
    }
    const int main = main_thread();
    if (main < 0) return nullptr;
    try {
        if (main == 0) {
            so::queue_rotation(i, g, r9);
        } else {
            cb::refuse_during_compute("transform_set_rotation");
            dauntless::transform_store().set_rotation(i, g, r9);
            so::note_main_rotation(i);
        }
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    } catch (const std::exception& e) {
        return mg::store_failed(e);
    }
    Py_RETURN_NONE;
}

// matrix.as_tuple(), then [float(v) for v in t9] (the facade's).
int matrix_tuple(PyObject* matrix, std::array<double, 9>* out) {
    PyObject* t = PyObject_CallMethodNoArgs(matrix, n.as_tuple);
    if (t == nullptr) return -1;
    PyObject* seq = PySequence_Fast(t, "the rotation is not a sequence");
    Py_DECREF(t);
    if (seq == nullptr) return -1;
    if (PySequence_Fast_GET_SIZE(seq) != 9) {
        Py_DECREF(seq);
        PyErr_SetString(PyExc_TypeError, "a rotation is nine floats");
        return -1;
    }
    for (int k = 0; k < 9; ++k) {
        if (as_float(PySequence_Fast_GET_ITEM(seq, k), &(*out)[k]) < 0) {
            Py_DECREF(seq);
            return -1;
        }
    }
    Py_DECREF(seq);
    return 0;
}

// ── The dying edge (the deleted _note_dying_edge) ──────────────────────────

// objects.DYING_THRESHOLD, read at call time (as IsDying reads it).
int dying_threshold(double* out) {
    PyObject* t = mod_attr("engine.appc.objects", "DYING_THRESHOLD");
    if (t == nullptr && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        // NameError(..., name="DYING_THRESHOLD"), as LOAD_GLOBAL raises it.
        PyObject* args = Py_BuildValue("(s)", "name 'DYING_THRESHOLD' is not defined");
        PyObject* kw = args ? Py_BuildValue("{s:s}", "name", "DYING_THRESHOLD") : nullptr;
        PyObject* e = kw ? PyObject_Call(PyExc_NameError, args, kw) : nullptr;
        Py_XDECREF(args);
        Py_XDECREF(kw);
        if (e != nullptr) {
            PyErr_SetObject(PyExc_NameError, e);
            Py_DECREF(e);
        }
    }
    if (t == nullptr) return -1;
    const int rc = as_float(t, out);
    Py_DECREF(t);
    return rc;
}

// IsDying() on the record: 1, 0, -1.
int dying_of(PyObject* self) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return -1;
    if (r->_dying) return 1;
    double th;
    if (dying_threshold(&th) < 0) return -1;
    // Fetched again: the threshold's read can run Python (its float()),
    // which may move the row (OD-R7; checkpoint A sweep A9a item 2).
    r = rec(self);
    if (r == nullptr) return -1;
    return r->_life_time < th ? 1 : 0;
}

// `if self.IsDying() != was_dying: contact_refresh.mark_dirty("dying")`.
int dying_edge(PyObject* self, int was) {
    const int now = dying_of(self);
    if (now < 0) return -1;
    if (now == was) return 0;
    PyObject* why = PyUnicode_FromString("dying");
    if (why == nullptr) return -1;
    PyObject* r = call_mod("engine.appc.contact_refresh", "mark_dirty", {why});
    Py_DECREF(why);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// ── THE GROUP REGISTRY ──────────────────────────────────────────────────────

struct GroupEntry {
    PyObject* ref = nullptr;  // owned, untracked, callback-less weakref
    bool listed = true;
};

struct Groups {
    std::vector<GroupEntry> live;    // creation order
    std::size_t next_compact = 256;  // compact the dead entries at this size
    std::uint64_t walks = 0;         // delivery walks run (object_groups_walks)
    PyObject* by_name = nullptr;     // name -> list of group weakrefs
};

Groups& groups() {
    static Groups* g = new Groups();
    return *g;
}

PyObject* referent(PyObject* ref) {
    PyObject* o = PyWeakref_GetObject(ref);
    return o == nullptr || o == Py_None ? nullptr : o;
}

// The group's registry index, kept in its native base's `aux` (-1: none).
std::int64_t& slot_of(PyObject* g) { return base(g)->aux; }

// The dead groups' entries dropped, order kept, each live group's slot
// renumbered. Runs no Python (callback-less weakrefs).
void compact() {
    Groups& G = groups();
    std::vector<GroupEntry> kept;
    kept.reserve(G.live.size());
    for (GroupEntry& e : G.live) {
        PyObject* o = e.ref ? referent(e.ref) : nullptr;
        if (o == nullptr) {
            Py_XDECREF(e.ref);  // callback-less: runs no Python
            continue;
        }
        slot_of(o) = static_cast<std::int64_t>(kept.size());
        kept.push_back(e);
    }
    G.live.swap(kept);
    G.next_compact = std::max<std::size_t>(256, 2 * G.live.size());
}

GroupEntry* entry_of(PyObject* g) {
    const std::int64_t s = slot_of(g);
    Groups& G = groups();
    if (s < 0 || static_cast<std::size_t>(s) >= G.live.size()) return nullptr;
    GroupEntry& e = G.live[static_cast<std::size_t>(s)];
    return e.ref != nullptr && referent(e.ref) == g ? &e : nullptr;
}

int register_group(PyObject* g) {
    if (GroupEntry* e = entry_of(g)) {
        e->listed = true;  // a second __init__: listed again, order kept
        return 0;
    }
    PyObject* ref = PyWeakref_NewRef(g, nullptr);
    if (ref == nullptr) return -1;
    if (PyObject_GC_IsTracked(ref)) PyObject_GC_UnTrack(ref);
    Groups& G = groups();
    if (G.live.size() >= G.next_compact) compact();
    slot_of(g) = static_cast<std::int64_t>(G.live.size());
    G.live.push_back(GroupEntry{ref, true});
    return 0;
}

// The listed live groups, in creation order, as a NEW list (the delivery
// walk's snapshot, the deleted `list(cls._live)`).
PyObject* listed_groups() {
    Groups& G = groups();
    PyObject* out = PyList_New(0);
    if (out == nullptr) return nullptr;
    for (GroupEntry& e : G.live) {
        if (!e.listed || e.ref == nullptr) continue;
        PyObject* o = referent(e.ref);
        if (o == nullptr) continue;
        if (PyList_Append(out, o) < 0) {
            Py_DECREF(out);
            return nullptr;
        }
    }
    return out;
}

bool is_listed(PyObject* g) {
    GroupEntry* e = entry_of(g);
    return e != nullptr && e->listed;
}

// by_name[name] gains `group` (the deleted `_by_name` WeakSet's add). 0, -1.
int index_add(PyObject* name, PyObject* group) {
    Groups& G = groups();
    PyObject* lst = PyDict_GetItemWithError(G.by_name, name);
    if (lst == nullptr) {
        if (PyErr_Occurred()) return -1;
        lst = PyList_New(0);
        if (lst == nullptr || PyDict_SetItem(G.by_name, name, lst) < 0) {
            Py_XDECREF(lst);
            return -1;
        }
        Py_DECREF(lst);
    }
    // The scan drops the dead entries it meets (a dead weakref's drop runs
    // no Python: it has no callback), so the list holds live groups only
    // (checkpoint A sweep R-t8-1); `group` already listed is a set's add.
    bool present = false;
    for (Py_ssize_t j = PyList_GET_SIZE(lst) - 1; j >= 0; --j) {
        PyObject* o = referent(PyList_GET_ITEM(lst, j));
        if (o == group) present = true;
        else if (o == nullptr && PySequence_DelItem(lst, j) < 0) return -1;
    }
    if (present) return 0;
    PyObject* ref = PyWeakref_NewRef(group, nullptr);
    if (ref == nullptr) return -1;
    const int rc = PyList_Append(lst, ref);
    Py_DECREF(ref);
    return rc;
}

// The deleted _unindex_name(name, group).
int index_drop(PyObject* name, PyObject* group) {
    Groups& G = groups();
    PyObject* lst = PyDict_GetItemWithError(G.by_name, name);
    if (lst == nullptr) return PyErr_Occurred() ? -1 : 0;
    Py_INCREF(lst);
    Py_ssize_t k = PyList_GET_SIZE(lst);
    for (Py_ssize_t j = k - 1; j >= 0; --j) {
        PyObject* o = referent(PyList_GET_ITEM(lst, j));
        if ((o == group || o == nullptr) && PySequence_DelItem(lst, j) < 0) {
            Py_DECREF(lst);
            return -1;
        }
    }
    int rc = 0;
    if (PyList_GET_SIZE(lst) == 0) rc = PyDict_DelItem(G.by_name, name);
    Py_DECREF(lst);
    return rc;
}

// The name index's live groups for `name`, a NEW list, or nullptr; an entry
// whose groups all died is dropped (the deleted `del _by_name[name]`).
PyObject* holders(PyObject* name) {
    Groups& G = groups();
    PyObject* lst = PyDict_GetItemWithError(G.by_name, name);
    if (lst == nullptr) return PyErr_Occurred() ? nullptr : PyList_New(0);
    PyObject* out = PyList_New(0);
    if (out == nullptr) return nullptr;
    const Py_ssize_t k = PyList_GET_SIZE(lst);
    for (Py_ssize_t j = 0; j < k; ++j) {
        PyObject* o = referent(PyList_GET_ITEM(lst, j));
        if (o != nullptr && PyList_Append(out, o) < 0) {
            Py_DECREF(out);
            return nullptr;
        }
    }
    if (PyList_GET_SIZE(out) == 0 && PyDict_DelItem(G.by_name, name) < 0) {
        Py_DECREF(out);
        return nullptr;
    }
    return out;
}

// `name in group._names` and `flag in group._event_flags.get(name, ())`:
// 1, 0, -1.
int watches(PyObject* group, PyObject* name, PyObject* flag) {
    PyObject* names = PyObject_GetAttr(group, n.names);
    if (names == nullptr) return -1;
    int in = PySequence_Contains(names, name);
    Py_DECREF(names);
    if (in <= 0) return in;
    PyObject* flags = PyObject_GetAttr(group, n.event_flags);
    if (flags == nullptr) return -1;
    PyObject* empty = PyTuple_New(0);
    PyObject* f = empty ? call_meth(flags, "get", {name, empty}) : nullptr;
    Py_XDECREF(empty);
    Py_DECREF(flags);
    if (f == nullptr) return -1;
    in = PySequence_Contains(f, flag);
    Py_DECREF(f);
    return in;
}

// The group's `_mark_changed(name, flags)` (flags nullptr: None).
int mark_changed(PyObject* self, PyObject* name, PyObject* flags) {
    PyObject* held = nullptr;
    if (flags == nullptr || flags == Py_None) {
        if (name != nullptr && name != Py_None) {
            PyObject* ef = PyObject_GetAttr(self, n.event_flags);
            if (ef == nullptr) return -1;
            PyObject* empty = PyTuple_New(0);
            held = empty ? call_meth(ef, "get", {name, empty}) : nullptr;
            Py_XDECREF(empty);
            Py_DECREF(ef);
        } else {
            held = PyTuple_New(0);
        }
        if (held == nullptr) return -1;
        flags = held;
    }
    PyObject* gc = PyObject_GetAttr(self, n.GROUP_CHANGED);
    if (gc == nullptr) {
        Py_XDECREF(held);
        return -1;
    }
    int armed = PySequence_Contains(flags, gc);
    Py_XDECREF(held);
    if (armed == 0) {
        PyObject* df = PyObject_GetAttr(self, n.default_flags);
        armed = df ? PySequence_Contains(df, gc) : -1;
        Py_XDECREF(df);
    }
    Py_DECREF(gc);
    if (armed <= 0) return armed;
    // The tick queue's post, its C function (tick_queues.h; checkpoint A
    // sweep A8c-3, H2: a patch of tickq_post_group is not called).
    return tickq::post_group(self);
}

}  // namespace

// ── THE PARKED RECORD ───────────────────────────────────────────────────────

void park(PyObject* o, std::int64_t h) noexcept {
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) return;
    if (!native_base::check(o)) return;
    const cb::ObjectRow* row = mirror().object(h);
    native_base::Object* b = base(o);
    if (row == nullptr) return;  // already freed: nothing to keep
    try {
        if (b->parked == nullptr) b->parked = new cb::ObjectRow();
    } catch (...) {
        return;  // out of memory: the members are lost, as the row
    }
    copy_family(*row, *b->parked);
    ships::park_refs(o, *row, *b->parked);  // Task 13 fix round 1
}

void unpark(PyObject* o, std::int64_t h) noexcept {
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) return;
    if (!native_base::check(o)) return;
    native_base::Object* b = base(o);
    cb::ObjectRow* row = mirror().object_mut(h);
    if (row == nullptr) return;
    // The in-system warp's presence follows the flight in the instance dict
    // (travel_native.h: the dict holds the flight, the row its presence for
    // kernel M), whatever record the row is bound from: a fresh row of a
    // ship with a live flight reads 1. An exact dict's str lookup runs no
    // Python; a lookup error is cleared (the row keeps 0).
    if (PyObject* d = k1_built_dict(o)) {
        static PyObject* key = PyUnicode_InternFromString("_insystem_warp_flight");
        PyObject* f = key ? PyDict_GetItemWithError(d, key) : nullptr;
        if (f == nullptr && PyErr_Occurred()) PyErr_Clear();
        row->_insystem_warp_transit = f != nullptr ? 1 : 0;
    }
    if (b->parked == nullptr) return;
    copy_family(*b->parked, *row);
    ships::unpark_refs(o, h);  // the ship's references from their keeps
    // unpark_refs runs the kept target's truth test (its __bool__): Python
    // that can take row `h` back, which parks the object AGAIN into
    // b->parked. That record is then the object's only copy of its members
    // (it no longer holds `h`): it stays (checkpoint A sweep A9c).
    if (b->h != h) return;
    delete b->parked;
    b->parked = nullptr;
    // Fetched again: unpark_refs' side-list store may drop the last
    // reference to an old entry, whose dealloc may run Python that moves
    // the row (OD-R7; A6-1 fix round 1, I2).
    row = mirror().object_mut(h);
    if (row == nullptr) return;
    // The leaf's interned id is the mirror's (articulation_native.h).
    row->art_leaf = row->members.art_leaf_set ? mirror().leaf_id(row->members.art_leaf_lower) : -1;
    // The set's handle as a fresh registration would have pushed it: the
    // kept referent's row, -2 for one with none (the parked handle may name
    // a row a test reset freed).
    if (row->_containing_set != -1 && n.keep != nullptr) {
        PyObject** dp = _PyObject_GetDictPtr(o);
        PyObject* d = dp != nullptr ? *dp : nullptr;
        PyObject* keep = nullptr;
        if (d != nullptr && PyDict_CheckExact(d)) {
            keep = PyDict_GetItemWithError(d, n.keep);
            if (keep == nullptr) PyErr_Clear();
        }
        row->_containing_set = keep != nullptr ? set_ref(keep) : -1;
    }
    mirror().bump_epoch();
}

const cb::ObjectRow* record_of(PyObject* o) {
    if (!native_base::check(o)) return nullptr;
    native_base::Object* b = base(o);
    if (has_row(o)) return mirror().object(b->h);
    return b->parked;
}

int main_only(PyObject* self, const char* method) { return refuse_off_main(self, method); }
cb::ObjectRow* member_record(PyObject* self, const char* method) { return mrec(self, method); }
cb::ObjectRow* member_record_read(PyObject* self) { return rec(self); }

PyObject* write_position(PyObject* self, double x, double y, double z) {
    return store_position(self, x, y, z);
}

PyObject* write_rotation(PyObject* self, const std::array<double, 9>& r9) {
    return store_rotation(self, r9);
}

PyObject* write_velocity(PyObject* self, double x, double y, double z, const char* what) {
    Write w;
    if (!wrec(self, &w, what)) return nullptr;
    w.r->_velocity = cb::Vec3{x, y, z};
    w.r->_velocity_state = 1;
    w.done();
    Py_RETURN_NONE;
}

cb::ObjectRow* record_for_write(PyObject* o, const char* method, bool* row) {
    *row = false;
    if (!native_base::check(o)) return nullptr;
    const int is = is_object(o);
    if (is <= 0) return nullptr;  // an error (is < 0) stays set
    if (refuse_off_main(o, method) < 0) return nullptr;
    *row = has_row(o);
    return rec(o);
}

bool is_family_field(cb::Field f) {
    switch (f) {
        case cb::Field::_dead: case cb::Field::_dying: case cb::Field::_hidden:
        case cb::Field::_life_time: case cb::Field::_containing_set:
        case cb::Field::o_radius: case cb::Field::_scale: case cb::Field::_velocity:
        case cb::Field::_velocity_state: case cb::Field::_splash_damage:
        case cb::Field::_splash_damage_radius: case cb::Field::_mass:
        case cb::Field::_angular_velocity: case cb::Field::_angular_velocity_state:
        case cb::Field::_angular_space: case cb::Field::_angular_space_set:
        case cb::Field::_static: case cb::Field::obj_deleted:
        // A ship's nebula sensor scale (nebula_sensor.h, Task 16).
        case cb::Field::nebula_sensor_saved: case cb::Field::nebula_sensor_base:
        // A MetaNebula's (T20 slice 20-NC).
        case cb::Field::spheres: case cb::Field::_fbm: case cb::Field::_seed:
        case cb::Field::_damage:
            return true;
        default:
            return false;
    }
}

int guard_generic_write(cb::Field f, const char* binding) {
    if (!is_family_field(f)) return 0;
    const char* name = cb::field_name(f);
    const int main = so::on_main_thread();
    if (main < 0) return -1;
    if (!main) {
        PyErr_Format(PyExc_RuntimeError,
                     "%s: %s is an object's record member, written on the main thread "
                     "only (the main thread); nothing was written",
                     binding, name);
        return -1;
    }
    try {
        cb::refuse_during_compute(binding);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    return 0;
}

cb::ObjectRow* damageable_record(PyObject* o, bool* row) {
    *row = false;
    if (g_damageable_cls == nullptr || !native_base::check(o)) return nullptr;
    // Its REAL type (F3: a `__class__` claim on a native ObjectClass does
    // not make it damageable; checkpoint A sweep A9a item 10). Runs no
    // Python, sets no error.
    if (!PyType_Check(g_damageable_cls) ||
        !PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(g_damageable_cls)))
        return nullptr;
    *row = has_row(o);
    if (*row) {
        cb::ObjectRow* r = mirror().object_mut(base(o)->h);
        if (r == nullptr)  // a stale handle: rec()'s refusal, word for word
            PyErr_Format(PyExc_ValueError, "%.200s's Object row %lld is gone (a stale handle)",
                         Py_TYPE(o)->tp_name, static_cast<long long>(base(o)->h));
        return r;
    }
    return base(o)->parked;
}

void wrote() { mirror().bump_epoch(); }

int is_object_class(PyObject* o) { return is_object(o); }

PyObject* containing_set_of(PyObject* o) {
    const int obj = is_object(o);
    if (obj < 0) return nullptr;
    if (obj == 0) {
        if (debris_chunks::is_chunk(o)) return debris_chunks::get_containing_set(o, nullptr);
        return PyObject_GetAttrString(o, "_containing_set");
    }
    return get_containing_set(o, nullptr);
}

// ── ObjectClass ─────────────────────────────────────────────────────────────

PyObject* is_type_of(PyObject* self, PyObject* cls) {
    static PyObject* cache = nullptr;
    if (cache == nullptr) {
        cache = mod_attr("engine.appc.objects", "_ISTYPEOF_CACHE");
        if (cache == nullptr) return nullptr;
    }
    // istype's C body (is_type_of.h; checkpoint A sweep A8c-3, H3).
    return istype::is_type_of(self, cls, cache);
}

PyObject* get_name(PyObject* self, PyObject*) { return PyObject_GetAttr(self, n.name); }

PyObject* set_name(PyObject* self, PyObject* name) {
    PyObject* old = PyObject_GetAttr(self, n.name);
    if (old == nullptr) return nullptr;
    if (PyObject_SetAttr(self, n.name, name) < 0) {
        Py_DECREF(old);
        return nullptr;
    }
    int post = PyObject_IsTrue(old);
    if (post > 0) post = PyObject_RichCompareBool(name, old, Py_NE);
    Py_DECREF(old);
    if (post < 0) return nullptr;
    if (post == 0) Py_RETURN_NONE;
    PyObject* app;
    PyObject* evt = new_event("TGEvent_Create", "ET_NAME_CHANGE", &app);
    if (evt == nullptr) return nullptr;
    int rc = call_meth_void(evt, "SetSource", {self});
    if (rc == 0) rc = call_meth_void(evt, "SetDestination", {self});
    if (rc == 0) rc = add_event(app, evt);
    Py_DECREF(evt);
    Py_DECREF(app);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_script(PyObject* self, PyObject*) { return PyObject_GetAttr(self, n.script); }

PyObject* set_script(PyObject* self, PyObject* script) {
    if (PyObject_SetAttr(self, n.script, script) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_base_radius(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyFloat_FromDouble(r->_radius) : nullptr;
}

PyObject* set_radius(PyObject* self, PyObject* v) {
    double d;
    if (as_float(v, &d) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "ObjectClass.SetRadius")) return nullptr;
    w.r->_radius = d;
    w.done();
    Py_RETURN_NONE;
}

PyObject* get_scale(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyFloat_FromDouble(r->_scale) : nullptr;
}

PyObject* set_scale(PyObject* self, PyObject* v) {
    double d;
    if (as_float(v, &d) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "ObjectClass.SetScale")) return nullptr;
    w.r->_scale = d;
    w.done();
    Py_RETURN_NONE;
}

PyObject* is_hidden(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->_hidden != 0);
}

PyObject* set_hidden(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "ObjectClass.SetHidden")) return nullptr;
    w.r->_hidden = t;
    w.done();
    Py_RETURN_NONE;
}

PyObject* get_display_name(PyObject* self, PyObject*) {
    PyObject* d = PyObject_GetAttr(self, n.display_name);
    if (d == nullptr) return nullptr;
    const int t = PyObject_IsTrue(d);
    if (t < 0) {
        Py_DECREF(d);
        return nullptr;
    }
    if (t) return d;
    Py_DECREF(d);
    return PyObject_GetAttr(self, n.name);
}

PyObject* set_display_name(PyObject* self, PyObject* name) {
    PyObject* s = PyObject_Str(name);
    if (s == nullptr) return nullptr;
    const int rc = PyObject_SetAttr(self, n.display_name, s);
    Py_DECREF(s);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_hailable(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    cb::ObjectRow* r = mrec(self, "SetHailable");
    if (r == nullptr) return nullptr;
    if (r->members.hailable == (t != 0)) Py_RETURN_NONE;
    r->members.hailable = t != 0;
    // `try: <the post> except Exception as _e: dev_mode.log_swallowed(...)`.
    PyObject* app;
    PyObject* evt = new_event("TGBoolEvent_Create", "ET_HAILABLE_CHANGE", &app);
    int rc = evt == nullptr ? -1 : call_meth_void(evt, "SetSource", {self});
    if (rc == 0) {
        PyObject* b = PyLong_FromLong(t ? 1 : 0);
        rc = b ? call_meth_void(evt, "SetBool", {b}) : -1;
        Py_XDECREF(b);
    }
    if (rc == 0) rc = add_event(app, evt);
    Py_XDECREF(evt);
    Py_XDECREF(app);
    if (rc == 0) Py_RETURN_NONE;
    if (!exception_raised()) return nullptr;
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);
    PyErr_NormalizeException(&type, &value, &tb);
    PyObject* what = PyUnicode_FromString("SetHailable broadcast");
    // The C log (dev_log.h; Ruling OVR-1 slice 4f: no lookup).
    const int r2 = what && value ? dauntless::host::dev_log::log_swallowed(what, value) : -1;
    Py_XDECREF(what);
    Py_XDECREF(type);
    Py_XDECREF(value);
    Py_XDECREF(tb);
    if (r2 < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* is_hailable(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyLong_FromLong(r->members.hailable ? 1 : 0) : nullptr;
}

PyObject* set_scannable(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    cb::ObjectRow* r = mrec(self, "SetScannable");
    if (r == nullptr) return nullptr;
    if (r->members.scannable == (t != 0)) Py_RETURN_NONE;
    r->members.scannable = t != 0;
    // NOT guarded (the deleted body's ruling): a post that raises propagates.
    PyObject* app;
    PyObject* evt = new_event("TGBoolEvent_Create", "ET_SCANNABLE_CHANGE", &app);
    if (evt == nullptr) return nullptr;
    int rc = call_meth_void(evt, "SetSource", {self});
    if (rc == 0) {
        PyObject* b = PyLong_FromLong(t ? 1 : 0);
        rc = b ? call_meth_void(evt, "SetBool", {b}) : -1;
        Py_XDECREF(b);
    }
    if (rc == 0) rc = add_event(app, evt);
    Py_DECREF(evt);
    Py_DECREF(app);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* is_scannable(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyLong_FromLong(r->members.scannable ? 1 : 0) : nullptr;
}

PyObject* set_targetable(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    cb::ObjectRow* r = mrec(self, "SetTargetable");
    if (r == nullptr) return nullptr;
    r->members.targetable = t != 0;
    Py_RETURN_NONE;
}

PyObject* is_targetable(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyLong_FromLong(r->members.targetable ? 1 : 0) : nullptr;
}

PyObject* replace_texture(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (!no_kwargs("ObjectClass.ReplaceTexture", kwnames) ||
        !nargs_is("ObjectClass.ReplaceTexture", nargs, 2, 2))
        return nullptr;
    return call_mod_none("engine.appc.registry_texture", "queue_replace",
                         {self, args[0], args[1]});
}

PyObject* set_translate_xyz(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    if (!no_kwargs("ObjectClass.SetTranslateXYZ", kwnames) ||
        !nargs_is("ObjectClass.SetTranslateXYZ", nargs, 3, 3))
        return nullptr;
    double x, y, z;
    if (as_float(args[0], &x) < 0 || as_float(args[1], &y) < 0 || as_float(args[2], &z) < 0)
        return nullptr;
    return store_position(self, x, y, z);
}

PyObject* set_translate(PyObject* self, PyObject* p) {
    double x, y, z;
    if (attr_float(p, n.x, &x) < 0 || attr_float(p, n.y, &y) < 0 ||
        attr_float(p, n.z, &z) < 0)
        return nullptr;
    return store_position(self, x, y, z);
}

PyObject* set_world_location(PyObject* self, PyObject* pos) {
    double v[3];
    const int has_x = PyObject_HasAttr(pos, n.x);
    if (has_x) {
        if (attr_float(pos, n.x, &v[0]) < 0 || attr_float(pos, n.y, &v[1]) < 0 ||
            attr_float(pos, n.z, &v[2]) < 0)
            return nullptr;
    } else {
        for (int k = 0; k < 3; ++k) {
            PyObject* e = PySequence_GetItem(pos, k);
            if (e == nullptr) return nullptr;
            const int rc = as_float(e, &v[k]);
            Py_DECREF(e);
            if (rc < 0) return nullptr;
        }
    }
    return store_position(self, v[0], v[1], v[2]);
}

PyObject* get_random_point_on_model(PyObject* self, PyObject*) {
    // The draw: the presentation generator inside a presentation scope (a
    // death script's debris), else the C game stream (game_rng.h). The
    // bindings' C bodies, called directly (checkpoint A sweep A8c-3, H4: a
    // patch of the host names is not called), arguments and checks as the
    // bindings took them.
    const bool pres = presrng::scope_depth() > 0;
    auto randrange = [&](PyObject* n) {
        return pres ? presrng::randrange_object(&n, 1) : dauntless::rng::randrange_object(n);
    };
    auto gauss = [&](PyObject* const* argv) {
        return pres ? presrng::gauss_object(argv, 2) : dauntless::rng::gauss_object(argv, 2);
    };
    // The render instance's baked hull surface points, moved back into this
    // object's set.
    PyObject* iid = call_mod("engine.appc.render_instances", "instance_for", {self});
    if (iid == nullptr) return nullptr;
    if (iid != Py_None) {
        PyObject* pts = call_mod("engine.renderer", "instance_surface_points", {iid});
        if (pts == nullptr) {
            if (!exception_raised()) {
                Py_DECREF(iid);
                return nullptr;
            }
            PyErr_Clear();  // `except Exception: pts = []`
        }
        const int any = pts ? PyObject_IsTrue(pts) : 0;
        if (any < 0) {
            Py_DECREF(pts);
            Py_DECREF(iid);
            return nullptr;
        }
        if (any) {
            PyObject* len = PyLong_FromSsize_t(PyObject_Length(pts));
            PyObject* k = len ? randrange(len) : nullptr;
            Py_XDECREF(len);
            PyObject* pt = k ? PyObject_GetItem(pts, k) : nullptr;
            Py_XDECREF(k);
            Py_DECREF(pts);
            Py_DECREF(iid);
            if (pt == nullptr) return nullptr;
            PyObject* seq = PySequence_Fast(pt, "cannot unpack a surface point");
            Py_DECREF(pt);
            if (seq == nullptr) return nullptr;
            if (PySequence_Fast_GET_SIZE(seq) != 3) {
                Py_DECREF(seq);
                PyErr_SetString(PyExc_ValueError, "a surface point is three values");
                return nullptr;
            }
            double xyz[3];
            for (int j = 0; j < 3; ++j) {
                if (as_float(PySequence_Fast_GET_ITEM(seq, j), &xyz[j]) < 0) {
                    Py_DECREF(seq);
                    return nullptr;
                }
            }
            Py_DECREF(seq);
            PyObject* p = tgpoint3(xyz[0], xyz[1], xyz[2]);
            PyObject* frames = p ? PyImport_ImportModule("engine.systems.frames") : nullptr;
            PyObject* cs = frames ? call_meth(frames, "containing_set", {self}) : nullptr;
            PyObject* off = cs ? call_meth(frames, "view_offset", {cs}) : nullptr;
            PyObject* sign = off ? PyFloat_FromDouble(-1.0) : nullptr;
            PyObject* out = sign ? call_meth(frames, "shifted", {p, off, sign}) : nullptr;
            Py_XDECREF(sign);
            Py_XDECREF(off);
            Py_XDECREF(cs);
            Py_XDECREF(frames);
            Py_XDECREF(p);
            return out;
        }
        Py_XDECREF(pts);
    }
    Py_DECREF(iid);
    // A uniform random point on the bounding sphere (GetRadius() is already
    // world-scale); a radius-less object is its world location.
    PyObject* center = mg::get_world_location(self, nullptr);
    if (center == nullptr) return nullptr;
    PyObject* rad = mg::get_radius(self, nullptr);
    double radius;
    if (rad == nullptr || as_float(rad, &radius) < 0) {
        Py_XDECREF(rad);
        Py_DECREF(center);
        return nullptr;
    }
    Py_DECREF(rad);
    if (radius <= 0.0) return center;
    double dv[3];
    for (double& v : dv) {
        PyObject* mu = PyFloat_FromDouble(0.0);
        PyObject* sg = mu ? PyFloat_FromDouble(1.0) : nullptr;
        PyObject* argv[2] = {mu, sg};
        PyObject* g = sg ? gauss(argv) : nullptr;
        Py_XDECREF(mu);
        Py_XDECREF(sg);
        if (g == nullptr || as_float(g, &v) < 0) {
            Py_XDECREF(g);
            Py_DECREF(center);
            return nullptr;
        }
        Py_DECREF(g);
    }
    const double norm = std::sqrt(dv[0] * dv[0] + dv[1] * dv[1] + dv[2] * dv[2]);
    if (norm < 1e-12) return center;
    const double k = radius / norm;
    double c[3];
    if (attr_float(center, n.x, &c[0]) < 0 || attr_float(center, n.y, &c[1]) < 0 ||
        attr_float(center, n.z, &c[2]) < 0) {
        Py_DECREF(center);
        return nullptr;
    }
    Py_DECREF(center);
    return tgpoint3(c[0] + dv[0] * k, c[1] + dv[1] * k, c[2] + dv[2] * k);
}

PyObject* set_matrix_rotation(PyObject* self, PyObject* matrix) {
    std::array<double, 9> r9;
    if (matrix_tuple(matrix, &r9) < 0) return nullptr;
    return store_rotation(self, r9);
}

PyObject* random_orientation(PyObject* self, PyObject*) {
    // Shoemake's quaternion method from three GetRandomNumber(1 << 24) draws
    // (the C game stream), the deleted body's maths in its order.
    // GetRandomNumber's C function (game_rng.h; checkpoint A sweep A8c-3,
    // H5: a patch of rng_get_random_number is not called).
    const long long nn = 1LL << 24;
    double u[3];
    for (double& v : u) {
        PyObject* a = PyLong_FromLongLong(nn);
        PyObject* r = a ? dauntless::rng::get_random_number(a) : nullptr;
        Py_XDECREF(a);
        if (r == nullptr) return nullptr;
        // `rnd(n) / n`: int true division, exact for these magnitudes.
        PyObject* den = PyLong_FromLongLong(nn);
        PyObject* q = den ? PyNumber_TrueDivide(r, den) : nullptr;
        Py_XDECREF(den);
        Py_DECREF(r);
        if (q == nullptr || as_float(q, &v) < 0) {
            Py_XDECREF(q);
            return nullptr;
        }
        Py_DECREF(q);
    }
    const double pi = 3.141592653589793;
    const double a = std::sqrt(1.0 - u[0]), b = std::sqrt(u[0]);
    const double t2 = 2 * pi * u[1], t3 = 2 * pi * u[2];
    const double x = a * std::sin(t2), y = a * std::cos(t2);
    const double z = b * std::sin(t3), w = b * std::cos(t3);
    const std::array<double, 9> r9 = {
        1 - 2 * (y * y + z * z), 2 * (x * y - z * w),     2 * (x * z + y * w),
        2 * (x * y + z * w),     1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
        2 * (x * z - y * w),     2 * (y * z + x * w),     1 - 2 * (x * x + y * y)};
    return store_rotation(self, r9);
}

PyObject* set_angle_axis_rotation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    if (!no_kwargs("ObjectClass.SetAngleAxisRotation", kwnames) ||
        !nargs_is("ObjectClass.SetAngleAxisRotation", nargs, 2, 2))
        return nullptr;
    // TGMatrix3.MakeRotation(angle, axis) (Rodrigues), then the store.
    double angle, x, y, z;
    if (as_float(args[0], &angle) < 0) return nullptr;
    const double c = std::cos(angle), s = std::sin(angle);
    const double t = 1.0 - c;
    if (attr_float(args[1], n.x, &x) < 0 || attr_float(args[1], n.y, &y) < 0 ||
        attr_float(args[1], n.z, &z) < 0)
        return nullptr;
    const std::array<double, 9> r9 = {
        t * x * x + c,     t * x * y - s * z, t * x * z + s * y,
        t * x * y + s * z, t * y * y + c,     t * y * z - s * x,
        t * x * z - s * y, t * y * z + s * x, t * z * z + c};
    return store_rotation(self, r9);
}

namespace {

// TGPoint3.Unitize in place (`n = self.Length(); if n > 1e-12: divide`).
void unitize(double v[3]) {
    const double len = std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    if (len > 1e-12) {
        v[0] /= len;
        v[1] /= len;
        v[2] /= len;
    }
}

}  // namespace

PyObject* align_to_vectors(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    if (!no_kwargs("ObjectClass.AlignToVectors", kwnames) ||
        !nargs_is("ObjectClass.AlignToVectors", nargs, 2, 2))
        return nullptr;
    double f[3], u[3];
    PyObject* fwd = args[0];
    PyObject* up = args[1];
    if (attr_float(fwd, n.x, &f[0]) < 0 || attr_float(fwd, n.y, &f[1]) < 0 ||
        attr_float(fwd, n.z, &f[2]) < 0)
        return nullptr;
    unitize(f);
    if (attr_float(up, n.x, &u[0]) < 0 || attr_float(up, n.y, &u[1]) < 0 ||
        attr_float(up, n.z, &u[2]) < 0)
        return nullptr;
    // Orthogonalise up against forward; right = forward x up (right-handed).
    const double dot = f[0] * u[0] + f[1] * u[1] + f[2] * u[2];
    double o[3] = {u[0] - dot * f[0], u[1] - dot * f[1], u[2] - dot * f[2]};
    unitize(o);
    double r[3] = {f[1] * o[2] - f[2] * o[1], f[2] * o[0] - f[0] * o[2],
                   f[0] * o[1] - f[1] * o[0]};
    unitize(r);
    const std::array<double, 9> r9 = {r[0], f[0], o[0], r[1], f[1], o[1], r[2], f[2], o[2]};
    return store_rotation(self, r9);
}

PyObject* no_op_args(PyObject*, PyObject* const*, Py_ssize_t, PyObject* kwnames) {
    if (!no_kwargs("no-op", kwnames)) return nullptr;
    Py_RETURN_NONE;
}

PyObject* no_op(PyObject*, PyObject*) { Py_RETURN_NONE; }

PyObject* place_object_by_name(PyObject* self, PyObject* name) {
    // MY SET's waypoint (type-checked), else the global registry's.
    PyObject* reg = mod_attr("engine.appc.placement", "_waypoint_registry");
    PyObject* wpcls = reg ? mod_attr("engine.appc.placement", "Waypoint") : nullptr;
    if (wpcls == nullptr) {
        Py_XDECREF(reg);
        return nullptr;
    }
    PyObject* wp = nullptr;
    PyObject* pset = get_containing_set(self, nullptr);
    bool ok = pset != nullptr;
    if (ok && pset != Py_None) {
        PyObject* cand = set_object_named(pset, name);  // A8c-4, M9
        ok = cand != nullptr;
        if (ok) {
            const int is = PyObject_IsInstance(cand, wpcls);
            if (is < 0) ok = false;
            if (is > 0) wp = Py_NewRef(cand);
            Py_DECREF(cand);
        }
    }
    Py_XDECREF(pset);
    if (ok && wp == nullptr) {
        wp = call_meth(reg, "get", {name});
        ok = wp != nullptr;
    }
    Py_DECREF(reg);
    Py_DECREF(wpcls);
    if (!ok) return nullptr;
    PyObject* out = Py_NewRef(Py_None);
    if (wp != Py_None) {
        // The waypoint's C getters (checkpoint A sweep A8c-4, M9).
        PyObject* loc = ncall(wp, "GetWorldLocation", {});
        PyObject* r1 = loc ? set_translate(self, loc) : nullptr;
        Py_XDECREF(loc);
        PyObject* rot = r1 ? ncall(wp, "GetWorldRotation", {}) : nullptr;
        PyObject* r2 = rot ? set_matrix_rotation(self, rot) : nullptr;
        Py_XDECREF(rot);
        Py_XDECREF(r1);
        if (r2 == nullptr) Py_CLEAR(out);
        Py_XDECREF(r2);
    }
    Py_DECREF(wp);
    return out;
}

PyObject* attach_object(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    if (!no_kwargs("ObjectClass.AttachObject", kwnames)) return nullptr;
    if (nargs == 0) Py_RETURN_NONE;
    // A ProximityCheck is anchored to this object's transform.
    PyObject* pc = mod_attr("engine.appc.ai", "ProximityCheck");
    if (pc == nullptr) return nullptr;
    const int is = PyObject_IsInstance(args[0], pc);
    Py_DECREF(pc);
    if (is < 0) return nullptr;
    if (is > 0 && PyObject_SetAttr(args[0], n.anchor, self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_delete_me(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    if (!no_kwargs("ObjectClass.SetDeleteMe", kwnames) ||
        !nargs_is("ObjectClass.SetDeleteMe", nargs, 0, 1))
        return nullptr;
    const int t = nargs == 0 ? 1 : PyObject_IsTrue(args[0]);
    if (t < 0) return nullptr;
    cb::ObjectRow* r = mrec(self, "SetDeleteMe");
    if (r == nullptr) return nullptr;
    r->members.delete_me = t != 0;
    // The native DeleteMe roster's flag (set_index.on_delete_me), its C
    // function (set_index.h; checkpoint A sweep A8c-3, H6).
    if (set_index::set_delete_me(self, t != 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* is_delete_me(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyLong_FromLong(r->members.delete_me ? 1 : 0) : nullptr;
}

PyObject* get_node(PyObject* self, PyObject*) {
    PyObject* cls = mod_attr("engine.appc.objects", "_ObjectNodeRef");
    if (cls == nullptr) return nullptr;
    PyObject* out = PyObject_CallOneArg(cls, self);
    Py_DECREF(cls);
    return out;
}

PyObject* get_anim_node(PyObject* self, PyObject*) {
    PyObject* cls = mod_attr("engine.appc.objects", "_NodeStub");
    if (cls == nullptr) return nullptr;
    PyObject* out = PyObject_CallNoArgs(cls);
    Py_DECREF(cls);
    return out;
}

PyObject* get_containing_set(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    if (r->_containing_set == -1) Py_RETURN_NONE;
    // The referent kept with the handle (set_containing_set): the set the
    // row names, or the one it could not name (-2).
    PyObject** dp = _PyObject_GetDictPtr(self);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    if (d != nullptr) {
        PyObject* keep = PyDict_GetItemWithError(d, n.keep);
        if (keep != nullptr) return Py_NewRef(keep);
        if (PyErr_Occurred()) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* get_containing_set_name(PyObject* self, PyObject*) {
    PyObject* s = get_containing_set(self, nullptr);
    if (s == nullptr) return nullptr;
    if (s == Py_None) {
        Py_DECREF(s);
        return PyUnicode_FromString("");
    }
    PyObject* out = call_meth(s, "GetName", {});
    Py_DECREF(s);
    return out;
}

// ── PhysicsObjectClass ──────────────────────────────────────────────────────

namespace {

// TGPoint3(v.x, v.y, v.z)'s three floats: 0, or -1.
int point_of(PyObject* v, double xyz[3]) {
    if (attr_float(v, n.x, &xyz[0]) < 0 || attr_float(v, n.y, &xyz[1]) < 0 ||
        attr_float(v, n.z, &xyz[2]) < 0)
        return -1;
    return 0;
}

}  // namespace

PyObject* set_velocity(PyObject* self, PyObject* v) {
    double xyz[3];
    if (point_of(v, xyz) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "PhysicsObjectClass.SetVelocity")) return nullptr;
    w.r->_velocity = cb::Vec3{xyz[0], xyz[1], xyz[2]};
    w.r->_velocity_state = 1;
    w.done();
    Py_RETURN_NONE;
}

PyObject* set_angular_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    static const char* const kQual = "PhysicsObjectClass.SetAngularVelocity";
    PyObject* v = nargs >= 1 ? args[0] : nullptr;
    PyObject* space = nargs >= 2 ? args[1] : nullptr;
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        PyObject** slot = PyUnicode_CompareWithASCIIString(kw, "v") == 0       ? &v
                          : PyUnicode_CompareWithASCIIString(kw, "space") == 0 ? &space
                                                                               : nullptr;
        if (slot == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", kQual,
                         kw);
            return nullptr;
        }
        if (*slot != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", kQual, kw);
            return nullptr;
        }
        *slot = args[nargs + k];
    }
    if (nargs > 2) return nargs_is(kQual, nargs, 1, 2), nullptr;
    if (v == nullptr) {
        PyErr_Format(PyExc_TypeError, "%s() missing 1 required positional argument: 'v'", kQual);
        return nullptr;
    }
    double xyz[3];
    if (point_of(v, xyz) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, kQual)) return nullptr;
    w.r->_angular_velocity = cb::Vec3{xyz[0], xyz[1], xyz[2]};
    w.r->_angular_velocity_state = 1;
    w.done();
    // The frame it was set in (E8M2's DIRECTION_MODEL_SPACE Matan), int().
    long long sp = 1;
    if (space != nullptr) {
        PyObject* i = PyNumber_Long(space);
        if (i == nullptr) return nullptr;
        sp = PyLong_AsLongLong(i);
        Py_DECREF(i);
        if (sp == -1 && PyErr_Occurred()) return nullptr;
        // Fetched again: int() may have run Python that grew the table and
        // moved the row (OD-R7).
        if (!wrec(self, &w, kQual)) return nullptr;
    }
    w.r->_angular_space = sp;
    w.r->_angular_space_set = 1;
    w.done();
    Py_RETURN_NONE;
}

namespace {

// `w = self._angular_velocity; return TGPoint3(w.x, w.y, w.z)`.
PyObject* angular_velocity(PyObject* self) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    if (r->_angular_velocity_state == 1)
        return tgpoint3(r->_angular_velocity[0], r->_angular_velocity[1], r->_angular_velocity[2]);
    // An unset spin reads None (the deleted optional point), whose `.x`
    // raises.
    PyErr_SetString(PyExc_AttributeError, "'NoneType' object has no attribute 'x'");
    return nullptr;
}

}  // namespace

PyObject* get_angular_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    static const char* const kQual = "PhysicsObjectClass.GetAngularVelocity";
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        if (PyUnicode_CompareWithASCIIString(kw, "space") != 0 || nargs >= 1) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", kQual,
                         kw);
            return nullptr;
        }
    }
    if (!nargs_is(kQual, nargs, 0, 1)) return nullptr;
    (void)args;
    return angular_velocity(self);
}

PyObject* get_angular_velocity_tg(PyObject* self, PyObject*) { return angular_velocity(self); }

PyObject* get_mass(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyFloat_FromDouble(r->_mass) : nullptr;
}

PyObject* set_mass(PyObject* self, PyObject* v) {
    double d;
    if (as_float(v, &d) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "PhysicsObjectClass.SetMass")) return nullptr;
    w.r->_mass = d;
    w.done();
    Py_RETURN_NONE;
}

PyObject* get_rotational_inertia(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyFloat_FromDouble(r->members.rotational_inertia) : nullptr;
}

PyObject* set_rotational_inertia(PyObject* self, PyObject* v) {
    double d;
    if (as_float(v, &d) < 0) return nullptr;
    cb::ObjectRow* r = mrec(self, "SetRotationalInertia");
    if (r == nullptr) return nullptr;
    r->members.rotational_inertia = d;
    Py_RETURN_NONE;
}

PyObject* zero(PyObject*, PyObject*) { return PyLong_FromLong(0); }

PyObject* false_(PyObject*, PyObject*) { Py_RETURN_FALSE; }

PyObject* set_static(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "PhysicsObjectClass.SetStatic")) return nullptr;
    w.r->_static = t;
    w.done();
    Py_RETURN_NONE;
}

PyObject* is_static(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyBool_FromLong(r->_static != 0) : nullptr;
}

PyObject* set_use_physics(PyObject* self, PyObject* v) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    cb::ObjectRow* r = mrec(self, "SetUsePhysics");
    if (r == nullptr) return nullptr;
    r->members.use_physics = t != 0;
    Py_RETURN_NONE;
}

PyObject* is_using_physics(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyBool_FromLong(r->members.use_physics) : nullptr;
}

PyObject* line_collides(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    if (!no_kwargs("PhysicsObjectClass.LineCollides", kwnames) ||
        !nargs_is("PhysicsObjectClass.LineCollides", nargs, 2, 2))
        return nullptr;
    // A SOLID ball: the closest point on p1->p2 within GetRadius() of the
    // centre; an unknown extent (r <= 0) fails safe to "collides".
    PyObject* c = mg::get_world_location(self, nullptr);
    if (c == nullptr) return nullptr;
    PyObject* rad = mg::get_radius(self, nullptr);
    double r, cx, cy, cz;
    const bool ok = rad != nullptr && as_float(rad, &r) == 0 && attr_float(c, n.x, &cx) == 0 &&
                    attr_float(c, n.y, &cy) == 0 && attr_float(c, n.z, &cz) == 0;
    Py_XDECREF(rad);
    Py_DECREF(c);
    if (!ok) return nullptr;
    if (r <= 0.0) return PyLong_FromLong(1);
    double p1[3], p2[3];
    if (point_of(args[0], p1) < 0 || point_of(args[1], p2) < 0) return nullptr;
    const double ax = p1[0] - cx, ay = p1[1] - cy, az = p1[2] - cz;
    const double bx = p2[0] - cx, by = p2[1] - cy, bz = p2[2] - cz;
    const double r2 = r * r;
    const double dx = bx - ax, dy = by - ay, dz = bz - az;
    const double seg2 = dx * dx + dy * dy + dz * dz;
    if (seg2 <= 1e-12) return PyLong_FromLong((ax * ax + ay * ay + az * az) <= r2 ? 1 : 0);
    double t = -(ax * dx + ay * dy + az * dz) / seg2;
    if (t < 0.0) t = 0.0;
    else if (t > 1.0) t = 1.0;
    const double qx = ax + dx * t, qy = ay + dy * t, qz = az + dz * t;
    const double closest2 = qx * qx + qy * qy + qz * qz;
    return PyLong_FromLong(closest2 <= r2 ? 1 : 0);
}

// ── DamageableObject ────────────────────────────────────────────────────────

PyObject* get_property_set(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, n.property_set);
}

PyObject* set_life_time(PyObject* self, PyObject* value) {
    double v;
    if (as_float(value, &v) < 0) {
        if (unheld()) {  // `except (TypeError, ValueError): return`
            PyErr_Clear();
            Py_RETURN_NONE;
        }
        return nullptr;
    }
    const int was = dying_of(self);
    if (was < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "DamageableObject.SetLifeTime")) return nullptr;
    w.r->_life_time = v;
    w.done();
    double th;
    if (dying_threshold(&th) < 0) return nullptr;
    if (v < th) {
        // object_lifetime.register's C function, directly (OVR-1 fix round
        // 1 F4: a patch of the module attribute is not called).
        if (countdown_walks::lifetime_register(self) < 0) return nullptr;
    }
    if (dying_edge(self, was) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_dying(PyObject* self, PyObject* v) {
    const int was = dying_of(self);
    if (was < 0) return nullptr;
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "DamageableObject.SetDying")) return nullptr;
    w.r->_dying = t;
    w.done();
    if (dying_edge(self, was) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_dead(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (!no_kwargs("DamageableObject.SetDead", kwnames) ||
        !nargs_is("DamageableObject.SetDead", nargs, 0, 1))
        return nullptr;
    // `bool(v) if v is not True else True`.
    int dead = 1;
    if (nargs == 1 && args[0] != Py_True) {
        dead = PyObject_IsTrue(args[0]);
        if (dead < 0) return nullptr;
    }
    Write w;
    if (!wrec(self, &w, "DamageableObject.SetDead")) return nullptr;
    const bool was = w.r->_dead != 0;
    w.r->_dead = dead;
    w.done();
    if (dead && !was) {
        PyObject* r = call_mod("engine.appc.ship_lifecycle", "publish_destroyed", {self});
        if (r == nullptr) return nullptr;
        Py_DECREF(r);
    }
    Py_RETURN_NONE;
}

PyObject* set_splash_damage(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    if (!no_kwargs("DamageableObject.SetSplashDamage", kwnames) ||
        !nargs_is("DamageableObject.SetSplashDamage", nargs, 2, 2))
        return nullptr;
    // `try: amount = float(..); radius = float(..) except (TypeError,
    // ValueError): pass` -- the amount stays written if the radius refuses.
    double a, r;
    if (as_float(args[0], &a) < 0) {
        if (!unheld()) return nullptr;
        PyErr_Clear();
        Py_RETURN_NONE;
    }
    Write w;
    if (!wrec(self, &w, "DamageableObject.SetSplashDamage")) return nullptr;
    w.r->_splash_damage = a;
    w.done();
    if (as_float(args[1], &r) < 0) {
        if (!unheld()) return nullptr;
        PyErr_Clear();
        Py_RETURN_NONE;
    }
    // Fetched again: float() may have run Python that grew the table and
    // moved the row (OD-R7).
    if (!wrec(self, &w, "DamageableObject.SetSplashDamage")) return nullptr;
    w.r->_splash_damage_radius = r;
    w.done();
    Py_RETURN_NONE;
}

PyObject* get_splash_damage(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyFloat_FromDouble(r->_splash_damage) : nullptr;
}

PyObject* get_splash_damage_radius(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    return r ? PyFloat_FromDouble(r->_splash_damage_radius) : nullptr;
}

// ── MetaNebula (T20 slice 20-NC) ────────────────────────────────────────────
// The deleted engine/appc/nebula.py bodies, over the record's `spheres`,
// `_damage`, `_fbm` (+ fbm_set) and `_seed` (+ seed_set): the deleted
// descriptors' (OwnedSpheres, OwnedOptTuple(2), OwnedVecTuple(3),
// OwnedVecTuple(3, optional)) values, every write THE MAIN-THREAD RULE
// first (the descriptors queued an off-main write; no engine caller makes
// one: Ruling T20-3).

namespace {

// float(x) of an int or float that is no str (native_combat._numbers'
// element rule), or the counted refusal under `field` of `whole`: "not a
// number: '<type>'", or float()'s OverflowError text. 0, or -1.
int nebula_number(const char* field, PyObject* whole, PyObject* x, double* out) {
    if (PyUnicode_Check(x) || PyBytes_Check(x) || !(PyLong_Check(x) || PyFloat_Check(x))) {
        PyObject* tn = PyType_GetName(Py_TYPE(x));
        if (tn == nullptr) return -1;
        PyObject* why = PyUnicode_FromFormat("not a number: %R", tn);
        Py_DECREF(tn);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(field, whole, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    const double d = PyFloat_AsDouble(x);
    if (d == -1.0 && PyErr_Occurred()) {
        if (!PyErr_ExceptionMatches(PyExc_OverflowError) &&
            !PyErr_ExceptionMatches(PyExc_TypeError))
            return -1;
        PyObject *t, *v, *tb;
        PyErr_Fetch(&t, &v, &tb);
        PyObject* why = v != nullptr ? PyObject_Str(v) : nullptr;
        Py_XDECREF(t);
        Py_XDECREF(v);
        Py_XDECREF(tb);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(field, whole, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    *out = d;
    return 0;
}

// native_combat._numbers(v, n, what) under `field` of `whole`: exactly a
// list or tuple of n numbers, each float(); else "<what> needs <n> numbers,
// not '<type>'" (or `shape_why`, when given, the OwnedOptTuple text). 0, or
// -1 with the counted refusal.
int nebula_numbers(const char* field, PyObject* whole, PyObject* v, Py_ssize_t count,
                   const char* what, const char* shape_why, double* out) {
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v)) || PySequence_Size(v) != count) {
        if (shape_why != nullptr) return refusals::cannot_hold(field, whole, shape_why);
        PyObject* tn = PyType_GetName(Py_TYPE(v));
        if (tn == nullptr) return -1;
        PyObject* why = PyUnicode_FromFormat("%s needs %zd numbers, not %R", what, count, tn);
        Py_DECREF(tn);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(field, whole, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    PyObject* f = PySequence_Fast(v, "a sequence");
    if (f == nullptr) return -1;
    for (Py_ssize_t i = 0; i < count; ++i) {
        if (nebula_number(field, whole, PySequence_Fast_GET_ITEM(f, i), &out[i]) < 0) {
            Py_DECREF(f);
            return -1;
        }
    }
    Py_DECREF(f);
    return 0;
}

// OwnedSpheres._validate: a list or tuple of 4-sequences of numbers. 0, or
// -1 with the counted refusal under "_spheres".
int nebula_spheres(PyObject* v, std::vector<cb::Sphere>* out) {
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v))) {
        PyObject* tn = PyType_GetName(Py_TYPE(v));
        if (tn == nullptr) return -1;
        PyObject* why = PyUnicode_FromFormat("needs a list of spheres, not %R", tn);
        Py_DECREF(tn);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold("_spheres", v, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    PyObject* f = PySequence_Fast(v, "a sequence");
    if (f == nullptr) return -1;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(f); ++i) {
        double s[4];
        if (nebula_numbers("_spheres", v, PySequence_Fast_GET_ITEM(f, i), 4, "a sphere", nullptr,
                           s) < 0) {
            Py_DECREF(f);
            return -1;
        }
        out->push_back(cb::Sphere{s[0], s[1], s[2], s[3]});
    }
    Py_DECREF(f);
    return 0;
}

PyObject* float_tuple(const double* v, std::size_t count) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(count));
    if (t == nullptr) return nullptr;
    for (std::size_t i = 0; i < count; ++i) {
        PyObject* x = PyFloat_FromDouble(v[i]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
    }
    return t;
}

// The builders below take their values BY VALUE (CPA-66; T20 slice 20-NC fix
// round 1, X-I1): each allocates (PyList_New / PyTuple_New), which on 3.11
// may run a collection whose callbacks and finalizers are Python -- able to
// write the record or grow the row table and free the buffer a reference
// into the row points at. A caller copies the record's values first.
PyObject* spheres_of(const std::vector<cb::Sphere> spheres, bool as_list) {
    const Py_ssize_t count = static_cast<Py_ssize_t>(spheres.size());
    PyObject* out = as_list ? PyList_New(count) : PyTuple_New(count);
    if (out == nullptr) return nullptr;
    for (Py_ssize_t i = 0; i < count; ++i) {
        const cb::Sphere& sp = spheres[static_cast<std::size_t>(i)];
        const double v[4] = {sp.x, sp.y, sp.z, sp.r};
        PyObject* t = float_tuple(v, 4);
        if (t == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        if (as_list)
            PyList_SET_ITEM(out, i, t);
        else
            PyTuple_SET_ITEM(out, i, t);
    }
    return out;
}

PyObject* vec3_or_none(const cb::Vec3 v, bool set) {
    if (!set) Py_RETURN_NONE;
    return float_tuple(v.data(), 3);
}

PyObject* floats_or_none(const std::vector<double> v) {
    if (v.empty()) Py_RETURN_NONE;
    return float_tuple(v.data(), v.size());
}

// MetaNebula.__init__'s four owned writes (object_init "nebula"): no
// spheres, damage (0.0, 0.0), the fbm dials engine.appc.nebula's
// DEFAULT_FBM_DIALS (read by name at each init: profile_builder reads the
// same constant), the seed unset. 0, or -1.
int nebula_init(PyObject* self) {
    if (refuse_off_main(self, "__init__") < 0) return -1;
    PyObject* dials = mod_attr("engine.appc.nebula", "DEFAULT_FBM_DIALS");
    if (dials == nullptr) return -1;
    double fbm[3];
    int rc = dials == Py_None
                 ? refusals::cannot_hold("_fbm", dials, "_fbm is not optional")
                 : nebula_numbers("_fbm", dials, dials, 3, "_fbm", nullptr, fbm);
    Py_DECREF(dials);
    if (rc < 0) return -1;
    // Fetched after the read (a module attribute read may run Python).
    Write w;
    if (!wrec(self, &w, "__init__")) return -1;
    w.r->spheres.clear();
    w.r->_damage.assign({0.0, 0.0});
    w.r->_fbm = cb::Vec3{fbm[0], fbm[1], fbm[2]};
    w.r->fbm_set = true;
    w.r->_seed = cb::Vec3{0.0, 0.0, 0.0};
    w.r->seed_set = false;
    w.done();
    return 0;
}

}  // namespace

// AddNebulaSphere(x, y, z, radius): THE MAIN-THREAD RULE first; float() of
// each, in argument order (an error propagates, nothing written); appended.
PyObject* add_nebula_sphere(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    static const char* const kM = "MetaNebula.AddNebulaSphere";
    if (!no_kwargs(kM, kwnames) || !nargs_is(kM, nargs, 4, 4)) return nullptr;
    if (refuse_off_main(self, kM) < 0) return nullptr;
    double v[4];
    for (int i = 0; i < 4; ++i)
        if (as_float(args[i], &v[i]) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, kM)) return nullptr;
    w.r->spheres.push_back(cb::Sphere{v[0], v[1], v[2], v[3]});
    w.done();
    Py_RETURN_NONE;
}

// GetNebulaSpheres(): a fresh list of fresh (x, y, z, r) float tuples.
PyObject* get_nebula_spheres(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    std::vector<cb::Sphere> spheres = r->spheres;  // copied before any allocation
    return spheres_of(std::move(spheres), true);
}

// SetupDamage(hull, shields=None): THE MAIN-THREAD RULE first; with no (or
// a None) shields (0.0, 0.0), hull unread (Multi6's one-argument form arms
// nothing, stbc-oracle bible §15); else (float(hull), float(shields)).
PyObject* setup_damage(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames) {
    static const char* const kM = "MetaNebula.SetupDamage";
    if (!no_kwargs(kM, kwnames) || !nargs_is(kM, nargs, 1, 2)) return nullptr;
    if (refuse_off_main(self, kM) < 0) return nullptr;
    double hull = 0.0, shields = 0.0;
    if (nargs == 2 && args[1] != Py_None) {
        if (as_float(args[0], &hull) < 0 || as_float(args[1], &shields) < 0) return nullptr;
    }
    Write w;
    if (!wrec(self, &w, kM)) return nullptr;
    w.r->_damage.assign({hull, shields});
    w.done();
    Py_RETURN_NONE;
}

// GetDamage(): (hull, shields) as floats, or None for an empty record (a
// raw `_damage = None`; the native tracker refuses that nebula).
PyObject* get_damage(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    std::vector<double> damage = r->_damage;  // copied before any allocation
    return floats_or_none(std::move(damage));
}

// IsObjectInNebula(obj): obj.GetWorldLocation() as native code calls it (an
// App object's C getter, any other object's attribute: NC-2), its x, y, z
// read once, then the first sphere holding the point (Python's
// dx*dx + dy*dy + dz*dz <= rad*rad, unfused: nebula_density.h
// point_in_spheres, its exact twin): 1, else 0.
PyObject* is_object_in_nebula(PyObject* self, PyObject* obj) {
    // Routed by the argument's REAL type (Ruling CPA-77; CPA-66(1): the
    // deleted Python's plain attribute call is the C entry, called
    // directly, so the App-call observer sees none): what is no ObjectClass
    // has no C GetWorldLocation and raises; no attribute is asked.
    const int is = is_object(obj);
    if (is < 0) return nullptr;
    const method_table::Entry* e =
        is ? method_table::resolve_fixed(obj, "GetWorldLocation") : nullptr;
    if (e == nullptr) {
        PyErr_Format(PyExc_RuntimeError,
                     "MetaNebula.IsObjectInNebula: %.200s is no ObjectClass (no C "
                     "GetWorldLocation to call)",
                     Py_TYPE(obj)->tp_name);
        return nullptr;
    }
    PyObject* loc = method_table::call_fixed0(*e, obj);
    if (loc == nullptr) return nullptr;
    double p[3];
    const int rc = attr_float(loc, n.x, &p[0]) < 0 || attr_float(loc, n.y, &p[1]) < 0 ||
                           attr_float(loc, n.z, &p[2]) < 0
                       ? -1
                       : 0;
    Py_DECREF(loc);
    if (rc < 0) return nullptr;
    // Fetched after the calls (Python ran: CPA-66).
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    return PyLong_FromLong(
        cb::point_in_spheres(r->spheres.data(), r->spheres.size(), p[0], p[1], p[2]) ? 1 : 0);
}

// SetFbmDials(freq, gain, floor): THE MAIN-THREAD RULE first; float() of
// each in order (an error propagates, nothing written).
PyObject* set_fbm_dials(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    static const char* const kM = "MetaNebula.SetFbmDials";
    if (!no_kwargs(kM, kwnames) || !nargs_is(kM, nargs, 3, 3)) return nullptr;
    if (refuse_off_main(self, kM) < 0) return nullptr;
    double v[3];
    for (int i = 0; i < 3; ++i)
        if (as_float(args[i], &v[i]) < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, kM)) return nullptr;
    w.r->_fbm = cb::Vec3{v[0], v[1], v[2]};
    w.r->fbm_set = true;
    w.done();
    Py_RETURN_NONE;
}

// GetFbmDials(): (freq, gain, density_floor); AttributeError "_fbm" for a
// record that never had them (a subclass that skipped MetaNebula.__init__,
// the deleted non-optional descriptor's unset read).
PyObject* get_fbm_dials(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    if (!r->fbm_set) {
        PyErr_SetString(PyExc_AttributeError, "_fbm");
        return nullptr;
    }
    const cb::Vec3 fbm = r->_fbm;  // copied before any allocation
    return float_tuple(fbm.data(), 3);
}

// GetSeed(): the cached seed; else nebula_density.seed_for of the first
// sphere's centre, or of (0, 0, 0) with none, WRITTEN (cached: the deleted
// body's `self._seed = ...`) and returned. Deriving writes, so it is THE
// MAIN-THREAD RULE's (RuntimeError off the main thread, nothing written); a
// cached seed reads on any thread. (sensor_detect.cc's twin derives without
// caching: ruling R10.)
PyObject* get_seed(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = rec(self);
    if (r == nullptr) return nullptr;
    if (r->seed_set) {
        const cb::Vec3 cached = r->_seed;  // copied before any allocation
        return float_tuple(cached.data(), 3);
    }
    if (refuse_off_main(self, "MetaNebula.GetSeed") < 0) return nullptr;
    Write w;
    if (!wrec(self, &w, "MetaNebula.GetSeed")) return nullptr;
    double c[3] = {0.0, 0.0, 0.0};
    if (!w.r->spheres.empty()) {
        c[0] = w.r->spheres[0].x;
        c[1] = w.r->spheres[0].y;
        c[2] = w.r->spheres[0].z;
    }
    double seed[3];
    cb::seed_for(c[0], c[1], c[2], seed);
    w.r->_seed = cb::Vec3{seed[0], seed[1], seed[2]};
    w.r->seed_set = true;
    w.done();
    return float_tuple(seed, 3);
}

PyObject* get_cloned_model_radius(PyObject* self, PyObject*) {
    return mg::get_radius(self, nullptr);
}

PyObject* set_collisions_on(PyObject* self, PyObject* v) {
    return call_mod_none("engine.appc.collision_state", "set_collisions_on", {self, v});
}

PyObject* can_collide(PyObject* self, PyObject*) {
    PyObject* r = call_mod("engine.appc.collision_state", "collisions_on", {self});
    if (r == nullptr) return nullptr;
    const int t = PyObject_IsTrue(r);
    Py_DECREF(r);
    if (t < 0) return nullptr;
    return PyLong_FromLong(t ? 1 : 0);
}

PyObject* enable_collisions_with(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (!no_kwargs("DamageableObject.EnableCollisionsWith", kwnames) ||
        !nargs_is("DamageableObject.EnableCollisionsWith", nargs, 2, 2))
        return nullptr;
    PyObject* oid = dauntless::host::object_ids::obj_id(args[0]);  // the C function (Ruling OVR-1)
    if (oid == nullptr) return nullptr;
    PyObject* out =
        call_mod_none("engine.appc.collision_state", "set_collision_with", {self, oid, args[1]});
    Py_DECREF(oid);
    return out;
}

PyObject* disable_glow_alpha_maps(PyObject* self, PyObject*) {
    return call_mod_none("engine.appc.glow_maps", "disable_object", {self});
}

PyObject* remove_visible_damage(PyObject* self, PyObject*) {
    // visible_damage.clear_for's C function, directly (OVR-1 fix round 1
    // F4: a patch of the module attribute is not called).
    if (damage_queues::vd_clear_for(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_vis_radius_mod(PyObject* self, PyObject* v) {
    double d;
    if (as_float(v, &d) < 0) {
        if (!unheld()) return nullptr;
        PyErr_Clear();
        Py_RETURN_NONE;
    }
    cb::ObjectRow* r = mrec(self, "SetVisibleDamageRadiusModifier");
    if (r == nullptr) return nullptr;
    r->members.vis_dmg_radius_mod = d;
    Py_RETURN_NONE;
}

PyObject* set_vis_strength_mod(PyObject* self, PyObject* v) {
    double d;
    if (as_float(v, &d) < 0) {
        if (!unheld()) return nullptr;
        PyErr_Clear();
        Py_RETURN_NONE;
    }
    cb::ObjectRow* r = mrec(self, "SetVisibleDamageStrengthModifier");
    if (r == nullptr) return nullptr;
    r->members.vis_dmg_strength_mod = d;
    Py_RETURN_NONE;
}

// ── ObjectGroup ─────────────────────────────────────────────────────────────

PyObject* group_add_name(PyObject* self, PyObject* name) {
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return nullptr;
    const int in = PySequence_Contains(names, name);
    int rc = in < 0 ? -1 : 0;
    if (in == 0) {
        PyObject* r = call_meth(names, "append", {name});
        rc = r ? index_add(name, self) : -1;
        Py_XDECREF(r);
    }
    Py_DECREF(names);
    if (rc < 0) return nullptr;
    // self._event_flags.setdefault(name, set()).update(self._default_flags)
    PyObject* ef = PyObject_GetAttr(self, n.event_flags);
    PyObject* empty = ef ? PySet_New(nullptr) : nullptr;
    PyObject* f = empty ? call_meth(ef, "setdefault", {name, empty}) : nullptr;
    Py_XDECREF(empty);
    Py_XDECREF(ef);
    PyObject* df = f ? PyObject_GetAttr(self, n.default_flags) : nullptr;
    PyObject* r = df ? call_meth(f, "update", {df}) : nullptr;
    Py_XDECREF(df);
    Py_XDECREF(f);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    if (in == 0 && mark_changed(self, name, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* group_remove_name(PyObject* self, PyObject* name) {
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return nullptr;
    const int in = PySequence_Contains(names, name);
    int rc = in < 0 ? -1 : 0;
    if (in > 0) {
        PyObject* r = call_meth(names, "remove", {name});
        rc = r ? index_drop(name, self) : -1;
        Py_XDECREF(r);
    }
    Py_DECREF(names);
    if (rc < 0) return nullptr;
    PyObject* ef = PyObject_GetAttr(self, n.event_flags);
    PyObject* flags = ef ? call_meth(ef, "pop", {name, Py_None}) : nullptr;
    Py_XDECREF(ef);
    if (flags == nullptr) return nullptr;
    // Measured on the original: a remove posts even for an absent name.
    rc = mark_changed(self, name, flags);
    Py_DECREF(flags);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* group_remove_all_names(PyObject* self, PyObject*) {
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return nullptr;
    PyObject* seq = PySequence_Fast(names, "_names");
    if (seq == nullptr) {
        Py_DECREF(names);
        return nullptr;
    }
    for (Py_ssize_t k = 0; k < PySequence_Fast_GET_SIZE(seq); ++k) {
        if (index_drop(PySequence_Fast_GET_ITEM(seq, k), self) < 0) {
            Py_DECREF(seq);
            Py_DECREF(names);
            return nullptr;
        }
    }
    Py_DECREF(seq);
    PyObject* old = PyObject_GetAttr(self, n.event_flags);
    PyObject* cleared = old ? call_meth(names, "clear", {}) : nullptr;
    Py_DECREF(names);
    Py_XDECREF(cleared);
    PyObject* fresh = cleared ? PyDict_New() : nullptr;
    const int rc = fresh ? PyObject_SetAttr(self, n.event_flags, fresh) : -1;
    Py_XDECREF(fresh);
    if (rc < 0) {
        Py_XDECREF(old);
        return nullptr;
    }
    // set().union(*old.values()) if old else None
    PyObject* flags = Py_NewRef(Py_None);
    const int any = PyObject_IsTrue(old);
    if (any < 0) {
        Py_DECREF(old);
        Py_DECREF(flags);
        return nullptr;
    }
    if (any) {
        Py_DECREF(flags);
        flags = PySet_New(nullptr);
        PyObject* vals = flags ? call_meth(old, "values", {}) : nullptr;
        PyObject* it = vals ? PyObject_GetIter(vals) : nullptr;
        Py_XDECREF(vals);
        PyObject* item;
        bool ok = it != nullptr;
        while (ok && (item = PyIter_Next(it)) != nullptr) {
            PyObject* r = call_meth(flags, "update", {item});
            Py_DECREF(item);
            ok = r != nullptr;
            Py_XDECREF(r);
        }
        Py_XDECREF(it);
        if (!ok || PyErr_Occurred()) {
            Py_DECREF(old);
            Py_XDECREF(flags);
            return nullptr;
        }
    }
    Py_DECREF(old);
    const int mc = mark_changed(self, Py_None, flags);
    Py_DECREF(flags);
    if (mc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* group_is_name_in_group(PyObject* self, PyObject* name) {
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return nullptr;
    const int in = PySequence_Contains(names, name);
    Py_DECREF(names);
    return in < 0 ? nullptr : PyLong_FromLong(in);
}

PyObject* group_num_active(PyObject* self, PyObject*) {
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return nullptr;
    const Py_ssize_t k = PyObject_Length(names);
    Py_DECREF(names);
    return k < 0 ? nullptr : PyLong_FromSsize_t(k);
}

PyObject* group_name_tuple(PyObject* self, PyObject*) {
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return nullptr;
    PyObject* t = PySequence_Tuple(names);
    Py_DECREF(names);
    return t;
}

namespace {

// [pSet.GetObject(name) for each watched name, if not None] appended to
// `out` (`unique`: `obj not in result` first). 0, -1.
int collect_in_set(PyObject* self, PyObject* set, PyObject* out, bool unique) {
    const int has = PyObject_HasAttr(set, n.get_object);
    PyObject* names = PyObject_GetAttr(self, n.names);
    if (names == nullptr) return -1;
    PyObject* it = PyObject_GetIter(names);
    Py_DECREF(names);
    if (it == nullptr) return -1;
    PyObject* name;
    while ((name = PyIter_Next(it)) != nullptr) {
        // The set's C GetObject (set_object_named; checkpoint A sweep A8c-4, M10).
        PyObject* obj = has ? set_object_named(set, name) : Py_NewRef(Py_None);
        Py_DECREF(name);
        if (obj == nullptr) {
            Py_DECREF(it);
            return -1;
        }
        int add = obj != Py_None;
        if (add && unique) {
            const int in = PySequence_Contains(out, obj);
            add = in < 0 ? -1 : !in;
        }
        const int rc = add < 0 ? -1 : (add ? PyList_Append(out, obj) : 0);
        Py_DECREF(obj);
        if (rc < 0) {
            Py_DECREF(it);
            return -1;
        }
    }
    Py_DECREF(it);
    return PyErr_Occurred() ? -1 : 0;
}

}  // namespace

PyObject* group_active_in_set(PyObject* self, PyObject* set) {
    if (set == Py_None) return PyTuple_New(0);
    PyObject* out = PyList_New(0);
    if (out == nullptr || collect_in_set(self, set, out, false) < 0) {
        Py_XDECREF(out);
        return nullptr;
    }
    PyObject* t = PyList_AsTuple(out);
    Py_DECREF(out);
    return t;
}

PyObject* group_active(PyObject* self, PyObject*) {
    PyObject* app = PyImport_ImportModule("App");
    if (app == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_ImportError)) return nullptr;
        PyErr_Clear();
        return PyTuple_New(0);
    }
    PyObject* sm = PyObject_GetAttrString(app, "g_kSetManager");
    Py_DECREF(app);
    PyObject* sets = sm ? PyObject_GetAttr(sm, n.sets) : nullptr;
    Py_XDECREF(sm);
    PyObject* vals = sets ? call_meth(sets, "values", {}) : nullptr;
    Py_XDECREF(sets);
    PyObject* it = vals ? PyObject_GetIter(vals) : nullptr;
    Py_XDECREF(vals);
    if (it == nullptr) return nullptr;
    PyObject* out = PyList_New(0);
    PyObject* s;
    bool ok = out != nullptr;
    while (ok && (s = PyIter_Next(it)) != nullptr) {
        ok = collect_in_set(self, s, out, true) == 0;
        Py_DECREF(s);
    }
    Py_DECREF(it);
    if (!ok || PyErr_Occurred()) {
        Py_XDECREF(out);
        return nullptr;
    }
    PyObject* t = PyList_AsTuple(out);
    Py_DECREF(out);
    return t;
}

PyObject* group_set_event_flag(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    if (!no_kwargs("ObjectGroup.SetEventFlag", kwnames)) return nullptr;
    // Self-healing membership: (re-)arming flags lists the group again.
    if (register_group(self) < 0) return nullptr;
    if (nargs == 1) {
        PyObject* flag = PyNumber_Long(args[0]);
        if (flag == nullptr) return nullptr;
        PyObject* df = PyObject_GetAttr(self, n.default_flags);
        PyObject* r = df ? call_meth(df, "add", {flag}) : nullptr;
        Py_XDECREF(df);
        bool ok = r != nullptr;
        Py_XDECREF(r);
        PyObject* names = ok ? PyObject_GetAttr(self, n.names) : nullptr;
        PyObject* ef = names ? PyObject_GetAttr(self, n.event_flags) : nullptr;
        PyObject* it = ef ? PyObject_GetIter(names) : nullptr;
        PyObject* name;
        ok = it != nullptr;
        while (ok && (name = PyIter_Next(it)) != nullptr) {
            PyObject* empty = PySet_New(nullptr);
            PyObject* s = empty ? call_meth(ef, "setdefault", {name, empty}) : nullptr;
            Py_XDECREF(empty);
            Py_DECREF(name);
            PyObject* a = s ? call_meth(s, "add", {flag}) : nullptr;
            Py_XDECREF(s);
            ok = a != nullptr;
            Py_XDECREF(a);
        }
        Py_XDECREF(it);
        Py_XDECREF(ef);
        Py_XDECREF(names);
        Py_DECREF(flag);
        if (!ok || PyErr_Occurred()) return nullptr;
    } else if (nargs == 2) {
        PyObject* ef = PyObject_GetAttr(self, n.event_flags);
        PyObject* empty = ef ? PySet_New(nullptr) : nullptr;
        PyObject* s = empty ? call_meth(ef, "setdefault", {args[0], empty}) : nullptr;
        Py_XDECREF(empty);
        Py_XDECREF(ef);
        PyObject* flag = s ? PyNumber_Long(args[1]) : nullptr;
        PyObject* a = flag ? call_meth(s, "add", {flag}) : nullptr;
        Py_XDECREF(flag);
        Py_XDECREF(s);
        if (a == nullptr) return nullptr;
        Py_DECREF(a);
    }
    Py_RETURN_NONE;
}

PyObject* group_clear_event_flag(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (!no_kwargs("ObjectGroup.ClearEventFlag", kwnames) ||
        !nargs_is("ObjectGroup.ClearEventFlag", nargs, 2, 2))
        return nullptr;
    PyObject* ef = PyObject_GetAttr(self, n.event_flags);
    PyObject* flags = ef ? call_meth(ef, "get", {args[0]}) : nullptr;
    Py_XDECREF(ef);
    if (flags == nullptr) return nullptr;
    PyObject* out = Py_NewRef(Py_None);
    if (flags != Py_None) {
        PyObject* flag = PyNumber_Long(args[1]);
        PyObject* r = flag ? call_meth(flags, "discard", {flag}) : nullptr;
        Py_XDECREF(flag);
        if (r == nullptr) Py_CLEAR(out);
        Py_XDECREF(r);
    }
    Py_DECREF(flags);
    return out;
}

PyObject* group_is_event_flag_set(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    if (!no_kwargs("ObjectGroup.IsEventFlagSet", kwnames) ||
        !nargs_is("ObjectGroup.IsEventFlagSet", nargs, 2, 2))
        return nullptr;
    PyObject* flag = PyNumber_Long(args[1]);
    if (flag == nullptr) return nullptr;
    PyObject* ef = PyObject_GetAttr(self, n.event_flags);
    PyObject* empty = ef ? PySet_New(nullptr) : nullptr;
    PyObject* f = empty ? call_meth(ef, "get", {args[0], empty}) : nullptr;
    Py_XDECREF(empty);
    Py_XDECREF(ef);
    const int in = f ? PySequence_Contains(f, flag) : -1;
    Py_XDECREF(f);
    Py_DECREF(flag);
    return in < 0 ? nullptr : PyLong_FromLong(in);
}

PyObject* info_add_name_and_info(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (!no_kwargs("ObjectGroupWithInfo.AddNameAndInfo", kwnames) ||
        !nargs_is("ObjectGroupWithInfo.AddNameAndInfo", nargs, 2, 2))
        return nullptr;
    // Info first: a GROUP_CHANGED handler may read it.
    PyObject* info = PyObject_GetAttr(self, n.info);
    const int rc = info ? PyObject_SetItem(info, args[0], args[1]) : -1;
    Py_XDECREF(info);
    if (rc < 0) return nullptr;
    return group_add_name(self, args[0]);
}

PyObject* info_get_info(PyObject* self, PyObject* name) {
    PyObject* info = PyObject_GetAttr(self, n.info);
    if (info == nullptr) return nullptr;
    PyObject* out = call_meth(info, "get", {name});
    Py_DECREF(info);
    return out;
}

PyObject* info_remove_name(PyObject* self, PyObject* name) {
    PyObject* r = group_remove_name(self, name);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    PyObject* info = PyObject_GetAttr(self, n.info);
    PyObject* p = info ? call_meth(info, "pop", {name, Py_None}) : nullptr;
    Py_XDECREF(info);
    if (p == nullptr) return nullptr;
    Py_DECREF(p);
    Py_RETURN_NONE;
}

// ── The module surface ──────────────────────────────────────────────────────

namespace {

PyObject* py_object_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyType_Check(args[0]) || !PyType_Check(args[1]) ||
        !PyType_Check(args[2])) {
        PyErr_SetString(PyExc_TypeError,
                        "object_install(ObjectClass, DamageableObject, ObjectGroup)");
        return nullptr;
    }
    Py_XSETREF(g_object_cls, Py_NewRef(args[0]));
    Py_XSETREF(g_damageable_cls, Py_NewRef(args[1]));
    Py_XSETREF(g_group_cls, Py_NewRef(args[2]));
    Py_RETURN_NONE;
}

// object_init(obj, kind): `kind`'s __init__ defaults written into the
// record (parked while the object has no row), as the deleted __init__
// bodies assigned them; a second __init__ resets them the same way.
PyObject* py_object_init(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !native_base::check(args[0]) || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "object_init(obj, kind)");
        return nullptr;
    }
    PyObject* self = args[0];
    const char* kind = PyUnicode_AsUTF8(args[1]);
    if (kind == nullptr) return nullptr;
    if (std::strcmp(kind, "nebula") == 0) {
        // MetaNebula.__init__'s (T20 slice 20-NC): its own order (the
        // module constant read before the record is fetched).
        if (nebula_init(self) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    Write w;
    if (!wrec(self, &w, "object_init")) return nullptr;
    if (std::strcmp(kind, "object") == 0) {
        // The deleted body's order: the name stores, the scalars, the keep's
        // drop, the members. The stores (a __setattr__) and the drop (the
        // old set's dealloc) may run Python that grows the table and moves
        // the row (OD-R7), so the row is fetched again after each (A6-1 fix
        // round 1, M1: a dealloc the drop runs reads a row naming no set).
        PyObject* empty = PyUnicode_FromString("");
        if (empty == nullptr) return nullptr;
        const int rc = PyObject_SetAttr(self, n.name, empty) < 0 ||
                               PyObject_SetAttr(self, n.display_name, empty) < 0 ||
                               PyObject_SetAttr(self, n.script, empty) < 0
                           ? -1
                           : 0;
        Py_DECREF(empty);
        if (rc < 0) return nullptr;
        if (!wrec(self, &w, "object_init")) return nullptr;
        w.r->_radius = 0.0;
        w.r->_scale = 1.0;
        w.r->_hidden = 0;
        w.r->_containing_set = -1;
        PyObject** dp = _PyObject_GetDictPtr(self);
        if (dp != nullptr && *dp != nullptr && PyDict_DelItem(*dp, n.keep) < 0) {
            if (!PyErr_ExceptionMatches(PyExc_KeyError)) return nullptr;
            PyErr_Clear();
        }
        if (!wrec(self, &w, "object_init")) return nullptr;
    }
    cb::ObjectRow& r = *w.r;
    if (std::strcmp(kind, "object") == 0) {
        r.members.delete_me = false;
        r.members.hailable = false;
        r.members.scannable = true;
        r.members.targetable = true;
    } else if (std::strcmp(kind, "physics") == 0) {
        r._velocity = cb::Vec3{0.0, 0.0, 0.0};
        r._velocity_state = 1;
        r._angular_velocity = cb::Vec3{0.0, 0.0, 0.0};
        r._angular_velocity_state = 1;
        r._mass = 0.0;
        r.members.rotational_inertia = 0.0;
        r._static = 0;
        r.members.use_physics = false;
    } else if (std::strcmp(kind, "damageable") == 0) {
        r.members.vis_dmg_radius_mod = 1.0;
        r.members.vis_dmg_strength_mod = 1.0;
        r._splash_damage = 0.0;
        r._splash_damage_radius = 0.0;
        r._dying = 0;
        r._dead = 0;
        r._life_time = 1.0e30;  // objects.LIFETIME_UNSET
    } else if (std::strcmp(kind, "ship") == 0) {
        r.members.hailable = true;  // ShipClass: hailable by default
        // ShipClass.__init__'s deleted `_articulation_leaf = None` and
        // `_nebula_sensor_saved = False` / `_base = 0.0` (Task 16).
        r.members.art_leaf_set = false;
        r.members.art_leaf.clear();
        r.members.art_leaf_lower.clear();
        r.art_leaf = -1;
        r.nebula_sensor_saved = 0;
        r.nebula_sensor_base = 0.0;
        // The ship's identity and flags (C runtime phase 2 Task 13,
        // ships_native.h), as the deleted ShipClass.__init__ assigned them;
        // its Python-object slots in the instance dict.
        r.members.genus = r.members.species = r.members.affiliation = 0;
        r.members.damage_resolution = 0.0;
        r.members.specular_ks = 0.0;
        r.members.specular_ks_set = false;
        r.members.net_player_id = -1;
        r.members.docked = false;
        r.members.destroy_broken_systems = true;
        // The row-backed state's defaults (Task 13 fix round 1: written here,
        // never through the bridge's owned descriptors, by ShipClass.__init__
        // before it): no AI, no target, no lock, no manual offset, every
        // slot empty, hurtable, not invincible, not stationary, RED alert.
        r.ai_root = -1;
        r.has_ai = 0;
        r.ship_target = -1;
        r.has_target = 0;
        r._target_subsystem = -1;
        r._use_target_offset = 0;
        r.manual_offset_set = false;
        r._manual_target_offset = cb::Vec3{0.0, 0.0, 0.0};
        r._sensor_subsystem = r._impulse_engine_subsystem = r._warp_engine_subsystem = -1;
        r._torpedo_system = r._phaser_system = r._pulse_weapon_system = -1;
        r._tractor_beam_system = r._shield_subsystem = r._power_subsystem = -1;
        r._repair_subsystem = r._cloaking_subsystem = r._hull = -1;
        r._powered_consumers.clear();
        r._hurtable = 1;
        r._invincible = 0;
        r._stationary = 0;
        r.alert_level = 2;  // ShipClass.RED_ALERT (bible §13 N2)
        // The motion law's state, as the deleted ShipClass.__init__ assigned
        // it (T20 slice 20-M2): no velocity vector, no commanded
        // acceleration, no keyboard turn fraction, and a body rate of
        // TGPoint3(0.0, 0.0, 0.0) -- SET (state 1), unlike every other
        // object's, which kernel M refuses to step.
        r._motion_vel.clear();
        r._acceleration.clear();
        r._target_angular_velocity_fraction = cb::Vec3{0.0, 0.0, 0.0};
        r._target_angular_velocity_fraction_state = 0;
        r._current_angular_velocity = cb::Vec3{0.0, 0.0, 0.0};
        r._current_angular_velocity_state = 1;
        // Last: these stores may run Python (OD-R7), so the row is not
        // touched after them.
        PyObject* empty = PyUnicode_FromString("");
        PyObject* zero = empty ? PyLong_FromLong(0) : nullptr;
        PyObject* emitters = zero ? PyList_New(0) : nullptr;
        int rc = emitters == nullptr ? -1 : 0;
        for (const char* a : {"_ship_name", "_ai_string", "_model_filename",
                              "_death_explosion_sound"})
            if (rc == 0) rc = PyObject_SetAttrString(self, a, empty);
        if (rc == 0) rc = PyObject_SetAttrString(self, "_net_type", zero);
        if (rc == 0) rc = PyObject_SetAttrString(self, "_object_emitters", emitters);
        Py_XDECREF(emitters);
        Py_XDECREF(zero);
        Py_XDECREF(empty);
        if (rc < 0) return nullptr;
    } else if (std::strcmp(kind, "placement") == 0) {
        r.members.targetable = false;  // a placement is no target
    } else if (std::strcmp(kind, "rock") == 0) {
        // A rock spins in the frame it was given, DIRECTION_WORLD_SPACE until
        // one is (rocks_native.h BECOME).
        if (!r._angular_space_set) {
            r._angular_space = 1;
            r._angular_space_set = 1;
        }
    } else {
        PyErr_Format(PyExc_ValueError, "object_init: no kind %R", args[1]);
        return nullptr;
    }
    w.done();
    Py_RETURN_NONE;
}

// object_set_containing_set(obj, set): THE SET DOORS' write (engine/appc/
// sets.py): the row's handle (-1 None, -2 a set with no row) and the kept
// referent (liveness, and the answer). An object that is no ObjectClass (a
// debris chunk) keeps its own attribute: `obj._containing_set = set`.
PyObject* py_set_containing_set(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "object_set_containing_set(obj, set)");
        return nullptr;
    }
    if (set_containing_set(args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

}  // namespace

// A torpedo's record follows (torpedoes_native.h containing_set_written):
// its table row's `cset` and the incoming-torpedo scan's group, after the
// object's own write (the deleted Torpedo._containing_set property's order).
int set_containing_set(PyObject* o, PyObject* s) {
    const int obj = is_object(o);
    if (obj < 0) return -1;
    if (obj == 0) {
        if (debris_chunks::is_chunk(o)) return debris_chunks::set_containing_set(o, s);
        return PyObject_SetAttrString(o, "_containing_set", s);
    }
    Write w;
    if (!wrec(o, &w, "ObjectClass._containing_set")) return -1;
    const bool torp = torpedoes::is_torpedo(o);
    PyObject* old = nullptr;  // NEW, the set it was in (a torpedo's)
    if (torp) {
        old = get_containing_set(o, nullptr);
        if (old == nullptr) return -1;
        w.r = rec(o);  // the read above ran no Python that moves the record
    }
    PyObject* d = PyObject_GenericGetDict(o, nullptr);
    if (d == nullptr) {
        Py_XDECREF(old);
        return -1;
    }
    int rc;
    if (s == Py_None) {
        rc = PyDict_DelItem(d, n.keep);
        if (rc < 0 && PyErr_ExceptionMatches(PyExc_KeyError)) {
            PyErr_Clear();
            rc = 0;
        }
    } else {
        rc = PyDict_SetItem(d, n.keep, s);
    }
    Py_DECREF(d);
    if (rc < 0) {
        Py_XDECREF(old);
        return -1;
    }
    // Fetched again: the keep's replacement or deletion may drop the last
    // reference to the old referent, whose dealloc may run Python that
    // grows the table and moves the row (OD-R7; A6-1 fix round 1, I2).
    if (!wrec(o, &w, "ObjectClass._containing_set")) {
        Py_XDECREF(old);
        return -1;
    }
    w.r->_containing_set = set_ref(s);
    w.done();
    if (torp) {
        rc = torpedoes::containing_set_written(o, old, s);
        Py_DECREF(old);
        return rc;
    }
    return 0;
}

namespace {

// object_refresh_containing_set(obj): the record's set handle re-derived
// from the kept set (its Set row's handle now, -2 for a set with none, -1
// for none): native_combat._push_all, once every pending row exists.
PyObject* py_refresh_containing_set(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj < 0) return nullptr;
    if (obj == 0) Py_RETURN_NONE;
    cb::ObjectRow* r = mrec(o, "object_refresh_containing_set");
    if (r == nullptr) return nullptr;
    PyObject** dp = _PyObject_GetDictPtr(o);
    PyObject* keep = nullptr;
    if (dp != nullptr && *dp != nullptr) {
        keep = PyDict_GetItemWithError(*dp, n.keep);
        if (keep == nullptr && PyErr_Occurred()) return nullptr;
    }
    r->_containing_set = keep != nullptr ? set_ref(keep) : -1;
    if (has_row(o)) mirror().bump_epoch();
    Py_RETURN_NONE;
}

// object_containing_set(obj): containing_set_of.
PyObject* py_containing_set(PyObject*, PyObject* o) { return containing_set_of(o); }

// object_delete_me(obj): the SetDeleteMe flag (False for an object that is
// no ObjectClass), the set index's and the deletion sweep's read.
PyObject* py_delete_me(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj < 0) return nullptr;
    if (obj == 0) Py_RETURN_FALSE;
    const cb::ObjectRow* r = rec(o);
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->members.delete_me);
}

// object_mark_deleted(obj) / object_is_deleted(obj): THE GONE-OBJECT RULE's
// mark (objects._mark_deleted): the record's obj_deleted.
// object_main_only(obj, method): THE MAIN-THREAD RULE's check for a Python
// door that will write `obj`'s record later in its body (the set doors:
// their rename and broadcasts come first), so it refuses BEFORE its first
// effect. None for any object that is no ObjectClass.
PyObject* py_main_only(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "object_main_only(obj, method)");
        return nullptr;
    }
    const int obj = is_object(args[0]);
    if (obj < 0) return nullptr;
    if (obj == 0) Py_RETURN_NONE;
    const char* method = PyUnicode_AsUTF8(args[1]);
    if (method == nullptr || refuse_off_main(args[0], method) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_mark_deleted(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj < 0) return nullptr;
    if (obj == 0) Py_RETURN_FALSE;
    cb::ObjectRow* r = mrec(o, "object_mark_deleted");
    if (r == nullptr) return nullptr;
    r->obj_deleted = 1;
    if (has_row(o)) mirror().bump_epoch();
    Py_RETURN_TRUE;
}

PyObject* py_is_deleted(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj < 0) return nullptr;
    if (obj == 0) Py_RETURN_FALSE;
    const cb::ObjectRow* r = rec(o);
    if (r == nullptr) return nullptr;
    return PyBool_FromLong(r->obj_deleted != 0);
}

// ── The casts and lookups (C runtime phase 2 Task 8 fix round 1, I2) ──────
// The deleted objects.py bodies, one for one: a cast returns the SAME object
// (`obj if isinstance(obj, Cls) else None`), so `is` holds.

// The class a deleted body named as a global of engine.appc.objects, read
// at the call as the body read it (a rebinding is seen: the avoid scan's
// test_physics_class_is_read_at_use). BORROWED, or nullptr with NameError.
PyObject* objects_global(const char* name) {
    static PyObject* globals = nullptr;  // the module is held for good
    if (globals == nullptr) {
        PyObject* m = PyImport_ImportModule("engine.appc.objects");
        if (m == nullptr) return nullptr;
        globals = PyModule_GetDict(m);  // borrowed from the held module
    }
    PyObject* cls = PyDict_GetItemString(globals, name);
    if (cls == nullptr) PyErr_Format(PyExc_NameError, "name '%s' is not defined", name);
    return cls;
}

PyObject* cast_to(const char* cls_name, PyObject* obj) {
    PyObject* cls = objects_global(cls_name);
    if (cls == nullptr) return nullptr;
    const int t = PyObject_IsInstance(obj, cls);
    if (t < 0) return nullptr;
    return Py_NewRef(t ? obj : Py_None);
}

}  // namespace

int is_physics_object_class(PyObject* o) {
    if (is_object(o) != 1) return 0;
    PyObject* cls = objects_global("PhysicsObjectClass");  // borrowed
    if (cls == nullptr) return -1;
    return PyType_Check(cls) &&
                   PyType_IsSubtype(Py_TYPE(o), reinterpret_cast<PyTypeObject*>(cls))
               ? 1
               : 0;
}

namespace {

PyObject* py_object_cast(PyObject*, PyObject* o) { return cast_to("ObjectClass", o); }
PyObject* py_physics_cast(PyObject*, PyObject* o) { return cast_to("PhysicsObjectClass", o); }
PyObject* py_damageable_cast(PyObject*, PyObject* o) { return cast_to("DamageableObject", o); }
PyObject* py_with_info_cast(PyObject*, PyObject* o) { return cast_to("ObjectGroupWithInfo", o); }

// `getattr(o, name)` where the body asked `hasattr(o, name)` first: a NEW
// reference, nullptr with *absent for an AttributeError (cleared), or
// nullptr with any other error.
PyObject* attr_if_any(PyObject* o, const char* name, bool* absent) {
    *absent = false;
    PyObject* a = PyObject_GetAttrString(o, name);
    if (a == nullptr && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        *absent = true;
    }
    return a;
}

// pSet.GetObject(str(name)), cast to `cls`.
// `cast(pSet.GetObject(str(name)))`, the set's C GetObject (set_object_named;
// checkpoint A sweep A8c-4).
PyObject* set_get_object(PyObject* pset, PyObject* name, const char* cls) {
    PyObject* s = PyObject_Str(name);
    if (s == nullptr) return nullptr;
    PyObject* obj = set_object_named(pset, s);
    Py_DECREF(s);
    if (obj == nullptr) return nullptr;
    PyObject* out = cast_to(cls, obj);
    Py_DECREF(obj);
    return out;
}

// ObjectClass_GetObject(pSet, name): the null set for a None pSet; None for
// a set with no GetObject.
PyObject* py_object_get_object(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!nargs_is("ObjectClass_GetObject", nargs + 1, 3, 3)) return nullptr;
    PyObject* pset = args[0];
    PyObject* held = nullptr;
    if (pset == Py_None) {
        held = call_mod("engine.appc.sets", "SetClass_GetNull", {});
        if (held == nullptr) return nullptr;
        pset = held;
    }
    bool absent;
    PyObject* get = attr_if_any(pset, "GetObject", &absent);  // the hasattr probe
    if (get == nullptr) {
        Py_XDECREF(held);
        if (absent) Py_RETURN_NONE;
        return nullptr;
    }
    Py_DECREF(get);
    PyObject* out = set_get_object(pset, args[1], "ObjectClass");
    Py_XDECREF(held);
    return out;
}

// PhysicsObjectClass_GetObject(pSet, name): None for a None pSet or one
// with no GetObject.
PyObject* py_physics_get_object(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!nargs_is("PhysicsObjectClass_GetObject", nargs + 1, 3, 3)) return nullptr;
    if (args[0] == Py_None) Py_RETURN_NONE;
    bool absent;
    PyObject* get = attr_if_any(args[0], "GetObject", &absent);  // the hasattr probe
    if (get == nullptr) {
        if (absent) Py_RETURN_NONE;
        return nullptr;
    }
    Py_DECREF(get);
    PyObject* out = set_get_object(args[0], args[1], "PhysicsObjectClass");
    return out;
}

// <Cls>_GetObjectByID(pSet, obj_id): None for a None id; else the id
// registry's object for int(obj_id), cast (pSet is not read: the null set
// is the global table).
PyObject* by_id_cast(const char* qual, PyObject* const* args, Py_ssize_t nargs, const char* cls) {
    if (!nargs_is(qual, nargs + 1, 3, 3)) return nullptr;
    if (args[1] == Py_None) Py_RETURN_NONE;
    PyObject* id = PyNumber_Long(args[1]);
    if (id == nullptr) return nullptr;
    PyObject* obj = object_ids::get_object_by_id(id);
    Py_DECREF(id);
    if (obj == nullptr) return nullptr;
    PyObject* out = cast_to(cls, obj);
    Py_DECREF(obj);
    return out;
}

PyObject* py_object_by_id(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    return by_id_cast("ObjectClass_GetObjectByID", args, nargs, "ObjectClass");
}

PyObject* py_damageable_by_id(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    return by_id_cast("DamageableObject_GetObjectByID", args, nargs, "DamageableObject");
}

// ── Deletion bookkeeping (C runtime phase 2 Task 8 fix round 1, I2) ───────
// The deleted objects.py bodies, one for one, in their order; every engine
// module they reached is called at the call, by module attribute (a patch
// of a callee is seen).

// _mark_deleted(obj): THE GONE-OBJECT RULE's one marker -- an ObjectClass's
// record bit, any other object's `__dict__["_deleted"] = True` (one with no
// `__dict__` is left alone). 0, or -1.
int mark_gone(PyObject* obj) {
    PyObject* r = py_mark_deleted(nullptr, obj);
    if (r == nullptr) return -1;
    const bool marked = r == Py_True;
    Py_DECREF(r);
    if (marked) return 0;
    PyObject* d = PyObject_GetAttrString(obj, "__dict__");
    if (d == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    int rc = 0;
    if (d != Py_None) {
        PyObject* key = PyUnicode_InternFromString("_deleted");
        rc = key == nullptr ? -1 : PyObject_SetItem(d, key, Py_True);
        Py_XDECREF(key);
    }
    Py_DECREF(d);
    return rc;
}

// getattr(o, "_obj_id", None): a NEW reference, or nullptr.
PyObject* obj_id_or_none(PyObject* o) {
    PyObject* v = PyObject_GetAttrString(o, "_obj_id");
    if (v == nullptr && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        v = Py_NewRef(Py_None);
    }
    return v;
}

// A ShipClass by its REAL type (F3; checkpoint A sweep A9d): what follows
// runs the ship's C bodies (its subsystem walk, its AI tear-down), which
// read its record; an object whose `__class__` only claims ShipClass has
// none. 1, 0, -1.
int is_real_ship(PyObject* o) {
    PyObject* cls = mod_attr("engine.appc.ships", "ShipClass");
    if (cls == nullptr) return -1;
    const int t = PyType_Check(cls) && native_base::check(o) &&
                  PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(cls));
    Py_DECREF(cls);
    return t;
}

// _release_own_ids(obj): the object's own id, and a ship's subsystems'.
int release_own_ids(PyObject* obj) {
    PyObject* ids_mod = PyImport_ImportModule("engine.core.ids");  // the import
    if (ids_mod == nullptr) return -1;
    Py_DECREF(ids_mod);
    PyObject* oid = obj_id_or_none(obj);
    if (oid == nullptr) return -1;
    if (oid == Py_None) {
        Py_DECREF(oid);
        return 0;
    }
    int rc = object_ids::unregister(oid);
    Py_DECREF(oid);
    if (rc < 0) return -1;
    const int ship = is_real_ship(obj);
    if (ship <= 0) return ship;
    PyObject* it = call_mod("engine.appc.subsystems", "iter_subsystems", {obj});
    if (it == nullptr) return -1;
    PyObject* iter = PyObject_GetIter(it);
    Py_DECREF(it);
    if (iter == nullptr) return -1;
    while (PyObject* sub = PyIter_Next(iter)) {
        PyObject* sid = obj_id_or_none(sub);
        Py_DECREF(sub);
        if (sid == nullptr) {
            rc = -1;
            break;
        }
        if (sid != Py_None) rc = object_ids::unregister(sid);
        Py_DECREF(sid);
        if (rc < 0) break;
    }
    Py_DECREF(iter);
    if (rc == 0 && PyErr_Occurred()) rc = -1;
    return rc;
}

// _release_attached_ids(objs): what is part of one of `objs` and registered
// on its own -- subsystems a re-run setup replaced (still naming the ship
// through `_parent_ship`) and proximity checks anchored to it
// (`_anchor_obj`) -- in ONE scan of the strong table's copy.
int release_attached_ids(PyObject* objs) {
    PyObject* gone = PySet_New(nullptr);
    if (gone == nullptr) return -1;
    int rc = 0;
    PyObject* it = PyObject_GetIter(objs);
    if (it == nullptr) rc = -1;
    while (rc == 0) {
        PyObject* o = PyIter_Next(it);
        if (o == nullptr) {
            if (PyErr_Occurred()) rc = -1;
            break;
        }
        PyObject* oid = obj_id_or_none(o);
        if (oid == nullptr) rc = -1;
        else if (oid != Py_None) {
            PyObject* a = PyLong_FromVoidPtr(o);
            if (a == nullptr || PySet_Add(gone, a) < 0) rc = -1;
            Py_XDECREF(a);
        }
        Py_XDECREF(oid);
        Py_DECREF(o);
    }
    Py_XDECREF(it);
    if (rc < 0 || PySet_GET_SIZE(gone) == 0) {
        Py_DECREF(gone);
        return rc;
    }
    PyObject* ids_mod = PyImport_ImportModule("engine.core.ids");
    PyObject* sub_cls = ids_mod ? mod_attr("engine.appc.subsystems", "ShipSubsystem") : nullptr;
    Py_XDECREF(ids_mod);
    PyObject* items = sub_cls ? object_ids::strong_items() : nullptr;
    if (items == nullptr) rc = -1;
    for (Py_ssize_t i = 0; rc == 0 && i < PyList_GET_SIZE(items); ++i) {
        PyObject* pair = PyList_GET_ITEM(items, i);
        PyObject* oid = PyTuple_GET_ITEM(pair, 0);
        PyObject* o = PyTuple_GET_ITEM(pair, 1);
        PyObject* d = PyObject_GetAttrString(o, "__dict__");
        if (d == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
                rc = -1;
                break;
            }
            PyErr_Clear();
            continue;
        }
        if (d == Py_None) {
            Py_DECREF(d);
            continue;
        }
        PyObject* owner = nullptr;
        // A subsystem by its REAL type (F3; checkpoint A sweep A9d): its
        // record is read next. Never isinstance (a `__class__` claim).
        if (subsystems::is_subsystem(o)) {
            // A subsystem's parent ship is its native record's (C runtime
            // phase 2 Task 9): the raw field, no climb.
            owner = subsystems::parent_ship_of(o);
        } else {
            owner = PyObject_CallMethod(d, "get", "s", "_parent_ship");
        }
        PyObject* anchor = (rc == 0 && owner != nullptr)
                               ? PyObject_CallMethod(d, "get", "s", "_anchor_obj")
                               : nullptr;
        if (owner == nullptr || anchor == nullptr) rc = -1;
        if (rc == 0) {
            PyObject* a1 = PyLong_FromVoidPtr(owner);
            PyObject* a2 = PyLong_FromVoidPtr(anchor);
            int hit = (a1 && a2) ? PySet_Contains(gone, a1) : -1;
            if (hit == 0) hit = PySet_Contains(gone, a2);
            if (hit < 0) rc = -1;
            else if (hit) rc = object_ids::unregister(oid);
            Py_XDECREF(a1);
            Py_XDECREF(a2);
        }
        Py_XDECREF(owner);
        Py_XDECREF(anchor);
        Py_DECREF(d);
    }
    Py_XDECREF(items);
    Py_XDECREF(sub_cls);
    Py_DECREF(gone);
    return rc;
}

// forget_deleted_all(objs): each marked gone, its engine-side references
// dropped (a torpedo's table entry; else a ship's AI tree, then planet,
// ship_lifecycle, registry_texture and target_menu), its own ids released;
// then ONE scan for what was attached to the non-torpedoes.
int forget_deleted_all(PyObject* objs) {
    PyObject* torp = mod_attr("engine.appc.projectiles", "Torpedo");
    if (torp == nullptr) return -1;
    PyObject* attached = PyList_New(0);
    PyObject* it = attached ? PyObject_GetIter(objs) : nullptr;
    int rc = it == nullptr ? -1 : 0;
    while (rc == 0) {
        PyObject* obj = PyIter_Next(it);
        if (obj == nullptr) {
            if (PyErr_Occurred()) rc = -1;
            break;
        }
        rc = mark_gone(obj);
        const int t = rc == 0 ? PyObject_IsInstance(obj, torp) : -1;
        if (t < 0) rc = -1;
        else if (t) {
            // projectiles.forget's C body, called directly (torpedoes_
            // native.h forget_torpedo; checkpoint A sweep A8a; OD-9).
            if (cxx_errors::call_direct([&] { return torpedoes::forget_torpedo(obj); }) < 0)
                rc = -1;
        } else {
            // The deleted body's imports, in its order (a first import runs
            // the module); ai_teardown's left with its tear_down (Ruling
            // OVR-1 slice 4e-ii: C, called directly below).
            for (const char* m : {"engine.appc.planet",
                                  "engine.appc.registry_texture", "engine.appc.ship_lifecycle",
                                  "engine.appc.target_menu", "engine.appc.ships"}) {
                PyObject* mod = PyImport_ImportModule(m);
                if (mod == nullptr) {
                    rc = -1;
                    break;
                }
                Py_DECREF(mod);
            }
            const int ship =
                rc == 0 ? is_real_ship(obj) : -1;
            if (ship < 0) rc = -1;
            struct Call {
                const char* module;
                const char* fn;
                bool when;
            };
            // A ship's AI tree released and detached: the C tear_down
            // (ai_teardown_native.h), never a patch of ai_teardown.tear_down.
            if (rc == 0 && ship == 1 && ai_teardown::tear_down(obj) < 0) rc = -1;
            for (Call c : {Call{"engine.appc.planet", "forget_deleted", true},
                           Call{"engine.appc.ship_lifecycle", "forget", true},
                           Call{"engine.appc.registry_texture", "forget", true},
                           Call{"engine.appc.target_menu", "forget_ship", true}}) {
                if (rc < 0 || !c.when) continue;
                PyObject* r = call_mod_none(c.module, c.fn, {obj});
                if (r == nullptr) rc = -1;
                Py_XDECREF(r);
            }
            if (rc == 0 && PyList_Append(attached, obj) < 0) rc = -1;
        }
        if (rc == 0) rc = release_own_ids(obj);
        Py_DECREF(obj);
    }
    Py_XDECREF(it);
    if (rc == 0) rc = release_attached_ids(attached);
    Py_XDECREF(attached);
    Py_DECREF(torp);
    return rc;
}

PyObject* py_forget_deleted_all(PyObject*, PyObject* objs) {
    if (forget_deleted_all(objs) < 0) return nullptr;
    Py_RETURN_NONE;
}

// forget_deleted(obj): forget_deleted_all((obj,)).
PyObject* py_forget_deleted(PyObject*, PyObject* obj) {
    PyObject* one = PyTuple_Pack(1, obj);
    if (one == nullptr) return nullptr;
    const int rc = forget_deleted_all(one);
    Py_DECREF(one);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_mark_gone(PyObject*, PyObject* obj) {
    if (mark_gone(obj) < 0) return nullptr;
    Py_RETURN_NONE;
}

// broadcast_object_deleted(obj): marked gone, ET_DELETE_OBJECT_PUBLIC
// posted (source == destination == obj; a handler's Exception logged by
// _log_broadcast_failure, as BC reports and continues), then forgotten.
PyObject* py_broadcast_deleted(PyObject*, PyObject* obj) {
    // TEST-ONLY (cxx_errors.h THE FAULT SEAM): a C++ throw inside the body,
    // through the binding or a C caller's direct call (OD-9).
    cxx_errors::fault_point("objects.broadcast_deleted");
    if (mark_gone(obj) < 0) return nullptr;
    PyObject* app;
    PyObject* evt = new_event("TGEvent_Create", "ET_DELETE_OBJECT_PUBLIC", &app);
    if (evt == nullptr) return nullptr;
    int rc = call_meth_void(evt, "SetSource", {obj});
    if (rc == 0) rc = call_meth_void(evt, "SetDestination", {obj});
    if (rc == 0 && add_event(app, evt) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) {
            rc = -1;
        } else {
            PyObject* exc = take_raised();
            // "ET_DELETE_OBJECT_PUBLIC -> %s" % (obj.GetName() if
            // hasattr(obj, "GetName") else obj)
            bool absent;
            PyObject* get = attr_if_any(obj, "GetName", &absent);  // the hasattr probe
            PyObject* label = nullptr;
            if (get != nullptr) {
                Py_DECREF(get);
                label = ncall(obj, "GetName", {});  // its C GetName (A8c-4)
            } else if (absent) {
                label = Py_NewRef(obj);
            }
            PyObject* text =
                label ? PyUnicode_FromFormat("ET_DELETE_OBJECT_PUBLIC -> %S", label) : nullptr;
            rc = text == nullptr ? -1 : log_broadcast_failure(app, text, evt, exc);
            Py_XDECREF(text);
            Py_XDECREF(label);
            Py_XDECREF(exc);
        }
    }
    Py_DECREF(evt);
    Py_DECREF(app);
    if (rc < 0) return nullptr;
    return py_forget_deleted(nullptr, obj);
}

// release_ids(obj): objects_native.h.
PyObject* py_release_ids(PyObject*, PyObject* obj) {
    if (release_ids(obj) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_release_own_ids(PyObject*, PyObject* obj) {
    if (release_own_ids(obj) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_release_attached_ids(PyObject*, PyObject* objs) {
    if (release_attached_ids(objs) < 0) return nullptr;
    Py_RETURN_NONE;
}

// forget_deleted_with_sets(sets, spare_in_transit): every object a deleted
// set still names as its containing set released as forget_deleted does
// (no notice), sparing a ship a playing WarpSequence holds when asked; then
// each set's own id.
PyObject* py_forget_with_sets(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!nargs_is("forget_deleted_with_sets", nargs + 1, 3, 3)) return nullptr;
    PyObject* sets = args[0];
    const int spare = PyObject_IsTrue(args[1]);
    if (spare < 0) return nullptr;
    PyObject* transit = spare ? call_mod("engine.appc.warp", "ships_in_transit", {})
                              : PyTuple_New(0);
    if (transit == nullptr) return nullptr;
    PyObject* objs = PyList_New(0);
    PyObject* it = objs ? PyObject_GetIter(sets) : nullptr;
    int rc = it == nullptr ? -1 : 0;
    while (rc == 0) {
        PyObject* pset = PyIter_Next(it);
        if (pset == nullptr) {
            if (PyErr_Occurred()) rc = -1;
            break;
        }
        // list(pSet._objects.values())
        PyObject* members = PyObject_GetAttrString(pset, "_objects");
        PyObject* vals = members ? PyObject_CallMethod(members, "values", nullptr) : nullptr;
        PyObject* list = vals ? PySequence_List(vals) : nullptr;
        Py_XDECREF(vals);
        Py_XDECREF(members);
        if (list == nullptr) rc = -1;
        for (Py_ssize_t i = 0; rc == 0 && i < PyList_GET_SIZE(list); ++i) {
            PyObject* obj = PyList_GET_ITEM(list, i);
            PyObject* cset = containing_set_of(obj);
            if (cset == nullptr) {
                if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
                    rc = -1;
                    break;
                }
                PyErr_Clear();
                cset = Py_NewRef(pset);
            }
            const bool here = cset == pset;
            Py_DECREF(cset);
            if (!here) continue;
            PyObject* a = PyLong_FromVoidPtr(obj);
            const int in = a ? PySequence_Contains(transit, a) : -1;
            Py_XDECREF(a);
            if (in < 0) rc = -1;
            else if (!in && PyList_Append(objs, obj) < 0) rc = -1;
        }
        Py_XDECREF(list);
        Py_DECREF(pset);
    }
    Py_XDECREF(it);
    if (rc == 0 && PyList_GET_SIZE(objs) > 0) rc = forget_deleted_all(objs);
    if (rc == 0) {
        it = PyObject_GetIter(sets);
        if (it == nullptr) rc = -1;
        while (rc == 0) {
            PyObject* pset = PyIter_Next(it);
            if (pset == nullptr) {
                if (PyErr_Occurred()) rc = -1;
                break;
            }
            rc = release_own_ids(pset);
            Py_DECREF(pset);
        }
        Py_XDECREF(it);
    }
    Py_XDECREF(objs);
    Py_DECREF(transit);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// object_angular_space(obj): the frame a spin was set in, or None while
// unset (the deleted AngularSpaceField's absence).
PyObject* py_angular_space(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj <= 0) {
        if (obj == 0) PyErr_SetString(PyExc_TypeError, "object_angular_space: no ObjectClass");
        return nullptr;
    }
    const cb::ObjectRow* r = rec(o);
    if (r == nullptr) return nullptr;
    if (!r->_angular_space_set) Py_RETURN_NONE;
    return PyLong_FromLongLong(r->_angular_space);
}

// object_vis_radius_mod(obj): SetVisibleDamageRadiusModifier's value (1.0
// for an object that is no ObjectClass): the visible-damage advance's read.
PyObject* py_vis_radius_mod(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj < 0) return nullptr;
    if (obj == 0) return PyFloat_FromDouble(1.0);
    const cb::ObjectRow* r = rec(o);
    return r ? PyFloat_FromDouble(r->members.vis_dmg_radius_mod) : nullptr;
}

// object_members(obj): the record's family members as a dict, typed as the
// deleted attributes read back (bools, floats, the set's handle as an int;
// `row`: the record is a row). TEST ONLY: the state probe's and the tests'
// read of a member no App getter answers alone (tests/helpers/state_probe.py).
PyObject* py_members(PyObject*, PyObject* o) {
    const int obj = is_object(o);
    if (obj <= 0) {
        if (obj == 0) PyErr_SetString(PyExc_TypeError, "object_members: no ObjectClass");
        return nullptr;
    }
    const cb::ObjectRow* live = rec(o);
    if (live == nullptr) return nullptr;
    // The whole record copied before the first allocation (CPA-66; T20
    // slice 20-NC fix round 1, X-I1): every value below is read from it.
    const cb::ObjectRow snap = *live;
    const cb::ObjectRow* r = &snap;
    auto vec = [](const cb::Vec3& v, std::int64_t state) -> PyObject* {
        if (state != 1) return Py_NewRef(Py_None);
        return Py_BuildValue("(ddd)", v[0], v[1], v[2]);
    };
    // A row always holds a velocity (zeros until written; the row read never
    // read its state), a parked record only once one was set.
    PyObject* vel = vec(r->_velocity, has_row(o) ? 1 : r->_velocity_state);
    PyObject* ang = vec(r->_angular_velocity, r->_angular_velocity_state);
    PyObject* out = Py_BuildValue(
        "{s:O,s:d,s:d,s:O,s:L,s:N,s:d,s:N,s:N,s:O,s:O,s:O,s:d,s:d,s:d,s:O,s:O,s:O,s:O,s:O,"
        "s:d,s:O,s:d,s:d}",
        "row", has_row(o) ? Py_True : Py_False, "_radius", r->_radius, "_scale", r->_scale,
        "_hidden", r->_hidden ? Py_True : Py_False, "_containing_set",
        static_cast<long long>(r->_containing_set), "_velocity", vel, "_mass", r->_mass,
        "_angular_velocity", ang, "_angular_space",
        r->_angular_space_set ? PyLong_FromLongLong(r->_angular_space) : Py_NewRef(Py_None),
        "_static", r->_static ? Py_True : Py_False, "_dead", r->_dead ? Py_True : Py_False,
        "_dying", r->_dying ? Py_True : Py_False, "_life_time", r->_life_time,
        "_splash_damage", r->_splash_damage, "_splash_damage_radius", r->_splash_damage_radius,
        "obj_deleted", r->obj_deleted ? Py_True : Py_False, "delete_me",
        r->members.delete_me ? Py_True : Py_False, "hailable",
        r->members.hailable ? Py_True : Py_False, "scannable",
        r->members.scannable ? Py_True : Py_False, "targetable",
        r->members.targetable ? Py_True : Py_False, "rotational_inertia",
        r->members.rotational_inertia, "use_physics",
        r->members.use_physics ? Py_True : Py_False, "vis_dmg_radius_mod",
        r->members.vis_dmg_radius_mod, "vis_dmg_strength_mod", r->members.vis_dmg_strength_mod);
    if (out == nullptr) return nullptr;
    // A MetaNebula's members (T20 slice 20-NC), typed as the deleted
    // descriptors read: the spheres a tuple of 4-tuples, `_fbm` / `_seed` a
    // 3-tuple or None while unset, `_damage` a tuple or None while empty;
    // from the copy, each built only once the one before it succeeded.
    int rc = 0;
    for (int k = 0; k < 4 && rc == 0; ++k) {
        static const char* const keys[] = {"_spheres", "_fbm", "_seed", "_damage"};
        PyObject* v = k == 0   ? spheres_of(snap.spheres, false)
                      : k == 1 ? vec3_or_none(snap._fbm, snap.fbm_set)
                      : k == 2 ? vec3_or_none(snap._seed, snap.seed_set)
                               : floats_or_none(snap._damage);
        if (v == nullptr || PyDict_SetItemString(out, keys[k], v) < 0) rc = -1;
        Py_XDECREF(v);
    }
    if (rc < 0) {
        Py_DECREF(out);
        return nullptr;
    }
    return out;
}

// combat_row_address(handle): the address of the object, subsystem,
// condition or AI node row `handle` names, an int; None for no live row of
// those kinds.
// TEST ONLY, stateless: a row lives in its table's std::vector, which moves
// every row when it grows, so a test proves a write that runs Python
// mid-call (a __float__ that makes rows) lands on the moved row (OD-R7).
PyObject* py_row_address(PyObject*, PyObject* hv) {
    const long long h = PyLong_AsLongLong(hv);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    const void* p = nullptr;
    if (h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object)))
        p = mirror().object(h);
    else if (h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Subsystem)))
        p = mirror().subsystem(h);
    else if (h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Condition)))
        p = mirror().condition(h);
    else if (h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::AiNode)))
        p = mirror().ai_node(h);
    if (p == nullptr) Py_RETURN_NONE;
    return PyLong_FromVoidPtr(const_cast<void*>(p));
}

// The live row `hv` names, of a kind combat_row_address answers: 1, 0 for
// none, -1 with the error.
int live_row(PyObject* hv, long long* h) {
    *h = PyLong_AsLongLong(hv);
    if (*h == -1 && PyErr_Occurred()) return -1;
    if (*h < 0) return 0;
    const cb::Mirror& m = mirror();
    return m.object(*h) != nullptr || m.subsystem(*h) != nullptr || m.condition(*h) != nullptr ||
           m.ai_node(*h) != nullptr;
}

// combat_row_capacity(handle): (size, capacity, free slots) of the row
// vector that holds `handle`'s row; None for no live row of those kinds.
// TEST ONLY, stateless (tests/helpers/row_growth.py; A9d).
PyObject* py_row_capacity(PyObject*, PyObject* hv) {
    long long h = 0;
    const int live = live_row(hv, &h);
    if (live < 0) return nullptr;
    cb::Mirror::RowTableStats s;
    if (!live || !mirror().row_table_stats(h, &s)) Py_RETURN_NONE;
    return Py_BuildValue("(nnn)", static_cast<Py_ssize_t>(s.size),
                         static_cast<Py_ssize_t>(s.capacity), static_cast<Py_ssize_t>(s.free));
}

// combat_row_table_shrink(handle): gives the spare capacity of the row
// vector that holds `handle`'s row back, so the next row made past its free
// slots reallocates it; True, or False for no live row of those kinds.
// Every row of the table MOVES. Main thread only (the kernels read rows),
// checked first. TEST ONLY: a one-shot action, no state to clear -- a
// vector with no spare capacity is a state production reaches by itself.
PyObject* py_row_table_shrink(PyObject*, PyObject* hv) {
    const int main = so::on_main_thread();
    if (main < 0) return nullptr;
    if (!main) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat_row_table_shrink: a row table is written on the main "
                        "thread only; nothing was written");
        return nullptr;
    }
    long long h = 0;
    const int live = live_row(hv, &h);
    if (live < 0) return nullptr;
    return PyBool_FromLong(live && mirror().shrink_row_table(h));
}

// object_set_iid(obj_or_h, code): THE ROW IID's write, the Object row's
// `obj_iid` := code (T20 slice 20-G5a, decision G5-5: the engine-facing
// family setter that replaces tracked_instances.py's generic
// combat_set_i(h, _fid("obj_iid"), code)). THE MAIN-THREAD RULE first
// (RuntimeError, nothing written), then a released compute's refusal
// (RuntimeError). `obj_or_h`: an Object row handle (an int) or an object
// with an Object row (ValueError for one with none); a stale handle is the
// mirror's ValueError; a code that is no int within int64 is TypeError.
PyObject* py_set_iid(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "object_set_iid(obj_or_h, code)");
        return nullptr;
    }
    const int main = so::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "object_set_iid: off the main thread (the main thread only); nothing "
                        "was written");
        return nullptr;
    }
    auto as_int64 = [](PyObject* v, const char* what, std::int64_t* out) {
        int overflow = 0;
        const long long x = PyLong_Check(v) ? PyLong_AsLongLongAndOverflow(v, &overflow) : 0;
        if (x == -1 && PyErr_Occurred()) return -1;
        if (!PyLong_Check(v) || overflow != 0) {
            PyErr_Format(PyExc_TypeError, "object_set_iid: %s is no int within int64", what);
            return -1;
        }
        *out = x;
        return 0;
    };
    std::int64_t h = -1;
    if (PyLong_Check(args[0])) {
        if (as_int64(args[0], "the handle", &h) < 0) return nullptr;
    } else {
        h = native_base::handle_of(args[0], cb::Kind::Object);
        if (h < 0) {
            PyErr_Format(PyExc_ValueError, "object_set_iid: %.200s has no Object row",
                         Py_TYPE(args[0])->tp_name);
            return nullptr;
        }
    }
    std::int64_t code = 0;
    if (as_int64(args[1], "the code", &code) < 0) return nullptr;
    try {
        cb::refuse_during_compute("object_set_iid");
        mirror().set_i(h, cb::Field::obj_iid, code);
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
    Py_RETURN_NONE;
}

// object_set_members(obj, **members): raw writes of record members, by the
// names object_members() answers, with none of the App setters' side
// effects (no event, no registry, no contact mark): what a test's direct
// attribute write did before the members were native. TEST ONLY.
PyObject* py_set_members(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "object_set_members(obj, **members)");
        return nullptr;
    }
    PyObject* o = args[0];
    const int obj = is_object(o);
    if (obj <= 0) {
        if (obj == 0) PyErr_SetString(PyExc_TypeError, "object_set_members: no ObjectClass");
        return nullptr;
    }
    Write w;
    if (!wrec(o, &w, "object_set_members")) return nullptr;  // refused first
    // Each value is converted first (float(), bool(), int() and a point's
    // getattr may run Python, which may grow the table and move the row:
    // OD-R7), then the row is fetched again and `put` writes it.
    using Put = std::function<void(cb::ObjectRow&)>;
#define DAUNTLESS_MEMBER(f) [](cb::ObjectRow & q) -> decltype(auto) { return (q.f); }
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        const char* key = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kwnames, k));
        PyObject* v = args[nargs + k];
        if (key == nullptr) return nullptr;
        Put put;
        auto flt = [&](auto sel) {
            double d;
            if (as_float(v, &d) < 0) return false;
            put = [sel, d](cb::ObjectRow& q) { sel(q) = d; };
            return true;
        };
        // An int64 0/1 field or a bool member: bool(v).
        auto truth = [&](auto sel) {
            const int t = PyObject_IsTrue(v);
            if (t < 0) return false;
            put = [sel, t](cb::ObjectRow& q) { sel(q) = t; };
            return true;
        };
        auto point = [&](auto vec, auto state) {
            if (v == Py_None) {
                // the deleted optional point's None write
                put = [vec, state](cb::ObjectRow& q) {
                    vec(q) = cb::Vec3{0.0, 0.0, 0.0};
                    state(q) = 0;
                };
                return true;
            }
            double xyz[3];
            if (attr_float(v, n.x, &xyz[0]) < 0 || attr_float(v, n.y, &xyz[1]) < 0 ||
                attr_float(v, n.z, &xyz[2]) < 0)
                return false;
            const cb::Vec3 p{xyz[0], xyz[1], xyz[2]};
            put = [vec, state, p](cb::ObjectRow& q) {
                vec(q) = p;
                state(q) = 1;
            };
            return true;
        };
        bool ok;
        const std::string_view kk(key);
        if (kk == "_radius") ok = flt(DAUNTLESS_MEMBER(_radius));
        else if (kk == "_scale") ok = flt(DAUNTLESS_MEMBER(_scale));
        else if (kk == "_hidden") ok = truth(DAUNTLESS_MEMBER(_hidden));
        else if (kk == "_mass") ok = flt(DAUNTLESS_MEMBER(_mass));
        else if (kk == "_static") ok = truth(DAUNTLESS_MEMBER(_static));
        else if (kk == "_dead") ok = truth(DAUNTLESS_MEMBER(_dead));
        else if (kk == "_dying") ok = truth(DAUNTLESS_MEMBER(_dying));
        else if (kk == "_life_time") ok = flt(DAUNTLESS_MEMBER(_life_time));
        else if (kk == "_splash_damage") ok = flt(DAUNTLESS_MEMBER(_splash_damage));
        else if (kk == "_splash_damage_radius") ok = flt(DAUNTLESS_MEMBER(_splash_damage_radius));
        else if (kk == "_velocity")
            ok = point(DAUNTLESS_MEMBER(_velocity), DAUNTLESS_MEMBER(_velocity_state));
        else if (kk == "_angular_velocity")
            ok = point(DAUNTLESS_MEMBER(_angular_velocity), DAUNTLESS_MEMBER(_angular_velocity_state));
        else if (kk == "_angular_space") {
            if (v == Py_None) {
                put = [](cb::ObjectRow& q) {
                    q._angular_space = 1;
                    q._angular_space_set = 0;
                };
                ok = true;
            } else {
                const long long i = PyLong_AsLongLong(v);
                ok = !(i == -1 && PyErr_Occurred());
                put = [i](cb::ObjectRow& q) {
                    q._angular_space = i;
                    q._angular_space_set = 1;
                };
            }
        } else if (kk == "obj_deleted") ok = truth(DAUNTLESS_MEMBER(obj_deleted));
        else if (kk == "delete_me") ok = truth(DAUNTLESS_MEMBER(members.delete_me));
        else if (kk == "hailable") ok = truth(DAUNTLESS_MEMBER(members.hailable));
        else if (kk == "scannable") ok = truth(DAUNTLESS_MEMBER(members.scannable));
        else if (kk == "targetable") ok = truth(DAUNTLESS_MEMBER(members.targetable));
        else if (kk == "use_physics") ok = truth(DAUNTLESS_MEMBER(members.use_physics));
        else if (kk == "rotational_inertia") ok = flt(DAUNTLESS_MEMBER(members.rotational_inertia));
        else if (kk == "vis_dmg_radius_mod") ok = flt(DAUNTLESS_MEMBER(members.vis_dmg_radius_mod));
        else if (kk == "vis_dmg_strength_mod")
            ok = flt(DAUNTLESS_MEMBER(members.vis_dmg_strength_mod));
        // A MetaNebula's (T20 slice 20-NC), validated as the deleted
        // descriptors (OwnedSpheres, OwnedVecTuple(3), OwnedVecTuple(3,
        // optional), OwnedOptTuple(2)): a refusal is counted in
        // setter_refusals() under the name, nothing written.
        else if (kk == "_spheres") {
            std::vector<cb::Sphere> sp;
            ok = nebula_spheres(v, &sp) == 0;
            put = [sp](cb::ObjectRow& q) { q.spheres = sp; };
        } else if (kk == "_fbm" || kk == "_seed") {
            const bool fbm = kk == "_fbm";
            double t[3] = {0.0, 0.0, 0.0};
            const bool none = v == Py_None;
            if (none && fbm)
                ok = refusals::cannot_hold("_fbm", v, "_fbm is not optional") == 0;
            else
                ok = none || nebula_numbers(key, v, v, 3, key, nullptr, t) == 0;
            put = [fbm, none, t0 = t[0], t1 = t[1], t2 = t[2]](cb::ObjectRow& q) {
                (fbm ? q._fbm : q._seed) = cb::Vec3{t0, t1, t2};
                (fbm ? q.fbm_set : q.seed_set) = !none;
            };
        } else if (kk == "_damage") {
            double t[2] = {0.0, 0.0};
            const bool none = v == Py_None;
            ok = none || nebula_numbers("_damage", v, v, 2, "_damage",
                                        "_damage needs None or 2 numbers", t) == 0;
            put = [none, t0 = t[0], t1 = t[1]](cb::ObjectRow& q) {
                if (none)
                    q._damage.clear();
                else
                    q._damage.assign({t0, t1});
            };
        } else {
            PyErr_Format(PyExc_KeyError, "object_set_members: no member %s", key);
            return nullptr;
        }
        if (!ok) return nullptr;
        if (!wrec(o, &w, "object_set_members")) return nullptr;
        put(*w.r);
    }
#undef DAUNTLESS_MEMBER
    w.done();
    Py_RETURN_NONE;
}

// object_group_register(group): a new ObjectGroup joins THE GROUP REGISTRY
// (listed, last in creation order).
PyObject* py_group_register(PyObject*, PyObject* g) {
    if (!native_base::check(g)) {
        PyErr_SetString(PyExc_TypeError, "object_group_register: no NativeBase");
        return nullptr;
    }
    if (register_group(g) < 0) return nullptr;
    Py_RETURN_NONE;
}

// object_groups_unlist(): every group unlisted (a mission swap; the per-test
// reset): delivered to again only once SetEventFlag lists it.
PyObject* py_groups_unlist(PyObject*, PyObject*) {
    for (GroupEntry& e : groups().live) e.listed = false;
    Py_RETURN_NONE;
}

// object_groups_clear_index(): the name index emptied (tests: sdk_ai_world).
PyObject* py_groups_clear_index(PyObject*, PyObject*) {
    PyDict_Clear(groups().by_name);
    Py_RETURN_NONE;
}

// object_groups_listed(): the listed live groups, creation order (tests).
PyObject* py_groups_listed(PyObject*, PyObject*) { return listed_groups(); }

// object_group_is_listed(group) (tests).
PyObject* py_group_is_listed(PyObject*, PyObject* g) {
    if (!native_base::check(g)) Py_RETURN_FALSE;
    return PyBool_FromLong(is_listed(g));
}

// object_groups_holding(name): the name index's live groups (tests).
PyObject* py_groups_holding(PyObject*, PyObject* name) {
    PyObject* lst = PyDict_GetItemWithError(groups().by_name, name);
    if (lst == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        return PyList_New(0);
    }
    PyObject* out = PyList_New(0);
    for (Py_ssize_t j = 0; out && j < PyList_GET_SIZE(lst); ++j) {
        PyObject* o = referent(PyList_GET_ITEM(lst, j));
        if (o != nullptr && PyList_Append(out, o) < 0) Py_CLEAR(out);
    }
    return out;
}

// object_groups_index_entries(name): how many entries the name index holds
// for `name`, dead weakrefs included. TEST ONLY, stateless.
PyObject* py_groups_index_entries(PyObject*, PyObject* name) {
    PyObject* lst = PyDict_GetItemWithError(groups().by_name, name);
    if (lst == nullptr) return PyErr_Occurred() ? nullptr : PyLong_FromLong(0);
    return PyLong_FromSsize_t(PyList_GET_SIZE(lst));
}

// object_groups_walks(): how many membership delivery walks ran (the name
// index skips the walk for a name no listed group can watch). TEST ONLY.
PyObject* py_groups_walks(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(groups().walks);
}

// object_group_post_changed(group): one changed group's
// ET_OBJECT_GROUP_CHANGED (the tick queue's drain body; isolated failure).
PyObject* py_group_post_changed(PyObject*, PyObject* group) {
    PyObject* app;
    PyObject* evt = new_event("TGEvent_Create", "ET_OBJECT_GROUP_CHANGED", &app);
    if (evt == nullptr) return nullptr;
    int rc = call_meth_void(evt, "SetDestination", {group});
    if (rc == 0) {
        rc = add_event(app, evt);
        if (rc < 0 && exception_raised()) {
            PyObject* exc = take_raised();
            PyObject* text = PyUnicode_FromFormat("ObjectGroup changed -> %s",
                                                  Py_TYPE(group)->tp_name);
            rc = text ? log_broadcast_failure(app, text, evt, exc) : -1;
            Py_XDECREF(text);
            Py_XDECREF(exc);
        }
    }
    Py_DECREF(evt);
    Py_DECREF(app);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// object_group_broadcast_membership(obj, *, entered): ET_OBJECT_GROUP_
// OBJECT_{ENTERED,EXITED}_SET to every listed group watching obj's name with
// the matching flag, in CREATION order, each post isolated (the deleted
// ObjectGroup.broadcast_membership; the set doors call it).
PyObject* py_broadcast_membership(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    PyObject* obj = nargs >= 1 ? args[0] : nullptr;
    PyObject* entered = nullptr;
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        if (PyUnicode_CompareWithASCIIString(kw, "entered") == 0) entered = args[nargs + k];
        else if (PyUnicode_CompareWithASCIIString(kw, "obj") == 0 && obj == nullptr)
            obj = args[nargs + k];
        else {
            PyErr_Format(PyExc_TypeError,
                         "broadcast_membership() got an unexpected keyword argument '%U'", kw);
            return nullptr;
        }
    }
    if (obj == nullptr || entered == nullptr || nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "broadcast_membership(obj, *, entered)");
        return nullptr;
    }
    const int ent = PyObject_IsTrue(entered);
    if (ent < 0) return nullptr;
    // A TGObject with no GetName of its own has no name a group could hold.
    PyObject* name = nullptr;
    PyObject* tgobject = mod_attr("engine.core.ids", "TGObject");
    if (tgobject == nullptr) return nullptr;
    const int tg = PyObject_IsInstance(obj, tgobject);
    Py_DECREF(tgobject);
    if (tg < 0) return nullptr;
    int has;
    if (tg) {
        PyObject* gn = PyUnicode_FromString("GetName");
        PyObject* imp = gn ? call_mod("engine.core.ids", "implements", {obj, gn}) : nullptr;
        Py_XDECREF(gn);
        if (imp == nullptr) return nullptr;
        has = PyObject_IsTrue(imp);
        Py_DECREF(imp);
    } else {
        has = PyObject_HasAttr(obj, n.get_name);
    }
    if (has < 0) return nullptr;
    if (has) {
        name = ncall(obj, "GetName", {});  // its C GetName (A8c-4, M11)
        if (name == nullptr) return nullptr;
    }
    const int any = name ? PyObject_IsTrue(name) : 0;
    if (any <= 0) {
        Py_XDECREF(name);
        return any < 0 ? nullptr : Py_NewRef(Py_None);
    }
    PyObject* flag = PyLong_FromLong(ent ? 2 : 4);  // ENTERED_SET / EXITED_SET
    PyObject* hold = flag ? holders(name) : nullptr;
    if (hold == nullptr) {
        Py_XDECREF(flag);
        Py_DECREF(name);
        return nullptr;
    }
    // The name index: when no listed group holding the name has the flag,
    // nothing could be posted (and no handler run): skip the walk.
    int found = 0;
    for (Py_ssize_t j = 0; found == 0 && j < PyList_GET_SIZE(hold); ++j) {
        PyObject* g = PyList_GET_ITEM(hold, j);
        if (!is_listed(g)) continue;
        found = watches(g, name, flag);
    }
    Py_DECREF(hold);
    if (found <= 0) {
        Py_DECREF(flag);
        Py_DECREF(name);
        return found < 0 ? nullptr : Py_NewRef(Py_None);
    }
    PyObject* app = PyImport_ImportModule("App");
    PyObject* et = app ? PyObject_GetAttrString(app, ent ? "ET_OBJECT_GROUP_OBJECT_ENTERED_SET"
                                                         : "ET_OBJECT_GROUP_OBJECT_EXITED_SET")
                       : nullptr;
    PyObject* snap = et ? listed_groups() : nullptr;
    ++groups().walks;
    bool ok = snap != nullptr;
    for (Py_ssize_t j = 0; ok && j < PyList_GET_SIZE(snap); ++j) {
        PyObject* g = PyList_GET_ITEM(snap, j);
        const int w = watches(g, name, flag);
        if (w < 0) {
            ok = false;
            break;
        }
        if (w == 0) continue;
        PyObject* evt = call_meth(app, "TGObjPtrEvent_Create", {});
        int rc = evt ? call_meth_void(evt, "SetEventType", {et}) : -1;
        if (rc == 0) rc = call_meth_void(evt, "SetObjPtr", {obj});
        if (rc == 0) rc = call_meth_void(evt, "SetSource", {obj});
        if (rc == 0) rc = call_meth_void(evt, "SetDestination", {g});
        if (rc == 0) {
            rc = add_event(app, evt);
            if (rc < 0 && exception_raised()) {
                PyObject* exc = take_raised();
                PyObject* text =
                    PyUnicode_FromFormat("ObjectGroup membership -> %s", Py_TYPE(g)->tp_name);
                rc = text ? log_broadcast_failure(app, text, evt, exc) : -1;
                Py_XDECREF(text);
                Py_XDECREF(exc);
            }
        }
        Py_XDECREF(evt);
        if (rc < 0) ok = false;
    }
    Py_XDECREF(snap);
    Py_XDECREF(et);
    Py_XDECREF(app);
    Py_DECREF(flag);
    Py_DECREF(name);
    if (!ok) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ObjectClass_Cast", cxx_errors::meth<&py_object_cast>(), METH_O,
     "ObjectClass_Cast(obj): obj if it is an ObjectClass, else None."},
    {"PhysicsObjectClass_Cast", cxx_errors::meth<&py_physics_cast>(), METH_O,
     "PhysicsObjectClass_Cast(obj): obj if it is a PhysicsObjectClass, else None."},
    {"DamageableObject_Cast", cxx_errors::meth<&py_damageable_cast>(), METH_O,
     "DamageableObject_Cast(obj): obj if it is a DamageableObject, else None."},
    {"ObjectGroupWithInfo_Cast", cxx_errors::meth<&py_with_info_cast>(), METH_O,
     "ObjectGroupWithInfo_Cast(obj): obj if it is an ObjectGroupWithInfo, else None."},
    {"ObjectClass_GetObject", cxx_errors::meth<&py_object_get_object>(), METH_FASTCALL,
     "ObjectClass_GetObject(pSet, name): the set's object by name (the null set "
     "for None), if an ObjectClass."},
    {"PhysicsObjectClass_GetObject", cxx_errors::meth<&py_physics_get_object>(), METH_FASTCALL,
     "PhysicsObjectClass_GetObject(pSet, name): the set's object by name, if a "
     "PhysicsObjectClass."},
    {"ObjectClass_GetObjectByID", cxx_errors::meth<&py_object_by_id>(), METH_FASTCALL,
     "ObjectClass_GetObjectByID(pSet, id): the registry's object, if an ObjectClass."},
    {"DamageableObject_GetObjectByID", cxx_errors::meth<&py_damageable_by_id>(), METH_FASTCALL,
     "DamageableObject_GetObjectByID(pSet, id): the registry's object, if a "
     "DamageableObject."},
    {"object_mark_gone", cxx_errors::meth<&py_mark_gone>(), METH_O,
     "object_mark_gone(obj): THE GONE-OBJECT RULE's marker (objects._mark_deleted)."},
    {"object_broadcast_deleted", cxx_errors::meth<&py_broadcast_deleted>(), METH_O,
     "object_broadcast_deleted(obj): ET_DELETE_OBJECT_PUBLIC, then forgotten "
     "(objects.broadcast_object_deleted)."},
    {"object_forget_deleted", cxx_errors::meth<&py_forget_deleted>(), METH_O,
     "object_forget_deleted(obj): its engine-side references and ids dropped."},
    {"object_forget_deleted_all", cxx_errors::meth<&py_forget_deleted_all>(), METH_O,
     "object_forget_deleted_all(objs): forget_deleted for each, one scan."},
    {"object_forget_deleted_with_sets", cxx_errors::meth<&py_forget_with_sets>(), METH_FASTCALL,
     "object_forget_deleted_with_sets(sets, spare_in_transit): a deleted set's "
     "objects released, then each set's id."},
    {"object_release_ids", cxx_errors::meth<&py_release_ids>(), METH_O,
     "object_release_ids(obj): its own ids and (no torpedo) what was attached."},
    {"object_release_own_ids", cxx_errors::meth<&py_release_own_ids>(), METH_O,
     "object_release_own_ids(obj): the object's id and a ship's subsystems'."},
    {"object_release_attached_ids", cxx_errors::meth<&py_release_attached_ids>(), METH_O,
     "object_release_attached_ids(objs): one scan for what was attached to them."},
    {"object_install", cxx_errors::meth<&py_object_install>(),
     METH_FASTCALL, "object_install(ObjectClass, DamageableObject, ObjectGroup): the classes (objects.py)."},
    {"object_init", cxx_errors::meth<&py_object_init>(),
     METH_FASTCALL,
     "object_init(obj, kind): an __init__'s family defaults into the record "
     "(kind: object / physics / damageable / ship / placement / rock / nebula)."},
    {"object_set_containing_set",
     cxx_errors::meth<&py_set_containing_set>(),
     METH_FASTCALL, "object_set_containing_set(obj, set): the set doors' write."},
    {"object_refresh_containing_set", cxx_errors::meth<&py_refresh_containing_set>(), METH_O,
     "object_refresh_containing_set(obj): the set handle re-derived (registration)."},
    {"object_containing_set", cxx_errors::meth<&py_containing_set>(), METH_O,
     "object_containing_set(obj): GetContainingSet's answer (a non-ObjectClass's "
     "_containing_set attribute)."},
    {"object_delete_me", cxx_errors::meth<&py_delete_me>(), METH_O,
     "object_delete_me(obj): the SetDeleteMe flag (False: no ObjectClass)."},
    {"object_main_only", cxx_errors::meth<&py_main_only>(),
     METH_FASTCALL,
     "object_main_only(obj, method): RuntimeError off the main thread for an ObjectClass."},
    {"object_mark_deleted", cxx_errors::meth<&py_mark_deleted>(), METH_O,
     "object_mark_deleted(obj): THE GONE-OBJECT RULE's mark; True if marked."},
    {"object_is_deleted", cxx_errors::meth<&py_is_deleted>(), METH_O, "object_is_deleted(obj): the mark."},
    {"object_angular_space", cxx_errors::meth<&py_angular_space>(), METH_O,
     "object_angular_space(obj): the spin's frame, or None while unset."},
    {"object_vis_radius_mod", cxx_errors::meth<&py_vis_radius_mod>(), METH_O,
     "object_vis_radius_mod(obj): SetVisibleDamageRadiusModifier's value."},
    {"object_members", cxx_errors::meth<&py_members>(), METH_O,
     "object_members(obj): the record's family members, a dict (TEST ONLY)."},
    {"combat_row_address", cxx_errors::meth<&py_row_address>(), METH_O,
     "combat_row_address(handle): the row's address, None for none (TEST ONLY)."},
    {"combat_row_capacity", cxx_errors::meth<&py_row_capacity>(), METH_O,
     "combat_row_capacity(handle): (size, capacity, free) of the row's table (TEST ONLY)."},
    {"combat_row_table_shrink", cxx_errors::meth<&py_row_table_shrink>(), METH_O,
     "combat_row_table_shrink(handle): drop the table's spare capacity (TEST ONLY)."},
    {"object_set_iid", cxx_errors::meth<&py_set_iid>(), METH_FASTCALL,
     "object_set_iid(obj_or_h, code): the Object row's obj_iid (TrackedInstances' doors); the "
     "main thread only."},
    {"object_set_members",
     cxx_errors::meth<&py_set_members>(),
     METH_FASTCALL | METH_KEYWORDS,
     "object_set_members(obj, **members): raw member writes (TEST ONLY)."},
    {"object_group_register", cxx_errors::meth<&py_group_register>(), METH_O,
     "object_group_register(group): THE GROUP REGISTRY gains it (creation order)."},
    {"object_groups_unlist", cxx_errors::meth<&py_groups_unlist>(), METH_NOARGS,
     "object_groups_unlist(): every group unlisted (a mission swap)."},
    {"object_groups_clear_index", cxx_errors::meth<&py_groups_clear_index>(), METH_NOARGS,
     "object_groups_clear_index(): the name index emptied (tests)."},
    {"object_groups_listed", cxx_errors::meth<&py_groups_listed>(), METH_NOARGS,
     "object_groups_listed(): the listed live groups, creation order."},
    {"object_group_is_listed", cxx_errors::meth<&py_group_is_listed>(), METH_O,
     "object_group_is_listed(group): listed in THE GROUP REGISTRY."},
    {"object_groups_holding", cxx_errors::meth<&py_groups_holding>(), METH_O,
     "object_groups_holding(name): the name index's live groups."},
    {"object_groups_index_entries", cxx_errors::meth<&py_groups_index_entries>(), METH_O,
     "object_groups_index_entries(name): the name index's entries, dead included (TEST ONLY)."},
    {"object_groups_walks", cxx_errors::meth<&py_groups_walks>(), METH_NOARGS,
     "object_groups_walks(): membership delivery walks run (TEST ONLY)."},
    {"object_group_post_changed", cxx_errors::meth<&py_group_post_changed>(), METH_O,
     "object_group_post_changed(group): its ET_OBJECT_GROUP_CHANGED (the drain)."},
    {"object_group_broadcast_membership",
     cxx_errors::meth<&py_broadcast_membership>(),
     METH_FASTCALL | METH_KEYWORDS,
     "object_group_broadcast_membership(obj, *, entered): the membership posts."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

PyObject* group_post_changed(PyObject* group) { return py_group_post_changed(nullptr, group); }

PyObject* object_init(PyObject* self, PyObject* kind) {
    PyObject* argv[2] = {self, kind};
    return py_object_init(nullptr, argv, 2);
}

int install(PyObject* module) {
    struct {
        PyObject** slot;
        const char* text;
    } const names[] = {
        {&n.name, "_name"},
        {&n.display_name, "_display_name"},
        {&n.script, "_script"},
        {&n.keep, "_containing_set_keep"},
        {&n.property_set, "_property_set"},
        {&n.names, "_names"},
        {&n.event_flags, "_event_flags"},
        {&n.default_flags, "_default_flags"},
        {&n.info, "_info"},
        {&n.x, "x"},
        {&n.y, "y"},
        {&n.z, "z"},
        {&n.as_tuple, "as_tuple"},
        {&n.get_name, "GetName"},
        {&n.get_object, "GetObject"},
        {&n.anchor, "_anchor"},
        {&n.GROUP_CHANGED, "GROUP_CHANGED"},
        {&n.setdefault, "setdefault"},
        {&n.update, "update"},
        {&n.discard, "discard"},
        {&n.add, "add"},
        {&n.pop, "pop"},
        {&n.get, "get"},
        {&n.values, "values"},
        {&n.union_, "union"},
        {&n.GetObjID, "GetObjID"},
        {&n.sets, "_sets"},
    };
    for (const auto& e : names)
        if ((*e.slot = intern(e.text)) == nullptr) return -1;
    if (groups().by_name == nullptr && (groups().by_name = PyDict_New()) == nullptr) return -1;
    PyObject* mod_name = PyModule_GetNameObject(module);
    if (mod_name == nullptr) return -1;
    for (PyMethodDef* d = kDefs; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, mod_name);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            Py_DECREF(mod_name);
            return -1;
        }
    }
    Py_DECREF(mod_name);
    return 0;
}

// objects.broadcast_object_deleted(obj) (objects.h): its binding's one
// body, for native callers (the shuttle service's _discard, T19b S7d).
int broadcast_deleted(PyObject* obj) {
    PyObject* r = py_broadcast_deleted(nullptr, obj);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

int release_ids(PyObject* obj) {
    cxx_errors::fault_point("objects.release_ids");  // as broadcast_deleted's
    // isinstance(obj, projectiles.Torpedo): a torpedo has nothing attached
    // (only the scan below is skipped; no record is read by this answer).
    PyObject* torp = mod_attr("engine.appc.projectiles", "Torpedo");
    if (torp == nullptr) return -1;
    const int t = PyObject_IsInstance(obj, torp);
    Py_DECREF(torp);
    if (t < 0 || release_own_ids(obj) < 0) return -1;
    if (!t) {
        PyObject* one = PyTuple_Pack(1, obj);
        if (one == nullptr) return -1;
        const int rc = release_attached_ids(one);
        Py_DECREF(one);
        if (rc < 0) return -1;
    }
    return 0;
}

// pSet.GetObject(name) as native code asks it (objects_native.h).
PyObject* set_object_named(PyObject* pset, PyObject* name) {
    // The null set (engine/appc/sets.py _NullSet, SetClass_GetNull's
    // answer: BC's NULL pSet) holds no objects: its GetObject is the
    // engine's search of every set, engine Python by design, so it is the
    // one set asked by attribute.
    // Its REAL type (PyObject_TypeCheck; F3: a `__class__` claim does not
    // count), against the class read once and kept (as g_point_cls and
    // g_frw are; checkpoint A sweep A9a item 9).
    static PyObject* null_cls = nullptr;  // strong, held for good
    if (null_cls == nullptr) {
        PyObject* c = mod_attr("engine.appc.sets", "_NullSet");
        if (c == nullptr) return nullptr;
        if (!PyType_Check(c)) {
            Py_DECREF(c);
            PyErr_SetString(PyExc_TypeError, "engine.appc.sets._NullSet is no class");
            return nullptr;
        }
        null_cls = c;
    }
    if (PyObject_TypeCheck(pset, reinterpret_cast<PyTypeObject*>(null_cls)))
        return call_meth(pset, "GetObject", {name});
    return ncall(pset, "GetObject", {name});
}

PyObject* with_info_cast(PyObject* o) { return cast_to("ObjectGroupWithInfo", o); }

}  // namespace dauntless::host::objects
