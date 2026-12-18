// native/src/host/k0_charging_bindings.h
//
// THE K0 CHARGING KERNEL'S BINDINGS (k0_charging_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): k0_charging.h's session.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace k0_charging_bindings {
// combat_k0_kinds, combat_k0_begin, combat_k0_next, combat_k0_end,
// combat_k0_abandon, combat_k0_open, combat_k0_counts.
void install(pybind11::module_& m);
// combat_k0_reset_counts.
void install_reset_counts(pybind11::module_& m);
}  // namespace k0_charging_bindings
