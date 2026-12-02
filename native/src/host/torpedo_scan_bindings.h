// native/src/host/torpedo_scan_bindings.h
//
// THE INCOMING-TORPEDO TABLE'S BINDINGS (torpedo_scan_bindings.cc; C
// runtime phase 2 hygiene, Task 3, Ruling H-27 (e): outside the combat
// mirror scope, so its own file). Declarations only.
#pragma once

#include <pybind11/pybind11.h>

// The block's install, called at its old place in PYBIND11_MODULE
// (host_bindings.cc). A global namespace, not dauntless::host:: (Ruling
// H-32).
namespace torpedo_scan_bindings {
// torpedo_scan_add, torpedo_scan_remove, torpedo_scan_set_velocity,
// torpedo_scan_set_source, torpedo_scan_set_group, torpedo_scan_velocity,
// torpedo_scan_clear, torpedo_scan_size, torpedo_scan_incoming.
void install(pybind11::module_& m);
}  // namespace torpedo_scan_bindings
