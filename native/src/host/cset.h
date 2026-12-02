// native/src/host/cset.h
//
// AN OBJECT'S CONTAINING SET, FROM ITS OBJECT ROW (`cset`, host_bindings.cc
// "An object's containing set, from its Object row"; C runtime phase 2
// hygiene, Task 3 slice 3.10; Ruling H-30: the set index family owns it).
// What another file's family calls is declared here: the field strength
// family (field_strength_bindings.cc). Global, as the namespace was
// (anonymous) in host_bindings.cc. Declarations only.
#pragma once

#include <Python.h>

#include <cstdint>

namespace cset {

// 1: *out is what GetContainingSet answers, BORROWED (Py_None, or the set
// the record names), and *row the record's handle (-1 for None,
// kRefUnrepresentable at -2, else a Set row). 0: not answered here (an
// object with no Object row). Never leaves an error set.
int read(PyObject* obj, PyObject** out, std::int64_t* row);

}  // namespace cset
