#include <gtest/gtest.h>

#include <cmath>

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
    EXPECT_LE(b.angle_rad(), kBoomMaxDeg * M_PI / 180.0);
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
