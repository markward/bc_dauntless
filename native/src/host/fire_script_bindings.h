// native/src/host/fire_script_bindings.h
//
// THE FIRE SCRIPT FAMILY (fire_script_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.6): FireScript's Update (`fire`), its C callable
// (`fireupd`; fireupd.h declares what another file calls of it) and the
// FireScript target-subsystem sync (`firesync`; its C entry is
// host_bindings.h's fire_sync::sync_target_subsystem). Declarations only.
#pragma once

#include <pybind11/pybind11.h>

// The family's registrations, each called at its old place in
// PYBIND11_MODULE (host_bindings.cc). A global namespace, not
// dauntless::host:: (Ruling H-32).
namespace fire_script_bindings {
// make_fire_update, combat_ai_fire_rng_draws: right after the shared
// registration loop, where it held them (Ruling H-26a REVISED).
void install_fireupd(pybind11::module_& m);
// fire_sync_set_observer, fire_sync_target_subsystem, _test_object_by_id.
void install_firesync(pybind11::module_& m);
// combat_ai_fire_update, combat_ai_fire_read_acceleration.
void install_update(pybind11::module_& m);
}  // namespace fire_script_bindings
