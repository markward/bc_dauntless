// native/src/host/compute_release_bindings.h
//
// THE COMPUTE RELEASE'S BINDINGS (compute_release_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): compute_release.h,
// kernel_session.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace compute_release_bindings {
// combat_compute_take, combat_gil_probe_arm, combat_gil_probe_hold,
// combat_gil_probe_step, combat_compute_depth, gil_guard_compiled,
// combat_gil_probe_check, combat_gil_probe_take.
void install(pybind11::module_& m);
}  // namespace compute_release_bindings
