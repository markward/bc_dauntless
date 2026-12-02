// native/src/host/weapons_native.cc -- see weapons_native.h.
//
// The deleted Python (engine/appc/weapon_subsystems.py before C runtime
// phase 2 Task 11) is this file's specification, body for body: each
// conversion is the builtin the body called (PyNumber_Float for float(),
// PyObject_IsTrue for bool(), PyNumber_Long for int()), in the body's order.
// A record pointer is never held across a call into Python (any Python may
// register a row and grow the tables): every write takes its record afresh.
#include "weapons_native.h"
#include "store_offmain.h"  // THE main-thread test (CPA-53)
#include "launch_cache.h"
#include "k1_sdk_routes.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "event_bus.h"
#include "torpedoes_native.h"
#include "ammo_native.h"
#include "callout.h"
#include "class_facts.h"  // weapon_kind_of (the tractor sync's argument)

#include "combat_effect_queue.h"
#include "combat_write_apply.h"
#include "dev_log.h"
#include "app_rows.h"
#include "articulation_native.h"
#include "effect_drain.h"
#include "method_table.h"
#include "native_base.h"
#include "objects_native.h"
#include "part_slots.h"
#include "subsystems_native.h"
#include "subsystems_native_fns.h"
#include "watcher_native.h"

#include "dauntless/combat/k0_charging.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/published_poses.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/tractor_force.h"  // kEngage* (engage_kind)
#include "dauntless/combat/weapon_geometry.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <initializer_list>
#include <string>
#include <unordered_map>
#include <vector>

namespace dauntless::host::weapons {
namespace {

namespace cb = dauntless::combat;
namespace sub = dauntless::host::subsystems;
namespace art = dauntless::host::articulation;
namespace sh = dauntless::host::subsystems::shared;
using sub::Row;

// ── Small helpers ──────────────────────────────────────────────────────────

// An owned reference.
class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p_(o.p_) { o.p_ = nullptr; }
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

// `getattr(obj, name)` that tells absent from an error: 1 with *out NEW,
// 0 absent (no error), -1.
int opt_attr(PyObject* obj, const char* name, PyObject** out) {
    *out = nullptr;
    PyObject* n = PyUnicode_InternFromString(name);
    if (n == nullptr) return -1;
    const int r = _PyObject_LookupAttr(obj, n, out);
    Py_DECREF(n);
    return r;
}

// An interned name, made once.
PyObject* nm(const char* s) {
    static std::unordered_map<std::string, PyObject*>* t =
        new std::unordered_map<std::string, PyObject*>();
    auto it = t->find(s);
    if (it != t->end()) return it->second;
    PyObject* o = PyUnicode_InternFromString(s);
    if (o == nullptr) return nullptr;
    (*t)[s] = o;
    return o;
}

// An interned literal, made once per call site (no lookup per call).
#define NM(lit)                                                            \
    ([]() -> PyObject* {                                                   \
        static PyObject* s_ = PyUnicode_InternFromString(lit);             \
        return s_;                                                         \
    }())

const char* WS = "engine.appc.weapon_subsystems";

PyObject* call(PyObject* fn, std::initializer_list<PyObject*> args) {
    std::vector<PyObject*> v(args);
    return PyObject_Vectorcall(fn, v.data(), v.size(), nullptr);
}

// `obj.<name>()` as native code calls it: the C function the method table
// installed (resolve_fixed), else the attribute. NEW, or nullptr
// (AttributeError for none).
PyObject* ncall0(PyObject* obj, const char* name) {
    PyObject* n = nm(name);
    return n == nullptr ? nullptr : sh::c_call0(obj, n);
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (method_table.h THE RULE;
// checkpoint A sweep A8c-4, the review's m5): method_table::call_native, so
// an installed C function of ANY calling convention is called (call_fixed),
// and only an object no App class on whose MRO declares `name` (a test
// double) is asked by attribute. NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    PyObject* n = nm(name);
    if (n == nullptr) return nullptr;
    return method_table::call_native(obj, name, n, args.begin(),
                                     static_cast<Py_ssize_t>(args.size()));
}

// getattr(obj, name, None): NEW (None when absent).
PyObject* getattr_none(PyObject* obj, const char* name) {
    PyObject* v = nullptr;
    if (opt_attr(obj, name, &v) < 0) return nullptr;
    return v != nullptr ? v : Py_NewRef(Py_None);
}

// hasattr(obj, name): 1 / 0 / -1 (installed methods count).
int has(PyObject* obj, const char* name) {
    if (method_table::resolve_fixed(obj, name) != nullptr) return 1;
    PyObject* v = nullptr;
    const int r = opt_attr(obj, name, &v);
    Py_XDECREF(v);
    return r;
}

// `module.attr` / `module.fn(*args)`, looked up at each call, NEW: the
// module from sys.modules (imported when absent, a None entry kept: the
// sys_module.h rule), callout.h.
PyObject* mattr(const char* mod, const char* attr) {
    return callout::mod_attr(mod, attr, callout::NoneEntry::kKeep);
}
PyObject* mcall(const char* mod, const char* fn, std::initializer_list<PyObject*> args) {
    return callout::call_mod(mod, fn, args, callout::NoneEntry::kKeep);
}

// `try: ... except Exception as e: dev_mode.log_swallowed(what, e)` for the
// pending error: an Exception is logged (the C log, dev_log.h; Ruling OVR-1
// slice 4f: no lookup) and cleared (0); anything else propagates (-1).
int swallow(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (tb != nullptr) PyException_SetTraceback(v, tb);
    Ref et(t), ev(v), etb(tb);
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(ev.get());
    Ref w(PyUnicode_FromString(what));
    const int rc = w ? dauntless::host::dev_log::log_swallowed(w.get(), ev.get()) : -1;
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return rc;
}
int guarded(int rc, const char* what) { return rc == 0 ? 0 : swallow(what); }

// evt = App.<create>(); evt.SetEventType(App.<et>); [evt.SetSource(src)];
// [evt.SetDestination(dest)]; [evt.SetObjPtr(obj)];
// App.g_kEventManager.AddEvent(evt), the calls in that order (a nullptr
// argument skips its call). 0, or -1.
int post(const char* create, const char* et, PyObject* src, PyObject* dest,
         PyObject* objptr = nullptr, bool objptr_last = true) {
    Ref app(PyImport_ImportModule("App"));
    if (!app) return -1;
    Ref evt(PyObject_CallMethod(app.get(), create, nullptr));
    if (!evt) return -1;
    Ref type(PyObject_GetAttrString(app.get(), et));
    if (!type) return -1;
    Ref r(PyObject_CallMethod(evt.get(), "SetEventType", "O", type.get()));
    if (r && objptr != nullptr && !objptr_last)
        r.reset(PyObject_CallMethod(evt.get(), "SetObjPtr", "O", objptr));
    if (r && src != nullptr) r.reset(PyObject_CallMethod(evt.get(), "SetSource", "O", src));
    if (r && dest != nullptr) r.reset(PyObject_CallMethod(evt.get(), "SetDestination", "O", dest));
    if (r && objptr != nullptr && objptr_last)
        r.reset(PyObject_CallMethod(evt.get(), "SetObjPtr", "O", objptr));
    if (!r) return -1;
    Ref em(PyObject_GetAttrString(app.get(), "g_kEventManager"));
    if (!em) return -1;
    r.reset(event_bus::post(em.get(), evt.get()));
    return r ? 0 : -1;
}

// `ship is App.Game_GetCurrentPlayer()` (any error: false, as the deleted
// `except Exception: return`): 1 / 0, -1 (a BaseException).
int is_player(PyObject* ship) {
    if (ship == Py_None) return 0;
    Ref app(PyImport_ImportModule("App"));
    Ref p(app ? PyObject_CallMethod(app.get(), "Game_GetCurrentPlayer", nullptr) : nullptr);
    if (!p) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        return 0;
    }
    return p.get() == ship ? 1 : 0;
}

PyObject* none() { Py_RETURN_NONE; }

int to_double(PyObject* v, double* out) { return sub::to_double(v, out); }
int to_int64(PyObject* v, std::int64_t* out) { return sub::to_int64(v, out); }

// ── The record ─────────────────────────────────────────────────────────────

const Row* rd(PyObject* self) { return sub::rrec(self); }
Row* wr(PyObject* self, const char* method, bool* row) { return sub::wrec(self, method, row); }
std::int64_t handle(PyObject* self) {
    return native_base::handle_of(self, cb::Kind::Subsystem);
}

// The current game time: weapon_subsystems._game_time() (its swallow and
// the tests' pin), as a double. 0, or -1.
int game_time(double* out) {
    Ref t(mcall(WS, "_game_time", {}));
    if (!t) return -1;
    return to_double(t.get(), out);
}

// A reference field's read: the handle's live shadow, None, or its keep.
PyObject* ref_read(PyObject* self, std::int64_t h, const char* keep) {
    return sh::ref_read(self, h, nm(keep));
}

// `self.<ref> = value`: `set(row, handle)` on the record, then the keep
// (liveness, the -2 read). A stale referent raises, nothing written.
template <class Set>
int ref_write(PyObject* self, const char* method, const char* keep, PyObject* value, Set set) {
    // The thread first (the header's rule), then the referent's liveness.
    if (sh::main_only(self, method) < 0) return -1;
    const std::int64_t h = sh::ref_handle(value, static_cast<int>(cb::Kind::Object));
    if (h >= 0 && !sh::ref_live(h, static_cast<int>(cb::Kind::Object))) {
        PyErr_Format(PyExc_ValueError, "%.200s.%s: the referent's row %lld is gone",
                     Py_TYPE(self)->tp_name, method, static_cast<long long>(h));
        return -1;
    }
    bool row;
    Row* r = wr(self, method, &row);
    if (r == nullptr) return -1;
    set(*r, h);
    sub::wrote(row);
    return sh::slot_set(self, nm(keep), value == Py_None ? nullptr : value);
}

// An offset field (`_target_offset` / `_held_offset`): a fresh TGPoint3 of
// the record's value, or None when unset.
PyObject* offset_read(const cb::WeaponVec3& v, bool set) {
    if (!set) Py_RETURN_NONE;
    Ref cls(mattr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    Ref x(PyFloat_FromDouble(v[0])), y(PyFloat_FromDouble(v[1])), z(PyFloat_FromDouble(v[2]));
    if (!x || !y || !z) return nullptr;
    return call(cls.get(), {x.get(), y.get(), z.get()});
}

// The value an offset field stores: a TGPoint3's three floats (float() of
// each), None unset. 1 set, 0 unset, -1.
int offset_value(PyObject* value, double out[3]) {
    if (value == Py_None) return 0;
    Ref cls(mattr("engine.appc.math", "TGPoint3"));
    if (!cls) return -1;
    const int isp = PyObject_IsInstance(value, cls.get());
    if (isp < 0) return -1;
    if (!isp) return 0;
    const char* axes[3] = {"x", "y", "z"};
    for (int i = 0; i < 3; ++i) {
        Ref c(PyObject_GetAttrString(value, axes[i]));
        if (!c || to_double(c.get(), &out[i]) < 0) return -1;
    }
    return 1;
}

// `self.<offset field> = value` through the mirror (its stamps), or the
// parked record. 0, or -1.
int offset_write(PyObject* self, const char* method, cb::Field f, PyObject* value) {
    double v[3] = {0, 0, 0};
    const int set = offset_value(value, v);
    if (set < 0) return -1;
    bool row;
    Row* r = wr(self, method, &row);
    if (r == nullptr) return -1;
    if (row) {
        try {
            cb::mirror().set_fv(handle(self), f,
                                set ? std::vector<double>{v[0], v[1], v[2]} : std::vector<double>{});
        } catch (const std::exception& e) {
            PyErr_SetString(PyExc_ValueError, e.what());
            return -1;
        }
        return 0;
    }
    if (f == cb::Field::_held_offset) {
        auto& w = r->wsys_mut();
        if (set) w._held_offset = {v[0], v[1], v[2]};
        w.held_offset_set = set != 0;
    } else {
        auto& w = r->weapon_mut();
        if (set) w._target_offset = {v[0], v[1], v[2]};
        w.target_offset_set = set != 0;
        w.target_offset_src = -1;
    }
    return 0;
}

// ── The target list (WeaponSystem._target_list: handles in order, -2 for a
// member the mirror cannot name, those in `_target_list_unnamed`; the
// members kept alive in `_target_list_keep`) ──────────────────────────────

PyObject* list_members(PyObject* self) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const std::vector<std::int64_t> ids = r->wsys()._target_list;
    PyObject* side = sh::slot_get(self, NM("_target_list_unnamed"));
    if (side == nullptr && PyErr_Occurred()) return nullptr;
    Ref side_ref(side != nullptr ? Py_NewRef(side) : nullptr);
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    Py_ssize_t next = 0;
    const Py_ssize_t n_side =
        side != nullptr && (PyList_Check(side) || PyTuple_Check(side)) ? PySequence_Size(side) : 0;
    for (const std::int64_t id : ids) {
        if (id == cb::kRefUnrepresentable) {
            if (next < n_side) {
                Ref x(PySequence_GetItem(side_ref.get(), next++));
                if (!x || PyList_Append(out.get(), x.get()) < 0) return nullptr;
            }
            continue;
        }
        PyObject* o = rowobj::borrowed(id);
        if (o != nullptr && PyList_Append(out.get(), o) < 0) return nullptr;
    }
    if (ids.empty()) {
        if (sh::slot_set(self, NM("_target_list_unnamed"), nullptr) < 0) return nullptr;
        if (sh::slot_set(self, NM("_target_list_keep"), nullptr) < 0) return nullptr;
    }
    return out.release();
}

// `self._target_list = values` (a list). 0, or -1.
int list_write(PyObject* self, const char* method, PyObject* values) {
    const Py_ssize_t n = PyList_GET_SIZE(values);
    std::vector<std::int64_t> ids(static_cast<std::size_t>(n));
    Ref unnamed(PyList_New(0));
    if (!unnamed) return -1;
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* v = PyList_GET_ITEM(values, i);
        const std::int64_t h = v == Py_None ? cb::kRefUnrepresentable
                                            : sh::ref_handle(v, static_cast<int>(cb::Kind::Object));
        ids[static_cast<std::size_t>(i)] = h < 0 ? cb::kRefUnrepresentable : h;
        if (ids[static_cast<std::size_t>(i)] == cb::kRefUnrepresentable &&
            PyList_Append(unnamed.get(), v) < 0)
            return -1;
    }
    bool row;
    Row* r = wr(self, method, &row);
    if (r == nullptr) return -1;
    r->wsys_mut()._target_list = ids;
    sub::wrote(row);
    if (sh::slot_set(self, NM("_target_list_unnamed"),
                     PyList_GET_SIZE(unnamed.get()) != 0 ? unnamed.get() : nullptr) < 0)
        return -1;
    if (n == 0) return sh::slot_set(self, NM("_target_list_keep"), nullptr);
    Ref keep(PyList_AsTuple(values));
    return keep ? sh::slot_set(self, NM("_target_list_keep"), keep.get()) : -1;
}

// ── Effects: append while the queue defers, else deliver now ───────────────

int effect(EffectKind k, std::initializer_list<PyObject*> objs) {
    if (effect_drain::deferring()) {
        void* ptrs[EffectEntry::kMaxOperands];
        std::size_t n = 0;
        for (PyObject* o : objs) ptrs[n++] = Py_NewRef(o);
        effect_queue().append_objects(k, std::span<void* const>(ptrs, n));
        return 0;
    }
    Ref ops(PyTuple_New(static_cast<Py_ssize_t>(objs.size())));
    if (!ops) return -1;
    Py_ssize_t i = 0;
    for (PyObject* o : objs) PyTuple_SET_ITEM(ops.get(), i++, Py_NewRef(o));
    return effect_drain::deliver_now(k, ops.get());
}

// ── Group membership (Weapon / WeaponSystem.IsMemberOfGroup) ────────────────

PyObject* member_of_group(PyObject* self, PyObject* g_obj) {
    std::int64_t g;
    if (to_int64(g_obj, &g) < 0) return nullptr;
    if (g == 0) return PyLong_FromLong(1);
    Ref prop(ncall0(self, "GetProperty"));
    if (!prop) return nullptr;
    Ref mask;
    if (prop.get() != Py_None) {
        PyObject* out = nullptr;
        const int got = sh::prop_call(prop.get(), NM("GetGroups"), &out);
        if (got < 0) return nullptr;
        mask.reset(got == 1 ? out : PyLong_FromLong(0));
    } else {
        mask.reset(PyLong_FromLong(0));
    }
    if (!mask) return nullptr;
    Ref m(PyNumber_Long(mask.get()));
    if (!m) return nullptr;
    Ref one(PyLong_FromLong(1)), sh_n(PyLong_FromLongLong(g - 1));
    if (!one || !sh_n) return nullptr;
    Ref bit(PyNumber_Lshift(one.get(), sh_n.get()));
    Ref a(bit ? PyNumber_And(m.get(), bit.get()) : nullptr);
    if (!a) return nullptr;
    const int t = PyObject_IsTrue(a.get());
    return t < 0 ? nullptr : PyLong_FromLong(t);
}

// IsDisabled() through its C function: 1 / 0 / -1.
int disabled(PyObject* self) {
    Ref r(ncall0(self, "IsDisabled"));
    return r ? PyObject_IsTrue(r.get()) : -1;
}

}  // namespace

// ═══ Weapon ════════════════════════════════════════════════════════════════

PyObject* zero(PyObject*, PyObject*) { return PyLong_FromLong(0); }
PyObject* one(PyObject*, PyObject*) { return PyLong_FromLong(1); }

PyObject* w_fire(PyObject*, PyObject* const*, Py_ssize_t, PyObject*) {
    PyErr_SetNone(PyExc_NotImplementedError);
    return nullptr;
}
PyObject* w_can_fire(PyObject*, PyObject*) { return PyLong_FromLong(0); }

PyObject* w_stop_firing(PyObject* self, PyObject*) {
    bool row;
    Row* r = wr(self, "StopFiring", &row);
    if (r == nullptr) return nullptr;
    r->weapon_mut()._firing = 0;
    sub::wrote(row);
    Py_RETURN_NONE;
}

PyObject* w_is_firing(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    return r == nullptr ? nullptr : PyLong_FromLong(r->weapon()._firing != 0 ? 1 : 0);
}

// FireDumb(iReserved=0, iForce=1): native fire control's dumb fire.
PyObject* w_fire_dumb(PyObject* self, PyObject* const*, Py_ssize_t nargs, PyObject* kwnames) {
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    if (nargs + nkw > 2) {
        PyErr_SetString(PyExc_TypeError, "FireDumb() takes at most 2 arguments");
        return nullptr;
    }
    // THE SDK ROUTES (k1_sdk_routes.h; T20 slice 20-Z2 A4): C, no longer
    // native_combat.k1_dumb_fire by name.
    return k1_sdk_routes::dumb_fire(self);
}

// ── The weapon geometry's C front-ends (C runtime phase 2 Task 11 fix
// round 1) ──────────────────────────────────────────────────────────────────
// CalculateRoughDirection, PhaserBank.CanHit and PhaserSystem._can_engage
// read their inputs as the deleted Python helpers did (the emitter's record,
// the ship's GetWorldRotation, the objects' GetWorldLocation and
// frames.containing_set) and compute through weapon_geometry.h's one
// implementation, which the kernels' twins call too. The deleted helpers
// (weapon_subsystems._emitter_world_direction / _emitter_in_arc /
// _target_within_range_gu / _same_set) are recorded in
// tests/fixtures/weapon_geometry_vectors.json.gz; the names are bound to the
// module functions below.
// CanHit's mount is the kernels' twin too (geom::mount, fix round 2).
namespace geom {

// `ship.GetWorldRotation()` when `ship` is not None, has one and it answers
// a TGMatrix3: *has true and its nine floats row-major (the deleted guards:
// `ship is not None and hasattr(...)`, `isinstance(rot, TGMatrix3)`).
// 0, or -1.
int world_rotation(PyObject* ship, double rot[9], bool* has) {
    *has = false;
    if (ship == Py_None) return 0;
    Ref m(ncall0(ship, "GetWorldRotation"));
    if (!m) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    PyTypeObject* mt = registered_matrix_type();
    const int is = mt != nullptr ? PyObject_IsInstance(m.get(), reinterpret_cast<PyObject*>(mt)) : 0;
    if (is <= 0) return is;
    static const char* const kNames[9] = {"m00", "m01", "m02", "m10", "m11",
                                          "m12", "m20", "m21", "m22"};
    for (int i = 0; i < 9; ++i) {
        Ref v(PyObject_GetAttrString(m.get(), kNames[i]));
        if (!v || to_double(v.get(), &rot[i]) < 0) return -1;
    }
    *has = true;
    return 0;
}

// The emitter's record (its row, else its parked record): TypeError for an
// object that is no ShipSubsystem.
const cb::SubsystemRow* emitter_record(PyObject* emitter, const char* what) {
    const cb::SubsystemRow* r = sub::record_of(emitter);
    if (r == nullptr && !PyErr_Occurred())
        PyErr_Format(PyExc_TypeError, "%s: %.200s is no ShipSubsystem", what,
                     Py_TYPE(emitter)->tp_name);
    return r;
}

// hasattr(o, name): 1 / 0 (an AttributeError), or -1.
int has_attr(PyObject* o, PyObject* name) {
    PyObject* v = nullptr;
    const int r = _PyObject_LookupAttr(o, name, &v);
    Py_XDECREF(v);
    return r;
}

// A TGPoint3-like's x, y, z. 0, or -1.
int xyz(PyObject* p, cb::Vec3* out) {
    const char* axes[3] = {"x", "y", "z"};
    for (int i = 0; i < 3; ++i) {
        Ref a(PyObject_GetAttrString(p, axes[i]));
        if (!a || to_double(a.get(), &(*out)[i]) < 0) return -1;
    }
    return 0;
}

// weapon_subsystems._emitter_world_direction(emitter, ship): a fresh TGPoint3.
PyObject* world_direction(PyObject* emitter, PyObject* ship) {
    const cb::SubsystemRow* e = emitter_record(emitter, "CalculateRoughDirection");
    if (e == nullptr) return nullptr;
    double rot[9];
    bool has;
    if (world_rotation(ship, rot, &has) < 0) return nullptr;
    e = sub::record_of(emitter);  // re-fetched: GetWorldRotation may run Python
    if (e == nullptr) return emitter_record(emitter, "CalculateRoughDirection"), nullptr;
    const cb::Vec3 d = cb::emitter_world_direction(*e, has ? rot : nullptr);
    return make_point_nothrow(d[0], d[1], d[2]);
}

// weapon_subsystems._emitter_in_arc(emitter, ship, aim): 1 / 0, or -1.
int in_arc(PyObject* emitter, PyObject* ship, const cb::Vec3& aim) {
    if (emitter_record(emitter, "_emitter_in_arc") == nullptr) return -1;
    double rot[9];
    bool has;
    if (world_rotation(ship, rot, &has) < 0) return -1;
    const cb::SubsystemRow* e = emitter_record(emitter, "_emitter_in_arc");
    if (e == nullptr) return -1;
    return cb::emitter_in_arc(*e, has ? rot : nullptr, aim) ? 1 : 0;
}

// `obj.GetWorldLocation()`: 1 with *out, 0 for an object with none, -1.
int world_location(PyObject* obj, cb::Vec3* out) {
    Ref p(ncall0(obj, "GetWorldLocation"));
    if (!p) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    return xyz(p.get(), out) < 0 ? -1 : 1;
}

// weapon_subsystems._target_within_range_gu(ship, target, max_range_gu): a
// None side is out of range; an object with no GetWorldLocation (a legacy
// fixture) is in range; a target outside the ship's set (frames.
// containing_set; a setless side shares none) is out. 1 / 0, or -1.
int within_range_gu(PyObject* ship, PyObject* target, double max_range_gu) {
    if (ship == Py_None || target == Py_None) return 0;
    PyObject* nm_loc = NM("GetWorldLocation");
    const int hs = has_attr(ship, nm_loc);
    if (hs < 0) return -1;
    const int ht = hs ? has_attr(target, nm_loc) : 0;
    if (ht < 0) return -1;
    if (!hs || !ht) return 1;
    Ref sa(mcall("engine.systems.frames", "containing_set", {ship}));
    if (!sa) return -1;
    if (sa.get() == Py_None) return 0;
    Ref sb(mcall("engine.systems.frames", "containing_set", {target}));
    if (!sb) return -1;
    if (sa.get() != sb.get()) return 0;
    cb::Vec3 sp, tp;
    const int a = world_location(ship, &sp);
    if (a <= 0) return a < 0 ? -1 : 1;
    const int b = world_location(target, &tp);
    if (b <= 0) return b < 0 ? -1 : 1;
    return cb::within_range(sp, tp, max_range_gu) ? 1 : 0;
}

// step_memo.active(): `_depth > 0` (the module from sys.modules). 1, 0, -1.
int step_memo_active() {
    Ref d(mattr("engine.core.step_memo", "_depth"));
    if (!d) return -1;
    Ref zero(PyLong_FromLong(0));
    return zero ? PyObject_RichCompareBool(d.get(), zero.get(), Py_GT) : -1;
}

// THE MOUNT (the deleted subsystems.subsystem_world_position's answer; T20 slice
// 20-Xb X-1b): PhaserBank.CanHit's mount, the weapons display's aim origin
// and ShipSubsystem.GetWorldLocation's (weapons_native.h THE MOUNT).
int mount(PyObject* bank, PyObject* ship, cb::Vec3* out) {
    double v[3];
    if (mount_world(bank, ship, true, v) < 0) return -1;
    *out = {v[0], v[1], v[2]};
    return 0;
}

// The unit vector (dx, dy, dz) / ((dx*dx + dy*dy + dz*dz) ** 0.5) when
// that length is > 1e-6 (weapon_subsystems.py's `** 0.5`: libm pow).
bool unit(double dx, double dy, double dz, cb::Vec3* out) {
    const double length = cb::py_pow(dx * dx + dy * dy + dz * dz, 0.5);
    if (!(length > 1e-6)) return false;
    *out = {dx / length, dy / length, dz / length};
    return true;
}

// The deleted weapon_subsystems._resolve_aim_world(ship, None): the ship's
// body +Y rotated into world by its GetWorldRotation (a TGMatrix3), else
// +Y, normalised. 0, or -1.
int ship_forward(PyObject* ship, cb::Vec3* out) {
    double rot[9];
    bool has = false;
    if (ship != Py_None && world_rotation(ship, rot, &has) < 0) return -1;
    cb::Vec3 fwd{0.0, 1.0, 0.0};
    if (has)
        fwd = {rot[0] * fwd[0] + rot[1] * fwd[1] + rot[2] * fwd[2],
               rot[3] * fwd[0] + rot[4] * fwd[1] + rot[5] * fwd[2],
               rot[6] * fwd[0] + rot[7] * fwd[1] + rot[8] * fwd[2]};
    if (!unit(fwd[0], fwd[1], fwd[2], out)) *out = {0.0, 1.0, 0.0};
    return 0;
}

// The deleted weapon_subsystems._resolve_bank_aim_world(bank, target)
// (recorded in tests/fixtures/weapon_geometry_vectors.json.gz; T20 slice 20-Xb
// X-1a): the unit vector from the bank's world mount (geom::mount with no
// ship: the climbed one) to target.GetWorldLocation(); ship-forward when
// the two coincide; +Y for a None side or a target with no
// GetWorldLocation. A bank with no native row (or no row at all: a
// double) takes THE MOUNT's port, as every mount caller does. 0, or -1.
int bank_aim_world(PyObject* bank, PyObject* target, cb::Vec3* out) {
    if (bank == Py_None || target == Py_None) {
        *out = {0.0, 1.0, 0.0};
        return 0;
    }
    // target.GetWorldLocation() (as native code calls it): read first, so a
    // target with none answers +Y before the mount is asked (the deleted
    // `not hasattr(target, "GetWorldLocation")` guard).
    cb::Vec3 tp;
    const int t = world_location(target, &tp);
    if (t < 0) return -1;
    if (t == 0) {
        *out = {0.0, 1.0, 0.0};
        return 0;
    }
    // A bank with no native row is answered as the deleted Python answered
    // it (its `_emitter_world_position`, THE MOUNT's port; T20 slice 20-Xb
    // fix round 1, Ruling T20-36 item 7), never refused.
    cb::Vec3 origin;
    if (mount(bank, Py_None, &origin) < 0) return -1;
    if (unit(tp[0] - origin[0], tp[1] - origin[1], tp[2] - origin[2], out)) return 0;
    Ref ship(sub::climb_to_ship(bank, nullptr));
    if (!ship) return -1;
    return ship_forward(ship.get(), out);
}

}  // namespace geom

namespace {
// THE MOUNT FALLBACKS (TEST ONLY: test_mount_fallbacks()): every mount
// answer by the path it took, "native" for the twin, else the reason the
// twin could not answer (THE PORT answers those). One fixed counter per
// reason, named by kMountReasonNames; the GIL guards it; never reset.
enum class MountReason : std::size_t {
    native,
    window,
    rowless_sub,
    rowless_ship,
    stale_slot,
    stale_owner,
    stale_unencodable,
    invalid,
    count_,
};
constexpr std::size_t kMountReasons = static_cast<std::size_t>(MountReason::count_);
// The dict keys test_mount_fallbacks() answers, in MountReason's order.
constexpr std::array<const char*, kMountReasons> kMountReasonNames = {
    "native",     "window",      "rowless_sub",       "rowless_ship",
    "stale_slot", "stale_owner", "stale_unencodable", "invalid",
};
// One non-null name per MountReason (final review m3): an enumerator added
// without its name would value-initialise to nullptr here, and
// test_mount_fallbacks()'s PyDict_SetItemString would crash on its first
// count.
constexpr bool every_mount_reason_named() {
    for (const char* name : kMountReasonNames)
        if (name == nullptr) return false;
    return true;
}
static_assert(every_mount_reason_named(),
              "kMountReasonNames: one non-null name per MountReason");

std::array<std::uint64_t, kMountReasons>& mount_tally() {
    static std::array<std::uint64_t, kMountReasons> t{};
    return t;
}

void count_mount(MountReason reason) { mount_tally()[static_cast<std::size_t>(reason)] += 1; }

// Why the twin's PartStale: an explicit ship that is not the mount's own
// (stale_owner), a ship whose pose table could not be encoded
// (stale_unencodable: case (2)), else a slot not current (stale_slot).
MountReason stale_reason(std::int64_t bh, std::int64_t sh) {
    std::int64_t owner = -1;
    try {
        owner = cb::climb_to_ship_of(cb::mirror(), bh);
    } catch (const std::exception&) {
        return MountReason::stale_slot;
    }
    if (sh != -1 && owner != sh) return MountReason::stale_owner;
    const std::int64_t ship_h = sh != -1 ? sh : owner;
    if (ship_h >= 0 && part_slots::pose_table_unencodable(ship_h))
        return MountReason::stale_unencodable;
    return MountReason::stale_slot;
}

// THE MOUNT TWIN (weapons_native.h, THE MOUNT): the kernels'
// subsystem_world_position(sub, ship) for a subsystem with a row and a ship
// that is None or has one, outside the published-pose read window (ruling
// T11-R4), memoised while step_memo is active and `allow_memo`. 1 with
// out[0..2]; 0 when THE PORT must answer (a row-less subsystem or ship,
// the window open, a twin refusal: any std::invalid_argument, PartStale
// included), the reason counted; -1 with an error.
int mount_twin_counted(PyObject* sub, PyObject* ship, double out[3], bool allow_memo) {
    const std::int64_t bh = handle(sub);
    const std::int64_t sh =
        ship == Py_None ? -1 : native_base::handle_of(ship, cb::Kind::Object);
    if (bh < 0) return count_mount(MountReason::rowless_sub), 0;
    if (ship != Py_None && sh < 0) return count_mount(MountReason::rowless_ship), 0;
    if (cb::published_poses().is_open()) return count_mount(MountReason::window), 0;
    const int memo = allow_memo ? geom::step_memo_active() : 0;
    if (memo < 0) return -1;
    try {
        const cb::Vec3 p = cb::subsystem_world_position(cb::mirror(), bh, sh, memo == 1);
        out[0] = p[0];
        out[1] = p[1];
        out[2] = p[2];
        count_mount(MountReason::native);
        return 1;
    } catch (const cb::PartStale&) {
        count_mount(stale_reason(bh, sh));
        return 0;  // the twin cannot answer: THE PORT does
    } catch (const std::invalid_argument&) {
        count_mount(MountReason::invalid);
        return 0;  // the twin cannot answer: THE PORT does
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
}
}  // namespace

PyObject* mount_fallbacks() {
    // The counts copied before anything allocates (CPA-66); a reason never
    // counted is no key, as the dict always answered.
    const std::array<std::uint64_t, kMountReasons> copy = mount_tally();
    Ref d(PyDict_New());
    if (!d) return nullptr;
    for (std::size_t i = 0; i < kMountReasons; ++i) {
        if (copy[i] == 0) continue;
        Ref n(PyLong_FromUnsignedLongLong(copy[i]));
        if (!n || PyDict_SetItemString(d.get(), kMountReasonNames[i], n.get()) < 0)
            return nullptr;
    }
    return d.release();
}

namespace {
// `obj.<name>()` as native code calls it, an AttributeError (the deleted
// body's `hasattr` guard) answered as *missing. NEW, or nullptr (an error,
// or missing with none set).
PyObject* call_or_missing(PyObject* obj, const char* name, bool* missing) {
    *missing = false;
    PyObject* r = ncall0(obj, name);
    if (r == nullptr && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        *missing = true;
    }
    return r;
}
}  // namespace

int mount_at(PyObject* sub, PyObject* ship, PyObject* ship_pos, PyObject* rot_in,
             double out[3]) {
    cb::Vec3 pos;
    if (geom::xyz(ship_pos, &pos) < 0) return -1;
    // local = sub.GetPosition() if hasattr(sub, "GetPosition") else None
    bool missing;
    Ref local(call_or_missing(sub, "GetPosition", &missing));
    if (!local && !missing) return -1;
    PyObject* point_type = mattr("engine.appc.math", "TGPoint3");
    if (point_type == nullptr) return -1;
    Ref pt(point_type);
    int is_point = 0;
    if (local) {
        is_point = PyObject_IsInstance(local.get(), pt.get());
        if (is_point < 0) return -1;
    }
    if (!is_point) {  // no 3D mount: the ship's location
        out[0] = pos[0];
        out[1] = pos[1];
        out[2] = pos[2];
        return 0;
    }
    cb::Vec3 l;
    if (geom::xyz(local.get(), &l) < 0) return -1;
    // part_transform_point(ship, (x, y, z), prop=physical_parents.property_of(sub)):
    // the articulation's C answer, the property rule by name.
    Ref point(Py_BuildValue("(ddd)", l[0], l[1], l[2]));
    if (!point) return -1;
    Ref prop(mcall("engine.appc.physical_parents", "property_of", {sub}));
    if (!prop) return -1;
    Ref moved(art::transform_point_of(ship, point.get(), prop.get()));
    if (!moved) return -1;
    double off[3];
    for (Py_ssize_t i = 0; i < 3; ++i) {
        Ref c(PySequence_GetItem(moved.get(), i));
        if (!c || to_double(c.get(), &off[i]) < 0) return -1;
    }
    // rot = rotation(): the given pose's, else the ship's GetWorldRotation.
    double rot[9];
    bool has = false;
    if (rot_in != nullptr) {
        PyTypeObject* mt = registered_matrix_type();
        const int is = mt != nullptr
                           ? PyObject_IsInstance(rot_in, reinterpret_cast<PyObject*>(mt))
                           : 0;
        if (is < 0) return -1;
        if (is) {
            static const char* const kNames[9] = {"m00", "m01", "m02", "m10", "m11",
                                                  "m12", "m20", "m21", "m22"};
            for (int i = 0; i < 9; ++i) {
                Ref v(PyObject_GetAttrString(rot_in, kNames[i]));
                if (!v || to_double(v.get(), &rot[i]) < 0) return -1;
            }
            has = true;
        }
    } else if (geom::world_rotation(ship, rot, &has) < 0) {
        return -1;
    }
    if (has) {  // offset.MultMatrixLeft(rot): R . offset
        const double x = rot[0] * off[0] + rot[1] * off[1] + rot[2] * off[2];
        const double y = rot[3] * off[0] + rot[4] * off[1] + rot[5] * off[2];
        const double z = rot[6] * off[0] + rot[7] * off[1] + rot[8] * off[2];
        off[0] = x;
        off[1] = y;
        off[2] = z;
    }
    out[0] = pos[0] + off[0];
    out[1] = pos[1] + off[1];
    out[2] = pos[2] + off[2];
    return 0;
}

int mount_world(PyObject* sub, PyObject* ship_in, bool allow_memo, double out[3]) {
    const int twin = mount_twin_counted(sub, ship_in, out, allow_memo);
    if (twin != 0) return twin < 0 ? -1 : 0;
    // THE PORT: the deleted _subsystem_world_position, statement for
    // statement, where the twin cannot answer.
    Ref ship(Py_NewRef(ship_in));
    if (ship.get() == Py_None) {
        bool missing;
        Ref climbed(call_or_missing(sub, "_climb_to_ship", &missing));
        if (!climbed && !missing) return -1;
        ship.reset(climbed ? climbed.release() : Py_NewRef(Py_None));
    }
    if (ship.get() == Py_None) {
        out[0] = out[1] = out[2] = 0.0;
        return 0;
    }
    bool missing;
    Ref loc(call_or_missing(ship.get(), "GetWorldLocation", &missing));
    if (!loc && !missing) return -1;
    if (missing) {
        out[0] = out[1] = out[2] = 0.0;
        return 0;
    }
    return mount_at(sub, ship.get(), loc.get(), nullptr, out);
}

// ── THE STRIP (T20 slice 20-Z2 A6; weapons_native.h) ─────────────────────
// ShipSubsystem._emitter_world_position / _strip_emit_position, the deleted
// Python (engine/appc/subsystems.py) statement for statement over THE
// MOUNT, recorded in tests/fixtures/weapon_geometry_vectors.json.gz. The App methods
// the body called (GetLength, _climb_to_ship, the ship's GetWorldRotation,
// GetDirection, GetUp, GetArcWidthAngles) are the method table's C
// functions as native code calls them (Option A; an attribute only for an
// object no App class declares the name on); the float arithmetic is the
// body's, in its order (this file is built with -ffp-contract=off), its
// math calls CPython's (py_math.h).

// _emitter_world_position(): THE MOUNT with no ship (the one it climbs
// to), a fresh TGPoint3.
PyObject* ss_emitter_world_position(PyObject* self, PyObject*) {
    double v[3];
    if (mount_world(self, Py_None, true, v) < 0) return nullptr;
    return make_point_nothrow(v[0], v[1], v[2]);
}

// _strip_emit_position(target_world): the point of the phaser strip (a rim
// of radius GetLength() around the mount, swept across GetArcWidthAngles()
// about the up axis) closest in yaw to `target_world`; the mount itself
// for no length, no ship or no TGMatrix3 rotation. A fresh TGPoint3.
PyObject* ss_strip_emit_position(PyObject* self, PyObject* target_world) {
    // center = self._emitter_world_position()
    double center[3];
    if (mount_world(self, Py_None, true, center) < 0) return nullptr;
    // length = self.GetLength() if hasattr(self, "GetLength") else 0.0
    double length = 0.0;
    const int has_len = has(self, "GetLength");
    if (has_len < 0) return nullptr;
    if (has_len == 1) {
        Ref l(ncall0(self, "GetLength"));
        if (!l || to_double(l.get(), &length) < 0) return nullptr;
    }
    if (length <= 0.0) return make_point_nothrow(center[0], center[1], center[2]);
    // ship = self._climb_to_ship()
    Ref ship(ncall0(self, "_climb_to_ship"));
    if (!ship) return nullptr;
    if (ship.get() == Py_None) return make_point_nothrow(center[0], center[1], center[2]);
    // rot = ship.GetWorldRotation() if hasattr(...) else None;
    // isinstance(rot, TGMatrix3), else the mount.
    double rot[9];
    bool has_rot = false;
    if (geom::world_rotation(ship.get(), rot, &has_rot) < 0) return nullptr;
    if (!has_rot) return make_point_nothrow(center[0], center[1], center[2]);
    // fwd_body, up_body = self.GetDirection(), self.GetUp()
    Ref fwd_body(ncall0(self, "GetDirection"));
    if (!fwd_body) return nullptr;
    Ref up_body(ncall0(self, "GetUp"));
    if (!up_body) return nullptr;
    cb::Vec3 fb, ub;
    if (geom::xyz(fwd_body.get(), &fb) < 0 || geom::xyz(up_body.get(), &ub) < 0) return nullptr;
    // world_forward / world_up = TGPoint3(...).MultMatrixLeft(rot):
    // x = m00*x + m01*y + m02*z (left to right), and so on.
    const double f[3] = {rot[0] * fb[0] + rot[1] * fb[1] + rot[2] * fb[2],
                         rot[3] * fb[0] + rot[4] * fb[1] + rot[5] * fb[2],
                         rot[6] * fb[0] + rot[7] * fb[1] + rot[8] * fb[2]};
    const double u[3] = {rot[0] * ub[0] + rot[1] * ub[1] + rot[2] * ub[2],
                         rot[3] * ub[0] + rot[4] * ub[1] + rot[5] * ub[2],
                         rot[6] * ub[0] + rot[7] * ub[1] + rot[8] * ub[2]};
    // world_right = forward x up
    const double r[3] = {f[1] * u[2] - f[2] * u[1], f[2] * u[0] - f[0] * u[2],
                         f[0] * u[1] - f[1] * u[0]};
    // The target offset projected onto (forward, right).
    cb::Vec3 tw;
    if (geom::xyz(target_world, &tw) < 0) return nullptr;
    const double dx = tw[0] - center[0];
    const double dy = tw[1] - center[1];
    const double dz = tw[2] - center[2];
    const double fwd_proj = dx * f[0] + dy * f[1] + dz * f[2];
    const double right_proj = dx * r[0] + dy * r[1] + dz * r[2];
    // The yaw, clamped to the bank's arc: max(lo, min(hi, yaw)).
    double yaw = (fwd_proj == 0.0 && right_proj == 0.0) ? 0.0
                                                         : cb::py_atan2(right_proj, fwd_proj);
    Ref arc(ncall0(self, "GetArcWidthAngles"));
    if (!arc) return nullptr;
    // The unpack texts below are not CPython's exact ones [TEXT]: unreachable
    // while GetArcWidthAngles is the C getter, which always answers a pair.
    Ref seq(PySequence_Fast(arc.get(), "cannot unpack non-iterable object"));
    if (!seq) return nullptr;
    if (PySequence_Fast_GET_SIZE(seq.get()) != 2) {
        PyErr_Format(PyExc_ValueError, "expected 2 values to unpack (got %zd)",
                     PySequence_Fast_GET_SIZE(seq.get()));
        return nullptr;
    }
    double lo, hi;
    if (to_double(PySequence_Fast_GET_ITEM(seq.get(), 0), &lo) < 0 ||
        to_double(PySequence_Fast_GET_ITEM(seq.get(), 1), &hi) < 0)
        return nullptr;
    yaw = cb::py_max(lo, cb::py_min(hi, yaw));
    // emit = cos(yaw)*forward + sin(yaw)*right; then center + emit*length.
    const double c = cb::py_cos(yaw);
    const double sn = cb::py_sin(yaw);
    const double e[3] = {f[0] * c + r[0] * sn, f[1] * c + r[1] * sn, f[2] * c + r[2] * sn};
    return make_point_nothrow(center[0] + e[0] * length, center[1] + e[1] * length,
                              center[2] + e[2] * length);
}

// CalculateRoughDirection(): the mount direction in WORLD space (geom).
PyObject* w_rough_direction(PyObject* self, PyObject*) {
    Ref ship(sub::climb_to_ship(self, nullptr));
    if (!ship) return nullptr;
    return geom::world_direction(self, ship.get());
}

PyObject* w_weapon_appeal(PyObject* self, PyObject*) {
    const int d = disabled(self);
    return d < 0 ? nullptr : PyFloat_FromDouble(d ? 0.0 : 1.0);
}

PyObject* w_is_member_of_group(PyObject* self, PyObject* g) { return member_of_group(self, g); }

// ═══ WeaponSystem ══════════════════════════════════════════════════════════

PyObject* ws_set_single_fire(PyObject* self, PyObject* v) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetSingleFire") < 0) return nullptr;
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "SetSingleFire", &row);
    if (r == nullptr) return nullptr;
    r->wsys_mut()._single_fire = x;
    sub::wrote(row);
    Py_RETURN_NONE;
}

PyObject* ws_should_be_aimed(PyObject* self, PyObject*) {
    Ref prop(ncall0(self, "GetProperty"));
    if (!prop) return nullptr;
    if (prop.get() == Py_None) {
        // getattr(None, "IsAimedWeapon", None) is None
        return PyLong_FromLong(0);
    }
    if (method_table::resolve_fixed(prop.get(), "IsAimedWeapon") == nullptr) {
        Ref f(getattr_none(prop.get(), "IsAimedWeapon"));
        if (!f) return nullptr;
        if (f.get() == Py_None) return PyLong_FromLong(0);
        return PyObject_CallNoArgs(f.get());
    }
    return ncall0(prop.get(), "IsAimedWeapon");
}

PyObject* ws_get_firing_chains(PyObject* self, PyObject*) {
    Ref prop(ncall0(self, "GetProperty"));
    if (!prop) return nullptr;
    Ref chains;
    if (prop.get() != Py_None) {
        PyObject* out = nullptr;
        const int got = sh::prop_call(prop.get(), NM("GetFiringChains"), &out);
        if (got < 0) return nullptr;
        if (got == 1) chains.reset(out);
    }
    if (chains && PyList_Check(chains.get())) return chains.release();
    return PyList_New(0);
}

PyObject* ws_set_firing_chain_mode(PyObject* self, PyObject* n) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetFiringChainMode") < 0) return nullptr;
    Ref chains(ncall0(self, "GetFiringChains"));
    if (!chains) return nullptr;
    const Py_ssize_t len = PyObject_Length(chains.get());
    if (len < 0) return nullptr;
    const std::int64_t hi = std::max<std::int64_t>(0, len - 1);
    std::int64_t x;
    if (to_int64(n, &x) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "SetFiringChainMode", &row);
    if (r == nullptr) return nullptr;
    r->wsys_mut()._firing_chain_mode = std::max<std::int64_t>(0, std::min(x, hi));
    sub::wrote(row);
    Py_RETURN_NONE;
}

// _active_chain_groups(): the active chain's groups, [0] with none.
PyObject* ws_active_chain_groups(PyObject* self, PyObject*) {
    Ref chains(ncall0(self, "GetFiringChains"));
    if (!chains) return nullptr;
    const int t = PyObject_IsTrue(chains.get());
    if (t < 0) return nullptr;
    if (!t) return Py_BuildValue("[i]", 0);
    const Py_ssize_t len = PyObject_Length(chains.get());
    if (len < 0) return nullptr;
    // The row AFTER the length: a property that is no App class is asked by
    // attribute (sh::prop_call), so the list may be a subclass whose
    // __len__ runs Python that moves the row. The mode is copied out at
    // once; nothing below reads the row (checkpoint A sweep A9a fix round 1,
    // M2).
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    Ref mode(PyLong_FromLongLong(r->wsys()._firing_chain_mode));
    Ref ln(PyLong_FromSsize_t(len));
    Ref idx(mode && ln ? PyNumber_Remainder(mode.get(), ln.get()) : nullptr);
    Ref entry(idx ? PyObject_GetItem(chains.get(), idx.get()) : nullptr);
    if (!entry) return nullptr;
    Ref it(PyObject_GetIter(entry.get()));
    Ref label(it ? PyIter_Next(it.get()) : nullptr);
    Ref groups(label ? PyIter_Next(it.get()) : nullptr);
    if (!groups) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "not enough values to unpack");
        return nullptr;
    }
    Ref extra(PyIter_Next(it.get()));
    if (extra) {
        PyErr_SetString(PyExc_ValueError, "too many values to unpack (expected 2)");
        return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    const int g = PyObject_IsTrue(groups.get());
    if (g < 0) return nullptr;
    if (!g) return Py_BuildValue("[i]", 0);
    return PySequence_List(groups.get());
}

PyObject* ws_add_target(PyObject* self, PyObject* target) {
    if (target == Py_None) Py_RETURN_NONE;
    Ref members(list_members(self));
    if (!members) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(members.get()); ++i)
        if (PyList_GET_ITEM(members.get(), i) == target) Py_RETURN_NONE;
    if (sh::ref_handle(target, static_cast<int>(cb::Kind::Object)) < 0) {
        const int in = PySequence_Contains(members.get(), target);
        if (in < 0) return nullptr;
        if (in) Py_RETURN_NONE;
    }
    if (PyList_Append(members.get(), target) < 0) return nullptr;
    if (list_write(self, "_add_target", members.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ws_get_num_targets(PyObject* self, PyObject*) {
    Ref members(list_members(self));
    return members ? PyLong_FromSsize_t(PyList_GET_SIZE(members.get())) : nullptr;
}

PyObject* ws_target_list(PyObject* self, PyObject*) {
    Ref members(list_members(self));
    return members ? PyList_AsTuple(members.get()) : nullptr;
}

PyObject* ws_is_in_target_list(PyObject* self, PyObject* target) {
    if (target == Py_None) return PyLong_FromLong(0);
    Ref members(list_members(self));
    if (!members) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(members.get()); ++i)
        if (PyList_GET_ITEM(members.get(), i) == target) return PyLong_FromLong(1);
    return PyLong_FromLong(0);
}

namespace {
// The children's StopFiring, each `if w is not None and hasattr(w,
// "StopFiring")`. 0, or -1.
int stop_children(PyObject* self) {
    Ref n(sub::get_num_child_subsystems(self, nullptr));
    if (!n) return -1;
    const long k = PyLong_AsLong(n.get());
    if (k == -1 && PyErr_Occurred()) return -1;
    for (long i = 0; i < k; ++i) {
        Ref idx(PyLong_FromLong(i));
        if (!idx) return -1;
        PyObject* a[1] = {idx.get()};
        Ref w(sub::get_child_subsystem(self, a, 1, nullptr));
        if (!w) return -1;
        if (w.get() == Py_None) continue;
        const int h = has(w.get(), "StopFiring");
        if (h < 0) return -1;
        if (!h) continue;
        Ref r(ncall0(w.get(), "StopFiring"));
        if (!r) return -1;
    }
    return 0;
}

// The base StopFiring's writes then the children's stops.
int ws_stop_body(PyObject* self) {
    {
        bool row;
        Row* r = wr(self, "StopFiring", &row);
        if (r == nullptr) return -1;
        r->wsys_mut()._fire_held = 0;
        sub::wrote(row);
    }
    if (ref_write(self, "StopFiring", "_held_target_keep", Py_None,
                  [](Row& r, std::int64_t h) { r.wsys_mut()._held_target = h; }) < 0)
        return -1;
    if (offset_write(self, "StopFiring", cb::Field::_held_offset, Py_None) < 0) return -1;
    Ref empty(PyList_New(0));
    if (!empty || list_write(self, "StopFiring", empty.get()) < 0) return -1;
    {
        bool row;
        Row* r = wr(self, "StopFiring", &row);
        if (r == nullptr) return -1;
        r->wsys_mut()._last_group_fired = -1;
        sub::wrote(row);
    }
    return stop_children(self);
}

// `any(w.IsFiring() for w in children)` (each `w is not None and
// hasattr(w, "IsFiring")`): 1 / 0 / -1.
int any_child_firing(PyObject* self, bool need_has) {
    Ref n(sub::get_num_child_subsystems(self, nullptr));
    if (!n) return -1;
    const long k = PyLong_AsLong(n.get());
    if (k == -1 && PyErr_Occurred()) return -1;
    for (long i = 0; i < k; ++i) {
        Ref idx(PyLong_FromLong(i));
        if (!idx) return -1;
        PyObject* a[1] = {idx.get()};
        Ref w(sub::get_child_subsystem(self, a, 1, nullptr));
        if (!w) return -1;
        if (w.get() == Py_None) continue;
        if (need_has) {
            const int h = has(w.get(), "IsFiring");
            if (h < 0) return -1;
            if (!h) continue;
        }
        Ref r(ncall0(w.get(), "IsFiring"));
        if (!r) return -1;
        const int t = PyObject_IsTrue(r.get());
        if (t != 0) return t;
    }
    return 0;
}
}  // namespace

PyObject* ws_stop_firing(PyObject* self, PyObject* const*, Py_ssize_t, PyObject*) {
    return ws_stop_body(self) < 0 ? nullptr : none();
}

PyObject* ws_stop_firing_at_target(PyObject* self, PyObject*) {
    PyObject* r = ncall(self, "StopFiring", {});
    return r;
}

PyObject* ws_is_firing(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    if (r->wsys()._fire_held != 0) return PyLong_FromLong(1);
    const int f = any_child_firing(self, true);
    return f < 0 ? nullptr : PyLong_FromLong(f ? 1 : 0);
}

PyObject* ws_get_target(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    return r == nullptr ? nullptr : ref_read(self, r->weapon()._target, "_target_keep");
}

PyObject* ws_set_target(PyObject* self, PyObject* target) {
    if (ref_write(self, "SetTarget", "_target_keep", target,
                  [](Row& r, std::int64_t h) { r.weapon_mut()._target = h; }) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

// `_weapon_system_type`: a plain value in the instance dict (0 unset).
PyObject* ws_get_weapon_system_type(PyObject* self, PyObject*) {
    PyObject* v = sh::slot_get(self, NM("_weapon_system_type"));
    if (v != nullptr) return Py_NewRef(v);
    return PyErr_Occurred() ? nullptr : PyLong_FromLong(0);
}

PyObject* ws_set_weapon_system_type(PyObject* self, PyObject* v) {
    if (sh::main_only(self, "SetWeaponSystemType") < 0) return nullptr;
    Ref i(PyNumber_Long(v));
    if (!i || sh::slot_set(self, NM("_weapon_system_type"), i.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ws_get_num_weapons(PyObject* self, PyObject*) {
    return sub::get_num_child_subsystems(self, nullptr);
}

PyObject* ws_get_weapon(PyObject* self, PyObject* i) {
    PyObject* a[1] = {i};
    return sub::get_child_subsystem(self, a, 1, nullptr);
}

// ═══ The energy weapons ════════════════════════════════════════════════════

PyObject* ew_can_fire(PyObject* self, PyObject*) { return k1_sdk_routes::can_fire(self); }

namespace {
// Fire(target=None, offset=None)'s arguments.
int fire_args(const char* what, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
              PyObject** target, PyObject** offset) {
    *target = Py_None;
    *offset = Py_None;
    if (nargs > 2) {
        PyErr_Format(PyExc_TypeError, "%s() takes at most 2 arguments", what);
        return -1;
    }
    if (nargs >= 1) *target = args[0];
    if (nargs >= 2) *offset = args[1];
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* k = PyTuple_GET_ITEM(kwnames, i);
        if (PyUnicode_CompareWithASCIIString(k, "target") == 0) *target = args[nargs + i];
        else if (PyUnicode_CompareWithASCIIString(k, "offset") == 0) *offset = args[nargs + i];
        else {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", what, k);
            return -1;
        }
    }
    return 0;
}
}  // namespace

PyObject* ew_fire(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject *target, *offset;
    if (fire_args("Fire", args, nargs, kwnames, &target, &offset) < 0) return nullptr;
    return k1_sdk_routes::fire(self, target, offset);
}

// The mixin's StopFiring (a phaser bank's, a tractor beam's): its writes,
// then the loop sound's stop (LOOP_STOP queued while deferring).
PyObject* ew_stop_firing(PyObject* self, PyObject*) {
    bool row;
    Row* r = wr(self, "StopFiring", &row);
    if (r == nullptr) return nullptr;
    const bool was_firing = r->weapon()._firing != 0;
    r->weapon_mut()._firing = 0;
    cb::SubsystemEnergyWeapon* e = sub::part_mut<cb::SubsystemEnergyWeapon>(*r, "StopFiring");
    if (e == nullptr) return nullptr;
    e->_beam_on_countdown = 0.0;
    sub::wrote(row);
    if (!was_firing) Py_RETURN_NONE;
    if (effect(EffectKind::LOOP_STOP, {self}) < 0) return nullptr;
    Py_RETURN_NONE;
}

// PulseWeapon.StopFiring: no loop sound; the target refs cleared.
PyObject* pu_stop_firing(PyObject* self, PyObject*) {
    {
        bool row;
        Row* r = wr(self, "StopFiring", &row);
        if (r == nullptr) return nullptr;
        r->weapon_mut()._firing = 0;
        sub::wrote(row);
    }
    if (ref_write(self, "StopFiring", "_target_keep", Py_None,
                  [](Row& r, std::int64_t h) { r.weapon_mut()._target = h; }) < 0)
        return nullptr;
    if (offset_write(self, "StopFiring", cb::Field::_target_offset, Py_None) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ew_is_firing(PyObject* self, PyObject*) { return w_is_firing(self, nullptr); }

namespace {
bool beam_on(const Row& r) {
    return r.weapon()._firing != 0 && r.energy()._beam_on_countdown <= 0.0;
}
}  // namespace

PyObject* ew_is_beam_on(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    // `self._firing and self._beam_on_countdown <= 0.0`: False, or the
    // comparison's bool.
    if (r->weapon()._firing == 0) Py_RETURN_FALSE;
    return PyBool_FromLong(r->energy()._beam_on_countdown <= 0.0);
}

PyObject* ew_accumulate_dwell(PyObject* self, PyObject* dt_obj) {
    double dt;
    if (to_double(dt_obj, &dt) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "accumulate_dwell", &row);
    if (r == nullptr) return nullptr;
    if (!beam_on(*r)) return PyFloat_FromDouble(0.0);
    Ref flush(mattr(WS, "BEAM_DWELL_FLUSH_S"));
    double fl;
    if (!flush || to_double(flush.get(), &fl) < 0) return nullptr;
    r = wr(self, "accumulate_dwell", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemEnergyWeapon* e = sub::part_mut<cb::SubsystemEnergyWeapon>(*r, "accumulate_dwell");
    if (e == nullptr) return nullptr;
    if (e->_dwell > fl) {
        const double flushed = e->_dwell + dt;
        e->_dwell = 0.0;
        sub::wrote(row);
        return PyFloat_FromDouble(flushed);
    }
    e->_dwell += dt;
    sub::wrote(row);
    return PyFloat_FromDouble(0.0);
}

PyObject* ew_take_dwell(PyObject* self, PyObject*) {
    bool row;
    Row* r = wr(self, "take_dwell", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemEnergyWeapon* e = sub::part_mut<cb::SubsystemEnergyWeapon>(*r, "take_dwell");
    if (e == nullptr) return nullptr;
    const double flushed = e->_dwell;
    e->_dwell = 0.0;
    sub::wrote(row);
    return PyFloat_FromDouble(flushed);
}

PyObject* ew_set_power_setting(PyObject* self, PyObject* v) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetPowerSetting") < 0) return nullptr;
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "SetPowerSetting", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemEnergyWeapon* e = sub::part_mut<cb::SubsystemEnergyWeapon>(*r, "SetPowerSetting");
    if (e == nullptr) return nullptr;
    e->_power_setting = std::max<std::int64_t>(0, std::min<std::int64_t>(2, x));
    sub::wrote(row);
    Py_RETURN_NONE;
}

// ── UpdateCharge: the C K0 step on this one weapon ─────────────────────────

namespace {

// A K0 step's writes made in the mirror (as K0Session's walker makes them;
// no undo: nothing after them can fail).
void apply_step(cb::Mirror& m, std::int64_t h, const cb::K0Step& st) {
    for (const cb::K0FieldWrite& w : st.writes) {
        switch (w.type) {
            case cb::K0FieldWrite::Type::Float: m.set_f(h, w.field, w.d); break;
            case cb::K0FieldWrite::Type::Flag:
            case cb::K0FieldWrite::Type::Int: m.set_i(h, w.field, w.i); break;
            case cb::K0FieldWrite::Type::Slot:
                m.set_float_at(h, w.field, static_cast<std::size_t>(w.index), w.d);
                break;
            case cb::K0FieldWrite::Type::Watcher: m.set_f(h, cb::Field::_watch_value, w.d); break;
            case cb::K0FieldWrite::Type::Ref: m.set_ref(h, w.field, w.i); break;
            case cb::K0FieldWrite::Type::Null: m.set_fv(h, w.field, {}); break;
        }
    }
}

// The step's effect, after its writes (k0_charging.h THE EFFECT QUEUE).
int step_effect(PyObject* self, const cb::K0Step& st) {
    switch (st.record) {
        case cb::K0Kind::DEPLETE_STOP:
        case cb::K0Kind::HOLD_STOP:
            return st.loop_stop ? effect(EffectKind::LOOP_STOP, {self}) : 0;
        case cb::K0Kind::WATCH: {
            Ref o(PyFloat_FromDouble(st.watch_old)), n(PyFloat_FromDouble(st.watch_new));
            if (!o || !n) return -1;
            if (effect_drain::deferring()) {
                effect_queue().append_native(EffectKind::WATCH, handle(self), st.watch_old,
                                             st.watch_new);
                return 0;
            }
            return effect(EffectKind::WATCH, {self, o.get(), n.get()});
        }
        default:
            return 0;
    }
}

PyObject* refused(PyObject* self, cb::K0Reason why) {
    PyErr_Format(PyExc_RuntimeError,
                 "%.200s.UpdateCharge: the native charging step refused this weapon (%s)",
                 Py_TYPE(self)->tp_name, cb::k0_reason_name(why));
    return nullptr;
}

constexpr std::int64_t kPulseWeapon = 6;

}  // namespace

PyObject* ew_update_charge(PyObject* self, PyObject* dt_obj) {
    if (sh::main_only(self, "UpdateCharge") < 0) return nullptr;
    double dt;
    if (to_double(dt_obj, &dt) < 0) return nullptr;
    const std::int64_t h = handle(self);
    cb::Mirror& m = cb::mirror();
    const Row* r = h >= 0 ? m.subsystem(h) : nullptr;
    if (r == nullptr) {
        PyErr_Format(PyExc_RuntimeError, "%.200s.UpdateCharge: the weapon has no native record",
                     Py_TYPE(self)->tp_name);
        return nullptr;
    }
    try {
        cb::refuse_during_compute("a weapon's UpdateCharge");
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    }
    const bool pulse = r->weapon_kind == kPulseWeapon;
    try {
        const cb::K0Step st = pulse ? cb::step_pulse(m, h, dt) : cb::step_energy(m, h, dt);
        if (st.refusal) return refused(self, *st.refusal);
        apply_step(m, h, st);
        m.bump_epoch();
        if (step_effect(self, st) < 0) return nullptr;
        if (!pulse) Py_RETURN_NONE;
        // The watcher line, on the record the step just wrote.
        const cb::K0Step w = cb::pulse_watch(m, h);
        if (w.refusal) return refused(self, *w.refusal);
        apply_step(m, h, w);
        m.bump_epoch();
        if (step_effect(self, w) < 0) return nullptr;
    } catch (const std::exception& e) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    }
    Py_RETURN_NONE;
}

// GetChargePercentage (a pulse cannon's, a tractor beam's).
PyObject* ew_get_charge_percentage(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const cb::SubsystemEnergyWeapon& e = r->energy();
    if (e._max_charge <= 0.0) return PyFloat_FromDouble(0.0);
    return PyFloat_FromDouble(e._charge_level / e._max_charge);
}

// PhaserBank.GetChargePercentage: 0.0 when the parent is off or the bank
// disabled.
PyObject* pb_charge_percentage(PyObject* self, PyObject*) {
    {
        const Row* r = rd(self);
        if (r == nullptr) return nullptr;
        if (r->energy()._max_charge <= 0.0) return PyFloat_FromDouble(0.0);
    }
    Ref parent(sub::get_parent_subsystem(self, nullptr));
    if (!parent) return nullptr;
    if (parent.get() != Py_None) {
        Ref on(ncall0(parent.get(), "IsOn"));
        if (!on) return nullptr;
        const int t = PyObject_IsTrue(on.get());
        if (t < 0) return nullptr;
        if (!t) return PyFloat_FromDouble(0.0);
    }
    const int d = disabled(self);
    if (d < 0) return nullptr;
    if (d) return PyFloat_FromDouble(0.0);
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    return PyFloat_FromDouble(r->energy()._charge_level / r->energy()._max_charge);
}

PyObject* ew_set_charge_level(PyObject* self, PyObject* v) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetChargeLevel") < 0) return nullptr;
    double x;
    if (to_double(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "SetChargeLevel", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemEnergyWeapon* e = sub::part_mut<cb::SubsystemEnergyWeapon>(*r, "SetChargeLevel");
    if (e == nullptr) return nullptr;
    if (x < 0.0) e->_charge_level = 0.0;
    else if (x > e->_max_charge) e->_charge_level = e->_max_charge;
    else e->_charge_level = x;
    sub::wrote(row);
    Py_RETURN_NONE;
}

// PhaserBank.CanHit(point): in the bank's arc and within its range.
PyObject* pb_can_hit(PyObject* self, PyObject* point) {
    // A point by its REAL type (F3: never PyObject_IsInstance, which a
    // `__class__` claim answers; checkpoint A sweep A9a item 8).
    Ref cls(mattr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    if (!PyType_Check(cls.get()) ||
        !PyObject_TypeCheck(point, reinterpret_cast<PyTypeObject*>(cls.get())))
        return PyLong_FromLong(0);
    Ref ship(sub::get_parent_ship(self, nullptr));
    if (!ship) return nullptr;
    cb::Vec3 o, t;
    if (geom::mount(self, ship.get(), &o) < 0) return nullptr;
    if (geom::xyz(point, &t) < 0) return nullptr;
    const double dx = t[0] - o[0], dy = t[1] - o[1], dz = t[2] - o[2];
    const double dist = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (dist <= 0.0) return PyLong_FromLong(0);
    double max_range = 0.0;
    Ref prop(ncall0(self, "GetProperty"));
    if (!prop) return nullptr;
    if (prop.get() != Py_None) {
        PyObject* out = nullptr;
        const int answered = sh::prop_call(prop.get(), NM("GetMaxDamageDistance"), &out);
        if (answered < 0) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
            PyErr_Clear();
        } else if (answered == 1) {
            Ref v(out);
            if (to_double(v.get(), &max_range) < 0) {
                if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
                PyErr_Clear();
                max_range = 0.0;
            }
        }
    }
    if (max_range > 0.0 && dist > max_range) return PyLong_FromLong(0);
    const int ti = geom::in_arc(self, ship.get(), {dx / dist, dy / dist, dz / dist});
    return ti < 0 ? nullptr : PyLong_FromLong(ti ? 1 : 0);
}

// PulseWeapon.SetProperty: ShipSubsystem's, then the projectile module's
// launch values for the native mirror (the launch cache's push_pulse,
// launch_cache.h; T20 slice 20-I2a: a C call, no longer
// native_combat.push_pulse_params by name).
PyObject* pu_set_property(PyObject* self, PyObject* prop) {
    // sub::set_property checks the main thread first (nothing written or
    // pushed off it).
    Ref r(sub::set_property(self, prop));
    if (!r) return nullptr;
    return launch_cache::push_pulse_c(self) < 0 ? nullptr : none();
}

// The projectile script PulseWeapon.Fire would import for `bank`
// (weapons_native.h module_script; the deleted
// weapon_subsystems.pulse_module_script read as native code reads it): `bank.GetProperty() if hasattr(bank, "GetProperty")
// else None`, then `prop.GetModuleName()` when the property is not None and
// has one, else "", then `script or ""`. Both are App methods asked as
// native code asks them (THE RULE: ncall0 / has, method_table::
// resolve_fixed; a test double's by attribute): a patched GetModuleName is
// not honoured (Ruling T20-9 I2-4, Option A). NEW, or nullptr.
PyObject* module_script(PyObject* bank) {
    Ref prop;
    const int hp = has(bank, "GetProperty");
    if (hp < 0) return nullptr;
    if (hp) {
        prop.reset(ncall0(bank, "GetProperty"));
        if (!prop) return nullptr;
    } else {
        prop.reset(Py_NewRef(Py_None));
    }
    Ref script;
    int hm = 0;
    if (prop.get() != Py_None) {
        hm = has(prop.get(), "GetModuleName");
        if (hm < 0) return nullptr;
    }
    if (hm) {
        script.reset(ncall0(prop.get(), "GetModuleName"));
        if (!script) return nullptr;
    } else {
        script.reset(PyUnicode_FromString(""));
        if (!script) return nullptr;
    }
    const int t = PyObject_IsTrue(script.get());
    if (t < 0) return nullptr;
    return t ? script.release() : PyUnicode_FromString("");
}

// PulseWeapon.GetLaunchSpeed: the projectile module's GetLaunchSpeed().
PyObject* pu_get_launch_speed(PyObject* self, PyObject*) {
    Ref prop(ncall0(self, "GetProperty"));
    if (!prop) return nullptr;
    Ref script;
    if (prop.get() != Py_None) {
        const int h = has(prop.get(), "GetModuleName");
        if (h < 0) return nullptr;
        if (h) script.reset(ncall0(prop.get(), "GetModuleName"));
        else script.reset(PyUnicode_FromString(""));
    } else {
        script.reset(PyUnicode_FromString(""));
    }
    if (!script) return nullptr;
    const int t = PyObject_IsTrue(script.get());
    if (t < 0) return nullptr;
    if (!t) return PyFloat_FromDouble(0.0);
    Ref mod(mcall("importlib", "import_module", {script.get()}));
    if (!mod) {
        if (!PyErr_ExceptionMatches(PyExc_ImportError)) return nullptr;
        PyErr_Clear();
        return PyFloat_FromDouble(0.0);
    }
    const int hs = has(mod.get(), "GetLaunchSpeed");
    if (hs < 0) return nullptr;
    if (!hs) return PyFloat_FromDouble(0.0);
    Ref s(PyObject_CallMethod(mod.get(), "GetLaunchSpeed", nullptr));
    if (!s) return nullptr;
    return PyNumber_Float(s.get());
}

PyObject* pu_get_charge_watcher(PyObject* self, PyObject*) {
    // The slot weapon_init made (never a class attribute).
    PyObject* w = sh::slot_get(self, NM("_charge_watcher"));
    if (w == nullptr) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_AttributeError, "_charge_watcher");
        return nullptr;
    }
    return Py_NewRef(w);
}

// GetDamageScale: PULSE_DAMAGE_SCALE_BY_POWER_SETTING[_power_setting].
PyObject* pu_get_damage_scale(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const std::int64_t ps = r->energy()._power_setting;
    Ref table(mattr(WS, "PULSE_DAMAGE_SCALE_BY_POWER_SETTING"));
    Ref i(PyLong_FromLongLong(ps));
    if (!table || !i) return nullptr;
    return PyObject_GetItem(table.get(), i.get());
}

// _shot_cost: NormalDischargeRate x PULSE_COST_SCALE_BY_POWER_SETTING[ps].
PyObject* pu_shot_cost(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const double ndr = r->energy()._normal_discharge_rate;
    const std::int64_t ps = r->energy()._power_setting;
    Ref table(mattr(WS, "PULSE_COST_SCALE_BY_POWER_SETTING"));
    Ref i(PyLong_FromLongLong(ps));
    Ref s(table && i ? PyObject_GetItem(table.get(), i.get()) : nullptr);
    Ref d(PyFloat_FromDouble(ndr));
    if (!s || !d) return nullptr;
    return PyNumber_Multiply(d.get(), s.get());
}

// ═══ TorpedoSystem ═════════════════════════════════════════════════════════
// The slot table (`_ammo_by_slot`): the record's interleaved [slot, ammo
// handle, ...] in dict order (-1 None, -2 an ammo the mirror cannot name,
// kept by slot in `_ammo_by_slot_unnamed`); the ammo kept alive in
// `_ammo_by_slot_keep` (the dict last written).

namespace {

// The table as a fresh dict (`self._ammo_by_slot`).
PyObject* slots_dict(PyObject* self) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const std::vector<std::int64_t> ids = r->torpedo_system()._ammo_by_slot;
    PyObject* side = sh::slot_get(self, NM("_ammo_by_slot_unnamed"));
    if (side == nullptr && PyErr_Occurred()) return nullptr;
    Ref side_ref(side != nullptr ? Py_NewRef(side) : nullptr);
    Ref d(PyDict_New());
    if (!d) return nullptr;
    for (std::size_t i = 0; i + 1 < ids.size(); i += 2) {
        Ref slot(PyLong_FromLongLong(ids[i]));
        if (!slot) return nullptr;
        Ref v;
        if (ids[i + 1] == -1) {
            v.reset(Py_NewRef(Py_None));
        } else if (ids[i + 1] == cb::kRefUnrepresentable) {
            PyObject* x = side_ref ? PyDict_GetItemWithError(side_ref.get(), slot.get()) : nullptr;
            if (x == nullptr && PyErr_Occurred()) return nullptr;
            v.reset(Py_NewRef(x != nullptr ? x : Py_None));
        } else {
            PyObject* o = rowobj::borrowed(ids[i + 1]);
            v.reset(Py_NewRef(o != nullptr ? o : Py_None));
        }
        if (PyDict_SetItem(d.get(), slot.get(), v.get()) < 0) return nullptr;
    }
    return d.release();
}

// `self._ammo_by_slot = d` (slots ints within int64). 0, or -1.
int slots_write(PyObject* self, const char* method, PyObject* d) {
    std::vector<std::int64_t> ids;
    Ref unnamed(PyDict_New());
    if (!unnamed) return -1;
    PyObject *k, *v;
    Py_ssize_t pos = 0;
    while (PyDict_Next(d, &pos, &k, &v)) {
        if (!PyLong_Check(k)) {
            PyErr_Format(PyExc_TypeError, "%.200s.%s: not an int slot: %.100s",
                         Py_TYPE(self)->tp_name, method, Py_TYPE(k)->tp_name);
            return -1;
        }
        std::int64_t slot;
        if (to_int64(k, &slot) < 0) return -1;
        std::int64_t h = -1;
        if (v != Py_None) {
            h = native_base::handle_of(v, cb::Kind::Ammo);
            if (h < 0) {
                h = cb::kRefUnrepresentable;
                if (PyDict_SetItem(unnamed.get(), k, v) < 0) return -1;
            }
        }
        ids.push_back(slot);
        ids.push_back(h);
    }
    bool row;
    Row* r = wr(self, method, &row);
    if (r == nullptr) return -1;
    cb::SubsystemTorpedoSystem* t = sub::part_mut<cb::SubsystemTorpedoSystem>(*r, method);
    if (t == nullptr) return -1;
    t->_ammo_by_slot = ids;
    sub::wrote(row);
    if (sh::slot_set(self, NM("_ammo_by_slot_unnamed"),
                     PyDict_GET_SIZE(unnamed.get()) != 0 ? unnamed.get() : nullptr) < 0)
        return -1;
    Ref keep(PyDict_Copy(d));
    return keep ? sh::slot_set(self, NM("_ammo_by_slot_keep"),
                               PyDict_GET_SIZE(d) != 0 ? keep.get() : nullptr)
                : -1;
}

// `slots.get(slot)` (NEW; None for none).
PyObject* slot_lookup(PyObject* self, std::int64_t slot) {
    Ref d(slots_dict(self));
    if (!d) return nullptr;
    Ref k(PyLong_FromLongLong(slot));
    if (!k) return nullptr;
    PyObject* v = PyDict_GetItemWithError(d.get(), k.get());
    if (v == nullptr && PyErr_Occurred()) return nullptr;
    return Py_NewRef(v != nullptr ? v : Py_None);
}

std::int64_t selected(PyObject* self) {
    const Row* r = rd(self);
    return r == nullptr ? -1 : r->torpedo_system()._selected_slot;
}

int set_selected(PyObject* self, const char* method, std::int64_t v) {
    bool row;
    Row* r = wr(self, method, &row);
    if (r == nullptr) return -1;
    cb::SubsystemTorpedoSystem* t = sub::part_mut<cb::SubsystemTorpedoSystem>(*r, method);
    if (t == nullptr) return -1;
    t->_selected_slot = v;
    sub::wrote(row);
    return 0;
}

// GetCurrentAmmoSlot: the explicit selection when populated, else the
// lowest populated slot; -1 with no ammo. 0 with *out, or -1.
int current_slot(PyObject* self, std::int64_t* out) {
    const Row* r = rd(self);
    if (r == nullptr) return -1;
    const std::vector<std::int64_t>& ids = r->torpedo_system()._ammo_by_slot;
    if (ids.size() < 2) {
        *out = -1;
        return 0;
    }
    const std::int64_t sel = r->torpedo_system()._selected_slot;
    std::int64_t lo = ids[0];
    bool found = false;
    for (std::size_t i = 0; i + 1 < ids.size(); i += 2) {
        lo = std::min(lo, ids[i]);
        if (sel != -1 && ids[i] == sel) found = true;
    }
    *out = found ? sel : lo;
    return 0;
}

// IsAmmoTypeSelectable's answer: 1 / 0 / -1.
int selectable(PyObject* self, PyObject* slot_obj) {
    std::int64_t slot;
    if (to_int64(slot_obj, &slot) < 0) return -1;
    Ref ammo(slot_lookup(self, slot));
    if (!ammo) return -1;
    if (ammo.get() == Py_None) return 0;
    // getattr(ammo, "_unlimited", False): the ammo type's record (C
    // runtime phase 2 Task 11c, ammo_native.h).
    int unlimited = 0;
    if (ammo::unlimited(ammo.get(), false, &unlimited) < 0) return -1;
    if (unlimited) return 1;
    Ref n(ncall(self, "GetNumAvailableTorpsToType", {slot_obj}));
    if (!n) return -1;
    Ref z(PyLong_FromLong(0));
    return z ? PyObject_RichCompareBool(n.get(), z.get(), Py_GT) : -1;
}

// The sorted selectable slots, a list.
PyObject* selectable_slots(PyObject* self) {
    Ref d(slots_dict(self));
    if (!d) return nullptr;
    Ref keys(PyDict_Keys(d.get()));
    if (!keys || PyList_Sort(keys.get()) < 0) return nullptr;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(keys.get()); ++i) {
        PyObject* s = PyList_GET_ITEM(keys.get(), i);
        const int ok = selectable(self, s);
        if (ok < 0) return nullptr;
        if (ok && PyList_Append(out.get(), s) < 0) return nullptr;
    }
    return out.release();
}

// _announce_player_type_change(previous): ET_PLAYER_TORPEDO_TYPE_CHANGED
// for the player's ship on a real change.
int announce_type_change(PyObject* self, std::int64_t previous) {
    std::int64_t now;
    if (current_slot(self, &now) < 0) return -1;
    if (now == previous) return 0;
    Ref ship(sub::get_parent_ship(self, nullptr));
    if (!ship) return -1;
    const int p = is_player(ship.get());
    if (p <= 0) return p;
    return guarded(post("TGEvent_Create", "ET_PLAYER_TORPEDO_TYPE_CHANGED", self, ship.get()),
                   "ET_PLAYER_TORPEDO_TYPE_CHANGED broadcast");
}

// _unload_all_tubes(reload_at_once).
int unload_all(PyObject* self, bool reload_at_once) {
    Ref n(sub::get_num_child_subsystems(self, nullptr));
    if (!n) return -1;
    const long k = PyLong_AsLong(n.get());
    if (k == -1 && PyErr_Occurred()) return -1;
    for (long i = 0; i < k; ++i) {
        Ref idx(PyLong_FromLong(i));
        if (!idx) return -1;
        PyObject* a[1] = {idx.get()};
        Ref tube(sub::get_child_subsystem(self, a, 1, nullptr));
        if (!tube) return -1;
        // unload = getattr(tube, "UnloadTorpedo", None); if not callable: continue
        if (tube.get() == Py_None) continue;
        const int hu = has(tube.get(), "UnloadTorpedo");
        if (hu < 0) return -1;
        if (!hu) continue;
        if (!reload_at_once) {
            const int hr = has(tube.get(), "_restart_reloading_slots");
            if (hr < 0) return -1;
            if (hr) {
                double now;
                if (game_time(&now) < 0) return -1;
                Ref t(PyFloat_FromDouble(now));
                Ref r(t ? ncall(tube.get(), "_restart_reloading_slots", {t.get()}) : nullptr);
                if (!r) return -1;
            }
        }
        long ready = 0;
        const int hn = has(tube.get(), "GetNumReady");
        if (hn < 0) return -1;
        if (hn) {
            Ref nr(ncall0(tube.get(), "GetNumReady"));
            Ref ni(nr ? PyNumber_Long(nr.get()) : nullptr);
            if (!ni) return -1;
            ready = PyLong_AsLong(ni.get());
            if (ready == -1 && PyErr_Occurred()) return -1;
        }
        for (long j = 0; j < ready; ++j) {
            Ref r(ncall0(tube.get(), "UnloadTorpedo"));
            if (!r) return -1;
        }
        if (reload_at_once) {
            Ref mr(ncall0(tube.get(), "GetMaxReady"));
            Ref mi(mr ? PyNumber_Long(mr.get()) : nullptr);
            if (!mi) return -1;
            const long max_ready = PyLong_AsLong(mi.get());
            if (max_ready == -1 && PyErr_Occurred()) return -1;
            for (long j = 0; j < max_ready; ++j) {
                Ref r(ncall0(tube.get(), "ReloadTorpedo"));
                if (!r) return -1;
            }
        }
    }
    return 0;
}

}  // namespace

PyObject* ts_get_num_ammo_types(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    return r == nullptr ? nullptr
                        : PyLong_FromSize_t(r->torpedo_system()._ammo_by_slot.size() / 2);
}

PyObject* ts_remove_ammo_type(PyObject* self, PyObject* slot_obj) {
    std::int64_t slot;
    if (to_int64(slot_obj, &slot) < 0) return nullptr;
    Ref d(slots_dict(self));
    if (!d) return nullptr;
    Ref k(PyLong_FromLongLong(slot));
    if (!k) return nullptr;
    const int in = PyDict_Contains(d.get(), k.get());
    if (in < 0) return nullptr;
    if (!in) Py_RETURN_NONE;
    if (PyDict_DelItem(d.get(), k.get()) < 0) return nullptr;
    if (slots_write(self, "RemoveAmmoType", d.get()) < 0) return nullptr;
    if (selected(self) == slot && set_selected(self, "RemoveAmmoType", -1) < 0) return nullptr;
    Py_RETURN_NONE;
}

// LoadAmmoType(slot, count) -> the leftover.
PyObject* ts_load_ammo_type(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    if (nargs != 2 || (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0)) {
        PyErr_SetString(PyExc_TypeError, "LoadAmmoType(slot, count)");
        return nullptr;
    }
    Ref requested(PyNumber_Long(args[1]));
    if (!requested) return nullptr;
    Ref ammo(ncall(self, "GetAmmoType", {args[0]}));
    if (!ammo) return nullptr;
    if (ammo.get() == Py_None) return requested.release();
    Ref impl(mcall("engine.core.ids", "implements", {ammo.get(), NM("AddAvailable")}));
    if (!impl) return nullptr;
    const int ti = PyObject_IsTrue(impl.get());
    if (ti < 0) return nullptr;
    if (!ti) return requested.release();
    Ref before(ncall0(ammo.get(), "GetAvailable"));
    if (!before) return nullptr;
    Ref r(ncall(ammo.get(), "AddAvailable", {requested.get()}));
    if (!r) return nullptr;
    Ref after(ncall0(ammo.get(), "GetAvailable"));
    if (!after) return nullptr;
    Ref took(PyNumber_Subtract(after.get(), before.get()));
    return took ? PyNumber_Subtract(requested.get(), took.get()) : nullptr;
}

PyObject* ts_get_num_ready(PyObject* self, PyObject*) {
    Ref n(sub::get_num_child_subsystems(self, nullptr));
    if (!n) return nullptr;
    const long k = PyLong_AsLong(n.get());
    if (k == -1 && PyErr_Occurred()) return nullptr;
    long ready = 0;
    for (long i = 0; i < k; ++i) {
        Ref idx(PyLong_FromLong(i));
        if (!idx) return nullptr;
        PyObject* a[1] = {idx.get()};
        Ref tube(sub::get_child_subsystem(self, a, 1, nullptr));
        if (!tube) return nullptr;
        if (tube.get() == Py_None) continue;
        Ref nr(ncall0(tube.get(), "GetNumReady"));
        if (!nr) return nullptr;
        const int t = PyObject_IsTrue(nr.get());
        if (t < 0) return nullptr;
        if (t) ++ready;
    }
    return PyLong_FromLong(ready);
}

PyObject* ts_get_num_available(PyObject* self, PyObject* slot) {
    Ref ammo(ncall(self, "GetAmmoType", {slot}));
    if (!ammo) return nullptr;
    if (ammo.get() == Py_None) return PyLong_FromLong(0);
    const int h = has(ammo.get(), "GetAvailable");
    if (h < 0) return nullptr;
    if (!h) return PyLong_FromLong(0);
    return ncall0(ammo.get(), "GetAvailable");
}

PyObject* ts_fill_ammo_type(PyObject* self, PyObject* slot) {
    Ref ammo(ncall(self, "GetAmmoType", {slot}));
    if (!ammo) return nullptr;
    if (ammo.get() == Py_None) Py_RETURN_NONE;
    const int h = has(ammo.get(), "SetAvailable");
    if (h < 0) return nullptr;
    if (!h) Py_RETURN_NONE;
    Ref mx(ncall0(ammo.get(), "GetMaxTorpedoes"));
    Ref r(mx ? ncall(ammo.get(), "SetAvailable", {mx.get()}) : nullptr);
    return r ? none() : nullptr;
}

PyObject* ts_is_ammo_type_selectable(PyObject* self, PyObject* slot) {
    const int ok = selectable(self, slot);
    return ok < 0 ? nullptr : PyBool_FromLong(ok);
}

PyObject* ts_get_selectable_ammo_slots(PyObject* self, PyObject*) {
    return selectable_slots(self);
}

PyObject* ts_get_current_ammo_slot(PyObject* self, PyObject*) {
    std::int64_t s;
    return current_slot(self, &s) < 0 ? nullptr : PyLong_FromLongLong(s);
}

PyObject* ts_add_ammo_type(PyObject* self, PyObject* ammo) {
    Ref d(slots_dict(self));
    if (!d) return nullptr;
    Ref k(PyLong_FromSsize_t(PyDict_GET_SIZE(d.get())));
    if (!k || PyDict_SetItem(d.get(), k.get(), ammo) < 0) return nullptr;
    if (slots_write(self, "AddAmmoType", d.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// SetAmmoType(ammo_index, delayed_reload=1).
PyObject* ts_set_ammo_type(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    PyObject* index = nullptr;
    PyObject* delayed = nullptr;
    if (nargs >= 1) index = args[0];
    if (nargs >= 2) delayed = args[1];
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* key = PyTuple_GET_ITEM(kwnames, i);
        if (PyUnicode_CompareWithASCIIString(key, "ammo_index") == 0) index = args[nargs + i];
        else if (PyUnicode_CompareWithASCIIString(key, "delayed_reload") == 0)
            delayed = args[nargs + i];
        else {
            PyErr_Format(PyExc_TypeError, "SetAmmoType() got an unexpected keyword argument '%U'",
                         key);
            return nullptr;
        }
    }
    if (index == nullptr || nargs > 2) {
        PyErr_SetString(PyExc_TypeError, "SetAmmoType(ammo_index, delayed_reload=1)");
        return nullptr;
    }
    Ref i(PyNumber_Long(index));
    if (!i) return nullptr;
    Ref r(ncall(self, "SetCurrentAmmoSlot", {i.get()}));
    if (!r) return nullptr;
    int d = 1;
    if (delayed != nullptr && (d = PyObject_IsTrue(delayed)) < 0) return nullptr;
    if (unload_all(self, !d) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ts_unload_all_tubes(PyObject* self, PyObject* reload_at_once) {
    const int t = PyObject_IsTrue(reload_at_once);
    if (t < 0 || unload_all(self, t != 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ts_get_ammo_type(PyObject* self, PyObject* slot_obj) {
    std::int64_t slot;
    if (to_int64(slot_obj, &slot) < 0) return nullptr;
    return slot_lookup(self, slot);
}

PyObject* ts_get_current_ammo_type(PyObject* self, PyObject*) {
    std::int64_t s;
    if (current_slot(self, &s) < 0) return nullptr;
    return slot_lookup(self, s);
}

PyObject* ts_set_current_ammo_slot(PyObject* self, PyObject* slot_obj) {
    std::int64_t slot;
    if (to_int64(slot_obj, &slot) < 0) return nullptr;
    Ref d(slots_dict(self));
    Ref k(d ? PyLong_FromLongLong(slot) : nullptr);
    if (!k) return nullptr;
    const int in = PyDict_Contains(d.get(), k.get());
    if (in < 0) return nullptr;
    if (!in) Py_RETURN_NONE;
    std::int64_t previous;
    if (current_slot(self, &previous) < 0) return nullptr;
    if (set_selected(self, "SetCurrentAmmoSlot", slot) < 0) return nullptr;
    if (announce_type_change(self, previous) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ts_cycle_ammo_type(PyObject* self, PyObject*) {
    Ref slots(selectable_slots(self));
    if (!slots) return nullptr;
    const Py_ssize_t n = PyList_GET_SIZE(slots.get());
    if (n <= 1) Py_RETURN_NONE;
    std::int64_t current;
    if (current_slot(self, &current) < 0) return nullptr;
    Py_ssize_t idx = 0;
    for (Py_ssize_t i = 0; i < n; ++i) {
        const long long v = PyLong_AsLongLong(PyList_GET_ITEM(slots.get(), i));
        if (v == -1 && PyErr_Occurred()) return nullptr;
        if (v == current) {
            idx = i;
            break;
        }
    }
    const long long next = PyLong_AsLongLong(PyList_GET_ITEM(slots.get(), (idx + 1) % n));
    if (next == -1 && PyErr_Occurred()) return nullptr;
    if (set_selected(self, "CycleAmmoType", next) < 0) return nullptr;
    if (announce_type_change(self, current) < 0) return nullptr;
    if (unload_all(self, false) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ts_set_skew_fire(PyObject* self, PyObject* flag) {
    Ref n(sub::get_num_child_subsystems(self, nullptr));
    if (!n) return nullptr;
    const long k = PyLong_AsLong(n.get());
    if (k == -1 && PyErr_Occurred()) return nullptr;
    for (long i = 0; i < k; ++i) {
        Ref idx(PyLong_FromLong(i));
        if (!idx) return nullptr;
        PyObject* a[1] = {idx.get()};
        Ref w(sub::get_child_subsystem(self, a, 1, nullptr));
        if (!w) return nullptr;
        if (w.get() == Py_None) continue;
        const int h = has(w.get(), "SetSkewFire");
        if (h < 0) return nullptr;
        if (!h) continue;
        Ref r(ncall(w.get(), "SetSkewFire", {flag}));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* ts_set_firing_chain_mode(PyObject* self, PyObject* n) {
    Ref r(ws_set_firing_chain_mode(self, n));
    if (!r) return nullptr;
    Ref groups(ws_active_chain_groups(self, nullptr));
    if (!groups) return nullptr;
    bool single = PyList_GET_SIZE(groups.get()) == 1;
    if (single) {
        Ref z(PyLong_FromLong(0));
        const int eq = z ? PyObject_RichCompareBool(PyList_GET_ITEM(groups.get(), 0), z.get(), Py_EQ)
                         : -1;
        if (eq < 0) return nullptr;
        single = eq == 1;
    }
    Ref flag(PyLong_FromLong(single ? 0 : 1));
    Ref s(flag ? ncall(self, "SetSkewFire", {flag.get()}) : nullptr);
    return s ? none() : nullptr;
}

// _post_cant_fire: ET_CANT_FIRE, posted at once (unguarded, as the deleted
// body: its consumers have never run).
PyObject* ts_post_cant_fire(PyObject* self, PyObject*) {
    Ref what(PyUnicode_FromString("ET_CANT_FIRE"));
    Ref c(what ? mcall("engine.appc.effect_queue", "check_acting_directly", {what.get()}) : nullptr);
    if (!c) return nullptr;
    Ref ship(sub::get_parent_ship(self, nullptr));
    if (!ship) return nullptr;
    if (post("TGEvent_Create", "ET_CANT_FIRE", self, ship.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ═══ PhaserSystem ══════════════════════════════════════════════════════════

PyObject* ps_set_power_level(PyObject* self, PyObject* v) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetPowerLevel") < 0) return nullptr;
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "SetPowerLevel", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemPhaserSystem* p = sub::part_mut<cb::SubsystemPhaserSystem>(*r, "SetPowerLevel");
    if (p == nullptr) return nullptr;
    p->_power_level = std::max<std::int64_t>(0, std::min<std::int64_t>(2, x));
    sub::wrote(row);
    Py_RETURN_NONE;
}

// `_aimed_weapon`: a plain value in the instance dict (0 unset).
PyObject* ps_get_aimed_weapon(PyObject* self, PyObject*) {
    PyObject* v = sh::slot_get(self, NM("_aimed_weapon"));
    if (v != nullptr) return Py_NewRef(v);
    return PyErr_Occurred() ? nullptr : PyLong_FromLong(0);
}
PyObject* ps_set_aimed_weapon(PyObject* self, PyObject* v) {
    if (sh::main_only(self, "SetAimedWeapon") < 0) return nullptr;
    Ref i(PyNumber_Long(v));
    if (!i || sh::slot_set(self, NM("_aimed_weapon"), i.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

namespace {
int two(const char* what, Py_ssize_t nargs, PyObject* kwnames) {
    if (nargs == 2 && (kwnames == nullptr || PyTuple_GET_SIZE(kwnames) == 0)) return 0;
    PyErr_Format(PyExc_TypeError, "%s(ship, target)", what);
    return -1;
}
}  // namespace

// PhaserSystem._can_engage(ship, target): the global phaser range.
PyObject* ps_can_engage(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (two("_can_engage", nargs, kwnames) < 0) return nullptr;
    Ref range(mattr(WS, "PHASER_MAX_RANGE_GU"));
    double r;
    if (!range || to_double(range.get(), &r) < 0) return nullptr;
    const int in = geom::within_range_gu(args[0], args[1], r);
    return in < 0 ? nullptr : PyBool_FromLong(in);
}

// _HeldFireWeaponSystem._can_engage: no gate.
PyObject* held_can_engage(PyObject*, PyObject* const*, Py_ssize_t nargs, PyObject* kwnames) {
    if (two("_can_engage", nargs, kwnames) < 0) return nullptr;
    Py_RETURN_TRUE;
}

// ═══ TractorBeamSystem ═════════════════════════════════════════════════════

PyObject* tbs_any_child_firing(PyObject* self, PyObject*) {
    const int f = any_child_firing(self, false);
    return f < 0 ? nullptr : PyBool_FromLong(f);
}

PyObject* tbs_wants_power(PyObject* self, PyObject*) {
    Ref on(ncall0(self, "IsOn"));
    if (!on) return nullptr;
    const int t = PyObject_IsTrue(on.get());
    if (t < 0) return nullptr;
    if (!t) Py_RETURN_FALSE;
    const int f = any_child_firing(self, false);
    return f < 0 ? nullptr : PyBool_FromLong(f);
}

PyObject* tbs_set_mode(PyObject* self, PyObject* mode) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetMode") < 0) return nullptr;
    std::int64_t m;
    if (to_int64(mode, &m) < 0) return nullptr;
    bool row;
    Row* r = wr(self, "SetMode", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemTractorSystem* t = sub::part_mut<cb::SubsystemTractorSystem>(*r, "SetMode");
    if (t == nullptr) return nullptr;
    // A mode switch drops the captured engagement geometry.
    if (m != t->_mode) {
        t->engage_kind = 0;
        t->engage_point = {0, 0, 0};
    }
    t->_mode = m;
    sub::wrote(row);
    Py_RETURN_NONE;
}

PyObject* tbs_is_engaged(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    return r == nullptr ? nullptr : PyLong_FromLong(r->wsys()._fire_held != 0 ? 1 : 0);
}

PyObject* tbs_is_firing(PyObject* self, PyObject*) {
    const int f = any_child_firing(self, false);
    return f < 0 ? nullptr : PyLong_FromLong(f ? 1 : 0);
}

namespace {
// The firing-edge sync (gaps #8/#9): TRACTOR_STARTED / _STOPPED queued on a
// crossing; a parentless system keeps its latch (the next sync sees it).
// The C twin of K1's tractor_sync (k1_fire_control.cc): change both.
int tractor_sync(PyObject* self) {
    const int f = any_child_firing(self, false);
    if (f < 0) return -1;
    const Row* r = rd(self);
    if (r == nullptr) return -1;
    if ((f != 0) == (r->tractor_system()._was_firing != 0)) return 0;
    Ref ship(sub::get_parent_ship(self, nullptr));
    if (!ship) return -1;
    if (ship.get() == Py_None) return 0;
    bool row;
    Row* w = wr(self, "_sync_firing_event", &row);
    if (w == nullptr) return -1;
    cb::SubsystemTractorSystem* t = sub::part_mut<cb::SubsystemTractorSystem>(*w, "StopFiring");
    if (t == nullptr) return -1;
    t->_was_firing = f != 0 ? 1 : 0;
    sub::wrote(row);
    void* ptrs[2] = {Py_NewRef(self), Py_NewRef(ship.get())};
    effect_queue().append_objects(f != 0 ? EffectKind::TRACTOR_STARTED : EffectKind::TRACTOR_STOPPED,
                                  std::span<void* const>(ptrs, 2));
    return 0;
}
}  // namespace

PyObject* tbs_stop_firing(PyObject* self, PyObject* const*, Py_ssize_t, PyObject*) {
    {
        bool row;
        Row* r = wr(self, "StopFiring", &row);
        if (r == nullptr) return nullptr;
        cb::SubsystemTractorSystem* t = sub::part_mut<cb::SubsystemTractorSystem>(*r, "StopFiring");
        if (t == nullptr) return nullptr;
        t->engage_kind = 0;
        t->engage_point = {0, 0, 0};
        sub::wrote(row);
    }
    if (ws_stop_body(self) < 0 || tractor_sync(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ═══ TorpedoTube ═══════════════════════════════════════════════════════════

namespace {
constexpr double kLoaded = -1.0;  // _SLOT_LOADED

cb::SubsystemTube* tube_w(PyObject* self, const char* method, bool* row) {
    Row* r = wr(self, method, row);
    return r == nullptr ? nullptr : sub::part_mut<cb::SubsystemTube>(*r, method);
}

// _resize_slots(n): both lists rebuilt to n, all loaded.
int resize(PyObject* self, std::int64_t n) {
    bool row;
    cb::SubsystemTube* t = tube_w(self, "_resize_slots", &row);
    if (t == nullptr) return -1;
    n = std::max<std::int64_t>(0, n);
    t->_reload_timers.assign(static_cast<std::size_t>(n), kLoaded);
    t->_reload_advanced_at.assign(static_cast<std::size_t>(n), 0.0);
    sub::wrote(row);
    return 0;
}

// _ensure_slots: resized when either list disagrees with MaxReady.
int ensure(PyObject* self) {
    const Row* r = rd(self);
    if (r == nullptr) return -1;
    const cb::SubsystemTube& t = r->tube();
    const auto mr = static_cast<std::size_t>(std::max<std::int64_t>(0, t._max_ready));
    if (t._reload_timers.size() != static_cast<std::size_t>(t._max_ready) ||
        t._reload_advanced_at.size() != static_cast<std::size_t>(t._max_ready) || t._max_ready < 0)
        return resize(self, static_cast<std::int64_t>(mr));
    return 0;
}

int set_slot(PyObject* self, std::size_t i, double timer, const double* advanced_at) {
    bool row;
    cb::SubsystemTube* t = tube_w(self, "_set_slot", &row);
    if (t == nullptr) return -1;
    if (i >= t->_reload_timers.size() ||
        (advanced_at != nullptr && i >= t->_reload_advanced_at.size())) {
        PyErr_SetString(PyExc_IndexError, "list assignment index out of range");
        return -1;
    }
    t->_reload_timers[i] = timer;
    if (advanced_at != nullptr) t->_reload_advanced_at[i] = *advanced_at;
    sub::wrote(row);
    return 0;
}

// _start_slot_cooldown(now).
int start_cooldown(PyObject* self, double now) {
    if (ensure(self) < 0) return -1;
    const Row* r = rd(self);
    if (r == nullptr) return -1;
    const std::vector<double> timers = r->tube()._reload_timers;
    for (std::size_t i = 0; i < timers.size(); ++i)
        if (timers[i] == kLoaded) return set_slot(self, i, 0.0, &now);
    return 0;
}

// _sync_slots_to_num_ready.
int sync_slots(PyObject* self) {
    if (ensure(self) < 0) return -1;
    const Row* r = rd(self);
    if (r == nullptr) return -1;
    const std::vector<double> timers = r->tube()._reload_timers;
    const std::int64_t target =
        std::max<std::int64_t>(0, std::min<std::int64_t>(r->tube()._num_ready,
                                                         static_cast<std::int64_t>(timers.size())));
    std::vector<std::size_t> loaded, cooling;
    for (std::size_t i = 0; i < timers.size(); ++i)
        (timers[i] == kLoaded ? loaded : cooling).push_back(i);
    if (static_cast<std::int64_t>(loaded.size()) > target) {
        double now;
        if (game_time(&now) < 0) return -1;
        for (std::size_t j = static_cast<std::size_t>(target); j < loaded.size(); ++j)
            if (set_slot(self, loaded[j], 0.0, &now) < 0) return -1;
    } else if (static_cast<std::int64_t>(loaded.size()) < target) {
        // Most progressed first; sorted() is stable, reverse=True keeps the
        // original order among equal timers.
        std::stable_sort(cooling.begin(), cooling.end(),
                         [&](std::size_t a, std::size_t b) { return timers[a] > timers[b]; });
        const std::size_t need = static_cast<std::size_t>(target) - loaded.size();
        for (std::size_t j = 0; j < need && j < cooling.size(); ++j)
            if (set_slot(self, cooling[j], kLoaded, nullptr) < 0) return -1;
    }
    return 0;
}

// _clamp_num_ready(v).
int clamp_num_ready(PyObject* self, PyObject* v) {
    std::int64_t x;
    if (to_int64(v, &x) < 0) return -1;
    bool row;
    cb::SubsystemTube* t = tube_w(self, "SetNumReady", &row);
    if (t == nullptr) return -1;
    t->_num_ready = std::max<std::int64_t>(0, std::min(x, t->_max_ready));
    sub::wrote(row);
    return sync_slots(self);
}

// _reload_denied_by_ammo: 1 / 0 / -1.
int reload_denied(PyObject* self) {
    Ref parent(sub::get_parent_subsystem(self, nullptr));
    if (!parent) return -1;
    if (parent.get() == Py_None) return 0;
    Ref ammo(ncall0(parent.get(), "GetCurrentAmmoType"));
    if (!ammo) return -1;
    if (ammo.get() == Py_None) return 0;
    int unlimited = 0;  // getattr(ammo, "_unlimited", True): its record's
    if (ammo::unlimited(ammo.get(), true, &unlimited) < 0) return -1;
    if (unlimited) return 0;
    Ref avail(ncall0(ammo.get(), "GetAvailable"));
    if (!avail) return -1;
    // _rounds_loaded_systemwide: every tube child's GetNumReady.
    Ref kids(sh::children_tuple(parent.get()));
    if (!kids) return -1;
    Ref cls(mattr(WS, "TorpedoTube"));
    if (!cls) return -1;
    Ref total(PyLong_FromLong(0));
    if (!total) return -1;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(kids.get()); ++i) {
        PyObject* c = PyTuple_GET_ITEM(kids.get(), i);
        const int is = PyObject_IsInstance(c, cls.get());
        if (is < 0) return -1;
        if (!is) continue;
        Ref nr(ncall0(c, "GetNumReady"));
        if (!nr) return -1;
        total.reset(PyNumber_Add(total.get(), nr.get()));
        if (!total) return -1;
    }
    return PyObject_RichCompareBool(avail.get(), total.get(), Py_LE);
}

// ET_TORPEDO_FIRED, no source, the tube as destination (the unload's).
int broadcast_unload(PyObject* self) {
    return guarded(post("TGEvent_Create", "ET_TORPEDO_FIRED", nullptr, self),
                   "ET_TORPEDO_FIRED (unload) broadcast");
}
}  // namespace

PyObject* tt_resize_slots(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (nargs > 1 || (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0)) {
        PyErr_SetString(PyExc_TypeError, "_resize_slots(n=None)");
        return nullptr;
    }
    std::int64_t n;
    if (nargs == 0 || args[0] == Py_None) {
        const Row* r = rd(self);
        if (r == nullptr) return nullptr;
        n = r->tube()._max_ready;
    } else if (to_int64(args[0], &n) < 0) {
        return nullptr;
    }
    return resize(self, n) < 0 ? nullptr : none();
}

PyObject* tt_set_slot(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (nargs < 2 || nargs > 3 || (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0)) {
        PyErr_SetString(PyExc_TypeError, "_set_slot(i, timer, advanced_at=None)");
        return nullptr;
    }
    std::int64_t i;
    double timer, adv = 0.0;
    if (to_int64(args[0], &i) < 0 || to_double(args[1], &timer) < 0) return nullptr;
    const bool has_adv = nargs == 3 && args[2] != Py_None;
    if (has_adv && to_double(args[2], &adv) < 0) return nullptr;
    if (i < 0) {
        PyErr_SetString(PyExc_IndexError, "list assignment index out of range");
        return nullptr;
    }
    return set_slot(self, static_cast<std::size_t>(i), timer, has_adv ? &adv : nullptr) < 0
               ? nullptr
               : none();
}

// TorpedoTube._reload_slot_progress(): the reload slots' banked seconds,
// in slot order (a loaded slot reads _SLOT_LOADED): the tube record's
// `_reload_timers`, for the engine's readers that showed it by attribute
// (the dev AI inspector's tube readout).
PyObject* tt_reload_slot_progress(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const std::vector<double>& t = r->tube()._reload_timers;
    Ref out(PyTuple_New(static_cast<Py_ssize_t>(t.size())));
    if (!out) return nullptr;
    for (std::size_t i = 0; i < t.size(); ++i) {
        PyObject* v = PyFloat_FromDouble(t[i]);
        if (v == nullptr) return nullptr;
        PyTuple_SET_ITEM(out.get(), static_cast<Py_ssize_t>(i), v);
    }
    return out.release();
}

PyObject* tt_restart_reloading_slots(PyObject* self, PyObject* now_obj) {
    double now;
    if (to_double(now_obj, &now) < 0 || ensure(self) < 0) return nullptr;
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const std::vector<double> timers = r->tube()._reload_timers;
    for (std::size_t i = 0; i < timers.size(); ++i)
        if (timers[i] != kLoaded && set_slot(self, i, 0.0, &now) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* tt_set_num_ready(PyObject* self, PyObject* v) {
    return clamp_num_ready(self, v) < 0 ? nullptr : none();
}

PyObject* tt_inc_num_ready(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    Ref v(PyLong_FromLongLong(r->tube()._num_ready + 1));
    return v && clamp_num_ready(self, v.get()) == 0 ? none() : nullptr;
}

PyObject* tt_dec_num_ready(PyObject* self, PyObject*) {
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    Ref v(PyLong_FromLongLong(r->tube()._num_ready - 1));
    return v && clamp_num_ready(self, v.get()) == 0 ? none() : nullptr;
}

PyObject* tt_set_last_fire_time(PyObject* self, PyObject* v) {
    double x;
    if (to_double(v, &x) < 0) return nullptr;
    bool row;
    cb::SubsystemTube* t = tube_w(self, "SetLastFireTime", &row);
    if (t == nullptr) return nullptr;
    t->_last_fire_time = x;
    sub::wrote(row);
    Py_RETURN_NONE;
}

// ReloadTorpedo: one round into the longest-cooling slot, then
// ET_TORPEDO_RELOAD (TORPEDO_RELOAD queued while deferring).
PyObject* tt_reload_torpedo(PyObject* self, PyObject*) {
    if (ensure(self) < 0) return nullptr;
    {
        const Row* r = rd(self);
        if (r == nullptr) return nullptr;
        if (r->tube()._num_ready >= r->tube()._max_ready) Py_RETURN_NONE;
    }
    const int denied = reload_denied(self);
    if (denied < 0) return nullptr;
    if (denied) Py_RETURN_NONE;
    const Row* r = rd(self);
    if (r == nullptr) return nullptr;
    const std::vector<double> timers = r->tube()._reload_timers;
    std::int64_t oldest_i = -1;
    double oldest_t = 0.0;
    for (std::size_t i = 0; i < timers.size(); ++i) {
        if (timers[i] == kLoaded) continue;
        if (oldest_i < 0 || timers[i] > oldest_t) {
            oldest_i = static_cast<std::int64_t>(i);
            oldest_t = timers[i];
        }
    }
    if (oldest_i < 0) Py_RETURN_NONE;
    if (set_slot(self, static_cast<std::size_t>(oldest_i), kLoaded, nullptr) < 0) return nullptr;
    bool row;
    cb::SubsystemTube* t = tube_w(self, "ReloadTorpedo", &row);
    if (t == nullptr) return nullptr;
    t->_num_ready += 1;
    sub::wrote(row);
    if (effect(EffectKind::TORPEDO_RELOAD, {self}) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* tt_unload_torpedo(PyObject* self, PyObject*) {
    {
        bool row;
        cb::SubsystemTube* t = tube_w(self, "UnloadTorpedo", &row);
        if (t == nullptr) return nullptr;
        if (t->_num_ready <= 0) Py_RETURN_NONE;
        t->_num_ready -= 1;
        sub::wrote(row);
    }
    double now;
    if (game_time(&now) < 0 || start_cooldown(self, now) < 0) return nullptr;
    if (broadcast_unload(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* tt_set_skew_fire(PyObject* self, PyObject* flag) {
    // THE MAIN-THREAD RULE first, before the value is converted (AB-2;
    // checkpoint A sweep A9a item 5).
    if (sh::main_only(self, "SetSkewFire") < 0) return nullptr;
    std::int64_t t;
    if (sub::to_truth(flag, &t) < 0) return nullptr;
    bool row;
    cb::SubsystemTube* tb = tube_w(self, "SetSkewFire", &row);
    if (tb == nullptr) return nullptr;
    tb->_skew_fire = t;
    sub::wrote(row);
    Py_RETURN_NONE;
}

// ═══ The deliveries ════════════════════════════════════════════════════════

namespace {

PyObject* op(PyObject* ops, Py_ssize_t i) { return PyTuple_GET_ITEM(ops, i); }

int need(PyObject* ops, Py_ssize_t n, const char* kind) {
    if (PyTuple_GET_SIZE(ops) == n) return 0;
    PyErr_Format(PyExc_TypeError, "%s delivery takes %zd operands (%zd given)", kind, n,
                 PyTuple_GET_SIZE(ops));
    return -1;
}

// The engine's deleted Python `_post_weapon_fired(weapon, target)` (its
// frozen copy: tests/helpers/weapon_fired.py).
int post_weapon_fired(PyObject* weapon, PyObject* target) {
    if (effect_drain::deferring()) {
        void* ptrs[2] = {Py_NewRef(weapon), Py_NewRef(target)};
        effect_queue().append_objects(EffectKind::WEAPON_FIRED, std::span<void* const>(ptrs, 2));
        return 0;
    }
    Ref ship(sub::climb_to_ship(weapon, nullptr));
    int rc = ship ? 0 : -1;
    if (rc == 0) rc = post("TGObjPtrEvent_Create", "ET_WEAPON_FIRED", weapon, ship.get(), target);
    return guarded(rc, "ET_WEAPON_FIRED broadcast");
}

// `queued(kind, obj)`: appended while deferring (1), else 0.
int queued(EffectKind k, std::initializer_list<PyObject*> objs) {
    if (!effect_drain::deferring()) return 0;
    void* ptrs[EffectEntry::kMaxOperands];
    std::size_t n = 0;
    for (PyObject* o : objs) ptrs[n++] = Py_NewRef(o);
    effect_queue().append_objects(k, std::span<void* const>(ptrs, n));
    return 1;
}

int torpedo_fired(PyObject* tube, PyObject* torp) {
    if (torp == Py_None) return 0;
    if (queued(EffectKind::TORPEDO_FIRED, {tube, torp})) return 0;
    return guarded(post("TGEvent_Create", "ET_TORPEDO_FIRED", torp, tube),
                   "ET_TORPEDO_FIRED broadcast");
}

int b_weapon_fired(PyObject* ops) {
    if (need(ops, 2, "WEAPON_FIRED") < 0) return -1;
    return post_weapon_fired(op(ops, 0), op(ops, 1));
}

int b_weapon_fire_failed(PyObject* ops) {
    if (need(ops, 1, "WEAPON_FIRE_FAILED") < 0) return -1;
    PyObject* tube = op(ops, 0);
    if (queued(EffectKind::WEAPON_FIRE_FAILED, {tube})) return 0;
    return guarded(post("TGEvent_Create", "ET_WEAPON_FIRE_FAILED", nullptr, tube),
                   "ET_WEAPON_FIRE_FAILED broadcast");
}

int b_torpedo_fired(PyObject* ops) {
    if (need(ops, 2, "TORPEDO_FIRED") < 0) return -1;
    return torpedo_fired(op(ops, 0), op(ops, 1));
}

int b_ammo_consumed(PyObject* ops) {
    if (need(ops, 1, "AMMO_CONSUMED") < 0) return -1;
    PyObject* tube = op(ops, 0);
    if (queued(EffectKind::AMMO_CONSUMED, {tube})) return 0;
    Ref ship(sub::climb_to_ship(tube, nullptr));
    if (!ship) return -1;
    const int p = is_player(ship.get());
    if (p <= 0) return p;
    return guarded(post("TGEvent_Create", "ET_TORPEDO_AMMO_CONSUMED", tube, ship.get()),
                   "ET_TORPEDO_AMMO_CONSUMED broadcast");
}

int b_torpedo_reload(PyObject* ops) {
    if (need(ops, 1, "TORPEDO_RELOAD") < 0) return -1;
    PyObject* tube = op(ops, 0);
    if (queued(EffectKind::TORPEDO_RELOAD, {tube})) return 0;
    return guarded(post("TGEvent_Create", "ET_TORPEDO_RELOAD", nullptr, tube),
                   "ET_TORPEDO_RELOAD broadcast");
}

// WATCH(watcher | weapon, old, new): a kernel's names the weapon, whose
// watcher is read NOW; the checks crossed fire (the watcher's C walk,
// watcher_native.h fire_crossed: the SDK's range handlers).
int b_watch(PyObject* ops) {
    if (need(ops, 3, "WATCH") < 0) return -1;
    PyObject* w0 = op(ops, 0);
    // A kernel's names the cannon: its watcher is the slot, read NOW.
    PyObject* slot = watcher::is_watcher(w0) ? w0 : sh::slot_get(w0, NM("_charge_watcher"));
    if (slot == nullptr) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_AttributeError, "_charge_watcher");
        return -1;
    }
    Ref held(Py_NewRef(slot));
    return watcher::deliver_crossed(held.get(), op(ops, 1), op(ops, 2), "WATCH");
}

// LOOP_STOP(bank): stop and drop the looped fire sound (`_loop_handle`).
int b_loop_stop(PyObject* ops) {
    if (need(ops, 1, "LOOP_STOP") < 0) return -1;
    PyObject* bank = op(ops, 0);
    PyObject* h = sh::slot_get(bank, NM("_loop_handle"));
    if (h == nullptr) return PyErr_Occurred() ? -1 : 0;
    if (h == Py_None) return 0;
    Ref handle_ref(Py_NewRef(h));
    Ref r(PyObject_CallMethod(handle_ref.get(), "Stop", nullptr));
    if (!r) return -1;
    return sh::slot_set(bank, NM("_loop_handle"), Py_None);
}

// The firing ship's scene node: parent system -> its ship -> GetNode().
PyObject* firing_ship_node(PyObject* bank) {
    Ref parent(sub::get_parent_subsystem(bank, nullptr));
    if (!parent) return nullptr;
    if (parent.get() == Py_None) Py_RETURN_NONE;
    const int hp = has(parent.get(), "GetParentShip");
    if (hp < 0) return nullptr;
    if (!hp) Py_RETURN_NONE;
    Ref ship(ncall0(parent.get(), "GetParentShip"));
    if (!ship) return nullptr;
    if (ship.get() == Py_None) Py_RETURN_NONE;
    // getattr(ship, "GetNode", None): the ship's C GetNode (checkpoint A
    // sweep A8c-4), the attribute only for an object no App class declares
    // it on (has / ncall: resolve_fixed first).
    const int hn = has(ship.get(), "GetNode");
    if (hn < 0) return nullptr;
    if (!hn) Py_RETURN_NONE;
    return ncall(ship.get(), "GetNode", {});
}

// _is_local_player_ship: the bank's system's ship is the current game's
// player. 1 / 0 / -1.
int local_player(PyObject* bank) {
    Ref parent(sub::get_parent_subsystem(bank, nullptr));
    if (!parent) return -1;
    if (parent.get() == Py_None) return 0;
    const int hp = has(parent.get(), "GetParentShip");
    if (hp <= 0) return hp;
    Ref ship(ncall0(parent.get(), "GetParentShip"));
    if (!ship) return -1;
    if (ship.get() == Py_None) return 0;
    Ref app(PyImport_ImportModule("App"));
    Ref game, player;
    if (app) {
        const int hg = PyObject_HasAttrString(app.get(), "Game_GetCurrentGame");
        game.reset(hg ? PyObject_CallMethod(app.get(), "Game_GetCurrentGame", nullptr)
                      : Py_NewRef(Py_None));
        if (game && game.get() != Py_None) {
            const int gp = PyObject_HasAttrString(game.get(), "GetPlayer");
            player.reset(gp ? PyObject_CallMethod(game.get(), "GetPlayer", nullptr)
                            : Py_NewRef(Py_None));
        } else if (game) {
            player.reset(Py_NewRef(Py_None));
        }
    }
    if (!player) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        return 0;
    }
    return player.get() != Py_None && player.get() == ship.get() ? 1 : 0;
}

// The deleted `_play_fire_sfx`: the Start one-shot and the Loop, attached
// to the firing ship's node at the voice priority.
int b_fire_sound(PyObject* ops) {
    if (need(ops, 1, "FIRE_SOUND") < 0) return -1;
    PyObject* bank = op(ops, 0);
    Ref prop(ncall0(bank, "GetProperty"));
    if (!prop) return -1;
    // _resolve_fire_sound(prop)
    Ref name;
    if (prop.get() == Py_None) {
        name.reset(PyUnicode_FromString(""));
    } else {
        const int hf = has(prop.get(), "GetFireSound");
        if (hf < 0) return -1;
        if (!hf) {
            name.reset(PyUnicode_FromString(""));
        } else {
            Ref v(ncall0(prop.get(), "GetFireSound"));
            if (!v) return -1;
            const int t = PyObject_IsTrue(v.get());
            if (t < 0) return -1;
            name.reset(t ? v.release() : PyUnicode_FromString(""));
        }
    }
    if (!name) return -1;
    const int nt = PyObject_IsTrue(name.get());
    if (nt <= 0) return nt;
    Ref mgr_cls(mattr("engine.audio.tg_sound", "TGSoundManager"));
    Ref mgr(mgr_cls ? PyObject_CallMethod(mgr_cls.get(), "instance", nullptr) : nullptr);
    if (!mgr) return -1;
    Ref node(firing_ship_node(bank));
    if (!node) return -1;
    const int lp = local_player(bank);
    if (lp < 0) return -1;
    Ref priority(lp ? mattr(WS, "LOCAL_FIRE_PRIORITY")
                    : PyObject_GetAttrString(reinterpret_cast<PyObject*>(Py_TYPE(bank)),
                                             "REMOTE_FIRE_PRIORITY"));
    if (!priority) return -1;
    Ref start_name(PyUnicode_FromFormat("%U Start", name.get()));
    if (!start_name) return -1;
    Ref start(PyObject_CallMethod(mgr.get(), "GetSound", "O", start_name.get()));
    if (!start) return -1;
    if (start.get() == Py_None) {
        start.reset(PyObject_CallMethod(mgr.get(), "GetSound", "O", name.get()));
        if (!start) return -1;
    }
    Ref kw(PyDict_New());
    if (!kw || PyDict_SetItemString(kw.get(), "attach_node", node.get()) < 0) return -1;
    Ref empty(PyTuple_New(0));
    if (!empty) return -1;
    if (start.get() != Py_None) {
        Ref r(PyObject_CallMethod(start.get(), "SetPriority", "O", priority.get()));
        Ref play(r ? PyObject_GetAttrString(start.get(), "Play") : nullptr);
        Ref pr(play ? PyObject_Call(play.get(), empty.get(), kw.get()) : nullptr);
        if (!pr) return -1;
    }
    Ref loop_name(PyUnicode_FromFormat("%U Loop", name.get()));
    if (!loop_name) return -1;
    Ref loop(PyObject_CallMethod(mgr.get(), "GetSound", "O", loop_name.get()));
    if (!loop) return -1;
    if (loop.get() != Py_None) {
        Ref step(mattr(WS, "CO_FIRED_PRIORITY_STEP"));
        Ref lower(step ? PyNumber_Subtract(priority.get(), step.get()) : nullptr);
        if (!lower) return -1;
        Ref r(PyObject_CallMethod(loop.get(), "SetLooping", "O", Py_True));
        if (r) r.reset(PyObject_CallMethod(loop.get(), "SetPriority", "O", lower.get()));
        Ref play(r ? PyObject_GetAttrString(loop.get(), "Play") : nullptr);
        Ref handle(play ? PyObject_Call(play.get(), empty.get(), kw.get()) : nullptr);
        if (!handle || sh::slot_set(bank, NM("_loop_handle"), handle.get()) < 0) return -1;
    }
    if (start.get() == Py_None && loop.get() == Py_None) {
        Ref lower(PyObject_CallMethod(name.get(), "lower", nullptr));
        if (!lower) return -1;
        const int is_null = PyUnicode_CompareWithASCIIString(lower.get(), "(null)") == 0;
        if (!is_null) {
            Ref key(Py_BuildValue("(sO)", "fire sound", name.get()));
            Ref msg(key ? PyUnicode_FromFormat(
                              "fire sound %R not registered -- those weapons fire silently",
                              name.get())
                        : nullptr);
            Ref r(msg ? mcall(WS, "_announce_once", {key.get(), msg.get()}) : nullptr);
            if (!r) return -1;
        }
    }
    return 0;
}

// ── SPAWN: the launch (effect_queue._spawn; spec 2026-11-02-combat-launch-
// deferral §4.1) ────────────────────────────────────────────────────────────
// (launcher, kind, ship, set, module, target, px, py, pz, has_velocity, vx,
// vy, vz, has_offset, ox, oy, oz, drf, damage_scale, fired_at). The torpedo
// is held by `torp` across every callout below: a set-entry handler that
// deletes it (ET_TORPEDO_ENTERED_SET) leaves the body a live reference to a
// dead torpedo, never freed memory (Review Focus 4).

constexpr long kSpawnPulse = 1;

// THE REGISTER OBSERVER (TEST-ONLY; checkpoint A sweep A8a, Ruling CPA-8):
// null in production. SPAWN's registration asks it first: set, the
// registration is observer((torpedo, kset), body) INSTEAD, body being the
// binding (_dauntless_host.torpedo_register, read from the module when the
// observer is set), so body(*args) registers. tests/helpers/register_spy.py.
PyObject* g_module = nullptr;  // the module, held from install
PyObject* g_register_observer = nullptr;
PyObject* g_register_body = nullptr;

// spawn_set_register_observer(fn=None): None, or no argument: off. A
// non-callable is refused here (set, it would raise only inside a launch).
PyObject* py_set_register_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                   PyObject* kw) {
    const Py_ssize_t nkw = kw != nullptr ? PyTuple_GET_SIZE(kw) : 0;
    if (nargs + nkw > 1) {
        PyErr_SetString(PyExc_TypeError,
                        "spawn_set_register_observer() takes at most 1 argument (fn)");
        return nullptr;
    }
    if (nkw == 1) {
        const char* key = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kw, 0));
        if (key == nullptr) return nullptr;
        if (std::strcmp(key, "fn") != 0) {
            PyErr_Format(PyExc_TypeError,
                         "spawn_set_register_observer() got an unexpected argument '%s'", key);
            return nullptr;
        }
    }
    PyObject* fn = nargs + nkw == 1 ? args[0] : Py_None;
    if (fn != Py_None && !PyCallable_Check(fn)) {
        PyErr_Format(PyExc_TypeError, "spawn_set_register_observer: %.200s is not callable",
                     Py_TYPE(fn)->tp_name);
        return nullptr;
    }
    PyObject* body = nullptr;
    if (fn != Py_None) {
        if (g_module == nullptr) {
            PyErr_SetString(PyExc_RuntimeError, "spawn_set_register_observer: not installed");
            return nullptr;
        }
        body = PyObject_GetAttrString(g_module, "torpedo_register");
        if (body == nullptr) return nullptr;
    }
    PyObject* old_fn = g_register_observer;
    PyObject* old_body = g_register_body;
    g_register_observer = fn == Py_None ? nullptr : Py_NewRef(fn);
    g_register_body = body;
    Py_XDECREF(old_fn);
    Py_XDECREF(old_body);
    Py_RETURN_NONE;
}

// projectiles.register(torp, kset): the C registration and set join
// (torpedoes_native.h register_torpedo), called directly (Ruling OVR-1
// option A; checkpoint A sweep A8a): a patch of projectiles.register is
// seen by Python callers only. The register observer stands in first. A
// C++ exception inside the body is the binding's error (OD-9,
// cxx_errors::call_direct). 0, or -1 with the error.
int register_launched(PyObject* torp, PyObject* kset) {
    if (g_register_observer != nullptr) {
        Ref fn(Py_NewRef(g_register_observer));  // held across the call
        Ref body(Py_NewRef(g_register_body));
        Ref args(PyTuple_Pack(2, torp, kset));
        Ref r(args ? PyObject_CallFunctionObjArgs(fn.get(), args.get(), body.get(), nullptr)
                   : nullptr);
        return r ? 0 : -1;
    }
    return cxx_errors::call_direct([&] { return torpedoes::register_torpedo(torp, kset); });
}

int play_launch_sound(PyObject* mod, PyObject* torp) {
    const int hl = PyObject_HasAttrString(mod, "GetLaunchSound");
    if (!hl) return 0;
    Ref name(PyObject_CallMethod(mod, "GetLaunchSound", nullptr));
    if (!name) return -1;
    const int t = PyObject_IsTrue(name.get());
    if (t <= 0) return t;
    Ref mgr_cls(mattr("engine.audio.tg_sound", "TGSoundManager"));
    Ref mgr(mgr_cls ? PyObject_CallMethod(mgr_cls.get(), "instance", nullptr) : nullptr);
    Ref snd(mgr ? PyObject_CallMethod(mgr.get(), "GetSound", "O", name.get()) : nullptr);
    if (!snd) return -1;
    if (snd.get() == Py_None) return 0;
    Ref node(ncall(torp, "GetNode", {}));  // the torpedo's C GetNode (A8c-4, M4)
    if (!node) return -1;
    if (node.get() == Py_None) return 0;
    Ref r(PyObject_CallMethod(snd.get(), "AttachToNode", "O", node.get()));
    if (!r) return -1;
    r.reset(PyObject_CallMethod(snd.get(), "Play", nullptr));
    return r ? 0 : -1;
}

PyObject* point(double x, double y, double z) {
    Ref cls(mattr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    Ref a(PyFloat_FromDouble(x)), b(PyFloat_FromDouble(y)), c(PyFloat_FromDouble(z));
    if (!a || !b || !c) return nullptr;
    return call(cls.get(), {a.get(), b.get(), c.get()});
}

int fl(PyObject* o, double* out) { return to_double(o, out); }

int b_spawn(PyObject* ops) {
    if (need(ops, 20, "SPAWN") < 0) return -1;
    PyObject* launcher = op(ops, 0);
    PyObject* ship = op(ops, 2);
    PyObject* kset = op(ops, 3);
    PyObject* mod = op(ops, 4);
    PyObject* target = op(ops, 5);
    Ref kind_i(PyNumber_Long(op(ops, 1)));  // int(kind)
    if (!kind_i) return -1;
    const long kind = PyLong_AsLong(kind_i.get());
    if (kind == -1 && PyErr_Occurred()) return -1;
    double px, py, pz, vx, vy, vz, ox, oy, oz, drf, scale;
    if (fl(op(ops, 6), &px) < 0 || fl(op(ops, 7), &py) < 0 || fl(op(ops, 8), &pz) < 0 ||
        fl(op(ops, 10), &vx) < 0 || fl(op(ops, 11), &vy) < 0 || fl(op(ops, 12), &vz) < 0 ||
        fl(op(ops, 14), &ox) < 0 || fl(op(ops, 15), &oy) < 0 || fl(op(ops, 16), &oz) < 0 ||
        fl(op(ops, 17), &drf) < 0 || fl(op(ops, 18), &scale) < 0)
        return -1;
    const int has_velocity = PyObject_IsTrue(op(ops, 9));
    const int has_offset = PyObject_IsTrue(op(ops, 13));
    if (has_velocity < 0 || has_offset < 0) return -1;
    PyObject* fired_at = op(ops, 19);
    if (mod == Py_None) {
        PyErr_SetString(PyExc_RuntimeError,
                         "combat SPAWN: no module (a launch is deferred only with its module "
                         "resolved)");
        return -1;
    }
    // _new_projectile: the Torpedo, its source and position, then the SDK
    // projectile module's Create (a callout).
    Ref torp_cls(mattr("engine.appc.projectiles", "Torpedo"));
    Ref torp(torp_cls ? PyObject_CallNoArgs(torp_cls.get()) : nullptr);
    if (!torp) return -1;
    // The fire-time values are the torpedo record's (torpedoes_native.h; C
    // runtime phase 2 Task 11c), never an attribute.
    if (torpedoes::write_source(torp.get(), ship) < 0) return -1;
    {
        // SetTranslateXYZ's store write, the C writer (objects_native.h;
        // checkpoint A sweep A8c-4, M5).
        Ref r(objects::write_position(torp.get(), px, py, pz));
        if (!r) return -1;
    }
    {
        Ref create(PyObject_GetAttrString(mod, "Create"));
        Ref r(create ? PyObject_CallOneArg(create.get(), torp.get()) : nullptr);
        if (!r) return -1;
    }
    // _launch_projectile: the fire-time values, then the set join and the
    // launch sound.
    if (drf > 0.0 && torpedoes::write_damage_radius_factor(torp.get(), drf) < 0) return -1;
    if (has_velocity && torpedoes::write_velocity(torp.get(), vx, vy, vz) < 0) return -1;
    if (target != Py_None) {
        if (torpedoes::write_target(torp.get(), target) < 0) return -1;
        Ref off(has_offset ? point(ox, oy, oz) : Py_NewRef(Py_None));
        if (!off || torpedoes::write_launch_offset(torp.get(), off.get()) < 0) return -1;
    } else if (torpedoes::write_target(torp.get(), Py_None) < 0) {
        return -1;
    }
    // projectiles.register (the register observer first): the C
    // registration and set join (torpedoes_native.h).
    if (register_launched(torp.get(), kset) < 0) return -1;
    if (play_launch_sound(mod, torp.get()) < 0) return -1;
    if (kind == kSpawnPulse) {
        // The bolt's damage scaled after the set join (its handlers saw the
        // module's), then the shot's ET_WEAPON_FIRED. As the tube's
        // ET_TORPEDO_FIRED: an ENTERED_SET handler that deleted the bolt
        // left it out of flight with its record parked, and `torp` still
        // holds it, so both run on a live object (ruling T11-R1 c;
        // test_a_handler_deleting_the_pulse_bolt_mid_launch_frees_nothing_used).
        double dmg;
        if (torpedoes::read_damage(torp.get(), &dmg) < 0 ||
            torpedoes::write_damage(torp.get(), dmg * scale) < 0)
            return -1;
        // The shot's ET_WEAPON_FIRED: WEAPON_FIRED's producer acting now
        // (queued while deferring), as the deleted spawn_launch called it.
        Ref wops(PyTuple_Pack(2, launcher, fired_at));
        return wops ? effect_drain::deliver_now(EffectKind::WEAPON_FIRED, wops.get()) : -1;
    }
    return torpedo_fired(launcher, torp.get());
}

struct Body {
    EffectKind kind;
    effect_drain::NativeBody fn;
};
const Body kBodies[] = {
    {EffectKind::FIRE_SOUND, &b_fire_sound},
    {EffectKind::LOOP_STOP, &b_loop_stop},
    {EffectKind::WEAPON_FIRED, &b_weapon_fired},
    {EffectKind::WEAPON_FIRE_FAILED, &b_weapon_fire_failed},
    {EffectKind::TORPEDO_FIRED, &b_torpedo_fired},
    {EffectKind::AMMO_CONSUMED, &b_ammo_consumed},
    {EffectKind::TORPEDO_RELOAD, &b_torpedo_reload},
    {EffectKind::WATCH, &b_watch},
    {EffectKind::SPAWN, &b_spawn},
};

// ── The weapon constructors' record defaults (weapon_init) ────────────────

enum InitKind : long {
    kInitWeapon = 0,      // Weapon (a tube's base)
    kInitSystem = 1,      // WeaponSystem
    kInitTorpedoSys = 2,  // TorpedoSystem
    kInitPhaserSys = 3,   // PhaserSystem
    kInitTractorSys = 4,  // TractorBeamSystem
    kInitEnergy = 5,      // PhaserBank, TractorBeam (energy weapon state)
    kInitPulse = 6,       // PulseWeapon
    kInitTube = 7,        // TorpedoTube
};

// weapon_init(obj, kind): the deleted __init__ bodies' field writes, after
// super().__init__ (the record's parts and kind made, each value as the
// body wrote it).
// ── THE PULSE CANNON'S CHARGE WATCHER (ruling T10-2) ─────────────────────
// The watcher object is a plain FloatRangeWatcher (SDK-facing: Conditions/
// ConditionPulseReady.py takes it from GetChargeWatcher) in the cannon's
// `_charge_watcher` slot, made and adopted here by the constructor's
// weapon_init; its STATE is the pulse record's: `_watch_checks` (the check
// count K0 reads to stand in for the watcher line) and `_watch_value` (the
// committed value, K0's WATCH old value). The watcher keeps no value of its
// own. Its reads and writes are the ONE watcher pattern every adopted
// FloatRangeWatcher shares (watcher_native.h adopted_of's kind 3 is this
// one; subsystems_native.cc THE WATCHERS): its value reads and writes the
// record (watcher_record_value / _write), its Add/RemoveRangeCheck write
// the count (watcher_changed), and every write checks the thread FIRST
// (watcher::guard, then the record write), nothing written off the main
// thread.

// `_charge_watcher = FloatRangeWatcher()`, its `owner` the cannon, its
// value the record's from here (its own dropped). 0, or -1.
int make_charge_watcher(PyObject* self) {
    Ref w(watcher::make(0.0));
    if (!w) return -1;
    watcher::set_owner(w.get(), self);
    watcher::drop_own_value(w.get());
    return sh::slot_set(self, NM("_charge_watcher"), w.get());
}


PyObject* py_weapon_init(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "weapon_init(obj, kind)");
        return nullptr;
    }
    PyObject* self = args[0];
    const long kind = PyLong_AsLong(args[1]);
    if (kind == -1 && PyErr_Occurred()) return nullptr;
    bool row;
    Row* r = wr(self, "__init__", &row);
    if (r == nullptr) return nullptr;
    cb::SubsystemWeapon& w = r->weapon_mut();
    w._firing = 0;
    w._target = -1;
    w._target_offset = {0, 0, 0};
    w.target_offset_set = false;
    w.target_offset_src = -1;
    w._fire_timer = 0.0;
    if (kind != kInitWeapon && kind != kInitTube) {
        cb::SubsystemWeaponSystem& s = r->wsys_mut();
        s._force_update = 0;
        s._group_fire_mode = 0;
        s._last_weapon_idx = -1;
        s._firing_chain_mode = 0;
        s._last_group_fired = -1;
        s._target_list.clear();
        s._fire_held = 0;
        s._held_target = -1;
        s.held_offset_set = false;
        s._single_fire = 0;
    }
    switch (kind) {
        case kInitTorpedoSys: {
            auto* t = sub::part_mut<cb::SubsystemTorpedoSystem>(*r, "__init__");
            if (t == nullptr) return nullptr;
            t->_ammo_by_slot.clear();
            t->_selected_slot = -1;
            t->_last_system_fire_time = -1000.0;
            break;
        }
        case kInitPhaserSys: {
            auto* p = sub::part_mut<cb::SubsystemPhaserSystem>(*r, "__init__");
            if (p == nullptr) return nullptr;
            p->_power_level = 2;  // PP_HIGH
            break;
        }
        case kInitTractorSys: {
            auto* t = sub::part_mut<cb::SubsystemTractorSystem>(*r, "__init__");
            if (t == nullptr) return nullptr;
            t->_mode = 0;
            t->engage_kind = 0;
            t->_was_firing = 0;
            t->_next_emitter_index = 0;
            break;
        }
        case kInitEnergy:
        case kInitPulse: {
            cb::SubsystemEnergyWeapon* e =
                kind == kInitPulse ? sub::part_mut<cb::SubsystemPulseWeapon>(*r, "__init__")
                                   : sub::part_mut<cb::SubsystemEnergyWeapon>(*r, "__init__");
            if (e == nullptr) return nullptr;
            e->_max_charge = e->_min_firing_charge = e->_normal_discharge_rate = 0.0;
            e->_recharge_rate = e->_charge_level = 0.0;
            // MED (x1.0). ASSUMED, not RE'd: the SDK never calls
            // EnergyWeapon.SetPowerSetting and the constructor value was not
            // read from the image; change it with
            // test_energy_weapon_discharge_source.py.
            e->_power_setting = 1;
            e->_beam_on_countdown = e->_dwell = 0.0;
            e->_depleted = 0;
            if (kind == kInitPulse) {
                auto* p = static_cast<cb::SubsystemPulseWeapon*>(e);
                p->_cooldown_time = 0.0;
                p->_cooldown_remaining = 0.0;
                // The charge watcher's state (made and adopted below).
                p->_watch_checks = 0;
                p->_watch_value = 0.0;
            }
            break;
        }
        case kInitTube: {
            auto* t = sub::part_mut<cb::SubsystemTube>(*r, "__init__");
            if (t == nullptr) return nullptr;
            t->_num_ready = 0;
            t->_last_fire_time = -1000.0;
            t->_immediate_delay = 0.0;
            t->_reload_delay = 0.0;
            t->_max_ready = 0;
            t->_reload_timers.clear();
            t->_reload_advanced_at.clear();
            t->_skew_fire = 0;
            break;
        }
        default:
            break;
    }
    sub::wrote(row);
    if (kind == kInitEnergy || kind == kInitPulse)
        if (sh::slot_set(self, NM("_loop_handle"), Py_None) < 0) return nullptr;
    if (kind != kInitWeapon && kind != kInitTube) {
        Ref zero(PyLong_FromLong(0));
        if (!zero || sh::slot_set(self, NM("_weapon_system_type"), zero.get()) < 0) return nullptr;
        // WeaponSystem's plain round-robin cursor (a tractor system's is
        // its record's).
        if (kind != kInitTractorSys &&
            sh::slot_set(self, NM("_next_emitter_index"), zero.get()) < 0)
            return nullptr;
    }
    if (kind == kInitPhaserSys) {
        Ref zero(PyLong_FromLong(0));
        if (!zero || sh::slot_set(self, NM("_aimed_weapon"), zero.get()) < 0) return nullptr;
    }
    if (kind == kInitPulse && make_charge_watcher(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

// weapon_tractor_sync(system): TractorBeamSystem's firing-edge sync (the
// tests' and K1's Python-side callers).
PyObject* py_tractor_sync(PyObject*, PyObject* sys) {
    // THE MAIN-THREAD RULE first (slice 1.3): the sync reads the children
    // and posts the edge before its record write refuses.
    if (dauntless::host::store_offmain::check_main("weapon_tractor_sync") < 0) return nullptr;
    // Then the argument (Ruling H-5): the sync reads a tractor system's
    // children and record (anything else was read as one: None crashed).
    const int kind = dauntless::host::class_facts::weapon_kind_of(sys);
    if (kind < 0) return nullptr;
    if (kind != 3) {
        PyErr_Format(PyExc_TypeError, "weapon_tractor_sync: a TractorBeamSystem, not %.200s",
                     Py_TYPE(sys)->tp_name);
        return nullptr;
    }
    return tractor_sync(sys) < 0 ? nullptr : none();
}

// weapon_emitter_world_direction(emitter, ship) /
// weapon_emitter_in_arc(emitter, ship, aim) /
// weapon_target_within_range_gu(ship, target, max_range_gu): the geometry's
// C front-ends (geom), bound to weapon_subsystems' names.
PyObject* py_world_direction(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"emitter", "ship", nullptr};
    PyObject *emitter, *ship;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "OO:_emitter_world_direction",
                                     const_cast<char**>(kwlist), &emitter, &ship))
        return nullptr;
    return geom::world_direction(emitter, ship);
}

PyObject* py_in_arc(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"emitter", "ship", "aim_world", nullptr};
    PyObject *emitter, *ship, *aim_world;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "OOO:_emitter_in_arc",
                                     const_cast<char**>(kwlist), &emitter, &ship, &aim_world))
        return nullptr;
    cb::Vec3 aim;
    if (geom::xyz(aim_world, &aim) < 0) return nullptr;
    const int in = geom::in_arc(emitter, ship, aim);
    return in < 0 ? nullptr : PyBool_FromLong(in);
}

PyObject* py_within_range(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"ship", "target", "max_range_gu", nullptr};
    PyObject *ship, *target, *limit;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "OOO:_target_within_range_gu",
                                     const_cast<char**>(kwlist), &ship, &target, &limit))
        return nullptr;
    double r;
    if (to_double(limit, &r) < 0) return nullptr;
    const int in = geom::within_range_gu(ship, target, r);
    return in < 0 ? nullptr : PyBool_FromLong(in);
}

// weapon_bank_aim_world(bank, target): geom::bank_aim_world, a fresh
// TGPoint3 (the weapons display's arc light).
PyObject* py_bank_aim_world(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"bank", "target", nullptr};
    PyObject *bank, *target;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "OO:weapon_bank_aim_world",
                                     const_cast<char**>(kwlist), &bank, &target))
        return nullptr;
    cb::Vec3 aim;
    if (geom::bank_aim_world(bank, target, &aim) < 0) return nullptr;
    return make_point_nothrow(aim[0], aim[1], aim[2]);
}

PyObject* py_mount_fallbacks(PyObject*, PyObject*) { return mount_fallbacks(); }

// test_pulse_module_script(bank): module_script (the launch cache's read of
// the projectile script PulseWeapon.Fire would import), for the tests of
// the deleted weapon_subsystems.pulse_module_script (T20 slice 20-Xb).
PyObject* py_test_module_script(PyObject*, PyObject* bank) { return module_script(bank); }

// subsystem_world_position(sub, ship=None) / subsystem_world_position_at(sub,
// ship, loc, rot): THE MOUNT, a fresh TGPoint3 (the deleted
// subsystems.subsystem_world_position / subsystem_position_at_pose).
PyObject* py_subsystem_world_position(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"sub", "ship", nullptr};
    PyObject* sub;
    PyObject* ship = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "O|O:subsystem_world_position",
                                     const_cast<char**>(kwlist), &sub, &ship))
        return nullptr;
    double v[3];
    if (mount_world(sub, ship, true, v) < 0) return nullptr;
    return make_point_nothrow(v[0], v[1], v[2]);
}

PyObject* py_subsystem_world_position_at(PyObject*, PyObject* args, PyObject* kw) {
    static const char* kwlist[] = {"sub", "ship", "loc", "rot", nullptr};
    PyObject *sub, *ship, *loc, *rot;
    if (!PyArg_ParseTupleAndKeywords(args, kw, "OOOO:subsystem_world_position_at",
                                     const_cast<char**>(kwlist), &sub, &ship, &loc, &rot))
        return nullptr;
    double v[3];
    if (mount_at(sub, ship, loc, rot, v) < 0) return nullptr;
    return make_point_nothrow(v[0], v[1], v[2]);
}

PyMethodDef kDefs[] = {
    {"subsystem_world_position", cxx_errors::meth<&py_subsystem_world_position>(),
     METH_VARARGS | METH_KEYWORDS,
     "subsystem_world_position(sub, ship=None): the world mount of `sub` on `ship` (None:\n"
     "its climbed ship): ship_pos + R . (the mount carried by its part), no scale\n"
     "(weapons_native.h THE MOUNT; the deleted subsystems.subsystem_world_position)."},
    {"subsystem_world_position_at", cxx_errors::meth<&py_subsystem_world_position_at>(),
     METH_VARARGS | METH_KEYWORDS,
     "subsystem_world_position_at(sub, ship, loc, rot): `sub`'s mount on the real `ship`\n"
     "placed with the pose (loc, rot) (the deleted subsystems.subsystem_position_at_pose)."},
    {"test_pulse_module_script", cxx_errors::meth<&py_test_module_script>(), METH_O,
     "TEST-ONLY: test_pulse_module_script(bank): the projectile script PulseWeapon.Fire\n"
     "would import for `bank` (weapons_native.h module_script, the launch cache's read)."},
    {"test_mount_fallbacks", cxx_errors::meth<&py_mount_fallbacks>(), METH_NOARGS,
     "TEST-ONLY: THE MOUNT FALLBACKS {path: count} (weapons_native.h THE MOUNT): the\n"
     "twin's answers (\"native\") and each reason it could not answer. Never reset."},
    {"weapon_emitter_world_direction",
     cxx_errors::meth<&py_world_direction>(),
     METH_VARARGS | METH_KEYWORDS,
     "weapon_emitter_world_direction(emitter, ship): CalculateRoughDirection's world\n"
     "direction (weapon_geometry.h; the deleted weapon_subsystems._emitter_world_direction)."},
    {"weapon_emitter_in_arc",
     cxx_errors::meth<&py_in_arc>(),
     METH_VARARGS | METH_KEYWORDS,
     "weapon_emitter_in_arc(emitter, ship, aim_world): `aim_world` in the emitter's firing\n"
     "arc (weapon_geometry.h; the deleted weapon_subsystems._emitter_in_arc)."},
    {"weapon_target_within_range_gu",
     cxx_errors::meth<&py_within_range>(),
     METH_VARARGS | METH_KEYWORDS,
     "weapon_target_within_range_gu(ship, target, max_range_gu): in range, the same-set\n"
     "guard included (weapon_geometry.h; the deleted _target_within_range_gu)."},
    {"weapon_bank_aim_world",
     cxx_errors::meth<&py_bank_aim_world>(),
     METH_VARARGS | METH_KEYWORDS,
     "weapon_bank_aim_world(bank, target): the unit vector from the bank's world mount to\n"
     "the target (the deleted weapon_subsystems._resolve_bank_aim_world)."},
    {"weapon_init", cxx_errors::meth<&py_weapon_init>(),
     METH_FASTCALL,
     "weapon_init(obj, kind): a weapon constructor's record defaults (weapons_native.h)."},
    {"weapon_tractor_sync", cxx_errors::meth<&py_tractor_sync>(), METH_O,
     "weapon_tractor_sync(system): the tractor system's firing-edge sync (weapons_native.h)."},
    {"spawn_set_register_observer", cxx_errors::meth<&py_set_register_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every registration a launch (SPAWN) makes becomes fn(args, body) in "
     "place of the C register, args = (torpedo, kset); body(*args) runs it (None, or no "
     "argument: off; tests/helpers/register_spy.py; weapons_native.cc THE REGISTER "
     "OBSERVER)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) {
    for (const Body& b : kBodies) effect_drain::set_native_body(b.kind, b.fn);
    Py_XSETREF(g_module, Py_NewRef(module));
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


namespace shared {
int set_flag(PyObject* sys, int which) {
    bool row;
    Row* r = wr(sys, "StartFiring", &row);
    if (r == nullptr) return -1;
    if (which == 0) r->wsys_mut()._fire_held = 1;
    else r->wsys_mut()._force_update = 1;
    sub::wrote(row);
    return 0;
}
int set_held_target(PyObject* sys, PyObject* value) {
    return ref_write(sys, "StartFiring", "_held_target_keep", value,
                     [](Row& r, std::int64_t h) { r.wsys_mut()._held_target = h; });
}
int set_held_offset(PyObject* sys, PyObject* value) {
    return offset_write(sys, "StartFiring", cb::Field::_held_offset, value);
}
int add_target(PyObject* sys, PyObject* target) {
    PyObject* r = ws_add_target(sys, target);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}
int target_members(PyObject* sys, PyObject** out) {
    *out = list_members(sys);
    return *out == nullptr ? -1 : 0;
}
}  // namespace shared

// ── The test-only members ──────────────────────────────────────────────────

// TractorBeamSystem._engage_state's encodings (engage_kind, mirror.h): its
// dict's one key per kind, in the order a write tries them.
constexpr struct {
    std::int64_t kind;
    const char* key;
} kEngageKeys[] = {{cb::kEngageHold, "hold_point"}, {cb::kEngageTow, "tow_offset"}};

const char* engage_key(std::int64_t kind) {
    for (const auto& e : kEngageKeys)
        if (e.kind == kind) return e.key;
    return nullptr;
}

// An engage state's value into (kind, point), the deleted
// EngageStateField._parse's rules: None is kEngageNone at the origin; else
// an exact dict of one entry whose `hold_point` / `tow_offset` (tried in
// that order) is a TGPoint3, each coordinate float()'d (its errors
// propagate); anything else is TypeError "engage state: <repr>". 0, or -1.
int engage_parse(PyObject* v, std::int64_t* kind, double pt[3]) {
    *kind = cb::kEngageNone;
    pt[0] = pt[1] = pt[2] = 0.0;
    if (v == Py_None) return 0;
    if (PyDict_CheckExact(v) && PyDict_GET_SIZE(v) == 1) {
        for (const auto& e : kEngageKeys) {
            Ref key(PyUnicode_FromString(e.key));
            if (!key) return -1;
            PyObject* p = PyDict_GetItemWithError(v, key.get());   // borrowed
            if (p == nullptr && PyErr_Occurred()) return -1;
            if (p == nullptr) continue;
            Py_INCREF(p);
            Ref held(p);    // float() of a coordinate can run Python
            const int set = offset_value(p, pt);
            if (set < 0) return -1;
            if (set == 1) {
                *kind = e.kind;
                return 0;
            }
        }
    }
    PyErr_Format(PyExc_TypeError, "engage state: %R", v);
    return -1;
}

PyObject* member_get(PyObject* sub, const char* name) {
    const Row* r = rd(sub);
    if (r == nullptr) return nullptr;
    const std::string n = name;
    if (n == "_target") return ref_read(sub, r->weapon()._target, "_target_keep");
    if (n == "_held_target") return ref_read(sub, r->wsys()._held_target, "_held_target_keep");
    if (n == "_target_offset")
        return offset_read(r->weapon()._target_offset, r->weapon().target_offset_set);
    if (n == "_held_offset") return offset_read(r->wsys()._held_offset, r->wsys().held_offset_set);
    if (n == "_target_list") return ws_target_list(sub, nullptr);
    if (n == "_ammo_by_slot") return slots_dict(sub);
    if (n == "_selected_slot") {
        const std::int64_t v = r->torpedo_system()._selected_slot;
        if (v == -1) Py_RETURN_NONE;
        return PyLong_FromLongLong(v);
    }
    if (n == "_engage_state") {
        const cb::SubsystemTractorSystem& t = r->tractor_system();
        if (t.engage_kind == cb::kEngageNone) Py_RETURN_NONE;
        const char* key_name = engage_key(t.engage_kind);
        if (key_name == nullptr) {
            Ref k(PyLong_FromLongLong(t.engage_kind));
            if (k) PyErr_SetObject(PyExc_KeyError, k.get());
            return nullptr;
        }
        Ref key(PyUnicode_FromString(key_name));
        Ref p(key ? offset_read(t.engage_point, true) : nullptr);
        if (!p) return nullptr;
        Ref d(PyDict_New());
        if (!d || PyDict_SetItem(d.get(), key.get(), p.get()) < 0) return nullptr;
        return d.release();
    }
    PyErr_Format(PyExc_KeyError, "%s", name);
    return nullptr;
}

int member_set(PyObject* sub, const char* name, PyObject* v) {
    const std::string n = name;
    if (n == "_target")
        return ref_write(sub, "subsystem_set_members", "_target_keep", v,
                         [](Row& r, std::int64_t h) { r.weapon_mut()._target = h; });
    if (n == "_held_target")
        return ref_write(sub, "subsystem_set_members", "_held_target_keep", v,
                         [](Row& r, std::int64_t h) { r.wsys_mut()._held_target = h; });
    if (n == "_target_offset")
        return offset_write(sub, "subsystem_set_members", cb::Field::_target_offset, v);
    if (n == "_held_offset")
        return offset_write(sub, "subsystem_set_members", cb::Field::_held_offset, v);
    if (n == "_target_list") {
        Ref l(PySequence_List(v));
        return l ? list_write(sub, "subsystem_set_members", l.get()) : -1;
    }
    if (n == "_ammo_by_slot") {
        if (!PyDict_Check(v)) {
            PyErr_SetString(PyExc_TypeError, "_ammo_by_slot: a dict");
            return -1;
        }
        return slots_write(sub, "subsystem_set_members", v);
    }
    if (n == "_selected_slot") {
        std::int64_t x = -1;
        if (v != Py_None && to_int64(v, &x) < 0) return -1;
        return set_selected(sub, "subsystem_set_members", x);
    }
    if (n == "_engage_state") {
        std::int64_t kind = 0;
        double pt[3] = {0, 0, 0};
        if (engage_parse(v, &kind, pt) < 0) return -1;
        bool row;
        Row* r = wr(sub, "subsystem_set_members", &row);
        if (r == nullptr) return -1;
        cb::SubsystemTractorSystem* t =
            sub::part_mut<cb::SubsystemTractorSystem>(*r, "subsystem_set_members");
        if (t == nullptr) return -1;
        t->engage_kind = kind;
        t->engage_point = {pt[0], pt[1], pt[2]};
        sub::wrote(row);
        return 0;
    }
    PyErr_Format(PyExc_KeyError, "%s", name);
    return -1;
}

}  // namespace dauntless::host::weapons
