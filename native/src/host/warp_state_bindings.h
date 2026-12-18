// native/src/host/warp_state_bindings.h
//
// THE WARP-STATE STEP'S BINDINGS (warp_state_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): warp_in_step.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace warp_state_bindings {
// combat_warp_states_step, combat_warp_sub_step, combat_warp_in_constants.
void install(pybind11::module_& m);
}  // namespace warp_state_bindings
