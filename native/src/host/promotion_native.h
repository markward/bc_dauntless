// native/src/host/promotion_native.h
//
// ROCK PROMOTION IN C (C runtime phase 2 T19b, slice S6; Ruling T19-1).
// The deleted Python bodies of engine/rocks/promotion.py (rock-promotion
// spec docs/superpowers/specs/2026-10-05-rock-promotion-design.md §2-§3),
// statement for statement: the nearest big near-band field rocks around the
// player become real rocks, go back to scenery when the player leaves, and
// the session record brings damaged keys back damaged and never regrows a
// destroyed one. engine/rocks/promotion.py keeps its docstring and binds
// the names below:
//
//   promotion_tick(player, view_set, now, r)   promotion.tick
//   promotion_promoted() -> {key: rock}        promotion.promoted (a copy)
//   promotion_demote_all(r)                    promotion.demote_all
//   promotion_reset(r=None)                    promotion.reset
//   promotion_field_name(key) -> str           promotion.field_name
//   promotion_names(key) -> (str, str, str)    promotion._names
//
// STATE (Ruling T19b-2, D6-1): C++ containers keyed by the uint64 field key
// (the renderer's near_rock_key; tests use small ints): `_promoted` an
// insertion-ordered vector of (key, rock) holding a STRONG reference (≤
// promote_max entries; _demote_far, _reap and demote_all walk it in
// insertion order), `_damaged` key -> hull fraction, `_destroyed` a sorted
// key set, `_last` (the last acting tick's game time, or none), `_view_set`
// (a STRONG reference, or none). A key that is not an int in [0, 2**64)
// raises (OverflowError / TypeError) where the Python first used it as a
// dict / set key; the renderer never hands one out. The state is a process
// root, as the deleted module globals were; reset() (reset_mission_state,
// the per-test reset) empties it.
//
// THE RULE (Mark's option A): every App method is called as native code
// calls it (method_table::call_native): GetWorldLocation, GetContainingSet,
// GetTarget, GetHull, GetCondition, GetMaxCondition, SetCondition,
// RemoveObjectFromSet, GetObject, GetName, SetTranslateXYZ,
// SetMatrixRotation, MakeRotation, SetAngularVelocity, _publish_velocity,
// SetTargetable, SetScannable, SetHailable, AddObjectToSet (SetClass has no
// C AddObjectToSet: the attribute, as the Python called it). C bodies are
// called directly: the swallow log (dev_log::log_swallowed, the nine
// "rock promotion ..." contexts), the lock scan (death_walk::
// clear_ship_locks, the deleted ship_death._clear_target_locks) and the
// rock death table (countdown_walks::rock_is_dying, the deleted
// rocks.death.is_dying_rock: a patch of that Python name is not consulted).
// Engine Python called out BY NAME at each call: engine.rocks.far_dials.get
// (the eight promotion dials, read at use in the Python's order),
// engine.rocks.minor_contact._muted, engine.rocks.far_tier.frame_for,
// engine.rocks.rock.RockClass_Create, engine.appc.math.TGMatrix3 /
// TGPoint3, App.DIRECTION_WORLD_SPACE. The renderer `r` is called by
// attribute: far_enabled(), rockfield_query_large(c, radius, min_r),
// rockfield_set_promoted(keys).
//
// Exceptions are swallowed exactly where the Python had its `try` (tick's
// three blocks, _far_enabled, _candidates' query, each _promote, _push,
// demote_all's per-key demote); everything else propagates.
// Every raw entry is registered through THE GUARD (cxx_errors.h; T19b S7a,
// checkpoint A sweep A7b): a C++ exception in a body is a Python error
// (bad_alloc: MemoryError); the trampoline's TEST-ONLY fault point is its
// signature's ("entry.cfunction", "entry.fastcall"). The acting tick's body converts
// its own C++ errors first, so one takes the "rock promotion tick" swallow
// and the `finally: _push(r)` as the Python did (TEST-ONLY fault point
// "promotion.tick" at the body's start).
//
// Arithmetic is IEEE-exact with Python's left-to-right order (this file is
// in DAUNTLESS_HOST_EXACT_FP_SOURCES): math.dist is combat::dist3, `min` /
// `max` keep Python's first-wins ties.
//
// Main thread, the GIL held (the App calls refuse off-main themselves).
#pragma once

#include <Python.h>

namespace dauntless::host::promotion_native {

// Adds the promotion_* functions to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::promotion_native
