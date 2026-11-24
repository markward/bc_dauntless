// native/src/host/audio_attach.h
//
// THE ATTACHED-SOURCE TABLE AND ITS PUMP (native App layer Stage 11+12
// Task E1; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-
// design.md §8.2 E1, ruling 15; our design). Replaces engine/audio/
// attached_sources.py's `_attached` dict of `_Entry`s and the body of its
// per-frame `pump` (guide §7: BC copies an AttachToNode'd sound's node
// world transform into its emitter every frame; we have no scene graph, so
// the "node" is the `_ObjectNodeRef` GetNode() hands back, or whatever
// object a script attached).
//
// RECORDS, keyed by the playing id (the deleted dict's key), in insertion
// order (a re-attach of a playing id replaces its record IN PLACE: its
// order kept, its previous position forgotten, as a new `_Entry` under the
// same dict key). Each holds the node (a strong reference, as the `_Entry`
// did: an `_ObjectNodeRef` is itself weak to its owner) and the previous
// pumped position. Two kinds:
//
//   * a ROW record (audio_attach): the node is an `_ObjectNodeRef` whose
//     owner has a live Object row. The owner is named by its row handle
//     (index + generation): the row object table (rowobj, one weak
//     reference a row) gives the owner back, or nothing once it died
//     (the `_ObjectNodeRef`'s weak reference dies with it) -- and nothing
//     for a row freed and reused by a new object (the generation differs):
//     the record reads as gone, never follows the new object;
//   * a NODE record (audio_attach_node; and audio_attach for an owner with
//     no live Object row): any other node (a torpedo's, a subsystem's, a
//     test double). The pump reads it through the C-API exactly as the
//     deleted node_world_position did, counted (python_nodes: §12, the 9+10
//     "copy the deleted Python's outcome" rule).
//
// THE PUMP (audio_pump(dt, view); host_loop.tick_audio once a frame, after
// scene_scope.set_active_frame, with the viewed set it computed:
// frames.viewing_set(), the set the deleted node_world_position asked for
// per entry). Per record, in order (a snapshot: a record a callout detaches
// is skipped, one a callout adds waits for the next pump):
//   1. the source finished (AudioSystem::is_finished, or no audio system:
//      `_PlayingSound.is_live`'s rule) -> the record is dropped;
//   2. the position (node_world_position's outcome), None -> dropped:
//      ROW record: the owner gone -> None; its GetWorldLocation where the
//      call reaches the stock fixed getter (method_getters' g_loc_verdicts)
//      is the transform store's SIM position read here (no point built);
//      a class or instance with its own GetWorldLocation is called by
//      attribute, counted (python_locations). The owner's containing set:
//      an ObjectClass's C GetContainingSet (a patch or an override seen by
//      Python callers only; checkpoint A sweep A8c-4); only an owner that
//      is no ObjectClass is asked by attribute, counted python_containing.
//      NODE record: getattr(node, "GetWorldLocation", None); None -> None;
//      the call raising an Exception -> None; a None point -> None; x / y /
//      z read with getattr(..., None), each isinstance(int, float) or None;
//      float() of each; the containing set by frames.containing_set(node).
//      Either kind: a raising location read (an Exception) is None; any
//      other error propagates, as it did.
//      The frame: no view or no containing set -> the raw position; else
//      frames.offset_between(view, set) over the Set rows (frames_rows.h:
//      one set zero, the same system frame the anchors' difference, else
//      None -> dropped), a set with no live Set row or an unresolved frame
//      asking frames.offset_between itself, counted (python_offsets); the
//      offset ADDED (so -0.0 + 0.0 rounds as Python's did);
//   3. AudioSystem::set_position(pid, float(x), float(y), float(z));
//   4. the velocity: (pos - prev) / dt with a previous position and dt >
//      0, zeroed when |v|^2 >= c^2 (c = kSpeedOfSoundGU as a double, its
//      square std::pow'd as Python's `** 2`): the discontinuity guard;
//      else zero; AudioSystem::set_velocity, float-cast;
//   5. prev = pos.
// The backend is the host's audio instance (dauntless::audio::system()),
// read at each call as the deleted `_audio.*` calls read it. Exact-FP
// (DAUNTLESS_HOST_EXACT_FP_SOURCES): the double arithmetic is Python's.
//
// THREADS (ruling AB-2 applied). attach / detach are reached from SDK
// script paths (TGSound.Play, _PlayingSound.Stop) on whatever thread a mod
// runs them: a real off-main caller. No released compute reads the table
// (the pump runs on the main thread, GIL held), so a write from any thread
// lands at once under the GIL, as the deleted dict's did (no queue: a
// queued attach would change what owner_frame answers until the drain).
// The pump is a host-only door: off the main thread it raises
// RuntimeError (store_offmain::require_main), and refuses inside a
// released compute.
//
// Emptied (records and counts) by audio_attach_clear: tests/helpers/
// in_flight.py IN_FLIGHT_RESETS (per test / per harness arm). NOT by
// engine.host_loop.reset_mission_state: the deleted dict survived a mission
// swap, and an owner can (the in-transit player carried in the "warp" set
// across a warp mission change), so its sound keeps following it; a record
// whose owner the swap freed drops at the next pump (owner gone).
//
// Bindings (install):
//   audio_attach(pid, owner, node) -> bool   a record for `node`, an
//                                     `_ObjectNodeRef` of `owner`: a ROW
//                                     record (True) when `owner` has a live
//                                     Object row, else a NODE record
//   audio_attach_node(pid, node)      a NODE record
//   audio_detach(pid)                 the record dropped (none: nothing)
//   audio_pump(dt, view)              the pump (view: the viewed set or
//                                     None)
//   audio_attached() -> [pid]         the records' ids, in order
//   audio_attached_prev(pid) -> (x, y, z) | None
//                                     the previous position; KeyError: no
//                                     record
//   audio_attached_node(pid) -> node | None
//                                     the record's node (None: no record)
//   audio_attach_counts() -> dict     python_nodes, python_locations,
//                                     python_containing, python_offsets
//   audio_attach_clear()              every record and count dropped
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::audio_attach {

void install(pybind11::module_& m);

}  // namespace dauntless::host::audio_attach
