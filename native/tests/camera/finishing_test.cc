#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <numbers>

#include "dauntless/camera/cinematic_tuning.h"
#include "dauntless/camera/finishing.h"
#include "dauntless/camera/spring_body.h"
#include "scene_fixtures.h"

using namespace dauntless::camera;
using namespace dauntless::camera::fixtures;

TEST(ClearHulls, PushesOut) {
    SceneView s;
    s.others.push_back(ship(2, {0, 0, 0}, {0, 1, 0}, 10.0));
    Vec3 eye{3, 0, 0};
    clear_hulls(eye, s);
    EXPECT_NEAR(length(eye), kHullClearance * 10.0, 1e-9);
    Vec3 far{50, 0, 0};
    clear_hulls(far, s);
    EXPECT_DOUBLE_EQ(far.x, 50.0);
    EXPECT_DOUBLE_EQ(far.y, 0.0);
}

TEST(ClearHulls, EveryHull) {
    SceneView s;
    s.others.push_back(ship(2, {0, 0, 0}, {0, 1, 0}, 10.0));
    s.others.push_back(ship(3, {8, 0, 0}, {0, 1, 0}, 10.0));
    Vec3 eye{4, 1, 0};
    clear_hulls(eye, s);
    for (const ShipView& o : s.others)
        EXPECT_GE(length(eye - o.pos), kHullClearance * o.radius - 1e-9);
}

TEST(Boom, WithinReach) {
    BlastBoom b;
    b.kick({5.0, 0, 0}, 1.0, {0, 0, 0});
    EXPECT_GT(b.angle_rad(), 0.0);
    EXPECT_LE(b.angle_rad(), kBoomMaxDeg * std::numbers::pi / 180.0);
}

TEST(Boom, BeyondReach) {
    BlastBoom b;
    b.kick({11.0, 0, 0}, 1.0, {0, 0, 0});
    EXPECT_EQ(b.angle_rad(), 0.0);
}

TEST(Boom, Decays) {
    BlastBoom b;
    b.kick({0, 0, 0}, 1.0, {0, 0, 0});
    const double a0 = b.angle_rad();
    const int n = 450;
    for (int i = 0; i < n; ++i) b.step(kBoomTauS / n);
    EXPECT_NEAR(b.angle_rad() / a0, std::exp(-1.0), 0.02 * std::exp(-1.0));
}

TEST(Boom, NoBlastNoShake) {
    BlastBoom b;
    for (int i = 0; i < 1000; ++i) b.step(0.01);
    EXPECT_EQ(b.angle_rad(), 0.0);
}

TEST(Spring, Converges) {
    SpringBody sb;
    sb.reset({0, 0, 0});
    const double vmax = 40.0;
    Vec3 p;
    for (int i = 0; i < 1200; ++i) {  // 12 s: zeta 0.6 at omega 0.9 rings, 5 s leaves ~8%
        p = sb.step({100, 0, 0}, 0.01, 0.9, 0.6, vmax);
        EXPECT_LE(length(sb.vel()), vmax + 1e-9);
    }
    EXPECT_NEAR(p.x, 100.0, 1.0);
}

TEST(Roll, KeepsOrthonormal) {
    CameraPose p;
    p.eye = {0, 0, 0};
    p.look = {0, 10, 3};
    p.up = {0, 0, 1};
    p.roll = 0.7;
    apply_roll(p);
    const Vec3 k = unit(p.look - p.eye);
    EXPECT_NEAR(length(p.up), 1.0, 1e-9);
    EXPECT_NEAR(dot(p.up, k), 0.0, 1e-9);
}

TEST(Spring, SpeedCapBinds) {
    SpringBody sb;
    sb.reset({0, 0, 0});
    const double vmax = 2.0;
    double peak = 0.0;
    for (int i = 0; i < 600; ++i) {
        sb.step({100, 0, 0}, 0.01, 0.9, 0.6, vmax);
        const double sp = length(sb.vel());
        EXPECT_LE(sp, vmax + 1e-9);
        peak = std::max(peak, sp);
    }
    EXPECT_NEAR(peak, vmax, 1e-9);
}

TEST(Roll, AngleAndSign) {
    CameraPose p;
    p.eye = {0, 0, 0};
    p.look = {0, 10, 0};
    p.up = {0, 0, 1};
    p.roll = 0.5;
    apply_roll(p);
    EXPECT_NEAR(dot(p.up, Vec3{0, 0, 1}), std::cos(0.5), 1e-9);
    // spike _rotate: up' = up*c + cross(k, up)*s; k=+Y, up=+Z gives +X
    EXPECT_NEAR(p.up.x, std::sin(0.5), 1e-9);
}

TEST(Boom, ScaleIsLinear) {
    BlastBoom full, part;
    full.kick({5.0, 0, 0}, 1.0, {0, 0, 0});
    part.kick({5.0, 0, 0}, 1.0, {0, 0, 0}, 0.6);
    EXPECT_NEAR(part.angle_rad(), 0.6 * full.angle_rad(), 1e-12);
}

TEST(Boom, FalloffIsSquaredLinear) {
    BlastBoom b;
    b.kick({5.0, 0, 0}, 1.0, {0, 0, 0});  // k = 0.5 -> 0.25
    EXPECT_NEAR(b.angle_rad(), 0.25 * kBoomMaxDeg * std::numbers::pi / 180.0, 1e-12);
}

TEST(Boom, WeakerKickNeverReduces) {
    BlastBoom b;
    b.kick({0, 0, 0}, 1.0, {0, 0, 0});
    const double a = b.angle_rad();
    b.kick({8.0, 0, 0}, 1.0, {0, 0, 0});
    EXPECT_EQ(b.angle_rad(), a);
}

// Only live hulls push the lens (spike _clear_hulls reads ctx.others, alive only).
TEST(ClearHulls, SkipsDyingAndDead) {
    SceneView s;
    s.others.push_back(ship(2, {0, 0, 0}, {0, 1, 0}, 10.0));
    s.others[0].dying = true;
    Vec3 eye{3, 0, 0};
    clear_hulls(eye, s);
    EXPECT_DOUBLE_EQ(eye.x, 3.0);
    s.others[0].dying = false;
    s.others[0].dead = true;
    clear_hulls(eye, s);
    EXPECT_DOUBLE_EQ(eye.x, 3.0);
}

// A hull with no radius still keeps the lens kMinShipRadiusGu out (spike floor).
TEST(ClearHulls, RadiusFloor) {
    SceneView s;
    s.others.push_back(ship(2, {0, 0, 0}, {0, 1, 0}, 0.0));
    Vec3 eye{0.1, 0, 0};
    clear_hulls(eye, s);
    EXPECT_NEAR(length(eye), kHullClearance * kMinShipRadiusGu, 1e-12);
}
