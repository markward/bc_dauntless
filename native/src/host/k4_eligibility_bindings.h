// native/src/host/k4_eligibility_bindings.h
//
// THE K4 ELIGIBILITY KERNEL'S BINDINGS (k4_eligibility_bindings.cc; C
// runtime phase 2 hygiene, Task 3 slice 3.12): k4_eligibility.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace k4_eligibility_bindings {
// combat_k4_eligible.
void install_eligible(pybind11::module_& m);
// combat_k4_counts, combat_k4_reset_counts.
void install_counts(pybind11::module_& m);
}  // namespace k4_eligibility_bindings
