// native/tests/renderer/bridge_sky_shadow_test.cc
//
// The bridge's overhead shadow (spec
// docs/superpowers/specs/2026-12-16-bridge-overhead-shadow-design.md): the
// pure helpers behind BridgePass's top-down depth maps -- the hand-written
// projection, the head-clearance rule and the box check -- and the tuning
// values Mark approved. No GL here.
#include <gtest/gtest.h>

#include <renderer/bridge_lighting_tuning.h>
#include <renderer/bridge_sky_shadow.h>

#include <glm/glm.hpp>

#include <limits>

namespace {

using renderer::kBridgeLighting;
using renderer::sky_box_usable;
using renderer::sky_head_clearance;
using renderer::sky_top_down;

constexpr float kTol = 1e-5f;
const glm::vec3 kBoxMin{-10.0f, -20.0f, 0.0f};
const glm::vec3 kBoxMax{30.0f, 20.0f, 100.0f};

glm::vec3 ndc(const glm::mat4& m, glm::vec3 p) {
    const glm::vec4 q = m * glm::vec4(p, 1.0f);
    return glm::vec3(q) / q.w;
}

TEST(BridgeSkyShadow, TopDownMapsTheBoxToClipSpace) {
    const glm::mat4 down = sky_top_down(kBoxMin, kBoxMax, false);
    const glm::mat4 up = sky_top_down(kBoxMin, kBoxMax, true);

    for (float z : {0.0f, 37.0f, 100.0f}) {
        const glm::vec3 lo = ndc(down, {-10.0f, -20.0f, z});
        const glm::vec3 hi = ndc(down, {30.0f, 20.0f, z});
        EXPECT_NEAR(lo.x, -1.0f, kTol);
        EXPECT_NEAR(lo.y, -1.0f, kTol);
        EXPECT_NEAR(hi.x, 1.0f, kTol);
        EXPECT_NEAR(hi.y, 1.0f, kTol);
    }
    // Looking down: the padded top is the near plane, the padded bottom the far.
    EXPECT_NEAR(ndc(down, {0.0f, 0.0f, 101.0f}).z, -1.0f, kTol);
    EXPECT_NEAR(ndc(down, {0.0f, 0.0f, -1.0f}).z, 1.0f, kTol);
    // Looking up: the other way round.
    EXPECT_NEAR(ndc(up, {0.0f, 0.0f, -1.0f}).z, -1.0f, kTol);
    EXPECT_NEAR(ndc(up, {0.0f, 0.0f, 101.0f}).z, 1.0f, kTol);
    // Same footprint for both.
    EXPECT_NEAR(ndc(up, {-10.0f, -20.0f, 5.0f}).x, -1.0f, kTol);
    EXPECT_NEAR(ndc(up, {30.0f, 20.0f, 5.0f}).y, 1.0f, kTol);
}

TEST(BridgeSkyShadow, ClearanceIsCutTimesEyeHeight) {
    EXPECT_FLOAT_EQ(sky_head_clearance(50.0f, 0.0f, 160.0f, 1.6f), 80.0f);
}

TEST(BridgeSkyShadow, ClearanceFallsBackToAThirdOfTheRoom) {
    const float range = 160.0f;
    const float third = range / 3.0f;
    // Eye below the floor.
    EXPECT_FLOAT_EQ(sky_head_clearance(-5.0f, 0.0f, range, 1.6f), third);
    // Eye 0.01 above the floor: under 0.05 x range.
    EXPECT_FLOAT_EQ(sky_head_clearance(0.01f, 0.0f, range, 1.6f), third);
    // 1.6 x 100 = 160, above 0.9 x range.
    EXPECT_FLOAT_EQ(sky_head_clearance(100.0f, 0.0f, range, 1.6f), third);
    // Not finite.
    const float nan = std::numeric_limits<float>::quiet_NaN();
    EXPECT_FLOAT_EQ(sky_head_clearance(nan, 0.0f, range, 1.6f), third);
    EXPECT_FLOAT_EQ(sky_head_clearance(50.0f, nan, range, 1.6f), third);
}

TEST(BridgeSkyShadow, HugeOrEmptyBoxIsUnusable) {
    // A model with no CPU geometry: a box of +-1e5 around the eye.
    EXPECT_FALSE(sky_box_usable(glm::vec3(-1e5f), glm::vec3(1e5f)));
    // Zero height.
    EXPECT_FALSE(sky_box_usable({-10.0f, -20.0f, 5.0f}, {30.0f, 20.0f, 5.0f}));
    // Not finite.
    const float nan = std::numeric_limits<float>::quiet_NaN();
    EXPECT_FALSE(sky_box_usable({-10.0f, -20.0f, 0.0f}, {30.0f, nan, 100.0f}));
    EXPECT_TRUE(sky_box_usable(kBoxMin, kBoxMax));
}

TEST(BridgeSkyShadow, TuningIsMarksPick) {
    EXPECT_EQ(kBridgeLighting.sky_shadow_strength, 1.0f);
    EXPECT_EQ(kBridgeLighting.sky_shadow_spread, 0.6f);
    EXPECT_EQ(kBridgeLighting.sky_shadow_post_share, 0.5f);
    EXPECT_EQ(kBridgeLighting.sky_shadow_bias, 0.75f);
    EXPECT_EQ(kBridgeLighting.sky_shadow_clearance, 1.6f);
    EXPECT_EQ(kBridgeLighting.sky_shadow_ceiling_margin, 0.02f);
    EXPECT_EQ(kBridgeLighting.sky_shadow_map_size, 1024);
    EXPECT_EQ(kBridgeLighting.ao_strength, 1.26f);
}

}  // namespace
