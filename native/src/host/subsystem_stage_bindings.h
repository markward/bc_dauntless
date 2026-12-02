// native/src/host/subsystem_stage_bindings.h
//
// THE SUBSYSTEM STAGE'S BINDINGS (subsystem_stage_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): subsystem_step.h's walk.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace subsystem_stage_bindings {
// combat_subsys_kinds, combat_SubsystemSession, combat_subsys_roster,
// combat_subsys_run, combat_subsys_skips, combat_subsys_skip_counts,
// combat_subsys_skip_counts_reset.
void install(pybind11::module_& m);
}  // namespace subsystem_stage_bindings
