// The native warp-state step (warp_in_step.h) on hand-built mirror rows:
// the slide's lerp and its landing at 1/60 s ticks, the hold's writes, the
// end (placement, arriving), the guards (no parent, dead, dying, no set),
// the transition, both halves alone, and THE REFUSALS. The Python side,
// against the frozen oracle, is tests/unit/test_stage4d_warp_state_step.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/warp_in_step.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::warp_in;
using dauntless::TransformStore;

namespace {

constexpr double kDt = 1.0 / 60.0;

struct World {
    TransformStore store;
    Mirror m{store};
    int64_t set = -1;

    World() { set = m.register_row(Kind::Set); }

    // A stock ShipClass row in `set` at (x, y, z), with a stock warp engine.
    int64_t ship(double x = -50.0, double y = 20.0, double z = 5.0) {
        const auto [xi, xg] = store.alloc();
        store.set_position(xi, xg, x, y, z);
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_ship_class, 1);
        m.set_i(h, Field::is_damageable, 1);
        m.set_f(h, Field::_life_time, 1.0e30);
        m.set_i(h, Field::warp_lookup_stock, 1);
        m.set_i(h, Field::warp_hold_stock, 1);
        m.set_ref(h, Field::_containing_set, set);
        const int64_t w = m.register_row(Kind::Subsystem);
        m.set_i(w, Field::warp_in_kind, kStockWarpEngine);
        m.set_ref(w, Field::_parent_ship, h);
        m.set_ref(h, Field::_warp_engine_subsystem, w);
        return h;
    }
    int64_t sub(int64_t ship) {
        return m.get_ref(ship, Field::_warp_engine_subsystem);
    }
    // A slide from (sx, sy, sz) to (ex, 0, 0), rotation `rot`, elapsed 0.
    void slide(int64_t ship, double ex = 100.0,
               std::array<double, 9> rot = {0, -1, 0, 1, 0, 0, 0, 0, 1}) {
        const int64_t w = sub(ship);
        std::vector<double> d = {-50.0, 20.0, 5.0, ex, 0.0, 0.0};
        d.insert(d.end(), rot.begin(), rot.end());
        d.push_back(0.0);
        m.set_floats(w, Field::_dewarp_drive, d);
        const int64_t p = m.register_row(Kind::Object);
        m.set_ref(w, Field::_placement, p);
        m.set_i(ship, Field::arriving, 1);
        m.set_floats(w, Field::_transition_remaining, {2.0});
        m.set_i(w, Field::_warp_state, 5);
    }
    std::array<double, 3> pos(int64_t ship) {
        const ObjectRow& o = *m.object(ship);
        return store.position(static_cast<uint32_t>(o.xform_index),
                              static_cast<uint32_t>(o.xform_gen));
    }
    WarpStepResult step(int64_t ship, double dt = kDt) {
        return warp_in_step(m, store, ship, dt);
    }
    const SubsystemRow& w(int64_t ship) { return *m.subsystem(sub(ship)); }
};

TEST(WarpInStep, SlideLerpsWithTheSmoothstep) {
    World w;
    const int64_t s = w.ship();
    w.slide(s);
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    const double elapsed = 0.0 + kDt;
    const double t = elapsed / 2.0;
    const double k = t * t * (3.0 - 2.0 * t);
    const auto p = w.pos(s);
    EXPECT_EQ(p[0], -50.0 + (100.0 - -50.0) * k);
    EXPECT_EQ(p[1], 20.0 + (0.0 - 20.0) * k);
    EXPECT_EQ(p[2], 5.0 + (0.0 - 5.0) * k);
    EXPECT_EQ(w.w(s)._dewarp_drive[kElapsed], elapsed);
    EXPECT_EQ(w.w(s)._transition_remaining, std::vector<double>{2.0 - kDt});
}

TEST(WarpInStep, TheHoldWritesTheRotationAndZeroes) {
    World w;
    const int64_t s = w.ship();
    w.m.set_fv(s, Field::_velocity, {3.0, 4.0, 5.0});
    w.m.set_fv(s, Field::_angular_velocity, {1.0, 0.0, 0.0});
    w.m.set_f(s, Field::_current_speed, 7.0);
    w.m.set_fv(s, Field::_current_angular_velocity, {0.0, 0.5, 0.0});
    ASSERT_EQ(w.m.object(s)->_angular_space_set, 0);
    w.slide(s);
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    const ObjectRow& o = *w.m.object(s);
    const auto r = w.store.rotation(static_cast<uint32_t>(o.xform_index),
                                    static_cast<uint32_t>(o.xform_gen));
    EXPECT_EQ(r, (std::array<double, 9>{0, -1, 0, 1, 0, 0, 0, 0, 1}));
    EXPECT_EQ(o._velocity, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(o._velocity_state, 1);
    EXPECT_EQ(o._angular_velocity, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(o._angular_velocity_state, 1);
    EXPECT_EQ(o._angular_space, kWorldSpace);
    EXPECT_EQ(o._angular_space_set, 1);  // set_i: present
    EXPECT_EQ(o._current_speed, 0.0);
    EXPECT_EQ(o._current_angular_velocity, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(o.arriving, 1);
}

TEST(WarpInStep, LandsOnTheHundredTwentiethSixtiethAndEnds) {
    World w;
    const int64_t s = w.ship();
    w.slide(s);
    for (int i = 0; i < 119; ++i) ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    EXPECT_EQ(w.w(s)._dewarp_drive.size(), kDriveLen);
    EXPECT_EQ(w.w(s)._warp_state, 5);
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    EXPECT_TRUE(w.w(s)._dewarp_drive.empty());
    EXPECT_EQ(w.w(s)._placement, -1);
    EXPECT_EQ(w.m.object(s)->arriving, 0);
    EXPECT_EQ(w.pos(s), (std::array<double, 3>{100.0, 0.0, 0.0}));
    // The transition (2.0 s) lands the same tick: 120 sixtieths.
    EXPECT_EQ(w.w(s)._warp_state, kNotWarping);
    EXPECT_TRUE(w.w(s)._transition_remaining.empty());
    EXPECT_EQ(w.w(s)._transition_remaining_set, 1);
}

TEST(WarpInStep, GuardsEndTheSlideUnmoved) {
    for (int how = 0; how < 4; ++how) {
        World w;
        const int64_t s = w.ship();
        w.slide(s);
        if (how == 0) w.m.set_i(s, Field::_dead, 1);
        if (how == 1) w.m.set_i(s, Field::_dying, 1);
        if (how == 2) w.m.set_f(s, Field::_life_time, 0.5);
        if (how == 3) w.m.set_ref(s, Field::_containing_set, -1);
        ASSERT_EQ(w.step(s).refusal, WarpRefusal::None) << how;
        EXPECT_EQ(w.pos(s), (std::array<double, 3>{-50.0, 20.0, 5.0})) << how;
        EXPECT_TRUE(w.w(s)._dewarp_drive.empty()) << how;
        EXPECT_EQ(w.w(s)._placement, -1) << how;
        EXPECT_EQ(w.m.object(s)->arriving, 0) << how;
        EXPECT_EQ(w.w(s)._transition_remaining,
                  std::vector<double>{2.0 - kDt}) << how;
    }
}

TEST(WarpInStep, NoParentEndsWithoutAnArrivingWrite) {
    World w;
    const int64_t s = w.ship();
    w.slide(s);
    w.m.set_ref(w.sub(s), Field::_parent_ship, -1);
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    EXPECT_TRUE(w.w(s)._dewarp_drive.empty());
    EXPECT_EQ(w.m.object(s)->arriving, 1);  // push_arriving(None)
}

TEST(WarpInStep, TransitionAloneAndItsEpsilon) {
    World w;
    const int64_t s = w.ship();
    const int64_t sub = w.sub(s);
    w.m.set_i(sub, Field::_warp_state, 6);
    w.m.set_floats(sub, Field::_transition_remaining, {0.5 + 0.5e-9});
    ASSERT_EQ(transition_step(w.m, sub, 0.5).refusal, WarpRefusal::None);
    EXPECT_EQ(w.w(s)._warp_state, kNotWarping);
    EXPECT_TRUE(w.w(s)._transition_remaining.empty());
    // No transition, no slide: nothing.
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    ASSERT_EQ(dewarp_drive_step(w.m, w.store, sub, kDt).refusal,
              WarpRefusal::None);
    EXPECT_EQ(w.pos(s), (std::array<double, 3>{-50.0, 20.0, 5.0}));
}

TEST(WarpInStep, NotAWarpEngineIsPassedOver) {
    World w;
    const int64_t s = w.ship();
    w.slide(s);
    w.m.set_i(w.sub(s), Field::warp_in_kind, kNotWarpEngine);
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    EXPECT_EQ(w.w(s)._dewarp_drive[kElapsed], 0.0);
}

TEST(WarpInStep, Refusals) {
    {
        World w;
        EXPECT_EQ(w.step(-1).refusal, WarpRefusal::NoRow);
    }
    {   // the ship's lookup, the warp engine, the parent: not stock
        World w;
        const int64_t s = w.ship();
        w.slide(s);
        w.m.set_i(s, Field::warp_lookup_stock, 0);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::NotStock);
        EXPECT_EQ(w.step(s).not_stock, s);
        w.m.set_i(s, Field::warp_lookup_stock, 1);
        w.m.set_i(w.sub(s), Field::warp_in_kind, kOtherWarpEngine);
        EXPECT_EQ(w.step(s).not_stock, w.sub(s));
        w.m.set_i(w.sub(s), Field::warp_in_kind, kStockWarpEngine);
        w.m.set_i(s, Field::warp_hold_stock, 0);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::NotStock);
        EXPECT_EQ(w.w(s)._dewarp_drive[kElapsed], 0.0);
        EXPECT_EQ(w.w(s)._transition_remaining, std::vector<double>{2.0});
    }
    {   // unnamed refs
        World w;
        const int64_t s = w.ship();
        w.slide(s);
        w.m.set_ref(w.sub(s), Field::_parent_ship, kRefUnrepresentable);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::DroppedRef);
        w.m.set_ref(w.sub(s), Field::_parent_ship, s);
        w.m.set_ref(s, Field::_containing_set, kRefUnrepresentable);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::DroppedRef);
        w.m.set_ref(s, Field::_containing_set, w.set);
        w.m.set_ref(s, Field::_warp_engine_subsystem, kRefUnrepresentable);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::DroppedRef);
        EXPECT_EQ(w.pos(s), (std::array<double, 3>{-50.0, 20.0, 5.0}));
    }
    {   // a parent whose own slot is unreadable refuses only when it ends
        World w;
        const int64_t s = w.ship();
        w.slide(s);
        const int64_t other = w.ship();
        w.m.set_ref(w.sub(s), Field::_parent_ship, other);
        w.m.set_ref(other, Field::_warp_engine_subsystem, kRefUnrepresentable);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::None);  // slides on
        w.m.set_i(other, Field::_dead, 1);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::DroppedRef);
        EXPECT_EQ(w.w(s)._dewarp_drive.size(), kDriveLen);
    }
    {   // a parent with no transform
        World w;
        const int64_t s = w.ship();
        w.slide(s);
        const int64_t other = w.m.register_row(Kind::Object);
        w.m.set_i(other, Field::warp_hold_stock, 1);
        w.m.set_f(other, Field::_life_time, 1.0e30);
        w.m.set_ref(other, Field::_containing_set, w.set);
        w.m.set_ref(w.sub(s), Field::_parent_ship, other);
        EXPECT_EQ(w.step(s).refusal, WarpRefusal::BadTransform);
    }
    {   // the sub halves: no row, not stock
        World w;
        EXPECT_EQ(transition_step(w.m, -1, kDt).refusal, WarpRefusal::NoRow);
        const int64_t s = w.ship();
        w.m.set_i(w.sub(s), Field::warp_in_kind, kNotWarpEngine);
        EXPECT_EQ(transition_step(w.m, w.sub(s), kDt).refusal,
                  WarpRefusal::NotStock);
    }
}

TEST(WarpInStep, ArrivingReadsTheParentsOwnWarpEngine) {
    World w;
    const int64_t s = w.ship();
    w.slide(s);
    const int64_t other = w.ship();
    w.slide(other);
    // `s`'s engine ends a slide held by `other`, whose own engine slides on.
    w.m.set_ref(w.sub(s), Field::_parent_ship, other);
    w.m.set_i(other, Field::_dead, 1);
    ASSERT_EQ(w.step(s).refusal, WarpRefusal::None);
    EXPECT_EQ(w.m.object(other)->arriving, 1);
}

}  // namespace
