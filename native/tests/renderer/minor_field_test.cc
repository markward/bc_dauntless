// native/tests/renderer/minor_field_test.cc
#include <gtest/gtest.h>
#include <glm/glm.hpp>
#include <renderer/minor_field.h>
#include <renderer/speck.h>

#include <cmath>

#include <glm/gtc/matrix_transform.hpp>

using namespace renderer::minors;
namespace minors = renderer::minors;

namespace {
CloudDesc halo(std::uint32_t seed = 7) {
    CloudDesc d;
    d.id = 1; d.anchor = Anchor::Point; d.seed = seed;
    d.shell_inner = 1.1f * 4.0f; d.shell_outer = 3.0f * 4.0f; d.falloff = 1.0f;
    d.count = 200; d.r_min = 0.03f; d.r_max = 0.6f; d.size_exponent = 2.5f;
    return d;
}
}  // namespace

TEST(MinorGenerate, DeterministicPerSeed) {
    auto a = generate(halo(7)), b = generate(halo(7)), c = generate(halo(8));
    ASSERT_EQ(a.size(), 200u);
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i].offset, b[i].offset);
        EXPECT_EQ(a[i].radius, b[i].radius);
        EXPECT_EQ(a[i].mesh_u, b[i].mesh_u);
    }
    EXPECT_NE(a[0].offset, c[0].offset);
}

TEST(MinorGenerate, InsideShellAndRadiusRange) {
    const auto d = halo();
    for (const auto& m : generate(d)) {
        const float r = glm::length(m.offset);
        EXPECT_GE(r, d.shell_inner - 1e-4f);
        EXPECT_LE(r, d.shell_outer + 1e-4f);
        EXPECT_GE(m.radius, d.r_min - 1e-6f);
        EXPECT_LE(m.radius, d.r_max + 1e-6f);
        EXPECT_NEAR(glm::length(m.tumble_axis), 1.0f, 1e-4f);
        EXPECT_GE(m.orbit_u, 0.5f); EXPECT_LE(m.orbit_u, 1.0f);
    }
}

TEST(MinorGenerate, FalloffPullsMinorsInward) {
    auto d0 = halo(); d0.falloff = 0.0f; d0.count = 4000;
    auto d1 = halo(); d1.falloff = 2.0f; d1.count = 4000;
    double m0 = 0, m1 = 0;
    for (const auto& m : generate(d0)) m0 += glm::length(m.offset);
    for (const auto& m : generate(d1)) m1 += glm::length(m.offset);
    EXPECT_LT(m1 / 4000.0, m0 / 4000.0 - 0.3);
}

TEST(MinorGenerate, PowerLawFavoursSmallRadii) {
    auto d = halo(); d.count = 4000;
    int small = 0;
    const float mid = 0.5f * (d.r_min + d.r_max);
    for (const auto& m : generate(d)) small += m.radius < mid ? 1 : 0;
    EXPECT_GT(small, 3000);    // well over half below the midpoint
}

TEST(MinorGenerate, UniformSphereWhenInnerZeroAndNoFalloff) {
    CloudDesc d; d.seed = 3; d.shell_inner = 0; d.shell_outer = 100;
    d.count = 8000; d.r_min = 0.05f; d.r_max = 0.7f;
    int inner_half = 0;        // r < R/2 holds 1/8 of a uniform sphere
    for (const auto& m : generate(d)) inner_half += glm::length(m.offset) < 50 ? 1 : 0;
    EXPECT_NEAR(inner_half / 8000.0, 0.125, 0.02);
}

TEST(MinorGenerate, DebrisAppendedVerbatim) {
    CloudDesc d; d.anchor = Anchor::Free; d.count = 10;
    d.debris = {{{1, 0, 0}, {0.8f, 0, 0}, 0.4f, 11}, {{0, 1, 0}, {0, 0.8f, 0}, 0.2f, 12}};
    auto g = generate(d);
    ASSERT_EQ(g.size(), 12u);
    EXPECT_TRUE(g[10].debris);
    EXPECT_EQ(g[10].offset, glm::vec3(1, 0, 0));
    EXPECT_EQ(g[10].v0, glm::vec3(0.8f, 0, 0));
    EXPECT_FLOAT_EQ(g[11].radius, 0.2f);
}

TEST(MinorGenerate, ZeroCountIsEmpty) {
    CloudDesc d; d.count = 0;
    EXPECT_TRUE(generate(d).empty());
}

namespace {
StepInput looking_down_minus_z(double t = 0.0) {
    StepInput in;
    in.game_time = t;
    in.view = glm::lookAt(glm::vec3(0, 0, 0), glm::vec3(0, 0, -1), glm::vec3(0, 1, 0));
    in.proj = glm::perspective(glm::radians(60.0f), 16.0f / 9.0f, 0.1f, 1e6f);
    in.viewport_h = 1080.0f;
    return in;
}
MinorField field_with_fragments() {
    MinorField f;
    f.set_fragments(0, {Fragment{1, 2, 57.142857f}, Fragment{3, 4, 57.142857f}});
    return f;
}
CloudDesc point_cloud(glm::dvec3 at, int count = 50) {
    CloudDesc d; d.id = 9; d.anchor = Anchor::Point; d.point = at;
    d.shell_inner = 0; d.shell_outer = 2; d.count = count;
    d.r_min = 0.3f; d.r_max = 0.3f; d.seed = 1;
    return d;
}
}  // namespace

TEST(MinorStep, PointCloudInViewIsDrawnAndBinned) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, -20}), 0.0);
    f.step(looking_down_minus_z());
    const auto s = f.stats();
    EXPECT_EQ(s.clouds, 1); EXPECT_EQ(s.minors, 50); EXPECT_EQ(s.drawn, 50);
    EXPECT_GE(s.bins, 1); EXPECT_LE(s.bins, 4);     // 2 slots x 2 lods
}

TEST(MinorStep, BehindCameraIsCulled) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, +20}), 0.0);
    f.step(looking_down_minus_z());
    EXPECT_EQ(f.stats().drawn, 0);
}

TEST(MinorStep, SubPixelIsCulledAndLodSwitchesWithDistance) {
    // pixel_r = r * proj[1][1] * 0.5 * viewport_h / depth, proj[1][1] = 1/tan(30deg) = 1.732
    // 0.3 GU at 5 GU    -> ~56 px  (lod0)
    // 0.3 GU at 100 GU  -> ~2.8 px (lod1)
    // 0.3 GU at 50k GU  -> ~0.006 px (culled)
    auto f = field_with_fragments();
    auto near = point_cloud({0, 0, -5}); near.id = 1;
    auto far = point_cloud({0, 0, -100}); far.id = 2;
    auto gone = point_cloud({0, 0, -50000}); gone.id = 3;
    f.add_cloud(near, 0); f.add_cloud(far, 0); f.add_cloud(gone, 0);
    f.step(looking_down_minus_z());
    int lod0 = 0, lod1 = 0;
    for (const auto& b : f.bins()) (b.lod == 0 ? lod0 : lod1) += int(b.items.size());
    EXPECT_EQ(lod0, 50);
    EXPECT_EQ(lod1, 50);
    EXPECT_EQ(f.stats().drawn, 100);
}

TEST(MinorStep, RenderOriginIsSubtractedForPointAnchors) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({1000, 0, -20}), 0.0);
    auto in = looking_down_minus_z();
    in.render_origin = glm::dvec3(1000, 0, 0);
    f.step(in);
    EXPECT_EQ(f.stats().drawn, 50);
}

TEST(MinorStep, InstanceAnchorFollowsLookupByTranslationOnly) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, 0}); d.anchor = Anchor::Instance; d.instance_key = 42;
    f.add_cloud(d, 0.0);
    glm::vec3 where(0, 0, -20);
    auto in = looking_down_minus_z();
    in.anchor_of = [&](std::uint64_t k, glm::vec3& out) { if (k != 42) return false; out = where; return true; };
    f.step(in);
    glm::vec3 p0; ASSERT_TRUE(f.minor_position(9, 0, p0));
    where = glm::vec3(5, 0, -20);
    f.step(in);
    glm::vec3 p1; ASSERT_TRUE(f.minor_position(9, 0, p1));
    EXPECT_NEAR(p1.x - p0.x, 5.0f, 1e-4f);
}

TEST(MinorStep, MissingInstanceAnchorDrawsNothing) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, -20}); d.anchor = Anchor::Instance; d.instance_key = 1;
    f.add_cloud(d, 0.0);
    auto in = looking_down_minus_z();
    in.anchor_of = [](std::uint64_t, glm::vec3&) { return false; };
    f.step(in);
    EXPECT_EQ(f.stats().drawn, 0);
}

TEST(MinorStep, FreeCloudMovesAnalytically) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, -20}); d.anchor = Anchor::Free;
    d.velocity = glm::vec3(1, 0, 0); d.t0 = 10.0;
    f.add_cloud(d, 10.0);
    f.step(looking_down_minus_z(10.0));
    glm::vec3 a; f.minor_position(9, 0, a);
    f.step(looking_down_minus_z(13.0));
    glm::vec3 b; f.minor_position(9, 0, b);
    EXPECT_NEAR(b.x - a.x, 3.0f, 1e-3f);
}

TEST(MinorStep, DebrisDecaysToAFiniteSpread) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, -20}, 0); d.anchor = Anchor::Free; d.t0 = 0.0;
    d.debris = {{{0, 0, 0}, {1, 0, 0}, 0.3f, 5}};
    f.add_cloud(d, 0.0);
    const float tau = 6.0f / std::log(2.0f);
    f.step(looking_down_minus_z(1000.0));
    glm::vec3 p; f.minor_position(9, 0, p);
    EXPECT_NEAR(p.x, tau, 1e-2f);                  // v0·τ at t → ∞
    // Matches a fine step-by-step integration of v = v0·0.5^(t/h):
    double x = 0, v = 1, dt = 1e-3;
    for (int i = 0; i < 6000; ++i) { x += v * dt; v *= std::pow(0.5, dt / 6.0); }
    f.step(looking_down_minus_z(6.0));
    f.minor_position(9, 0, p);
    EXPECT_NEAR(p.x, float(x), 2e-3f);
}

TEST(MinorStep, OrbitKeepsDistanceFromAnchor) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, -20}); d.orbit_rate = 0.5f;
    f.add_cloud(d, 0.0);
    f.step(looking_down_minus_z(0.0));
    glm::vec3 a; f.minor_position(9, 3, a);
    f.step(looking_down_minus_z(7.0));
    glm::vec3 b; f.minor_position(9, 3, b);
    const glm::vec3 c(0, 0, -20);
    EXPECT_NEAR(glm::length(a - c), glm::length(b - c), 1e-3f);
    EXPECT_GT(glm::length(a - b), 1e-3f);
}

TEST(MinorStep, FadeInScalesFromZero) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, -20}); d.fade_in = true;
    f.add_cloud(d, 5.0);
    f.step(looking_down_minus_z(5.0));
    EXPECT_EQ(f.stats().drawn, 0);                 // scale 0 at birth
    f.step(looking_down_minus_z(5.0 + 1.5));
    EXPECT_EQ(f.stats().drawn, 50);
}

TEST(MinorStep, FadeOutReachesZero) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, -20}), 0.0);
    f.fade_out(9, 2.0f, 1.0);
    f.step(looking_down_minus_z(3.5));
    EXPECT_EQ(f.stats().drawn, 0);
}

TEST(MinorStep, DetachKeepsMinorsAndTurnsFree) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, 0}); d.anchor = Anchor::Instance; d.instance_key = 7;
    f.add_cloud(d, 0.0);
    auto in = looking_down_minus_z(0.0);
    in.anchor_of = [](std::uint64_t, glm::vec3& o) { o = {0, 0, -20}; return true; };
    f.step(in);
    glm::vec3 before; f.minor_position(9, 0, before);
    f.detach(9, glm::dvec3(0, 0, -20), glm::vec3(0), 0.0, {{{0, 0, 0}, {0, 0, 0}, 0.2f, 1}});
    in.anchor_of = nullptr;                        // rock gone
    f.step(in);
    glm::vec3 after; ASSERT_TRUE(f.minor_position(9, 0, after));
    EXPECT_NEAR(glm::length(after - before), 0.0f, 1e-4f);
    EXPECT_EQ(f.stats().minors, 51);
}

TEST(MinorStep, NoFragmentsDrawsNothing) {
    MinorField f;
    f.add_cloud(point_cloud({0, 0, -20}), 0.0);
    f.step(looking_down_minus_z());
    EXPECT_EQ(f.stats().drawn, 0);
}

TEST(MinorStep, InstanceScaleDrawsAtMinorRadius) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, -20}, 1), 0.0);
    f.step(looking_down_minus_z());
    ASSERT_FALSE(f.bins().empty());
    const auto& g = f.bins()[0].items[0];
    const float s = glm::length(glm::vec3(g.row0.x, g.row1.x, g.row2.x));
    EXPECT_NEAR(s * 57.142857f, 0.3f, 1e-4f);   // model units straight to GU
}

TEST(MinorStep, ZeroSecondFadeOutIsInstantNotNaN) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, -20}), 0.0);
    f.fade_out(9, 0.0f, 1.0);
    f.step(looking_down_minus_z(1.0));             // t == fade_out_start: 0/0
    EXPECT_EQ(f.stats().drawn, 0);
}

TEST(MinorStep, ZeroSecondFadeInIsInstantNotNaN) {
    auto f = field_with_fragments();
    Dials dl; dl.cloud_fade_in_seconds = 0.0f; f.set_dials(dl);
    CloudDesc d = point_cloud({0, 0, -20}); d.fade_in = true;
    f.add_cloud(d, 5.0);
    f.step(looking_down_minus_z(5.0));             // t == born: 0/0
    EXPECT_EQ(f.stats().drawn, 50);
    for (const auto& b : f.bins())
        for (const auto& g : b.items) ASSERT_TRUE(std::isfinite(g.row0.x));
}

TEST(MinorStep, DetachIsContinuousForOrbitingMinors) {
    auto f = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, 0}); d.anchor = Anchor::Instance; d.instance_key = 7;
    d.orbit_rate = 0.5f;
    f.add_cloud(d, 0.0);
    auto in = looking_down_minus_z(3.0);
    in.anchor_of = [](std::uint64_t, glm::vec3& o) { o = {0, 0, -20}; return true; };
    f.step(in);
    std::vector<glm::vec3> before(50);
    for (std::size_t i = 0; i < 50; ++i) ASSERT_TRUE(f.minor_position(9, i, before[i]));
    f.detach(9, glm::dvec3(0, 0, -20), glm::vec3(0), 3.0, {});
    in.anchor_of = nullptr;
    f.step(in);
    for (std::size_t i = 0; i < 50; ++i) {
        glm::vec3 after; ASSERT_TRUE(f.minor_position(9, i, after));
        EXPECT_NEAR(glm::length(after - before[i]), 0.0f, 1e-4f) << i;
    }
}

TEST(MinorStep, OutsideSidePlaneIsCulled) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({+100, 0, -5}), 0.0);
    f.step(looking_down_minus_z());
    EXPECT_EQ(f.stats().drawn, 0);
}

namespace {
PlayerBox box_at(glm::vec3 p, glm::vec3 half_mu = {50, 100, 30}) {
    PlayerBox b;
    b.world = glm::translate(glm::mat4(1.0f), p) * glm::scale(glm::mat4(1.0f), glm::vec3(0.01f));
    b.half_mu = half_mu;                    // 0.5 x 1.0 x 0.3 GU at scale 0.01
    return b;
}
CloudDesc single_minor_at(glm::dvec3 at, float r = 0.2f) {
    CloudDesc d; d.id = 5; d.anchor = Anchor::Point; d.point = at;
    d.shell_inner = 0; d.shell_outer = 0; d.count = 1; d.r_min = d.r_max = r; d.seed = 2;
    return d;
}
}  // namespace

TEST(MinorContact, SweptBoxHitsAMinorAPointTestWouldMiss) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, -100, -20});
    f.step(in);
    in.game_time = 1.0 / 60.0;                 // 10,000 GU/s: 166 GU per frame
    in.player = box_at({0, +66, -20});
    f.step(in);
    const auto c = f.drain_contacts();
    ASSERT_EQ(c.size(), 1u);
    EXPECT_NEAR(c[0].rel_speed, 166.0f * 60.0f, 50.0f);
}

TEST(MinorContact, DashSpeedSweepHitsAt100kGups) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    // Off-grid on purpose: 32 evenly spaced samples of this path land 21.7 GU
    // from the minor at best, so only an exact sweep can hit it.
    in.player = box_at({0, -811.3f, -20});
    f.step(in);
    in.game_time = 1.0 / 60.0;                 // ~100,000 GU/s: 1,666 GU per frame
    in.player = box_at({0, +854.7f, -20});     // still below teleport_gu (20,000)
    f.step(in);
    EXPECT_EQ(f.drain_contacts().size(), 1u);
}

TEST(MinorContact, ShoveIsOutwardAndOffsetPersists) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0.6, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({-2, 0, -20});
    f.step(in);
    in.game_time = 0.1;
    in.player = box_at({0.3, 0, -20});         // moving +x into the minor
    f.step(in);
    ASSERT_EQ(f.drain_contacts().size(), 1u);
    glm::vec3 p1; f.minor_position(5, 0, p1);
    EXPECT_GT(p1.x, 0.6f);
    in.player = box_at({0.3, 0, -20});
    for (int i = 0; i < 600; ++i) { in.game_time += 0.1; f.step(in); }   // 60 s
    glm::vec3 p2; f.minor_position(5, 0, p2);
    EXPECT_GT(p2.x, p1.x);                      // drifted further out
    glm::vec3 p3; in.game_time += 60.0; f.step(in); f.minor_position(5, 0, p3);
    EXPECT_NEAR(p3.x, p2.x, 0.05f);             // velocity has decayed; offset stays
}

TEST(MinorContact, VelocityHalvesAtTheHalfLife) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0.6, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({-2, 0, -20}); f.step(in);
    in.game_time = 0.1; in.player = box_at({0.3, 0, -20}); f.step(in);
    in.player = box_at({-50, 0, -20});          // back off, then measure drift
    in.game_time = 0.2; f.step(in);
    glm::vec3 a; f.minor_position(5, 0, a);
    in.game_time = 0.3; f.step(in);
    glm::vec3 b; f.minor_position(5, 0, b);
    in.game_time = 4.2; f.step(in);
    glm::vec3 c; f.minor_position(5, 0, c);
    in.game_time = 4.3; f.step(in);
    glm::vec3 d; f.minor_position(5, 0, d);
    EXPECT_NEAR((d.x - c.x) / (b.x - a.x), 0.5f, 0.02f);
}

TEST(MinorContact, ShoveCapPerFrameHolds) {
    auto f = field_with_fragments();
    CloudDesc d; d.id = 1; d.anchor = Anchor::Point; d.point = {0, 0, -20};
    d.shell_inner = 0; d.shell_outer = 0.4f; d.count = 500; d.r_min = d.r_max = 0.05f;
    f.add_cloud(d, 0.0);
    auto dials = f.dials(); dials.contact_cooldown_s = 0.0f; f.set_dials(dials);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, -10, -20}); f.step(in);
    in.game_time = 0.1; in.player = box_at({0, 0, -20}); f.step(in);
    EXPECT_EQ(f.drain_contacts().size(), 64u);
}

TEST(MinorContact, CooldownLimitsRepeatContactsFromOneMinor) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, -2, -20}); f.step(in);
    int total = 0;
    for (int i = 1; i <= 30; ++i) {              // ploughing for 0.5 s at 60 Hz
        in.game_time = i / 60.0;
        in.player = box_at({0, -2.0f + i * 0.1f, -20});
        f.step(in);
        total += int(f.drain_contacts().size());
    }
    EXPECT_LE(total, 2);
}

TEST(MinorContact, TeleportJumpDoesNotSweep) {
    auto f = field_with_fragments();
    CloudDesc d; d.id = 1; d.anchor = Anchor::Point; d.point = {0, 0, -20};
    d.shell_inner = 0; d.shell_outer = 5; d.count = 300; d.r_min = d.r_max = 0.1f;
    f.add_cloud(d, 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, -30000, -20}); f.step(in);
    in.game_time = 1.0 / 60.0;
    in.player = box_at({0, +30000, -20}); f.step(in);   // 60,000 GU: a hand-off
    EXPECT_TRUE(f.drain_contacts().empty());
}

TEST(MinorContact, PausedFrameMakesNoContacts) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0, 0, -20}), 0.0);
    auto in = looking_down_minus_z(1.0);
    in.player = box_at({0, -5, -20}); f.step(in);
    in.player = box_at({0, 0, -20}); f.step(in);        // same game time: paused
    EXPECT_TRUE(f.drain_contacts().empty());
}

TEST(MinorContact, ReAddingACloudClearsItsShoves) {
    auto f = field_with_fragments();
    auto d = single_minor_at({0.6, 0, -20});
    f.add_cloud(d, 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({-2, 0, -20}); f.step(in);
    in.game_time = 0.1; in.player = box_at({0.3, 0, -20}); f.step(in);
    f.add_cloud(d, 0.1);
    in.player.reset(); f.step(in);
    glm::vec3 p; f.minor_position(5, 0, p);
    EXPECT_NEAR(p.x, 0.6f, 1e-4f);
}

TEST(MinorContact, ContactPointIsInViewSpace) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({5000, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.render_origin = glm::dvec3(5000, 0, 0);
    in.player = box_at({0, -3, -20}); f.step(in);
    in.game_time = 0.1; in.player = box_at({0, 0, -20}); f.step(in);
    auto c = f.drain_contacts();
    ASSERT_EQ(c.size(), 1u);
    EXPECT_NEAR(c[0].point_view.x, 5000.0, 1.0);
}

TEST(MinorContact, InsideRotatedBoxShovesOutwardNotByRoundingNoise) {
    // A rotated box: q = c + sum a_k clamp(d.a_k) does not round-trip to p in
    // float, so "inside" must be decided in box-local coordinates.
    const glm::vec3 centre{0, 0, -20};
    const glm::mat4 rot = glm::rotate(glm::mat4(1.0f), glm::radians(37.0f),
                                      glm::normalize(glm::vec3(1, 2, 3)));
    PlayerBox b;
    b.world = glm::translate(glm::mat4(1.0f), centre) * rot * glm::scale(glm::mat4(1.0f), glm::vec3(0.01f));
    b.half_mu = {50, 100, 30};                  // 0.5 x 1.0 x 0.3 GU (+0.1 margin)
    int checked = 0;
    for (float x : {-0.31f, -0.13f, 0.17f, 0.29f})
        for (float y : {-0.73f, -0.21f, 0.37f, 0.61f})
            for (float z : {-0.19f, 0.23f}) {
                const glm::vec3 p = centre + glm::vec3(rot * glm::vec4(x, y, z, 0.0f));
                auto f = field_with_fragments();
                f.add_cloud(single_minor_at(glm::dvec3(p), 0.05f), 0.0);
                auto in = looking_down_minus_z(0.0);
                in.player = b; f.step(in);
                in.game_time = 0.1; f.step(in);   // still overlapping: inside contact
                ASSERT_EQ(f.drain_contacts().size(), 1u);
                glm::vec3 after; ASSERT_TRUE(f.minor_position(5, 0, after));
                EXPECT_GT(glm::dot(after - p, p - centre), 0.0f) << x << " " << y << " " << z;
                ++checked;
            }
    EXPECT_EQ(checked, 32);
}

TEST(MinorContact, InsideMinorIsPushedOntoTheNearestFace) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0.3, 0, -20}), 0.0);   // r 0.2; box h = 0.6 x 1.1 x 0.4
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, 0, -20}); f.step(in);
    in.game_time = 0.1; f.step(in);                      // stationary overlap
    glm::vec3 p; ASSERT_TRUE(f.minor_position(5, 0, p));
    // x has the least penetration (0.6 - 0.3): exit through +x by depth + radius.
    EXPECT_NEAR(p.x, 0.6f + 0.2f, 1e-4f);
    EXPECT_NEAR(p.y, 0.0f, 1e-4f);
    EXPECT_NEAR(p.z, -20.0f, 1e-4f);
}

TEST(MinorContact, RenderOriginShiftIsNotTravel) {
    // The player holds still in VIEW space while the floating origin jumps
    // 1,000 GU, so its RENDER position moves -1,000 GU. A minor sitting on
    // that false render-space path must not be touched.
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({500, 0, -20}), 0.0);   // VIEW space
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, 0, -20}); f.step(in);        // origin 0: view == render
    in.game_time = 0.1;
    in.render_origin = glm::dvec3(1000, 0, 0);
    in.player = box_at({-1000, 0, -20}); f.step(in);    // same VIEW position
    EXPECT_TRUE(f.drain_contacts().empty());
    glm::vec3 p; ASSERT_TRUE(f.minor_position(5, 0, p));
    EXPECT_NEAR(p.x, -500.0f, 1e-3f);                    // un-shoved (render space)
    EXPECT_NEAR(p.y, 0.0f, 1e-4f);
}

// Task 8: a mission swap clears the field. A contact left pending across the
// clear would fire a puff for a rock in the old mission, and a fragment table
// left behind would bind the next session's recycled model handles.
TEST(MinorContact, ClearDropsPendingContactsAndFragments) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, -5, -20});
    f.step(in);
    in.game_time = 0.1;
    in.player = box_at({0, 0, -20});
    f.step(in);
    f.clear();
    EXPECT_TRUE(f.drain_contacts().empty());
    EXPECT_TRUE(f.fragments(0).empty());
}

// The precondition the test above relies on: the same two steps, uncleared,
// DO leave a contact pending.
TEST(MinorContact, TheClearTestsTouchDoesMakeAContact) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0, 0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, -5, -20});
    f.step(in);
    in.game_time = 0.1;
    in.player = box_at({0, 0, -20});
    f.step(in);
    EXPECT_EQ(f.drain_contacts().size(), 1u);
}

// Fix round 1: the host re-bins per drawn camera (the bridge viewscreen RTT
// sees through a different camera than the one frame() stepped with).
TEST(MinorStep, BuildBinsWithAnotherCameraBinsWhatStepCulled) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, +20}), 0.0);     // behind the step camera
    f.step(looking_down_minus_z());
    EXPECT_EQ(f.stats().drawn, 0);
    EXPECT_TRUE(f.bins().empty());

    const glm::mat4 view_plus_z =
        glm::lookAt(glm::vec3(0, 0, 0), glm::vec3(0, 0, 1), glm::vec3(0, 1, 0));
    const glm::mat4 proj = glm::perspective(glm::radians(60.0f), 16.0f / 9.0f, 0.1f, 1e6f);
    std::vector<Bin> out;
    int drawn = -1;
    f.build_bins(view_plus_z, proj, 360.0f, out, &drawn);
    EXPECT_EQ(drawn, 50);
    EXPECT_FALSE(out.empty());
    EXPECT_TRUE(f.bins().empty());                  // const: step's bins untouched
}

TEST(MinorStep, BuildBinsWithTheStepCameraMatchesStep) {
    auto f = field_with_fragments();
    f.add_cloud(point_cloud({0, 0, -20}), 0.0);
    const auto in = looking_down_minus_z();
    f.step(in);
    std::vector<Bin> out;
    int drawn = 0;
    f.build_bins(in.view, in.proj, in.viewport_h, out, &drawn);
    EXPECT_EQ(drawn, f.stats().drawn);
    ASSERT_EQ(out.size(), f.bins().size());
    for (std::size_t b = 0; b < out.size(); ++b)
        EXPECT_EQ(out[b].items.size(), f.bins()[b].items.size());
}

TEST(MinorStep, BuildBinsAfterADetachBinsOnlyPosedMinors) {
    auto f = field_with_fragments();
    auto d = point_cloud({0, 0, -20});
    d.anchor = Anchor::Instance; d.instance_key = 7;
    f.add_cloud(d, 0.0);
    auto in = looking_down_minus_z();
    in.anchor_of = [](std::uint64_t, glm::vec3& out) { out = {0, 0, -20}; return true; };
    f.step(in);
    ASSERT_EQ(f.stats().drawn, 50);
    f.detach(9, {0, 0, -20}, {0, 0, 0}, 0.0,
             std::vector<DebrisSpec>(10, DebrisSpec{{0, 0, 0}, {0, 0, 0}, 0.3f, 1}));
    std::vector<Bin> out;
    int drawn = 0;
    f.build_bins(in.view, in.proj, in.viewport_h, out, &drawn);
    EXPECT_EQ(drawn, 50);                 // the 10 debris have no pose until step()
}

// Final review #2: a free cloud rebuilt from its descriptor (a re-viewed set)
// must match the detached halo it replaced. Both carry the halo's seed and
// orbit rate; a Free cloud freezes its orbit at t0.
TEST(MinorStep, FreeCloudBuiltFreshMatchesADetachedHalo) {
    auto halo = field_with_fragments();
    CloudDesc d = point_cloud({0, 0, 0}); d.anchor = Anchor::Instance; d.instance_key = 7;
    d.orbit_rate = 0.5f;
    halo.add_cloud(d, 0.0);
    auto in = looking_down_minus_z(3.0);
    in.anchor_of = [](std::uint64_t, glm::vec3& o) { o = {0, 0, -20}; return true; };
    halo.step(in);
    halo.detach(9, glm::dvec3(0, 0, -20), glm::vec3(0), 3.0, {});
    in.anchor_of = nullptr;
    in.game_time = 10.0;
    halo.step(in);

    auto fresh = field_with_fragments();
    CloudDesc fd = d;
    fd.anchor = Anchor::Free; fd.instance_key = 0;
    fd.point = glm::dvec3(0, 0, -20); fd.velocity = glm::vec3(0); fd.t0 = 3.0;
    fresh.add_cloud(fd, 10.0);
    fresh.step(looking_down_minus_z(10.0));

    for (std::size_t i = 0; i < 50; ++i) {
        glm::vec3 a, b;
        ASSERT_TRUE(halo.minor_position(9, i, a));
        ASSERT_TRUE(fresh.minor_position(9, i, b));
        EXPECT_NEAR(glm::length(a - b), 0.0f, 1e-4f) << i;
    }
}

// Far tier (Task 6): the band build_bins culls today (p_min <= pixel_r <
// min_pixel_radius) becomes a lit speck per minor when specks are on.
TEST(MinorField, SpeckBandReplacesTheCull) {
    // pixel_r = r * proj[1][1] * 0.5 * viewport_h / depth = 0.5 * 935.3 / depth
    auto one_minor_at = [](float depth) {
        CloudDesc d; d.id = 4; d.anchor = Anchor::Point; d.point = {0, 0, -depth};
        d.shell_inner = 0; d.shell_outer = 1e-3f; d.count = 1;
        d.r_min = 0.5f; d.r_max = 0.5f; d.seed = 1;
        return d;
    };
    const glm::vec3 albedo(0.31f, 0.27f, 0.22f);
    MinorField f;
    Fragment frag{1, 2, 57.142857f};
    frag.albedo = albedo;
    f.set_fragments(0, {frag});
    f.add_cloud(one_minor_at(585.0f), 0.0);      // ~0.8 px
    const auto in = looking_down_minus_z();
    f.step(in);

    std::vector<Bin> bins;
    std::vector<renderer::SpeckGpu> specks{renderer::SpeckGpu{}};   // cleared by build_bins
    f.build_bins(in.view, in.proj, in.viewport_h, bins, nullptr, &specks);
    EXPECT_TRUE(bins.empty());
    EXPECT_TRUE(specks.empty()) << "specks off: the band is still culled";

    f.set_specks(true, 0.25f);
    f.build_bins(in.view, in.proj, in.viewport_h, bins, nullptr, &specks);
    EXPECT_TRUE(bins.empty());
    ASSERT_EQ(specks.size(), 1u);
    EXPECT_NEAR(specks[0].p_px, 0.8f, 0.01f);
    EXPECT_NEAR(specks[0].pos.z, -585.0f, 0.01f);
    EXPECT_EQ(specks[0].albedo, albedo);
    EXPECT_EQ(specks[0].alpha, 1.0f);

    f.build_bins(in.view, in.proj, in.viewport_h, bins);   // no speck sink: still fine
    EXPECT_TRUE(bins.empty());

    f.add_cloud(one_minor_at(4677.0f), 0.0);     // same id: ~0.1 px, below p_min
    f.step(in);
    f.build_bins(in.view, in.proj, in.viewport_h, bins, nullptr, &specks);
    EXPECT_TRUE(bins.empty());
    EXPECT_TRUE(specks.empty());
}

// ---- Shared helpers (rock-fields Task 3): the swept contact and shove
// response MinorField::step_contact is built on, reused by the near band.

TEST(MinorSweep, FindsAHitMidSegmentAtDashSpeed) {
    minors::PlayerBox pb;                       // unit cube hull at origin
    pb.half_mu = glm::vec3(1.0f);
    const auto b = minors::sweep_box_of(pb, 0.0f);
    // 1,000 GU in one step straight through a 2 GU rock 500 GU along +Y.
    float s = -1.0f;
    const float d = minors::sweep_min_distance(b, glm::vec3(0, -500, 0), glm::vec3(0, 1000, 0),
                                               glm::vec3(0, 0, 0), s);
    EXPECT_NEAR(d, 0.0f, 1e-3f);
    EXPECT_NEAR(s, 0.5f, 2e-3f);
}

TEST(MinorSweep, InflateScalesHalfBeforeMargin) {
    minors::PlayerBox pb; pb.half_mu = glm::vec3(1.0f, 2.0f, 3.0f);
    const auto b = minors::sweep_box_of(pb, 0.1f, 2.0f);
    EXPECT_FLOAT_EQ(b.half.x, 2.1f);
    EXPECT_FLOAT_EQ(b.half.z, 6.1f);
}

TEST(MinorSweep, BoxAxesAreUnitAndBoundIsHalfLength) {
    minors::PlayerBox pb;
    pb.half_mu = glm::vec3(1.0f, 2.0f, 3.0f);
    pb.world = glm::rotate(glm::mat4(1.0f), 0.7f, glm::vec3(0, 0, 1)) *
               glm::scale(glm::mat4(1.0f), glm::vec3(2.0f));
    const auto b = minors::sweep_box_of(pb, 0.5f);
    for (int k = 0; k < 3; ++k) EXPECT_NEAR(glm::length(b.axes[k]), 1.0f, 1e-6f);
    EXPECT_NEAR(b.half.y, 4.5f, 1e-5f);                  // 2 * 2 + 0.5
    EXPECT_FLOAT_EQ(b.bound, glm::length(b.half));
}

TEST(MinorSweep, ClosestOnBoxClampsToTheFace) {
    minors::PlayerBox pb; pb.half_mu = glm::vec3(1.0f);
    const auto b = minors::sweep_box_of(pb, 0.0f);
    const glm::vec3 q = minors::closest_on_box(b, glm::vec3(10, 0, 0), glm::vec3(15, 0.5f, -3));
    EXPECT_EQ(q, glm::vec3(11, 0.5f, -1));
}

TEST(MinorSweep, ZeroSegmentAndTiesPreferTheCurrentPose) {
    minors::PlayerBox pb; pb.half_mu = glm::vec3(1.0f);
    const auto b = minors::sweep_box_of(pb, 0.0f);
    float s = -1.0f;
    float d = minors::sweep_min_distance(b, glm::vec3(0), glm::vec3(0), glm::vec3(3, 0, 0), s);
    EXPECT_EQ(s, 1.0f);
    EXPECT_FLOAT_EQ(d, 2.0f);
    // Moving sideways past a rock that stays 2 GU off the face the whole way:
    // f is flat, so the current pose (s = 1) wins.
    s = -1.0f;
    d = minors::sweep_min_distance(b, glm::vec3(0, -0.5f, 0), glm::vec3(0, 1, 0),
                                   glm::vec3(3, 0, 0), s);
    EXPECT_EQ(s, 1.0f);
    EXPECT_FLOAT_EQ(d, 2.0f);
}

TEST(MinorShove, ApplyShoveSetsVelocitySpinAndCooldown) {
    Dials dl;
    minors::ShoveState sh;
    const glm::vec3 n(0, 0, 1), side(1, 0, 0);
    minors::apply_shove(sh, n, side, 2.0f, 10.0, dl);
    EXPECT_EQ(sh.vel, n * (2.0f * dl.shove_transfer + dl.shove_min_gups)
                      + side * (2.0f * dl.shove_lateral));
    EXPECT_EQ(sh.spin_rate, dl.shove_tumble);
    EXPECT_EQ(sh.last_contact, 10.0);
    // A receding touch keeps only the floor, and no slide; within the
    // cooldown the contact clock does not move; spin never ramps down.
    sh.spin_rate = 9.0f;
    minors::apply_shove(sh, n, side, -5.0f, 10.0 + 0.5 * dl.contact_cooldown_s, dl);
    EXPECT_EQ(sh.vel, n * dl.shove_min_gups);
    EXPECT_EQ(sh.spin_rate, 9.0f);
    EXPECT_EQ(sh.last_contact, 10.0);
}

TEST(MinorShove, ZeroLateralIsTheOldShoveBitForBit) {
    // shove_lateral 0 must reproduce the pre-slide velocity exactly (the
    // RockPerfEquivalence digests pin it there).
    Dials dl;
    dl.shove_lateral = 0.0f;
    minors::ShoveState a, b;
    const glm::vec3 n = glm::normalize(glm::vec3(0.3f, -0.2f, 0.9f));
    minors::apply_shove(a, n, glm::vec3(0, 1, 0), 3.7f, 1.0, dl);
    EXPECT_EQ(a.vel, n * (3.7f * dl.shove_transfer + dl.shove_min_gups));
    minors::apply_shove(b, n, glm::vec3(0), 3.7f, 1.0, dl);
    EXPECT_EQ(a.vel, b.vel);
}

TEST(MinorShove, SlideDirRunsAlongTheFaceAwayFromTheCentre) {
    minors::PlayerBox pb; pb.half_mu = glm::vec3(1.0f);
    const auto b = minors::sweep_box_of(pb, 0.0f);
    const glm::vec3 c(0), front(0, 1, 0);
    EXPECT_EQ(minors::slide_dir(b, c, {0.3f, 1.2f, 0}, front, 7), glm::vec3(1, 0, 0));
    const glm::vec3 s = minors::slide_dir(b, c, {-0.3f, 1.2f, 0.4f}, front, 7);
    EXPECT_NEAR(s.x, -0.6f, 1e-6f);
    EXPECT_NEAR(s.y, 0.0f, 1e-6f);
    EXPECT_NEAR(s.z, 0.8f, 1e-6f);
}

TEST(MinorShove, SlideDirDeadCentrePicksAStableSideInTheFace) {
    minors::PlayerBox pb; pb.half_mu = glm::vec3(1.0f);
    const auto b = minors::sweep_box_of(pb, 0.0f);
    const glm::vec3 front(0, 1, 0), p(0, 1.2f, 0);
    bool differs = false;
    const glm::vec3 s0 = minors::slide_dir(b, glm::vec3(0), p, front, 0);
    for (std::uint64_t seed = 0; seed < 16; ++seed) {
        const glm::vec3 s = minors::slide_dir(b, glm::vec3(0), p, front, seed);
        EXPECT_NEAR(glm::length(s), 1.0f, 1e-5f);
        EXPECT_NEAR(glm::dot(s, front), 0.0f, 1e-6f);
        EXPECT_EQ(s, minors::slide_dir(b, glm::vec3(0), p, front, seed));   // stable
        differs = differs || glm::length(s - s0) > 0.1f;
    }
    EXPECT_TRUE(differs);                       // the side is per rock, not global
}

namespace {
// A ship (box_at: 0.5 x 1.0 x 0.3 GU half extents) cruising +y at 6 GU/s for
// `seconds` into a minor ahead of it at x = `x`. Returns the minor's final
// position relative to the ship's centre.
glm::vec3 plough(float x, float lateral, float seconds = 3.0f) {
    auto f = field_with_fragments();
    auto dl = f.dials(); dl.shove_lateral = lateral; f.set_dials(dl);
    f.add_cloud(single_minor_at({x, 3.0, -20}), 0.0);
    auto in = looking_down_minus_z(0.0);
    const int frames = int(seconds * 60.0f);
    glm::vec3 ship{0, 0, -20};
    for (int i = 0; i <= frames; ++i) {
        in.game_time = i / 60.0;
        ship.y = 6.0f * float(in.game_time);
        in.player = box_at(ship);
        f.step(in);
    }
    glm::vec3 p; f.minor_position(5, 0, p);
    return p - ship;
}
}  // namespace

TEST(MinorContact, WithoutTheSlideAMinorRidesTheBow) {
    // The bug: a forward-only shove slower than the ship never separates.
    const glm::vec3 rel = plough(0.1f, 0.0f);
    EXPECT_GT(rel.y, 1.0f);                     // still ahead of the bow face
    EXPECT_LT(std::fabs(rel.x), 0.5f);          // ... and in front of it
}

TEST(MinorContact, AnOffCentreMinorSlidesOffTheBowToItsOwnSide) {
    const glm::vec3 rel = plough(0.1f, Dials{}.shove_lateral);
    EXPECT_LT(rel.y, 0.0f);                     // the ship has passed it
    EXPECT_GT(rel.x, 0.5f);                     // out to +x, beside the hull
}

TEST(MinorContact, ADeadCentreMinorSlidesOffTheBowToo) {
    const glm::vec3 rel = plough(0.0f, Dials{}.shove_lateral);
    EXPECT_LT(rel.y, 0.0f);
    EXPECT_GT(std::max(std::fabs(rel.x) - 0.5f, std::fabs(rel.z) - 0.3f), 0.0f);
}

TEST(MinorContact, AParkedShipSlidesNothing) {
    auto f = field_with_fragments();
    f.add_cloud(single_minor_at({0.1, 1.05, -20}), 0.0);   // just touching the bow
    auto in = looking_down_minus_z(0.0);
    in.player = box_at({0, 0, -20});
    for (int i = 0; i <= 120; ++i) { in.game_time = i / 60.0; f.step(in); }
    glm::vec3 p; f.minor_position(5, 0, p);
    EXPECT_NEAR(p.x, 0.1f, 1e-4f);              // pushed out along +y only
}

TEST(MinorShove, AdvanceShoveHalvesOverTheDampTime) {
    Dials dl;
    minors::ShoveState sh;
    sh.vel = glm::vec3(1, 0, 0);
    sh.spin_rate = 2.0f;
    minors::advance_shove(sh, dl.shove_damp_seconds, dl);
    EXPECT_FLOAT_EQ(sh.offset.x, dl.shove_damp_seconds);
    EXPECT_FLOAT_EQ(sh.vel.x, 0.5f);
    EXPECT_FLOAT_EQ(sh.spin, 2.0f * dl.shove_damp_seconds);
    EXPECT_FLOAT_EQ(sh.spin_rate, 1.0f);
}

// Render thread (spec 6.3, plan Task 6): the draw bins from a DrawState copy
// of the last step, never the live field main keeps stepping. Same camera,
// same bins, item for item, specks included; a later step leaves the copy as
// it was.
TEST(MinorStep, DrawStateBinsExactlyAsTheField) {
    auto f = field_with_fragments();
    f.set_specks(true, 0.25f);
    CloudDesc near = point_cloud({0, 0, -20}); near.fade_in = true;
    f.add_cloud(near, 0.0);
    CloudDesc far = point_cloud({0, 0, -900}); far.id = 10; far.seed = 3;
    f.add_cloud(far, 0.0);
    f.fade_out(10, 4.0f, 0.5);
    auto in = looking_down_minus_z(1.0);
    f.step(in);

    const MinorField::DrawState ds = f.draw_state();
    std::vector<Bin> a, b;
    std::vector<renderer::SpeckGpu> sa, sb;
    int da = -1, db = -2;
    f.build_bins(in.view, in.proj, in.viewport_h, a, &da, &sa);
    MinorField::build_bins(ds, in.view, in.proj, in.viewport_h, b, &db, &sb);
    EXPECT_EQ(da, db);
    ASSERT_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i].family, b[i].family);
        EXPECT_EQ(a[i].slot, b[i].slot);
        EXPECT_EQ(a[i].lod, b[i].lod);
        ASSERT_EQ(a[i].items.size(), b[i].items.size());
        for (std::size_t k = 0; k < a[i].items.size(); ++k) {
            EXPECT_EQ(a[i].items[k].row0, b[i].items[k].row0);
            EXPECT_EQ(a[i].items[k].row1, b[i].items[k].row1);
            EXPECT_EQ(a[i].items[k].row2, b[i].items[k].row2);
        }
    }
    ASSERT_EQ(sa.size(), sb.size());
    for (std::size_t i = 0; i < sa.size(); ++i) {
        EXPECT_EQ(sa[i].pos, sb[i].pos);
        EXPECT_EQ(sa[i].p_px, sb[i].p_px);
    }
    EXPECT_GT(da, 0);

    // The copy is a value: stepping the field on does not move it.
    in.game_time = 9.0;
    f.step(in);
    std::vector<Bin> c;
    int dc = -3;
    MinorField::build_bins(ds, in.view, in.proj, in.viewport_h, c, &dc);
    EXPECT_EQ(dc, db);
    EXPECT_EQ(ds.fragments_of(0).size(), 2u);
}
