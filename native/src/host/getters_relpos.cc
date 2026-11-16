// native/src/host/getters_relpos.cc -- ShipClass.GetRelativePositionInfo
// (Stage 4b Task 6); see method_getters.h. Split out of method_getters.cc
// (Stage 4d Task 6).
#include "getters_internal.h"

#include <structmember.h>  // PyMemberDef (the slot offsets, Task 6)

#include "dauntless/transform_store.h"

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>

namespace dauntless::host::method_getters::detail {

// ── GetRelativePositionInfo (Stage 4b Task 6) ─────────────────────────────
// ShipClass.GetRelativePositionInfo(target_vec), METH_O, exactly its deleted
// body (oracle_app_getters.py ShipClass_GetRelativePositionInfo):
//
//     loc = self.GetWorldLocation()
//     diff = TGPoint3(target_vec.x - loc.x, target_vec.y - loc.y,
//                     target_vec.z - loc.z)
//     distance = diff.Length()
//     if distance < 1e-9: return diff, 0.0, TGPoint3(0.0, 0.0, 0.0), 0.0
//     unit = TGPoint3(diff.x / distance, diff.y / distance, diff.z / distance)
//     forward = self.GetWorldRotation().GetCol(1)
//     cos_a = unit.x * forward.x + unit.y * forward.y + unit.z * forward.z
//     if cos_a > 1.0: cos_a = 1.0
//     elif cos_a < -1.0: cos_a = -1.0
//     return diff, distance, unit, math.acos(cos_a)
//
// Every step is the body's Python-level operation, in its order (the
// generic path: the method calls through LOAD_METHOD's lookup, the
// attribute reads, PyNumber_* arithmetic, rich comparisons and their truth,
// `TGPoint3` looked up in ships' globals at each use, LOAD_GLOBAL's way).
// Where C can prove a step's answer it computes it in doubles instead, with
// the same IEEE operations in the same order (file-local, -ffp-contract=off):
//
// * `self.GetWorldLocation()` / `self.GetWorldRotation()` reach the Task 2
//   store getters (the type resolves the name to that fixed descriptor,
//   found by its PyMethodDef, under object's __getattribute__, per type
//   version; the instance dict does not shadow it): the store is read
//   directly, no TGPoint3 / TGMatrix3 built. Else the method call.
// * A point's coordinates are its slots' doubles where it is an exact
//   TGPoint3 whose class is stock (below) and whose three slots hold exact
//   floats: `p.x` is then the slot's float. Same for TGMatrix3's m01 / m11
//   / m21, which `GetCol(1)` returns as a TGPoint3's x / y / z.
// * `TGPoint3(a, b, c)` with exact floats, the global being the registered
//   class and the class stock, is make_point (float() of an exact float is
//   that float); `diff.Length()` is sqrt((x*x + y*y) + z*z).
// * `math.acos` of a double in [-1, 1] or a NaN (the only values the clamp
//   lets through) is libm's acos, as math.acos's math_1 calls it (no error
//   possible). Elsewhere the held `math.acos` itself is called.
//
// "Stock" (our design, the brief's ruling) is a class fact decided per type
// version, never per call: TGPoint3's metatype is `type`, its tp_new is
// object's, its tp_init the one registered, its tp_getattro / tp_setattro
// the generic ones, and `__init__`, `Length`, `x`, `y`, `z` resolve to the
// members held at registration (math.py, right after both class bodies:
// c_getters.register_vector_templates -> relpos_register_vectors); for
// TGMatrix3, the generic tp_getattro and `GetCol`, `m01`, `m11`, `m21` held
// the same way. A later patch of any of them makes the type's verdict
// false: the generic path, which calls the patch. Without a registration
// there is no fast path (never an error). Held, not followed (the Appc
// contract, as Task 5's held helpers): the module globals INSIDE those
// engine methods (math.py's `_math`, `TGPoint3`, `float`), and the body's
// own `import math` / `_math.acos` lookup (the brief: libm's acos, as
// math.acos; the held `math.acos` in the generic path).

VecFacts g_vec;
namespace {

TypeVerdicts g_point_verdicts{};
TypeVerdicts g_matrix_verdicts{};

void drop_vec(VecFacts& v) {
    Py_CLEAR(v.point);
    Py_CLEAR(v.matrix);
    Py_CLEAR(v.init);
    Py_CLEAR(v.length);
    Py_CLEAR(v.get_col);
    Py_CLEAR(v.n_init);
    Py_CLEAR(v.n_length);
    Py_CLEAR(v.n_get_col);
    for (int k = 0; k < 3; ++k) {
        Py_CLEAR(v.xyz[k]);
        Py_CLEAR(v.col1[k]);
        Py_CLEAR(v.n_xyz[k]);
        Py_CLEAR(v.n_col1[k]);
    }
}

// Is TGPoint3 (`x`) still as registered? Per type version.
bool point_type_stock(PyTypeObject* x) {
    if (!Py_IS_TYPE(x, &PyType_Type) || x->tp_new != PyBaseObject_Type.tp_new ||
        x->tp_init != g_vec.point_init || x->tp_getattro != PyObject_GenericGetAttr ||
        x->tp_setattro != PyObject_GenericSetAttr)
        return false;
    if (_PyType_Lookup(x, g_vec.n_init) != g_vec.init ||
        _PyType_Lookup(x, g_vec.n_length) != g_vec.length)
        return false;
    for (int k = 0; k < 3; ++k)
        if (_PyType_Lookup(x, g_vec.n_xyz[k]) != g_vec.xyz[k]) return false;
    return true;
}

// Is TGMatrix3 (`x`) still as registered? Per type version.
bool matrix_type_stock(PyTypeObject* x) {
    if (x->tp_getattro != PyObject_GenericGetAttr ||
        _PyType_Lookup(x, g_vec.n_get_col) != g_vec.get_col)
        return false;
    for (int k = 0; k < 3; ++k)
        if (_PyType_Lookup(x, g_vec.n_col1[k]) != g_vec.col1[k]) return false;
    return true;
}


}  // namespace

bool point_stock() {
#if defined(Py_GIL_DISABLED)
    return false;  // platform: the verdict cache is unlocked (as from_dict)
#else
    return g_vec.point != nullptr && g_point_verdicts.get(g_vec.point, point_type_stock);
#endif
}

namespace {

// GetCol(1)'s answer is provable: TGMatrix3 stock, and the TGPoint3 it
// builds stock too.
bool col1_stock() {
    return g_vec.matrix != nullptr && point_stock() &&
           g_matrix_verdicts.get(g_vec.matrix, matrix_type_stock);
}

// The three object slots at `off` of `o` as doubles, when all hold exact
// floats. Reads no Python, sets no error.
bool slot_doubles(PyObject* o, const Py_ssize_t off[3], double v[3]) {
    char* base = reinterpret_cast<char*>(o);
    for (int k = 0; k < 3; ++k) {
        PyObject* f = *reinterpret_cast<PyObject**>(base + off[k]);
        if (f == nullptr || !PyFloat_CheckExact(f)) return false;
        v[k] = PyFloat_AS_DOUBLE(f);
    }
    return true;
}


}  // namespace

// `o.x`, `o.y`, `o.z` as doubles, where provably the slots' floats.
bool point_doubles(PyObject* o, double v[3]) {
    const bool have = g_vec.point != nullptr && Py_IS_TYPE(o, g_vec.point) && point_stock() &&
                      slot_doubles(o, g_vec.xyz_off, v);
    if (have) fast_hit(kFastPointDoubles);
    return have;
}

namespace {

// `m.GetCol(1)`'s x, y, z as doubles, where provably m01, m11, m21.
bool col1_doubles(PyObject* m, double v[3]) {
    return g_vec.matrix != nullptr && Py_IS_TYPE(m, g_vec.matrix) && col1_stock() &&
           slot_doubles(m, g_vec.col1_off, v);
}

// The member descriptor `name` in `t`'s own dict (a strong reference) and
// its offset, or nullptr with SystemError.
PyObject* own_member(PyTypeObject* t, const char* name, Py_ssize_t* off) {
    PyObject* d = PyDict_GetItemString(t->tp_dict, name);
    if (d == nullptr || !Py_IS_TYPE(d, &PyMemberDescr_Type)) {
        PyErr_Format(PyExc_SystemError, "relpos_register_vectors: %s.%s is not a slot",
                     t->tp_name, name);
        return nullptr;
    }
    *off = reinterpret_cast<PyMemberDescrObject*>(d)->d_member->offset;
    return Py_NewRef(d);
}


}  // namespace

// relpos_register_vectors(point_cls, matrix_cls) -> None: hold the members
// GetRelativePositionInfo's body reaches on TGPoint3 / TGMatrix3, which must
// be the classes point_register / matrix_register registered, pristine.
// A second registration (a reload) replaces them and forgets every verdict.
// Raises TypeError / SystemError otherwise (an import-time bug: loud).
PyObject* relpos_register_vectors(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "relpos_register_vectors(point_cls, matrix_cls) takes two classes");
        return nullptr;
    }
    auto* pt = reinterpret_cast<PyTypeObject*>(args[0]);
    auto* mt = reinterpret_cast<PyTypeObject*>(args[1]);
    if (pt != registered_point_type() || mt != registered_matrix_type()) {
        PyErr_SetString(PyExc_SystemError,
                        "relpos_register_vectors: not the registered TGPoint3 / TGMatrix3");
        return nullptr;
    }
    PyObject* modname = PyObject_GetAttrString(args[0], "__module__");
    PyObject* m = modname ? PyImport_GetModule(modname) : nullptr;
    Py_XDECREF(modname);
    if (m == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "relpos_register_vectors: the classes' module is not loaded");
        return nullptr;
    }
    PyObject* md = PyModule_GetDict(m);
    static const char* const kXyz[3] = {"x", "y", "z"};
    static const char* const kCol1[3] = {"m01", "m11", "m21"};
    const char* who = "relpos_register_vectors";
    VecFacts n;
    n.point = reinterpret_cast<PyTypeObject*>(Py_NewRef(args[0]));
    n.matrix = reinterpret_cast<PyTypeObject*>(Py_NewRef(args[1]));
    n.point_init = pt->tp_init;
    bool ok = (n.init = own_function(args[0], md, "__init__", "TGPoint3.__init__", who));
    if (ok) ok = (n.length = own_function(args[0], md, "Length", "TGPoint3.Length", who));
    if (ok) ok = (n.get_col = own_function(args[1], md, "GetCol", "TGMatrix3.GetCol", who));
    for (int k = 0; ok && k < 3; ++k) {
        ok = (n.xyz[k] = own_member(pt, kXyz[k], &n.xyz_off[k])) &&
             (n.col1[k] = own_member(mt, kCol1[k], &n.col1_off[k])) &&
             (n.n_xyz[k] = PyUnicode_InternFromString(kXyz[k])) &&
             (n.n_col1[k] = PyUnicode_InternFromString(kCol1[k]));
    }
    if (ok) ok = (n.n_init = PyUnicode_InternFromString("__init__")) &&
                 (n.n_length = PyUnicode_InternFromString("Length")) &&
                 (n.n_get_col = PyUnicode_InternFromString("GetCol"));
    Py_DECREF(m);
    if (!ok) {
        drop_vec(n);
        return nullptr;
    }
    drop_vec(g_vec);
    g_vec = n;
    g_point_verdicts = {};
    g_matrix_verdicts = {};
    // The pristine classes must pass their own checks, or the fast path
    // would never run: a layout or slot-function surprise is a bug.
    if (!point_type_stock(pt) || !matrix_type_stock(mt)) {
        drop_vec(g_vec);
        PyErr_SetString(PyExc_SystemError,
                        "relpos_register_vectors: TGPoint3 / TGMatrix3 are not plain classes");
        return nullptr;
    }
    Py_RETURN_NONE;
}

namespace {

// The getter's constants and ships' globals, held for good; nullptr with
// the import's error (tried again next time).
struct RelposConsts {
    PyObject* globals = nullptr;    // ships' namespace (the body's __globals__)
    PyObject* builtins = nullptr;   // the builtins its functions get
    PyObject* tgpoint3 = nullptr;   // "TGPoint3"
    PyObject* get_world_location = nullptr;
    PyObject* get_world_rotation = nullptr;
    PyObject* length = nullptr;     // "Length"
    PyObject* get_col = nullptr;    // "GetCol"
    PyObject* xyz[3] = {};          // "x", "y", "z"
    PyObject* tiny = nullptr;       // 1e-9
    PyObject* zero = nullptr;       // 0.0
    PyObject* one = nullptr;        // 1.0
    PyObject* minus_one = nullptr;  // -1.0
    PyObject* int_one = nullptr;    // 1 (GetCol's argument)
    PyObject* acos = nullptr;       // math.acos

    bool ready() const { return acos != nullptr; }
    void drop() {
        Py_CLEAR(globals);
        Py_CLEAR(builtins);
        Py_CLEAR(tgpoint3);
        Py_CLEAR(get_world_location);
        Py_CLEAR(get_world_rotation);
        Py_CLEAR(length);
        Py_CLEAR(get_col);
        for (PyObject*& o : xyz) Py_CLEAR(o);
        Py_CLEAR(tiny);
        Py_CLEAR(zero);
        Py_CLEAR(one);
        Py_CLEAR(minus_one);
        Py_CLEAR(int_one);
        Py_CLEAR(acos);
    }
    int build() {
        PyObject* ships = PyImport_ImportModule("engine.appc.ships");
        PyObject* math = ships ? PyImport_ImportModule("math") : nullptr;
        if (math != nullptr) {
            globals = Py_NewRef(PyModule_GetDict(ships));
            builtins = builtins_for(globals);
            static const char* const kXyz[3] = {"x", "y", "z"};
            (void)((tgpoint3 = PyUnicode_InternFromString("TGPoint3")) &&
                   (get_world_location = PyUnicode_InternFromString("GetWorldLocation")) &&
                   (get_world_rotation = PyUnicode_InternFromString("GetWorldRotation")) &&
                   (length = PyUnicode_InternFromString("Length")) &&
                   (get_col = PyUnicode_InternFromString("GetCol")) &&
                   (xyz[0] = PyUnicode_InternFromString(kXyz[0])) &&
                   (xyz[1] = PyUnicode_InternFromString(kXyz[1])) &&
                   (xyz[2] = PyUnicode_InternFromString(kXyz[2])) &&
                   (tiny = PyFloat_FromDouble(1e-9)) && (zero = PyFloat_FromDouble(0.0)) &&
                   (one = PyFloat_FromDouble(1.0)) && (minus_one = PyFloat_FromDouble(-1.0)) &&
                   (int_one = PyLong_FromLong(1)) &&
                   (acos = PyObject_GetAttrString(math, "acos")));
        }
        Py_XDECREF(math);
        Py_XDECREF(ships);
        return ready() ? 0 : -1;
    }
};

const RelposConsts* relpos_consts() {
    static LazyHolder<RelposConsts> c;
    return c.get();
}


}  // namespace

TypeVerdicts g_loc_verdicts{};
namespace {

TypeVerdicts g_rot_verdicts{};

// A point the body reads: its doubles where provable, else (or also) the
// object.
struct Pt {
    Own obj;
    double v[3] = {0.0, 0.0, 0.0};
    bool have = false;
    // The object, built from the doubles if there is none yet (exactly what
    // the store getter / stock GetCol would have returned). 0, or -1.
    int materialize() {
        if (obj) return 0;
        obj.reset(make_point_nothrow(v[0], v[1], v[2]));
        return obj ? 0 : -1;
    }
};

// `loc = self.GetWorldLocation()`. 0, or -1 with the error. Only a store
// read (no object any Python can reach) leaves doubles; an object's
// coordinates are read by the caller where the body reads them.
int relpos_location(PyObject* self, const RelposConsts& k, Pt* out) {
    if (reaches_fixed(g_loc_verdicts, self, k.get_world_location,
                      "ObjectClass.GetWorldLocation")) {
        PyObject* x = read_xform(self);
        if (x == nullptr) return -1;
        std::uint32_t i, g;
        if (!exact_handle(x, &i, &g)) {
            out->obj.reset(store_position_x(x));  // the store getter's own way
        } else {
            Py_DECREF(x);
            fast_hit(kFastStoreRead);
            try {
                const std::array<double, 3> p = dauntless::transform_store().position(i, g);
                out->v[0] = p[0];
                out->v[1] = p[1];
                out->v[2] = p[2];
            } catch (const std::exception& e) {
                store_failed(e);
                return -1;
            }
            // No TGPoint3 registered: the store getter raises here, at the
            // call (make_point's RuntimeError), not later.
            if (registered_point_type() == nullptr) return out->materialize();
            out->have = true;
            return 0;
        }
    } else {
        out->obj.reset(PyObject_CallMethodNoArgs(self, k.get_world_location));
    }
    return out->obj ? 0 : -1;
}

// `forward = self.GetWorldRotation().GetCol(1)`. 0, or -1 with the error.
int relpos_forward(PyObject* self, const RelposConsts& k, Pt* out) {
    Own rot;
    if (reaches_fixed(g_rot_verdicts, self, k.get_world_rotation,
                      "ObjectClass.GetWorldRotation")) {
        PyObject* x = read_xform(self);
        if (x == nullptr) return -1;
        std::uint32_t i, g;
        if (!exact_handle(x, &i, &g)) {
            rot.reset(store_rotation_x(x));  // the store getter's own way
        } else {
            Py_DECREF(x);
            fast_hit(kFastStoreRead);
            double m[9];
            try {
                const std::array<double, 9> r = dauntless::transform_store().rotation(i, g);
                std::memcpy(m, r.data(), sizeof m);
            } catch (const std::exception& e) {
                store_failed(e);
                return -1;
            }
            if (col1_stock()) {  // make_matrix(m).GetCol(1): m01, m11, m21
                out->v[0] = m[1];
                out->v[1] = m[4];
                out->v[2] = m[7];
                out->have = true;
                return 0;
            }
            rot.reset(make_matrix(m));
        }
    } else {
        rot.reset(PyObject_CallMethodNoArgs(self, k.get_world_rotation));
    }
    if (!rot) return -1;
    if (col1_doubles(rot.p, out->v)) {
        out->have = true;
        return 0;
    }
    out->obj.reset(PyObject_CallMethodOneArg(rot.p, k.get_col, k.int_one));
    if (!out->obj) return -1;
    out->have = point_doubles(out->obj.p, out->v);
    return 0;
}

// `ships.TGPoint3(a, b, c)`, the global looked up now (LOAD_GLOBAL).
PyObject* relpos_new_point(const RelposConsts& k, PyObject* a, PyObject* b, PyObject* c) {
    Own cls(load_global(k.globals, k.builtins, k.tgpoint3));
    if (!cls) return nullptr;
    return PyObject_CallFunctionObjArgs(cls.p, a, b, c, nullptr);
}

// `bool(a <op> b)`, as COMPARE_OP then a conditional jump. 1 / 0 / -1.
int relpos_test(PyObject* a, PyObject* b, int op) {
    Own r(PyObject_RichCompare(a, b, op));
    return r ? PyObject_IsTrue(r.p) : -1;
}

// `a.<n> <op> b.<n>` for PyNumber_* `op`: a new reference, or nullptr.
PyObject* relpos_attr_op(PyObject* a, PyObject* b, PyObject* n,
                         PyObject* (*op)(PyObject*, PyObject*)) {
    Own x(PyObject_GetAttr(a, n));
    if (!x) return nullptr;
    Own y(PyObject_GetAttr(b, n));
    if (!y) return nullptr;
    return op(x.p, y.p);
}


}  // namespace

PyObject* get_relative_position_info(PyObject* self, PyObject* target) {
    const RelposConsts* k = relpos_consts();
    if (k == nullptr) return nullptr;
    Pt loc;
    if (relpos_location(self, *k, &loc) < 0) return nullptr;
    // `TGPoint3` is looked up after the call, as the body's LOAD_GLOBAL.
    Own cls(load_global(k->globals, k->builtins, k->tgpoint3));
    if (!cls) return nullptr;
    // Every coordinate read as a double is read where the body reads it,
    // after any step that can run Python (the lookup above can: a colliding
    // key's __eq__); here loc's, beside the target's (Task 6 review fix).
    if (loc.obj) loc.have = point_doubles(loc.obj.p, loc.v);
    Own diff, distance, unit;
    double u[3];
    double t[3];
    if (cls.p == reinterpret_cast<PyObject*>(g_vec.point) && loc.have &&
        point_doubles(target, t)) {
        // All doubles: point_doubles(target) proved the class stock, so
        // loc.x, TGPoint3(...), diff.Length() and diff.x are the plain
        // float operations below.
        fast_hit(kFastRelposDoubles);
        const double d[3] = {t[0] - loc.v[0], t[1] - loc.v[1], t[2] - loc.v[2]};
        const double dist = std::sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
        diff.reset(make_point_nothrow(d[0], d[1], d[2]));
        if (!diff) return nullptr;
        if (dist < 1e-9) {
            PyObject* zero = make_point_nothrow(0.0, 0.0, 0.0);
            if (zero == nullptr) return nullptr;
            return Py_BuildValue("(OONO)", diff.p, k->zero, zero, k->zero);
        }
        u[0] = d[0] / dist;
        u[1] = d[1] / dist;
        u[2] = d[2] / dist;
        unit.reset(make_point_nothrow(u[0], u[1], u[2]));
        if (!unit) return nullptr;
        distance.reset(PyFloat_FromDouble(dist));
        if (!distance) return nullptr;
    } else {
        if (loc.materialize() < 0) return nullptr;
        Own c[3];
        for (int i = 0; i < 3; ++i) {
            c[i].reset(relpos_attr_op(target, loc.obj.p, k->xyz[i], PyNumber_Subtract));
            if (!c[i]) return nullptr;
        }
        diff.reset(PyObject_CallFunctionObjArgs(cls.p, c[0].p, c[1].p, c[2].p, nullptr));
        if (!diff) return nullptr;
        distance.reset(PyObject_CallMethodNoArgs(diff.p, k->length));
        if (!distance) return nullptr;
        const int near = relpos_test(distance.p, k->tiny, Py_LT);
        if (near < 0) return nullptr;
        if (near) {
            PyObject* zero = relpos_new_point(*k, k->zero, k->zero, k->zero);
            if (zero == nullptr) return nullptr;
            return Py_BuildValue("(OONO)", diff.p, k->zero, zero, k->zero);
        }
        Own cls3(load_global(k->globals, k->builtins, k->tgpoint3));
        if (!cls3) return nullptr;
        Own q[3];
        for (int i = 0; i < 3; ++i) {
            Own a(PyObject_GetAttr(diff.p, k->xyz[i]));
            if (!a) return nullptr;
            q[i].reset(PyNumber_TrueDivide(a.p, distance.p));
            if (!q[i]) return nullptr;
        }
        unit.reset(PyObject_CallFunctionObjArgs(cls3.p, q[0].p, q[1].p, q[2].p, nullptr));
        if (!unit) return nullptr;
    }
    Pt fwd;
    if (relpos_forward(self, *k, &fwd) < 0) return nullptr;
    // unit.x / .y / .z are read AFTER GetWorldRotation().GetCol(1), as the
    // body reads them: that call can run Python which moves a unit it can
    // reach (a factory global keeping its points) or patches TGPoint3
    // (Task 6 review fix). Re-read in both branches.
    const bool have_u = point_doubles(unit.p, u);
    PyObject* angle = nullptr;
    if (have_u && fwd.have) {
        double cos_a = u[0] * fwd.v[0] + u[1] * fwd.v[1] + u[2] * fwd.v[2];
        if (cos_a > 1.0)
            cos_a = 1.0;
        else if (cos_a < -1.0)
            cos_a = -1.0;
        angle = PyFloat_FromDouble(std::acos(cos_a));
    } else {
        if (fwd.materialize() < 0) return nullptr;
        Own a(relpos_attr_op(unit.p, fwd.obj.p, k->xyz[0], PyNumber_Multiply));
        if (!a) return nullptr;
        Own b(relpos_attr_op(unit.p, fwd.obj.p, k->xyz[1], PyNumber_Multiply));
        if (!b) return nullptr;
        Own s(PyNumber_Add(a.p, b.p));
        if (!s) return nullptr;
        Own c(relpos_attr_op(unit.p, fwd.obj.p, k->xyz[2], PyNumber_Multiply));
        if (!c) return nullptr;
        Own cos_a(PyNumber_Add(s.p, c.p));
        if (!cos_a) return nullptr;
        const int above = relpos_test(cos_a.p, k->one, Py_GT);
        if (above < 0) return nullptr;
        if (above) {
            cos_a.reset(Py_NewRef(k->one));
        } else {
            const int below = relpos_test(cos_a.p, k->minus_one, Py_LT);
            if (below < 0) return nullptr;
            if (below) cos_a.reset(Py_NewRef(k->minus_one));
        }
        angle = PyObject_CallOneArg(k->acos, cos_a.p);
    }
    if (angle == nullptr) return nullptr;
    return Py_BuildValue("(OOON)", diff.p, distance.p, unit.p, angle);
}

}  // namespace dauntless::host::method_getters::detail
