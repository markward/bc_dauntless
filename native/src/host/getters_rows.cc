// native/src/host/getters_rows.cc -- the row and dict getters (Stage 4b
// Task 3), the death family (Task 4) and the condition getters (Task 5); see
// method_getters.h. Split out of method_getters.cc (Stage 4d Task 6).
#include "getters_internal.h"
#include "properties_native.h"
#include "objects_native.h"
#include "subsystems_native.h"

#include "combat_write_apply.h"  // rowobj: the child getters resolve handles

#include <cmath>
#include <cstring>
#include <vector>

namespace dauntless::host::method_getters::detail {

// ── The row and dict getters (Stage 4b Task 3) ────────────────────────────
// ObjectClass.GetRadius, PhysicsObjectClass.GetVelocityTG / GetVelocity /
// GetAccelerationTG, ShipClass.IsDoingInSystemWarp / IsCloaked and
// CloakingSubsystem.IsCloaked, each exactly its deleted body (frozen in
// tests/helpers/oracle_app_getters.py) over the reads above: the same
// operations in the same order, the same exceptions. The callees a body
// named as module globals (`_point_copy`, `TGPoint3`, `math.isfinite`) are
// taken once and held: a later patch of them is not followed (the Appc
// contract). Float maths stays in this file (-ffp-contract=off).

// `_radius` / `_scale` / `_cloaking_subsystem` are owned since Stage 7b Task
// 3 (spec 2026-11-18 §3.3: kScalar for a scalar, kRef for a ref, never
// kGeneric): the replicas read the row, and a row-less dict, in C.
FieldRef g_acceleration{"engine.appc.ships", "ShipClass", "_acceleration",
                        FieldKind::kOptTuple};
FieldRef g_transit{"engine.appc.ships", "ShipClass", "_insystem_warp_transit",
                   FieldKind::kPresence};
FieldRef g_ship_dict{"engine.appc.ships", "ShipClass", "__dict__", FieldKind::kGetSet};
FieldRef g_cloaking_subsystem{"engine.appc.ships", "ShipClass", "_cloaking_subsystem",
                              FieldKind::kRef};

// The callees (held for good), or nullptr with the import's error (tried
// again next time).
const RowCallees* row_callees() {
    static LazyHolder<RowCallees> c;
    return c.get();
}

bool RowCallees::ready() const { return zero != nullptr; }

void RowCallees::drop() {
    Py_CLEAR(point_copy);
    Py_CLEAR(tgpoint3);
    Py_CLEAR(isfinite);
    Py_CLEAR(zero);
    for (PyObject*& i : index) Py_CLEAR(i);
}

int RowCallees::build() {
    PyObject* host = PyImport_ImportModule("_dauntless_host");
    PyObject* m = host ? PyImport_ImportModule("engine.appc.math") : nullptr;
    PyObject* math = m ? PyImport_ImportModule("math") : nullptr;
    if (math != nullptr) {
        point_copy = attr_of(host, "point_copy");
        tgpoint3 = point_copy ? attr_of(m, "TGPoint3") : nullptr;
        isfinite = tgpoint3 ? attr_of(math, "isfinite") : nullptr;
        bool ok = isfinite != nullptr;
        for (int k = 0; ok && k < 3; ++k) ok = (index[k] = PyLong_FromLong(k)) != nullptr;
        zero = ok ? PyFloat_FromDouble(0.0) : nullptr;
    }
    Py_XDECREF(math);
    Py_XDECREF(m);
    Py_XDECREF(host);
    return ready() ? 0 : -1;
}

// ObjectClass.GetRadius's body after its two reads, on the values read: `if
// s > 0.0 and math.isfinite(s): return r * s; return r` -- `r` returned as
// the dict holds it (an int stays that int). Steals both references; a new
// reference, or nullptr with the error.
PyObject* radius_of(PyObject* r, PyObject* s) {
    int applies;
    if (PyFloat_CheckExact(s)) {
        // float.__gt__ and math.isfinite on an exact float, in C.
        const double v = PyFloat_AS_DOUBLE(s);
        applies = v > 0.0 && std::isfinite(v);
    } else {
        const RowCallees* c = row_callees();
        PyObject* gt = c ? PyObject_RichCompare(s, c->zero, Py_GT) : nullptr;
        applies = gt ? PyObject_IsTrue(gt) : -1;
        Py_XDECREF(gt);
        if (applies > 0) {
            PyObject* fin = PyObject_CallOneArg(c->isfinite, s);
            applies = fin ? PyObject_IsTrue(fin) : -1;
            Py_XDECREF(fin);
        }
    }
    PyObject* out = nullptr;
    if (applies > 0) {
        if (PyFloat_CheckExact(r) && PyFloat_CheckExact(s))
            out = PyFloat_FromDouble(PyFloat_AS_DOUBLE(r) * PyFloat_AS_DOUBLE(s));
        else out = PyNumber_Multiply(r, s);
    } else if (applies == 0) {
        out = Py_NewRef(r);
    }
    Py_DECREF(s);
    Py_DECREF(r);
    return out;
}

// ObjectClass.GetRadius's body on the NATIVE RECORD (C runtime phase 2
// Task 8, objects_native.h): `r = base radius; s = scale; return r * s if
// s > 0.0 and isfinite(s) else r`, in doubles. 1 with *d; -1 with the error
// (a stale handle). `*v` is never set (kept for the callers' shape).
int radius_reads(PyObject* self, double* d, PyObject** v) {
    *v = nullptr;
    const cb::ObjectRow* r = dauntless::host::objects::record_of(self);
    if (r == nullptr) {
        // No record yet (a subclass whose __init__ never reached
        // ObjectClass's): the base radius method makes one.
        PyObject* br = dauntless::host::objects::get_base_radius(self, nullptr);
        if (br == nullptr) return -1;
        Py_DECREF(br);
        r = dauntless::host::objects::record_of(self);
        if (r == nullptr) {
            PyErr_SetString(PyExc_ValueError, "GetRadius: the object's record is gone");
            return -1;
        }
    }
    const double sv = r->_scale;
    *d = (sv > 0.0 && std::isfinite(sv)) ? r->_radius * sv : r->_radius;
    return 1;
}

// ObjectClass.GetRadius: `r = self._radius; s = self._scale; ...` (radius_of).
PyObject* get_radius(PyObject* self, PyObject*) {
    double d;
    PyObject* v;
    const int got = radius_reads(self, &d, &v);
    if (got < 0) return nullptr;
    return got == 1 ? PyFloat_FromDouble(d) : v;
}

namespace {

// PhysicsObjectClass.GetVelocityTG / GetVelocity: a fresh TGPoint3 of the
// record's velocity (C runtime phase 2 Task 8). A record whose velocity was
// never set (no PhysicsObjectClass __init__) raises AttributeError, as the
// unset owned point did.
PyObject* velocity(PyObject* self) {
    const cb::ObjectRow* r = dauntless::host::objects::record_of(self);
    // A ROW always holds a point (zeros until written; its state 2 is not
    // read), as the row read did; a parked record never set has none.
    const bool row = native_base::handle_of(self, cb::Kind::Object) >= 0;
    if (r == nullptr || (r->_velocity_state != 1 && !row)) {
        PyErr_SetString(PyExc_AttributeError, "_velocity");
        return nullptr;
    }
    return make_point_nothrow(r->_velocity[0], r->_velocity[1], r->_velocity[2]);
}


}  // namespace

PyObject* get_velocity_tg(PyObject* self, PyObject*) { return velocity(self); }

// GetVelocity(self, space=DIRECTION_WORLD_SPACE): `space` is accepted and
// not read, as the body. The argument errors are CPython 3.11's for that
// signature (platform: the interpreter's wording), checked in its order
// (keywords, then the positional count).
PyObject* get_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames) {
    static const char* const kQual = "PhysicsObjectClass.GetVelocity";
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    bool space_set = nargs >= 1;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        const bool is_space = PyUnicode_Check(kw) && PyUnicode_CompareWithASCIIString(kw, "space") == 0;
        const bool is_self = PyUnicode_Check(kw) && PyUnicode_CompareWithASCIIString(kw, "self") == 0;
        if (is_self || (is_space && space_set)) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", kQual, kw);
            return nullptr;
        }
        if (!is_space) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", kQual,
                         kw);
            return nullptr;
        }
        space_set = true;
    }
    if (nargs > 1) {
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from 1 to 2 positional arguments but %zd were given", kQual,
                     nargs + 1);
        return nullptr;
    }
    return velocity(self);
}

// PhysicsObjectClass.GetAccelerationTG: `a = self._acceleration; if a is
// None: return TGPoint3(0.0, 0.0, 0.0); return TGPoint3(a[0], a[1], a[2])`.
// The row's three floats build the point directly; any other value takes
// the body's subscripts and TGPoint3 call.
PyObject* get_acceleration_tg(PyObject* self, PyObject*) {
    std::vector<double> vals;
    PyObject* a = nullptr;
    const int r = owned_opt_tuple(g_acceleration, self, &vals, &a);
    if (r < 0) return nullptr;
    if (r == 1) {
        if (vals.size() == 3) return make_point_nothrow(vals[0], vals[1], vals[2]);
        a = float_tuple(vals);
        if (a == nullptr) return nullptr;
    }
    if (a == Py_None) {
        Py_DECREF(a);
        return make_point_nothrow(0.0, 0.0, 0.0);
    }
    const RowCallees* c = row_callees();
    PyObject* item[3] = {nullptr, nullptr, nullptr};
    bool ok = c != nullptr;
    for (int k = 0; ok && k < 3; ++k) ok = (item[k] = PyObject_GetItem(a, c->index[k])) != nullptr;
    Py_DECREF(a);
    PyObject* out = ok ? PyObject_Vectorcall(c->tgpoint3, item, 3, nullptr) : nullptr;
    for (PyObject* i : item) Py_XDECREF(i);
    return out;
}

namespace {

// `self.__dict__`, a new reference: the instance dict itself where the
// type resolves `__dict__` to ShipClass's own getset (and __getattribute__
// to object's) and the dict is built, else PyObject_GetAttr.
PyObject* instance_dict_of(PyObject* self) {
    if (resolve_field(g_ship_dict) < 0) return nullptr;
#if !defined(Py_GIL_DISABLED)
    if (g_ship_dict.state == 1 && field_type_fast(g_ship_dict, Py_TYPE(self))) {
        PyObject* d = k1_built_dict(self);
        if (d != nullptr) {
            fast_hit(kFastShipDict);
            return Py_NewRef(d);
        }
    }
#endif
    return PyObject_GetAttr(self, g_ship_dict.name_str);
}


}  // namespace

// ShipClass.IsDoingInSystemWarp: `if self._insystem_warp_transit is not
// None: return 1; return 1 if self.__dict__.get("_doing_in_system_warp",
// False) else 0`. The flight is an OwnedKeptPresence since Stage 7c Task 2:
// its `is not None` is the row's presence (owned_presence, the
// g_has_focus pattern), no Python run.
PyObject* is_doing_in_system_warp(PyObject* self, PyObject*) {
    const int transit = owned_presence(g_transit, self);
    if (transit < 0) return nullptr;
    if (transit) return PyLong_FromLong(1);
    static PyObject* key_slot = nullptr;
    static PyObject* get_slot = nullptr;
    PyObject* key = interned(key_slot, "_doing_in_system_warp");
    PyObject* get = key ? interned(get_slot, "get") : nullptr;
    if (get == nullptr) return nullptr;
    PyObject* d = instance_dict_of(self);
    if (d == nullptr) return nullptr;
    PyObject* v;
    if (PyDict_CheckExact(d)) {
        // dict.get (an exact dict's method cannot be replaced).
        v = PyDict_GetItemWithError(d, key);
        if (v == nullptr && PyErr_Occurred()) {
            Py_DECREF(d);
            return nullptr;
        }
        v = Py_NewRef(v ? v : Py_False);
    } else {
        PyObject* argv[3] = {d, key, Py_False};
        v = PyObject_VectorcallMethod(get, argv, 3 | PY_VECTORCALL_ARGUMENTS_OFFSET, nullptr);
    }
    Py_DECREF(d);
    if (v == nullptr) return nullptr;
    const int truth = PyObject_IsTrue(v);
    Py_DECREF(v);
    return truth < 0 ? nullptr : PyLong_FromLong(truth);
}

// ShipClass.IsCloaked: `cloak = self._cloaking_subsystem; return 1 if
// (cloak is not None and cloak.IsCloaked()) else 0`. A CloakingSubsystem is
// asked through its C function (subsystems_native.h: a patch or a subclass
// override of IsCloaked changes Python callers only, C runtime phase 2 Task
// 9); a slot holding anything else (a test double) is asked by attribute.
PyObject* ship_is_cloaked(PyObject* self, PyObject*) {
    static PyObject* method_slot = nullptr;
    PyObject* method = interned(method_slot, "IsCloaked");
    if (method == nullptr) return nullptr;
    PyObject* cloak = owned_ref_object(g_cloaking_subsystem, self);
    if (cloak == nullptr) return nullptr;
    if (cloak == Py_None) {
        Py_DECREF(cloak);
        return PyLong_FromLong(0);
    }
    PyObject* r = subsystems::is_cloaking_subsystem(cloak)
                      ? subsystems::cl_is_cloaked(cloak, nullptr)
                      : PyObject_CallMethodNoArgs(cloak, method);
    Py_DECREF(cloak);
    if (r == nullptr) return nullptr;
    const int truth = PyObject_IsTrue(r);
    Py_DECREF(r);
    return truth < 0 ? nullptr : PyLong_FromLong(truth);
}

// ── The death family (Stage 4b Task 4) ─────────────────────────────────────
// DamageableObject.IsDead / IsDying / GetLifeTime over the C++-owned `_dead`,
// `_dying`, `_life_time` (OwnedScalar bool, bool, float), each exactly its
// deleted body (oracle_app_getters.py DEATH_GETTERS): the same reads in the
// same order, each truth tested once, as the bytecode does
// (POP_JUMP_IF_TRUE / _FALSE), and `_life_time` not read when `_dying` is
// true.

namespace {

// objects.DYING_THRESHOLD, read at call time (our design: not a C constant;
// a test or a mod may rebind it): a NEW reference, or nullptr.
PyObject* dying_threshold() {
    PyObject* m = PyImport_ImportModule("engine.appc.objects");
    if (m == nullptr) return nullptr;
    PyObject* t = PyObject_GetAttrString(m, "DYING_THRESHOLD");
    Py_DECREF(m);
    if (t == nullptr && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        // The body's LOAD_GLOBAL of a deleted name.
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
    return t;
}

// The record (made first when it has none), or nullptr with the error.
const cb::ObjectRow* death_record(PyObject* self) {
    const cb::ObjectRow* r = dauntless::host::objects::record_of(self);
    if (r != nullptr) return r;
    PyObject* br = dauntless::host::objects::get_base_radius(self, nullptr);
    if (br == nullptr) return nullptr;
    Py_DECREF(br);
    r = dauntless::host::objects::record_of(self);
    if (r == nullptr) PyErr_SetString(PyExc_ValueError, "the object's record is gone");
    return r;
}

}  // namespace

PyObject* is_dead(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = death_record(self);
    return r ? PyLong_FromLong(r->_dead != 0) : nullptr;
}

// `1 if (dying or life_time < DYING_THRESHOLD) else 0`, life_time not read
// when dying.
PyObject* is_dying(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = death_record(self);
    if (r == nullptr) return nullptr;
    if (r->_dying) return PyLong_FromLong(1);
    const double life = r->_life_time;
    PyObject* thr = dying_threshold();
    if (thr == nullptr) return nullptr;
    int lt;
    if (PyFloat_CheckExact(thr)) {
        lt = life < PyFloat_AS_DOUBLE(thr);  // NaN is never less
    } else {
        PyObject* lf = PyFloat_FromDouble(life);
        PyObject* c = lf ? PyObject_RichCompare(lf, thr, Py_LT) : nullptr;
        Py_XDECREF(lf);
        lt = c ? PyObject_IsTrue(c) : -1;
        Py_XDECREF(c);
    }
    Py_DECREF(thr);
    return lt < 0 ? nullptr : PyLong_FromLong(lt);
}

PyObject* get_life_time(PyObject* self, PyObject*) {
    const cb::ObjectRow* r = death_record(self);
    return r ? PyFloat_FromDouble(r->_life_time) : nullptr;
}

// ── Torpedo.GetTargetID (Stage 7b Task 5 review M1) ─────────────────────────
// Exactly its deleted body (oracle_app_getters.py Torpedo_GetTargetID), in
// order: `target = self._target_ship` (a generic read: the owned torpedo
// ref's own descriptor, whose row path is the C get, owned_descr.cc), then
// `import App; return App.NULL_ID` for None (the import and the attribute
// at call time, as the body's IMPORT_NAME / LOAD_ATTR), else
// `target.GetObjID()` (a generic method call). Errors propagate. No
// override is looked for (the Appc contract). Our design: the native
// weapon_too_dangerous loop (host_bindings.cc) calls it once per torpedo in
// the target's set, as the SDK's Preprocessors.py:707 does.
PyObject* torpedo_get_target_id(PyObject* self, PyObject*) {
    static PyObject* s_target = nullptr;
    static PyObject* s_app = nullptr;
    static PyObject* s_null_id = nullptr;
    static PyObject* s_get_obj_id = nullptr;
    if (interned(s_target, "_target_ship") == nullptr || interned(s_app, "App") == nullptr ||
        interned(s_null_id, "NULL_ID") == nullptr ||
        interned(s_get_obj_id, "GetObjID") == nullptr)
        return nullptr;
    PyObject* target = PyObject_GetAttr(self, s_target);
    if (target == nullptr) return nullptr;
    if (target == Py_None) {
        Py_DECREF(target);
        PyObject* app = PyImport_Import(s_app);
        if (app == nullptr) return nullptr;
        PyObject* v = PyObject_GetAttr(app, s_null_id);
        Py_DECREF(app);
        return v;
    }
    PyObject* v = PyObject_CallMethodNoArgs(target, s_get_obj_id);
    Py_DECREF(target);
    return v;
}

// ── The AI node getters (Stage 5a Task 2) ─────────────────────────────────
// ArtificialIntelligence.IsInterruptable / HasFocus / IsPaused, each exactly
// its deleted body `1 if self.<attr> else 0` (oracle_app_getters.py
// NODE_GETTERS): one attribute read, one truth test, an int. Errors
// propagate. No override is looked for (the Appc contract; spec
// 2026-11-16-native-app-stage5a-walk-glue-design.md R4). Our design.
// `_paused` is a plain attribute: a generic read (PyObject_GetAttr, so a
// property, a class attribute or __getattr__ answers as Python's LOAD_ATTR
// would). `_has_focus` is an owned scalar since Stage 5c Task 2 and
// `_interruptable` since Stage 7c Task 3 (OwnedScalar(bool, key=
// "ain_interruptable")): each read as is_dead reads `_dead` (owned_truth:
// the row with no Python run where that is provably the descriptor's
// answer, else PyObject_GetAttr).

namespace {

// The truth of an owned scalar read, once: 1 / 0, -1 with an error. A row
// value is its Python object's truth without building it (a float is true
// unless == 0.0, NaN included; a bool or int unless 0).
int owned_truth(FieldRef& f, PyObject* self) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(f, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1) return row.type == ScalarType::kFloat ? row.f != 0.0 : row.i != 0;
    const int t = PyObject_IsTrue(obj);
    Py_DECREF(obj);
    return t;
}

PyObject* truth_of_attr(PyObject* self, PyObject*& name, const char* attr) {
    if (interned(name, attr) == nullptr) return nullptr;
    PyObject* v = PyObject_GetAttr(self, name);
    if (v == nullptr) return nullptr;
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    return t < 0 ? nullptr : PyLong_FromLong(t);
}

PyObject* g_n_paused = nullptr;         // "_paused"
FieldRef g_has_focus{"engine.appc.ai", "ArtificialIntelligence", "_has_focus",
                     FieldKind::kScalar};
FieldRef g_interruptable{"engine.appc.ai", "ArtificialIntelligence", "_interruptable",
                         FieldKind::kScalar};

}  // namespace

PyObject* ai_is_interruptable(PyObject* self, PyObject*) {
    const int t = owned_truth(g_interruptable, self);
    return t < 0 ? nullptr : PyLong_FromLong(t);
}

PyObject* ai_has_focus(PyObject* self, PyObject*) {
    const int t = owned_truth(g_has_focus, self);
    return t < 0 ? nullptr : PyLong_FromLong(t);
}

PyObject* ai_is_paused(PyObject* self, PyObject*) {
    return truth_of_attr(self, g_n_paused, "_paused");
}

// The class's own function `name`, checked to be the engine's (defined in
// its module's namespace `module_dict` under that qualname), or nullptr (a
// SystemError "<who>: <qualname> is not the engine's").
PyObject* own_function(PyObject* cls, PyObject* module_dict, const char* name,
                       const char* qualname, const char* who) {
    PyObject* f = PyDict_GetItemString(reinterpret_cast<PyTypeObject*>(cls)->tp_dict, name);
    PyObject* q = f && PyFunction_Check(f)
                      ? reinterpret_cast<PyFunctionObject*>(f)->func_qualname
                      : nullptr;
    if (q == nullptr || PyFunction_GET_GLOBALS(f) != module_dict ||
        PyUnicode_CompareWithASCIIString(q, qualname) != 0) {
        PyErr_Format(PyExc_SystemError, "%s: %s is not the engine's", who, qualname);
        return nullptr;
    }
    return Py_NewRef(f);
}

}  // namespace dauntless::host::method_getters::detail

namespace dauntless::host::method_getters {

using namespace detail;

int read_velocity_field(PyObject* self, double xyz[3], PyObject** obj) {
    // An ObjectClass's velocity is its record's (C runtime phase 2 Task 8,
    // objects_native.h); any other object's (a torpedo's own) its attribute.
    *obj = nullptr;
    if (const cb::ObjectRow* r = dauntless::host::objects::record_of(self)) {
        if (r->_velocity_state == 1 ||
            native_base::handle_of(self, cb::Kind::Object) >= 0) {
            xyz[0] = r->_velocity[0];
            xyz[1] = r->_velocity[1];
            xyz[2] = r->_velocity[2];
            return 1;
        }
    }
    *obj = PyObject_GetAttrString(self, "_velocity");
    return *obj == nullptr ? -1 : 0;
}

int read_acceleration_field(PyObject* self, std::vector<double>* vals, PyObject** obj) {
    return owned_opt_tuple(g_acceleration, self, vals, obj);
}

}  // namespace dauntless::host::method_getters
