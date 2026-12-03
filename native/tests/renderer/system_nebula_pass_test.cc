// native/tests/renderer/system_nebula_pass_test.cc
//
// Headless GL test for the system-scale nebula pass (profile haze). A GLSL
// error only surfaces at RUNTIME, so this is the compile check: constructing
// the Pipeline compiles + links system_nebula.frag (Shader throws on failure),
// and render() must actually draw a visible haze into an HDR target.
#include <gtest/gtest.h>

#include <renderer/frame.h>          // Lighting
#include <renderer/hdr_target.h>
#include <renderer/nebula_atmosphere.h>
#include <renderer/nebula_pass.h>    // NebulaVolume
#include <renderer/pipeline.h>
#include <renderer/system_nebula_pass.h>
#include <renderer/window.h>
#include <scenegraph/camera.h>

#include <glad/glad.h>
#include <glm/glm.hpp>

#include <algorithm>
#include <cmath>
#include <memory>
#include <vector>

namespace {

renderer::atmosphere::RadialProfile band_profile() {
    renderer::atmosphere::RadialProfile p;
    p.r = {0.0f, 60000.0f, 120000.0f, 240000.0f};
    p.nebula = {0.0f, 0.0f, 1.0f, 0.05f};
    p.k_sys = 2.0e-5f;
    p.star_radius = 2000.0f;
    p.cloud_rgb = glm::vec3(0.6f, 0.35f, 0.7f);
    p.star_rgb = glm::vec3(1.0f);
    return p;
}

class SystemNebulaPassTest : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window>   w;
    std::unique_ptr<renderer::Pipeline> pipeline;

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(64, 64, "system-nebula-test", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        // Compiles + links system_nebula.frag; Shader throws on any error.
        pipeline = std::make_unique<renderer::Pipeline>();
    }
    void TearDown() override {
        pipeline.reset();
        w.reset();
    }
};

}  // namespace

TEST_F(SystemNebulaPassTest, ProfileUploadAndClear) {
    renderer::SystemNebulaPass pass;
    EXPECT_FALSE(pass.has_profile());
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    EXPECT_TRUE(pass.has_profile());
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
    pass.clear_profile();
    EXPECT_FALSE(pass.has_profile());
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
}

// Render-thread spec §4: set_system_nebula_profile / system_nebula_set_dials
// run on main, which will hold no GL context. The profile (and its CPU table)
// is stored; the textures are made at the pass's next draw, once per
// generation however many sets came in between. has_profile() and
// profile_rebuild_count() still answer at once, as before.
TEST_F(SystemNebulaPassTest, ProfileUploadsAtTheNextDrawNotAtTheCall) {
    renderer::SystemNebulaPass pass;
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    EXPECT_TRUE(pass.has_profile());
    EXPECT_EQ(pass.profile_rebuild_count(), 1);
    EXPECT_EQ(pass.profile_upload_count(), 0) << "set_profile made a GL call";
    EXPECT_FALSE(pass.profile_textures_live());
    pass.apply_pending();
    EXPECT_EQ(pass.profile_upload_count(), 1);
    EXPECT_TRUE(pass.profile_textures_live());
    pass.apply_pending();
    EXPECT_EQ(pass.profile_upload_count(), 1) << "an unchanged generation uploads nothing";

    renderer::SystemNebulaPass::Dials d = pass.dials();
    d.g = 0.3f;
    pass.set_dials(d);                       // a table rebuild: g changed
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    EXPECT_EQ(pass.profile_rebuild_count(), 3);
    EXPECT_EQ(pass.profile_upload_count(), 1) << "set_dials made a GL call";
    pass.apply_pending();
    EXPECT_EQ(pass.profile_upload_count(), 2) << "two sets, one upload: the latest";

    pass.clear_profile();
    EXPECT_FALSE(pass.has_profile());
    EXPECT_TRUE(pass.profile_textures_live()) << "clear_profile made a GL call";
    pass.apply_pending();
    EXPECT_FALSE(pass.profile_textures_live());
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// The draw applies a stored profile itself: render() with no apply_pending()
// call first still draws the haze (RendersVisibleHazeLookingAtTheStar).
TEST_F(SystemNebulaPassTest, RenderAppliesAStoredProfile) {
    renderer::SystemNebulaPass pass;
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    pass.set_star(glm::vec3(0.0f));
    renderer::HdrTarget target;
    target.resize(64, 64);
    target.bind();
    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f, 300000.0f, 0.0f);
    cam.target = glm::vec3(0.0f);
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    cam.near = 1.0f;
    cam.far = 1.8e6f;
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());
    renderer::Lighting lighting;
    pass.render(cam, *pipeline, {}, lighting, target.color_texture(),
                target.depth_texture(), inv_vp, cam.eye, 0.0f);
    EXPECT_EQ(pass.profile_upload_count(), 1);
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
}

TEST_F(SystemNebulaPassTest, NoProfileNoVolumesDrawsNothing) {
    renderer::HdrTarget target;
    target.resize(64, 64);
    target.bind();
    glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
    glClearDepth(1.0);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f, 300000.0f, 0.0f);
    cam.target = glm::vec3(0.0f);
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());

    renderer::SystemNebulaPass pass;
    renderer::Lighting lighting;
    pass.render(cam, *pipeline, {}, lighting, target.color_texture(),
                target.depth_texture(), inv_vp, cam.eye, 0.0f);
    EXPECT_EQ(glGetError(), GL_NO_ERROR);

    float px[4] = {1.0f, 1.0f, 1.0f, 1.0f};
    glReadPixels(32, 32, 1, 1, GL_RGBA, GL_FLOAT, px);
    EXPECT_EQ(px[3], 0.0f) << "no profile, no volumes: zero GL work";
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
}

TEST_F(SystemNebulaPassTest, ClumpsWithoutProfileRender) {
    renderer::HdrTarget target;
    target.resize(64, 64);
    target.bind();
    glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
    glClearDepth(1.0);   // far plane everywhere: nothing occludes the clump
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f, 0.0f, 0.0f);
    cam.target = glm::vec3(0.0f, 1.0f, 0.0f);   // looking down +Y
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    cam.near = 1.0f;
    cam.far = 1.8e6f;
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());

    renderer::NebulaVolume v;
    v.spheres = {glm::vec4(0.0f, 5000.0f, 0.0f, 3000.0f)};   // at the look point
    v.rgb = glm::vec3(0.5f, 0.6f, 0.9f);
    v.visibility = 500.0f;
    v.fbm = glm::vec3(0.001f, 3.0f, 0.2f);
    v.seed = glm::vec3(1.0f, 2.0f, 3.0f);

    renderer::SystemNebulaPass pass;
    // No set_profile(): this run has no radial atmosphere at all, only a
    // local clump. The pass must still march and draw it.
    EXPECT_FALSE(pass.has_profile());
    renderer::Lighting lighting;
    pass.render(cam, *pipeline, {v}, lighting, target.color_texture(),
                target.depth_texture(), inv_vp, cam.eye, 0.0f);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);

    float px[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    glReadPixels(32, 32, 1, 1, GL_RGBA, GL_FLOAT, px);
    EXPECT_GT(px[3], 0.0f) << "clump drew nothing without a profile";
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
}

// The clump fbm must drift with time, exactly as nebula_volumetric.frag's
// density() does -- gameplay concealment (engine/appc/nebula_density.py)
// samples the same drifting field, so the visual clump has to match it.
// Renders the SAME clump-only scene twice, at two different `time` values,
// on two FRESH passes (no temporal history to blend the difference away)
// and asserts the centre pixel actually changed.
TEST_F(SystemNebulaPassTest, ClumpDensityDriftsWithTime) {
    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f, 0.0f, 0.0f);
    cam.target = glm::vec3(0.0f, 1.0f, 0.0f);   // looking down +Y
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    cam.near = 1.0f;
    cam.far = 1.8e6f;
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());

    renderer::NebulaVolume v;
    // The ray from the origin toward +Y stays at x=0 for every sample point,
    // so u_time*0.01 (added only to the x argument of the fbm call) is the
    // ONLY thing that can move the sampled noise between the two renders --
    // isolating the drift term from ordinary spatial variation.
    v.spheres = {glm::vec4(0.0f, 5000.0f, 0.0f, 3000.0f)};
    v.rgb = glm::vec3(0.5f, 0.6f, 0.9f);
    // Optically THIN (tau ~0.1 over the 6,000 GU chord), so alpha tracks the
    // sampled density: a saturated clump reads the same whatever it samples.
    v.visibility = 30000.0f;
    v.fbm = glm::vec3(0.001f, 3.0f, 0.2f);
    v.seed = glm::vec3(1.0f, 2.0f, 3.0f);
    renderer::Lighting lighting;

    auto render_at = [&](float time_s) {
        renderer::HdrTarget target;
        target.resize(64, 64);
        target.bind();
        glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
        glClearDepth(1.0);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

        renderer::SystemNebulaPass pass;   // fresh: no temporal history
        pass.render(cam, *pipeline, {v}, lighting, target.color_texture(),
                    target.depth_texture(), inv_vp, cam.eye, time_s);
        EXPECT_EQ(glGetError(), GL_NO_ERROR);

        float px[4] = {0.0f, 0.0f, 0.0f, 0.0f};
        glReadPixels(32, 32, 1, 1, GL_RGBA, GL_FLOAT, px);
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        return glm::vec4(px[0], px[1], px[2], px[3]);
    };

    const glm::vec4 at_t0 = render_at(0.0f);
    const glm::vec4 at_t200 = render_at(200.0f);
    EXPECT_GT(at_t0.a, 0.0f) << "clump drew nothing at t=0";
    EXPECT_NE(at_t0, at_t200) << "clump did not drift with u_time";
}

TEST_F(SystemNebulaPassTest, SetDialsRebuildsTableOnlyForGOrFloor) {
    renderer::SystemNebulaPass pass;
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    EXPECT_TRUE(pass.has_profile());
    const int after_initial_upload = pass.profile_rebuild_count();
    EXPECT_EQ(after_initial_upload, 1);

    // lane_size / lane_contrast / near_range: no table dependency, no rebuild.
    renderer::SystemNebulaPass::Dials d = pass.dials();
    d.lane_size = 20000.0f;
    d.lane_contrast = 0.9f;
    d.near_range = 45000.0f;
    pass.set_dials(d);
    EXPECT_EQ(pass.profile_rebuild_count(), after_initial_upload)
        << "a lane/near-range-only change must not rebuild the far-field table";
    EXPECT_TRUE(pass.has_profile());
    EXPECT_EQ(pass.dials().lane_size, 20000.0f);
    EXPECT_EQ(pass.dials().lane_contrast, 0.9f);
    EXPECT_EQ(pass.dials().near_range, 45000.0f);

    // g change: rebuilds.
    d.g = 0.2f;
    pass.set_dials(d);
    EXPECT_EQ(pass.profile_rebuild_count(), after_initial_upload + 1)
        << "a g change must rebuild the far-field table";
    EXPECT_TRUE(pass.has_profile());
    EXPECT_EQ(glGetError(), GL_NO_ERROR);

    // floor change: rebuilds again.
    d.floor = 0.1f;
    pass.set_dials(d);
    EXPECT_EQ(pass.profile_rebuild_count(), after_initial_upload + 2)
        << "a floor change must rebuild the far-field table";
    EXPECT_TRUE(pass.has_profile());
    EXPECT_EQ(glGetError(), GL_NO_ERROR);

    // Setting the SAME g/floor again must not rebuild.
    pass.set_dials(d);
    EXPECT_EQ(pass.profile_rebuild_count(), after_initial_upload + 2)
        << "re-setting identical dials must not rebuild";
}

TEST_F(SystemNebulaPassTest, SetDialsWithoutProfileNeverRebuilds) {
    renderer::SystemNebulaPass pass;
    EXPECT_FALSE(pass.has_profile());
    EXPECT_EQ(pass.profile_rebuild_count(), 0);

    renderer::SystemNebulaPass::Dials d = pass.dials();
    d.g = 0.1f;
    d.floor = 0.5f;
    pass.set_dials(d);
    EXPECT_FALSE(pass.has_profile())
        << "no profile to rebuild: set_dials must not create one";
    EXPECT_EQ(pass.profile_rebuild_count(), 0);
    EXPECT_EQ(pass.dials().g, 0.1f);
    EXPECT_EQ(pass.dials().floor, 0.5f);
}

TEST_F(SystemNebulaPassTest, SetProfileSyncsDialsFromLookParams) {
    // set_profile takes a LookParams with its own g/floor (per-system
    // overrides authored outside the dev-dial path); dials() must reflect
    // whatever the pass is actually rendering, or a stale dials() would
    // report the struct defaults and the next dev-key press would clobber
    // the authored look with a "no-op" step off the wrong baseline.
    renderer::SystemNebulaPass pass;
    renderer::atmosphere::LookParams look;
    look.g = 0.4f;
    look.floor = 0.05f;
    pass.set_profile(band_profile(), look);
    EXPECT_EQ(pass.dials().g, 0.4f);
    EXPECT_EQ(pass.dials().floor, 0.05f);
    const int after_initial_upload = pass.profile_rebuild_count();

    // A subsequent lane-contrast-only dial change must keep g/floor as
    // set_profile left them, and must not rebuild the far-field table.
    renderer::SystemNebulaPass::Dials d = pass.dials();
    d.lane_contrast = 0.9f;
    pass.set_dials(d);
    EXPECT_EQ(pass.dials().g, 0.4f);
    EXPECT_EQ(pass.dials().floor, 0.05f);
    EXPECT_EQ(pass.dials().lane_contrast, 0.9f);
    EXPECT_EQ(pass.profile_rebuild_count(), after_initial_upload)
        << "a lane-contrast-only change must not rebuild the far-field table";
}

TEST_F(SystemNebulaPassTest, RendersVisibleHazeLookingAtTheStar) {
    renderer::HdrTarget target;
    target.resize(64, 64);
    target.bind();
    glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
    glClearDepth(1.0);   // far plane everywhere: the sky branch of the shader
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f, 300000.0f, 0.0f);   // render-relative to the star
    cam.target = glm::vec3(0.0f);                  // looking at the star
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    cam.near = 1.0f;
    cam.far = 1.8e6f;
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());

    renderer::SystemNebulaPass pass;
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    pass.set_star(glm::vec3(0.0f));
    renderer::Lighting lighting;
    pass.render(cam, *pipeline, {}, lighting, target.color_texture(),
                target.depth_texture(), inv_vp, cam.eye, 0.0f);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);

    // The pass restores the caller's framebuffer: we are still on the target.
    GLint bound = 0;
    glGetIntegerv(GL_FRAMEBUFFER_BINDING, &bound);
    EXPECT_EQ(static_cast<GLuint>(bound), target.fbo());

    float px[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    glReadPixels(32, 32, 1, 1, GL_RGBA, GL_FLOAT, px);
    // Line of sight crosses the 60k-240k GU band twice (~13 optical depths
    // at k=2e-5 would be opaque, but the ray also dives into the star, so
    // just require a real, partial, finite haze).
    EXPECT_GT(px[3], 0.0f) << "haze drew nothing";
    EXPECT_LT(px[3], 1.0f) << "haze saturated to opaque";
    for (int c = 0; c < 3; ++c) {
        EXPECT_TRUE(std::isfinite(px[c])) << "channel " << c;
        EXPECT_GE(px[c], 0.0f) << "channel " << c;
    }
    EXPECT_GT(px[0] + px[1] + px[2], 0.0f) << "haze has no colour";
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
}

namespace {

// A clump-only scene on a fresh pass, centre pixel read back.
renderer::NebulaVolume test_clump() {
    renderer::NebulaVolume v;
    v.spheres = {glm::vec4(0.0f, 5000.0f, 0.0f, 3000.0f)};
    v.rgb = glm::vec3(0.5f, 0.6f, 0.9f);
    v.visibility = 500.0f;
    v.fbm = glm::vec3(0.001f, 3.0f, 0.2f);
    v.seed = glm::vec3(1.0f, 2.0f, 3.0f);
    return v;
}

scenegraph::Camera looking_down_y(float near_gu = 1.0f) {
    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f);
    cam.target = glm::vec3(0.0f, 1.0f, 0.0f);
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    cam.near = near_gu;
    cam.far = 1.8e6f;
    return cam;
}

// `size` 68 gives a 17x17 quarter-res march whose centre texel's ray is
// EXACTLY the view axis (64 -> 16x16 has no centre texel): needed when the
// thing under test subtends less than one low-res texel.
glm::vec4 render_centre(renderer::Pipeline& pipeline, renderer::SystemNebulaPass& pass,
                        const scenegraph::Camera& cam,
                        const std::vector<renderer::NebulaVolume>& vols,
                        double clear_depth = 1.0, int size = 64) {
    renderer::HdrTarget target;
    target.resize(size, size);
    target.bind();
    glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
    glClearDepth(clear_depth);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());
    renderer::Lighting lighting;
    pass.render(cam, pipeline, vols, lighting, target.color_texture(),
                target.depth_texture(), inv_vp, cam.eye, 0.0f);
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
    float px[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    glReadPixels(size / 2, size / 2, 1, 1, GL_RGBA, GL_FLOAT, px);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    return glm::vec4(px[0], px[1], px[2], px[3]);
}

// Window-space depth of the point `dist` GU down the camera's view axis.
double depth_at(const scenegraph::Camera& cam, float dist) {
    const glm::vec3 fwd = glm::normalize(cam.target - cam.eye);
    const glm::vec4 c = cam.proj_matrix() * cam.view_matrix()
                        * glm::vec4(cam.eye + fwd * dist, 1.0f);
    return 0.5 * (c.z / c.w) + 0.5;
}

// Floor-only lighting: the clump sub-march is energy-conserving, so
// lit = floor * rgb * (1 - T) per channel and colour / alpha is exactly
// floor * clump rgb (2%: half-float target).
void expect_floor_only(const glm::vec4& px, const renderer::NebulaVolume& v, float floor) {
    ASSERT_GT(px.a, 0.01f) << "clump drew nothing";
    for (int c = 0; c < 3; ++c)
        EXPECT_NEAR(px[c] / px.a, floor * v.rgb[c], 0.02f * floor * v.rgb[c])
            << "channel " << c;
}

}  // namespace

// A sunless set: the host tells the pass there is no star, so the clump is
// lit by the emissive floor alone -- never by a star left over from the
// previous set.
// The haze lanes are noise read from the baked lattice texture: with the
// lattice bound and sampled, the lanes vary across the view, so the ratio of
// a lanes-on frame to a lanes-off frame is not one constant. (An unbound
// lattice reads 0 everywhere: the ratio would be a single constant.) A depth
// plane 15,000 GU out, inside the near range, stands in for a hull: the
// shader then skips the far field, whose sky lanes do not use the lattice,
// and every pixel is the lanes-modulated near march alone.
TEST_F(SystemNebulaPassTest, LanesVaryAcrossTheView) {
    auto render_with_contrast = [&](float contrast) {
        scenegraph::Camera cam;
        cam.eye = glm::vec3(0.0f, 130000.0f, 0.0f);   // inside the dense band
        cam.target = glm::vec3(100000.0f, 130000.0f, 0.0f);
        cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
        cam.aspect = 1.0f;
        cam.near = 1.0f;
        cam.far = 1.8e6f;
        const glm::vec4 clip = cam.proj_matrix() * glm::vec4(0.0f, 0.0f, -15000.0f, 1.0f);
        renderer::HdrTarget target;
        target.resize(64, 64);
        target.bind();
        glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
        glClearDepth(0.5 * clip.z / clip.w + 0.5);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        glClearDepth(1.0);
        const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());
        renderer::SystemNebulaPass pass;
        pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
        pass.set_star(glm::vec3(0.0f));
        renderer::SystemNebulaPass::Dials d = pass.dials();
        d.lane_contrast = contrast;
        d.lane_size = 2000.0f;   // several lane cells across the near field
        pass.set_dials(d);
        renderer::Lighting lighting;
        pass.render(cam, *pipeline, {}, lighting, target.color_texture(),
                    target.depth_texture(), inv_vp, cam.eye, 0.0f);
        std::vector<float> px(64 * 64 * 4);
        glReadPixels(0, 0, 64, 64, GL_RGBA, GL_FLOAT, px.data());
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        return px;
    };
    const std::vector<float> flat = render_with_contrast(0.0f);
    const std::vector<float> lanes = render_with_contrast(1.0f);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    float lo = 1e30f, hi = -1e30f;
    for (int i = 0; i < 64 * 64; ++i) {
        const float a = flat[i * 4 + 3], b = lanes[i * 4 + 3];
        ASSERT_TRUE(std::isfinite(b));
        if (a < 1e-4f) continue;
        lo = std::min(lo, b / a);
        hi = std::max(hi, b / a);
    }
    ASSERT_LT(lo, 1e29f) << "premise: the lanes-off frame drew haze";
    EXPECT_GT(hi - lo, 0.2f) << "the lanes do not vary across the view";
}

TEST_F(SystemNebulaPassTest, NoStarLightsClumpsByTheFloorOnly) {
    const auto v = test_clump();
    const auto cam = looking_down_y();

    renderer::SystemNebulaPass lit_pass;
    lit_pass.set_star(glm::vec3(0.0f, 50000.0f, 0.0f));   // ahead: strong forward scatter
    const glm::vec4 lit = render_centre(*pipeline, lit_pass, cam, {v});
    ASSERT_GT(lit.a, 0.01f);
    EXPECT_GT(lit.r / lit.a, 0.03f * v.rgb.r * 2.0f) << "a star must light the clump";

    renderer::SystemNebulaPass pass;
    pass.set_star(glm::vec3(0.0f, 50000.0f, 0.0f));
    pass.clear_star();
    EXPECT_FALSE(pass.has_star());
    expect_floor_only(render_centre(*pipeline, pass, cam, {v}), v, pass.dials().floor);
}

TEST_F(SystemNebulaPassTest, ClearProfileForgetsTheStar) {
    const auto v = test_clump();
    renderer::SystemNebulaPass pass;
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    pass.set_star(glm::vec3(0.0f, 50000.0f, 0.0f));
    pass.clear_profile();
    EXPECT_FALSE(pass.has_star());
    expect_floor_only(render_centre(*pipeline, pass, looking_down_y(), {v}), v,
                      pass.dials().floor);
}

// The haze is star-CENTRED: with a profile but no star there is nowhere to
// put it, so nothing draws (rather than a haze centred on a stale point).
TEST_F(SystemNebulaPassTest, ProfileWithoutAStarDrawsNoHaze) {
    renderer::SystemNebulaPass pass;
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    scenegraph::Camera cam = looking_down_y();
    cam.eye = glm::vec3(0.0f, 300000.0f, 0.0f);
    cam.target = glm::vec3(0.0f);
    const glm::vec4 px = render_centre(*pipeline, pass, cam, {});
    EXPECT_EQ(px.a, 0.0f);
}

// frame()'s nebula block, as a pure decision (no GL). The wake trail used to
// draw only inside the legacy branch, so under the system pass it vanished.
TEST(SystemNebulaDrawPlan, WakeDrawsAfterEitherBranchUnderTheVolumetricGate) {
    using renderer::plan_nebula_draws;
    // volumetric + profile: the system pass, and the wake over it
    auto p = plan_nebula_draws(/*volumetric=*/true, /*has_profile=*/true,
                               /*have_volumes=*/false, /*have_wake=*/true);
    EXPECT_TRUE(p.system);
    EXPECT_FALSE(p.legacy);
    EXPECT_TRUE(p.wake) << "wake missing under the system nebula pass";

    // local volumes alone also take the system pass (MetaNebula density bump)
    p = plan_nebula_draws(true, false, true, true);
    EXPECT_TRUE(p.system);
    EXPECT_FALSE(p.legacy);
    EXPECT_TRUE(p.wake);
    // nothing to draw => no branch => no wake
    p = plan_nebula_draws(true, false, false, true);
    EXPECT_FALSE(p.system);
    EXPECT_FALSE(p.legacy);
    EXPECT_FALSE(p.wake);
    // setting off: faithful pass, never the wake, never the system pass
    p = plan_nebula_draws(false, true, true, true);
    EXPECT_FALSE(p.system);
    EXPECT_TRUE(p.legacy);
    EXPECT_FALSE(p.wake);
    // nothing to wake
    p = plan_nebula_draws(true, true, true, false);
    EXPECT_TRUE(p.system);
    EXPECT_FALSE(p.wake);
}

// Production (no --developer) draws the system pass: the plan has no
// developer input any more, only the Volumetric Nebulae setting.
TEST(SystemNebulaDrawPlan, SystemDrawsWithoutDeveloper) {
    auto p = renderer::plan_nebula_draws(true, true, true, false);
    EXPECT_TRUE(p.system);
    EXPECT_FALSE(p.legacy);
}

// Every MetaNebula volume is a union of up to 4 spheres (as gameplay
// concealment, nebula_density._sphere_union_falloff, reads it) -- not just
// its first.
TEST_F(SystemNebulaPassTest, ClumpSecondSphereOnTheRayRenders) {
    renderer::NebulaVolume v = test_clump();
    v.spheres = {glm::vec4(40000.0f, 5000.0f, 0.0f, 3000.0f),   // off the ray
                 glm::vec4(0.0f, 5000.0f, 0.0f, 3000.0f)};      // on it
    renderer::SystemNebulaPass pass;
    const glm::vec4 px = render_centre(*pipeline, pass, looking_down_y(), {v});
    EXPECT_GT(px.a, 0.05f) << "the clump's second sphere drew nothing";
}

// Clumps get their own sub-march over the ray-sphere interval: a 200 GU
// clump 60,000 GU out (twice the 30,000 GU near range, where the haze march
// ends) still renders.
TEST_F(SystemNebulaPassTest, SmallClumpBeyondTheNearRangeRenders) {
    renderer::NebulaVolume v = test_clump();
    v.spheres = {glm::vec4(0.0f, 60000.0f, 0.0f, 200.0f)};
    v.visibility = 145.0f;   // BC-scale extinction (Vesuvi 4)
    renderer::SystemNebulaPass pass;
    ASSERT_LT(pass.dials().near_range, 60000.0f);
    const glm::vec4 px = render_centre(*pipeline, pass, looking_down_y(), {v}, 1.0, 68);
    EXPECT_GT(px.a, 0.05f) << "a small clump beyond the near range vanished";
}

// ...and the sub-march stops at scene depth: a hull in front hides it.
TEST_F(SystemNebulaPassTest, ClumpBehindAHullIsHidden) {
    const auto v = test_clump();   // spans 2,000..8,000 GU down the axis
    const auto cam = looking_down_y(100.0f);
    renderer::SystemNebulaPass pass;
    const glm::vec4 px = render_centre(*pipeline, pass, cam, {v}, depth_at(cam, 1000.0f));
    EXPECT_LT(px.a, 1e-3f) << "clump drew through a nearer hull";
}

// ── The join on the code that runs ──────────────────────────────────────────
// nebula_atmosphere_test proves near + far == whole ray on the CPU; this
// proves the SHADER's near march + table lookup (sky) and finite-segment
// form (hull beyond the near range) agree with reference_march along the
// same ray. lane_contrast 0 makes the lanes exactly 1, and alpha only sees
// transmittance, so 1 - alpha must be the reference T.
namespace {
struct JoinCase {
    scenegraph::Camera cam;
    renderer::atmosphere::RadialProfile profile;
    float r0 = 0.0f, mu = 0.0f;
};

// Two geometries: FAR-dominated (outside the band, grazing it: nearly all
// the optical depth is in the table) and NEAR-dominated (inside the band:
// ~a quarter of it is in the 30,000 GU near march).
JoinCase join_case(glm::vec3 eye, glm::vec3 target, float k_sys) {
    JoinCase j;
    j.profile = band_profile();
    j.profile.k_sys = k_sys;                 // a partial veil, not ~opaque
    j.cam.eye = eye;                         // star at the origin
    j.cam.target = target;
    j.cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    j.cam.aspect = 1.0f;
    j.cam.near = 100.0f;                     // depth precision
    j.cam.far = 1.8e6f;
    const glm::vec3 dir = glm::normalize(j.cam.target - j.cam.eye);
    j.r0 = glm::length(j.cam.eye);
    j.mu = glm::dot(dir, j.cam.eye / j.r0);
    return j;
}

std::vector<JoinCase> join_cases() {
    return {join_case({0.0f, 300000.0f, 0.0f}, {150000.0f, 0.0f, 0.0f}, 2.0e-6f),
            join_case({0.0f, 130000.0f, 0.0f}, {100000.0f, 160000.0f, 0.0f}, 1.0e-5f)};
}

float shader_transmittance(renderer::Pipeline& pipeline, const JoinCase& j,
                           double clear_depth) {
    renderer::SystemNebulaPass pass;
    pass.set_profile(j.profile, renderer::atmosphere::LookParams{});
    pass.set_star(glm::vec3(0.0f));
    renderer::SystemNebulaPass::Dials d = pass.dials();
    d.lane_contrast = 0.0f;
    pass.set_dials(d);
    const glm::vec4 px = render_centre(pipeline, pass, j.cam, {}, clear_depth, 68);
    return 1.0f - px.a;
}
}  // namespace

TEST_F(SystemNebulaPassTest, JoinMatchesReferenceMarchOnTheSky) {
    for (const JoinCase& j : join_cases()) {
        const float t_ref = renderer::atmosphere::reference_march(
            j.profile, renderer::atmosphere::LookParams{}, j.r0, j.mu, INFINITY, 16384)
            .transmittance.x;
        ASSERT_GT(t_ref, 0.1f);
        ASSERT_LT(t_ref, 0.9f);
        const float t_gpu = shader_transmittance(*pipeline, j, 1.0);
        EXPECT_NEAR(t_gpu, t_ref, 0.03f * t_ref)
            << "sky from r0=" << j.r0 << ": near march + table != reference";
    }
}

TEST_F(SystemNebulaPassTest, JoinMatchesReferenceMarchToAHullBeyondTheNearRange) {
    const float hull = 200000.0f;   // well past the 30,000 GU near range
    for (const JoinCase& j : join_cases()) {
        const float t_ref = renderer::atmosphere::reference_march(
            j.profile, renderer::atmosphere::LookParams{}, j.r0, j.mu, hull, 16384)
            .transmittance.x;
        ASSERT_GT(t_ref, 0.1f);
        ASSERT_LT(t_ref, 0.95f);
        const float t_gpu = shader_transmittance(*pipeline, j, depth_at(j.cam, hull));
        EXPECT_NEAR(t_gpu, t_ref, 0.03f * t_ref)
            << "hull from r0=" << j.r0 << ": near march + finite table segment != reference";
    }
}

// ── Lightning flashes light the cloud (Part B, 2026-09-30 brief) ───────────
namespace {

renderer::GodrayFlash ahead_flash(float intensity = 4.0f) {
    renderer::GodrayFlash f;
    f.dir = glm::vec3(0.0f, 1.0f, 0.0f);   // toward the flash: straight ahead
    f.intensity = intensity;
    f.color = glm::vec3(1.0f, 1.0f, 1.0f);
    return f;
}

scenegraph::Camera looking_at_star_from_band() {
    scenegraph::Camera cam = looking_down_y();
    cam.eye = glm::vec3(0.0f, -150000.0f, 0.0f);   // inside the 120k-240k band
    cam.target = glm::vec3(0.0f);                   // looking +Y, at the star
    return cam;
}

}  // namespace

TEST_F(SystemNebulaPassTest, FlashBrightensTheClump) {
    const auto v = test_clump();
    renderer::SystemNebulaPass dark;
    const glm::vec4 before = render_centre(*pipeline, dark, looking_down_y(), {v});
    ASSERT_GT(before.a, 0.01f);

    renderer::SystemNebulaPass lit;
    lit.set_flashes({ahead_flash()});
    EXPECT_EQ(lit.flash_count(), 1);
    const glm::vec4 after = render_centre(*pipeline, lit, looking_down_y(), {v});
    EXPECT_GT(after.r + after.g + after.b, 1.5f * (before.r + before.g + before.b))
        << "a flash must light the clump sub-march";
    EXPECT_FLOAT_EQ(after.a, before.a) << "a flash lights, it adds no density";
}

TEST_F(SystemNebulaPassTest, FlashBrightensTheHaze) {
    renderer::SystemNebulaPass dark;
    dark.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    dark.set_star(glm::vec3(0.0f));
    const glm::vec4 before = render_centre(*pipeline, dark, looking_at_star_from_band(), {});
    ASSERT_GT(before.a, 0.0f);

    renderer::SystemNebulaPass lit;
    lit.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    lit.set_star(glm::vec3(0.0f));
    lit.set_flashes({ahead_flash()});
    const glm::vec4 after = render_centre(*pipeline, lit, looking_at_star_from_band(), {});
    EXPECT_GT(after.r + after.g + after.b, before.r + before.g + before.b)
        << "a flash must light the haze near-march";
}

TEST_F(SystemNebulaPassTest, ZeroFlashesRenderIdenticallyToNone) {
    const auto v = test_clump();
    renderer::SystemNebulaPass fresh;
    fresh.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    fresh.set_star(glm::vec3(0.0f));
    const glm::vec4 ref = render_centre(*pipeline, fresh, looking_at_star_from_band(), {v});

    renderer::SystemNebulaPass cleared;
    cleared.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    cleared.set_star(glm::vec3(0.0f));
    cleared.set_flashes({ahead_flash()});
    cleared.set_flashes({});
    EXPECT_EQ(cleared.flash_count(), 0);
    const glm::vec4 px = render_centre(*pipeline, cleared, looking_at_star_from_band(), {v});
    for (int c = 0; c < 4; ++c) EXPECT_EQ(px[c], ref[c]) << "channel " << c;
}

TEST_F(SystemNebulaPassTest, FlashesCappedAtFourAndClearedWithTheProfile) {
    renderer::SystemNebulaPass pass;
    pass.set_flashes(std::vector<renderer::GodrayFlash>(6, ahead_flash()));
    EXPECT_EQ(pass.flash_count(), 4);
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    pass.clear_profile();
    EXPECT_EQ(pass.flash_count(), 0);
}

// ── No temporal history (2026-10-19) ─────────────────────────────────────────
// The pass used to blend 90% of the previous frame's cloud, reprojected from a
// single assumed depth with no rejection. Turning the camera smeared the haze
// across the screen and moving hulls left trails (Mark, live, Vesuvi and the
// Belaruz dust cloud; history off showed no shimmer, so it was removed). A
// frame must depend on its own view only.
namespace {

std::vector<float> render_haze_frame(renderer::Pipeline& pipeline,
                                     renderer::SystemNebulaPass& pass,
                                     const scenegraph::Camera& cam, int size = 64) {
    renderer::HdrTarget target;
    target.resize(size, size);
    target.bind();
    glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
    glClearDepth(1.0);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());
    renderer::Lighting lighting;
    pass.render(cam, pipeline, {}, lighting, target.color_texture(),
                target.depth_texture(), inv_vp, cam.eye, 0.0f);
    EXPECT_EQ(glGetError(), GL_NO_ERROR);
    std::vector<float> px(static_cast<std::size_t>(size) * size * 4);
    glReadPixels(0, 0, size, size, GL_RGBA, GL_FLOAT, px.data());
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    return px;
}

scenegraph::Camera haze_camera(const glm::vec3& target) {
    scenegraph::Camera cam;
    cam.eye = glm::vec3(0.0f, 300000.0f, 0.0f);   // render-relative to the star
    cam.target = target;
    cam.up = glm::vec3(0.0f, 0.0f, 1.0f);
    cam.aspect = 1.0f;
    cam.near = 1.0f;
    cam.far = 1.8e6f;
    return cam;
}

}  // namespace

TEST_F(SystemNebulaPassTest, TurningTheCameraLeavesNoTrailOfTheLastView) {
    // Looking at the star, then turned so the star sits off-centre: a strong
    // gradient that a carried-over history would drag along. The eye does not
    // move, so the old per-frame reset (camera travel) never fired.
    const auto a = haze_camera(glm::vec3(0.0f));
    const auto b = haze_camera(glm::vec3(60000.0f, 0.0f, 20000.0f));

    renderer::SystemNebulaPass turned;
    turned.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    turned.set_star(glm::vec3(0.0f));
    render_haze_frame(*pipeline, turned, a);
    render_haze_frame(*pipeline, turned, a);
    const auto after_turn = render_haze_frame(*pipeline, turned, b);

    renderer::SystemNebulaPass fresh;   // never saw view a
    fresh.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    fresh.set_star(glm::vec3(0.0f));
    const auto only_b = render_haze_frame(*pipeline, fresh, b);

    float worst = 0.0f, scale = 0.0f;
    for (std::size_t i = 0; i < only_b.size(); ++i) {
        worst = std::max(worst, std::fabs(after_turn[i] - only_b[i]));
        scale = std::max(scale, std::fabs(only_b[i]));
    }
    ASSERT_GT(scale, 0.0f) << "precondition: the haze must show";
    // Same view, same time, same dither: identical but for nothing.
    EXPECT_LE(worst, 1e-6f * std::max(1.0f, scale))
        << "the frame after the turn still carries the previous view";
}

// Render thread (spec 6.3, plan Task 6): render() reads what main set through
// a DrawState the frame packet carries, never the pass's main-side fields.
TEST_F(SystemNebulaPassTest, DrawStateCarriesWhatMainSet) {
    renderer::SystemNebulaPass pass;
    renderer::SystemNebulaDrawState ds = pass.draw_state();
    EXPECT_FALSE(ds.has_profile);
    EXPECT_FALSE(ds.has_star);
    pass.set_profile(band_profile(), renderer::atmosphere::LookParams{});
    pass.set_star(glm::vec3(1.0f, 2.0f, 3.0f));
    renderer::GodrayFlash f;
    f.dir = glm::vec3(0.0f, 1.0f, 0.0f);
    pass.set_flashes(std::vector<renderer::GodrayFlash>(6, f));
    renderer::SystemNebulaPass::Dials d = pass.dials();
    d.lane_size = 1234.0f;
    pass.set_dials(d);
    ds = pass.draw_state();
    EXPECT_TRUE(ds.has_profile);
    EXPECT_TRUE(ds.has_star);
    EXPECT_EQ(ds.star, glm::vec3(1.0f, 2.0f, 3.0f));
    EXPECT_EQ(ds.flashes.size(), 4u) << "capped like set_flashes";
    EXPECT_EQ(ds.dials.lane_size, 1234.0f);
    EXPECT_EQ(ds.k_sys, band_profile().k_sys);
    EXPECT_EQ(ds.cloud_rgb, band_profile().cloud_rgb);
    EXPECT_EQ(ds.look.g, pass.dials().g);

    // A state with no star draws no haze even though the pass has one.
    renderer::SystemNebulaDrawState no_star = ds;
    no_star.has_star = false;
    renderer::HdrTarget hdr;
    hdr.resize(32, 32);
    hdr.bind();
    glClearColor(0, 0, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    scenegraph::Camera cam;
    const glm::mat4 inv_vp = glm::inverse(cam.proj_matrix() * cam.view_matrix());
    pass.render(no_star, cam, *pipeline, {}, renderer::Lighting{}, hdr.color_texture(),
                hdr.depth_texture(), inv_vp, cam.eye, 0.0f);
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}
