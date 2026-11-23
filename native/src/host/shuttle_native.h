// native/src/host/shuttle_native.h
//
// THE TAU CETI SHUTTLE SERVICE IN C (C runtime phase 2 T19b part A; Rulings
// T19b-1..3). engine/systems/shuttle_service.py moves here bottom-up in
// four slices; its module docstring stays the authority (home-stations.md).
// S7a: the record, the module state, the private RNG stream, the
// constants and the geometry / bay-point helpers. S7b: the Starbase 12
// half (THE LEGS below). S7c: the Dry Docks half, the phase dispatch and
// THE STEP OBSERVER. The Python frame (S7d) calls the bindings below by
// their old module names.
//
// THE RECORD (D7-1): `_dauntless_host.ShuttleRecord`, bound as
// shuttle_service.Shuttle: the deleted dataclass's fields, in its order and
// with its defaults, all writable, positional or keyword (index and name
// required). `phase` / `leg` hold a Phase CODE (1..12, DOCKED = 1; leg 0 =
// None) and read back the member cached by shuttle_install, so `is`
// compares hold; a write that is not a member (leg: or None) is TypeError.
// timer, bearing_accum and leave_at are doubles (an int write reads back a
// float); index, orbit_slot and held_seq are C ints (TypeError for a
// float); held is its truth value; the other fields any object. GC: every
// object field is traversed and cleared. Never deletable.
//
// THE STATE (D7-2, transitional; shrinks in S7d): C-owned `roster` (a
// list: shuttle_roster() returns that list, so `_roster` and roster() are
// one object), `losses` (a list; shuttle_losses() returns a copy),
// `tick_errors` (a set), and the scalars started, away, bay_busy, enabled
// (default True, kept across reset), hold_seq and battle (None or the
// Python _Battle until S7d), read and written through the one object
// shuttle_state() returns (`_st.<name>`; roster / losses / tick_errors
// read-only). A process root, as the deleted module globals were.
//
// THE RNG (Ruling T19b-1): a private dauntless::rng::Stream, never the game
// stream. shuttle_set_rng(r) COPIES r.getstate() into it (Stream::
// set_getstate; `r` is never drawn from or kept); unset, it is seeded from
// entropy on first use, as the deleted module-level random.Random() was.
// _start_to_dock draws random.Random.choice's index for a length-n list
// (_randbelow(n): n = 1 still draws) in C; shuttle_rng_choice_index(n) is
// that draw as a TEST-ONLY binding (test_shuttle_rng.py) since S7c.
// reset() never touches the stream (the p2 recorder and a mission change
// rely on that).
//
// THE CONSTANTS (D7-3): kConstants in shuttle_native.cc is their one
// source, each documented there; shuttle_constants() returns them as a
// dict the Python binds by name. _ANCHORS, _DRY_DOCKS, _BAY_AI_MODULES and
// _EXCLUDED_MISSIONS are C-owned objects (the same object every call).
//
// THE HELPERS (bindings keep the Python names): _lane_name, _approach_name,
// _add_lane, _both_regions, _home_station, _hardpoint_world, _entry_points,
// _exit_point, _bands, _distance, _radial, _turned; C-internal only (no
// Python caller left, Ruling T19b-3 D7-13): _ring, _put_waypoint,
// _anchor_pose, _place_from_hardpoint, _approach_clear_gu,
// _standing_stations, _hull_radius, and since S7c _dry_dock. A helper
// calling another calls its C body: a patch of the Python name is not
// consulted (the Python callers still call the module name, so a test's
// patch of e.g. `_launch` reaches the Python _step).
//
// THE LEGS (S7b, S7c; bindings keep the Python names, only those Python
// code or a test still calls, D7-13): _stop_warp, _remove_from_sets, _dock,
// _launch, _hold_bay, _release_bay, _release_dock, _plain,
// _start_departing, and the bay queue's _bay_free(s) and _arrival_held();
// C-internal only: _mask_dock, _avoiding, _give_ai, _leg_done, _intercept,
// _follow, _round_point, _warp_to, _check_warp, _pushed_from_bay, _hold,
// _next_arrival, every other start and every check, and since S7b
// _bay_pose, _placement, _lane_axis. S7c, the Dry Docks half: _bound_for,
// _leaving_near, _done_circling, _free_orbit (`1 + max(slots, default=-1)`),
// _may_leave, _start_to_dock (the dock choice: `free` / `count` ordered as
// the deleted dicts, from `standing` in _DRY_DOCKS order; the fewest bound,
// then one draw from the private stream), _orbit_gone, _start_circling,
// _start_leaving_docks, _check_to_dock, _full_circle_speed
// (`getattr(script, "SetCircleSpeed", None)`: only AttributeError reads as
// none), _check_circling, _check_leaving_docks. Each AI node is built
// statement for statement in the deleted Python's order (the object-id
// counter is part of the p2_small_systems:shuttles vector).
//
// THE DISPATCH (S7c; the deleted _enter, _STARTS, _CHECKS): _enter(s,
// phase) sets the phase and runs its start (DOCKED and LOST have none);
// _has_check(phase) / _check(s) are the deleted `_CHECKS.get(s.phase)` and
// its call, for the Python _step (until S7d). A leg entering a phase calls
// the C enter directly: no Python name is consulted (option A; D7-5's
// by-name callout is gone).
//
// THE STEP OBSERVER (TEST-ONLY; D7-7, Ruling OVR-6's shape):
// shuttle_set_step_observer(fn_or_None=None): with a callable, every call
// of a NAMED step, C's and the binding's alike, is fn(step, args, body) in
// place of its body, `args` the tuple the body takes; body(*args) runs it
// (never observed), so fn may observe, alter or suppress. Steps: "enter"
// (args (shuttle, phase)). shuttle_step_observer() reads it. Unset, one
// null check. tests/helpers/shuttle_steps.py holds the spies; the conftest
// per-test reset and tests/helpers/in_flight.py IN_FLIGHT_RESETS clear it.
//
// _launch reads _st.battle.start.setdefault and calls
// shuttle_service._conditions by name (Python until S7d), owners.tag,
// loadspacehelper.CreateShip (its `_dauntless_home_station_orig` if set),
// App.PreprocessingAI_Create / PlainAI_Create / SequenceAI_Create /
// ET_OBJECT_EXPLODING, AI.Preprocessors.AvoidObstacles and AI.Compound.
// UndockFromStarbase.CreateAI by name. _stop_warp's isinstance gates
// (warp_state.WarpEngineSubsystem, warp.WarpSequence, read at the call) are
// REAL type tests (X3: an object whose __class__ claims the class is not
// one); sub.is_dewarp_driving() / sub._end_dewarp_drive() are Python
// methods (by attribute); warp_state.end_flythrough / is_ship_warping /
// is_arriving are their C bodies (travel_native.h), whose C++ errors become
// the Python error at the call. A roster entry that is not a record is
// TypeError (only records are ever added).
//
// THE RULE (Mark's option A; D7-12): every ship / station / waypoint / point
// / matrix App method is called as native code calls it (method_table::
// call_native): GetWorldLocation, GetWorldRotation, GetCol, GetName,
// GetRadius, GetHull, IsDead, IsDying, GetContainingSet, SetStatic,
// SetNavPoint, SetSpeed, SetTranslate, SetTranslateXYZ, SetXYZ,
// AlignToVectors, Update, UpdateNodeOnly, MultMatrixLeft, Add, GetNext,
// GetObjID, InsertAfterObj; S7b: GetWarpEngineSubsystem, GetWarpSequence,
// IsPlaying, Abort, ClearAI, SetAI, GetAI, EnableCollisionsWith,
// AddPythonFuncHandlerForInstance, the AI nodes' Set* / AddAI /
// GetScriptInstance and their script instances' Set* (S7c: CircleObject's
// SetFollowObjectName, SetNearFacingVector, SetRoughDistances,
// SetCircleSpeed; _full_circle_speed reads SetCircleSpeed by attribute, as
// getattr). SetClass /
// SetManager methods are Python (sets.py): GetObject, AddObjectToSet,
// RemoveObjectFromSet, GetName (a set's), GetSet, GetAllSets by attribute. Called BY NAME at each call (Python, no C body):
// App.g_kSetManager, App.Waypoint_Create, App.Waypoint_Cast,
// App.TGPoint3_GetModelLeft (S7c),
// App.PlacementObject_GetObject, MissionLib.
// GetPositionOrientationFromProperty (the SDK),
// engine.systems.home_stations.stations_for_set / read_point / is_standing,
// a row's `name`; `r.getstate()` by attribute.
//
// Exceptions propagate exactly where the Python's did; _lane_axis catches
// AttributeError only (from _hardpoint_world). Every raw entry runs inside
// one guard (cxx_errors.h; D7-11): a C++ exception is a Python error
// (bad_alloc: MemoryError), TEST-ONLY fault point "shuttle.entry".
//
// Arithmetic is IEEE-exact with Python's left-to-right order (this file is
// in DAUNTLESS_HOST_EXACT_FP_SOURCES): math.dist is combat::dist3, `x ** 2`
// and `** 0.5` are combat::py_pow (CPython's float_pow: libm pow of |x|),
// math.cos / sin py_cos / py_sin, math.atan2 py_atan2, `sum` over floats
// 0.0 + a + b + c, `min` / `max` first-wins. Pinned by
// tests/unit/test_shuttle_geometry.py (the deleted Python as the oracle)
// and the p2_small_systems:shuttles vector.
//
// THREADS: set_rng and the choice index (the binding's and the dock
// choice's) check the main thread FIRST
// (D7-4; RuntimeError, nothing drawn). Everything with the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::shuttle_native {

// Adds ShuttleRecord and the shuttle_* functions to `module`: 0, or -1
// with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::shuttle_native
