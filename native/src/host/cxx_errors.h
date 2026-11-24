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
// THE GUARD (checkpoint A sweep A7b, Ruling CPA-3 D1): every raw entry in
// native/src/host is registered through ONE trampoline per C signature,
// `guarded<&f>` (a slot, a getter / setter) or `meth<&f>()` (a PyMethodDef's
// ml_meth). It has f's own signature (CPython's ABI unchanged) and runs f
// under THE PATTERN; on a throw it returns the signature's error value
// (nullptr, or -1 for int / Py_ssize_t). A tp_dealloc reports the error as
// unraisable (the type as its object), keeps a pending error and untracks a
// GC object first: the object leaks instead of std::terminate. A
// tp_traverse is `nothrow<&f>` and f is declared noexcept (a GC pass never
// sees a Python error). A noexcept f is its own trampoline. The trampoline
// is keyed by f's ADDRESS, so two rows naming one function share one.
// tests/unit/test_raw_entry_guard.py fails on any registration not spelled
// this way; each trampoline has the fault point kEntryFault names for its
// signature ("entry.cfunction", "entry.fastcall", ...).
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

#include <cstddef>
#include <exception>
#include <new>
#include <stdexcept>
#include <string>
#include <type_traits>

#include <pybind11/pybind11.h>

// Out of line, never inlined: one copy per TU, not one landing pad per
// trampoline (MSVC: nothing).
#if defined(__GNUC__) || defined(__clang__)
#define DAUNTLESS_CXX_COLD [[gnu::cold, gnu::noinline]]
#else
#define DAUNTLESS_CXX_COLD
#endif

namespace dauntless::host::cxx_errors {

// Call ONLY inside a catch handler (it rethrows the exception in flight).
DAUNTLESS_CXX_COLD inline void set_from_current() noexcept {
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
// noexcept (pure C API): its own trampoline, so no entry fault point fires in
// the seam's setter (a probe's teardown `cxx_set_fault(None)` never raises).
inline PyObject* py_set_fault(PyObject*, PyObject* const* args, Py_ssize_t nargs) noexcept {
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

// ── THE GUARD ───────────────────────────────────────────────────────────────
namespace detail {
// The entry fault point's name for each C signature (the probes arm these).
template <class Sig> inline constexpr const char* kEntryFault = "entry";
template <> inline constexpr const char* kEntryFault<PyObject* (*)(PyObject*, PyObject*)> =
    "entry.cfunction";
template <>
inline constexpr const char* kEntryFault<PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t)> =
    "entry.fastcall";
template <>
inline constexpr const char*
    kEntryFault<PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t, PyObject*)> =
        "entry.fastcall_kw";
template <>
inline constexpr const char* kEntryFault<PyObject* (*)(PyObject*, PyObject*, PyObject*)> =
    "entry.ternary";
template <> inline constexpr const char* kEntryFault<PyObject* (*)(PyObject*)> = "entry.unary";
template <> inline constexpr const char* kEntryFault<PyObject* (*)(PyObject*, void*)> =
    "entry.getter";
template <> inline constexpr const char* kEntryFault<int (*)(PyObject*, PyObject*, void*)> =
    "entry.setter";
template <> inline constexpr const char* kEntryFault<int (*)(PyObject*, PyObject*, PyObject*)> =
    "entry.int_ternary";
template <> inline constexpr const char* kEntryFault<int (*)(PyObject*, Py_ssize_t, PyObject*)> =
    "entry.ssize_ass";
template <> inline constexpr const char* kEntryFault<int (*)(PyObject*, PyObject*)> =
    "entry.objobj";
template <> inline constexpr const char* kEntryFault<int (*)(PyObject*)> = "entry.inquiry";
// Py_hash_t is Py_ssize_t: tp_hash and mp_length share it.
template <> inline constexpr const char* kEntryFault<Py_ssize_t (*)(PyObject*)> = "entry.ssize";
template <>
inline constexpr const char* kEntryFault<PyObject* (*)(PyTypeObject*, PyObject*, PyObject*)> =
    "entry.new";
template <> inline constexpr const char* kEntryFault<PyObject* (*)(PyObject*, PyObject*, int)> =
    "entry.richcompare";
template <>
inline constexpr const char*
    kEntryFault<PyObject* (*)(PyObject*, PyObject* const*, std::size_t, PyObject*)> =
        "entry.vectorcall";
template <> inline constexpr const char* kEntryFault<void (*)(PyObject*)> = "entry.dealloc";

template <class R>
constexpr R error_return() noexcept {
    if constexpr (std::is_pointer_v<R>)
        return nullptr;  // PyObject*: every method, getter, slot
    else
        return static_cast<R>(-1);  // int / Py_ssize_t / Py_hash_t
}

// A tp_dealloc that threw: the error is reported, never raised, and a
// pending error the dealloc ran under is kept. A GC object still tracked is
// untracked first (a tracked object with refcount 0 is a GC hazard). The
// object leaks, which is better than std::terminate. Call ONLY inside a
// catch handler (set_from_current rethrows the exception in flight).
DAUNTLESS_CXX_COLD inline void unraisable_from_current(PyObject* self) noexcept {
#if PY_VERSION_HEX >= 0x030C0000
    PyObject* pending = PyErr_GetRaisedException();
#else
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
#endif
    set_from_current();
    if (PyType_IS_GC(Py_TYPE(self)) && PyObject_GC_IsTracked(self)) PyObject_GC_UnTrack(self);
    // The type, never repr(self): the object is half-freed.
    PyErr_WriteUnraisable(reinterpret_cast<PyObject*>(Py_TYPE(self)));
#if PY_VERSION_HEX >= 0x030C0000
    PyErr_SetRaisedException(pending);
#else
    PyErr_Restore(t, v, tb);
#endif
}

template <auto F, class Sig = decltype(F)>
struct Guard;  // undefined: an unknown signature does not compile

template <auto F, class R, class... A>
struct Guard<F, R (*)(A...)> {
    static R call(A... a) noexcept {
        try {
            if (g_fault != nullptr) fault_fire(kEntryFault<R (*)(A...)>);  // inline: no Debug frame
            return F(a...);
        } catch (...) {
            set_from_current();
            return error_return<R>();
        }
    }
};
template <auto F>
struct Guard<F, void (*)(PyObject*)> {  // tp_dealloc (the only void entry)
    static void call(PyObject* self) noexcept {
        try {
            if (g_fault != nullptr) fault_fire(kEntryFault<void (*)(PyObject*)>);
            F(self);
        } catch (...) {
            unraisable_from_current(self);
        }
    }
};
template <auto F, class R, class... A>
struct Guard<F, R (*)(A...) noexcept> {  // cannot throw: F itself, no frame, no fault point
    static constexpr R (*call)(A...) noexcept = F;
};
template <>
struct Guard<nullptr> {  // a getset's absent setter
    static constexpr std::nullptr_t call = nullptr;
};
}  // namespace detail

// THE GUARD: F's own signature, with no C++ exception crossing it.
template <auto F>
inline constexpr auto guarded = detail::Guard<F>::call;

// A PyMethodDef's ml_meth: guarded<F> as a PyCFunction. Constant when F
// already is a PyCFunction; otherwise cast (the flags say how CPython calls it).
template <auto F>
constexpr PyCFunction meth() {
    if constexpr (std::is_convertible_v<decltype(guarded<F>), PyCFunction>)
        return guarded<F>;
    else
        return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(guarded<F>));
}

// A GC traverse slot: F itself, which must be declared noexcept.
template <auto F>
constexpr auto nothrow_slot() {
    static_assert(std::is_nothrow_invocable_v<decltype(F), PyObject*, visitproc, void*>,
                  "a tp_traverse must be declared noexcept (a GC pass must never see a Python "
                  "error)");
    return F;
}
template <auto F>
inline constexpr auto nothrow = nothrow_slot<F>();

inline PyMethodDef kDefs[] = {
    {"cxx_set_fault", cxx_errors::meth<&py_set_fault>(), METH_FASTCALL,
     "cxx_set_fault(name_or_None=None, what=None): TEST-ONLY. Arms one C++ fault point "
     "(native/src/host/cxx_errors.h): the next one reached throws std::bad_alloc "
     "(std::runtime_error(what) when what is a str), once."},
    {nullptr, nullptr, 0, nullptr},
};

inline int install(PyObject* module) { return PyModule_AddFunctions(module, kDefs); }

}  // namespace dauntless::host::cxx_errors
