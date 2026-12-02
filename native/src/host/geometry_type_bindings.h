// native/src/host/geometry_type_bindings.h
//
// THE GEOMETRY AND TYPE FAMILY (geometry_type_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.3): the TGPoint3 / TGMatrix3 constructors, IsTypeOf
// and the Python-exact math test bindings. Declarations only.
//
// make_point_nothrow, make_matrix and registered_{point,matrix}_type are
// declared where their C callers already find them (app_rows.h); the C
// bodies of IsTypeOf for C callers in is_type_of.h; transform_point's C body
// in getters_internal.h.
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

// IsTypeOf's own namespace (file-private in host_bindings.cc until the Task
// 3 split; external since, on purpose: another file uses each name declared
// here, and Task 5 slice 5O made the family's other names file-private).
// ShipSubsystem.IsTypeOf's body, which FireScript's Update (`fire`,
// fire_script_bindings.cc) calls directly: a new reference (int 0 / 1), or
// nullptr with a Python error; it may throw py::error_already_set (its
// host's first import).
namespace istype {
PyObject* subsystem_is_type_of(PyObject* obj, PyObject* cls);
}  // namespace istype

// The family's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace, not
// dauntless::host::: the moved statements name `istype::` and resolve it
// from the global scope, as they did inside PYBIND11_MODULE (from inside
// dauntless::host, `istype::` would find dauntless::host::istype).
namespace geometry_type {
// benchmark-only bindings, point_register / point_make, matrix_register /
// matrix_make, transform_point, is_type_of, subsystem_is_type_of,
// subsystem_class_for_ct_register.
void install_constructors(pybind11::module_& m);
// point_copy, bench_slots_point, bench_NativePoint, bench_native_point,
// bench_position_view.
void install_point_copy(pybind11::module_& m);
// combat_test_*: the combat library's Python-exact primitives.
void install_exact_math(pybind11::module_& m);
}  // namespace geometry_type
