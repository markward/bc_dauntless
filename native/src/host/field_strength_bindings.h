// native/src/host/field_strength_bindings.h
//
// THE FIELD STRENGTH FAMILY (field_strength_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.10): native subsystems_hidden (`fieldstr`) and
// far_tier's field pushes. Declarations only.
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include <optional>

// What another file's family calls (Ruling H-30: this family owns it): the
// FireScript sync (`firesync`, fire_script_bindings.cc). File-private in
// host_bindings.cc until the Task 3 split; external since, on purpose:
// another file uses each name declared here (Task 5 slice 5O made the
// family's other names file-private).
namespace fieldstr {
// sensor_media.subsystems_hidden(obj). `probe`: nullopt where a fallback
// would be taken, and none is taken or counted (the test binding).
std::optional<bool> subsystems_hidden(PyObject* obj, bool probe);
}  // namespace fieldstr

// The family's module-body block, called at its old place in
// PYBIND11_MODULE (host_bindings.cc). A global namespace, not
// dauntless::host:: (Ruling H-32).
namespace field_strength_bindings {
// combat_field_push_tiles, combat_field_push_belt, combat_field_clear,
// combat_field_counts, combat_field_reset_counts, combat_field_dump,
// combat_subsystems_hidden, combat_subsystems_hidden_native,
// combat_field_strength_native.
void install(pybind11::module_& m);
}  // namespace field_strength_bindings
