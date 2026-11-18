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
// oracle_motion.py (_step_ship_motion, drift_step), the law they call stays
// in engine/appc/ship_motion.py. It reads only the combat mirror and the transform store, so it runs
// with the GIL released.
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

// ship_motion.FALLBACK_MAX_ACCEL and BC_IMPULSE_TAU.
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

}  // namespace dauntless::combat
