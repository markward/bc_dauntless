// native/src/host/set_frames.h
//
// THE SET FRAMES AND THE PROFILE TABLE, natively (C runtime phase 2, T20
// slice 20-I3b commit C4; Ruling T20-13 I3-3; t20-deep-I-F.md "20-I3").
// What native_combat.py did for a Set row's frames (native App layer Stage
// 11+12 Task A3, frames_table.h; Stage 5b Task 7, the profile frame), moved
// out statement for statement (CC-5):
//
//   * THE PROFILE TABLE (the deleted `_profiles`): system -> (the map's
//     Profile object, held STRONGLY, its Profile row handle), in the order
//     the systems were registered. One row per system map, registered at
//     the first frame push that needs it; a new map object for the system
//     (resolve.reset_cache) replaces the row, and the old row's free is
//     recorded (THE DRAIN's unregister, combat_drain.h: C).
//   * THE SET LISTS (the deleted `_profile_sets`): system -> the sets whose
//     row was last pushed naming that system's Profile row, held WEAKLY (a
//     WeakSet's rule: a collected set is no member; one entry per set, by
//     identity). The ones pushed again when the system's row is replaced.
//   * push_set_frame(set) (the deleted push_set_frame, _push_row_frame,
//     _push_system_bodies, _resolve_frame, _profile_handle,
//     _new_profile_row, _profile_rows): the set's frames.frame_of on its row
//     (an interned system id, FRAME_OWN, or FRAME_UNRESOLVED with the raise
//     logged once per (type, text)), the system's bodies for the in-system
//     warp (travel_native.h set_system_bodies), the set's set-manager
//     membership (set_index.h member_push), then the RESOLVED profile frame
//     (the Profile row, the anchor, the star) with the stale-profile retry,
//     and the set added to its system's list.
//   * repush_set_frames() (the deleted one): every live Set row's frame
//     pushed again.
//
// What stays Python, called BY NAME at the call (callout.h; CC-4):
// frames.frame_of, resolve.map_of, the frame's, map's, bodies', star's and
// Profile's attributes (read as the Python read them, as often). (The
// once-lines are THE ONCE TABLE's, dev_log.h; the unregister is THE
// DRAIN's, combat_drain.h; the live test is THE LIVE FLAG, row_register.h:
// C, no longer native_combat names.)
//
// THE MAIN-THREAD RULE. push_set_frame has a REAL off-main caller (a mod
// thread's SetManager.AddSet renames the set: ruling AB-2; Ruling CPA-82):
// off the main thread it writes nothing and records ONE Call record in THE
// OFF-MAIN QUEUE (offmain_queue.h; label "push_set_frame", the set held
// weakly) that the main thread's drain replays through this body. The
// thread is checked FIRST. Every other writer here (repush_set_frames, the
// tables' clear, the profile replace's re-push of the system's other sets)
// refuses off the main thread FIRST: RuntimeError "<door>: off the main
// thread (the main thread only); nothing was written".
//
// CPA-66: no body holds a pointer or reference into a table across
// anything that can run Python or allocate; it copies into locals first.
// The replace's re-push runs Python (frame_of, map_of): each re-push finds
// the table as it stands then.
//
// Every function: the GIL held.
#pragma once

#include <Python.h>

#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::set_frames {

// THE PROFILE TABLE's system whose row is `profile`, BORROWED (the table
// holds it), or nullptr (none). No Python runs (fieldstr's belt lookup).
PyObject* system_named(std::int64_t profile);

// `_profiles.get(system)`'s handle, or -1 (REF_NONE) for no entry
// (combat_field_push_belt's two-argument form). Throws
// py::error_already_set (an unhashable system).
std::int64_t profile_of(PyObject* system);

// push_set_frame(set) (the set_frame_push binding's body: queued off the
// main thread): 0, or -1 with the error.
int push_set_frame_c(PyObject* set);

void install(pybind11::module_& m);

}  // namespace dauntless::host::set_frames
