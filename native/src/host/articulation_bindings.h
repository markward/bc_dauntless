// native/src/host/articulation_bindings.h
//
// THE ARTICULATION BINDINGS (articulation_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): the rig store's and the articulation
// step's reads (mirror.h, articulation_step.h).
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace articulation_bindings {
// art_rig_pushed, combat_rig_unrepresentable, combat_rig_leaves,
// combat_art_refusal_names, combat_art_poses, combat_art_transitions,
// combat_art_state.
void install(pybind11::module_& m);
}  // namespace articulation_bindings
