// native/src/host/ship_motion_native.h
//
// THE SHIP MOTION API AND THE HELM LAW ARE C (C runtime phase 2 Task 14,
// Track 4; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-
// objects-design.md §5.5 "Phase 1 R3: ShipClass turn math" and the
// `ship_motion.py` row; recon r1-object-ship.md §1.7 "Control", r4-travel-
// sweep.md A6).
//
//   THE MOTION API (methods/ship.def): ShipClass's SetSpeed, SetImpulse,
//   GetSpeedSetpoint, SetTargetAngularVelocityDirect / Fraction,
//   GetTargetAngularVelocitySetpoint, GetImpulse, IsReverse, SetVelocity,
//   CompleteStop, TurnDirectionsToDirections and TurnTowardOrientation /
//   Direction / Location / Difference: the deleted ships.py bodies (frozen
//   in the p2_ship_motion_api contract), operand for operand, over the
//   ship's motion state. A turn stores the goal and steers it once at 1/60 s
//   with kernel M's own steer (motion_step.h motion_law::steer_turn_goal,
//   which also returns the primary and roll angles): the ETA is (|primary|
//   + |roll|) / the live MaxAngularVelocity. The engine's limits are read
//   as kernel M reads them: the impulse engine's Subsystem row (_max_speed,
//   _max_angular_velocity, _max_angular_accel, the authored values) and
//   impulse_fractions' output (the live derating walk). The methods call
//   each other's C functions (SetImpulse's SetSpeed, the TurnToward*'s
//   TurnDirectionsToDirections, the world pose): a patch of one changes
//   Python callers only (programme spec §3.2).
//
//   THE MOTION STATE is the ship's Object row (kernel M's fields:
//   _speed_setpoint, _target_angular_velocity_setpoint / _fraction,
//   _turn_goal, turn_goal_owns_setpoint, _current_speed,
//   _current_angular_velocity, _drift_velocity, _motion_vel,
//   _acceleration), written in the rows' own encodings with the deleted
//   owned descriptors' side effect (a setpoint or goal write clears
//   turn_goal_owns_setpoint). That record is the only state these
//   functions read or write (ruling T14-1), and no Python attribute of the
//   ship is consulted. A ship with NO row (only a test's forget_rows, or an
//   object made before configure(); every ShipClass has one while the
//   mirror is live, since Task 8) answers from THE PARKED RECORD
//   (objects_native.h; Ruling T13-2, T20 slice 20-M2: the motion fields
//   park and return with the row, copy_family), reads and writes alike;
//   its impulse engine is the slot's kept referent. What is no ObjectClass
//   raises RuntimeError "<Class>.<method>: the ship has no native record"
//   right after the thread check, before anything is read or written.
//   GetAngularVelocity / GetAngularVelocityTG (T20 slice 20-M2; the deleted
//   ships.py bodies) answer the live body rate, in the body frame or
//   rotated into the world's, and PhysicsObjectClass's spin (its C
//   function, called directly) while the rate is zero.
//
//   THE HELM LAW (module functions): helm_fly is _PlayerControl.apply's
//   flight (r4 A6 steps 5-6: the online fraction, the inertial drift or the
//   powered step -- the throttle's commanded speed, the held keys' rates,
//   the angular law, the body rotation, the velocity-vector law, the
//   translate and the publishes), per FRAME at the host's _player_dt, the
//   helm's own state in and out. motion_limits is _effective_motion's,
//   helm_target_speed GetTargetSpeed's, motion_no_thrust _no_thrust's (and
//   _drop_motion_vel's). helm_seed_ship and helm_sync_from_ship are the AI
//   hand-off's ship side (T20 slice 20-M1: the manual -> AI seed of the
//   speed record and body rate; the AI -> manual read of the speed and
//   rates and the two setpoint clears), motion_hold the warp-in slide's
//   hold of the speed record and body rate. Key reading, the hand-off's
//   arbitration, the dash and the tunnel override stay in host_loop.py.
//
// Subsystem state read here: the impulse
// engine's Subsystem row (_max_speed, _max_accel, _max_angular_velocity,
// _max_angular_accel) and impulse_fractions / impulse_online_fraction
// (native/src/combat impulse.h: the pods' condition, disabled and
// destroyed state, _radiation_out, the engine's _is_on and
// _power_percentage_wanted).
//
// THE MAIN-THREAD RULE (objects_native.h): every write refuses off the main
// thread with RuntimeError "<Class>.<method>: ...", checked FIRST, nothing
// written; then THE COMPUTE TRIPWIRE. Reads answer anywhere. The GIL is
// held. CompleteStop ends an in-system warp through travel's C function
// (travel_native.h end_in_system_warp; C runtime phase 2 Task 15).
#pragma once

#include <Python.h>

namespace dauntless::host::ship_motion {

// Adds helm_fly, helm_target_speed, helm_seed_ship, helm_sync_from_ship,
// motion_limits, motion_no_thrust, motion_hold and motion_body_rate to
// `module`. 0, or -1 with an error.
int install(PyObject* module);

// motion_no_thrust(ship, drop_vector) for a native caller (the motion
// walk's warp row, travel: C runtime phase 2 Task 15). 0, or -1 with the
// error.
int no_thrust(PyObject* ship, bool drop_vector);

// motion_hold(ship) for a native caller (the warp-in slide's begin,
// travel_native.cc; T20 slice 20-WE): the speed record and the body rate
// zeroed, THE MAIN-THREAD RULE first. 0, or -1 with the error.
int hold(PyObject* ship);

// `ship._speed_setpoint = None; ship._target_angular_velocity_setpoint =
// None` for a native caller (the dash's take of the conn: C runtime phase 2
// Task 15), in the rows' encodings with the descriptors' side effect (the
// angular write clears turn_goal_owns_setpoint). THE MAIN-THREAD RULE
// first, then the record (ruling T14-1: a ship with none raises
// RuntimeError "<Class>.<what>: the ship has no native record"). 0, or -1
// with the error.
int clear_setpoints(PyObject* ship, const char* what);

// The test-only motion members (T20 slices 20-M1 and 20-M2;
// ships_native.cc's ship_members / ship_set_members hand these names here):
// `_current_speed`, `_speed_setpoint`, `_target_angular_velocity_setpoint`,
// `_turn_goal`, `_turn_goal_owns_setpoint` (20-M1) and
// `_current_angular_velocity`, `_drift_velocity`,
// `_target_angular_velocity_fraction`, `_motion_vel`, `_acceleration`
// (20-M2), the ship's record (the live row, else the parked one) as the
// deleted owned descriptors read and wrote them: a point a FRESH TGPoint3
// or None (the body rate is not optional: unset reads AttributeError, a
// None write is refused), the vector and the acceleration None or a tuple
// of floats (a write takes None or exactly a list or tuple of 4 / 3 ints
// and floats). A write carries the descriptor's side effect (a setpoint or
// goal write clears turn_goal_owns_setpoint) and refuses a value the
// record cannot hold with TypeError, nothing written; THE MAIN-THREAD RULE
// is the caller's. 1 done (*out a new reference), 0 not a motion name, -1
// with the error.
int member_get(PyObject* ship, PyObject* name, PyObject** out);
int member_set(PyObject* ship, PyObject* name, PyObject* v);

// The helm's fallback turn rate for a ship with no authored angular limit
// (host_loop._PlayerControl.TURN_RATE_RAD_PER_S's twin: change both; the
// Python constant is read by nothing native, checkpoint A sweep A8c-3 H10).
inline constexpr double kTurnRate = 1.5;

// motion_limits(ship)'s angular half for a native caller (the dash's
// arrival turn, travel_native.cc; checkpoint A sweep A8c-3, H10: the C
// core, not `_dauntless_host.motion_limits`): has_angular, max_ang_vel.
// 0, or -1 with the binding's error.
int angular_limit(PyObject* ship, bool* has_angular, double* max_ang_vel);

// ── The method table's C functions (methods/ship.def) ──────────────────────
PyObject* set_speed(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                    PyObject* kwnames);
PyObject* set_impulse(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                      PyObject* kwnames);
PyObject* get_speed_setpoint(PyObject* self, PyObject*);
PyObject* set_target_av_direct(PyObject* self, PyObject* vec);
PyObject* set_target_av_fraction(PyObject* self, PyObject* vec);
PyObject* get_target_av_setpoint(PyObject* self, PyObject*);
PyObject* get_angular_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames);
PyObject* get_angular_velocity_tg(PyObject* self, PyObject*);
PyObject* get_impulse(PyObject* self, PyObject*);
PyObject* is_reverse(PyObject* self, PyObject*);
PyObject* set_velocity(PyObject* self, PyObject* v);
PyObject* complete_stop(PyObject* self, PyObject*);
PyObject* turn_directions_to_directions(PyObject* self, PyObject* const* args,
                                        Py_ssize_t nargs, PyObject* kwnames);
PyObject* turn_toward_orientation(PyObject* self, PyObject* const* args,
                                  Py_ssize_t nargs, PyObject* kwnames);
PyObject* turn_toward_direction(PyObject* self, PyObject* d);
PyObject* turn_toward_location(PyObject* self, PyObject* p);
PyObject* turn_toward_difference(PyObject* self, PyObject* d);

}  // namespace dauntless::host::ship_motion
