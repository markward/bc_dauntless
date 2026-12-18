// native/src/host/rock_ghosts.h
//
// ROCK GHOST PAIRS, NATIVE (native App layer Stage 11+12 Task C3; spec
// docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6.2
// C3, ruling 20). When a rock breaks up (rocks_native.h THE BREAK-UP, C
// since T20 slice 20-R3a), every pair of the rock, its major pieces and its
// killer is masked from colliding (THE GHOSTING below: the C twin of the
// deleted death._set_pairs, per event) and becomes a GHOST PAIR here: {a, b,
// time_left = breakup.kGhostMaxTime}, appended by the ghosting in its order
// (every pair i < j of the list). The table replaces the deleted
// `death._ghosts` list, `_advance_ghosts`, `_remove_entries` and
// collisions.ghost_peer_gone / spheres_clear (their only caller).
//
// THE WALK (ghosts_advance(dt), from rocks.death.advance before the dying
// countdown; the deleted body, statement for statement). A SNAPSHOT of the
// table, each entry in order:
//   time_left -= dt;
//   GONE(a) or GONE(b)            -> done
//   elif time_left <= 0.0         -> done
//   else try: CLEAR(a, b, breakup.kGhostSeparationMarginGU)
//        except Exception: dev_mode.log_swallowed("rock ghost separation")
//                          and clear = True (fail open, logged)
//        not clear -> next entry; clear -> done
//   then the UNMASK: for (x, y) in ((a, b), (b, a)): skipped when
//   getattr(type(x), "EnableCollisionsWith", None) is None, else
//   x.EnableCollisionsWith(y, 1) BY ATTRIBUTE (an ACTION: the 9+10 patch
//   rule), each call under its own swallow "rock piece collision mask".
// Then only what the walk processed is removed, by identity: a pair a
// callout appended meanwhile survives, and a raise out of GONE (not
// swallowed, as before) leaves the table unpruned.
//
// THE PEER (spec §12: production objects have rows; a row-less one is read
// through its attributes, as the deleted Python read it). Each read
// classifies the peer:
//   None              GONE.
//   a DebrisChunk     (isinstance debris_chunk.DebrisChunk) GONE unless it is
//                     live (debris_chunks::is_live: `any(c is chunk for c in
//                     live())`); its set, location and radius are its
//                     record's (the C getters' reads).
//   a live Object row (its handle, the row the mirror still names): STATE READS
//                     (the 9+10 patch rule: an override of IsDead,
//                     GetContainingSet, GetWorldLocation or GetRadius is not
//                     seen). GONE: `_dead` when the row is_damageable (the
//                     class fact for "has IsDead"; the read under the swallow
//                     "ghost peer IsDead"), else / then `_containing_set` is
//                     None. Location: the stock GetWorldLocation body (the
//                     transform store); radius: the stock GetRadius body
//                     (`_radius` x the guarded `_scale`); the boundary shrink
//                     1.0 for an is_rock row, else collisions.COLLISION_
//                     RADIUS_SCALE.
//   a stale row       (its handle names a row the mirror freed, perhaps reused
//                     by another object since: handle generations; Review
//                     Focus 4) GONE, counted "stale", nothing read. The
//                     deleted Python raised there (its getters' AttributeError
//                     from GetContainingSet, out of the walk): our design
//                     for a state no production door makes (only a test's
//                     row free leaves the handle behind).
//   a row-less ObjectClass (no Object row: its parked record; checkpoint A
//                     sweep A8c-4) its C functions, overrides not seen: GONE
//                     its C IsDead where an App class declares one (under
//                     the swallow), then its C GetContainingSet is None;
//                     location, radius and rock flag as a row peer's.
//   anything else     (no ObjectClass: a test double, a mod object) the
//                     deleted Python's reads through the C-API, in its order,
//                     counted "rowless": getattr(type(obj), "IsDead", None)
//                     called under its swallow, frames.containing_set(obj),
//                     obj.GetWorldLocation(), collisions.contact_radius(obj)
//                     (each module function looked up at the call).
// CLEAR (spheres_clear's order): the containing set of a, of b; their frame
// offset by THE HOST FRAME RULE (frames_rows.h offset_between_sets, the one
// C copy of frames.offset_between; T20 slice 20-Z2 A5): one set -> zero,
// two sets -> the rows' frames; a set the rows cannot answer (no live Set
// row, an unresolved frame) is a counted refusal ("rowless_offsets", one
// log line per reason), no frames.py call; None -> clear; then a's and
// b's locations (b's shifted
// by the offset unless it is zero), contact radii, `float(margin)`:
//   dx*dx + dy*dy + dz*dz >= (ra + rb + margin)^2.
//
// GC (our design; countdown_walks.h's rule): the table is a process-wide C
// root holding its objects strongly, as the module list did; nothing here
// is GC-tracked. Emptied by rocks.death.reset() (host_loop.
// reset_mission_state, mission_change) and tests/helpers/in_flight.py
// IN_FLIGHT_RESETS (`ghosts_clear`).
//
// Bindings (install):
//   ghosts_add(objs)          every pair i < j of `objs`, in order
//   ghosts_advance(dt)        THE WALK
//   ghosts_entries() -> [{"a", "b", "time_left"}]   fresh dicts, in order
//   ghosts_clear()            empty the table (and the counts)
//   ghosts_counts() -> {"rowless": n, "stale": n, "rowless_offsets": n}
// Main thread, the GIL held; each refuses inside a released compute.
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::rock_ghosts {

void install(pybind11::module_& m);

// THE GHOSTING (the deleted rocks.death._ghost and _set_pairs(objs, False);
// T20 slice 20-R3a; the binding rock_death_ghost_body is rocks.death._ghost):
// the thread first (RuntimeError off the main thread), the compute refusal;
// EnableCollisionsWith(y, 0) both ways for every pair i < j of `objs`, in
// order, raise-safe per pair ("rock piece collision mask"; a
// DamageableObject's C function by call_fixed; a type no App class declares
// it on probed on its type: skipped without it, a Planet, else called by
// attribute); then ghosts_add(objs). 0, or -1 with the error.
int ghost(PyObject* objs) noexcept;

}  // namespace dauntless::host::rock_ghosts
