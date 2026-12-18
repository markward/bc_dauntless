// native/src/host/instance_dict.h
//
// Instance-dict reads shared by the native combat scans (K0/K1/K2,
// kernel_bindings.cc; native damage, damage_bindings.cc) and the C method
// getters (method_getters.cc). Moved here unchanged from host_bindings.cc
// so both read a dict through the ONE version-aware helper (native App layer
// Stage 4a, spec 2026-11-15-native-app-stage4a-getters-design.md §2.3).
// GIL held.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host {

// The object's instance dict, borrowed, or nullptr (no error set) when it
// has none. The materialized dict the Python driver's `obj.__dict__` reads.
inline PyObject* k2_dict_of(PyObject* o) {
    PyObject** dp = _PyObject_GetDictPtr(o);
    if (dp == nullptr) return nullptr;
    PyObject* d = *dp;
    return (d != nullptr && PyDict_CheckExact(d)) ? d : nullptr;
}

// `o`'s instance dict, borrowed, if it already exists as a dict; nullptr
// (no error set) otherwise -- WITHOUT building one. On CPython 3.11+ an
// ordinary class's instance (Py_TPFLAGS_MANAGED_DICT) keeps its attributes
// in a values array until something asks for its __dict__, and
// _PyObject_GetDictPtr (k2_dict_of) then BUILDS the dict: a GC-tracked
// allocation, which the scans must never make (see kernel_bindings.cc). The
// managed dict slot sits three pointers before the object: 3.11, 3.13 and
// 3.14 the dict pointer (NULL until built), 3.12 the dict or the values
// pointer tagged with bit 0 (pycore_object.h MANAGED_DICT_OFFSET; the
// free-threaded build moves it, so it is excluded). Any other version
// answers nullptr -- and every scan then sees "no row": on 3.14, before it
// was listed here, no phaser beam was ever drawn (Fedora's system Python is
// 3.14). In practice a registered object's dict is built at registration
// (the mirror fields write obj.__dict__), so the nullptr is a guard, not a
// cost. (Platform: the slot layout is CPython's, per version.)
inline PyObject* k1_built_dict(PyObject* o) {
#if PY_VERSION_HEX >= 0x030B0000
    if (PyType_HasFeature(Py_TYPE(o), Py_TPFLAGS_MANAGED_DICT)) {
#if PY_VERSION_HEX < 0x030F0000 && !defined(Py_GIL_DISABLED)
        const std::uintptr_t slot = reinterpret_cast<std::uintptr_t*>(o)[-3];
        if (slot == 0 || (slot & 1u) != 0) return nullptr;
        PyObject* d = reinterpret_cast<PyObject*>(slot);
        return PyDict_CheckExact(d) ? d : nullptr;
#else
        return nullptr;
#endif
    }
#endif
    return k2_dict_of(o);  // a tp_dictoffset slot: read, never built
}

// k1_built_dict with the managed-dict case read in place (3.11-3.14), forced
// inline: the combat scans call it per object per tick, and a Debug (-O0)
// build otherwise pays a call for it and for each CPython accessor. Moved
// here from host_bindings.cc (Stage 4b) for the C method getters.
#if defined(__clang__) || defined(__GNUC__)
inline __attribute__((always_inline))
#else
inline
#endif
PyObject* k0_dict_of(PyObject* o) {
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030F0000 && \
    !defined(Py_GIL_DISABLED)
    if (o->ob_type->tp_flags & Py_TPFLAGS_MANAGED_DICT) {
        const std::uintptr_t sl = reinterpret_cast<std::uintptr_t*>(o)[-3];
        if (sl == 0 || (sl & 1u) != 0) return nullptr;
        PyObject* d = reinterpret_cast<PyObject*>(sl);
        return d->ob_type == &PyDict_Type ? d : nullptr;
    }
#endif
    return k1_built_dict(o);
}

// ── A type's version tag (native App layer Stage 4c; spec
// 2026-11-15-native-app-stage4c-fixes-design.md §1) ─────────────────────────
// type_tag(t) is the ONE reader of tp_version_tag in native/src/host: every
// cache keyed on a type's version (the K0 tag the AI memos key on, the
// proxnear GetRadius memo, the C method getters' verdicts) reads it here
// (tests/unit/test_type_tag.py fails on any other reader). It answers t's
// current version tag, assigning one if t has none, or 0: t has no valid tag
// and cannot be given one (a cache then misses; every answer stays exact).
// GIL held; runs no Python code once the probe below has run.
//
// The tag rules are CPython's, per version [platform]:
//  - 3.11 keeps a stale tp_version_tag after PyType_Modified and marks
//    validity with Py_TPFLAGS_VALID_VERSION_TAG; _PyType_Lookup assigns a
//    missing tag (it runs no Python code and sets no error).
//  - 3.12+ zeroes tp_version_tag on modification (0 is never a valid tag);
//    3.13 and 3.14 no longer set the flag at all ("Unused. Legacy flag"), so
//    the old flag test answered 0 for every type there. A missing tag is
//    assigned with PyUnstable_Type_AssignVersionTag (cpython/object.h; in the
//    3.13 and 3.14 headers, documented as added in 3.12). It can fail: a
//    class modified past its per-class budget (MAX_VERSIONS_PER_CLASS) or one
//    with a custom mro() never gets a tag again, and reads 0.
//  - Tags come from a global counter and are never reused, so a cache keyed
//    on (type, tag) cannot alias an older version of the type.
//  - The free-threaded build always answers 0: the caches keyed on a tag are
//    unlocked (our design).
// A once-per-process self-probe checks the rules the caches rely on, on the
// running interpreter: a fresh heap class gets a nonzero tag, and a setattr
// on it, and on its base, each move the subclass's tag. If they do not hold
// (a future CPython changing the rules again), type_tag answers 0 for the
// rest of the process: exact, slower [platform]. The probe allocates, so it
// is run at module init (type_tag_ensure_probe() in _dauntless_host's init),
// never first from a scan that must not allocate; type_tag runs it lazily
// should anything read a tag before then.

namespace type_tag_detail {

// 0: the probe has not run; 1: it passed; 2: it failed. Plus the test-only
// forced failure (_type_tag_force_fail). Inline variables: one per process.
inline unsigned char g_probe = 0;
inline bool g_forced_fail = false;

// The tag under the running Python's rules, with no probe check.
inline unsigned int raw_tag(PyTypeObject* t) {
#if defined(Py_GIL_DISABLED)
    (void)t;
    return 0u;
#elif PY_VERSION_HEX >= 0x030C0000
    // A type that can never get a tag (budget spent, custom mro()) retries
    // here on every read. Deliberately not memoised (our design): the retry
    // is CPython's early-return check, ~2.3 ns a read measured on 3.13.7 and
    // 3.14.5, less than one _PyType_Lookup miss on such a type (9-24 ns),
    // and every 0 sends the caller down that slower path anyway. A memo of
    // failed types could not see a later change (the tag is 0 either way)
    // and, keyed by address, would need strong references whose release may
    // run Python inside a scan.
    if (t->tp_version_tag == 0) (void)PyUnstable_Type_AssignVersionTag(t);
    return t->tp_version_tag;
#else
    if ((t->tp_flags & Py_TPFLAGS_VALID_VERSION_TAG) == 0) {
        // Any interned name: the lookup assigns a tag on its way.
        static PyObject* const name = PyUnicode_InternFromString("__init__");
        if (name != nullptr) (void)_PyType_Lookup(t, name);
    }
    return (t->tp_flags & Py_TPFLAGS_VALID_VERSION_TAG) != 0 ? t->tp_version_tag : 0u;
#endif
}

// The probe's checks; owned references released on every path, any Python
// error fails it (the caller clears it).
inline bool run_probe() {
    struct Own {
        PyObject* p;
        ~Own() { Py_XDECREF(p); }
    };
    Own key{PyUnicode_InternFromString("_type_tag_probe")};
    Own one{PyLong_FromLong(1)}, two{PyLong_FromLong(2)};
    Own base_ns{PyDict_New()}, sub_ns{PyDict_New()};
    if (!key.p || !one.p || !two.p || !base_ns.p || !sub_ns.p) return false;
    PyObject* type = reinterpret_cast<PyObject*>(&PyType_Type);
    Own base{PyObject_CallFunction(type, "s(O)O", "_TypeTagProbe",
                                   reinterpret_cast<PyObject*>(&PyBaseObject_Type), base_ns.p)};
    if (!base.p || !PyType_Check(base.p)) return false;
    Own sub{PyObject_CallFunction(type, "s(O)O", "_TypeTagProbeSub", base.p, sub_ns.p)};
    if (!sub.p || !PyType_Check(sub.p)) return false;
    auto* bt = reinterpret_cast<PyTypeObject*>(base.p);
    auto* st = reinterpret_cast<PyTypeObject*>(sub.p);
    // 1. Fresh heap classes get nonzero, distinct tags, stable while unchanged.
    const unsigned int b0 = raw_tag(bt), s0 = raw_tag(st);
    if (b0 == 0 || s0 == 0 || b0 == s0 || raw_tag(st) != s0) return false;
    // 2. A setattr on the class moves its tag.
    if (PyObject_SetAttr(sub.p, key.p, one.p) < 0) return false;
    const unsigned int s1 = raw_tag(st);
    if (s1 == 0 || s1 == s0) return false;
    // 3. A setattr on its base moves the base's tag and the subclass's.
    if (PyObject_SetAttr(base.p, key.p, two.p) < 0) return false;
    const unsigned int b2 = raw_tag(bt), s2 = raw_tag(st);
    return b2 != 0 && b2 != b0 && s2 != 0 && s2 != s1;
}

}  // namespace type_tag_detail

// Run the self-probe if it has not run (a caller's pending error survives).
// True: the probe passed.
inline bool type_tag_ensure_probe() {
    using namespace type_tag_detail;
    if (g_probe == 0) {
        g_probe = 2;  // a re-entrant read during the probe answers 0
        PyObject *type, *value, *tb;
        PyErr_Fetch(&type, &value, &tb);
        const bool ok = run_probe();
        PyErr_Clear();
        PyErr_Restore(type, value, tb);
        g_probe = ok ? 1 : 2;
    }
    return g_probe == 1;
}

// t's current version tag, assigned if it has none; 0: none (see above).
inline unsigned int type_tag(PyTypeObject* t) {
    using namespace type_tag_detail;
    if (g_probe == 0) type_tag_ensure_probe();
    return (g_probe == 1 && !g_forced_fail) ? raw_tag(t) : 0u;
}

// Does type_tag hand out tags (the probe passed, no forced failure)? Tests.
inline bool type_tag_live() {
    return type_tag_ensure_probe() && !type_tag_detail::g_forced_fail;
}

// Test only: force the probe's failure path (every tag 0) or lift it.
inline void type_tag_force_fail(bool on) {
    type_tag_ensure_probe();
    type_tag_detail::g_forced_fail = on;
}

}  // namespace dauntless::host
