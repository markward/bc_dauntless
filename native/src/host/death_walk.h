// native/src/host/death_walk.h
//
// The ship death walk's Python surface (native App layer Stage 9+10 Task
// C1; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §6.2 C1). The table and its rules are death_walk_core.h (Python-free,
// gtested); this file owns the ONE process-wide table and binds it into
// _dauntless_host, where engine/appc/ship_death.py takes its functions
// (names kept: advance, forget, entries, is_targetable_wreck,
// _clear_target_locks; tests call death_mark_dead itself):
//
//   (No install: every callout is a C call -- the blast, the final
//   barrage, the ET_OBJECT_DESTROYED broadcast and an evicted hulk's removal
//   (death_native.h fire_blast / fire_final / broadcast_destroyed_ship /
//   remove_ship; C runtime phase 2 Task 12 slice 3d, Ruling OVR-1 slice 4d),
//   the swallow log (dev_log.h log_swallowed; slice 4c) and the tree release
//   (ai_teardown_native.h release_tree; slice 4e-ii): a module attribute
//   replaced later is never called by the walk. The (holder, name) callout
//   pair `death_install` took is gone.)
//   death_begin(ship, duration, blasts, rand)
//       `_active.append(...)`: throes for `duration` s, the cascade's plan
//       `blasts` (float() each), `rand` the blasts' stream (None: S1).
//   death_advance(dt)      ship_death.advance (death_walk_core.h)
//   death_forget(ship)     ship_death.forget
//   death_reset()          `_active.clear()`
//   death_entries()        the readback: [{"ship", "phase" ("throes" /
//                          "hulk"), "time_left", "cascade": None or
//                          {"duration", "elapsed", "blasts", "next_index",
//                          "last_sound_at" (None unset), "final_fired",
//                          "rand"}}] in table order, fresh objects
//   death_is_targetable_wreck(obj)  any entry of `obj` not a hulk
//   death_mark_dead(ship)  _mark_dead's sequence (below)
//   death_clear_locks(ship)  the lock scan (below)
//   DEATH_MAX_HULKS, DEATH_SOUND_MIN_GAP, DEATH_FINAL_BARRAGE_LEAD
//   _test_death_clear_last_sound()  TEST-ONLY: every cascade's
//                          `last_sound_at` back to None
//
// _MARK_DEAD (the deleted Python body, statement for statement; spec §6.2
// 1-4): `hasattr(ship, "SetDead")` then `ship.SetDead()`: the C SetDead of
// the App class declaring it (method_table.h call_native; Ruling OVR-1
// slice 4g: a class patch or an instance attribute is never called), else
// the attribute, fetched once (a double); `ai = getattr(ship, "_ai",
// None)`; when not None the AI
// teardown: aitree::deactivate_tree(ai) (B-E5: LostFocus / Deactivate only
// where flagged), an Exception swallowed as "deactivate AI tree on death"
// (a BaseException propagates); ai_teardown.tear_down's `root = getattr(
// ship, "_ai", None)` re-read, the C release_tree(root) when not None
// (ai_teardown_native.h; Ruling OVR-1 slice 4e-ii, superseding spec §14
// Q2's one Python call per tree), and ONE `ship._ai = None` write (the old
// two writes were the same write); then the in-system warp's end
// (travel_native.h end_in_system_warp(ship, "aborted"), the C function:
// nothing without a flight; C runtime phase 2 Task 15); then the C `_broadcast_destroyed(ship)`. `ai` is held to the end, as the
// deleted frame local was (C1 review M1): a tree whose last reference it is
// is freed after the destroyed broadcast. No ET_AI_DONE. Anything not
// swallowed propagates (a SetDead that raises runs the whole sequence
// again next tick: the entry is still in its throes).
//
// THE LOCK SCAN (_clear_target_locks): native_roster::Ships, iter_ships()'s
// order; for each ship other than the dying one whose `_target` is it (the
// Object row's ship_target against the dying ship's handle; the attribute,
// a C read, when the row cannot name it), `other.SetTarget(None)` then
// `other.SetTargetSubsystem(None)`: ShipClass's C functions (call_native;
// Ruling OVR-1 slice 4g, option A, superseding spec §5.4's "actions call a
// patch": a patch or an instance attribute is never called; a Python
// caller still sees it). `GetTarget` is a state read: a patch of it is not
// seen either. One swallow around the whole scan ("clear target locks on
// dying ship"), as before.
//
// NO NATIVE CONTEXT is pushed around any callout (Stage 8 ruling: these
// walks were never Stage 4 exit drivers; spec §6.2). The frame profiler's
// death.cascade / death.mark_dead / death.clear_locks sub-scopes are gone,
// their time is in death.ship: a C span recorded through
// frame_profiler.record() (ComputeSpan, the k*.compute rows) is a leaf and
// cannot parent a Python scope, so they fold (perf-register.md note
// 2026-11-19).
//
// GC (our design; Review Focus 3): the table is a process-wide C root, never reachable from a Python object, exactly as the
// deleted `ship_death._active` module list (reachable from its module) was
// a root: an entry's ship is kept alive by the table either way, and no
// cycle can run through a root no Python object references. So nothing
// here is GC-tracked.
//
// Main thread, the GIL held. Off it every writer binding (death_begin,
// _advance, _forget, _reset, _mark_dead, _clear_locks) refuses FIRST
// (AB-2; checkpoint A sweep A10: store_offmain::require_main).
#pragma once

#include <pybind11/pybind11.h>

#include <vector>

namespace dauntless::host::death_walk {

// Add the bindings to `m`. Throws (pybind) on failure.
void install(pybind11::module_& m);

// ship_death.is_targetable_wreck(obj) / death_is_targetable_wreck: any
// entry of `obj` not a hulk. An identity match against the table: no
// Python runs, nothing throws. What native callers use (perception's
// walk, perception_native.cc; T19b part B slice S5).
bool is_targetable_wreck(PyObject* obj);

// For native callers (death_native.h's ship_death.begin, retire, _remove):
// death_begin's entry (`rand` None: S1), _mark_dead's sequence and the lock
// scan. Each 0, or -1 with a Python error. The GIL held.
int begin_entry(PyObject* ship, double duration, std::vector<double> blasts, PyObject* rand);
int mark_dead_ship(PyObject* ship);
int clear_ship_locks(PyObject* ship);
// ship_death.forget(ship) (death_forget's one body): drop every entry of
// `ship` (identity). 0, or -1 with a Python error (a C++ error converted,
// cxx_errors.h). The shuttle service's _discard calls it (T19b S7d).
int forget(PyObject* ship);

}  // namespace dauntless::host::death_walk
