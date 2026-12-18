// native/src/host/defensive_cloak_bindings.h
//
// THE DEFENSIVE-CLOAK CONTROLLER'S BINDINGS (defensive_cloak_bindings.cc;
// C runtime phase 2 hygiene, Task 3 slice 3.12): defensive_cloak.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace defensive_cloak_bindings {
// combat_defensive_cloak_step, combat_defensive_cloak_state,
// combat_defensive_cloak_set, combat_defensive_cloak_reset.
void install(pybind11::module_& m);
}  // namespace defensive_cloak_bindings
