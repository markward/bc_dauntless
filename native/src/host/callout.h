// native/src/host/callout.h
//
// Native code reaching a Python module BY NAME: `module.attr` and
// `module.fn(*args)` (checkpoint A sweep A5b, END-1b; our design). One
// helper for the bodies that each carried a copy of the same per-call
// import (death, breakup, radiation, rocks, AI teardown, objects,
// subsystems, deliveries, torpedoes, ships, weapons, damage queues; and
// sys_module.h's collision / render walks).
//
// THE RULE: the module is looked up at every call and the attribute is read
// at every call. Nothing here holds a module object or an attribute VALUE:
// a test (or a mod) that rebinds `module.attr` after a first call is seen
// by the next call, and a module replaced in sys.modules is the one found
// (tests/unit/test_callout_read_at_use.py). By-name callouts are patchable
// by design; a body that may hold its callee says so where it holds it.
//
// What is saved per call, against PyImport_ImportModule + GetAttrString:
// - no str is built for the module or the attribute name: each C string is
//   interned once (name(), held for the process);
// - no builtins.__import__ call on a sys.modules hit (the import machinery
//   runs only when the module is absent, exactly as PyImport_Import).
//
// The outcome is PyImport_ImportModule's in every case a game or a test
// reaches: the sys.modules entry (whatever object it is) when present, the
// import's result (or its error) when absent, and, under the default
// NoneEntry::kImport, ModuleNotFoundError ("import of X halted; None in
// sys.modules") for a None entry -- the interpreter's own state for a
// module at shutdown, and what tests/unit/test_shutdown_safe_lookups.py
// poisons. NoneEntry::kKeep is the older sys_module.h rule (weapons,
// torpedoes, the collision and render walks): a None entry is returned as
// the module, so the attribute read raises AttributeError on None. Both
// are kept as they were; a new caller takes the default.
//
// Not reproduced (platform, unobservable to the engine): a hit no longer
// calls a patched builtins.__import__ (several tests pin exactly that:
// test_ammo_native, test_render_roster, test_torpedo_registry_native), and
// a hit on a module another THREAD is still importing returns it without
// waiting on its import lock (the native callouts run on the main thread;
// an off-main caller holds the GIL and reaches only fully imported modules).
//
// API (every function: GIL held; NEW references unless said; nullptr with
// the Python error set on failure; never throws):
//   name(s)                     borrowed interned str for `s`
//   module(mod[, none])         sys.modules[mod], imported when absent
//   mod_attr(mod, attr[, none]) `mod.attr`, read now
//   call_mod(mod, fn, {args}[, none])  `mod.fn(*args)`, fn read now
//
// Header only (no CMake change).
#pragma once

#include <Python.h>

#include <initializer_list>
#include <string>
#include <unordered_map>

namespace dauntless::host::callout {

// A None entry in sys.modules: imported (ModuleNotFoundError, as
// PyImport_ImportModule) or kept as the module (the sys_module.h rule).
enum class NoneEntry { kImport, kKeep };

namespace detail {

struct Interned {
    PyObject* str;     // held for the process
    std::string text;  // what it was made from (the key is an address)
};

// Keyed by the C string's address (a literal's is stable); the text is
// compared on every hit, so a reused address holding other text is made
// afresh, never answered with the old name. Never freed (one interpreter
// per process: host_main.cc).
inline std::unordered_map<const char*, Interned>& names() {
    static auto* t = new std::unordered_map<const char*, Interned>();
    return *t;
}

}  // namespace detail

// The interned str for `s`, borrowed (held for the process), or nullptr
// with MemoryError. The table is touched only after the str is made (no
// Python runs between the lookup and the store).
inline PyObject* name(const char* s) {
    auto& t = detail::names();
    auto it = t.find(s);
    if (it != t.end() && it->second.text == s) return it->second.str;
    PyObject* o = PyUnicode_InternFromString(s);
    if (o == nullptr) return nullptr;
    // A replaced entry's str is left held: a caller may still borrow it.
    t.insert_or_assign(s, detail::Interned{o, s});
    return o;
}

// sys.modules[mod] (a NEW reference: the entry as found, any object), the
// import when absent; a None entry per `none`.
inline PyObject* module(const char* mod, NoneEntry none = NoneEntry::kImport) {
    PyObject* n = name(mod);
    if (n == nullptr) return nullptr;
    PyObject* m = PyImport_GetModule(n);
    if (m == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        return PyImport_Import(n);
    }
    if (m == Py_None && none == NoneEntry::kImport) {
        Py_DECREF(m);
        return PyImport_Import(n);  // ModuleNotFoundError, as the import says
    }
    return m;
}

// `mod.attr`, the attribute read now: a NEW reference.
inline PyObject* mod_attr(const char* mod, const char* attr,
                          NoneEntry none = NoneEntry::kImport) {
    PyObject* m = module(mod, none);
    if (m == nullptr) return nullptr;
    PyObject* a = name(attr);
    PyObject* v = a != nullptr ? PyObject_GetAttr(m, a) : nullptr;
    Py_DECREF(m);
    return v;
}

// `mod.fn(*args)`, `fn` read now (a plain vectorcall: no keywords): a NEW
// reference.
inline PyObject* call_mod(const char* mod, const char* fn, std::initializer_list<PyObject*> args,
                          NoneEntry none = NoneEntry::kImport) {
    PyObject* f = mod_attr(mod, fn, none);
    if (f == nullptr) return nullptr;
    PyObject* r = PyObject_Vectorcall(f, args.begin(), args.size(), nullptr);
    Py_DECREF(f);
    return r;
}

}  // namespace dauntless::host::callout
