// Kernel M (motion_step.h) on hand-built mirror rows. The native-vs-Python
// differential, one test per branch, is tests/unit/test_native_motion_kernel.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/motion_step.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

constexpr double kDt = 1.0 / 60.0;

// The walk ran to the end, refusing exactly row `at` for `why` (a refusal
// stops nothing: native App layer Stage 3c, spec section 4.3).
::testing::AssertionResult refused_one(const MotionResult& r, int64_t at,
                                       MotionReason why) {
    if (r.stop != MotionStop::Done)
        return ::testing::AssertionFailure() << "stopped";
    if (r.refused.size() != 1u)
        return ::testing::AssertionFailure()
               << r.refused.size() << " refusals";
    if (r.refused[0].at != at || r.refused[0].reason != why)
        return ::testing::AssertionFailure()
               << "refused row " << r.refused[0].at << " reason "
               << static_cast<int>(r.refused[0].reason);
    return ::testing::AssertionSuccess();
}

struct World {
    TransformStore store;
    Mirror m{store};
    std::vector<std::pair<uint32_t, uint32_t>> xf;

    // A stock ship at `pos` with the identity rotation, no IES, no
    // setpoints, a TGPoint3 _current_angular_velocity and _angular_velocity
    // (both zero), as ShipClass.__init__ leaves them.
    int64_t ship(double x = 0.0) {
        auto [xi, xg] = store.alloc();
        store.set_position(xi, xg, x, 0.0, 0.0);
        xf.emplace_back(xi, xg);
        const int64_t h = m.register_row(Kind::Object, xi, xg,
                                         static_cast<int64_t>(xf.size()));
        m.set_i(h, Field::is_ship_class, 1);
        m.set_fv(h, Field::_current_angular_velocity, {0.0, 0.0, 0.0});
        m.set_fv(h, Field::_angular_velocity, {0.0, 0.0, 0.0});
        m.set_fv(h, Field::_velocity, {0.0, 0.0, 0.0});
        return h;
    }
    // _speed_setpoint = (speed, (0, 1, 0), MODEL) and a zero angular one.
    void setpoints(int64_t h, double speed) {
        m.set_floats(h, Field::_speed_setpoint, {speed, 0.0, 1.0, 0.0, 0.0});
        m.set_fv(h, Field::_target_angular_velocity_setpoint,
                 {0.0, 0.0, 0.0});
    }
    std::array<double, 3> pos(size_t i) const {
        return store.position(xf[i].first, xf[i].second);
    }
    std::array<double, 9> rot(size_t i) const {
        return store.rotation(xf[i].first, xf[i].second);
    }
    MotionResult step(const std::vector<int64_t>& rows, int64_t player = -1,
                      int64_t begin = 0, bool resume = false) {
        // Traced: the tests read what each row committed.
        return motion_step(m, store, rows, player, kDt, begin, resume,
                           /*trace=*/true);
    }
};

}  // namespace

TEST(MotionStep, BranchOrder) {
    World w;
    // Immobile beats a warp and an arrival: passed over, nothing written
    // but its zero acceleration (the mirror's is None: it differs).
    const int64_t a = w.ship();
    w.setpoints(a, 5.0);
    w.m.set_i(a, Field::_static, 1);
    w.m.set_i(a, Field::_insystem_warp_transit, 1);
    w.m.set_i(a, Field::arriving, 1);
    MotionResult r = w.step({a});
    EXPECT_EQ(r.stop, MotionStop::Done);
    EXPECT_EQ(r.at, 1);
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_EQ(r.writes[0].what, kAccel);
    EXPECT_EQ(r.writes[0].accel, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_TRUE(r.refused.empty());
    // A warp beats an arrival.
    const int64_t b = w.ship();
    w.setpoints(b, 5.0);
    w.m.set_i(b, Field::_insystem_warp_transit, 1);
    w.m.set_i(b, Field::arriving, 1);
    r = w.step({b});
    EXPECT_EQ(r.stop, MotionStop::WarpRow);
    EXPECT_EQ(r.at, 0);
    EXPECT_TRUE(r.refused.empty());
    // An arrival beats the setpoint-less drift.
    const int64_t c = w.ship();
    w.m.set_fv(c, Field::_velocity, {1.0, 0.0, 0.0});
    w.m.set_i(c, Field::arriving, 1);
    r = w.step({c});
    EXPECT_EQ(r.stop, MotionStop::Done);
    EXPECT_EQ(w.pos(2)[0], 0.0);
    // Setpoint-less: the player is left alone, anyone else drifts.
    w.m.set_i(c, Field::arriving, 0);
    r = w.step({c}, c);
    EXPECT_EQ(w.pos(2)[0], 0.0);
    r = w.step({c});
    EXPECT_EQ(w.pos(2)[0], 1.0 * kDt);
    // No row (or a dead one): a refusal (NoRow; native App layer Stage 3e
    // Task 6), the walk done.
    r = w.step({-1});
    EXPECT_EQ(r.stop, MotionStop::Done);
    EXPECT_TRUE(refused_one(r, 0, MotionReason::NoRow));
    // A bad transform: a refusal.
    const int64_t d = w.ship();
    w.store.free(w.xf[3].first, w.xf[3].second);
    r = w.step({d});
    EXPECT_TRUE(refused_one(r, 0, MotionReason::BadTransform));
    EXPECT_EQ(r.at, 1);
}

// A refusal writes nothing of its row and the walk goes on: the rows after
// it are the kernel's too (native App layer Stage 3c, spec section 4.3).
TEST(MotionStep, RefusalWritesNothingAndTheWalkGoesOn) {
    World w;
    const int64_t a = w.ship(), b = w.ship(100.0), c = w.ship(200.0);
    for (int64_t h : {a, b, c}) w.setpoints(h, 5.0);
    w.m.set_fv(b, Field::_current_angular_velocity, {});  // unset: refused
    const MotionResult r = w.step({a, b, c});
    EXPECT_TRUE(refused_one(r, 1, MotionReason::Unrepresentable));
    EXPECT_EQ(r.at, 3);
    ASSERT_EQ(r.writes.size(), 2u);
    EXPECT_EQ(r.writes[0].row, 0u);
    EXPECT_EQ(r.writes[1].row, 2u);
    EXPECT_EQ(w.m.object(a)->_current_speed, 5.0);   // the snap, committed
    EXPECT_NE(w.pos(0)[1], 0.0);
    // Nothing of row 1 was written; row 2 is committed.
    EXPECT_EQ(w.m.object(b)->_current_speed, 0.0);
    EXPECT_EQ(w.pos(1)[1], 0.0);
    EXPECT_EQ(w.m.object(c)->_current_speed, 5.0);
    EXPECT_NE(w.pos(2)[1], 0.0);
    // A throw inside the row (a helper's "answer in Python") that is not an
    // unnamed ref is refused the same way, as Unrepresentable: here
    // impulse_fractions meets an impulse engine whose parent ship is an
    // Object row that is not a ShipClass (_out_of_action cannot prove it).
    const int64_t ies = w.m.register_row(Kind::Subsystem);
    const int64_t not_a_ship = w.m.register_row(Kind::Object);
    w.m.set_ref(ies, Field::_parent_ship, not_a_ship);
    w.m.set_ref(c, Field::_impulse_engine_subsystem, ies);
    const double speed = w.m.object(c)->_current_speed;
    const auto pos = w.pos(2);
    const MotionResult r2 = w.step({c});
    EXPECT_TRUE(refused_one(r2, 0, MotionReason::Unrepresentable));
    EXPECT_TRUE(r2.writes.empty());
    EXPECT_EQ(w.m.object(c)->_current_speed, speed);
    EXPECT_EQ(w.pos(2), pos);
}

// An impulse-engine or pod ref the mirror cannot name (-2: a referent with
// no row) or whose row is gone is a refusal like a row-less ship
// (DroppedRef; native App layer Stage 3e Task 6), nothing of it written,
// and the walk goes on.
TEST(MotionStep, DroppedImpulseRefIsRefused) {
    World w;
    const int64_t a = w.ship(), c = w.ship(200.0);
    for (int64_t h : {a, c}) w.setpoints(h, 5.0);
    const auto check = [&](const char* what) {
        const MotionResult r = w.step({a, c});
        EXPECT_EQ(r.stop, MotionStop::Done) << what;
        EXPECT_EQ(r.at, 2) << what;
        EXPECT_TRUE(refused_one(r, 1, MotionReason::DroppedRef)) << what;
        ASSERT_EQ(r.writes.size(), 1u) << what;
        EXPECT_EQ(r.writes[0].row, 0u) << what;
        EXPECT_EQ(w.m.object(c)->_current_speed, 0.0) << what;
    };
    w.m.set_ref(c, Field::_impulse_engine_subsystem, kRefUnrepresentable);
    check("engine -2");
    const int64_t ies = w.m.register_row(Kind::Subsystem);
    w.m.set_ref(c, Field::_impulse_engine_subsystem, ies);
    w.m.unregister_row(ies);
    check("engine row gone");
    const int64_t ies2 = w.m.register_row(Kind::Subsystem);
    const int64_t pod = w.m.register_row(Kind::Subsystem);
    w.m.set_ref(c, Field::_impulse_engine_subsystem, ies2);
    w.m.set_ids(ies2, Field::_children, {pod, kRefUnrepresentable});
    check("pod -2");
    // An unnamed ref met inside impulse_fractions, past ies_of's checks, is
    // the same case (final fix wave, review M-5): the engine's parent
    // subsystem, a pod's _property, the engine's parent ship.
    w.m.set_ids(ies2, Field::_children, {pod});
    w.m.set_ref(ies2, Field::_parent_subsystem, kRefUnrepresentable);
    check("engine _parent_subsystem -2");
    w.m.set_ref(ies2, Field::_parent_subsystem, -1);
    w.m.set_ref(pod, Field::_property, kRefUnrepresentable);
    check("pod _property -2");
    const int64_t prop = w.m.register_row(Kind::Property);
    w.m.set_ref(pod, Field::_property, prop);
    w.m.unregister_row(prop);
    check("pod _property row gone");
    w.m.set_ref(pod, Field::_property, -1);
    w.m.set_ref(ies2, Field::_parent_ship, kRefUnrepresentable);
    check("engine _parent_ship -2");
    // A pod Property whose MaxCondition its row could not hold (Stage 3e
    // Task 3's ok flag 0) is the same refusal.
    w.m.set_ref(ies2, Field::_parent_ship, -1);
    const int64_t prop2 = w.m.register_row(Kind::Property);
    w.m.set_i(prop2, Field::MaxCondition_ok, 0);
    w.m.set_ref(pod, Field::_property, prop2);
    check("pod _property MaxCondition not ok");
}

// A row-less ship is a refusal (NoRow; native App layer Stage 3e Task 6):
// the walk goes on, the rows before and after it committed.
TEST(MotionStep, NoRowIsRefusedAndTheWalkGoesOn) {
    World w;
    const int64_t a = w.ship(), c = w.ship(200.0);
    for (int64_t h : {a, c}) w.setpoints(h, 5.0);
    const MotionResult r = w.step({a, -1, c});
    EXPECT_EQ(r.stop, MotionStop::Done);
    EXPECT_EQ(r.at, 3);
    EXPECT_TRUE(refused_one(r, 1, MotionReason::NoRow));
    ASSERT_EQ(r.writes.size(), 2u);
    EXPECT_EQ(r.writes[0].row, 0u);
    EXPECT_EQ(r.writes[1].row, 2u);
    EXPECT_NE(w.pos(0)[1], 0.0);
    EXPECT_EQ(w.m.object(c)->_current_speed, 5.0);
    EXPECT_NE(w.pos(1)[1], 0.0);
}

TEST(MotionStep, ResumePastWarpOnlyForBegin) {
    World w;
    const int64_t a = w.ship(), b = w.ship(100.0);
    for (int64_t h : {a, b}) {
        w.setpoints(h, 5.0);
        w.m.set_i(h, Field::_insystem_warp_transit, 1);
    }
    MotionResult r = w.step({a, b}, -1, 0, true);
    EXPECT_EQ(r.stop, MotionStop::WarpRow);
    EXPECT_EQ(r.at, 1);
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_EQ(r.writes[0].row, 0u);
    // Resumed at row 1, it is row 1 that runs past its warp.
    r = w.step({a, b}, -1, 1, true);
    EXPECT_EQ(r.stop, MotionStop::Done);
    EXPECT_EQ(r.at, 2);
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_EQ(r.writes[0].row, 1u);
    // Not resumed: row 1 stops at its warp.
    r = w.step({a, b}, -1, 1, false);
    EXPECT_EQ(r.stop, MotionStop::WarpRow);
    EXPECT_EQ(r.at, 1);
    EXPECT_TRUE(r.writes.empty());
}

TEST(MotionStep, DriftWritesOnlyPose) {
    World w;
    const int64_t a = w.ship();
    w.m.set_fv(a, Field::_velocity, {1.0, 2.0, 3.0});
    w.m.set_fv(a, Field::_angular_velocity, {0.0, 0.0, 0.5});
    w.m.set_f(a, Field::_current_speed, 0.25);
    const MotionResult r = w.step({a});
    EXPECT_EQ(r.stop, MotionStop::Done);
    // drift.step sets no attribute: the row logs only its zero
    // acceleration (_no_thrust), and only because the mirror's is None.
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_EQ(r.writes[0].what, kAccel);
    EXPECT_EQ(r.writes[0].accel, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(w.pos(0)[0], 0.0 + 1.0 * kDt);
    EXPECT_EQ(w.pos(0)[1], 0.0 + 2.0 * kDt);
    EXPECT_EQ(w.pos(0)[2], 0.0 + 3.0 * kDt);
    EXPECT_NE(w.rot(0)[0], 1.0);         // spun about world Z
    const ObjectRow* o = w.m.object(a);
    EXPECT_EQ(o->_current_speed, 0.25);
    EXPECT_EQ(o->_velocity, (Vec3{1.0, 2.0, 3.0}));
    EXPECT_EQ(o->_drift_velocity_state, 0);
    // Its zeros now held, the next drift step logs nothing at all.
    EXPECT_TRUE(w.step({a}).writes.empty());
    // A `_velocity` that is not a TGPoint3 (state 2) is refused: drift.step
    // reads v.x there and raises.
    w.m.set_i(a, Field::_velocity_state, 2);
    EXPECT_TRUE(refused_one(w.step({a}), 0, MotionReason::Unrepresentable));
    w.m.set_fv(a, Field::_velocity, {1.0, 2.0, 3.0});
    // A spin whose rate underflows to zero is Python's ZeroDivisionError:
    // refused (FallBack).
    w.m.set_fv(a, Field::_angular_velocity, {1e-200, 0.0, 0.0});
    EXPECT_TRUE(refused_one(w.step({a}), 0, MotionReason::FallBack));
}

TEST(MotionStep, AnyIntAngularSpace) {
    // _angular_space is the exact int Python wrote (owned by the row since
    // Stage 4d Task 4; before it, Python's `value == 0` was pushed as 0/1
    // and anything else refused): 0 spins in MODEL space, every other int
    // in WORLD space, Python's own `== MODEL_SPACE`, never refused.
    auto spun = [](int64_t space) {
        World w;
        const int64_t a = w.ship();
        w.m.set_fv(a, Field::_angular_velocity, {0.3, 0.0, 0.5});
        w.m.set_i(a, Field::_angular_space, space);
        EXPECT_EQ(w.step({a}).stop, MotionStop::Done);
        return w.rot(0);
    };
    const auto world = spun(1);
    for (int64_t v : {int64_t{2}, int64_t{-3}, INT64_MAX, INT64_MIN})
        EXPECT_EQ(spun(v), world) << v;
    // Identity rotation: the two frames agree on R, so set R off identity
    // to tell them apart.
    auto spun_rotated = [](int64_t space) {
        World w;
        const int64_t a = w.ship();
        w.store.set_rotation(w.xf[0].first, w.xf[0].second,
                             {0.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0});
        w.m.set_fv(a, Field::_angular_velocity, {0.3, 0.0, 0.5});
        w.m.set_i(a, Field::_angular_space, space);
        EXPECT_EQ(w.step({a}).stop, MotionStop::Done);
        return w.rot(0);
    };
    EXPECT_NE(spun_rotated(0), spun_rotated(1));
    EXPECT_EQ(spun_rotated(7), spun_rotated(1));
}

TEST(MotionStep, SignedZeroRotation) {
    World w;
    const int64_t a = w.ship();
    // An all -0.0 rate is falsy (`x or y or z`): no rotation, and the
    // ramp keeps the -0.0 bits.
    w.setpoints(a, 0.0);
    w.m.set_fv(a, Field::_current_angular_velocity, {-0.0, -0.0, -0.0});
    w.m.set_fv(a, Field::_target_angular_velocity_setpoint,
               {-0.0, -0.0, -0.0});
    const auto r0 = w.rot(0);
    MotionResult r = w.step({a});
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_TRUE(r.writes[0].what & kAngVel);
    for (double v : r.writes[0].cav) {
        EXPECT_EQ(v, 0.0);
        EXPECT_TRUE(std::signbit(v));
    }
    EXPECT_EQ(w.rot(0), r0);
    // TGMatrix3.MultMatrix's leading `0.0 +`: a row of -0.0 times any
    // column is +0.0, never the bare sum's -0.0.
    w.store.set_rotation(w.xf[0].first, w.xf[0].second,
                         {-0.0, -0.0, -0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0});
    w.m.set_fv(a, Field::_current_angular_velocity, {0.5, -0.0, -0.0});
    w.m.set_fv(a, Field::_target_angular_velocity_setpoint,
               {0.5, -0.0, -0.0});
    r = w.step({a});
    ASSERT_EQ(r.writes.size(), 1u);
    const auto r1 = w.rot(0);
    for (int j = 0; j < 3; ++j) {
        EXPECT_EQ(r1[j], 0.0);
        EXPECT_FALSE(std::signbit(r1[j])) << j;
    }
    EXPECT_NE(r1[4], 1.0);               // it did pitch
}

TEST(MotionStep, FallbackAccelOnZeroLimits) {
    World w;
    const int64_t a = w.ship();
    const int64_t ies = w.m.register_row(Kind::Subsystem);
    w.m.set_i(ies, Field::_is_on, 1);
    w.m.set_f(ies, Field::_power_percentage_wanted, 1.0);
    w.m.set_f(ies, Field::_max_speed, 6.3);
    w.m.set_f(ies, Field::_max_accel, 0.0);
    w.m.set_f(ies, Field::_max_angular_velocity, 0.3);
    w.m.set_f(ies, Field::_max_angular_accel, 0.0);
    w.m.set_ref(a, Field::_impulse_engine_subsystem, ies);
    w.setpoints(a, 5.0);
    w.m.set_fv(a, Field::_target_angular_velocity_setpoint, {0.5, 0.0, 0.0});
    const MotionResult r = w.step({a});
    ASSERT_EQ(r.writes.size(), 1u);
    // Linear: min(1e9, |5 - 0| / 1.0) * dt; angular: the 1e9 * dt step
    // snaps onto the 0.3 cap.
    EXPECT_EQ(r.writes[0].speed, 5.0 * kDt);
    EXPECT_EQ(r.writes[0].cav[0], 0.3);
    EXPECT_EQ(w.m.object(a)->_current_speed, 5.0 * kDt);
}

// The motion law: the velocity vector moves toward forward x target by
// min(accel, |gap| / tau) * dt, its speed is the vector's length, and the
// step / dt is logged as the acceleration.
TEST(MotionStep, VelocityVectorLaw) {
    World w;
    const int64_t a = w.ship();
    // A bare ship's limits are the snap; give it a real engine.
    const int64_t ies = w.m.register_row(Kind::Subsystem);
    w.m.set_i(ies, Field::_is_on, 1);
    w.m.set_f(ies, Field::_power_percentage_wanted, 1.0);
    w.m.set_f(ies, Field::_max_condition, 100.0);
    w.m.set_f(ies, Field::_condition, 100.0);
    w.m.set_f(ies, Field::_max_speed, 6.0);
    w.m.set_f(ies, Field::_max_accel, 1.5);
    w.m.set_ref(a, Field::_impulse_engine_subsystem, ies);
    w.setpoints(a, 6.0);
    // Moving sideways at 2 GU/s, nose along +y: the vector bends toward
    // the nose, it does not snap round.
    w.m.set_f(a, Field::_current_speed, 2.0);
    w.m.set_floats(a, Field::_motion_vel, {2.0, 0.0, 0.0, 2.0});
    w.m.set_fv(a, Field::_velocity, {2.0, 0.0, 0.0});
    const MotionResult r = w.step({a});
    ASSERT_EQ(r.stop, MotionStop::Done);
    ASSERT_EQ(r.writes.size(), 1u);
    const MotionWrite& x = r.writes[0];
    EXPECT_TRUE(x.what & kMotionVel);
    EXPECT_TRUE(x.what & kAccel);
    const double ex = 0.0 - 2.0, ey = 6.0 - 0.0;
    const double e = std::sqrt(ex * ex + ey * ey);
    const double k = 1.5 * kDt / e;       // min(1.5, e / 1) = 1.5
    EXPECT_EQ(x.velocity, (Vec3{2.0 + ex * k, 0.0 + ey * k, 0.0}));
    EXPECT_EQ(x.motion_vel[3], x.speed);
    EXPECT_EQ(x.accel[0], (x.velocity[0] - 2.0) / kDt);
    const std::vector<double> mv = w.m.get_floats(a, Field::_motion_vel);
    ASSERT_EQ(mv.size(), 4u);
    EXPECT_EQ(mv[0], x.velocity[0]);
    // (A turn goal the mirror cannot represent was refused here until Stage
    // 7c: its setter now refuses one, so no row holds it.)
}

// A stored TurnTowardLocation goal is steered natively (ShipClass.
// _steer_turn_goal): a Galaxy-like row (MaxAngularAccel 0.12) at rest at the
// origin, nose +y, the point 90 degrees to starboard. The committed setpoint
// is Python's for the same inputs, produced by (one-off, 2026-11-06):
//   ship = ShipClass(); ship.SetTranslateXYZ(0, 0, 0)
//   ies = ImpulseEngineSubsystem("IES"); ies.SetMaxSpeed(6.3)
//   ies.SetMaxAccel(1.5); ies.SetMaxAngularVelocity(0.28)
//   ies.SetMaxAngularAccel(0.12); ship.SetImpulseEngineSubsystem(ies)
//   ship._speed_setpoint = (0.0, TGPoint3(0, 1, 0), 0)
//   ship.TurnTowardLocation(TGPoint3(100, 0, 0))
//   ship_motion._step_ship_motion(ship, 1 / 60)
//   [v.hex() for v in (sp.x, sp.y, sp.z)]   # sp: the setpoint after
// -> 0x0.0p+0 0x0.0p+0 -0x1.eb851eb851eb6p-4 (a yaw to starboard: w + a *
// BC_IMPULSE_TAU with the planned acceleration held at MaxAngularAccel).
TEST(MotionStep, SteersLocGoalFromRest) {
    World w;
    const int64_t a = w.ship();
    const int64_t ies = w.m.register_row(Kind::Subsystem);
    w.m.set_i(ies, Field::_is_on, 1);
    w.m.set_f(ies, Field::_power_percentage_wanted, 1.0);
    w.m.set_f(ies, Field::_max_condition, 100.0);
    w.m.set_f(ies, Field::_condition, 100.0);
    w.m.set_f(ies, Field::_max_speed, 6.3);
    w.m.set_f(ies, Field::_max_accel, 1.5);
    w.m.set_f(ies, Field::_max_angular_velocity, 0.28);
    w.m.set_f(ies, Field::_max_angular_accel, 0.12);
    w.m.set_ref(a, Field::_impulse_engine_subsystem, ies);
    w.setpoints(a, 0.0);
    w.m.set_floats(a, Field::_turn_goal, {1.0, 100.0, 0.0, 0.0});
    w.m.set_i(a, Field::turn_goal_owns_setpoint, 1);
    const MotionResult r = w.step({a});
    ASSERT_EQ(r.stop, MotionStop::Done);
    ASSERT_EQ(r.writes.size(), 1u);
    const MotionWrite& x = r.writes[0];
    EXPECT_TRUE(x.what & kSteer);
    EXPECT_EQ(w.m.get_i(a, Field::turn_goal_owns_setpoint), 1);
    const Vec3 want{0.0, 0.0, -0x1.eb851eb851eb6p-4};
    EXPECT_EQ(x.setpoint, want);
    const ObjectRow& o = *w.m.object(a);
    EXPECT_EQ(o._target_angular_velocity_setpoint, want);
    EXPECT_EQ(o._target_angular_velocity_setpoint_state, 1);
    EXPECT_EQ(o._target_angular_velocity_fraction_state, 0);
    // The angular law steps toward it uncapped: -0.12 * dt this tick.
    EXPECT_EQ(x.cav[2], -0x1.0624dd2f1a9fbp-9);
    // The goal itself is unchanged (it is the spec, not its setpoint).
    EXPECT_EQ(w.m.get_floats(a, Field::_turn_goal),
              (std::vector<double>{1.0, 100.0, 0.0, 0.0}));
}

// The acceleration is the law's own step / dt, written back only when it
// differs (bitwise) from the mirror's: a ship cruising at its target steps
// by zero, so its first commit writes the zeros (the mirror's is empty,
// None) and its second appends no kAccel.
TEST(MotionStep, AccelIsLawStepAndSkipsWhenUnchanged) {
    World w;
    const int64_t a = w.ship();
    const int64_t ies = w.m.register_row(Kind::Subsystem);
    w.m.set_i(ies, Field::_is_on, 1);
    w.m.set_f(ies, Field::_power_percentage_wanted, 1.0);
    w.m.set_f(ies, Field::_max_condition, 100.0);
    w.m.set_f(ies, Field::_condition, 100.0);
    w.m.set_f(ies, Field::_max_speed, 6.0);
    w.m.set_f(ies, Field::_max_accel, 1.5);
    w.m.set_ref(a, Field::_impulse_engine_subsystem, ies);
    w.setpoints(a, 5.0);
    w.m.set_f(a, Field::_current_speed, 5.0);
    w.m.set_floats(a, Field::_motion_vel, {0.0, 5.0, 0.0, 5.0});
    w.m.set_fv(a, Field::_velocity, {0.0, 5.0, 0.0});
    MotionResult r = w.step({a});
    ASSERT_EQ(r.stop, MotionStop::Done);
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_TRUE(r.writes[0].what & kAccel);
    EXPECT_EQ(r.writes[0].accel, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(w.m.get_floats(a, Field::_acceleration),
              (std::vector<double>{0.0, 0.0, 0.0}));
    r = w.step({a});
    ASSERT_EQ(r.stop, MotionStop::Done);
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_TRUE(r.writes[0].what & kMotionVel);
    EXPECT_FALSE(r.writes[0].what & kAccel);
    // Bitwise: a held -0.0 is not the step's +0.0, so it is written.
    w.m.set_floats(a, Field::_acceleration, {-0.0, 0.0, 0.0});
    r = w.step({a});
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_TRUE(r.writes[0].what & kAccel);
    EXPECT_FALSE(std::signbit(w.m.get_floats(a, Field::_acceleration)[0]));
    // Off its target the step is the law's: from rest, min(1.5, 5 / 1) * dt
    // along +y, over dt.
    w.m.set_f(a, Field::_current_speed, 0.0);
    r = w.step({a});
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_TRUE(r.writes[0].what & kAccel);
    EXPECT_EQ(r.writes[0].accel[0], 0.0);
    EXPECT_EQ(r.writes[0].accel[1], r.writes[0].velocity[1] / kDt);
    EXPECT_EQ(r.writes[0].accel[2], 0.0);
    // A held acceleration the mirror cannot represent is refused.
    w.m.set_floats(a, Field::_acceleration, {0.0, 0.0, 0.0, 0.0});
    r = w.step({a});
    EXPECT_TRUE(refused_one(r, 0, MotionReason::Unrepresentable));
    EXPECT_TRUE(r.writes.empty());
}

// A stored goal steers only while it OWNS the setpoint (the row bit, Python's
// former `goal[1] is setpoint`): a goal whose setpoint was written by anyone
// else flies that setpoint, capped. (Since Stage 7c no row holds a goal the
// kernel cannot steer: native_combat.OwnedTurnGoal refuses it.)
TEST(MotionStep, GoalNotOwningTheSetpointIsNotSteered) {
    World w;
    const int64_t a = w.ship();
    w.setpoints(a, 0.0);
    w.m.set_fv(a, Field::_target_angular_velocity_setpoint, {0.0, 0.0, 0.1});
    w.m.set_floats(a, Field::_turn_goal, {1.0, 100.0, 0.0, 0.0});
    MotionResult r = w.step({a});
    ASSERT_EQ(r.stop, MotionStop::Done);
    ASSERT_EQ(r.writes.size(), 1u);
    EXPECT_FALSE(r.writes[0].what & kSteer);
    EXPECT_EQ(w.m.object(a)->_target_angular_velocity_setpoint,
              (Vec3{0.0, 0.0, 0.1}));
    EXPECT_EQ(w.m.get_i(a, Field::turn_goal_owns_setpoint), 0);
}

// Untraced (the process), a commit still writes the row, and logs nothing.
TEST(MotionStep, UntracedWritesTheRowAndLogsNothing) {
    World w;
    const int64_t a = w.ship();
    w.setpoints(a, 3.0);
    const MotionResult r =
        motion_step(w.m, w.store, {a}, -1, kDt, 0, false);
    ASSERT_EQ(r.stop, MotionStop::Done);
    EXPECT_TRUE(r.writes.empty());
    EXPECT_GT(w.m.get_f(a, Field::_current_speed), 0.0);
    EXPECT_EQ(w.m.get_floats(a, Field::_motion_vel).size(), 4u);
}

// ── motion_law: the ship motion API's and the helm's math (C runtime phase
// 2 Task 14) ─────────────────────────────────────────────────────────────────

namespace {
const motion_law::Mat3 kIdentity{1, 0, 0, 0, 1, 0, 0, 0, 1};
}  // namespace

// The SDK's TurnToward* ETA is made of the steer's primary and roll angles:
// a "dirs" goal +Y onto +X from rest turns acos(0) with no roll, and its
// setpoint is the loc goal's of SteersLocGoalFromRest (the same turn).
TEST(MotionLaw, SteerReturnsTheAnglesTheEtaIsMadeOf) {
    const std::vector<double> goal{2.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0};
    const motion_law::TurnSteer s = motion_law::steer_turn_goal(
        goal, {0.0, 0.0, 0.0}, kIdentity, {0.0, 0.0, 0.0}, kDt, 0.12);
    ASSERT_TRUE(s.wrote);
    EXPECT_EQ(s.primary_angle, std::acos(0.0));
    EXPECT_EQ(s.roll_angle, 0.0);
    EXPECT_EQ(s.setpoint, (Vec3{0.0, 0.0, -0x1.eb851eb851eb6p-4}));
}

// A loc goal the ship sits on has no vectors: nothing written, no angles.
TEST(MotionLaw, SteerOnTheGoalPointWritesNothing) {
    const std::vector<double> goal{1.0, 5.0, 6.0, 7.0};
    const motion_law::TurnSteer s = motion_law::steer_turn_goal(
        goal, {5.0, 6.0, 7.0}, kIdentity, {0.0, 0.0, 0.0}, kDt, 0.12);
    EXPECT_FALSE(s.wrote);
    EXPECT_EQ(s.primary_angle, 0.0);
    EXPECT_EQ(s.roll_angle, 0.0);
}

// The keep rule caps future acceleration and never brakes (spec
// 2026-06-10-impulse-engine-degradation-design.md section 3; the four cases
// tests/unit/test_impulse_degradation_motion.py pinned on the frozen Python
// _cap_keep, deleted with it by C runtime phase 2 hygiene slice 2.8).
TEST(MotionLaw, CapKeepCapsWithoutBraking) {
    // Current under the cap: the commanded value is clamped to the cap.
    EXPECT_EQ(motion_law::cap_keep(10.0, 1.0, 3.0), 3.0);
    // Already above the cap: keep the current, never dragged down by it.
    EXPECT_EQ(motion_law::cap_keep(10.0, 5.0, 3.0), 5.0);
    // Easing off below the current (still above the cap) is allowed.
    EXPECT_EQ(motion_law::cap_keep(4.0, 5.0, 3.0), 4.0);
    // A reverse command keeps its sign.
    EXPECT_EQ(motion_law::cap_keep(-10.0, 0.0, 3.0), -3.0);
}

// Where CPython raises, the law throws PyError naming the exception: the
// landing step's `-w / dt` at dt 0 is a ZeroDivisionError.
TEST(MotionLaw, AZeroDivisionIsReportedAsPythonsError) {
    const std::vector<double> goal{2.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0};
    try {
        motion_law::steer_turn_goal(goal, {0.0, 0.0, 0.0}, kIdentity,
                                    {0.0, 0.0, 0.1}, 0.0, 0.12);
        FAIL() << "no PyError";
    } catch (const motion_law::PyError& e) {
        EXPECT_EQ(e.raised, motion_law::Raise::ZeroDivision);
    }
}

// step_vector_velocity from rest: one law step along the nose, the
// acceleration its own (v - v0) / dt. Python's values (ship_motion.
// step_vector_velocity(ship, TGPoint3(0, 1, 0), 0.0, 6.3, 1.5, 1 / 60) on a
// ship with no _motion_vel, before Task 14 froze it): vy and the speed
// 0x1.999999999999bp-6, ay 0x1.8000000000001p+0.
TEST(MotionLaw, StepVectorVelocityFromRest) {
    const motion_law::VectorStep s = motion_law::step_vector_velocity(
        {}, {0.0, 1.0, 0.0}, 0.0, 6.3, 1.5, kDt, false);
    EXPECT_EQ(s.vel, (Vec3{0.0, 0x1.999999999999bp-6, 0.0}));
    EXPECT_EQ(s.speed, 0x1.999999999999bp-6);
    EXPECT_EQ(s.accel, (Vec3{0.0, 0x1.8000000000001p+0, 0.0}));
    // snap (no authored limits): the whole gap in one step, from a trusted
    // vector ([3] == the speed).
    const motion_law::VectorStep t = motion_law::step_vector_velocity(
        {1.0, 0.0, 0.0, 9.0}, {0.0, 1.0, 0.0}, 9.0, 9.0, kFallbackMaxAccel,
        kDt, true);
    EXPECT_EQ(t.vel, (Vec3{0.0, 9.0, 0.0}));
    EXPECT_EQ(t.speed, 9.0);
    // A _motion_vel of any other size is refused.
    EXPECT_THROW(motion_law::step_vector_velocity({1.0}, {0.0, 1.0, 0.0}, 0.0,
                                                  1.0, 1.0, kDt, false),
                 std::invalid_argument);
}
