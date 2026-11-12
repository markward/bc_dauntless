// native/tests/renderer/alpha_blend_test.cc
#include <gtest/gtest.h>

#include <glad/glad.h>

#include <assets/material.h>
#include <renderer/alpha_blend.h>

#include <string>

using namespace renderer;

namespace {
assets::Material mat(std::uint32_t src, std::uint32_t dst) {
    assets::Material m;
    m.blend_enabled = true;
    m.blend_src_factor = src;
    m.blend_dst_factor = dst;
    return m;
}
}  // namespace

TEST(AlphaBlend, MapsAllElevenNetImmerseFactors) {
    const std::uint32_t expect[] = {
        GL_ONE, GL_ZERO, GL_SRC_COLOR, GL_ONE_MINUS_SRC_COLOR, GL_DST_COLOR,
        GL_ONE_MINUS_DST_COLOR, GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA,
        GL_DST_ALPHA, GL_ONE_MINUS_DST_ALPHA, GL_SRC_ALPHA_SATURATE};
    for (std::uint32_t i = 0; i < 11; ++i) {
        auto g = ni_blend_factor_to_gl(i);
        ASSERT_TRUE(g.has_value()) << i;
        EXPECT_EQ(*g, expect[i]) << i;
    }
    EXPECT_EQ(ni_blend_factor_to_gl(11), std::nullopt);
    EXPECT_EQ(ni_blend_factor_to_gl(15), std::nullopt);
}

TEST(AlphaBlend, StandardPairIsPremultiplied) {
    BlendState s = blend_state_for(mat(6, 7));
    EXPECT_EQ(s.src, static_cast<std::uint32_t>(GL_ONE));
    EXPECT_EQ(s.dst, static_cast<std::uint32_t>(GL_ONE_MINUS_SRC_ALPHA));
    EXPECT_EQ(s.output, BlendOutput::Premultiplied);
}

TEST(AlphaBlend, AdditivePairIsStraight) {
    BlendState s = blend_state_for(mat(0, 0));
    EXPECT_EQ(s.src, static_cast<std::uint32_t>(GL_ONE));
    EXPECT_EQ(s.dst, static_cast<std::uint32_t>(GL_ONE));
    EXPECT_EQ(s.output, BlendOutput::Straight);
}

TEST(AlphaBlend, UnknownFactorFallsBackAndWarnsOnce) {
    testing::internal::CaptureStderr();
    BlendState a = blend_state_for(mat(12, 7));
    BlendState b = blend_state_for(mat(12, 7));
    std::string err = testing::internal::GetCapturedStderr();
    for (const BlendState& s : {a, b}) {
        EXPECT_EQ(s.src, static_cast<std::uint32_t>(GL_ONE));
        EXPECT_EQ(s.dst, static_cast<std::uint32_t>(GL_ONE_MINUS_SRC_ALPHA));
        EXPECT_EQ(s.output, BlendOutput::Premultiplied);
    }
    size_t first = err.find("unknown NetImmerse blend factor");
    ASSERT_NE(first, std::string::npos);
    EXPECT_EQ(err.find("unknown NetImmerse blend factor", first + 1),
              std::string::npos);
}
