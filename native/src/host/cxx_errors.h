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
// flight exactly as pybind's dispatcher does at a binding's boundary: it
// IS pybind's translation (pybind11::detail::try_translate_exceptions, the
// registered translators then pybind's default; checkpoint A sweep A7b C1b,
// Ruling CPA-7 OD-1), so a raw entry and a pybind binding raise alike:
//   - pybind11::error_already_set: its Python error restored;
//   - a pybind builtin exception (type_error, cast_error, ...): its own
//     Python type (cast_error is RuntimeError, type_error TypeError);
//   - std::bad_alloc: MemoryError(what());
//   - std::invalid_argument, domain_error, length_error, range_error:
//     ValueError(what()); std::out_of_range: IndexError(what());
//     std::overflow_error: OverflowError(what());
//   - any other std::exception: RuntimeError(what());
//   - anything else: RuntimeError("Caught an unknown exception!").
// The caller then returns its error value (-1 / nullptr).
// A Python error already pending when the C++ exception was thrown: an
// error_already_set or builtin REPLACES it (restore() / set_error()); a
// std exception CHAINS it (pybind's raise_from: the pending error is the
// new one's __cause__). A body must not throw with an error pending (the
// guarded paths never do; checkpoint A sweep A7-X10).
//
// THE GUARD (checkpoint A sweep A7b, Ruling CPA-3 D1): every raw entry in
// native/src/host is registered through ONE trampoline per C signature,
// `guarded<&f>` (a slot, a getter / setter) or `meth<&f>()` (a PyMethodDef's
// ml_meth). It has f's own signature (CPython's ABI unchanged) and runs f
// under THE PATTERN; on a throw it returns the signature's error value
// (nullptr, or -1 for int / Py_ssize_t). A tp_dealloc reports the error as
// unraisable (the type as its object), keeps a pending error and untracks a
// GC object first: the object leaks instead of std::terminate. That
// void(PyObject*) shape is tp_dealloc's ONLY (see Guard<F, void(*)(PyObject*)>).
// A tp_traverse is `nothrow<&f>` and f is declared noexcept (a GC pass never
// sees a Python error). A noexcept f is its own trampoline. The trampoline
// is keyed by f's ADDRESS, so two rows naming one function share one.
// Spellings: a PyMethodDef row `{"name", cxx_errors::meth<&f>(), flags,
// doc}`; a slot `t.tp_x = cxx_errors::guarded<&f>;` (a PyType_Slot:
// `reinterpret_cast<void*>(cxx_errors::guarded<&f>)`); a getset
// `{"name", cxx_errors::guarded<&get>, cxx_errors::guarded<&set>, ...}`
// (inside the row macro when a table uses one); a method table row names
// f itself (method_table.cc's METHOD macro guards it; its SLOT /
// GLOBAL_CALL rows are method_getters.cc's two trampoline pools, guarded
// where the pools are made). tests/unit/test_raw_entry_guard.py fails on
// any registration not spelled this way.
// Each trampoline has the fault point kEntryFault names for its C
// signature: "entry.cfunction" (METH_NOARGS / METH_O / METH_VARARGS and
// binaryfunc slots), "entry.fastcall", "entry.fastcall_kw", "entry.ternary"
// (METH_VARARGS | METH_KEYWORDS, tp_descr_get), "entry.unary" (tp_repr,
// tp_iter, tp_iternext), "entry.getter", "entry.setter", "entry.int_ternary"
// (tp_init, mp_ass_subscript), "entry.ssize_ass", "entry.objobj",
// "entry.inquiry" (tp_clear), "entry.ssize" (tp_hash, mp_length),
// "entry.new", "entry.richcompare", "entry.vectorcall", "entry.dealloc".
// The name follows f's DECLARED C signature, not the row's flags: a
// METH_NOARGS function declared with one parameter, PyObject*(PyObject*),
// fires "entry.unary". A function-pointer signature not listed still
// compiles (the generic Guard below) and fires the default "entry"; only a
// non-function F fails to compile.
// Not wrapped, by rule: a CPython function in a slot or getset (`Py...`,
// C, cannot throw), a noexcept f (its own trampoline: cxx_set_fault, the
// shuttle tick), a parameter that carries an already-guarded function
// (method_getters.cc make_def's `fn`, preprocessor_entry_bindings.cc
// make()'s `vc`; the
// test's ALLOW), and pybind11's m.def / .def bindings (pybind's dispatcher
// translates). Inner guards a body keeps for its own contract (aitree.cc's
// lambda for deactivate_tree's -1, pyhelp::boundary, dmg_fast_run, the
// tick swallow paths) run first; the trampoline converts only what they
// let out.
//
// THE FAULT SEAM (TEST ONLY; Ruling OVR-6 shape): `cxx_set_fault(name)`
// arms ONE named fault point; the next fault_point(name) reached throws
// std::bad_alloc there, and disarms (one shot). `cxx_set_fault(name, what)`
// throws std::runtime_error(what) instead (the probe for a guard that
// catches std::bad_alloc only; checkpoint A sweep A7-X4).
// `cxx_set_fault(name, what, kind)` throws `kind` (kFaultKinds below: each
// C++ exception THE PATTERN maps, with `what` as its message; A7b C1b).
// `cxx_set_fault(name, what, kind, after)` lets the armed point be reached
// `after` times first (an int >= 0): the fault is its hit number after + 1
// (a raise on the Nth of several registrations; T20 slice 20-E).
// Unset, each point is one null check. Never set in engine/; the conftest per-test
// reset clears it. tests/unit/test_ovr1_cxx_errors.py drives each point.
#pragma once

#include <Python.h>

#include <cstddef>
#include <exception>
#include <iterator>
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

// Call ONLY inside a catch handler (pybind's translators rethrow the
// exception in flight).
DAUNTLESS_CXX_COLD inline void set_from_current() noexcept {
    try {
        pybind11::detail::try_translate_exceptions();
    } catch (...) {  // a translator's own failure past the last one: an error is still set
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError, "cxx_errors: the exception translation failed");
    }
}

// A raw C body called DIRECTLY from C++, not through its binding (Ruling
// OVR-1 option A; checkpoint A sweep A2 OD-9): `f()` returns a NEW
// reference, or nullptr with the Python error set; the result is
// discarded. A C++ exception inside it is translated as the binding's
// boundary (THE GUARD below) translates it, and any error is thrown as
// pybind11::error_already_set, so the caller's `catch
// (error_already_set&)` swallow sees the same Python error a call through
// the binding raised. Call only with no Python error pending.
template <class F>
void call_raw(F&& f) {
    PyObject* r = nullptr;
    try {
        r = f();
    } catch (...) {
        set_from_current();
        r = nullptr;
    }
    if (r == nullptr) throw pybind11::error_already_set();
    Py_DECREF(r);
}

// The same translation for a C caller with an error RETURN (checkpoint A
// sweep A8a, OD-9): `f()` returns a NEW reference (discarded) or nullptr,
// or an int 0 / -1, the error set. 0, or -1 with the Python error set,
// a C++ exception inside f translated as THE GUARD translates it at the
// binding's boundary. Call only with no Python error pending.
template <class F>
int call_direct(F&& f) noexcept {
    try {
        if constexpr (std::is_pointer_v<decltype(f())>) {
            PyObject* r = f();
            if (r == nullptr) return -1;
            Py_DECREF(r);
            return 0;
        } else {
            return f() < 0 ? -1 : 0;
        }
    } catch (...) {
        set_from_current();
        return -1;
    }
}

// The armed fault point's name (a str, owned), or nullptr; and the
// runtime_error's message it throws (a str, owned), or nullptr: bad_alloc.
inline PyObject* g_fault = nullptr;
inline PyObject* g_fault_what = nullptr;
inline int g_fault_kind = 0;  // an index into kFaultKinds
inline long g_fault_skip = 0;  // hits of the armed point still to let pass

// The C++ exceptions the seam throws (`cxx_set_fault`'s third argument).
// "error_already_set" sets KeyError(what) first; "unknown" throws an int.
inline constexpr const char* kFaultKinds[] = {
    "bad_alloc",     "runtime_error",  "invalid_argument", "domain_error",
    "length_error",  "out_of_range",   "range_error",      "overflow_error",
    "cast_error",    "type_error",     "error_already_set", "unknown",
};

[[noreturn]] inline void fault_throw(int kind, const std::string& what) {
    switch (kind) {
        case 0: throw std::bad_alloc();
        case 1: throw std::runtime_error(what);
        case 2: throw std::invalid_argument(what);
        case 3: throw std::domain_error(what);
        case 4: throw std::length_error(what);
        case 5: throw std::out_of_range(what);
        case 6: throw std::range_error(what);
        case 7: throw std::overflow_error(what);
        case 8: throw pybind11::cast_error(what);
        case 9: throw pybind11::type_error(what);
        case 10:
            PyErr_SetString(PyExc_KeyError, what.c_str());
            throw pybind11::error_already_set();
        default: throw 42;
    }
}

inline void fault_fire(const char* name) {
    if (PyUnicode_CompareWithASCIIString(g_fault, name) != 0) return;
    if (g_fault_skip > 0) {
        --g_fault_skip;
        return;
    }
    Py_CLEAR(g_fault);
    const int kind = g_fault_kind;
    g_fault_kind = 0;
    if (g_fault_what == nullptr) fault_throw(kind, "");
    const char* w = PyUnicode_AsUTF8(g_fault_what);
    std::string what = w != nullptr ? w : "";
    if (w == nullptr) PyErr_Clear();
    Py_CLEAR(g_fault_what);
    fault_throw(kind, what);
}

// A fault point: one null check unless a test armed one.
inline void fault_point(const char* name) {
    if (g_fault != nullptr) fault_fire(name);
}

// cxx_set_fault(name_or_None=None, what=None, kind=None, after=0),
// METH_FASTCALL: TEST ONLY. kind None: bad_alloc without `what`,
// runtime_error with it. after: an exact int >= 0.
// noexcept (pure C API): its own trampoline, so no entry fault point fires in
// the seam's setter (a probe's teardown `cxx_set_fault(None)` never raises).
inline PyObject* py_set_fault(PyObject*, PyObject* const* args, Py_ssize_t nargs) noexcept {
    PyObject* v = nargs >= 1 ? args[0] : Py_None;
    PyObject* w = nargs >= 2 ? args[1] : Py_None;
    PyObject* k = nargs >= 3 ? args[2] : Py_None;
    PyObject* a = nargs >= 4 ? args[3] : nullptr;
    long skip = 0;
    bool bad_after = false;
    if (a != nullptr) {
        if (!PyLong_CheckExact(a)) {
            bad_after = true;
        } else {
            skip = PyLong_AsLong(a);
            if (skip < 0) {
                PyErr_Clear();  // a negative, or too large for a long
                bad_after = true;
            }
        }
    }
    int kind = w == Py_None ? 0 : 1;
    if (k != Py_None && PyUnicode_Check(k)) {
        kind = -1;
        for (int i = 0; i < static_cast<int>(std::size(kFaultKinds)); ++i)
            if (PyUnicode_CompareWithASCIIString(k, kFaultKinds[i]) == 0) kind = i;
    }
    if (nargs > 4 || bad_after || (v != Py_None && !PyUnicode_Check(v)) ||
        (w != Py_None && !PyUnicode_Check(w)) || (k != Py_None && !PyUnicode_Check(k)) ||
        kind < 0) {
        PyErr_SetString(PyExc_TypeError,
                        "cxx_set_fault(name_or_None=None, what=None, kind=None, after=0): "
                        "kind is one of cxx_errors.h kFaultKinds, after an int >= 0");
        return nullptr;
    }
    Py_XSETREF(g_fault, v == Py_None ? nullptr : Py_NewRef(v));
    Py_XSETREF(g_fault_what, v == Py_None || w == Py_None ? nullptr : Py_NewRef(w));
    g_fault_kind = v == Py_None ? 0 : kind;
    g_fault_skip = v == Py_None ? 0 : skip;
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

// Undefined for a non-function F, which does not compile. Every function
// pointer matches a specialisation below: a signature kEntryFault does not
// list compiles too, with the fault name "entry" (the source guard, not
// the compiler, checks the slot it is registered in).
template <auto F, class Sig = decltype(F)>
struct Guard;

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
// tp_dealloc ONLY. Any void(PyObject*) F lands here, and this shape
// untracks the object and reports the error as unraisable: right for a
// dealloc, wrong for a tp_finalize / tp_del (the object lives on, still
// tracked) or a PyCapsule destructor. Those need their own shape here
// first; tests/unit/test_raw_entry_guard.py refuses guarded<> in a
// tp_finalize or tp_del slot (none is registered today).
template <auto F>
struct Guard<F, void (*)(PyObject*)> {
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
// A getset's absent setter, spelled `cxx_errors::guarded<nullptr>` (or
// plain `nullptr`). A row macro that takes the setter's NAME and spells
// `guarded<&set>` (shuttle_native.cc SR_GETSET) cannot take one: `&nullptr`
// is a compile error, never a silent raw entry; write that row by hand.
// particle_records.cc's PR_D / PR_I take a field, not a setter: theirs is
// always set_d / set_i.
template <>
struct Guard<nullptr> {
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
     "cxx_set_fault(name_or_None=None, what=None, kind=None): TEST-ONLY. Arms one C++ "
     "fault point (native/src/host/cxx_errors.h): the next one reached throws "
     "std::bad_alloc (std::runtime_error(what) when what is a str; the C++ exception "
     "`kind` names, kFaultKinds, when given), once."},
    {nullptr, nullptr, 0, nullptr},
};

inline int install(PyObject* module) { return PyModule_AddFunctions(module, kDefs); }

}  // namespace dauntless::host::cxx_errors
