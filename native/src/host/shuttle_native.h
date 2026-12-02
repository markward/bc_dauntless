// native/src/host/shuttle_native.h
//
// THE TAU CETI SHUTTLE SERVICE IN C (C runtime phase 2 T19b part A; Rulings
// T19b-1..3). engine/systems/shuttle_service.py moves here bottom-up in
// four slices; its module docstring stays the authority (home-stations.md).
// S7a: the record, the module state, the private RNG stream, the
// constants and the geometry / bay-point helpers. S7b: the Starbase 12
// half (THE LEGS below). S7c: the Dry Docks half, the phase dispatch and
// THE STEP OBSERVER. S7d: THE FRAME. The Python module keeps its docstring
// (the authority), Phase, Loss, the _ShuttleOwner shell and the Quick
// Battle wrappers, and binds everything else by its old name.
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
// THE STATE (C globals, a process root as the deleted module globals were):
// C-owned `roster` (a list: shuttle_roster() returns that list, so
// `_roster` and roster() are one object), `losses` (a list;
// shuttle_losses() returns a copy), `tick_errors` (a set;
// shuttle_tick_errors() returns it), the flags started, away, bay_busy,
// enabled (default True, kept across reset; shuttle_enabled /
// shuttle_set_enabled), hold_seq, and the running Quick Battle (the
// deleted _Battle: two dicts, index -> start conditions and index -> the
// dead ship of a battle loss; both null: none). The S7a-S7c state view
// (`_st`, shuttle_state) is gone with the Python frame.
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
// THE HELPERS: _lane_name, _approach_name, _home_station, _hardpoint_world,
// _entry_points, _exit_point, _bands, _distance, _radial, _turned, each
// bound as shuttle_ + the name without its underscore (only _distance
// keeps a Python name since hygiene Task 5; since S7d _add_lane and
// _both_regions are C-internal: on_region_built and _start_if_ready);
// C-internal only (no Python caller left, Ruling T19b-3 D7-13): _ring,
// _put_waypoint, _anchor_pose, _place_from_hardpoint, _approach_clear_gu,
// _standing_stations, _hull_radius, and since S7c _dry_dock. A helper
// calling another calls its C body: a patch of the Python name is not
// consulted (the Python callers still call the module name, so a test's
// patch of e.g. `_launch` reaches the Python _step).
//
// THE LEGS (S7b, S7c; bindings keep the Python names, only those Python
// code or a test still calls, D7-13): _stop_warp, _dock, _launch,
// _release_bay, _plain, _start_departing (since S7d _remove_from_sets,
// _hold_bay, _release_dock and the bay queue's _bay_free / _arrival_held
// are C-internal: reset, _step, _lose); C-internal only: _mask_dock, _avoiding, _give_ai, _leg_done, _intercept,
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
// _step runs the phase's check C to C (the transitional _has_check /
// _check bindings are gone, S7d). A leg entering a phase calls the C enter
// directly: no Python name is consulted (option A).
//
// THE FRAME (S7d; the deleted Python, statement for statement): tick,
// _step, _park, reset, set_enabled / enabled, on_region_built,
// _start_if_ready (exactly the two GetSet lookups until both regions are
// there), _restart (builds the records), _ShuttleOwner.rebuild's body
// (shuttle_owner_rebuild), ObjectExploding (the C function bound under that
// name, which the ships' instance handler string resolves), _game_time,
// _lose (Loss built by calling the Python class with keywords),
// _on_lifecycle (subscribed as the binding), _conditions, _damaged,
// _discard, the battle start / end / running / drop (the Quick Battle
// wrappers call them), _player_presence, _excluded_mission, _docking_tree,
// _player_owns_bay, _forget_restore_records, _in_the_world. Bindings keep
// only names a caller or test reads: tick, reset, enabled, set_enabled,
// on_region_built, _restart, _player_owns_bay, ObjectExploding,
// _on_lifecycle, the four battle entries, the tick-errors set. Every
// Python `try: ... except Exception` is kept where it was (a C++ error
// inside is converted first, so it takes the same path): reset logs
// `logging.getLogger("engine.systems.shuttle_service").error("shuttles:
// taking %s out on reset failed", name, exc_info=exc)` (the record
// `_log.exception` made); set_enabled, _battle_ended and the tick's
// per-shuttle loop park; _park prints `[shuttles] <name> not launched:
// <Type>: <exc>` through builtins.print(..., flush=True) read at the call,
// then docks, and when the dock fails only writes phase DOCKED / timer
// DOCK_S. A BaseException that is no Exception propagates, as `except
// Exception` lets it.
//
// THE STEP OBSERVER (TEST-ONLY; D7-7, Ruling OVR-6's shape):
// shuttle_set_step_observer(fn_or_None=None): with a callable, every call
// of a NAMED step, C's and the binding's alike, is fn(step, args, body) in
// place of its body, `args` the tuple the body takes; body(*args) runs it
// (never observed), so fn may observe, alter or suppress. Steps: "enter"
// (args (shuttle, phase)); "player_owns_bay" (args (), its answer the
// step's: the tick reads its truth; S7d). shuttle_step_observer() reads it. Unset, one
// null check. tests/helpers/shuttle_steps.py holds the spies; the conftest
// per-test reset and tests/helpers/in_flight.py IN_FLIGHT_RESETS clear it.
//
// _launch records a launch during a battle in the battle's start
// conditions (setdefault; _conditions C to C), and calls owners.tag,
// loadspacehelper.CreateShip (its `_dauntless_home_station_orig` if set),
// App.PreprocessingAI_Create / PlainAI_Create / SequenceAI_Create /
// ET_OBJECT_EXPLODING, AI.Preprocessors.AvoidObstacles and AI.Compound.
// UndockFromStarbase.CreateAI by name. _stop_warp's isinstance gates
// (warp_state.WarpEngineSubsystem, warp.WarpSequence, read at the call) are
// REAL type tests (X3: an object whose __class__ claims the class is not
// one); sub.is_dewarp_driving() / sub._end_dewarp_drive() are the warp
// engine's C functions (T20 slice 20-WE); warp_state.end_flythrough / is_ship_warping /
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
// a row's `name`; `r.getstate()` by attribute. S7d: GetPlayer,
// GetCurrentEpisode, GetCurrentMission, GetAllAIsInTree, GetScriptModule,
// GetFiringPlayerID, CallNextHandler, GetGameTime, GetCondition through
// call_native; App.Game_GetCurrentGame, App.NULL_ID,
// App.TGObject_GetTGObjectPtr, App.g_kUtopiaModule, engine.core.ids.
// implements (it skips app_surface's marked stubs; the C MRO lookup does
// not), engine.appc.subsystems.iter_subsystems,
// engine.appc.sector_model.system_id_for_set, engine.appc.warp.
// _WARP_TRANSIT_SET_NAME, engine.appc.ai.PlainAI (a REAL type test),
// builtins.print and logging by name at the call; sys.modules.get, a
// mission's / script's `__dict__.get` and the node's `_script_instance`
// slot by attribute. C bodies called directly (option A, no lookup by
// name): death::out_of_action (ship_death._out_of_action),
// death_walk::forget (ship_death.forget), death_walk::clear_ship_locks
// (ship_death._clear_target_locks), objects::broadcast_deleted
// (objects.broadcast_object_deleted), in _discard's order.
//
// Exceptions propagate exactly where the Python's did; _lane_axis catches
// AttributeError only (from _hardpoint_world). Every raw entry is
// registered through THE GUARD (cxx_errors.h; D7-11, checkpoint A sweep
// A7b): a C++ exception is a Python error (bad_alloc: MemoryError), the
// trampoline's TEST-ONLY fault point its signature's ("entry.cfunction",
// ...) -- except tick (Ruling T19b-3, noexcept: registered as itself),
// which never raises an Exception: its frame
// and its per-shuttle steps catch a C++ error into the Python `except
// Exception` paths ("tick failed" / park), TEST-ONLY fault points
// "shuttle.tick" at the frame's start and "shuttle.or_park" first in each
// per-shuttle `try` body (tick's steps, set_enabled, _battle_ended).
//
// Arithmetic is IEEE-exact with Python's left-to-right order (this file is
// in DAUNTLESS_HOST_EXACT_FP_SOURCES): math.dist is combat::dist3, `x ** 2`
// and `** 0.5` are combat::py_pow (CPython's float_pow: libm pow of |x|),
// math.cos / sin py_cos / py_sin, math.atan2 py_atan2, `sum` over floats
// 0.0 + a + b + c, `min` / `max` first-wins; _player_owns_bay's mouth
// distance `** 2` is py_pow too. Pinned by tests/unit/
// test_shuttle_geometry.py and test_shuttle_service.py's bay-mouth
// differential (the deleted Python as the oracle) and the
// p2_small_systems:shuttles vector.
//
// THREADS: the module entry points check the main thread FIRST (D7-4):
// set_rng and the choice index (the binding's and the dock choice's;
// RuntimeError, nothing drawn) and tick, reset, set_enabled and
// on_region_built (RuntimeError, nothing read or written). tick's check
// sits before its `enabled` early-out and outside its `except Exception`
// paths: the refusal propagates (the deleted Python tick had no check).
// Everything with the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::shuttle_native {

// Adds ShuttleRecord and the shuttle_* functions to `module`: 0, or -1
// with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::shuttle_native
