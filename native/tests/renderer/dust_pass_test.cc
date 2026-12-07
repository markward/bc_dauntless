// native/tests/renderer/dust_pass_test.cc
#include <gtest/gtest.h>

#include <renderer/dust_pass.h>

#include <glm/glm.hpp>

#include <cmath>

TEST(DustPassGen, DeterministicSeedProducesIdenticalBuffers) {
    auto a = renderer::generate_dust_particles(12345u, 100, 40.0f);
    auto b = renderer::generate_dust_particles(12345u, 100, 40.0f);
    ASSERT_EQ(a.size(), b.size());
    ASSERT_EQ(a.size(), 100u);
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i].x, b[i].x) << "at index " << i;
        EXPECT_EQ(a[i].y, b[i].y);
        EXPECT_EQ(a[i].z, b[i].z);
        EXPECT_EQ(a[i].w, b[i].w);
    }
}

TEST(DustPassGen, AllPositionsInsideCubeWithCorrectJitter) {
    const float R = 40.0f;
    auto particles = renderer::generate_dust_particles(0xABCDu, 4096, R);
    ASSERT_EQ(particles.size(), 4096u);
    bool any_outside_sphere = false;
    for (const auto& p : particles) {
        EXPECT_GE(p.x, -R); EXPECT_LE(p.x, R);
        EXPECT_GE(p.y, -R); EXPECT_LE(p.y, R);
        EXPECT_GE(p.z, -R); EXPECT_LE(p.z, R);
        EXPECT_GE(p.w, 0.0f);
        EXPECT_LT(p.w, 1.0f);
        const float r2 = p.x*p.x + p.y*p.y + p.z*p.z;
        if (r2 > R*R) any_outside_sphere = true;
    }
    // Cube distribution: ~48% of particles fall in corners outside the
    // inscribed sphere. Confirm this is happening — proves we're not
    // accidentally still seeding in a sphere.
    EXPECT_TRUE(any_outside_sphere);
}

TEST(DustPassGen, ZeroCountProducesEmptyBuffer) {
    auto particles = renderer::generate_dust_particles(1u, 0, 40.0f);
    EXPECT_TRUE(particles.empty());
}

TEST(DustPassGen, DifferentSeedsProduceDifferentBuffers) {
    auto a = renderer::generate_dust_particles(1u, 50, 40.0f);
    auto b = renderer::generate_dust_particles(2u, 50, 40.0f);
    ASSERT_EQ(a.size(), b.size());
    bool any_diff = false;
    for (std::size_t i = 0; i < a.size(); ++i) {
        if (a[i] != b[i]) { any_diff = true; break; }
    }
    EXPECT_TRUE(any_diff);
}

TEST(DustPassWrap, WrappedLocalAlwaysInsideCube) {
    const float R = 40.0f;
    // A grid of arbitrary (particle, camera) pairs spanning several
    // sphere-widths in both directions.
    for (float px = -200.0f; px <= 200.0f; px += 37.0f) {
        for (float cx = -200.0f; cx <= 200.0f; cx += 41.0f) {
            const auto local = renderer::wrap_local_for_test(
                {px, 0.0f, 0.0f}, {cx, 0.0f, 0.0f}, R);
            EXPECT_GE(local.x, -R);
            EXPECT_LT(local.x,  R);
        }
    }
}

TEST(DustPassWrap, ZeroCameraOffsetIsIdentityInsideSphere) {
    const float R = 40.0f;
    const glm::vec3 inside(10.0f, -5.0f, 15.0f);
    const auto local = renderer::wrap_local_for_test(inside,
                                                     glm::vec3(0.0f), R);
    EXPECT_FLOAT_EQ(local.x, inside.x);
    EXPECT_FLOAT_EQ(local.y, inside.y);
    EXPECT_FLOAT_EQ(local.z, inside.z);
}

TEST(DustDashSmearCap, ZeroIsOffParity) {
    EXPECT_FLOAT_EQ(renderer::dash_smear_cap(0.0f),
                    renderer::DustPass::kMaxSmearLength);
}

TEST(DustDashSmearCap, FullDashScalesByKDashSmearScale) {
    EXPECT_FLOAT_EQ(renderer::dash_smear_cap(1.0f),
                    renderer::DustPass::kMaxSmearLength *
                        renderer::DustPass::kDashSmearScale);
}

// Live finding 2026-09-27: at 10,000 GU/s a 333 GU streak (4-8x the 80 GU
// dust volume) crosses the camera plane and clips to a screen-spanning white
// line. The full-dash cap is pinned at 30 GU, inside the volume diameter.
TEST(DustDashSmearCap, FullDashCapIsThirtyGu) {
    EXPECT_FLOAT_EQ(renderer::dash_smear_cap(1.0f), 30.0f);
}

TEST(DustDashSmearCap, FullDashStreakStaysInsideDustVolume) {
    EXPECT_LT(renderer::dash_smear_cap(1.0f),
              2.0f * renderer::DustPass::kVolumeRadius);
}

TEST(DustDashSmearCap, ScalesMonotonicallyWithIntensity) {
    const float low  = renderer::dash_smear_cap(0.25f);
    const float mid  = renderer::dash_smear_cap(0.5f);
    const float high = renderer::dash_smear_cap(0.75f);
    EXPECT_GT(low, renderer::DustPass::kMaxSmearLength);
    EXPECT_GT(mid, low);
    EXPECT_GT(high, mid);
    EXPECT_LT(high, renderer::DustPass::kMaxSmearLength *
                        renderer::DustPass::kDashSmearScale);
}

TEST(DustDashSmearCap, ClampsOutOfRangeIntensity) {
    EXPECT_FLOAT_EQ(renderer::dash_smear_cap(-1.0f),
                    renderer::DustPass::kMaxSmearLength);
    EXPECT_FLOAT_EQ(renderer::dash_smear_cap(2.0f),
                    renderer::DustPass::kMaxSmearLength *
                        renderer::DustPass::kDashSmearScale);
}

TEST(DustDashDensityFactor, ZeroIsOffParity) {
    EXPECT_FLOAT_EQ(renderer::dash_density_factor(0.0f), 1.0f);
}

TEST(DustDashDensityFactor, FullDashIsTwentyPercent) {
    EXPECT_FLOAT_EQ(renderer::dash_density_factor(1.0f),
                    renderer::DustPass::kDashDustDensity);
    EXPECT_FLOAT_EQ(renderer::dash_density_factor(1.0f), 0.2f);
}

TEST(DustDashDensityFactor, HalfDashIsSixtyPercent) {
    EXPECT_FLOAT_EQ(renderer::dash_density_factor(0.5f), 0.6f);
}

TEST(DustDashDensityFactor, ClampsOutOfRangeIntensity) {
    EXPECT_FLOAT_EQ(renderer::dash_density_factor(-1.0f), 1.0f);
    EXPECT_FLOAT_EQ(renderer::dash_density_factor(2.0f),
                    renderer::DustPass::kDashDustDensity);
}

TEST(DustDrawCount, ZeroDashIsByteIdenticalToBase) {
    // No location multiplier, no dash: draw count is exactly kParticleCount.
    EXPECT_EQ(renderer::dust_draw_count(1.0f, 0.0f, renderer::DustPass::kSeededCount),
              renderer::DustPass::kParticleCount);
}

TEST(DustDrawCount, ZeroDashPreservesLocationMultiplier) {
    // Sun-peak density (10x) with no dash: unaffected by the new factor.
    const int expected = static_cast<int>(
        renderer::DustPass::kParticleCount * renderer::DustPass::kSunPeakMult);
    EXPECT_EQ(renderer::dust_draw_count(renderer::DustPass::kSunPeakMult, 0.0f,
                                        renderer::DustPass::kSeededCount),
              expected);
}

TEST(DustDrawCount, FullDashIsTwentyPercentOfBaseline) {
    // Baseline (density_mult 1.0): kParticleCount * 0.2.
    const int expected = static_cast<int>(
        std::lround(renderer::DustPass::kParticleCount * 0.2f));
    EXPECT_EQ(renderer::dust_draw_count(1.0f, 1.0f, renderer::DustPass::kSeededCount),
              expected);
}

TEST(DustDrawCount, FullDashIsTwentyPercentOfLocationDensity) {
    // Sun-peak density (10x) fully dashed: 20% of what THIS position would
    // otherwise show, not 20% of the unmultiplied base count.
    const int base = static_cast<int>(
        std::lround(renderer::DustPass::kParticleCount * renderer::DustPass::kSunPeakMult));
    const int expected = static_cast<int>(std::lround(base * 0.2f));
    EXPECT_EQ(renderer::dust_draw_count(renderer::DustPass::kSunPeakMult, 1.0f,
                                        renderer::DustPass::kSeededCount),
              expected);
}

TEST(DustDrawCount, NeverGoesBelowZero) {
    EXPECT_GE(renderer::dust_draw_count(0.0f, 1.0f, renderer::DustPass::kSeededCount), 0);
}

TEST(DustDrawCount, ZeroBaseStaysZeroUnderDash) {
    EXPECT_EQ(renderer::dust_draw_count(0.0f, 1.0f, renderer::DustPass::kSeededCount), 0);
}

TEST(DustDrawCount, RespectsParticleCountCap) {
    // Cap below what density_mult alone would produce; dash factor applies
    // AFTER the cap.
    const int cap = 50;
    const int expected = static_cast<int>(std::lround(cap * 0.2f));
    EXPECT_EQ(renderer::dust_draw_count(renderer::DustPass::kSunPeakMult, 1.0f, cap),
              expected);
}

TEST(DustInfluence, NoBodiesIsBaseline) {
    const auto inf = renderer::compute_dust_influence(
        glm::vec3(0.0f), {}, {});
    EXPECT_FLOAT_EQ(inf.density_mult, 1.0f);
    EXPECT_FLOAT_EQ(glm::length(inf.sun_dir), 0.0f);  // no drift
    EXPECT_FLOAT_EQ(inf.sun_tint, 0.0f);
}

TEST(DustInfluence, FarBodiesAreBaseline) {
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(10000.0f, 0.0f, 0.0f);
    sun.radius   = 50.0f;
    std::vector<glm::vec4> planets = {
        glm::vec4(0.0f, 9000.0f, 0.0f, 30.0f)  // far planet
    };
    const auto inf = renderer::compute_dust_influence(
        glm::vec3(0.0f), {sun}, planets);
    EXPECT_FLOAT_EQ(inf.density_mult, 1.0f);
    EXPECT_FLOAT_EQ(glm::length(inf.sun_dir), 0.0f);  // no drift
    EXPECT_FLOAT_EQ(inf.sun_tint, 0.0f);
}

TEST(DustInfluence, PlanetSurfaceHitsPeakDensity) {
    std::vector<glm::vec4> planets = {
        glm::vec4(0.0f, 0.0f, 0.0f, 30.0f)
    };
    // Camera exactly at the surface (distance == radius) => closeness 1.
    const auto inf = renderer::compute_dust_influence(
        glm::vec3(30.0f, 0.0f, 0.0f), {}, planets);
    EXPECT_FLOAT_EQ(inf.density_mult, renderer::DustPass::kPlanetPeakMult);
    EXPECT_FLOAT_EQ(inf.sun_tint, 0.0f);              // planets never tint
    EXPECT_FLOAT_EQ(glm::length(inf.sun_dir), 0.0f);  // planets never drift
}

TEST(DustInfluence, SunSurfaceHitsPeakDensityAndTint) {
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(0.0f);
    sun.radius   = 50.0f;
    const auto inf = renderer::compute_dust_influence(
        glm::vec3(0.0f, 50.0f, 0.0f), {sun}, {});
    EXPECT_FLOAT_EQ(inf.density_mult, renderer::DustPass::kSunPeakMult);
    EXPECT_FLOAT_EQ(inf.sun_tint, 1.0f);
    // Drift direction is the unit vector pointing outward (sun -> camera = +Y).
    EXPECT_NEAR(inf.sun_dir.x, 0.0f, 1e-5f);
    EXPECT_NEAR(inf.sun_dir.y, 1.0f, 1e-5f);
    EXPECT_NEAR(inf.sun_dir.z, 0.0f, 1e-5f);
    EXPECT_NEAR(glm::length(inf.sun_dir), 1.0f, 1e-5f);
}

TEST(DustInfluence, DensityIsMonotonicWithDistance) {
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(0.0f);
    sun.radius   = 50.0f;
    const float near = renderer::compute_dust_influence(
        glm::vec3(0.0f, 80.0f, 0.0f), {sun}, {}).density_mult;
    const float mid = renderer::compute_dust_influence(
        glm::vec3(0.0f, 150.0f, 0.0f), {sun}, {}).density_mult;
    const float far = renderer::compute_dust_influence(
        glm::vec3(0.0f, 260.0f, 0.0f), {sun}, {}).density_mult; // > 5*r
    EXPECT_GT(near, mid);
    EXPECT_GT(mid, far);
    EXPECT_FLOAT_EQ(far, 1.0f);
}

TEST(DustInfluence, SunWinsOverPlanetWhenBothInRange) {
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(0.0f);
    sun.radius   = 50.0f;
    std::vector<glm::vec4> planets = {
        glm::vec4(0.0f, 60.0f, 0.0f, 30.0f)  // planet also near camera
    };
    // Camera at the sun surface: sun closeness 1 => sun density (10x),
    // not the planet's 5x.
    const auto inf = renderer::compute_dust_influence(
        glm::vec3(0.0f, 50.0f, 0.0f), {sun}, planets);
    EXPECT_FLOAT_EQ(inf.density_mult, renderer::DustPass::kSunPeakMult);
}

TEST(DustDrift, OutwardDirectionPointsAwayFromSun) {
    // Camera offset from the sun along an arbitrary axis; sun_dir must be
    // the unit vector from sun toward camera (radially outward).
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(100.0f, 200.0f, -50.0f);
    sun.radius   = 50.0f;
    const glm::vec3 cam(100.0f, 230.0f, -50.0f);   // 30 GU along +Y of sun
    const auto inf = renderer::compute_dust_influence(cam, {sun}, {});
    EXPECT_NEAR(glm::length(inf.sun_dir), 1.0f, 1e-5f);
    // Outward (sun -> camera) is +Y here.
    EXPECT_NEAR(inf.sun_dir.x, 0.0f, 1e-5f);
    EXPECT_NEAR(inf.sun_dir.y, 1.0f, 1e-5f);
    EXPECT_NEAR(inf.sun_dir.z, 0.0f, 1e-5f);
}

TEST(DustDrift, NoSunMeansNoDriftDirection) {
    // Sun present but far out of range => no drift direction.
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(0.0f, 50000.0f, 0.0f);
    sun.radius   = 50.0f;
    const auto inf = renderer::compute_dust_influence(
        glm::vec3(0.0f), {sun}, {});
    EXPECT_FLOAT_EQ(glm::length(inf.sun_dir), 0.0f);
}

TEST(DustDrift, DriftRateMatchesClosenessRamp) {
    // sun_tint doubles as the drift rate: 1 at the surface, decreasing
    // with distance, 0 beyond the influence zone.
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(0.0f);
    sun.radius   = 50.0f;
    const float at_surface = renderer::compute_dust_influence(
        glm::vec3(0.0f, 50.0f, 0.0f), {sun}, {}).sun_tint;
    const float farther = renderer::compute_dust_influence(
        glm::vec3(0.0f, 150.0f, 0.0f), {sun}, {}).sun_tint;
    EXPECT_FLOAT_EQ(at_surface, 1.0f);
    EXPECT_GT(at_surface, farther);
    EXPECT_GT(farther, 0.0f);
}

TEST(DustInfluence, TintRampIsBoundedAndMonotonic) {
    renderer::SunDescriptor sun;
    sun.position = glm::vec3(0.0f);
    sun.radius   = 50.0f;
    const float near = renderer::compute_dust_influence(
        glm::vec3(0.0f, 80.0f, 0.0f), {sun}, {}).sun_tint;
    const float mid = renderer::compute_dust_influence(
        glm::vec3(0.0f, 150.0f, 0.0f), {sun}, {}).sun_tint;
    EXPECT_GT(near, mid);
    EXPECT_GT(near, 0.0f); EXPECT_LT(near, 1.0f);
    EXPECT_GT(mid, 0.0f);  EXPECT_LT(mid, 1.0f);
}

TEST(DustInfluence, ProfileDustLiftsDensityLinearlyToTheCeiling) {
    const std::vector<renderer::SunDescriptor> suns;
    const std::vector<glm::vec4> planets;
    const glm::vec3 cam(0.0f);
    EXPECT_FLOAT_EQ(renderer::compute_dust_influence(cam, suns, planets, 0.0f).density_mult, 1.0f);
    EXPECT_FLOAT_EQ(renderer::compute_dust_influence(cam, suns, planets, 0.5f).density_mult, 5.5f);
    EXPECT_FLOAT_EQ(renderer::compute_dust_influence(cam, suns, planets, 1.0f).density_mult,
                    static_cast<float>(renderer::DustPass::kMaxDensityMult));
}

TEST(DustInfluence, ProfileDustNeverLowersABodyBoostAndNeverTints) {
    std::vector<glm::vec4> planets{glm::vec4(0.0f, 0.0f, 0.0f, 10.0f)};
    const std::vector<renderer::SunDescriptor> suns;
    const glm::vec3 cam(0.0f, 10.0f, 0.0f);               // on the planet surface
    const auto base = renderer::compute_dust_influence(cam, suns, planets, 0.0f);
    const auto with = renderer::compute_dust_influence(cam, suns, planets, 0.1f);
    EXPECT_FLOAT_EQ(with.density_mult, base.density_mult);
    EXPECT_FLOAT_EQ(with.sun_tint, base.sun_tint);
}

// --- GL-context smoke tests below ----------------------------------------

#include <renderer/pipeline.h>
#include <renderer/window.h>
#include <scenegraph/camera.h>

#include <glad/glad.h>

namespace {

class DustPassGLTest : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window> window;
    std::unique_ptr<renderer::Pipeline> pipeline;

    void SetUp() override {
        window = std::make_unique<renderer::Window>(256, 256, "dust_test", false);
        pipeline = std::make_unique<renderer::Pipeline>();
    }
    void TearDown() override {
        pipeline.reset();
        window.reset();
    }
};

TEST_F(DustPassGLTest, RenderProducesNoGLError) {
    renderer::DustPass pass;
    scenegraph::Camera cam;
    cam.eye = {0, 0, 100};
    cam.target = {0, 0, 0};
    cam.aspect = 1.0f;
    // First call: have_prev_ false, velocity = 0; no streaks.
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
    // Second call: real dt, velocity = 0 (eye unchanged).
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
}

TEST_F(DustPassGLTest, DisabledPassDoesNothing) {
    renderer::DustPass pass;
    pass.set_enabled(false);
    scenegraph::Camera cam;
    cam.eye = {0, 0, 100};
    cam.target = {0, 0, 0};
    cam.aspect = 1.0f;
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
}

TEST_F(DustPassGLTest, DashIntensityRendersWithNoGLError) {
    renderer::DustPass pass;
    scenegraph::Camera cam;
    cam.eye = {0, 0, 100};
    cam.target = {0, 0, 0};
    cam.aspect = 1.0f;
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {}, 0.0f,
               glm::vec3(0.0f, 1.0f, 0.0f), glm::dvec3(0.0), 1.0f);
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
}

TEST_F(DustPassGLTest, SetDensityZeroIsSafe) {
    renderer::DustPass pass;
    pass.set_density(0);
    scenegraph::Camera cam;
    cam.eye = {0, 0, 100};
    cam.target = {0, 0, 0};
    cam.aspect = 1.0f;
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
}

// Render-thread spec §4: dust_set_density is called from main, which will
// hold no GL context. It stores the count; the reseed (glBufferData) runs at
// the pass's next draw.
TEST_F(DustPassGLTest, SetDensityReseedsAtTheNextDrawNotAtTheCall) {
    renderer::DustPass pass;
    scenegraph::Camera cam;
    cam.eye = {0, 0, 100};
    cam.target = {0, 0, 0};
    cam.aspect = 1.0f;
    pass.set_density(300);
    EXPECT_EQ(pass.instance_buffer_count(), -1) << "no buffer before the first draw";
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(pass.instance_buffer_count(), 300);
    pass.set_density(100);
    EXPECT_EQ(pass.instance_buffer_count(), 300) << "set_density made a GL call";
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(pass.instance_buffer_count(), 100) << "the draw applies the stored count";
    pass.set_density(0);
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    pass.set_density(200);
    pass.render(cam, 1.0f / 60.0f, *pipeline, {}, {});
    EXPECT_EQ(pass.instance_buffer_count(), 200) << "back from zero reseeds";
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

}  // namespace
