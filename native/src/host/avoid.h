// native/src/host/avoid.h
//
// THE AVOIDANCE SCAN'S READERS (`avoid`, host_bindings.cc "AvoidObstacles'
// obstacle scan"; C runtime phase 2 hygiene, Task 3 slice 3.9; Ruling H-30:
// the avoid family owns them). What another file's family calls is declared
// here: GetNearObjects' cached query (`proxnear`,
// proximity_query_bindings.cc). Global, as the namespace was (anonymous) in
// host_bindings.cc. Declarations only.
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cstdint>

#include "pyhelp.h"   // pyhelp::truth

namespace avoid {

// The interned string `s`, held for good; throws py::error_already_set.
PyObject* intern(const char* s);

// `o` owned, or py::error_already_set when it is nullptr.
pybind11::object own(PyObject* o);

using pyhelp::truth;

// How many radius reads row_radius_dict answered in C (the Object row, or a
// row-less object's dict). TEST ONLY (_test_radius_row_reads).
extern std::uint64_t g_row_radius_reads;

// ObjectClass.GetRadius's body on `o`'s native record; false (no error
// set) for an object with no record.
bool row_radius_dict(PyObject* o, PyObject* d, double& out);

// `t` is an ObjectClass, so its instances' radius is their record's.
bool type_reads_row_radius(PyTypeObject* t);

// ObjectClass.GetRadius: the row read, else the two attributes as plain
// floats. False (no error set) when not read here.
bool read_radius(PyObject* o, double& out);

}  // namespace avoid
