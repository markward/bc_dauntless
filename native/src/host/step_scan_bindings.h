// native/src/host/step_scan_bindings.h
//
// THE PER-STEP SCAN'S BINDINGS (step_scan_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): step_scan.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace step_scan_bindings {
// combat_step_scan, combat_step_roster_held, combat_step_serial,
// combat_step_reset, combat_step_counts, combat_step_reset_counts,
// combat_step_dump.
void install(pybind11::module_& m);
}  // namespace step_scan_bindings
