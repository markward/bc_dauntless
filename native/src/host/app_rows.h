// native/src/host/app_rows.h
//
// What a C reader of an App object's native state needs without running
// Python: the object's combat-mirror row handle (its instance dict's
// "_nslot"), the transform store's stale-handle error, and a fresh
// TGMatrix3 to return. Shared by the native combat scans (host_bindings.cc,
// where the handle readers were file-local until Stage 4b) and the C method
// getters (method_getters.cc; native App layer Stage 4b, spec
// docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-design.md
// §2.1). The instance-dict reads themselves are instance_dict.h. GIL held.
#pragma once

#include <Python.h>

#include <cstdint>

#include "dauntless/combat/mirror.h"
#include "instance_dict.h"

namespace dauntless::host {

// "_nslot", interned: the instance-dict key of an object's mirror handle
// (native_combat.register writes it; kind in bits >= 60). Retry-safe
// (nullptr with MemoryError until it succeeds); interned at module init by
// method_getters::init_names(), which fails the import instead, so its
// readers below, which clear errors, never see nullptr.
inline PyObject* nslot_name() {
    static PyObject* n = nullptr;
    if (n == nullptr) n = PyUnicode_InternFromString("_nslot");
    return n;
}

// `d`'s "_nslot" as a handle of `kind`, or -1 (none, not an int, or another
// kind). Never leaves an error set. `d` an exact dict.
inline std::int64_t k0_handle(PyObject* d, std::int64_t kind) {
    PyObject* hs = PyDict_GetItemWithError(d, nslot_name());
    if (hs == nullptr || !PyLong_Check(hs)) {
        PyErr_Clear();
        return -1;
    }
    const long long v = PyLong_AsLongLong(hs);
    if (v == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return -1;
    }
    return (v >= 0 && (v >> 60) == kind) ? v : -1;
}

// native_combat._dmg_handle(o, kind): 1 with `*h` (-1 for None); 0 the
// mirror cannot name it (None in Python); -1 not decided here (no error
// set): an object with no plain instance dict, a non-int `_nslot`.
inline int dmg_fast_handle(PyObject* o, dauntless::combat::Kind kind,
                           std::int64_t* h) {
    if (o == Py_None) {
        *h = -1;
        return 1;
    }
    if (_PyObject_GetDictPtr(o) == nullptr) return -1;
    PyObject* d = k2_dict_of(o);
    if (d == nullptr) return -1;
    PyObject* s = PyDict_GetItemWithError(d, nslot_name());
    if (s == nullptr) {
        if (PyErr_Occurred()) {
            PyErr_Clear();
            return -1;
        }
        return 0;
    }
    if (!PyLong_CheckExact(s)) return -1;
    int overflow = 0;
    const long long v = PyLong_AsLongLongAndOverflow(s, &overflow);
    if (overflow != 0 || (v == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return -1;
    }
    if (v < 0 || ((v >> 60) & 7) != static_cast<long long>(kind)) return 0;
    *h = v;
    return 1;
}

// engine.appc.transform_store.StaleHandleError, borrowed (held for good
// once found), or nullptr with the import's error set (tried again next
// time).
inline PyObject* stale_handle_error() {
    static PyObject* cls = nullptr;
    if (cls == nullptr) {
        PyObject* ts = PyImport_ImportModule("engine.appc.transform_store");
        if (ts == nullptr) return nullptr;
        cls = PyObject_GetAttrString(ts, "StaleHandleError");
        Py_DECREF(ts);
    }
    return cls;
}

// The pending exception re-raised as StaleHandleError(str(exc)) from exc:
// NativeTransformStore's `except (RuntimeError, TypeError) as exc: raise
// StaleHandleError(str(exc)) from exc` (exc its __cause__ and __context__).
// An error is always set on return: that one, or whatever failed building
// it. Our design (the store wrapper's shape, read by every caller of it).
inline void set_stale_from_pending() {
    PyObject *type, *value, *tb;
    PyErr_Fetch(&type, &value, &tb);
    PyErr_NormalizeException(&type, &value, &tb);
    if (tb != nullptr) PyException_SetTraceback(value, tb);
    Py_XDECREF(type);
    Py_XDECREF(tb);
    PyObject* cls = stale_handle_error();
    if (cls == nullptr) {
        Py_DECREF(value);
        return;
    }
    PyObject* msg = PyObject_Str(value);
    if (msg == nullptr) {
        Py_DECREF(value);
        return;
    }
    PyObject* err = PyObject_CallOneArg(cls, msg);
    Py_DECREF(msg);
    if (err == nullptr) {
        Py_DECREF(value);
        return;
    }
    Py_INCREF(value);
    PyException_SetContext(err, value);  // steals one reference
    PyException_SetCause(err, value);    // steals the other
    // PyErr_Restore, not PyErr_SetObject: SetObject re-chains the exception
    // being handled by an enclosing `except` over the __context__ set above.
    PyErr_Restore(Py_NewRef(cls), err, nullptr);
}

// StaleHandleError(what) from RuntimeError(what): the store's own stale
// check, as the wrapper raises it. Returns nullptr (an error is set).
inline PyObject* raise_stale(const char* what) {
    PyErr_SetString(PyExc_RuntimeError, what);
    set_stale_from_pending();
    return nullptr;
}

}  // namespace dauntless::host

// A fresh engine.appc.math.TGMatrix3 holding m[0..8] row-major (m00, m01,
// m02, m10, ..., m22) as nine fresh floats, bit-identical to TGMatrix3() +
// set_from_tuple(m); no __init__ runs. A new reference, or nullptr with an
// error set (RuntimeError before engine.appc.math has called
// matrix_register; MemoryError). Defined in host_bindings.cc beside
// make_point, its TGPoint3 twin (which throws, for pybind callers; this one
// is for raw C callers such as the C method getters).
PyObject* make_matrix(const double m[9]);

// A fresh engine.appc.math.TGPoint3 (x, y, z), bit-identical to
// TGPoint3(x, y, z); no __init__ runs. make_point's C-way twin: a new
// reference, or nullptr with an error set (RuntimeError before
// engine.appc.math has called point_register; MemoryError), never a C++
// exception. Defined in host_bindings.cc beside make_point, which throws.
PyObject* make_point_nothrow(double x, double y, double z);

// The classes make_point_nothrow / make_matrix build (point_register /
// matrix_register's), or nullptr before those ran. Borrowed references
// (the registrations hold them). Defined in host_bindings.cc.
PyTypeObject* registered_point_type();
PyTypeObject* registered_matrix_type();

// No float arithmetic belongs in this header: a getter's maths (a
// negation, a product) stays file-local in method_getters.cc, which builds
// with -ffp-contract=off, since an inline here could link host_bindings.cc's
// contracted copy instead (our design; bit-exactness against Python).
