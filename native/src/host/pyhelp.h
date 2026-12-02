// native/src/host/pyhelp.h
//
// Raw-reference helpers shared by the native bodies (avoid, owned, the
// kernel sessions and drivers, startfire, fire, fireupd, fieldstr,
// firesync; Stage 5b): one copy of each, so a CPython API change is made
// once. Moved out of host_bindings.cc unchanged when the kernel session
// became its own file (T20 slice 20-I1a, commit 1: kernel_session.h).
// Header only.
#pragma once

#include <Python.h>

#include <initializer_list>

#include <pybind11/pybind11.h>

// The per-object helpers are forced inline (kernel_bindings.cc says why).
#ifndef K0_INLINE
#if defined(__clang__) || defined(__GNUC__)
#define K0_INLINE inline __attribute__((always_inline))
#else
#define K0_INLINE inline
#endif
#endif

namespace py = pybind11;

// ── Raw-reference helpers shared by the native bodies below (avoid, owned,
// the K1 session, startfire, fire, fireupd, fieldstr, firesync; Stage 5b):
// one copy of each, so a CPython API change is made once ─────────────────────
// References are raw (Ref), not py::object: a Debug build's py::object
// checks the GIL on every inc/dec. Our design.
namespace pyhelp {

// An owned reference, released at scope end.
struct Ref {
    PyObject* p = nullptr;
    K0_INLINE Ref() = default;
    K0_INLINE explicit Ref(PyObject* o) : p(o) {}
    K0_INLINE Ref(Ref&& o) noexcept : p(o.p) { o.p = nullptr; }
    K0_INLINE Ref& operator=(Ref&& o) noexcept {
        PyObject* old = p;
        p = o.p;
        o.p = nullptr;
        Py_XDECREF(old);
        return *this;
    }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    K0_INLINE ~Ref() { Py_XDECREF(p); }
    K0_INLINE PyObject* release() {
        PyObject* o = p;
        p = nullptr;
        return o;
    }
};

K0_INLINE Ref own(PyObject* o) {
    if (o == nullptr) throw py::error_already_set();
    return Ref(o);
}

K0_INLINE Ref borrow(PyObject* o) {
    Py_INCREF(o);
    return Ref(o);
}

K0_INLINE bool truth(PyObject* o) {
    const int t = PyObject_IsTrue(o);
    if (t < 0) throw py::error_already_set();
    return t == 1;
}

// An interned str, held for good.
inline PyObject* intern(const char* s) {
    PyObject* o = PyUnicode_InternFromString(s);
    if (o == nullptr) throw py::error_already_set();
    return o;
}

// A module global as its body reads it (NameError when missing: no builtin
// shadows the names the native bodies read), held.
K0_INLINE Ref global(PyObject* d, PyObject* name) {
    PyObject* v = PyDict_GetItemWithError(d, name);  // borrowed
    if (v == nullptr) {
        if (!PyErr_Occurred()) PyErr_Format(PyExc_NameError, "name '%U' is not defined", name);
        throw py::error_already_set();
    }
    return borrow(v);
}

// fn(*args). The list's own storage is the argument array (no copy, so no
// bound to overrun); without PY_VECTORCALL_ARGUMENTS_OFFSET the callee never
// writes it.
K0_INLINE Ref call(PyObject* fn, std::initializer_list<PyObject*> args) {
    return own(PyObject_Vectorcall(fn, args.begin(), args.size(), nullptr));
}

// getattr's lookup: 1 found (*r owned), 0 an AttributeError (cleared), -1
// any other error. The one place the 3.13 spelling lives.
K0_INLINE int lookup_attr(PyObject* o, PyObject* name, PyObject** r) {
#if PY_VERSION_HEX >= 0x030D0000
    return PyObject_GetOptionalAttr(o, name, r);
#else
    return _PyObject_LookupAttr(o, name, r);
#endif
}

// A binding's boundary: a Python error restored, a C++ one translated.
template <class F>
PyObject* boundary(F&& f) {
    try {
        return f();
    } catch (py::error_already_set& e) {
        e.restore();
        return nullptr;
    } catch (...) {
        py::detail::try_translate_exceptions();
        return nullptr;
    }
}

// Each PyMethodDef registered on `m`, in order: a builtin whose __module__
// is m's __name__, added with m.add_object. The families' one registration
// loop (C runtime phase 2 hygiene, Task 5 slice 5T). As the loops it
// replaced: PyCFunction_NewEx's result is not checked here (add_object is
// handed what it returned).
inline void add_method_defs(py::module_& m, std::initializer_list<PyMethodDef*> defs) {
    for (PyMethodDef* def : defs)
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

}  // namespace pyhelp
