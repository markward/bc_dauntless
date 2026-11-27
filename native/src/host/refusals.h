// native/src/host/refusals.h
//
// THE SETTER REFUSAL: a value a native setter's record cannot hold raises
// TypeError "<name> cannot hold '<type>': <why>" and is counted under the
// member's name (checkpoint A sweep 13r-m8; our design). ONE copy:
// ships_native.cc, ai_native_objects.cc, ship_motion_native.cc's setpoint
// (R-t14-4), the subsystem, object and watcher records all call it.
//
// THE COUNTER is C state (C runtime phase 2 Task 20 slice 20-G1, decision
// G1-1; refusals.cc): {member name: refusals since the last clear}, in
// first-refusal order. `_dauntless_host.setter_refusals()` reads it as a
// fresh dict (native_combat.setter_refusals is that binding);
// `setter_refusals_clear()` empties it (native_combat.reset() and the
// per-test reset), THE MAIN-THREAD RULE first. A count is written with the
// GIL held, by a setter's refusal; no released compute reads the counter.
// Whether a refusing setter checks the main thread before its value check
// is that setter's own order (77 call sites, not audited one by one: the
// T21 review's M2 softening; tests/unit/test_offmain_ratchet.py proves the
// bindings that refuse off the main thread).
//
// The text is the deleted Python's, `"%s cannot hold %r: %s" % (name,
// type(value).__name__, why)`: the type's __name__ QUOTED, as %r printed
// it (the copies this replaced printed it bare).
#pragma once

#include <Python.h>

namespace dauntless::host::refusals {

// One more refusal under `name`. Best effort: a failure to count (a name
// that is no str, no memory) is dropped; any error set on entry is kept and
// none is left set.
void count(PyObject* name);
void count(const char* name);

// The bindings (setter_refusals, setter_refusals_clear). 0, or -1.
int install(PyObject* module);

// The refusal: counted under `name`, then TypeError "<name> cannot hold
// '<type>': <why>". -1.
inline int cannot_hold(PyObject* name, PyObject* value, const char* why) {
    count(name);
    PyObject* type_name = PyType_GetName(Py_TYPE(value));
    if (type_name == nullptr) return -1;
    PyErr_Format(PyExc_TypeError, "%U cannot hold %R: %s", name, type_name, why);
    Py_DECREF(type_name);
    return -1;
}

inline int cannot_hold(const char* name, PyObject* value, const char* why) {
    PyObject* key = PyUnicode_FromString(name);
    if (key == nullptr) return -1;
    const int rc = cannot_hold(key, value, why);
    Py_DECREF(key);
    return rc;
}

}  // namespace dauntless::host::refusals
