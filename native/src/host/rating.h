// native/src/host/rating.h
//
// SELECTTARGET'S CANDIDATE RATING (`rating`, ai_memo_bindings.cc
// "SelectTarget's candidate rating"; C runtime phase 2 hygiene, Task 3
// slice 3.5; Ruling H-30: the rating family owns them). What another
// file's family calls is declared here: FireScript's Update (`fire`) and
// the GetTargetRating / TestCourseOverride C callables (`ppentry`).
// File-private in host_bindings.cc until the Task 3 split; external now
// (Task 5 narrows it). Declarations only.
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

namespace rating {

// `o.<name>()` as native code calls it (method_table.h THE RULE): the C
// function the method table installed, else by attribute.
pybind11::object ncall0(PyObject* o, const char* name, PyObject* pyname);

// `if (a == b):` / `if (a != b):` -- the comparison, then its truth.
bool py_eq(PyObject* a, PyObject* b);
bool py_ne(PyObject* a, PyObject* b);

// `d.__contains__(key)`: a plain dict's own test, else the object's method.
bool contains(PyObject* d, PyObject* key);

// combat_ai_target_rating's answer (and GetTargetRating's C callable's):
// the float rating, the SDK's -1 with no ship, or a str reason.
pybind11::object rate_or_reason(PyObject* inst, PyObject* target, PyObject* app);

}  // namespace rating
