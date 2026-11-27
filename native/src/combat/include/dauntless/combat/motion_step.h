#pragma once

#include <array>
#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

// Kernel M (native motion phase 2, Task 4): the per-ship motion step,
// a bit-exact port of the Python _step_ship_motion (with
// _integrate_rotation, _effective_motion, _cap_keep, step_vector_velocity,
// law_step_vector, _ramp_toward and _no_thrust) and the Python drift step.
// The per-ship step and the drift step are gone from the engine (native App
// layer Stage 3e Task 11); their frozen copy is tests/helpers/
// oracle_motion.py (_step_ship_motion, drift_step). The law they call is C
// too (the functions declared below; engine/appc/ship_motion.py is deleted),
// its frozen Python copy tests/helpers/ship_motion_oracle.py. Kernel M reads
// only the combat mirror and the transform store, so it runs with the GIL
// released.
//
// The walk starts at rows[begin] and, per row, in Python's order:
//   1. no live Object row: a refusal (NoRow; a row-less ship is only a
//      test fake or a test's forget_rows since _drop went; native App
//      layer Stage 3e Task 6, our design: the ship holds still); an
//      invalid transform: a refusal (BadTransform). An impulse-engine or
//      pod ref the mirror cannot name or whose row is gone, or a pod
//      Property MaxCondition the row could not hold, is a refusal too
//      (DroppedRef);
//   2. immobile (_static or _stationary): next row;
//   3. an in-system warp flight: stop WarpRow (Python runs
//      warp_flight.step), unless resume_past_warp and this is rows[begin]
//      (Python's step returned False: the rest of the row is ours);
//   4. arriving (the warp-in slide): next row;
//   5. no setpoints: drift.step, unless the row is `player`;
//   6. else impulse fractions, then every pod out (online <= 0): inertial
//      drift; else the powered step -- the motion law on the velocity vector
//      (step_vector_velocity) and on the angular velocity vector
//      (law_step_vector) -- then the rotation. A stored turn goal with a
//      setpoint (_turn_goal non-empty, the setpoint a point) is steered
//      between the two, as ShipClass._steer_turn_goal steers it (ported
//      with _turn_goal_vectors, _turn_rotation, _frame_rotation and
//      _to_body), while the goal OWNS the setpoint (the row's
//      turn_goal_owns_setpoint: Python's former `goal[1] is setpoint`): a
//      "loc" goal reads the position after this tick's translate, the
//      rotation before this tick's spin; the new setpoint (kSteer) feeds
//      the angular law uncapped, and the goal keeps owning it. (Since
//      Stage 7c the row holds only goals the kernel steers: the setter
//      refuses any other, so TurnGoal, the refusal of one, is gone);
//   7. the acceleration is the law's own output (Mark 2026-11-06), not
//      dv/dt: step_vector_velocity's (v - v0) / dt on the powered step,
//      zero (_no_thrust) on every other exit but the setpoint-less player
//      (its helm owns it: nothing written). It is written to the mirror
//      (kAccel) only when it differs bitwise from the mirror's
//      _acceleration (or that is None); one the mirror cannot represent is
//      a refusal (Unrepresentable).
//
// Each row is computed into locals and committed at its end. Anything the
// kernel cannot answer as Python would -- an unrepresentable input (a
// point-or-none state 2, a -2 ref), a Python exception
// it would raise (math.cos of an infinity, a zero spin rate, the steering's
// float division by zero or `x ** 2` overflow), a throw from a helper
// (std::invalid_argument: Unrepresentable) -- is a REFUSAL (native App
// layer Stage 3c, spec section 4.3; our design): NOTHING of that row is
// written (the ship does not move this tick), the row and its reason are
// recorded in MotionResult::refused, and the walk goes on. No row is
// handed to Python for a refusal, and none for a Python override or patch
// of the motion surface (the Appc contract: the kernel reads the engine's
// own state). A commit writes the store pose and the mirror's
// _current_speed, _current_angular_velocity, _velocity, _drift_velocity,
// _motion_vel, _acceleration and (steering)
// _target_angular_velocity_setpoint, _fraction and turn_goal_owns_setpoint
// -- exactly the fields Python's step would have written (`what`), less an
// unchanged acceleration. The row OWNS these fields (native App layer Stage
// 3c, spec 2026-11-14 section 4.1; our design): Python reads them from it
// through its descriptors, and nothing is written back into a Python
// object.
//
// `trace` (the tests' seam; the process never traces): one MotionWrite per
// committed row with something to write, in MotionResult::writes. Untraced,
// `writes` stays empty.
//
// `rows` are Object handles in the stage's order; MotionWrite::row and
// MotionResult::at are positions in it (at = rows.size() when Done).
// Throws std::invalid_argument for a `begin` outside [0, rows.size()].
namespace dauntless::combat {

// The one stop left is WarpRow (Python runs warp_flight.step). Stage 3e
// Task 6 deleted PythonRow (2): its NoRow and DroppedRef are refusals.
enum class MotionStop : int32_t { Done = 0, WarpRow = 1 };
// A refusal's reason (None: no refusal).
enum class MotionReason : int32_t {
    None = 0, NoRow, DroppedRef, Unrepresentable, FallBack, BadTransform,
    kCount
};
enum MotionWhat : uint8_t {
    kSpeed = 1, kAngVel = 2, kVelocity = 4, kDriftSet = 8, kDriftClear = 16,
    kMotionVel = 32, kAccel = 64, kSteer = 128
};

// What one row commits to the mirror (and, traced, logs).
struct MotionWrite {
    uint32_t row;
    uint8_t what;
    double speed;        // _current_speed (kSpeed)
    Vec3 cav;            // _current_angular_velocity (kAngVel)
    Vec3 velocity;       // _velocity (kVelocity)
    Vec3 drift;          // _drift_velocity (kDriftSet)
    std::array<double, 4> motion_vel;  // _motion_vel = (vx, vy, vz, speed)
    Vec3 accel;          // _acceleration = (ax, ay, az) (kAccel)
    // _target_angular_velocity_setpoint, the fraction None, and the goal
    // still owning the setpoint (kSteer)
    Vec3 setpoint;
};

// A row the walk refused: its position in `rows` and why.
struct MotionRefusal {
    int64_t at;
    MotionReason reason;
};

struct MotionResult {
    MotionStop stop;
    int64_t at;
    std::vector<MotionWrite> writes;  // traced only (the tests')
    std::vector<MotionRefusal> refused;  // in walk order, from `begin`
};

// The oracle's FALLBACK_MAX_ACCEL and BC_IMPULSE_TAU
// (tests/helpers/ship_motion_oracle.py; the engine module is deleted).
constexpr double kFallbackMaxAccel = 1.0e9;
constexpr double kBcImpulseTau = 1.0;

MotionResult motion_step(Mirror& m, dauntless::TransformStore& store,
                         const std::vector<int64_t>& rows, int64_t player,
                         double dt, int64_t begin, bool resume_past_warp,
                         bool trace = false);

// drift.step over `rows` (the rock roster's Object handles), from rows[begin]:
// each row's pose by its `_velocity` / `_angular_velocity`, nothing else
// written. A row-less one is refused (NoRow), as a row-less ship is, and so
// is any row it cannot answer, as in motion_step: the walk never stops.
// MotionResult::at / refused are positions in `rows`.
MotionResult drift_rows(Mirror& m, dauntless::TransformStore& store,
                        const std::vector<int64_t>& rows, double dt,
                        int64_t begin, bool trace = false);

// ── THE MOTION LAW, shared (C runtime phase 2 Task 14) ─────────────────────
// What kernel M steps every ship with, exposed for the two other callers of
// the same law: the SDK's ShipClass motion API (TurnToward* /
// TurnDirectionsToDirections steer the goal once and return an ETA made of
// the steer's primary and roll angles; SetImpulse / GetImpulse read the
// engine's limits: native/src/host/ship_motion_native.h) and the player's
// helm (host_loop._PlayerControl through _dauntless_host.helm_fly). The
// Python they replace is frozen in tests/helpers/ship_motion_oracle.py (the
// law: the deleted engine/appc/ship_motion.py, which the `ship_motion.`
// names below refer to) and tests/helpers/oracle_motion.py (the steer:
// ShipClass._steer_turn_goal and its helpers). Same operations, same order,
// -ffp-contract=off: kernel M calls these very functions.
//
// Where CPython raises (a float division by zero, `x ** 2` overflowing,
// math.cos of an infinity) the law throws PyError naming the exception:
// kernel M refuses the row (FallBack), an SDK call raises it in Python.
namespace motion_law {

using Mat3 = std::array<double, 9>;  // row-major, TGMatrix3's m00..m22

enum class Raise : int32_t { ZeroDivision = 1, Overflow, Domain };
struct PyError {
    Raise raised;
};

// ship_motion._cap_keep: |commanded| limited to max(cap, |current|).
double cap_keep(double commanded, double current, double cap);
// ship_motion._ramp_toward.
double ramp_toward(double current, double target, double step);
// ship_motion.law_step_vector.
Vec3 law_step_vector(const Vec3& cur, const Vec3& target, double accel,
                     double dt);

// ship_motion.step_vector_velocity over the ship's `_motion_vel` (`mv`: []
// None, else (vx, vy, vz, speed); any other size throws
// std::invalid_argument): the new vector and speed, and the acceleration it
// records ((v - v0) / dt; zeros when dt <= 0).
struct VectorStep {
    Vec3 vel;
    double speed;
    Vec3 accel;
};
VectorStep step_vector_velocity(const std::vector<double>& mv,
                                const Vec3& forward, double current_speed,
                                double target_speed, double accel, double dt,
                                bool snap);

// ship_motion._effective_motion: the impulse engine `ies` (nullptr: none)
// and the output fraction its derating walk gave (impulse_fractions'
// output).
struct Limits {
    bool has_linear = false;
    double max_speed = 0.0, max_accel = 0.0;
    bool has_angular = false;
    double max_ang_vel = 0.0, max_ang_accel = 0.0;
};
Limits effective_motion(const SubsystemRow* ies, double output_fraction);

// TGMatrix3.MakeRotation / MultMatrix (math.py).
Mat3 make_rotation(double angle, const Vec3& axis);
Mat3 mult(const Mat3& a, const Mat3& b);
// The body-frame rotation step (_integrate_rotation; the helm's
// _apply_body_rotation with cav = (pitch, -roll, -yaw)): R . (R_pitch .
// R_yaw . R_roll) for the body rate `cav`. False (R unchanged) when every
// component is 0.0.
bool integrate_rotation(const Vec3& cav, double dt, const Mat3& R, Mat3& out);

// TGPoint3.Unitize (in place, the length before), Cross; ships._to_body
// (R^T . v).
double unitize(Vec3& v);
Vec3 cross(const Vec3& a, const Vec3& b);
Vec3 to_body(const Mat3& R, const Vec3& v);

// ShipClass._steer_turn_goal(dt, max_aa) for the goal row `goal` (the
// row's `_turn_goal` encoding: [1, p(3)], [2, pf(3), pt(3), 0] or [2,
// pf(3), pt(3), 1, sf(3), st(3)]; the pf / sf body frame). `here` is
// GetWorldLocation, `R` GetWorldRotation and `cav` the body rate, as the
// step reads them. `wrote` false: the goal has no vectors left (a loc
// point the ship sits on), nothing to write, both angles 0.0.
struct TurnSteer {
    bool wrote = false;
    Vec3 setpoint{0.0, 0.0, 0.0};  // body frame
    double primary_angle = 0.0, roll_angle = 0.0;
};
TurnSteer steer_turn_goal(const std::vector<double>& goal, const Vec3& here,
                          const Mat3& R, const Vec3& cav, double dt,
                          double max_aa);

// ShipClass.TurnTowardDifference's frame: the rotation delta d (axis *
// angle, world) applied to R's forward and up. `zero`: |d| < 1e-9 (the
// call is a no-op).
struct TurnDifference {
    bool zero = false;
    Vec3 target_forward{0.0, 0.0, 0.0}, target_up{0.0, 0.0, 0.0};
};
TurnDifference turn_difference(const Vec3& d, const Mat3& R);

}  // namespace motion_law

}  // namespace dauntless::combat
