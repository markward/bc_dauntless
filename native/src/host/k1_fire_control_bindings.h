// native/src/host/k1_fire_control_bindings.h
//
// THE K1 FIRE-CONTROL KERNEL'S BINDINGS (k1_fire_control_bindings.cc;
// C runtime phase 2 hygiene, Task 3 slice 3.12): k1_fire_control.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace k1_fire_control_bindings {
// combat_k1_kinds, combat_k1_begin_pump, combat_k1_begin_system,
// combat_k1_begin_tractor, combat_k1_begin_dumb, combat_k1_begin_fire,
// combat_k1_result, combat_k1_can_fire, combat_k1_clear_depleted,
// combat_k1_weapon_target, combat_k1_next, combat_k1_walk_manual_offset,
// combat_k1_walk_offset, combat_k1_end, combat_k1_abandon, combat_k1_depth,
// combat_k1_counts, combat_k1_reset_counts, combat_k1_no_fire.
void install(pybind11::module_& m);
}  // namespace k1_fire_control_bindings
