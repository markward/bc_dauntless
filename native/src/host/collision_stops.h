// native/src/host/collision_stops.h
//
// THE COLLISION WALK'S STOPS, NATIVE (native App layer Stage 11+12 Task C4,
// the stage's cut line; spec docs/superpowers/specs/2026-11-20-native-app-
// stage11-12-design.md §6.2 C4 and §6.3, rulings 4, 23 and 27). The walk of
// native/src/combat/src/collision_step.cc stops at each contact with a
// record; this file performs each stop's side effects in the deleted
// native_collisions._impact / _grind's order and resumes the walk. Python
// keeps the setup (engine/appc/native_collisions.py tick: the roster, its
// refusals, begin, the whole-frame Python fallback) and calls
// collisions_run once.
//
// THE LOOP (collisions_run(dt, ship_instances, objects) -> hits): each
// segment of the pair walk up to the next stop runs RELEASED
// (coll_next_step: released_compute at ComputeSite::Collisions, timer 12;
// C1's one release per segment, ruling 5); each stop runs with the GIL
// held, on the main thread, because its SDK event posts dispatch their
// handlers synchronously (event_bus.cc) and every later pair re-reads what
// they changed (SDK-forced; ruling 4: posts stay callouts, never effect-
// queue kinds). `objects` is the roster combat_coll_roster returned (a
// record's i / k index it). Per stop, by kind:
//   IMPACT  native_collisions._counts["impacts"] += 1; the points (below);
//           then the CALLOUTS, each looked up BY NAME on engine.appc.
//           collisions at its call (a patched one is called):
//             _emit_planet_collision(a, b);
//             unless a or b is a debris_chunk.DebrisChunk:
//               _emit_cloaked_collision(a, b),
//               _emit_object_collision(a, b, contact, abs(j), b_offset);
//           then, A before B, each movable side's HULL TRACE and DAMAGE
//           ENTRY (below); the hit (a, b, contact, v_rel) joins the result.
//   GRIND   native_collisions._counts["grinds"] += 1; the trace and damage
//           per movable side (grind arguments), no event, no hit.
//   ASK     native_collisions._ask(record, a, b, ship_instances, dt) BY
//           NAME (Python, unchanged; ruling 23), the record the dict
//           combat_coll_next returns (record_dict); a hit it returns joins
//           the result.
// A raise out of a callout (or the damage) propagates, as it did from the
// Python loop: the session is left as the Python left it.
//
// THE POINTS (the deleted _points / _tangents, object identity included:
// the damage reads `shield_point is hit_point`): ba = TGPoint3(boundary_a),
// bb = TGPoint3(boundary_b) (make_point: no __init__ runs). A bubble contact
// with the ship A: contact = ba, A's shield point ba; with the ship B:
// contact = bb, B's shield point frames.shifted(bb, b_offset, -1.0) (bb
// itself for a zero offset, else a new point); else contact = ba and no
// shield points. An IMPACT traces A from ba, a GRIND from a NEW point at
// boundary_a; B from frames.shifted(bb, b_offset, -1.0), a separate call
// (so a zero offset is bb itself again). The normals n_ab = (nx, ny, nz),
// n_ba = (-nx, -ny, -nz); the tangents points or None.
//
// THE HULL TRACE (collisions._trace_own_hull + combat._resolve_hit_point
// with sphere_fallback=False, ON THE SIM POSE, the CLAUDE.md "Native ship
// motion" rule for gameplay point queries): s = collisions.
// SCUFF_TRACE_STANDOFF_GU (read at the call), origin = boundary + n * s,
// direction -n, max_dist s + reach. The instance is `ship_instances.get(
// ship)` (a dict's own get: PyDict lookup, no Python; any other mapping's
// get is called); None (or no map) -> a MISS. Else the view offset (below)
// is read; an object that is not an InstanceId is a MISS (the Python
// binding raised TypeError, caught); a stale instance or one with no model
// is a MISS (caught there too). The trace is mesh_queries::ray_trace on the
// instance's hit pose (drawn=false: the sim source when set), the ray
// instance-relative (origin + view offset - instance_translation, each
// narrowed to float as pybind narrows a Python float), the hit point
// widened + the translation, then shifted back by the view offset. A MISS
// returns the boundary point ITSELF and the normal n; a hit a new point and
// the mesh normal.
//
// THE VIEW OFFSET (frames.view_offset(frames.containing_set(ship))): our
// design, equal to it at the walk: the viewed set is the frames rows'
// pushed scalar (frames_rows::view_handle(); host_loop pushes frames.
// viewing_set() right before the chunk tick, which runs right before this
// stage), the ship's set its Object row's _containing_set, the offset the
// rows' (step_scan.h offset_between, the K3/K4 / chunk reader); a zero
// offset or None -> no shift. A row-less object, or a frame the rows
// cannot answer (unresolved, a -2 / stale set handle), reads frames.
// view_offset(frames.containing_set(obj)) through Python, counted
// "python_view" (what frames.py raises there propagates, as it did). The
// one divergence: a handler that changes the VIEW mid-walk (none known in
// the SDK) is not seen until the next frame's push; the instance
// translations themselves are the last sync's, pushed with the previous
// view, so the live view was no more exact.
//
// THE DAMAGE ENTRY (combat.apply_hit -> native_combat.apply_hit, for the
// collision arguments; Python's call shape: (ship, damage, hit_point) +
// source, normal, ship_instances, weapon_type="collision", hit_tangent,
// decal_radius, decal_dent (1.0 impact / 0.0 grind), bypass_shields = not
// shielded, shield_point, and for an impact single_impact=True,
// shield_radius=flash_r):
//   0. TEST ONLY: native_collisions._damage_observer (None in play), read at
//      each entry, called with (args, kwargs) as combat.apply_hit was;
//   1. presentation_rng.check_gameplay("combat.apply_hit"), its fast path in
//      C (`_local.depth > 0`; only then is the Python called, to raise or
//      log);
//   2. step_memo.forget() in C (every `_tables` dict cleared, every
//      `_forget_hooks` callable called: the native memo's clear);
//   3. the native hit: off native_combat._MAIN_IDENT's thread, or a ship /
//      player / source handle the fast read cannot decide (no plain dict, a
//      no row), the whole entry is native_combat.apply_hit's Python
//      (counted "python_entry"); r_hit = float(combat.
//      PHASER_DEFAULT_DAMAGE_RADIUS) (weapon_splash_radius(None, None));
//      the player the current game's `_player` FIELD (engine.core.game.
//      _current_game; the Appc contract: no GetPlayer override is
//      honoured), a row-less one damage.h's kPlayerNoRow rule; the cheats
//      their flags AND _dauntless_host.developer_mode; the weapon codes
//      effect_queue._HIT_WEAPON_CODES / combat._WEAPON_TYPE_IDS' entries
//      for "collision"; then THE DAMAGE ENTRY (apply_hit_native: a debris
//      chunk first, else the Object row) under a reused applier context (a
//      fresh one when it is already installed: _dmg_call's rule). True
//      counts _dmg_counts["hits"]; "no_row" (a target with no row that is
//      no row-less type) is native_combat._dmg_no_row("hit"); there is no
//      Python body (C runtime phase 2 Task 12 deleted combat._apply_hit):
//      anything else raises;
//   5. step_memo.forget() again, also when the entry raised.
//
// Bindings (install):
//   collisions_run(dt, ship_instances, objects) -> [(a, b, contact, v_rel)]
//   collisions_stop_counts() -> {"python_entry": n, "python_view": n}
//                               since the last collisions_reset_stop_counts
//   collisions_reset_stop_counts()
//
// Holds no Python object between calls (the applier context's pins are
// emptied after each entry): nothing for the mission resets to drop.
#pragma once

#include <Python.h>

#include <optional>

#include <pybind11/pybind11.h>

#include "dauntless/combat/collision_step.h"
#include "dauntless/combat/damage.h"

namespace dauntless::host::collision_stops {

// One segment of the pair walk, up to the next stop or the end, with the
// GIL released (released_compute at ComputeSite::Collisions). Defined in
// host_bindings.cc beside released_compute; the combat_coll_next binding
// steps through it too. Throws as the walk throws (pybind translates).
std::optional<dauntless::combat::CollRecord> coll_next_step();

// THE DAMAGE ENTRY for a C caller (host_bindings.cc hit_entry): a debris
// chunk or torpedo `target` reported row-less, else its Object row's
// representability and damage.h apply_hit, under the applier context
// `ctx` (installed for the call, the previous one restored and the pins
// emptied after; dmg_fast_run). `in.ship` is set from `target`. True or
// "no_row": a new reference; nullptr with a Python error set (a fallback
// raises). Defined in host_bindings.cc beside the fast damage entries.
PyObject* apply_hit_native(const dauntless::combat::HitInput& in,
                           const dauntless::combat::DamageContext& dc,
                           PyObject* target, PyObject* source, PyObject* ctx);

// A stop as the combat_coll_next binding returns it (the dict
// native_collisions._ask reads).
pybind11::dict record_dict(const dauntless::combat::CollRecord& r);

void install(pybind11::module_& m);

}  // namespace dauntless::host::collision_stops
