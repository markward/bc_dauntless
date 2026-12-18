// native/src/host/render_reconcile.h
//
// THE NATIVE RECONCILE DIFF (native App layer Stage 11+12 Task D3; spec
// docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2
// D3, ruling 12; our design).
//
// engine/host_loop.py `_reconcile_runtime_instances`'s viewed-frame branch,
// its walk and its scope decisions (system-frames Plan 3 Task 3, Ruling 4)
// in C, the deleted Python's order and arithmetic exactly:
//
//   for each set of App.g_kSetManager._sets.values() (the set index's
//   pushed order, after the manager sync: native_roster.h set_order), in
//   the VIEWED frame or the PLAYER's frame (frames.offset_between(view,
//   set), then (player's set, set): the Set rows' frames, frames_rows.h; a
//   set with no live Set row or an unresolved frame is a counted refusal,
//   no frame (`rowless_offsets`; T20 slice 20-Xb X-2); the player's set is an ObjectClass's C GetContainingSet
//   (a patch or an override seen by Python callers only; checkpoint A
//   sweep A8c-4), and only a player that is no ObjectClass is asked by
//   attribute, counted `python_containing`: its type's GetContainingSet
//   called directly, a marked app_surface stub included -- the deleted
//   frames.containing_set's stub filter is not applied; no production
//   player is no ObjectClass):
//     for each ShipClass of list(set._objects.values()) (the set index's
//     entries, slot order, multiplicity and LEAVING entries included, the
//     ship flag: native_roster.h set_ships):
//       the player: visible iff the set is in the viewed frame;
//       out of the viewed frame: hidden;
//       no cull centre: no decision;
//       else render_scope.within_draw_distance(GetWorldLocation() + the
//       view offset, centre, shown) -- the SIM pose: the ship's C
//       getter's transform store read (routed by TYPE, frames_rows.h
//       sim_world_location: a patched or overridden GetWorldLocation is
//       never called); never the drawn pose -- `shown` = realized and
//       its instance not scope-hidden
//       when the walk began (the deleted `hidden = session.scope_hidden`
//       snapshot);
//       unrealized (no roster entry, or a None value): queued for realize
//       when it is the player, visible, or undecided in the viewed set
//       itself; the off-frame player is decided hidden after its realize;
//     then the set's realize list is handed to `realize(set, ships)`
//     (Python's unchanged realize_set_objects) BEFORE the next set is
//     walked, and the set's decisions are applied after it (the scope bit
//     on every roster entry holding the ship's instance, as hide_set):
//     the deleted loop's order, so a ship held by two kept sets is
//     realized in the first and decided in the second;
//   then the TEARDOWN list: every roster entry, in roster (map) order,
//   whose ship is in no kept set, as (ship, instance). Python runs its
//   unchanged teardown body on each.
// Steady state: no realize call, an empty list, no Python run (engine
// objects: the stock getters' reads are made here).
//
// THE SCOPE ARITHMETIC (render_scope.within_draw_distance, deleted): the
// limit SHIP_DRAW_DISTANCE_GU, times (1 + SHIP_DRAW_HYSTERESIS) when
// shown; dx*dx + dy*dy + dz*dz <= limit*limit, left to right. This TU is
// on DAUNTLESS_HOST_EXACT_FP_SOURCES (no contraction), so it rounds as
// Python did. The two constants are pushed by engine/systems/render_scope.py
// at its import (render_reconcile_configure); a call before it raises.
//
// THREADS (ruling AB-2): it writes the hide mask's scope bit: main thread
// only (store_offmain::require_main), never during a released compute.
//
// Holds no Python object between calls (nothing for the resets).
//
// Bindings (install):
//   render_reconcile_configure(distance, hysteresis)
//   render_reconcile(view, player, centre, realize) -> [(ship, iid)]
//       view: the viewed set (not None); player: the game's player or
//       None; centre: (x, y, z) in view coordinates or None; realize:
//       realize(set, ships) for each set with ships to realize
//   render_reconcile_counts() -> {"rowless_offsets", "python_containing": n}
//   render_reconcile_reset_counts()      (reset_mission_state)
//   render_reconcile_ships(set) -> list  the walk's read of a set's ships
//                                        (tests)
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::render_reconcile {

void install(pybind11::module_& m);

}  // namespace dauntless::host::render_reconcile
