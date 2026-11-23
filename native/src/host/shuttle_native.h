// native/src/host/shuttle_native.h
//
// THE TAU CETI SHUTTLE SERVICE IN C (C runtime phase 2 T19b part A; Rulings
// T19b-1..3). engine/systems/shuttle_service.py moves here bottom-up in
// four slices; its module docstring stays the authority (home-stations.md).
// This is slice S7a: the record, the module state, the private RNG stream,
// the constants and the geometry / bay-point helpers. The Python legs,
// checks and the frame (S7b-S7d) call the bindings below by their old
// module names.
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
// shuttle_rng_choice_index(n) is the index random.Random.choice draws for a
// length-n list (_randbelow(n): n = 1 still draws). reset() never touches
// it (the p2 recorder and a mission change rely on that).
//
// THE CONSTANTS (D7-3): kConstants in shuttle_native.cc is their one
// source, each documented there; shuttle_constants() returns them as a
// dict the Python binds by name. _ANCHORS, _DRY_DOCKS, _BAY_AI_MODULES and
// _EXCLUDED_MISSIONS are C-owned objects (the same object every call).
//
// THE HELPERS (bindings keep the Python names): _lane_name, _approach_name,
// _lane_axis, _add_lane, _both_regions, _home_station, _hardpoint_world,
// _bay_pose, _placement, _entry_points, _exit_point, _dry_dock, _bands,
// _distance, _radial, _turned; C-internal only (no Python caller left,
// Ruling T19b-3 D7-13): _ring, _put_waypoint, _anchor_pose,
// _place_from_hardpoint, _approach_clear_gu, _standing_stations,
// _hull_radius. A helper calling another calls its C body: a patch of the
// Python name is not consulted (the Python callers still call the module
// name, so a test's patch of e.g. `_bay_pose` reaches _launch).
//
// THE RULE (Mark's option A; D7-12): every ship / station / waypoint / point
// / matrix App method is called as native code calls it (method_table::
// call_native): GetWorldLocation, GetWorldRotation, GetCol, GetName,
// GetRadius, GetHull, IsDead, IsDying, GetContainingSet, SetStatic,
// SetNavPoint, SetSpeed, SetTranslate, SetTranslateXYZ, SetXYZ,
// AlignToVectors, Update, UpdateNodeOnly, MultMatrixLeft, Add, GetNext,
// GetObjID, InsertAfterObj. SetClass / SetManager methods are Python
// (sets.py): GetObject, AddObjectToSet, GetName (a set's), GetSet by
// attribute. Called BY NAME at each call (Python, no C body):
// App.g_kSetManager, App.Waypoint_Create, App.Waypoint_Cast,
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
// THREADS: set_rng and the choice index check the main thread FIRST
// (D7-4; RuntimeError, nothing drawn). Everything with the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::shuttle_native {

// Adds ShuttleRecord and the shuttle_* functions to `module`: 0, or -1
// with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::shuttle_native
