// native/src/host/getters_rows.cc -- the row and dict getters (Stage 4b
// Task 3), the death family (Task 4) and the condition getters (Task 5); see
// method_getters.h. Split out of method_getters.cc (Stage 4d Task 6).
#include "getters_internal.h"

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
FieldRef g_radius{"engine.appc.objects", "ObjectClass", "_radius", FieldKind::kScalar};
FieldRef g_scale{"engine.appc.objects", "ObjectClass", "_scale", FieldKind::kScalar};
FieldRef g_velocity{"engine.appc.objects", "PhysicsObjectClass", "_velocity",
                    FieldKind::kPoint};
FieldRef g_acceleration{"engine.appc.ships", "ShipClass", "_acceleration",
                        FieldKind::kOptTuple};
FieldRef g_transit{"engine.appc.ships", "ShipClass", "_insystem_warp_transit",
                   FieldKind::kPresence};
FieldRef g_ship_dict{"engine.appc.ships", "ShipClass", "__dict__", FieldKind::kGetSet};
FieldRef g_cloaking_subsystem{"engine.appc.ships", "ShipClass", "_cloaking_subsystem",
                              FieldKind::kRef};
FieldRef g_cloak_state{"engine.appc.subsystems", "CloakingSubsystem", "_cloak_state",
                       FieldKind::kScalar};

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

// ObjectClass.GetRadius's two reads, then its body (radius_of): 1 with *d
// when both values are floats (two row reads, or two exact floats: in
// doubles, no allocation), else 0 with *v a new reference; -1 with the
// error. The reads in the body's order, `_radius` first.
int radius_reads(PyObject* self, double* d, PyObject** v) {
    *v = nullptr;
    RowScalar rr, rs;
    PyObject* r = nullptr;
    PyObject* s = nullptr;
    const int a = owned_scalar(g_radius, self, &rr, &r);
    if (a < 0) return -1;
    const int b = owned_scalar(g_scale, self, &rs, &s);
    if (b < 0) {
        Py_XDECREF(r);
        return -1;
    }
    double rv = 0.0, sv = 0.0;
    bool doubles = true;
    if (a == 1 && rr.type == ScalarType::kFloat) rv = rr.f;
    else if (a == 0 && PyFloat_CheckExact(r)) rv = PyFloat_AS_DOUBLE(r);
    else doubles = false;
    if (b == 1 && rs.type == ScalarType::kFloat) sv = rs.f;
    else if (b == 0 && PyFloat_CheckExact(s)) sv = PyFloat_AS_DOUBLE(s);
    else doubles = false;
    if (doubles) {
        Py_XDECREF(r);
        Py_XDECREF(s);
        *d = (sv > 0.0 && std::isfinite(sv)) ? rv * sv : rv;
        return 1;
    }
    if (a == 1 && (r = scalar_object(rr)) == nullptr) {
        Py_XDECREF(s);
        return -1;
    }
    if (b == 1 && (s = scalar_object(rs)) == nullptr) {
        Py_DECREF(r);
        return -1;
    }
    *v = radius_of(r, s);
    return *v == nullptr ? -1 : 0;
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

// PhysicsObjectClass.GetVelocityTG / GetVelocity: `_point_copy(self._velocity)`.
// The row's point is built once (the old body built the descriptor's point,
// then copied it); any other value goes through point_copy itself.
PyObject* velocity(PyObject* self) {
    double xyz[3];
    PyObject* v = nullptr;
    const int r = owned_point(g_velocity, self, xyz, &v);
    if (r < 0) return nullptr;
    if (r == 1) return make_point_nothrow(xyz[0], xyz[1], xyz[2]);
    const RowCallees* c = row_callees();
    PyObject* out = c ? PyObject_CallOneArg(c->point_copy, v) : nullptr;
    Py_DECREF(v);
    return out;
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
// (cloak is not None and cloak.IsCloaked()) else 0` -- the cloak asked
// through its own method (a subclass may override it).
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
    PyObject* r = PyObject_CallMethodNoArgs(cloak, method);
    Py_DECREF(cloak);
    if (r == nullptr) return nullptr;
    const int truth = PyObject_IsTrue(r);
    Py_DECREF(r);
    return truth < 0 ? nullptr : PyLong_FromLong(truth);
}

// CloakingSubsystem.IsCloaked: `1 if self._cloak_state == self.CLOAK_CLOAKED
// else 0` (the constant read through the instance, as the body).
PyObject* cloak_is_cloaked(PyObject* self, PyObject*) {
    static PyObject* constant_slot = nullptr;
    PyObject* constant = interned(constant_slot, "CLOAK_CLOAKED");
    if (constant == nullptr) return nullptr;
    RowScalar row;
    PyObject* x = nullptr;
    const int r = owned_scalar(g_cloak_state, self, &row, &x);
    if (r < 0) return nullptr;
    PyObject* y = PyObject_GetAttr(self, constant);
    if (y == nullptr) {
        Py_XDECREF(x);
        return nullptr;
    }
    int eq = -1;
    if (r == 1 && row.type == ScalarType::kInt && PyLong_CheckExact(y)) {
        // int.__eq__ of two exact ints, in C.
        int overflow = 0;
        const long long yv = PyLong_AsLongLongAndOverflow(y, &overflow);
        eq = overflow == 0 && yv == row.i;
    } else {
        if (r == 1) x = scalar_object(row);
        PyObject* c = x ? PyObject_RichCompare(x, y, Py_EQ) : nullptr;
        eq = c ? PyObject_IsTrue(c) : -1;
        Py_XDECREF(c);
    }
    Py_XDECREF(x);
    Py_DECREF(y);
    return eq < 0 ? nullptr : PyLong_FromLong(eq);
}

// ── The death family (Stage 4b Task 4) ─────────────────────────────────────
// DamageableObject.IsDead / IsDying / GetLifeTime over the C++-owned `_dead`,
// `_dying`, `_life_time` (OwnedScalar bool, bool, float), each exactly its
// deleted body (oracle_app_getters.py DEATH_GETTERS): the same reads in the
// same order, each truth tested once, as the bytecode does
// (POP_JUMP_IF_TRUE / _FALSE), and `_life_time` not read when `_dying` is
// true.

namespace {

FieldRef g_dead{"engine.appc.objects", "DamageableObject", "_dead", FieldKind::kScalar};
FieldRef g_dying{"engine.appc.objects", "DamageableObject", "_dying", FieldKind::kScalar};
FieldRef g_life_time{"engine.appc.objects", "DamageableObject", "_life_time",
                     FieldKind::kScalar};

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

// objects' globals and the builtins its functions get, held for good, for
// IsDying's LOAD_GLOBAL of DYING_THRESHOLD; nullptr with the import's error
// (tried again next time). Our design: read at call time, as the body did,
// not a C constant (a test or a mod may rebind it).
struct ObjectsGlobals {
    PyObject* globals = nullptr;
    PyObject* builtins = nullptr;
    PyObject* threshold = nullptr;  // "DYING_THRESHOLD", interned

    bool ready() const { return threshold != nullptr; }
    void drop() {
        Py_CLEAR(globals);
        Py_CLEAR(builtins);
        Py_CLEAR(threshold);
    }
    int build() {
        PyObject* m = PyImport_ImportModule("engine.appc.objects");
        if (m == nullptr) return -1;
        globals = Py_NewRef(PyModule_GetDict(m));
        Py_DECREF(m);
        builtins = builtins_for(globals);
        threshold = PyUnicode_InternFromString("DYING_THRESHOLD");
        return ready() ? 0 : -1;
    }
};

const ObjectsGlobals* objects_globals() {
    static LazyHolder<ObjectsGlobals> g;
    return g.get();
}


}  // namespace

PyObject* is_dead(PyObject* self, PyObject*) {
    const int t = owned_truth(g_dead, self);
    return t < 0 ? nullptr : PyLong_FromLong(t);
}

// `1 if (self._dying or self._life_time < DYING_THRESHOLD) else 0`.
PyObject* is_dying(PyObject* self, PyObject*) {
    const int dying = owned_truth(g_dying, self);
    if (dying < 0) return nullptr;
    if (dying) return PyLong_FromLong(1);
    RowScalar row;
    PyObject* life = nullptr;
    const int r = owned_scalar(g_life_time, self, &row, &life);
    if (r < 0) return nullptr;
    const ObjectsGlobals* g = objects_globals();
    PyObject* thr = g ? load_global(g->globals, g->builtins, g->threshold) : nullptr;
    if (thr == nullptr) {
        Py_XDECREF(life);
        return nullptr;
    }
    int lt;
    if (PyFloat_CheckExact(thr) && r == 1 && row.type == ScalarType::kFloat) {
        // float.__lt__ of two floats, in C (NaN is never less).
        lt = row.f < PyFloat_AS_DOUBLE(thr);
    } else if (PyFloat_CheckExact(thr) && r == 0 && PyFloat_CheckExact(life)) {
        lt = PyFloat_AS_DOUBLE(life) < PyFloat_AS_DOUBLE(thr);
    } else {
        if (r == 1) life = scalar_object(row);
        PyObject* c = life ? PyObject_RichCompare(life, thr, Py_LT) : nullptr;
        lt = c ? PyObject_IsTrue(c) : -1;
        Py_XDECREF(c);
    }
    Py_XDECREF(life);
    Py_DECREF(thr);
    return lt < 0 ? nullptr : PyLong_FromLong(lt);
}

PyObject* get_life_time(PyObject* self, PyObject*) {
    return owned_scalar_object(g_life_time, self);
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

// ── The condition getters (Stage 4b Task 5) ───────────────────────────────
// ShipSubsystem.GetMaxCondition / GetConditionPercentage / IsDisabled, each
// exactly its deleted body (oracle_app_getters.py CONDITION_GETTERS): the
// same reads in the same order (IsDisabled reads `_max_condition` twice, as
// the body does), each comparison and arithmetic step Python's (an IEEE
// double op where both operands are floats, else the object protocol), and
// min / max as the builtins fold them. `_condition`, `_max_condition` and
// `_disabled_percentage` are OwnedScalar(float) (the owned-read family
// above); `_property` is an OwnedRef (Stage 7b Task 2), read by the kRef
// replica (owned_ref_object).
//
// The property's max. The body calls `prop.GetMaxCondition()`; for a stock
// property that is TGModelProperty.__getattr__'s generated getter, whose
// whole effect is `prop._data.get(("MaxCondition", ()), None)`. The C getter
// does that dict read itself only where it is the same answer (our design,
// the brief's ruling, decided per type version and never per call): the
// property's type resolves GetMaxCondition through TGModelProperty's own
// __getattr__ and _field_value (no class defines GetMaxCondition or `_data`;
// object's __getattribute__), and the instance names neither method and
// holds `_data` as an exact dict. Anything else is the Python call. The
// mirror's Property row (MaxCondition / _set / _ok) is NOT read: the body
// read the bag, and the row is only a copy pushed by push_property (a
// property no holder has pushed has none; test_stage4b_condition_getters.py
// pins that a row that disagrees with the bag is not what the getter reads).
// `_hashable_key(())` is `()` (`hash(())` succeeds): the helper is the held
// module global's behaviour, not looked up per call (the Appc contract, as
// Task 3's held callees).

namespace {

// `_property` is an OwnedRef (Stage 7b Task 2): the kRef replica, which reads
// the row in C and a row-less object's dict in C too (the generic read would
// run the descriptor's Python slow body there: the getters run no Python).
FieldRef g_property{"engine.appc.subsystems", "ShipSubsystem", "_property",
                    FieldKind::kRef};
FieldRef g_max_condition{"engine.appc.subsystems", "ShipSubsystem", "_max_condition",
                         FieldKind::kScalar};
FieldRef g_condition{"engine.appc.subsystems", "ShipSubsystem", "_condition",
                     FieldKind::kScalar};
FieldRef g_disabled_percentage{"engine.appc.subsystems", "ShipSubsystem",
                               "_disabled_percentage", FieldKind::kScalar};

// What the stock property read needs, resolved once (held for good), or
// nullptr with the import's error (tried again next time).
struct PropertyFacts {
    PyObject* getattr_fn = nullptr;      // TGModelProperty.__dict__["__getattr__"]
    PyObject* field_value_fn = nullptr;  // TGModelProperty.__dict__["_field_value"]
    getattrofunc getattro = nullptr;     // TGModelProperty's tp_getattro
    PyObject* key = nullptr;             // ("MaxCondition", ())
    PyObject* get_max = nullptr;         // "GetMaxCondition", interned
    PyObject* getattr_name = nullptr;    // "__getattr__"
    PyObject* field_value = nullptr;     // "_field_value"
    PyObject* data = nullptr;            // "_data"
    TypeVerdicts verdicts{};

    bool ready() const { return key != nullptr; }
    void drop();
    int build();
};

// "GetMaxCondition", interned, or nullptr with MemoryError (tried again
// next time).
PyObject* get_max_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetMaxCondition");
}


}  // namespace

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

namespace {

void PropertyFacts::drop() {
    Py_CLEAR(getattr_fn);
    Py_CLEAR(field_value_fn);
    Py_CLEAR(key);
    Py_CLEAR(get_max);
    Py_CLEAR(getattr_name);
    Py_CLEAR(field_value);
    Py_CLEAR(data);
}

// The facts of TGModelProperty `cls` (its module's namespace `md`) into
// *out: 0, or -1 with an error (*out left empty).
int resolve_property_facts(PyObject* cls, PyObject* md, PropertyFacts* out) {
    PropertyFacts n;
    bool ok = PyType_Check(cls);
    if (!ok) PyErr_SetString(PyExc_TypeError, "condition getters: TGModelProperty is not a class");
    if (ok) ok = (n.getattr_fn = own_function(cls, md, "__getattr__",
                                              "TGModelProperty.__getattr__",
                                              "condition getters")) != nullptr;
    if (ok) ok = (n.field_value_fn = own_function(cls, md, "_field_value",
                                                  "TGModelProperty._field_value",
                                                  "condition getters")) != nullptr;
    if (ok) n.getattro = reinterpret_cast<PyTypeObject*>(cls)->tp_getattro;
    if (ok) ok = (n.get_max = Py_XNewRef(get_max_name())) != nullptr;
    if (ok) ok = (n.getattr_name = PyUnicode_InternFromString("__getattr__")) != nullptr;
    if (ok) ok = (n.field_value = PyUnicode_InternFromString("_field_value")) != nullptr;
    if (ok) ok = (n.data = PyUnicode_InternFromString("_data")) != nullptr;
    if (ok) {
        PyObject* empty = PyTuple_New(0);
        PyObject* field = empty ? PyUnicode_FromString("MaxCondition") : nullptr;
        n.key = field ? PyTuple_Pack(2, field, empty) : nullptr;
        Py_XDECREF(field);
        Py_XDECREF(empty);
        ok = n.key != nullptr;
    }
    if (!ok) {
        n.drop();
        return -1;
    }
    *out = n;
    return 0;
}

// The lazy resolve: TGModelProperty from its module.
int PropertyFacts::build() {
    PyObject* m = PyImport_ImportModule("engine.appc.properties");
    PyObject* cls = m ? attr_of(m, "TGModelProperty") : nullptr;
    const int rc = cls ? resolve_property_facts(cls, PyModule_GetDict(m), this) : -1;
    Py_XDECREF(cls);
    Py_XDECREF(m);
    return rc;
}

// The facts, held for good. Taken EAGERLY (our design): properties.py
// registers TGModelProperty right after its class body
// (c_getters.register_property_template -> condition_register_property),
// so the held __getattr__ / _field_value are the pristine ones, and a later
// patch is only ever seen as a per-type mismatch (the Python call).
LazyHolder<PropertyFacts> g_property_facts;

// The facts, or nullptr when they cannot be had: then the bag is never
// read in C and every property is asked through Python. NEVER raises: the
// resolve is not part of the body, so a failure of it (no registration
// and a lazy resolve that finds the functions already replaced, an import
// failure) clears the error it made itself and the caller makes the
// body's own call (Task 5 review fix 1). No error is pending on entry.
PropertyFacts* property_facts() {
    // The import may run Python that registers the facts meanwhile: then
    // those are kept (LazyHolder).
    PropertyFacts* f = g_property_facts.get();
    if (f == nullptr) PyErr_Clear();  // this resolve's own error, never the body's
    return f;
}


}  // namespace

// condition_register_property(cls) -> None: hold TGModelProperty's facts
// (properties.py, right after the class body). A second registration (a
// reload) replaces them and forgets every per-type verdict. Raises
// TypeError / SystemError when `cls` is not the engine's class.
PyObject* condition_register_property(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError,
                     "condition_register_property: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    PyObject* modname = PyObject_GetAttrString(cls, "__module__");
    PyObject* m = modname ? PyImport_GetModule(modname) : nullptr;
    Py_XDECREF(modname);
    if (m == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "condition_register_property: the class's module is not loaded");
        return nullptr;
    }
    PropertyFacts n;
    const int rc = resolve_property_facts(cls, PyModule_GetDict(m), &n);
    Py_DECREF(m);
    if (rc < 0) return nullptr;
    g_property_facts.held.drop();
    g_property_facts.held = n;
    Py_RETURN_NONE;
}

namespace {

// `prop.GetMaxCondition()` answered by the bag read: 1 with *pm (a new
// reference; nullptr with the dict lookup's error, which the body's try
// sees), 0 when the read is not provably the same, or the facts cannot be
// had (the caller makes the Python call; nothing observable ran).
int bag_max_condition(PyObject* prop, PyObject** pm) {
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked (as from_dict).
    (void)prop;
    (void)pm;
    return 0;
#else
    PropertyFacts* f = property_facts();
    if (f == nullptr) return 0;
    PyTypeObject* t = Py_TYPE(prop);
    const bool stock = f->verdicts.get(t, [f](PyTypeObject* x) {
        return x->tp_getattro == f->getattro &&
               _PyType_Lookup(x, getattribute_name()) == object_getattribute() &&
               _PyType_Lookup(x, f->get_max) == nullptr &&
               _PyType_Lookup(x, f->getattr_name) == f->getattr_fn &&
               _PyType_Lookup(x, f->field_value) == f->field_value_fn &&
               _PyType_Lookup(x, f->data) == nullptr;
    });
    if (!stock) return 0;
    // The instance dict, after the last point Python could run (the
    // resolve's import): str keys only, so these lookups run none.
    PyObject* d = k1_built_dict(prop);
    if (d == nullptr || !str_keys_only(d)) return 0;
    if (PyDict_GetItemWithError(d, f->get_max) != nullptr ||
        PyDict_GetItemWithError(d, f->field_value) != nullptr)
        return 0;
    PyObject* data = PyDict_GetItemWithError(d, f->data);
    if (data == nullptr || !PyDict_CheckExact(data)) return 0;
    // dict.get(key, None): the lookup a key's __eq__ may run is the body's
    // own (an exact dict's get cannot be replaced). Held across it.
    fast_hit(kFastBagRead);
    Py_INCREF(data);
    PyObject* v = PyDict_GetItemWithError(data, f->key);
    Py_XINCREF(v);
    const bool err = v == nullptr && PyErr_Occurred();
    Py_DECREF(data);
    *pm = err ? nullptr : (v ? v : Py_NewRef(Py_None));
    return 1;
#endif
}

// A value read for the body's arithmetic: a double where it is a float (a
// float row, or an exact float object), else the object (a new reference).
// Non-copyable owner of `obj`.
struct Num {
    PyObject* obj = nullptr;
    double d = 0.0;
    Num() = default;
    Num(const Num&) = delete;
    Num& operator=(const Num&) = delete;
    ~Num() { Py_XDECREF(obj); }
    bool is_double() const { return obj == nullptr; }
    // Takes `o` (a new reference): an exact float becomes its double.
    void take(PyObject* o) {
        if (PyFloat_CheckExact(o)) {
            d = PyFloat_AS_DOUBLE(o);
            Py_DECREF(o);
        } else {
            obj = o;
        }
    }
    // An exact float held as an object becomes its double (the result of
    // a call, kept as an object where its identity is the answer).
    void normalize() {
        if (obj != nullptr && PyFloat_CheckExact(obj)) {
            d = PyFloat_AS_DOUBLE(obj);
            Py_CLEAR(obj);
        }
    }
    // The value as a Python object, a new reference (nullptr: an error).
    PyObject* object() const { return obj ? Py_NewRef(obj) : PyFloat_FromDouble(d); }
};

// `self.<f>` (an OwnedScalar) into *out. 0, or -1 with an error.
int read_num(FieldRef& f, PyObject* self, Num* out) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(f, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1) {
        if (row.type == ScalarType::kFloat) {
            out->d = row.f;
            return 0;
        }
        obj = scalar_object(row);
        if (obj == nullptr) return -1;
    }
    out->take(obj);
    return 0;
}

// The body's constants, held: 0.0, 1.0 and the int 0.
struct CondConsts {
    PyObject* fzero = nullptr;
    PyObject* fone = nullptr;
    PyObject* izero = nullptr;

    bool ready() const { return izero != nullptr; }
    void drop() {
        Py_CLEAR(fzero);
        Py_CLEAR(fone);
        Py_CLEAR(izero);
    }
    int build() {
        fzero = PyFloat_FromDouble(0.0);
        fone = fzero ? PyFloat_FromDouble(1.0) : nullptr;
        izero = fone ? PyLong_FromLong(0) : nullptr;
        return ready() ? 0 : -1;
    }
};

const CondConsts* cond_consts() {
    static LazyHolder<CondConsts> c;
    return c.get();
}

// The truth of `a <op> b`, once: 1 / 0, -1 with an error. Two doubles
// compare in C (float.__richcmp__ of two floats; NaN compares false; a
// float against the int 0 is the same exact comparison); else Python's
// comparison and its truth.
int num_compare(const Num& a, const Num& b, int op) {
    if (a.is_double() && b.is_double()) {
        switch (op) {
            case Py_LE: return a.d <= b.d;
            case Py_LT: return a.d < b.d;
            case Py_GT: return a.d > b.d;
            default: break;
        }
    }
    PyObject* x = a.object();
    PyObject* y = x ? b.object() : nullptr;
    PyObject* c = y ? PyObject_RichCompare(x, y, op) : nullptr;
    Py_XDECREF(x);
    Py_XDECREF(y);
    if (c == nullptr) return -1;
    const int t = PyObject_IsTrue(c);
    Py_DECREF(c);
    return t;
}

// `a <op> k` for a held constant `k` (its double `kd`, its object `ko`):
// as num_compare, `ko` used as is for the object comparison.
int num_compare_const(const Num& a, double kd, PyObject* ko, int op) {
    if (a.is_double() && PyFloat_CheckExact(ko)) {
        Num k;
        k.d = kd;
        return num_compare(a, k, op);
    }
    if (a.is_double() && PyLong_CheckExact(ko) && op == Py_LE && kd == 0.0)
        return a.d <= 0.0;  // float <= int 0: exact (NaN false)
    PyObject* x = a.object();
    PyObject* c = x ? PyObject_RichCompare(x, ko, op) : nullptr;
    Py_XDECREF(x);
    if (c == nullptr) return -1;
    const int t = PyObject_IsTrue(c);
    Py_DECREF(c);
    return t;
}

// `a * b` / `a / b` into *out (Python's operator unless both are doubles;
// float division by zero raises as float.__truediv__). 0, or -1.
int num_binop(const Num& a, const Num& b, bool divide, Num* out) {
    if (a.is_double() && b.is_double()) {
        if (!divide) {
            out->d = a.d * b.d;
            return 0;
        }
        if (b.d == 0.0) {
            PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
            return -1;
        }
        out->d = a.d / b.d;
        return 0;
    }
    PyObject* x = a.object();
    PyObject* y = x ? b.object() : nullptr;
    PyObject* r = y ? (divide ? PyNumber_TrueDivide(x, y) : PyNumber_Multiply(x, y)) : nullptr;
    Py_XDECREF(x);
    Py_XDECREF(y);
    if (r == nullptr) return -1;
    out->take(r);
    return 0;
}

// The body of GetMaxCondition, its result in *out: an object (pm itself
// for an exact float pm, as `float(pm)` returns it; the dict's
// `_max_condition` as held) or the row's double. 0, or -1 with an error.
int max_condition(PyObject* self, Num* out) {
    PyObject* prop = owned_ref_object(g_property, self);
    if (prop == nullptr) return -1;
    if (prop != Py_None) {
        // try: pm = prop.GetMaxCondition() / except Exception: pm = None
        PyObject* pm = nullptr;
        if (bag_max_condition(prop, &pm) == 0) {
            PyObject* name = get_max_name();
            if (name == nullptr) {
                Py_DECREF(prop);
                return -1;
            }
            pm = PyObject_CallMethodNoArgs(prop, name);
        }
        Py_DECREF(prop);
        if (pm == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
            PyErr_Clear();
            pm = Py_NewRef(Py_None);
        }
        // if pm is not None and float(pm) > 0.0: return float(pm)
        if (pm != Py_None) {
            if (PyFloat_CheckExact(pm)) {
                // float(pm) is pm itself.
                if (PyFloat_AS_DOUBLE(pm) > 0.0) {
                    out->obj = pm;
                    return 0;
                }
            } else {
                // float(x) is PyNumber_Float(x) (float_new_impl; an exact
                // str goes to PyFloat_FromString either way), whose result
                // is an exact float (platform: 3.11+). Called twice, as the
                // body calls it twice.
                PyObject* f1 = PyNumber_Float(pm);
                if (f1 == nullptr) {
                    Py_DECREF(pm);
                    return -1;
                }
                const bool gt = PyFloat_AS_DOUBLE(f1) > 0.0;
                Py_DECREF(f1);
                if (gt) {
                    out->obj = PyNumber_Float(pm);
                    Py_DECREF(pm);
                    return out->obj ? 0 : -1;
                }
            }
        }
        Py_DECREF(pm);
    } else {
        Py_DECREF(prop);
    }
    // return self._max_condition
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(g_max_condition, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1 && row.type == ScalarType::kFloat) {
        out->d = row.f;
        return 0;
    }
    out->obj = r == 1 ? scalar_object(row) : obj;
    return out->obj ? 0 : -1;
}


}  // namespace

PyObject* get_max_condition(PyObject* self, PyObject*) {
    Num mx;
    if (max_condition(self, &mx) < 0) return nullptr;
    return mx.object();
}

namespace {

// Does `self.GetMaxCondition()` reach this very getter? Per type version.
TypeVerdicts g_own_max_verdicts{};

// `self.GetMaxCondition()` into *out: this getter's body directly where the
// call would reach it (reaches_fixed: the type resolves the name to this
// fixed getter, and the instance dict -- built, str-keyed -- lacks it),
// else the method call. 0, or -1.
int call_max_condition(PyObject* self, Num* out) {
    PyObject* name = get_max_name();
    if (name == nullptr) return -1;
    if (reaches_fixed(g_own_max_verdicts, self, name, "ShipSubsystem.GetMaxCondition")) {
        fast_hit(kFastOwnBody);
        if (max_condition(self, out) < 0) return -1;
        out->normalize();
        return 0;
    }
    // The instance dict's lookup raised. Unreachable (an exact-str key in a
    // str-keyed dict compares in C), and the Task 3/4 rule
    // (radius_value, planet_location).
    if (PyErr_Occurred()) return -1;
    PyObject* r = PyObject_CallMethodNoArgs(self, name);
    if (r == nullptr) return -1;
    out->take(r);
    return 0;
}


}  // namespace

// `mx = self.GetMaxCondition(); if mx <= 0: return 0.0; return max(0.0,
// min(1.0, self._condition / mx))`. min / max are the builtins' left fold
// over two items: min(a, b) is b when `b < a`, else a; max(a, b) is b when
// `b > a`, else a (PyObject_RichCompareBool(item, best, op)), so a NaN
// quotient reads 1.0.
PyObject* get_condition_percentage(PyObject* self, PyObject*) {
    const CondConsts* k = cond_consts();
    if (k == nullptr) return nullptr;
    Num mx;
    if (call_max_condition(self, &mx) < 0) return nullptr;
    const int le = num_compare_const(mx, 0.0, k->izero, Py_LE);
    if (le < 0) return nullptr;
    if (le) return PyFloat_FromDouble(0.0);
    Num cond;
    if (read_num(g_condition, self, &cond) < 0) return nullptr;
    Num q;
    if (num_binop(cond, mx, true, &q) < 0) return nullptr;
    if (q.is_double()) {
        const double lo = q.d < 1.0 ? q.d : 1.0;
        return PyFloat_FromDouble(lo > 0.0 ? lo : 0.0);
    }
    // min(1.0, q), then max(0.0, that), on objects.
    int lt = PyObject_RichCompareBool(q.obj, k->fone, Py_LT);
    if (lt < 0) return nullptr;
    PyObject* lo = lt ? q.obj : k->fone;
    const int gt = PyObject_RichCompareBool(lo, k->fzero, Py_GT);
    if (gt < 0) return nullptr;
    return Py_NewRef(gt ? lo : k->fzero);
}

// `if self._max_condition <= 0.0: return 0; threshold =
// self._disabled_percentage * self._max_condition; return 1 if
// self._condition <= threshold else 0`.
PyObject* is_disabled(PyObject* self, PyObject*) {
    const CondConsts* k = cond_consts();
    if (k == nullptr) return nullptr;
    Num m1;
    if (read_num(g_max_condition, self, &m1) < 0) return nullptr;
    const int le = num_compare_const(m1, 0.0, k->fzero, Py_LE);
    if (le < 0) return nullptr;
    if (le) return PyLong_FromLong(0);
    Num dp, m2, threshold, cond;
    if (read_num(g_disabled_percentage, self, &dp) < 0) return nullptr;
    if (read_num(g_max_condition, self, &m2) < 0) return nullptr;
    if (num_binop(dp, m2, false, &threshold) < 0) return nullptr;
    if (read_num(g_condition, self, &cond) < 0) return nullptr;
    const int dis = num_compare(cond, threshold, Py_LE);
    return dis < 0 ? nullptr : PyLong_FromLong(dis);
}

// ── The child getters (Stage 7b Task 2) ───────────────────────────────────
// ShipSubsystem.GetNumChildSubsystems / GetChildSubsystem (spec 2026-11-18
// §3.3; our design). `_children` is an OwnedRefList: its read is the row's
// ids as objects, a handle's row object (a collected one left out), a -2
// entry drawn from the `_children_unnamed` side list, and a tidy of the
// side list and the keep (OwnedRefList.__get__). The C path answers only
// where that read is provably the live members in row order and changes
// nothing: the type reads `_children` with the stock descriptor (owned_fast:
// object's __getattribute__, the descriptor's identity, a built str-keyed
// dict, an exact-int `_nslot`), the row read succeeds, no entry is -2, the
// dict holds no side list, and an empty row leaves no keep to tidy. Then
// GetNumChildSubsystems is the count of live members and
// GetChildSubsystem(i), for an exact int or a bool, the i-th live member
// (None out of range, as the body's `0 <= arg < len(children)`). Every
// other call -- a name, None, no argument, a keyword, any other type, a
// row-less or stale object, anything the read would decide -- calls the
// Python body subsystems.py registered (children_register), with the
// call's own arguments: the reference, so the answer is the body's.

namespace {

FieldRef g_children{"engine.appc.subsystems", "ShipSubsystem", "_children",
                    FieldKind::kRefList};

struct ChildBodies {
    PyObject* num = nullptr;    // subsystems._num_child_subsystems_body
    PyObject* child = nullptr;  // subsystems._child_subsystem_body
    PyObject* side = nullptr;   // "_children_unnamed" (interned)
    PyObject* keep = nullptr;   // "_children_keep" (interned)
};
ChildBodies g_child_bodies;  // held for good once registered

// The bodies, or nullptr with a SystemError (never registered: an import
// order bug, since subsystems.py registers right after the class body).
const ChildBodies* child_bodies() {
    if (g_child_bodies.num == nullptr) {
        PyErr_SetString(PyExc_SystemError,
                        "child getters: subsystems.py has not registered the bodies");
        return nullptr;
    }
    return &g_child_bodies;
}

// The live members' handles of `self`'s `_children` row in *ids: 1 when the
// C path answers (see above), 0 when the body must, -1 with an error.
int children_row(PyObject* self, const ChildBodies& b, std::vector<std::int64_t>* ids) {
    PyObject* d = nullptr;
    long long h = 0;
    const int r = owned_ref_list_row(g_children, self, &d, &h);
    if (r <= 0) return r;
    try {
        *ids = cb::mirror().get_ids(h, g_children.fid);
    } catch (const std::exception&) {
        return 0;  // a stale handle (the dict copy) or a mirror failure
    }
    for (const std::int64_t t : *ids)
        if (t == cb::kRefUnrepresentable) return 0;  // drawn from the side list
    // The dict is str-keyed only (owned_fast): these lookups run no Python.
    if (PyDict_GetItemWithError(d, b.side) != nullptr) return 0;  // the read tidies it
    if (PyErr_Occurred()) return -1;
    if (ids->empty()) {
        if (PyDict_GetItemWithError(d, b.keep) != nullptr) return 0;  // ditto
        if (PyErr_Occurred()) return -1;
    }
    fast_hit(kFastChildrenRow);
    return 1;
}

}  // namespace

// children_register(num_body, child_body) -> None (subsystems.py, right
// after the class body). A second registration replaces the first.
PyObject* children_register(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyCallable_Check(args[0]) || !PyCallable_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "children_register(num_body, child_body): two callables");
        return nullptr;
    }
    PyObject* side = PyUnicode_InternFromString("_children_unnamed");
    PyObject* keep = side ? PyUnicode_InternFromString("_children_keep") : nullptr;
    if (keep == nullptr) {
        Py_XDECREF(side);
        return nullptr;
    }
    ChildBodies old = g_child_bodies;
    g_child_bodies = ChildBodies{Py_NewRef(args[0]), Py_NewRef(args[1]), side, keep};
    Py_XDECREF(old.num);
    Py_XDECREF(old.child);
    Py_XDECREF(old.side);
    Py_XDECREF(old.keep);
    Py_RETURN_NONE;
}

// `return len(self._children)`.
PyObject* get_num_child_subsystems(PyObject* self, PyObject*) {
    const ChildBodies* b = child_bodies();
    if (b == nullptr) return nullptr;
    std::vector<std::int64_t> ids;
    const int r = children_row(self, *b, &ids);
    if (r < 0) return nullptr;
    if (r == 0) return PyObject_CallOneArg(b->num, self);
    Py_ssize_t n = 0;
    for (const std::int64_t t : ids)
        if (rowobj::borrowed(t) != nullptr) ++n;
    return PyLong_FromSsize_t(n);
}

// GetChildSubsystem(arg=None).
PyObject* get_child_subsystem(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames) {
    const ChildBodies* b = child_bodies();
    if (b == nullptr) return nullptr;
    if (kwnames == nullptr && nargs == 1 &&
        (PyLong_CheckExact(args[0]) || PyBool_Check(args[0]))) {
        std::vector<std::int64_t> ids;
        const int r = children_row(self, *b, &ids);
        if (r < 0) return nullptr;
        if (r == 1) {
            int overflow = 0;
            long long i = PyLong_AsLongLongAndOverflow(args[0], &overflow);
            if (i == -1 && PyErr_Occurred()) return nullptr;
            if (overflow != 0 || i < 0) Py_RETURN_NONE;  // out of range
            for (const std::int64_t t : ids) {
                PyObject* o = rowobj::borrowed(t);
                if (o == nullptr) continue;  // collected: not a member
                if (i == 0) return Py_NewRef(o);
                --i;
            }
            Py_RETURN_NONE;
        }
    }
    // The body, called as `body(self, *args, **kwargs)`.
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    std::vector<PyObject*> v(static_cast<std::size_t>(nargs + nkw + 1));
    v[0] = self;
    for (Py_ssize_t k = 0; k < nargs + nkw; ++k) v[static_cast<std::size_t>(k + 1)] = args[k];
    return PyObject_Vectorcall(b->child, v.data(), static_cast<std::size_t>(nargs + 1), kwnames);
}

}  // namespace dauntless::host::method_getters::detail

namespace dauntless::host::method_getters {

using namespace detail;

int read_velocity_field(PyObject* self, double xyz[3], PyObject** obj) {
    return owned_point(g_velocity, self, xyz, obj);
}

int read_acceleration_field(PyObject* self, std::vector<double>* vals, PyObject** obj) {
    return owned_opt_tuple(g_acceleration, self, vals, obj);
}

}  // namespace dauntless::host::method_getters
