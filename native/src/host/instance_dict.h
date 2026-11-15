// native/src/host/instance_dict.h
//
// Instance-dict reads shared by the native combat scans (K0/K1/K2 and
// native damage, host_bindings.cc) and the C method getters
// (method_getters.cc). Moved here unchanged from host_bindings.cc so both
// read a dict through the ONE version-aware helper (native App layer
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
// allocation, which the scans must never make (see host_bindings.cc). The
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

}  // namespace dauntless::host
