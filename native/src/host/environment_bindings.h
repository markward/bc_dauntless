// native/src/host/environment_bindings.h
//
// THE ENVIRONMENT STAGES' BINDINGS (environment_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): nebula_track.h, radiation_step.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace environment_bindings {
// combat_env_event_hz.
void install_event_hz(pybind11::module_& m);
// combat_nebula_step, combat_nebula_ships_in_armed,
// combat_nebula_inside_any, combat_nebula_reset, combat_radiation_step,
// combat_radiation_outage_start, combat_radiation_outage_listed,
// combat_radiation_outages, combat_radiation_accumulators,
// combat_radiation_reset, combat_radiation_forget.
void install(pybind11::module_& m);
}  // namespace environment_bindings
