// native/src/host/roster_bindings.h
//
// THE NATIVE ROSTERS' BINDINGS (roster_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): roster::Kind reads (native_roster.h).
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace roster_bindings {
// combat_roster_objects, combat_roster, combat_roster_object_list,
// combat_step_roster, combat_collidables, combat_coll_roster,
// combat_coll_roster_held, combat_k2_planets, combat_RosterIter,
// combat_roster_iter.
void install(pybind11::module_& m);
}  // namespace roster_bindings
