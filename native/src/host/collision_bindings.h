// native/src/host/collision_bindings.h
//
// THE COLLISION STEP'S BINDINGS (collision_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): collision_store.h, collision_geometry.h,
// collision_step.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

#include <vector>

#include "dauntless/combat/collision_step.h"   // RosterEntry

// THE COLLISION STEP'S ROSTER (collision_bindings.cc, THE COLLISION STEP'S
// INPUTS): the (kind, key) list combat_coll_roster holds for the next
// combat_coll_begin, and whether one is held. Written and read by the
// roster bindings (roster_bindings.cc: combat_coll_roster,
// combat_coll_roster_held), consumed by combat_coll_begin. Main thread, GIL
// held, as before.
//
// Global: file-private in host_bindings.cc until the Task 3 split; external
// since, on purpose: another file uses each name declared here (Task 5 slice
// 5O kept it all).
extern std::vector<dauntless::combat::RosterEntry> g_coll_roster;
extern bool g_coll_roster_held;

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace collision_bindings {
// combat_test_coll_is_warping, combat_test_coll_offset, combat_coll_get,
// combat_coll_set_overlay, combat_coll_add_overlay, combat_coll_set_on,
// combat_coll_set_disabled, combat_coll_forget, combat_coll_clear,
// combat_coll_frame_skips, combat_coll_reset_frame_skips,
// combat_coll_set_pieces, combat_test_coll_pieces,
// combat_test_coll_state_counts, combat_test_coll_chunk,
// coll_push_constants, coll_constants, combat_test_coll_snapshot,
// combat_test_coll_world_radius, combat_test_coll_closest_on_ellipsoid,
// combat_test_coll_piece_overlap, combat_test_coll_bubble_contact,
// combat_test_coll_hull_contact, combat_test_coll_shield_contact,
// combat_test_coll_scuff_radius, combat_coll_begin, combat_coll_next,
// combat_coll_end, combat_coll_refusals, combat_coll_reset_refusals.
void install(pybind11::module_& m);
}  // namespace collision_bindings
