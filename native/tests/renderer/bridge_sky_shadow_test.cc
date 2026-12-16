// native/tests/renderer/bridge_sky_shadow_test.cc
//
// The bridge's overhead shadow (spec
// docs/superpowers/specs/2026-12-16-bridge-overhead-shadow-design.md): the
// pure helpers behind BridgePass's top-down depth maps -- the hand-written
// projection, the head-clearance rule and the box check -- and the tuning
// values Mark approved (suite BridgeSkyShadow, no GL); then the maps
// themselves, drawn through BridgePass::render over a synthetic room and read
// back (suite BridgeSkyShadowFrame; every test skips cleanly when no GL
// context is available).
#include <gtest/gtest.h>
#include <glad/glad.h>

#include "bridge_test_room.h"

#include <renderer/bridge_lighting_tuning.h>
#include <renderer/bridge_pass.h>
#include <renderer/bridge_quality.h>
#include <renderer/bridge_sky_shadow.h>
#include <renderer/frame.h>
#include <renderer/hdr_target.h>
#include <renderer/pipeline.h>
#include <renderer/window.h>
#include <scenegraph/camera.h>
#include <scenegraph/instance.h>
#include <scenegraph/world.h>

#include <assets/material.h>
#include <assets/mesh.h>
#include <assets/model.h>

#include <glm/glm.hpp>
#include <glm/gtc/matrix_transform.hpp>

#include <algorithm>
#include <cstddef>
#include <iterator>
#include <limits>
#include <memory>
#include <stdexcept>
#include <utility>
#include <vector>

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

// ── The maps, drawn ─────────────────────────────────────────────────────────

constexpr int kWin = 256;

// The room: mesh 0 a 400x400 floor at z = 0, mesh 1 a 60x60x40 box standing on
// it at the origin, mesh 2 a 400x400 ceiling slab at z = 200 facing down.
// `with_cpu` keeps the CPU mesh data, as an interior load does: the pass
// bounds the room from it. Without it the room has no real box.
std::unique_ptr<assets::Model> make_room(bool with_cpu) {
    using bridge_test_room::append_quad;
    auto m = std::make_unique<assets::Model>();
    constexpr float L = 200.0f, B = 30.0f, H = 40.0f, C = 200.0f;
    const glm::ivec2 no_uv(-1, -1);
    assets::MeshCpu floor_cpu, box_cpu, ceil_cpu;
    const glm::vec3 floor_c[4] = {{-L, -L, 0}, {L, -L, 0}, {L, L, 0}, {-L, L, 0}};
    append_quad(floor_cpu, floor_c, {0, 0, 1}, no_uv);
    const glm::vec3 top_c[4] = {{-B, -B, H}, {B, -B, H}, {B, B, H}, {-B, B, H}};
    const glm::vec3 xp_c[4] = {{B, -B, 0}, {B, B, 0}, {B, B, H}, {B, -B, H}};
    const glm::vec3 xn_c[4] = {{-B, -B, 0}, {-B, B, 0}, {-B, B, H}, {-B, -B, H}};
    const glm::vec3 yp_c[4] = {{-B, B, 0}, {B, B, 0}, {B, B, H}, {-B, B, H}};
    const glm::vec3 yn_c[4] = {{-B, -B, 0}, {B, -B, 0}, {B, -B, H}, {-B, -B, H}};
    append_quad(box_cpu, top_c, {0, 0, 1}, no_uv);
    append_quad(box_cpu, xp_c, {1, 0, 0}, no_uv);
    append_quad(box_cpu, xn_c, {-1, 0, 0}, no_uv);
    append_quad(box_cpu, yp_c, {0, 1, 0}, no_uv);
    append_quad(box_cpu, yn_c, {0, -1, 0}, no_uv);
    const glm::vec3 ceil_c[4] = {{-L, -L, C}, {L, -L, C}, {L, L, C}, {-L, L, C}};
    append_quad(ceil_cpu, ceil_c, {0, 0, -1}, no_uv);
    for (assets::MeshCpu* cpu : {&floor_cpu, &box_cpu, &ceil_cpu}) {
        cpu->material_index = 0;
        cpu->node_index = 0;
        m->meshes.push_back(assets::upload_mesh(*cpu));
        if (with_cpu) m->meshes.back().set_cpu_data(*cpu);
    }
    m->materials.push_back(assets::Material{});
    assets::Node root;
    root.name = "root";
    root.parent_index = -1;
    root.local_transform = glm::mat4(1.0f);
    root.meshes = {0, 1, 2};
    m->nodes.push_back(std::move(root));
    m->root_node = 0;
    return m;
}

const glm::vec3 kBesideTheBox{40.0f, 0.0f, 0.0f};   // floor, 10 units from the box's +x side
const glm::vec3 kOpenFloor{180.0f, 0.0f, 0.0f};     // floor, 150 units from it
const glm::vec3 kSeatedEye{100.0f, -100.0f, 50.0f}; // the probe origin: z 50 over open floor

struct RoomImage {
    float beside_the_box = 0.0f;
    float open_floor = 0.0f;
};

class BridgeSkyShadowFrame : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window> w;
    std::unique_ptr<renderer::Pipeline> p;
    std::unique_ptr<renderer::BridgePass> pass;   // persists across frames
    std::unique_ptr<assets::Model> model;
    // A second static bridge instance (a small plate far from both patches),
    // drawn when `prop` is set, at `prop_offset`.
    std::unique_ptr<assets::Model> prop;
    glm::vec3 prop_offset{-150.0f, 150.0f, 0.0f};
    renderer::HdrTarget target;

    /// The room model's handle, as the test lookup reads it.
    unsigned long long room_handle() const {
        return static_cast<unsigned long long>(
            reinterpret_cast<scenegraph::ModelHandle>(model.get()));
    }

    static std::unique_ptr<assets::Model> make_prop() {
        auto m = std::make_unique<assets::Model>();
        assets::MeshCpu cpu;
        const glm::vec3 c[4] = {{-5, -5, 10}, {5, -5, 10}, {5, 5, 10}, {-5, 5, 10}};
        bridge_test_room::append_quad(cpu, c, {0, 0, 1}, glm::ivec2(-1, -1));
        cpu.material_index = 0;
        cpu.node_index = 0;
        m->meshes.push_back(assets::upload_mesh(cpu));
        m->meshes.back().set_cpu_data(cpu);
        m->materials.push_back(assets::Material{});
        assets::Node root;
        root.name = "root";
        root.parent_index = -1;
        root.local_transform = glm::mat4(1.0f);
        root.meshes = {0};
        m->nodes.push_back(std::move(root));
        m->root_node = 0;
        return m;
    }

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(kWin, kWin, "bridge-sky-shadow-test", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        p = std::make_unique<renderer::Pipeline>();
        pass = std::make_unique<renderer::BridgePass>();
        pass->set_ao_enabled(true);
        pass->set_ao_settings(renderer::ao_settings_for(renderer::BridgeQuality::Medium));
        pass->set_probe_origin(kSeatedEye);
        model = make_room(/*with_cpu=*/true);
    }

    // Looking down at the floor beside the box, both patches in view, the
    // ceiling slab above and behind the camera.
    static scenegraph::Camera room_camera() {
        scenegraph::Camera cam;
        cam.eye = {110.0f, -140.0f, 170.0f};
        cam.target = {110.0f, 0.0f, 0.0f};
        cam.up = {0.0f, 0.0f, 1.0f};
        cam.aspect = 1.0f;
        cam.near = 0.5f;
        cam.far = 2000.0f;
        return cam;
    }

    /// Mean luminance over a 9x9 block centred on the projection of
    /// `world_pt`; the whole block must be on screen.
    static float block_mean(const std::vector<float>& px, const scenegraph::Camera& cam,
                            const glm::vec3& world_pt) {
        const glm::vec4 clip = cam.proj_matrix() * cam.view_matrix() * glm::vec4(world_pt, 1.0f);
        EXPECT_GT(clip.w, 0.0f);
        const glm::vec2 ndc = glm::vec2(clip) / clip.w;
        const int cx = static_cast<int>((ndc.x * 0.5f + 0.5f) * static_cast<float>(kWin));
        const int cy = static_cast<int>((ndc.y * 0.5f + 0.5f) * static_cast<float>(kWin));
        if (cx < 4 || cy < 4 || cx + 4 >= kWin || cy + 4 >= kWin) {
            ADD_FAILURE() << "patch off screen at " << cx << ", " << cy;
            return -1.0f;
        }
        float sum = 0.0f;
        for (int y = cy - 4; y <= cy + 4; ++y)
            for (int x = cx - 4; x <= cx + 4; ++x) {
                const std::size_t i = (static_cast<std::size_t>(y) * kWin + x) * 4;
                sum += (px[i] + px[i + 1] + px[i + 2]) / 3.0f;
            }
        return sum / 81.0f;
    }

    /// One main-view frame of the room, moved by `offset`.
    RoomImage render_room(glm::vec3 offset = glm::vec3(0.0f)) {
        scenegraph::World world;
        auto iid = world.create_instance(
            reinterpret_cast<scenegraph::ModelHandle>(model.get()));
        world.set_world_transform(iid, glm::translate(glm::mat4(1.0f), offset));
        world.set_pass(iid, scenegraph::Pass::Bridge);
        if (prop) {
            auto pid = world.create_instance(
                reinterpret_cast<scenegraph::ModelHandle>(prop.get()));
            world.set_world_transform(pid, glm::translate(glm::mat4(1.0f), prop_offset));
            world.set_pass(pid, scenegraph::Pass::Bridge);
        }

        const scenegraph::Camera cam = room_camera();
        renderer::Lighting lighting;
        lighting.ambient = {0.6f, 0.6f, 0.6f};   // ambient only: no spot, no area light

        target.resize(kWin, kWin);
        target.bind();
        glViewport(0, 0, kWin, kWin);
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        pass->render(world, cam, *p, bridge_test_room::lookup_fn, lighting,
                     scenegraph::Pass::Bridge, 0);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));

        // The pass restores the caller's FBO and viewport.
        GLint fbo = 0;
        glGetIntegerv(GL_FRAMEBUFFER_BINDING, &fbo);
        EXPECT_EQ(static_cast<std::uint32_t>(fbo), target.fbo());
        GLint vp[4] = {0, 0, 0, 0};
        glGetIntegerv(GL_VIEWPORT, vp);
        EXPECT_EQ(vp[2], kWin);
        EXPECT_EQ(vp[3], kWin);

        std::vector<float> px(static_cast<std::size_t>(kWin) * kWin * 4);
        glReadPixels(0, 0, kWin, kWin, GL_RGBA, GL_FLOAT, px.data());
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        return {block_mean(px, cam, kBesideTheBox), block_mean(px, cam, kOpenFloor)};
    }

    /// The same frame with the overhead shadow switched off (the A/B view).
    RoomImage render_room_without_shadow() {
        pass->set_debug_view(renderer::BridgeDebugView::SkyShadowOff);
        const RoomImage img = render_room();
        pass->set_debug_view(renderer::BridgeDebugView::Off);
        return img;
    }
};

}  // namespace

// Measured: 0.766 of the unshadowed floor at 10 units from the 40-unit box.
TEST_F(BridgeSkyShadowFrame, ABoxDarkensTheFloorBesideIt) {
    const RoomImage with = render_room();
    const RoomImage without = render_room_without_shadow();
    ASSERT_GT(without.beside_the_box, 0.05f);
    EXPECT_LT(with.beside_the_box, without.beside_the_box * 0.95f)
        << "ratio " << with.beside_the_box / without.beside_the_box;
}

// The spike's first bug: the ceiling slab was in the shadow map, so the whole
// floor sat in its shadow. Measured: 1.000 of the unshadowed floor.
TEST_F(BridgeSkyShadowFrame, OpenFloorIsNotDarkenedByTheCeiling) {
    const RoomImage with = render_room();
    const RoomImage without = render_room_without_shadow();
    ASSERT_GT(without.open_floor, 0.05f);
    EXPECT_TRUE(pass->sky_shadow_valid());
    EXPECT_GT(with.open_floor, without.open_floor * 0.99f)
        << "ratio " << with.open_floor / without.open_floor;
    EXPECT_LT(with.open_floor, without.open_floor * 1.01f);
}

// Never on a timer (spec 5.2).
TEST_F(BridgeSkyShadowFrame, BuiltOnceOverManyFrames) {
    EXPECT_EQ(pass->sky_shadow_builds(), 0);
    for (int i = 0; i < 120; ++i) render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 1);
    EXPECT_TRUE(pass->sky_shadow_valid());
}

TEST_F(BridgeSkyShadowFrame, MovingTheRoomRebuilds) {
    render_room();
    render_room();
    ASSERT_EQ(pass->sky_shadow_builds(), 1);
    render_room({5.0f, 0.0f, 0.0f});
    render_room({5.0f, 0.0f, 0.0f});
    EXPECT_EQ(pass->sky_shadow_builds(), 2);
    pass->invalidate_sky_shadow();
    render_room({5.0f, 0.0f, 0.0f});
    render_room({5.0f, 0.0f, 0.0f});
    EXPECT_EQ(pass->sky_shadow_builds(), 3);
}

// A model with no CPU geometry reports a box of +-1e5 around the eye: no map
// can be built over that, so the room gets no shadow at all.
TEST_F(BridgeSkyShadowFrame, NoCpuGeometryMeansNoShadow) {
    model = make_room(/*with_cpu=*/false);
    const RoomImage with = render_room();
    EXPECT_FALSE(pass->sky_shadow_valid());
    EXPECT_EQ(pass->sky_shadow_builds(), 0);
    const RoomImage without = render_room_without_shadow();
    ASSERT_GT(without.beside_the_box, 0.05f);
    EXPECT_EQ(with.beside_the_box, without.beside_the_box);
    EXPECT_EQ(pass->sky_shadow_builds(), 0);
}

// ── Strength and exclusions (spec 5.4) ──────────────────────────────────────

// Strength 0 is "off": the same frame as the A/B view, and no rebuild.
TEST_F(BridgeSkyShadowFrame, StrengthZeroMatchesOff) {
    render_room();
    ASSERT_EQ(pass->sky_shadow_builds(), 1);
    pass->set_sky_shadow(room_handle(), 0.0f, {});
    const RoomImage zero = render_room();
    const RoomImage without = render_room_without_shadow();
    ASSERT_GT(without.beside_the_box, 0.05f);
    EXPECT_EQ(zero.beside_the_box, without.beside_the_box);
    EXPECT_EQ(pass->sky_shadow_builds(), 1);
}

// Strength multiplies the darkening and never rebuilds the maps.
TEST_F(BridgeSkyShadowFrame, StrengthScalesTheDarkening) {
    const RoomImage one = render_room();
    pass->set_sky_shadow(room_handle(), 2.0f, {});
    const RoomImage two = render_room();
    pass->set_sky_shadow(room_handle(), 0.5f, {});
    const RoomImage half = render_room();
    ASSERT_GT(one.beside_the_box, 0.0f);
    EXPECT_LT(two.beside_the_box, one.beside_the_box * 0.98f);
    EXPECT_GT(half.beside_the_box, one.beside_the_box * 1.02f);
    EXPECT_EQ(pass->sky_shadow_builds(), 1);
    // Above the top of the range reads as the top.
    pass->set_sky_shadow(room_handle(), 50.0f, {});
    EXPECT_EQ(render_room().beside_the_box, two.beside_the_box);
    EXPECT_EQ(pass->sky_shadow_strength(), 2.0f);
    // clear: back to the header's strength.
    pass->clear_sky_shadow();
    EXPECT_EQ(render_room().beside_the_box, one.beside_the_box);
    EXPECT_EQ(pass->sky_shadow_builds(), 1);
}

TEST_F(BridgeSkyShadowFrame, AnExcludedMeshCastsNothing) {
    const RoomImage with = render_room();
    ASSERT_EQ(pass->sky_shadow_builds(), 1);
    pass->set_sky_shadow(room_handle(), 1.0f, {1, 1});   // the box, twice
    const RoomImage excluded = render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 2);
    const RoomImage without = render_room_without_shadow();
    ASSERT_GT(without.beside_the_box, 0.05f);
    EXPECT_GT(excluded.beside_the_box, without.beside_the_box * 0.99f)
        << "ratio " << excluded.beside_the_box / without.beside_the_box;
    EXPECT_LT(excluded.beside_the_box, without.beside_the_box * 1.01f);
    // The same set again (any order, any repeats) is not a change.
    pass->set_sky_shadow(room_handle(), 1.0f, {1});
    render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 2);
    // clear: the box casts again.
    pass->clear_sky_shadow();
    EXPECT_EQ(render_room().beside_the_box, with.beside_the_box);
    EXPECT_EQ(pass->sky_shadow_builds(), 3);
}

// An excluded floor still measures the floor: the head clearance, and so the
// ceiling cut, is unchanged, and the ceiling slab stays out of the map.
TEST_F(BridgeSkyShadowFrame, AnExcludedFloorStillMeasuresTheRoom) {
    const RoomImage with = render_room();
    pass->set_sky_shadow(room_handle(), 1.0f, {0});
    const RoomImage excluded = render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 2);
    // (Not bit-equal: the floor has left the map the filter reads. Measured
    // 1.0002. Were the floor skipped while measuring, no ceiling would be
    // found and the slab would shade the whole floor.)
    EXPECT_NEAR(excluded.beside_the_box, with.beside_the_box, with.beside_the_box * 0.01f);
    EXPECT_NEAR(excluded.open_floor, with.open_floor, with.open_floor * 0.01f);
}

TEST_F(BridgeSkyShadowFrame, OutOfRangeIndexIsIgnored) {
    const RoomImage with = render_room();
    pass->set_sky_shadow(room_handle(), 1.0f, {999, -3});
    const RoomImage stale = render_room();
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    EXPECT_TRUE(pass->sky_shadow_valid());
    EXPECT_EQ(stale.beside_the_box, with.beside_the_box);
    EXPECT_EQ(stale.open_floor, with.open_floor);
}

// Exclusions name ONE model: another model's mesh 1 still casts.
TEST_F(BridgeSkyShadowFrame, ExclusionsForAnotherModelAreIgnored) {
    const RoomImage with = render_room();
    pass->set_sky_shadow(room_handle() + 8, 1.0f, {1});
    EXPECT_EQ(render_room().beside_the_box, with.beside_the_box);
}

TEST_F(BridgeSkyShadowFrame, NonFiniteStrengthIsIgnored) {
    pass->set_sky_shadow(room_handle(), 0.5f, {});
    const RoomImage half = render_room();
    pass->set_sky_shadow(room_handle(), std::numeric_limits<float>::quiet_NaN(), {});
    EXPECT_EQ(pass->sky_shadow_strength(), 0.5f);
    pass->set_sky_shadow(room_handle(), std::numeric_limits<float>::infinity(), {});
    EXPECT_EQ(pass->sky_shadow_strength(), 0.5f);
    EXPECT_EQ(render_room().beside_the_box, half.beside_the_box);
    pass->set_sky_shadow(room_handle(), -4.0f, {});
    EXPECT_EQ(pass->sky_shadow_strength(), 0.0f);
}

// The maps draw every static bridge instance, so each one is an input.
TEST_F(BridgeSkyShadowFrame, ASecondStaticInstanceRebuilds) {
    render_room();
    render_room();
    ASSERT_EQ(pass->sky_shadow_builds(), 1);
    prop = make_prop();
    render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 2);
    for (int i = 0; i < 10; ++i) render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 2);
    prop_offset.x += 20.0f;                 // the prop moves, the room does not
    render_room();
    render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 3);
    prop.reset();                           // and goes
    render_room();
    render_room();
    EXPECT_EQ(pass->sky_shadow_builds(), 4);
}

// The pass frees its three maps and their framebuffer. A room with no CPU
// geometry makes everything else the pass owns but no shadow, so the names
// that appear with the first real room are the shadow's.
TEST_F(BridgeSkyShadowFrame, TheMapsAreFreedWithThePass) {
    auto live = [](bool textures) {
        std::vector<GLuint> out;
        for (GLuint n = 1; n < 512; ++n)
            if (textures ? glIsTexture(n) : glIsFramebuffer(n)) out.push_back(n);
        return out;
    };
    auto added = [](const std::vector<GLuint>& before, const std::vector<GLuint>& after) {
        std::vector<GLuint> out;
        std::set_difference(after.begin(), after.end(), before.begin(), before.end(),
                            std::back_inserter(out));
        return out;
    };
    auto real_room = std::move(model);
    model = make_room(/*with_cpu=*/false);
    render_room();
    ASSERT_EQ(pass->sky_shadow_builds(), 0);
    const auto tex0 = live(true), fbo0 = live(false);
    auto bare_room = std::move(model);
    model = std::move(real_room);
    render_room();
    ASSERT_EQ(pass->sky_shadow_builds(), 1);
    const auto tex = added(tex0, live(true)), fbo = added(fbo0, live(false));
    ASSERT_EQ(tex.size(), 3u);
    ASSERT_EQ(fbo.size(), 1u);
    pass.reset();
    for (GLuint t : tex) EXPECT_FALSE(glIsTexture(t)) << "texture " << t;
    EXPECT_FALSE(glIsFramebuffer(fbo[0]));
}
