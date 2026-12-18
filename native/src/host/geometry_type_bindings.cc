// native/src/host/geometry_type_bindings.cc -- see geometry_type_bindings.h.
//
// The geometry and type family, moved out of host_bindings.cc unchanged (C
// runtime phase 2 hygiene, Task 3 slice 3.3): the TGPoint3 and TGMatrix3
// constructors (make_point, make_matrix and their registrations),
// transform_point, point_copy and the benchmark-only point bindings,
// IsTypeOf (`istype`), and the Python-exact math test bindings. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not.
#include "geometry_type_bindings.h"

#include <Python.h>
#include <structmember.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <new>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include "app_rows.h"           // make_matrix, make_point_nothrow, registered_*_type
#include "cxx_errors.h"         // THE GUARD: every raw entry registered through it
#include "getters_internal.h"   // method_getters::detail::transform_point
#include "is_type_of.h"         // dauntless::host::istype
#include "dauntless/combat/nebula_density.h"
#include "dauntless/combat/profile_eval.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/transform_store.h"

namespace py = pybind11;
namespace cxx_errors = ::dauntless::host::cxx_errors;

// benchmark-only (phase 6 B0): the TGPoint3 class bench_new_point builds.
// Intentionally leaked (never destroyed): a static py::object destructing at
// interpreter shutdown would touch a finalized interpreter.
static py::object& bench_point_class() {
    static py::object* cls = new py::object();
    return *cls;
}

// ── The native TGPoint3 constructor (phase 6 AI part 3, task 1) ────────────
// engine.appc.math.TGPoint3 is a __slots__ class: three PyObject* members at
// fixed offsets after the object header. make_point allocates one with the
// type's own tp_alloc (what object.__new__ calls: GC-tracked, zeroed, no
// dict or weaklist) and writes three fresh floats at those offsets, so no
// __init__ runs and the result is bit-identical to TGPoint3(x, y, z). The
// offsets are read ONCE from the slot descriptors at point_register; a class
// of any other layout is refused there, and make_point throws until one is
// registered. Intentionally leaked state (no destructor at shutdown).
struct PointLayout {
    PyTypeObject* type = nullptr;
    Py_ssize_t off[3] = {0, 0, 0};
};
static PointLayout& point_layout() {
    static PointLayout* l = new PointLayout();
    return *l;
}

// make_point's C-way twin (Stage 4b; app_rows.h): a new reference, or
// nullptr with an error set (RuntimeError when no type is registered, as
// make_matrix; MemoryError). For raw C callers (the C method getters), which
// must not let a C++ exception escape into CPython. Our design.
PyObject* make_point_nothrow(double x, double y, double z) {
    const PointLayout& l = point_layout();
    if (!l.type) {
        PyErr_SetString(PyExc_RuntimeError, "make_point: no TGPoint3 registered");
        return nullptr;
    }
    PyObject* fx = PyFloat_FromDouble(x);
    PyObject* fy = fx ? PyFloat_FromDouble(y) : nullptr;
    PyObject* fz = fy ? PyFloat_FromDouble(z) : nullptr;
    PyObject* obj = fz ? l.type->tp_alloc(l.type, 0) : nullptr;
    if (!obj) {
        Py_XDECREF(fx);
        Py_XDECREF(fy);
        Py_XDECREF(fz);
        if (!PyErr_Occurred()) PyErr_NoMemory();
        return nullptr;
    }
    char* base = reinterpret_cast<char*>(obj);
    *reinterpret_cast<PyObject**>(base + l.off[0]) = fx;
    *reinterpret_cast<PyObject**>(base + l.off[1]) = fy;
    *reinterpret_cast<PyObject**>(base + l.off[2]) = fz;
    return obj;
}

// The class make_point_nothrow builds (app_rows.h), or nullptr before
// point_register. Borrowed: the layout holds it.
PyTypeObject* registered_point_type() { return point_layout().type; }

// New reference. Throws std::runtime_error (pybind: RuntimeError) when no
// type is registered; a Python error from allocation becomes error_already_set.
static PyObject* make_point(double x, double y, double z) {
    if (!point_layout().type)
        throw std::runtime_error("make_point: no TGPoint3 registered");
    PyObject* obj = make_point_nothrow(x, y, z);
    if (!obj) throw py::error_already_set();
    return obj;
}

// The checks point_register and matrix_register share: `cls` is a plain
// engine.appc.math __slots__ class whose slots are exactly `names`, in
// order, each a writable object member inside the object, with no dict,
// weaklist, base class, own __new__ or extra size. Fills `off` with the
// slot offsets; throws ValueError("<who>: <why>") otherwise.
static void check_slots_layout(py::object cls, const char* who,
                               const char* const* names, std::size_t n,
                               Py_ssize_t* off) {
    auto bad = [who](const std::string& why) {
        throw py::value_error(std::string(who) + ": " + why);
    };
    if (!PyType_Check(cls.ptr())) bad("not a class");
    auto* t = reinterpret_cast<PyTypeObject*>(cls.ptr());
    py::dict d = py::reinterpret_borrow<py::dict>(t->tp_dict);
    if (!d.contains("__slots__")) bad("no __slots__");
    py::tuple want(n);
    std::string shown = "(";
    for (std::size_t i = 0; i < n; ++i) {
        want[i] = py::str(names[i]);
        shown += std::string(i ? ", '" : "'") + names[i] + "'";
    }
    shown += ")";
    if (!py::reinterpret_borrow<py::object>(d["__slots__"]).equal(want))
        bad("__slots__ is not " + shown);
    if (d.contains("__new__")) bad("defines __new__");
    if (!d.contains("__init__")) bad("no __init__");
    py::object init = d["__init__"];
    if (!py::hasattr(init, "__module__") ||
        py::str(init.attr("__module__")).cast<std::string>() !=
            "engine.appc.math")
        bad("__init__ is not the engine's");
    if (t->tp_new != PyBaseObject_Type.tp_new) bad("custom tp_new");
    if (t->tp_dictoffset != 0 || t->tp_weaklistoffset != 0)
        bad("has a dict or weaklist");
    if (t->tp_base != &PyBaseObject_Type) bad("has a base class");
    if (t->tp_basicsize !=
        static_cast<Py_ssize_t>(sizeof(PyObject) + n * sizeof(PyObject*)))
        bad("unexpected object size");
    for (std::size_t i = 0; i < n; ++i) {
        PyObject* desc = PyDict_GetItemString(t->tp_dict, names[i]);
        if (!desc || !PyObject_TypeCheck(desc, &PyMemberDescr_Type))
            bad("slot is not a member descriptor");
        PyMemberDef* m = reinterpret_cast<PyMemberDescrObject*>(desc)->d_member;
        if (m->type != T_OBJECT_EX || (m->flags & READONLY))
            bad("slot is not a writable object member");
        if (m->offset < static_cast<Py_ssize_t>(sizeof(PyObject)) ||
            m->offset + static_cast<Py_ssize_t>(sizeof(PyObject*)) >
                t->tp_basicsize)
            bad("slot offset out of range");
        off[i] = m->offset;
    }
}

static void point_register_impl(py::object cls) {
    static const char* const names[3] = {"x", "y", "z"};
    PointLayout fresh;
    check_slots_layout(cls, "point_register", names, 3, fresh.off);
    fresh.type = reinterpret_cast<PyTypeObject*>(cls.ptr());
    // Hold the class: the cache keeps a raw pointer.
    Py_INCREF(cls.ptr());
    PointLayout& l = point_layout();
    if (l.type) Py_DECREF(reinterpret_cast<PyObject*>(l.type));
    l = fresh;
}

// ── The native TGMatrix3 constructor (native App layer Stage 4b) ──────────
// make_point's twin for engine.appc.math.TGMatrix3: nine PyObject* slots,
// m00..m22 row-major, checked once at matrix_register (the same checks).
// make_matrix (app_rows.h) allocates with the type's own tp_alloc and writes
// nine fresh floats, so no __init__ runs and the result is bit-identical to
// TGMatrix3() + set_from_tuple (whose float() of a float is that float).
// Unlike make_point it reports failure the C way (nullptr, error set): its
// callers are raw C functions (the C method getters). Intentionally leaked
// state (no destructor at shutdown).
struct MatrixLayout {
    PyTypeObject* type = nullptr;
    Py_ssize_t off[9] = {};
};
static MatrixLayout& matrix_layout() {
    static MatrixLayout* l = new MatrixLayout();
    return *l;
}

PyObject* make_matrix(const double m[9]) {
    const MatrixLayout& l = matrix_layout();
    if (!l.type) {
        PyErr_SetString(PyExc_RuntimeError, "make_matrix: no TGMatrix3 registered");
        return nullptr;
    }
    PyObject* f[9] = {};
    for (int i = 0; i < 9; ++i) {
        f[i] = PyFloat_FromDouble(m[i]);
        if (f[i] == nullptr) {
            for (int j = 0; j < i; ++j) Py_DECREF(f[j]);
            return nullptr;
        }
    }
    PyObject* obj = l.type->tp_alloc(l.type, 0);
    if (obj == nullptr) {
        for (PyObject* v : f) Py_DECREF(v);
        if (!PyErr_Occurred()) PyErr_NoMemory();
        return nullptr;
    }
    char* base = reinterpret_cast<char*>(obj);
    for (int i = 0; i < 9; ++i)
        *reinterpret_cast<PyObject**>(base + l.off[i]) = f[i];
    return obj;
}

// The class make_matrix builds (app_rows.h), or nullptr before
// matrix_register. Borrowed: the layout holds it.
PyTypeObject* registered_matrix_type() { return matrix_layout().type; }

static void matrix_register_impl(py::object cls) {
    static const char* const names[9] = {"m00", "m01", "m02", "m10", "m11",
                                         "m12", "m20", "m21", "m22"};
    MatrixLayout fresh;
    check_slots_layout(cls, "matrix_register", names, 9, fresh.off);
    fresh.type = reinterpret_cast<PyTypeObject*>(cls.ptr());
    // Hold the class: the cache keeps a raw pointer.
    Py_INCREF(cls.ptr());
    MatrixLayout& l = matrix_layout();
    if (l.type) Py_DECREF(reinterpret_cast<PyObject*>(l.type));
    l = fresh;
}

// benchmark-only: a raw METH_FASTCALL (i, g) -> make_point(store position).
static PyObject* bench_slots_point_fn(PyObject*, PyObject* const* args,
                                      Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "bench_slots_point(i, g)");
        return nullptr;
    }
    const unsigned long i = PyLong_AsUnsignedLong(args[0]);
    const unsigned long g = PyLong_AsUnsignedLong(args[1]);
    if (PyErr_Occurred()) return nullptr;
    try {
        const auto p = dauntless::transform_store().position(
            static_cast<std::uint32_t>(i), static_cast<std::uint32_t>(g));
        return make_point(p[0], p[1], p[2]);
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_ValueError, e.what());
        return nullptr;
    }
}
static PyMethodDef g_bench_slots_def = {
    "bench_slots_point",
    cxx_errors::meth<&bench_slots_point_fn>(),
    METH_FASTCALL, "bench_slots_point(i, g): make_point(store position)."};

// transform_point(index, generation): the stored position as a fresh TGPoint3
// (ObjectClass.GetWorldLocation / GetTranslate). Raw METH_FASTCALL. A stale
// handle raises RuntimeError(what) and a non-integer argument TypeError, the
// two types the Python wrapper turns into StaleHandleError.
static PyObject* transform_point_fn(PyObject*, PyObject* const* args,
                                    Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "transform_point(index, generation)");
        return nullptr;
    }
    // Handles are uint32 like the pybind path: outside [0, 2^32) is a TypeError.
    long long v[2];
    for (int k = 0; k < 2; ++k) {
        v[k] = PyLong_AsLongLong(args[k]);
        if (v[k] == -1 && PyErr_Occurred()) {
            if (PyErr_ExceptionMatches(PyExc_OverflowError)) {
                PyErr_Clear();
                PyErr_SetString(PyExc_TypeError,
                                "transform_point: handle out of uint32 range");
            }
            return nullptr;
        }
        if (v[k] < 0 || v[k] > 0xFFFFFFFFLL) {
            PyErr_SetString(PyExc_TypeError,
                            "transform_point: handle out of uint32 range");
            return nullptr;
        }
    }
    std::array<double, 3> p;
    try {
        p = dauntless::transform_store().position(
            static_cast<std::uint32_t>(v[0]), static_cast<std::uint32_t>(v[1]));
    } catch (const dauntless::StaleHandle& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
    try {
        return make_point(p[0], p[1], p[2]);
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        // Not a stale handle: a missing TGPoint3 registration must not be
        // reported as one.
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
}
static PyMethodDef g_transform_point_def = {
    "transform_point",
    cxx_errors::meth<&transform_point_fn>(),
    METH_FASTCALL, "transform_point(index, generation): a fresh TGPoint3."};

// getters_internal.h: the body for the store getters (checkpoint A sweep
// A8c-3, H13).
PyObject* dauntless::host::method_getters::detail::transform_point(PyObject* const* args,
                                                                   Py_ssize_t nargs) {
    return transform_point_fn(nullptr, args, nargs);
}

// point_copy(p): a fresh TGPoint3 equal to TGPoint3(p.x, p.y, p.z). For an
// exact registered TGPoint3 whose three slots hold floats the values are read
// from the slots; anything else (a subclass, a stand-in, an int or str
// component) reads x, y, z by attribute, then float()s each, in the order and
// with the errors of the Python constructor. Raw METH_FASTCALL.
static PyObject* point_copy_fn(PyObject*, PyObject* const* args,
                               Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "point_copy(p)");
        return nullptr;
    }
    PyObject* p = args[0];
    try {
        const PointLayout& l = point_layout();
        if (l.type && Py_TYPE(p) == l.type) {
            const char* base = reinterpret_cast<const char*>(p);
            PyObject* s[3];
            bool ok = true;
            for (int i = 0; i < 3; ++i) {
                s[i] = *reinterpret_cast<PyObject* const*>(base + l.off[i]);
                if (!s[i] || !PyFloat_CheckExact(s[i])) ok = false;
            }
            if (ok)
                return make_point(PyFloat_AS_DOUBLE(s[0]),
                                  PyFloat_AS_DOUBLE(s[1]),
                                  PyFloat_AS_DOUBLE(s[2]));
        }
        // Owned, released on every path (make_point may throw).
        struct Own3 {
            PyObject* a[3] = {nullptr, nullptr, nullptr};
            ~Own3() {
                for (PyObject* o : a) Py_XDECREF(o);
            }
        } own3;
        PyObject** a = own3.a;
        static const char* names[3] = {"x", "y", "z"};
        PyObject* out = nullptr;
        int i = 0;
        for (; i < 3; ++i) {
            a[i] = PyObject_GetAttrString(p, names[i]);
            if (!a[i]) break;
        }
        double d[3];
        if (i == 3) {
            int k = 0;
            for (; k < 3; ++k) {
                PyObject* f = PyObject_CallOneArg(
                    reinterpret_cast<PyObject*>(&PyFloat_Type), a[k]);
                if (!f) break;
                d[k] = PyFloat_AS_DOUBLE(f);
                Py_DECREF(f);
            }
            if (k == 3) out = make_point(d[0], d[1], d[2]);
        }
        return out;
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
}
static PyMethodDef g_point_copy_def = {
    "point_copy",
    cxx_errors::meth<&point_copy_fn>(),
    METH_FASTCALL, "point_copy(p): a fresh TGPoint3 copy of p."};

// ── IsTypeOf, answered natively (engine/appc/objects.py, subsystems.py) ─────
// Two stock bodies, each one call from its Python function; the answers are
// the Python bodies' (int 0/1, the same exceptions).
//  * is_type_of(obj, cls, cache): ObjectClass.IsTypeOf. `cache` is the
//    Python module's own memo dict (objects._ISTYPEOF_CACHE), keyed
//    (type(obj), cls) and emptied when object_types._GENERATION moves, as the
//    Python body did. A cls that is not an exact int or a type takes the
//    uncached resolve_class path.
//  * subsystem_is_type_of(obj, cls): ShipSubsystem.IsTypeOf. The mapping is
//    subsystem_types.subsystem_class_for_ct, registered by that module at
//    import (subsystem_class_for_ct_register, right after the def) and held:
//    a patch of it, before or after the first call, is not followed (engine
//    code; the Appc contract and the held-capture rule, Stage 4b spec
//    2026-11-15 §2.2, our design). Its answer is memoised
//    here only for an exact-int cls, and only against the table object that
//    was cached when it was memoised (subsystem_types._CT_TABLE_CACHE, a
//    tuple built once: a replaced table empties the memo). The isinstance
//    test runs every call.
namespace istype {
namespace {

struct Host {
    PyObject* object_types;     // engine.appc.object_types
    PyObject* s_GENERATION;
    PyObject* s_resolve_class;
    PyObject* subsystem_types;  // engine.appc.subsystem_types
    PyObject* s_table;          // "_CT_TABLE_CACHE"
    PyObject* ct_memo;          // int tag -> class / tuple / None
    PyObject* table_seen;       // the table the memo belongs to (held)
    PyObject* zero;
    PyObject* one;
    long long gen_seen;
};

// subsystem_types.subsystem_class_for_ct as that module registered it at
// import (held for good; nullptr until then). Kept outside Host: the
// registration runs inside Host's own first import of subsystem_types.
PyObject* g_class_for_ct = nullptr;

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        auto need = [](PyObject* o) {
            if (o == nullptr) throw py::error_already_set();
            return o;
        };
        p->object_types = need(PyImport_ImportModule("engine.appc.object_types"));
        p->s_GENERATION = need(PyUnicode_InternFromString("_GENERATION"));
        p->s_resolve_class = need(PyUnicode_InternFromString("resolve_class"));
        p->subsystem_types = need(PyImport_ImportModule("engine.appc.subsystem_types"));
        p->s_table = need(PyUnicode_InternFromString("_CT_TABLE_CACHE"));
        p->ct_memo = need(PyDict_New());
        p->zero = need(PyLong_FromLong(0));
        p->one = need(PyLong_FromLong(1));
        p->table_seen = nullptr;
        p->gen_seen = -1;
        return p;
    }();
    return *h;
}

PyObject* verdict(int r) {
    PyObject* v = r ? host().one : host().zero;
    Py_INCREF(v);
    return v;
}

// `1 if isinstance(c, type) and isinstance(obj, c) else 0`, c from resolve_class.
PyObject* resolved_verdict(PyObject* obj, PyObject* cls) {
    auto& h = host();
    PyObject* c = PyObject_CallMethodOneArg(h.object_types, h.s_resolve_class, cls);
    if (c == nullptr) return nullptr;
    int r = 0;
    if (PyType_Check(c)) {
        r = PyObject_IsInstance(obj, c);
        if (r < 0) {
            Py_DECREF(c);
            return nullptr;
        }
    }
    Py_DECREF(c);
    return verdict(r);
}

PyObject* object_is_type_of(PyObject* obj, PyObject* cls, PyObject* cache) {
    auto& h = host();
    if (!PyLong_CheckExact(cls) && !PyType_Check(cls)) return resolved_verdict(obj, cls);
    PyObject* g = PyObject_GetAttr(h.object_types, h.s_GENERATION);
    if (g == nullptr) return nullptr;
    const long long gen = PyLong_AsLongLong(g);
    Py_DECREF(g);
    if (gen == -1 && PyErr_Occurred()) return nullptr;
    if (gen != h.gen_seen) {
        PyDict_Clear(cache);
        h.gen_seen = gen;
    }
    PyObject* key = PyTuple_Pack(2, reinterpret_cast<PyObject*>(Py_TYPE(obj)), cls);
    if (key == nullptr) return nullptr;
    PyObject* hit = PyDict_GetItemWithError(cache, key);
    if (hit != nullptr) {
        Py_INCREF(hit);
        Py_DECREF(key);
        return hit;
    }
    if (PyErr_Occurred()) {
        Py_DECREF(key);
        return nullptr;
    }
    PyObject* ans = resolved_verdict(obj, cls);
    if (ans == nullptr) {
        Py_DECREF(key);
        return nullptr;
    }
    // resolve_class may populate the registry (a new generation): then the
    // answer is not cached.
    PyObject* g2 = PyObject_GetAttr(h.object_types, h.s_GENERATION);
    if (g2 == nullptr) {
        Py_DECREF(key);
        Py_DECREF(ans);
        return nullptr;
    }
    const long long gen2 = PyLong_AsLongLong(g2);
    Py_DECREF(g2);
    if (gen2 == -1 && PyErr_Occurred()) {
        Py_DECREF(key);
        Py_DECREF(ans);
        return nullptr;
    }
    if (gen2 == gen && PyDict_SetItem(cache, key, ans) < 0) {
        Py_DECREF(key);
        Py_DECREF(ans);
        return nullptr;
    }
    Py_DECREF(key);
    return ans;
}

}  // namespace

PyObject* subsystem_is_type_of(PyObject* obj, PyObject* cls) {
    auto& h = host();
    const bool exact = PyLong_CheckExact(cls);
    PyObject* table = nullptr;
    PyObject* target = nullptr;
    if (exact) {
        table = PyObject_GetAttr(h.subsystem_types, h.s_table);
        if (table == nullptr) return nullptr;
        if (table != Py_None && table == h.table_seen) {
            target = PyDict_GetItemWithError(h.ct_memo, cls);  // borrowed
            if (target != nullptr) {
                Py_INCREF(target);
            } else if (PyErr_Occurred()) {
                Py_DECREF(table);
                return nullptr;
            }
        }
    }
    if (target == nullptr) {
        // Host's import of subsystem_types registered it, unless that module
        // was changed not to (an engine bug: say so).
        if (g_class_for_ct == nullptr) {
            Py_XDECREF(table);
            PyErr_SetString(PyExc_SystemError,
                            "subsystem_is_type_of: engine.appc.subsystem_types did not "
                            "register subsystem_class_for_ct at import");
            return nullptr;
        }
        target = PyObject_CallOneArg(g_class_for_ct, cls);
        if (target == nullptr) {
            Py_XDECREF(table);
            return nullptr;
        }
        if (exact) {
            // The call may have built the table: read it again.
            Py_XDECREF(table);
            table = PyObject_GetAttr(h.subsystem_types, h.s_table);
            if (table == nullptr) {
                Py_DECREF(target);
                return nullptr;
            }
            if (table != Py_None) {
                if (table != h.table_seen) {
                    PyDict_Clear(h.ct_memo);
                    Py_INCREF(table);
                    Py_XSETREF(h.table_seen, table);
                }
                if (PyDict_SetItem(h.ct_memo, cls, target) < 0) {
                    Py_DECREF(table);
                    Py_DECREF(target);
                    return nullptr;
                }
            }
        }
    }
    Py_XDECREF(table);
    if (target == Py_None) {
        Py_DECREF(target);
        return verdict(0);
    }
    int r = PyObject_IsInstance(obj, target);
    Py_DECREF(target);
    if (r < 0) return nullptr;
    return verdict(r);
}

namespace {

PyObject* is_type_of_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyDict_Check(args[2])) {
        PyErr_SetString(PyExc_TypeError, "is_type_of(obj, cls, cache)");
        return nullptr;
    }
    try {
        return object_is_type_of(args[0], args[1], args[2]);
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
}

PyObject* subsystem_is_type_of_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "subsystem_is_type_of(obj, cls)");
        return nullptr;
    }
    try {
        return subsystem_is_type_of(args[0], args[1]);
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_SystemError, e.what());
        return nullptr;
    }
}

// subsystem_class_for_ct_register(fn): engine.appc.subsystem_types, right
// after the def. Held for good; a second call (a reload) replaces it.
PyObject* subsystem_class_for_ct_register_fn(PyObject*, PyObject* fn) {
    if (!PyCallable_Check(fn)) {
        PyErr_SetString(PyExc_TypeError, "subsystem_class_for_ct_register(fn): fn is not callable");
        return nullptr;
    }
    Py_XSETREF(g_class_for_ct, Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyMethodDef is_type_of_def = {
    "is_type_of",
    cxx_errors::meth<&is_type_of_fn>(),
    METH_FASTCALL, "is_type_of(obj, cls, cache): ObjectClass.IsTypeOf."};
PyMethodDef subsystem_is_type_of_def = {
    "subsystem_is_type_of",
    cxx_errors::meth<&subsystem_is_type_of_fn>(),
    METH_FASTCALL, "subsystem_is_type_of(obj, cls): ShipSubsystem.IsTypeOf."};
PyMethodDef subsystem_class_for_ct_register_def = {
    "subsystem_class_for_ct_register", cxx_errors::meth<&subsystem_class_for_ct_register_fn>(), METH_O,
    "subsystem_class_for_ct_register(fn): hold subsystem_types.subsystem_class_for_ct "
    "for subsystem_is_type_of (registered at that module's import)."};

}  // namespace
}  // namespace istype

// is_type_of.h / set_index.h: the bodies above for C callers (checkpoint A
// sweep A8c-3, Ruling OVR-1 option A).
namespace dauntless::host::istype {
PyObject* is_type_of(PyObject* obj, PyObject* cls, PyObject* cache) {
    PyObject* argv[3] = {obj, cls, cache};
    return ::istype::is_type_of_fn(nullptr, argv, 3);
}
PyObject* subsystem_is_type_of(PyObject* obj, PyObject* cls) {
    PyObject* argv[2] = {obj, cls};
    return ::istype::subsystem_is_type_of_fn(nullptr, argv, 2);
}
}  // namespace dauntless::host::istype

// ── The installs: one per contiguous block of the module body, each
// called where its block was in PYBIND11_MODULE (host_bindings.cc). ────────
namespace geometry_type {

void install_constructors(py::module_& m) {
    // ── benchmark-only (phase 6 B0) ─────────────────────────────────────────
    // Bindings for tools/bench/boundary_bench.py (SIG-198): each crosses the
    // Python/C++ boundary a different way for the same three doubles. Nothing
    // in the game calls them.
    m.def("bench_noop", []() {});
    m.def("bench_get_pos_tuple",
          [](std::uint32_t i, std::uint32_t g) {
              const auto p = dauntless::transform_store().position(i, g);
              return py::make_tuple(p[0], p[1], p[2]);
          });
    m.def("point_register", &point_register_impl);
    m.def("point_make", [](double x, double y, double z) {
        return py::reinterpret_steal<py::object>(make_point(x, y, z));
    });
    m.def("matrix_register", &matrix_register_impl);
    m.def("matrix_make", [](double a, double b, double c, double d, double e,
                            double f, double g, double h, double i) {
        const double m9[9] = {a, b, c, d, e, f, g, h, i};
        PyObject* r = make_matrix(m9);
        if (r == nullptr) throw py::error_already_set();
        return py::reinterpret_steal<py::object>(r);
    });
    m.def("bench_set_point_class",
          [](py::object cls) { bench_point_class() = std::move(cls); });
    m.def("bench_new_point",
          [](std::uint32_t i, std::uint32_t g) {
              const auto p = dauntless::transform_store().position(i, g);
              return bench_point_class()(p[0], p[1], p[2]);
          });
    m.def("bench_fill_point",
          [](std::uint32_t i, std::uint32_t g, py::object pt) {
              const auto p = dauntless::transform_store().position(i, g);
              pt.attr("x") = p[0];
              pt.attr("y") = p[1];
              pt.attr("z") = p[2];
          });
    m.add_object("transform_point",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &g_transform_point_def, nullptr,
                     m.attr("__name__").ptr())));
    m.add_object("is_type_of",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &istype::is_type_of_def, nullptr, m.attr("__name__").ptr())));
    m.add_object("subsystem_is_type_of",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &istype::subsystem_is_type_of_def, nullptr, m.attr("__name__").ptr())));
    m.add_object("subsystem_class_for_ct_register",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &istype::subsystem_class_for_ct_register_def, nullptr,
                     m.attr("__name__").ptr())));
}

void install_point_copy(py::module_& m) {
    m.add_object("point_copy",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &g_point_copy_def, nullptr,
                     m.attr("__name__").ptr())));
    m.add_object("bench_slots_point",
                 py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                     &g_bench_slots_def, nullptr, m.attr("__name__").ptr())));
    struct BenchPoint {
        double x, y, z;
    };
    py::class_<BenchPoint>(m, "bench_NativePoint")
        .def_readonly("x", &BenchPoint::x)
        .def_readonly("y", &BenchPoint::y)
        .def_readonly("z", &BenchPoint::z);
    m.def("bench_native_point",
          [](std::uint32_t i, std::uint32_t g) {
              const auto p = dauntless::transform_store().position(i, g);
              return BenchPoint{p[0], p[1], p[2]};
          });
    m.def("bench_position_view",
          [](std::uint32_t i, std::uint32_t g) {
              dauntless::transform_store().position(i, g);  // validates
              double* pos = dauntless::transform_store().at(i).pos;
              // A typed view (format 'd', 3 items), not raw bytes.
              return py::memoryview::from_buffer(
                  pos, {3},
                  {static_cast<py::ssize_t>(sizeof(double))}, true);
          });
    // ── end benchmark-only ──────────────────────────────────────────────────
}

void install_exact_math(py::module_& m) {
    // ── Native combat: Python-exact math (test bindings) ────────────────────
    // The combat library's primitives, exposed only so
    // tests/unit/test_native_combat_math.py (and native_combat's interpreter
    // self-check) can compare them with the Python they replace, bit for bit.
    // Not a gameplay surface.
    m.def("combat_test_dist3",
          [](const std::array<double, 3>& a, const std::array<double, 3>& b) {
              return dauntless::combat::dist3(a.data(), b.data());
          },
          py::arg("a"), py::arg("b"),
          "math.dist(a, b) for 3-D points, as CPython 3.11.15 computes it.");
    m.def("combat_test_fbm",
          [](double x, double y, double z) {
              return dauntless::combat::fbm(x, y, z);
          },
          "engine.appc.nebula_density.fbm(x, y, z).");
    m.def("combat_test_density",
          [](double px, double py, double pz,
             const std::vector<std::tuple<double, double, double, double>>& spheres,
             const std::array<double, 3>& seed, double freq, double gain,
             double floor, double drift_t) {
              std::vector<dauntless::combat::Sphere> s;
              s.reserve(spheres.size());
              for (const auto& [x, y, z, r] : spheres) s.push_back({x, y, z, r});
              return dauntless::combat::density(px, py, pz, s.data(), s.size(),
                                                seed.data(), freq, gain, floor,
                                                drift_t);
          },
          py::arg("px"), py::arg("py"), py::arg("pz"), py::arg("spheres"),
          py::arg("seed"), py::arg("freq"), py::arg("gain"), py::arg("floor"),
          py::arg("drift_t"),
          "engine.appc.nebula_density.density(...); spheres: (x, y, z, r).");
    m.def("combat_test_profile_sensors",
          [](const std::vector<std::tuple<double, double>>& rows, double r) {
              std::vector<dauntless::combat::ProfileRow> v;
              v.reserve(rows.size());
              for (const auto& [d, sensors] : rows) v.push_back({d, sensors});
              return dauntless::combat::evaluate_sensors(v.data(), v.size(), r);
          },
          py::arg("rows"), py::arg("r"),
          "profile.evaluate(prof, r).sensors; rows: (distance_gu, sensors).");
    m.def("combat_test_profile_radiation",
          [](const std::vector<std::tuple<double, double, double>>& rows,
             double r) {
              std::vector<dauntless::combat::ProfileRow> v;
              v.reserve(rows.size());
              for (const auto& [d, sensors, rad] : rows)
                  v.push_back({d, sensors, rad});
              return dauntless::combat::evaluate_radiation(v.data(), v.size(),
                                                           r);
          },
          py::arg("rows"), py::arg("r"),
          "profile.evaluate(prof, r).radiation; rows: (distance_gu, "
          "sensors, radiation).");
    m.def("combat_test_segment_hits",
          [](double ax, double ay, double az, double bx, double by, double bz,
             double cx, double cy, double cz, double r) {
              return dauntless::combat::segment_hits(ax, ay, az, bx, by, bz,
                                                     cx, cy, cz, r);
          },
          "engine.appc.sensor_occlusion._segment_hits(...).");
    m.def("combat_test_contains",
          [](double x, double y, double z, double cx, double cy, double cz,
             double r) {
              return dauntless::combat::contains(x, y, z, cx, cy, cz, r);
          },
          "engine.appc.sensor_occlusion._contains(...).");
}

}  // namespace geometry_type
