// native/src/host/walk_support.h -- the small Python helpers the native
// walks share (native App layer Stage 9+10, Track C review M5 / C1 review
// N2; our design): float(o), the `getattr(o, name, None)` reads, the
// `except` arm's handled exception (the ONE copy of its 3.11-3.14 gate),
// the `finally` arm's exception chain (THE CHAIN, the ONE copy of its
// 3.11 / 3.12 gate) and the swallow every walk uses. (The install-time callout pair the death
// and countdown walks looked up by name is gone: their callouts are C since
// Ruling OVR-1 slices 4b-4e-ii.)
//
// Used by death_walk.cc, countdown_walks.cc and damage_queues.cc (Track C),
// for while_handling by aitree.cc and tick_queues.cc, and for
// chain_exceptions by aitree.cc, event_bus.cc, promotion_native.cc and
// shuttle_native.cc (C runtime phase 2 hygiene T5-22: their four copies). Header-only
// (inline / templates): nothing here holds state.
//
// THE SWALLOW (one semantics for every walk): the deleted Python's
//     except Exception as _e:
//         dev_mode.log_swallowed(context, _e)
// An Exception is fetched, normalised, given its traceback and made the
// exception being HANDLED while the log runs (sys.exc_info() and the
// __context__ of anything raised there are it, as in the `except` arm),
// then the previous handled exception is put back. A BaseException that is
// not an Exception, or a log that raises, propagates. The log is the C
// log_swallowed (dev_log.h; swallow_logged below), called directly: no
// module lookup (Ruling OVR-1 slice 4c the death walk, 4f the damage
// queues, rock ghosts and debris chunks).
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include "cxx_errors.h"
#include "dev_log.h"

#include <string>
#include <utility>

namespace dauntless::host::walk_support {

namespace py = pybind11;

// float(o) (PyFloat_AsDouble's rules: __float__, then __index__); a
// failure is thrown as py::error_already_set.
inline double as_float(py::handle o) {
    const double v = PyFloat_AsDouble(o.ptr());
    if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// `getattr(o, name, default)`'s miss rule: a new reference (nullptr with no
// error for an AttributeError, which is cleared), or nullptr with the error.
inline PyObject* getattr_or_null(PyObject* o, PyObject* name, bool* missing) {
    *missing = false;
    PyObject* v = PyObject_GetAttr(o, name);
    if (v != nullptr) return v;
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
    PyErr_Clear();
    *missing = true;
    return nullptr;
}

// `getattr(o, name, None) is not None` read once: 1 / 0, -1 with the error.
// `*out` gets the value (a new reference) when it is not None.
inline int present(PyObject* o, PyObject* name, PyObject** out) {
    bool missing = false;
    PyObject* v = getattr_or_null(o, name, &missing);
    if (v == nullptr) return missing ? 0 : -1;
    if (v == Py_None) {
        Py_DECREF(v);
        return 0;
    }
    if (out != nullptr)
        *out = v;
    else
        Py_DECREF(v);
    return 1;
}

// `body()` run with `exc` as the exception being handled, as inside an
// `except` block (PUSH_EXC_INFO ... POP_EXCEPT): `exc` is written into the
// thread's topmost exc_info item and the item's previous value is put back
// exactly afterwards (the report returns with the same item on top: every
// frame and generator pops what it pushes). Not PyErr_Get/
// SetHandledException: inside a generator whose own item is empty the
// getter reads through to the outer item and the setter would then write
// that into the generator's item, which it would carry past the outer
// `except` (aitree Task 4 review). `body` returns an owned result or
// nullptr. Platform: `_PyErr_StackItem` is `{exc_value, previous_item}`
// and `PyThreadState::exc_info` points at the topmost one on 3.11-3.14
// (cpython/pystate.h, checked against the 3.11 and 3.14 headers); any
// other build uses the public pair, exact except inside such a generator.
template <class F>
PyObject* while_handling(PyObject* exc, F&& body) {
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030F0000
    _PyErr_StackItem* item = PyThreadState_Get()->exc_info;
    PyObject* prev = item->exc_value;  // owned by the item; taken over here
    item->exc_value = Py_NewRef(exc);
    PyObject* r = body();
    Py_XSETREF(item->exc_value, prev);
    return r;
#else
    PyObject* prev = PyErr_GetHandledException();
    PyErr_SetHandledException(exc);
    PyObject* r = body();
    PyErr_SetHandledException(prev);
    Py_XDECREF(prev);
    return r;
#endif
}

// THE CHAIN: the fetched exception (et, ev, etb) becomes the context of the
// one now raised, as a `finally` that raises does in Python. Takes the
// three references. 3.11 has `_PyErr_ChainExceptions(type, value, tb)`;
// 3.12 replaced it with `_PyErr_ChainExceptions1(exc)` and 3.13 removed the
// old name. The #else arm is UNCOMPILED here (only 3.11 headers are
// installed): written from the 3.12 API, to be checked on first build
// against a newer Python.
inline void chain_exceptions(PyObject* et, PyObject* ev, PyObject* etb) {
#if PY_VERSION_HEX < 0x030C0000
    _PyErr_ChainExceptions(et, ev, etb);
#else
    PyErr_NormalizeException(&et, &ev, &etb);
    if (ev != nullptr && etb != nullptr) PyException_SetTraceback(ev, etb);
    Py_XDECREF(et);
    Py_XDECREF(etb);
    _PyErr_ChainExceptions1(ev);
#endif
}

// The PENDING error under `except Exception as _e: log(context, _e)` (THE
// SWALLOW above). `log(what, exc)` logs (0, or -1 with the error set); it
// is called after the context string is made, inside the handled window.
// 0 logged; -1 with the error set (not an Exception, or the log failed).
template <class Log>
int swallow_pending_with(const char* context, Log&& log) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    const py::object type = py::reinterpret_steal<py::object>(t);
    const py::object exc = py::reinterpret_steal<py::object>(v);
    const py::object trace = py::reinterpret_steal<py::object>(tb);
    if (tb != nullptr && PyException_SetTraceback(exc.ptr(), tb) < 0) return -1;
    PyObject* logged = while_handling(exc.ptr(), [&]() -> PyObject* {
        PyObject* what = PyUnicode_FromString(context);
        if (what == nullptr) return nullptr;
        const int r = log(what, exc.ptr());
        Py_DECREF(what);
        if (r < 0) return nullptr;
        return Py_NewRef(Py_None);
    });
    if (logged == nullptr) return -1;
    Py_DECREF(logged);
    return 0;
}

// THE SWALLOW through the C log_swallowed (dev_log.h; no lookup: Ruling
// OVR-1 slices 4c, 4f).
inline int swallow_logged(const char* context) {
    return swallow_pending_with(context, [](PyObject* what, PyObject* exc) {
        return dauntless::host::dev_log::log_swallowed(what, exc);
    });
}

// `try: f() except Exception as _e: log_swallowed(context, _e)` for C++
// bodies: 1 ran, 0 swallowed (logged as swallow_logged does); a
// BaseException, or a failing log, is rethrown (as error_already_set).
// EVERY C++ exception is first the Python error pybind's dispatcher made
// of it (cxx_errors.h set_from_current: a bad_alloc is MemoryError, a
// cast_error RuntimeError, ...), then swallowed like any Exception: what
// a body called through its pybind binding got before it became a direct
// C call (F4d's hit_vfx spawn; checkpoint A sweep A7-X8, Ruling CPA-3 D5).
template <class F>
int swallow_cxx(const char* context, F&& f) {
    try {
        f();
        return 1;
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        e.restore();
    } catch (...) {
        cxx_errors::set_from_current();
        if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
    }
    if (swallow_logged(context) < 0) throw py::error_already_set();
    return 0;
}

}  // namespace dauntless::host::walk_support
