#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <optional>
#include <random>

#include "dauntless/camera/cinematic_tuning.h"
#include "dauntless/camera/shot.h"
#include "fill_helpers.h"
#include "scene_fixtures.h"

using namespace dauntless::camera;
using namespace dauntless::camera::fixtures;

namespace {

constexpr double kDt = 1.0 / 60.0;
constexpr int64_t kTorpId = 900;
constexpr int64_t kVictimId = 2;

// Combat scene plus one player torpedo (id kTorpId) flying +Y at 8 GU/s.
SceneView torp_scene(Vec3 torp_pos) {
    SceneView s = combat_scene(200.0);
    TorpView t;
    t.id = kTorpId;
    t.pos = torp_pos;
    t.vel = {0, 8, 0};
    t.target_id = 2;
    s.player_torps.push_back(t);
    return s;
}

// A scene whose ship 2 (radius `r`) is dying, 120 GU ahead.
SceneView kill_scene(double r) {
    SceneView s = cruise_scene();
    s.others.push_back(ship(kVictimId, {0, 120, 0}, {0, -1, 0}, r));
    s.others[0].dying = true;
    return s;
}

}  // namespace

TEST(EventShots, TorpedoRidesAndHolds) {
    SceneView s = torp_scene({0, 10, 0});
    std::mt19937 rng(1234);
    ASSERT_TRUE(shot_valid(ShotKind::Torpedo, s));
    auto shot = make_shot(ShotKind::Torpedo, s, rng, kTorpId);
    ASSERT_NE(shot, nullptr);
    EXPECT_TRUE(shot->exempt_from_watchdog());

    // In flight for 2 s: the eye trails the torpedo, close behind it.
    std::optional<CameraPose> pose;
    for (int i = 0; i < 120; ++i) {
        pose = shot->frame(s, kDt);
        ASSERT_TRUE(pose.has_value()) << "frame " << i;
        EXPECT_STREQ(pose->shot, "torpedo");
        EXPECT_EQ(pose->subject, std::optional<int64_t>(kTorpId));
        const Vec3 to_eye = pose->eye - s.player_torps[0].pos;
        EXPECT_LT(dot(to_eye, unit(s.player_torps[0].vel)), 0.0) << "behind, frame " << i;
        EXPECT_LT(length(to_eye), 10.0) << "frame " << i;
        s.player_torps[0].pos = s.player_torps[0].pos + s.player_torps[0].vel * kDt;
    }
    const Vec3 last_eye = pose->eye;

    // It hits: gone from the scene. The shot holds, then ends.
    s.player_torps.clear();
    int held = 0;
    while (true) {
        pose = shot->frame(s, kDt);
        if (!pose) break;
        ++held;
        EXPECT_LT(length(pose->eye - last_eye), 1e-9) << "hold keeps the last eye";
        ASSERT_LT(held, 1000);
    }
    EXPECT_NEAR(held * kDt, kTorpHoldS, 2.0 * kDt);
}

TEST(EventShots, TorpedoGoneAtStartEnds) {
    SceneView s = torp_scene({0, 10, 0});
    s.player_torps.clear();
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Torpedo, s, rng, kTorpId);
    ASSERT_NE(shot, nullptr);
    EXPECT_FALSE(shot->frame(s, kDt).has_value());
}

TEST(EventShots, KillDollyZoom) {
    const double vr = 4.0;
    SceneView s = kill_scene(vr);
    std::mt19937 rng(1234);
    ASSERT_TRUE(shot_valid(ShotKind::Kill, s));
    auto shot = make_shot(ShotKind::Kill, s, rng, kVictimId);
    ASSERT_NE(shot, nullptr);
    EXPECT_TRUE(shot->exempt_from_watchdog());

    const Vec3 vpos = s.others[0].pos;
    const Sphere victim{vpos, vr};
    std::optional<CameraPose> first, last;
    double fill0 = 0, lo = 1e9, hi = -1e9;
    for (int i = 0; i < 400; ++i) {
        auto p = shot->frame(s, kDt);
        if (!p) break;
        EXPECT_STREQ(p->shot, "kill");
        EXPECT_EQ(p->subject, std::optional<int64_t>(kVictimId));
        if (!first) {
            first = p;
            fill0 = fill_of(*p, {victim});
        }
        const double f = fill_of(*p, {victim});
        lo = std::min(lo, f);
        hi = std::max(hi, f);
        last = p;
    }
    ASSERT_TRUE(first && last);
    EXPECT_NEAR(length(first->eye - vpos), kKillDist0Vr * vr, 1e-6);
    EXPECT_NEAR(first->fov_y, deg2rad(kKillFov0Deg), 1e-9);
    EXPECT_NEAR(length(last->eye - vpos), kKillDist1Vr * vr, 1e-6);
    // The vertigo: the subject keeps its on-screen size while the lens widens.
    EXPECT_GE(lo, fill0 * 0.9);
    EXPECT_LE(hi, fill0 * 1.1);
    EXPECT_GT(last->fov_y, first->fov_y);
}

TEST(EventShots, KillTimeScaleRamp) {
    SceneView s = kill_scene(4.0);
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Kill, s, rng, kVictimId);
    ASSERT_NE(shot, nullptr);
    EXPECT_NEAR(shot->time_scale(), 1.0, 1e-9);
    double mn = 2.0, v = 1.0;
    bool dipped = false;
    for (int i = 0; i < 1000; ++i) {
        auto p = shot->frame(s, kDt);
        if (!p) break;
        v = shot->time_scale();
        mn = std::min(mn, v);
        if (v < 0.5) dipped = true;
    }
    EXPECT_TRUE(dipped);
    EXPECT_NEAR(mn, kSlowmoScale, 1e-6);
    EXPECT_NEAR(v, 1.0, 1e-6);
}

TEST(EventShots, KillNoSlowmoWhenScripted) {
    SceneView s = kill_scene(4.0);
    s.interactive = false;
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Kill, s, rng, kVictimId);
    ASSERT_NE(shot, nullptr);
    int frames = 0;
    while (shot->frame(s, kDt)) {
        EXPECT_DOUBLE_EQ(shot->time_scale(), 1.0) << "frame " << frames;
        ASSERT_LT(++frames, 1000);
    }
    EXPECT_GT(frames, 100);
}

TEST(EventShots, KillSurvivesVictimVanishing) {
    SceneView s = kill_scene(4.0);
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Kill, s, rng, kVictimId);
    ASSERT_TRUE(shot->frame(s, kDt).has_value());
    const Vec3 vpos = s.others[0].pos;
    s.others.clear();  // the wreck is removed mid-shot: keep the last position
    auto p = shot->frame(s, kDt);
    ASSERT_TRUE(p.has_value());
    EXPECT_LT(length(p->look - vpos), 1e-9);
}

// kTorpLengthS is our safety cap (the spike has none); it must never cut the
// impact hold short. Ride until just before the cap, then the torpedo hits.
TEST(EventShots, TorpedoHoldOutlivesCap) {
    SceneView s = torp_scene({0, 10, 0});
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Torpedo, s, rng, kTorpId);
    ASSERT_NE(shot, nullptr);
    const double dt = 0.1;
    double t = 0.0;
    while (t < kTorpLengthS - 0.5) {
        ASSERT_TRUE(shot->frame(s, dt).has_value()) << "t " << t;
        t += dt;
    }
    s.player_torps.clear();
    int held = 0;
    while (shot->frame(s, dt)) ASSERT_LT(++held, 1000);
    EXPECT_NEAR(held * dt, kTorpHoldS, 2.0 * dt);
}

// A tiny victim is framed from the radius floor, not its own radius.
TEST(EventShots, KillRadiusFloor) {
    SceneView s = kill_scene(0.2);
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Kill, s, rng, kVictimId);
    ASSERT_NE(shot, nullptr);
    auto p = shot->frame(s, kDt);
    ASSERT_TRUE(p.has_value());
    EXPECT_NEAR(length(p->eye - s.others[0].pos), kKillDist0Vr * kKillMinRadius, 1e-9);
}

// The slow-motion ramp: on the floor by 1.0 s, back to full speed by 3.9 s.
TEST(EventShots, KillRampTiming) {
    SceneView s = kill_scene(4.0);
    std::mt19937 rng(1234);
    auto shot = make_shot(ShotKind::Kill, s, rng, kVictimId);
    ASSERT_NE(shot, nullptr);
    const double dt = 0.1;
    for (int i = 0; i < 10; ++i) ASSERT_TRUE(shot->frame(s, dt).has_value());
    EXPECT_DOUBLE_EQ(shot->time_scale(), kSlowmoScale);  // t = 1.0 s
    for (int i = 0; i < 29; ++i) ASSERT_TRUE(shot->frame(s, dt).has_value());
    EXPECT_DOUBLE_EQ(shot->time_scale(), 1.0);  // t = 3.9 s
}
