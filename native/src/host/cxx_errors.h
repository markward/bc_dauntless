// cxx_errors.h -- no C++ exception crosses a CPython boundary.
//
// A raw CPython entry point (a PyCFunction, a METH_FASTCALL method, a C
// callback a C body hands to another) has no pybind dispatcher around it:
// a C++ exception that leaves one reaches std::terminate. Ruling END-1's
// crash class; OVR-1 fix round 1 F2: since AUD-4 the raw SetAI / ClearAI
// call travel's C end (pybind, which throws) directly, and OVR-1 made other
// raw entry points (ai_teardown, the final barrage, retire / expire, the
// swallow log, call_native's observer path) direct C calls.
//
// THE PATTERN: the body runs in `try`; `catch (...)` calls
// set_from_current(), which sets the Python error for the exception in
// flight, as pybind's dispatcher would have:
//   - pybind11::error_already_set: its Python error restored;
//   - a pybind builtin exception (type_error, cast_error, ...): its own
//     Python type (cast_error is RuntimeError, type_error TypeError);
//   - std::bad_alloc: MemoryError;
//   - any other std::exception: RuntimeError(what());
//   - anything else: RuntimeError.
// The caller then returns its error value (-1 / nullptr).
// A Python error already pending when the C++ exception was thrown is
// REPLACED, not chained (restore() and PyErr_SetString overwrite it), as
// pybind's dispatcher does: a body must not throw with an error pending
// (the guarded paths never do; checkpoint A sweep A7-X10).
//
// THE FAULT SEAM (TEST ONLY; Ruling OVR-6 shape): `cxx_set_fault(name)`
// arms ONE named fault point; the next fault_point(name) reached throws
// std::bad_alloc there, and disarms (one shot). `cxx_set_fault(name, what)`
// throws std::runtime_error(what) instead (the probe for a guard that
// catches std::bad_alloc only; checkpoint A sweep A7-X4). Unset, each
// point is one null check. Never set in engine/; the conftest per-test
// reset clears it. tests/unit/test_ovr1_cxx_errors.py drives each point.
#pragma once

#include <Python.h>

#include <exception>
#include <new>
#include <stdexcept>
#include <string>

#include <pybind11/pybind11.h>

namespace dauntless::host::cxx_errors {

// Call ONLY inside a catch handler (it rethrows the exception in flight).
inline void set_from_current() noexcept {
    try {
        throw;
    } catch (pybind11::error_already_set& e) {
        e.restore();
    } catch (const pybind11::builtin_exception& e) {
        e.set_error();
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
    } catch (...) {
        PyErr_SetString(PyExc_RuntimeError, "unknown C++ exception");
    }
}

// The armed fault point's name (a str, owned), or nullptr; and the
// runtime_error's message it throws (a str, owned), or nullptr: bad_alloc.
inline PyObject* g_fault = nullptr;
inline PyObject* g_fault_what = nullptr;

inline void fault_fire(const char* name) {
    if (PyUnicode_CompareWithASCIIString(g_fault, name) != 0) return;
    Py_CLEAR(g_fault);
    if (g_fault_what == nullptr) throw std::bad_alloc();
    const char* w = PyUnicode_AsUTF8(g_fault_what);
    std::string what = w != nullptr ? w : "";
    if (w == nullptr) PyErr_Clear();
    Py_CLEAR(g_fault_what);
    throw std::runtime_error(what);
}

// A fault point: one null check unless a test armed one.
inline void fault_point(const char* name) {
    if (g_fault != nullptr) fault_fire(name);
}

// cxx_set_fault(name_or_None=None, what=None), METH_FASTCALL: TEST ONLY.
inline PyObject* py_set_fault(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    PyObject* v = nargs >= 1 ? args[0] : Py_None;
    PyObject* w = nargs >= 2 ? args[1] : Py_None;
    if (nargs > 2 || (v != Py_None && !PyUnicode_Check(v)) ||
        (w != Py_None && !PyUnicode_Check(w))) {
        PyErr_SetString(PyExc_TypeError, "cxx_set_fault(name_or_None=None, what=None)");
        return nullptr;
    }
    Py_XSETREF(g_fault, v == Py_None ? nullptr : Py_NewRef(v));
    Py_XSETREF(g_fault_what, v == Py_None || w == Py_None ? nullptr : Py_NewRef(w));
    Py_RETURN_NONE;
}

inline PyMethodDef kDefs[] = {
    {"cxx_set_fault", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_set_fault)),
     METH_FASTCALL,
     "cxx_set_fault(name_or_None=None, what=None): TEST-ONLY. Arms one C++ fault point "
     "(native/src/host/cxx_errors.h): the next one reached throws std::bad_alloc "
     "(std::runtime_error(what) when what is a str), once."},
    {nullptr, nullptr, 0, nullptr},
};

inline int install(PyObject* module) { return PyModule_AddFunctions(module, kDefs); }

}  // namespace dauntless::host::cxx_errors
