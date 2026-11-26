// native/src/host/travel_native.h
//
// IN-SYSTEM TRAVEL IS C (C runtime phase 2 Task 15; spec docs/superpowers/
// specs/2026-11-21-c-runtime-phase2-native-objects-design.md §3 "Pulled
// in", §10 "Synchronous SDK posts inside native walks"; recon r4 A1-A4).
//
// THE PLANNER (native/src/combat warp_path.h, a bit-exact port of the
// deleted engine/systems/warp_path.py). Module functions:
//   warp_plan_path(start, end, obstacles, end_dir=None, start_dir=None)
//       -> WarpPath (length_gu, end, clearance_kept, end_dir_honoured,
//          enters_body, comfort_kept, smooth; point_at(s), tangent_at(s))
//   warp_line_clear(p, q, obstacles, comfort=True, hold=False) -> bool
//   warp_drop_out(pos, direction, speed, obstacles, standoff_of) -> point
//       or None (standoff_of: a callable per obstacle, or a sequence)
//   warp_set_course_speed(length) / warp_clearance_gu(r) /
//   warp_comfort_gu(r) / warp_keep_out_gu(r, near, comfort=False)
//   WARP_* constants (the tunables).
// An obstacle is a (name, (x, y, z), radius) sequence (the oracle's
// Obstacle NamedTuple is one). Points come back as tuples of floats.
//
// THE FLIGHT, THE SHIP'S WARP METHODS AND THE MOTION WALK'S WARP ROW: see
// travel_flight below (install_flight).
#pragma once

#include <Python.h>

#include <pybind11/pybind11.h>

#include "dauntless/combat/warp_path.h"

#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace dauntless::host::travel {

// The planner's and the flight's module functions and types.
void install(pybind11::module_& m);

// A mapped system's bodies onto the flights' obstacle table, by its interned
// id (frames_rows::system_id): `bodies` is [(name, (x, y, z), radius)] in map
// order (set_frames.cc's push, the deleted native_combat._push_system_bodies;
// the warp_set_system_bodies binding's body). Throws py::error_already_set,
// or a pybind builtin exception from the conversion (py::value_error for a
// position that is no 3-vector, py::cast_error for a name no str can be
// made of): the caller translates it (pybind's dispatcher at the binding;
// set_frames.cc's row frame, ks::rethrow_as_python).
void set_system_bodies(std::int64_t sys, PyObject* bodies);

// ── The ship's in-system warp (the deleted ShipClass bodies) ───────────────
// METHODS (methods/ship.def): InSystemWarp(target, distance), StopInSystemWarp().
PyObject* in_system_warp(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames);
PyObject* stop_in_system_warp(PyObject* self, PyObject*);
// WarpEngineSubsystem's state (methods/subsystem.def; fix round 1).
PyObject* we_get_warp_state(PyObject* self, PyObject*);
PyObject* we_set_warp_state(PyObject* self, PyObject* state);
PyObject* we_is_warping(PyObject* self, PyObject*);
// Its placement, transition and slide (T20 slice 20-WE; the deleted Python
// bodies over the kind record, its row or its parked copy; every write THE
// MAIN-THREAD RULE first): SetPlacement / GetPlacement,
// GetWarpExitLocation / GetWarpExitRotation, TransitionToState (the slide's
// begin inside: the exit point, the arriving push, the hold, the weapons'
// stop), is_dewarp_driving and _end_dewarp_drive.
PyObject* we_set_placement(PyObject* self, PyObject* placement);
PyObject* we_get_placement(PyObject* self, PyObject*);
PyObject* we_get_warp_exit_location(PyObject* self, PyObject*);
PyObject* we_get_warp_exit_rotation(PyObject* self, PyObject*);
PyObject* we_transition_to_state(PyObject* self, PyObject* state);
PyObject* we_is_dewarp_driving(PyObject* self, PyObject*);
PyObject* we_end_dewarp_drive(PyObject* self, PyObject*);
// The ship row's `arriving` flag (Weapon.FireDumb's warp-in hold):
// arriving_flag(ship) 1 / 0 (a ShipClass by type whose warp slot holds a
// warp engine with a slide), -1 with an error; push_arriving(ship) writes
// it (None: nothing; off the main thread RuntimeError, nothing queued; no
// ObjectClass RuntimeError; no row: nothing), 0 or -1. Bound as
// warp_arriving_flag / warp_push_arriving (native_combat.push_arriving).
int arriving_flag(PyObject* ship);
int push_arriving(PyObject* ship);
// warp._silence_ship_weapons(ship) (T20 slice 20-WE, the T15 carry): every
// weapon bank of a ShipClass (by its real type) stopped, each stop in its
// own swallow; anything else left alone. 0, or -1 with the error. Bound as
// warp_silence_ship_weapons (warp._silence_ship_weapons is its alias).
int silence_ship_weapons(PyObject* ship);

// ShipClass._end_in_system_warp(reason): the flight's end, announced
// (ET_IN_SYSTEM_WARP False: a callout), at most once; nothing without a
// flight. Throws pybind11::error_already_set on a Python error.
void end_in_system_warp(PyObject* ship, const char* reason);

// Whether `ship` has a live flight (IsDoingInSystemWarp's first test).
bool has_flight(PyObject* ship);

// The deleted warp_flight.step: one tick of the ship's flight (the motion stage's warp
// row, travel's stop-and-callout: the flight may post ET_IN_SYSTEM_WARP,
// whose handlers run at once). False while an AI flight holds for its
// parts. Throws pybind11::error_already_set on a Python error.
bool flight_step(PyObject* ship, double dt);

// ── For the dash (travel_native.cc's dash section) ─────────────────────────
pybind11::object make_set_course_flight(const dauntless::combat::warp_path::V3& end,
                                        std::shared_ptr<dauntless::combat::warp_path::Path> path);
pybind11::object make_heading_flight(const dauntless::combat::warp_path::V3& heading,
                                     double engaged, std::map<std::string, double> standoffs);
// The deleted ShipClass.begin_warp_flight: store the flight, post ET_IN_SYSTEM_WARP True.
void start_flight(PyObject* ship, const pybind11::object& flight);
// The ship's live flight object, or None.
pybind11::object live_flight(PyObject* ship);
// A flight's ended_reason (nullopt: None).
std::optional<std::string> ended_reason(const pybind11::object& flight);
// The deleted warp_flight.obstacles_for(ship).
std::vector<dauntless::combat::warp_path::Obstacle> ship_obstacles(PyObject* ship);
// warp_state.set_state(ship, state) over the warp engine's row.
void ship_set_warp_state(PyObject* ship, std::int64_t state);

// ── The ship-level warp-state facade's bodies (engine.appc.warp_state;
// shuttle_native.cc calls them C to C). Each throws pybind11::
// error_already_set on a Python error (a ship with no native record:
// RuntimeError, ruling T14-1).
// warp_state.is_ship_warping(obj): a ShipClass whose warp state is not
// WES_NOT_WARPING (isinstance-guarded).
bool warp_is_ship_warping(PyObject* obj);
// warp_state.is_arriving(ship): its warp engine slides it onto its
// warp-in placement.
bool warp_is_arriving(PyObject* ship);
// warp_state.end_flythrough(ship): release a flythrough ship
// (WES_NOT_WARPING); None releases every one. The main-thread rule and the
// compute tripwire first, for both: a ship through may_write, None through
// may_write_registry.
void warp_end_flythrough(PyObject* ship);

}  // namespace dauntless::host::travel
