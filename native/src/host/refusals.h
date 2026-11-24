// native/src/host/refusals.h
//
// THE SETTER REFUSAL: a value a native setter's row cannot hold raises the
// deleted native_combat._cannot_hold's TypeError and is counted in
// native_combat.setter_refusals() under the field's name (checkpoint A
// sweep 13r-m8; our design). ONE copy, header-only: ships_native.cc,
// ai_native_objects.cc and ship_motion_native.cc's setpoint (R-t14-4) all
// call it. The count is the one place a later task moves into C (T20,
// 17-m5): today it is `native_combat._setter_refusals[name] += 1`, read at
// every call through callout.h (never held).
//
// The text is the deleted Python's, `"%s cannot hold %r: %s" % (name,
// type(value).__name__, why)`: the type's __name__ QUOTED, as %r printed
// it (the copies this replaced printed it bare).
#pragma once

#include <Python.h>

#include "callout.h"

namespace dauntless::host::refusals {

// native_combat._setter_refusals[name] += 1. Best effort: a failure to count
// is dropped (no error is left set); any error set on entry is kept.
inline void count(PyObject* name) {
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyObject* counts = callout::mod_attr("engine.appc.native_combat", "_setter_refusals");
    if (counts != nullptr && PyDict_Check(counts)) {
        PyObject* was = PyDict_GetItemWithError(counts, name);
        const long long c = was != nullptr ? PyLong_AsLongLong(was) : 0;
        PyObject* now = PyErr_Occurred() ? nullptr : PyLong_FromLongLong(c + 1);
        if (now != nullptr) {
            PyDict_SetItem(counts, name, now);
            Py_DECREF(now);
        }
    }
    Py_XDECREF(counts);
    PyErr_Clear();
    PyErr_Restore(t, v, tb);
}

inline void count(const char* name) {
    PyObject* key = PyUnicode_FromString(name);
    if (key == nullptr) {
        PyErr_Clear();
        return;
    }
    count(key);
    Py_DECREF(key);
}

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
