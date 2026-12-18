// native/tests/renderer/bridge_pbr_frame_test.cc
//
// Bridge PBR shading through the real bridge.frag (spec
// 2026-10-08-bridge-emitters §9, plan 2026-10-09-bridge-pbr Task 4): material
// channels (map -> per-shape override -> default), normal maps on a
// derivative tangent frame, the A/B switch, the diffuse ceiling, comm sets on
// legacy shading, and the new debug views. Skips cleanly without a GL context.
// Fixture: as bridge_highlight_test.cc, with planar UVs on the corner.
#include <gtest/gtest.h>
#include <glad/glad.h>

#include "bridge_test_room.h"

#include <renderer/bloom_pass.h>
#include <renderer/bridge_pass.h>
#include <renderer/bridge_pbr.h>
#include <renderer/frame.h>
#include <renderer/hdr_target.h>
#include <renderer/pipeline.h>
#include <renderer/ray_trace.h>
#include <renderer/window.h>
#include <scenegraph/camera.h>
#include <scenegraph/instance.h>
#include <scenegraph/world.h>

#include <assets/material.h>
#include <assets/mesh.h>
#include <assets/model.h>
#include <assets/texture.h>

#include <glm/glm.hpp>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cmath>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <utility>
#include <vector>

namespace {

constexpr int kWin = 256;

using bridge_test_room::append_quad;
using bridge_test_room::lookup_fn;
using bridge_test_room::make_two_mesh_corner;
using bridge_test_room::solid_1x1;

// Floor z = 0 (x >= 0, normal +Z) and wall x = 0 (z >= 0, normal +X).
// with_uvs: floor uv = xy / 100, wall uv = yz / 100; else every uv is 0.
std::unique_ptr<assets::Model> make_corner(bool with_uvs) {
    auto m = std::make_unique<assets::Model>();
    constexpr float L = 300.0f;
    const glm::vec3 floor_c[4] = {{0, -L, 0}, {L, -L, 0}, {L, L, 0}, {0, L, 0}};
    const glm::vec3 wall_c[4]  = {{0, -L, 0}, {0, L, 0}, {0, L, L}, {0, -L, L}};
    assets::MeshCpu cpu;
    append_quad(cpu, floor_c, {0, 0, 1}, with_uvs ? glm::ivec2(0, 1) : glm::ivec2(-1));
    append_quad(cpu, wall_c, {1, 0, 0}, with_uvs ? glm::ivec2(1, 2) : glm::ivec2(-1));
    cpu.material_index = 0;
    cpu.node_index = 0;
    m->meshes.push_back(assets::upload_mesh(cpu));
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

// A one-bone "officer": a bright green panel standing at x = 5 in front of
// the wall (normal +X), fully weighted to an identity bone, so the skinned
// sub-pass draws it where it stands. Between the probe and the wall: if a
// capture ever included officers, the floor would reflect green.
std::unique_ptr<assets::Model> make_green_officer() {
    auto m = std::make_unique<assets::Model>();
    constexpr float L = 300.0f;
    const glm::vec3 c[4] = {{5, -L, 0}, {5, L, 0}, {5, L, L}, {5, -L, L}};
    assets::MeshCpu cpu;
    append_quad(cpu, c, {1, 0, 0}, glm::ivec2(1, 2));
    for (auto& v : cpu.vertices) {
        v.bone_indices = {0, 0, 0, 0};
        v.bone_weights = {255, 0, 0, 0};
    }
    cpu.material_index = 0;
    cpu.node_index = 0;
    m->meshes.push_back(assets::upload_mesh(cpu));
    m->textures.push_back(solid_1x1({0.0f, 1.0f, 0.0f, 1.0f}));
    assets::Material mat;
    mat.stages[static_cast<std::size_t>(assets::Material::StageSlot::Base)].texture_index = 0;
    m->materials.push_back(mat);
    assets::Bone bone;
    bone.name = "Bip01";
    m->skeleton.bones.push_back(bone);
    m->skeleton.root_bone_index = 0;
    assets::Node root;
    root.name = "root";
    root.parent_index = -1;
    root.local_transform = glm::mat4(1.0f);
    root.meshes = {0};
    m->nodes.push_back(std::move(root));
    m->root_node = 0;
    return m;
}

scenegraph::Camera corner_camera(int w, int h,
                                 glm::vec3 eye = {60.0f, 0.0f, 90.0f},
                                 glm::vec3 target = {25.0f, 0.0f, 0.0f}) {
    scenegraph::Camera cam;
    cam.eye = eye;
    cam.target = target;
    cam.up = {0.0f, 0.0f, 1.0f};
    cam.aspect = static_cast<float>(w) / static_cast<float>(h);
    cam.near = 0.5f;
    cam.far = 2000.0f;
    return cam;
}

class BridgePbrFrame : public ::testing::Test {
protected:
    // World point whose 9x9 screen block render_impl averages. The open floor
    // by default; the red-wall tests use the camera's target, (25, 0, 0),
    // where the mirror direction (-35, 0, 90) runs back into the x = 0 wall
    // (from (70, 0, 0) it would run up into the empty, black, sky).
    glm::vec3 sample_ = {70.0f, 0.0f, 0.0f};
    // The view render_impl draws from (corner_camera's defaults).
    glm::vec3 eye_ = {60.0f, 0.0f, 90.0f};
    glm::vec3 target_ = {25.0f, 0.0f, 0.0f};
    int floor_mesh = 0;
    std::unique_ptr<renderer::Window> w;
    std::unique_ptr<renderer::Pipeline> p;
    std::unique_ptr<renderer::BridgePass> pass;
    std::unique_ptr<assets::Model> model;
    std::unique_ptr<assets::Model> officer;   // optional skinned instance
    renderer::HdrTarget target;

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(kWin, kWin, "bridge-pbr-frame-test", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        p = std::make_unique<renderer::Pipeline>();
        pass = std::make_unique<renderer::BridgePass>();
        pass->set_ao_enabled(false);
        // Every queued probe captures inside one render() (test seam): the
        // tests below that are not about the time-slicing read a reflection
        // from the very render that captured it. The scheduler tests set 1.
        pass->set_probe_steps_per_frame(0);
        // Green shown (spec 2026-10-17 §4.2): with no state given the pass
        // reflects nothing, so every test that reads a reflection needs one.
        // The base snaps in as soon as it lands; nothing else moves at dt 0.
        pass->set_probe_state(0, 0.0f);
        model = make_corner(/*with_uvs=*/true);
    }

    /// Render the floor until the capture queue drains (at most 500 frames);
    /// returns the frames rendered.
    int settle() {
        int n = 0;
        while (!pass->probes_settled() && n < 500) {
            render_floor();
            ++n;
        }
        return n;
    }

    /// Completed captures of every probe, by probe id.
    std::vector<int> completed() const {
        std::vector<int> v;
        for (int i = 0; i < pass->probe_count(); ++i)
            v.push_back(pass->probe_captures_completed(i));
        return v;
    }

    /// Give material `material_index` a solid-colour texture in `slot` (on
    /// the red-wall corner: 0 = the floor, 1 = the wall).
    void set_map_on(int material_index, assets::Material::StageSlot slot, glm::vec4 rgba) {
        model->textures.push_back(solid_1x1(rgba));
        model->materials[static_cast<std::size_t>(material_index)]
            .stages[static_cast<std::size_t>(slot)].texture_index =
            static_cast<int>(model->textures.size()) - 1;
    }
    /// Give the corner's material 0 (the floor) a solid-colour texture in `slot`.
    void set_map(assets::Material::StageSlot slot, glm::vec4 rgba) {
        set_map_on(0, slot, rgba);
    }
    void set_base(glm::vec4 rgba) { set_map(assets::Material::StageSlot::Base, rgba); }

    /// Mean RGB over a 9x9 block centred on the open floor, drawn as `draw_pass`
    /// filtered to `set_id` (0 = the main bridge view).
    glm::vec3 render_impl(const renderer::Lighting& lighting,
                          scenegraph::Pass draw_pass, std::uint32_t set_id) {
        scenegraph::World world;
        auto iid = world.create_instance(
            reinterpret_cast<scenegraph::ModelHandle>(model.get()));
        world.set_world_transform(iid, glm::mat4(1.0f));
        world.set_pass(iid, draw_pass);
        if (set_id != 0) world.set_comm_set_id(iid, set_id);
        if (officer) {
            auto oid = world.create_instance(
                reinterpret_cast<scenegraph::ModelHandle>(officer.get()));
            world.set_world_transform(oid, glm::mat4(1.0f));
            world.set_pass(oid, draw_pass);
            if (set_id != 0) world.set_comm_set_id(oid, set_id);
        }
        const scenegraph::Camera cam = corner_camera(kWin, kWin, eye_, target_);
        target.resize(kWin, kWin);
        target.bind();
        glViewport(0, 0, kWin, kWin);
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        pass->render(world, cam, *p, lookup_fn, lighting, draw_pass, set_id);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
        std::vector<float> px(static_cast<std::size_t>(kWin) * kWin * 4);
        glReadPixels(0, 0, kWin, kWin, GL_RGBA, GL_FLOAT, px.data());
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        const glm::vec4 clip = cam.proj_matrix() * cam.view_matrix() *
                               glm::vec4(sample_, 1.0f);
        const glm::vec2 ndc = glm::vec2(clip) / clip.w;
        const int cx = static_cast<int>((ndc.x * 0.5f + 0.5f) * kWin);
        const int cy = static_cast<int>((ndc.y * 0.5f + 0.5f) * kWin);
        // The whole block must be on screen: a sample point outside the view
        // would index outside `px` (it read the heap before it, or crashed).
        if (clip.w <= 0.0f || cx < 4 || cy < 4 || cx + 4 >= kWin || cy + 4 >= kWin) {
            ADD_FAILURE() << "sample point off screen: pixel " << cx << ", " << cy;
            return glm::vec3(-1.0f);
        }
        glm::vec3 sum(0.0f);
        int n = 0;
        for (int y = cy - 4; y <= cy + 4; ++y)
            for (int x = cx - 4; x <= cx + 4; ++x) {
                const std::size_t i = (static_cast<std::size_t>(y) * kWin + x) * 4;
                sum += glm::vec3(px[i], px[i + 1], px[i + 2]);
                ++n;
            }
        return sum / static_cast<float>(n);
    }

    static renderer::Lighting default_lighting() {
        renderer::Lighting lighting;
        lighting.ambient = {0.6f, 0.6f, 0.6f};
        return lighting;
    }
    glm::vec3 render_floor_with(const renderer::Lighting& lighting) {
        return render_impl(lighting, scenegraph::Pass::Bridge, 0);
    }
    glm::vec3 render_floor() { return render_floor_with(default_lighting()); }
    glm::vec3 render_as_comm_set() {
        return render_impl(default_lighting(), scenegraph::Pass::Comm, 7u);
    }

    unsigned long long handle() const {
        return reinterpret_cast<unsigned long long>(model.get());
    }

    /// The two-mesh corner: grey floor (mesh 0), bright red wall (mesh 1).
    void use_red_wall_corner(glm::vec3 wall = {1.0f, 0.0f, 0.0f}) {
        model = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, wall);
        floor_mesh = 0;
        sample_ = {25.0f, 0.0f, 0.0f};
    }
    void set_floor_override(float rough, float metal) {
        pass->set_material_overrides(handle(), {{floor_mesh, rough, metal}});
    }
};

}  // namespace

TEST_F(BridgePbrFrame, PbrIsOnByDefault) {
    EXPECT_TRUE(pass->pbr_enabled());
}

TEST_F(BridgePbrFrame, DefaultMaterialMatchesLegacyWithinFresnel) {
    set_base({0.6f, 0.5f, 0.4f, 1.0f});
    pass->set_pbr_enabled(false);
    const glm::vec3 legacy = render_floor();
    pass->set_pbr_enabled(true);
    const glm::vec3 pbr = render_floor();
    // (1 - F_schlick_rough) at F0 = 0.04, rough 1: 4% of the linear diffuse
    // at ANY angle, ~1.8% once encoded. Within 2.5% per channel (was 6%
    // while the weight was plain Schlick, which grew toward grazing).
    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(pbr[i], legacy[i], 0.025f * legacy[i] + 1e-3f) << i;
    }
    // ...but PBR really is a different path (the Fresnel loss is visible).
    EXPECT_LT(pbr.r, legacy.r);
}

TEST_F(BridgePbrFrame, MetalnessMapDarkensTheDiffuse) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 dielectric = render_floor();
    set_map(assets::Material::StageSlot::Orm, {1, 1, 1, 1});   // G rough 1, B metal 1
    const glm::vec3 metal = render_floor();   // no probe yet: a metal has ~no diffuse
    EXPECT_LT(metal.r, dielectric.r * 0.5f);
}

TEST_F(BridgePbrFrame, OverrideAppliesWhenThereIsNoMap) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 base = render_floor();
    pass->set_material_overrides(handle(), {{0, -1.0f, 1.0f}});   // metal 1 by override
    EXPECT_LT(render_floor().r, base.r * 0.5f);
    pass->clear_material_overrides();
    EXPECT_NEAR(render_floor().r, base.r, 1e-4f);
}

TEST_F(BridgePbrFrame, OverrideForAnotherModelDoesNotApply) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 base = render_floor();
    pass->set_material_overrides(handle() + 1, {{0, -1.0f, 1.0f}});
    EXPECT_NEAR(render_floor().r, base.r, 1e-4f);
}

TEST_F(BridgePbrFrame, MapBeatsOverride) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1, 1, 0, 1});   // B: map says dielectric
    const glm::vec3 by_map = render_floor();
    pass->set_material_overrides(handle(), {{0, -1.0f, 1.0f}});        // override says metal
    EXPECT_NEAR(render_floor().r, by_map.r, 1e-4f);
}

TEST_F(BridgePbrFrame, NormalMapChangesTheShading) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 flat = render_floor();
    // A tangent-space normal tilted hard sideways: the up-facing downlight
    // term drops.
    set_map(assets::Material::StageSlot::Bump, {1.0f, 0.5f, 0.5f, 1.0f});
    EXPECT_LT(render_floor().r, flat.r - 0.02f);
}

TEST_F(BridgePbrFrame, NormalMapOnAUvLessMeshIsHarmless) {
    model = make_corner(/*with_uvs=*/false);
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 no_map = render_floor();
    set_map(assets::Material::StageSlot::Bump, {1.0f, 0.5f, 0.5f, 1.0f});
    const glm::vec3 with_map = render_floor();
    for (int i = 0; i < 3; ++i) {
        EXPECT_TRUE(std::isfinite(with_map[i])) << i;
        EXPECT_NEAR(with_map[i], no_map[i], 1e-4f) << i;
    }
}

TEST_F(BridgePbrFrame, DiffuseNeverReachesBloomEvenWithPbr) {
    set_base({1, 1, 1, 1});
    renderer::Lighting bright;
    bright.ambient = glm::vec3(8.0f);
    const glm::vec3 c = render_floor_with(bright);
    EXPECT_LT(std::max(c.r, std::max(c.g, c.b)), renderer::kBloomThreshold);
}

TEST_F(BridgePbrFrame, CommSetAndOfficersDrawCleanWithPbrOn) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    render_as_comm_set();                     // comm set path: legacy shading, no GL error
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// Comm sets (another ship's room on the viewscreen) keep legacy shading even
// with PBR on: a metal map that blacks out the main bridge's floor leaves the
// comm set's floor exactly the legacy colour.
TEST_F(BridgePbrFrame, CommSetKeepsLegacyShading) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1, 1, 1, 1});   // G rough 1, B metal 1
    pass->set_pbr_enabled(false);
    const glm::vec3 legacy = render_floor();
    pass->set_pbr_enabled(true);
    const glm::vec3 comm = render_as_comm_set();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(comm[i], legacy[i], 1e-4f) << i;
}

TEST_F(BridgePbrFrame, DebugViewsDrawWithoutGlErrors) {
    for (int v = 6; v <= 11; ++v) {
        pass->set_debug_view(static_cast<renderer::BridgeDebugView>(v));
        render_floor();
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR)) << v;
    }
    pass->set_debug_view(renderer::BridgeDebugView::Off);
}

// Debug views 6/7 show the resolved channel: an override of roughness 0.5 and
// metalness 0.25 reads back as those greys (the HDR target is linear float).
TEST_F(BridgePbrFrame, RoughnessAndMetalnessViewsShowTheResolvedChannel) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    pass->set_material_overrides(handle(), {{0, 0.5f, 0.25f}});
    pass->set_debug_view(renderer::BridgeDebugView::Roughness);
    EXPECT_NEAR(render_floor().r, 0.5f, 1e-3f);
    pass->set_debug_view(renderer::BridgeDebugView::Metalness);
    EXPECT_NEAR(render_floor().r, 0.25f, 1e-3f);
    pass->clear_material_overrides();
    pass->set_debug_view(renderer::BridgeDebugView::Roughness);
    EXPECT_NEAR(render_floor().r, 1.0f, 1e-3f);   // default roughness 1
    pass->set_debug_view(renderer::BridgeDebugView::Off);
}

// The packed `_orm` map: roughness is its green channel, metalness its blue
// (R is occlusion: the OrmOcclusion tests below).
TEST_F(BridgePbrFrame, OrmMapDrivesRoughnessFromGreenAndMetalnessFromBlue) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {0.0f, 0.5f, 1.0f, 1.0f});
    pass->set_debug_view(renderer::BridgeDebugView::Roughness);
    EXPECT_NEAR(render_floor().r, 0.5f, 2.0f / 255.0f);
    pass->set_debug_view(renderer::BridgeDebugView::Metalness);
    EXPECT_NEAR(render_floor().r, 1.0f, 2.0f / 255.0f);
    pass->set_debug_view(renderer::BridgeDebugView::Off);
}

// ── `_orm` red: baked occlusion (spec 2026-12-14-bridge-orm-occlusion) ──────
// occ = mix(1, red, BridgeAoTuning::map_occlusion), on the PBR paths only.

// Red darkens the floor's diffuse; the dial at 0 switches it off exactly.
TEST_F(BridgePbrFrame, OrmOcclusionDarkensDiffuse) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 open = render_floor();
    set_map(assets::Material::StageSlot::Orm, {0.5f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 half = render_floor();
    EXPECT_GT(open.r, 0.1f);
    // Applied after the ceiling, in display space: about half.
    EXPECT_NEAR(half.r, open.r * 0.5f, 0.03f);
    renderer::BridgeAoTuning off;
    off.map_occlusion = 0.0f;
    pass->set_ao_tuning(off);
    const glm::vec3 dial0 = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_EQ(dial0[i], open[i]) << i;
}

// The anti-goal: with the dial at 0 a fully occluded (red 0) map draws
// exactly as an open (red 1) one.
TEST_F(BridgePbrFrame, OrmOcclusionDialAtZeroIgnoresABlackMap) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    renderer::BridgeAoTuning off;
    off.map_occlusion = 0.0f;
    pass->set_ao_tuning(off);
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 open = render_floor();
    set_map(assets::Material::StageSlot::Orm, {0.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 black = render_floor();
    EXPECT_GT(open.r, 0.1f);
    for (int i = 0; i < 3; ++i) EXPECT_EQ(black[i], open[i]) << i;
}

// Red at 1 (255) is today's picture at any dial value.
TEST_F(BridgePbrFrame, OrmOcclusionAtFullRedChangesNothing) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 dial1 = render_floor();
    renderer::BridgeAoTuning t;
    t.map_occlusion = 0.5f;
    pass->set_ao_tuning(t);
    const glm::vec3 dial_half = render_floor();
    t.map_occlusion = 0.0f;
    pass->set_ao_tuning(t);
    const glm::vec3 dial0 = render_floor();
    EXPECT_GT(dial1.r, 0.1f);
    for (int i = 0; i < 3; ++i) {
        EXPECT_EQ(dial_half[i], dial1[i]) << i;
        EXPECT_EQ(dial0[i], dial1[i]) << i;
    }
}

// A half-strength dial lands halfway: mix(1, red, dial).
TEST_F(BridgePbrFrame, OrmOcclusionDialScalesTheMap) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 open = render_floor();
    set_map(assets::Material::StageSlot::Orm, {0.0f, 1.0f, 0.0f, 1.0f});
    renderer::BridgeAoTuning t;
    t.map_occlusion = 0.5f;
    pass->set_ao_tuning(t);
    const glm::vec3 half = render_floor();
    EXPECT_GT(open.r, 0.1f);
    EXPECT_NEAR(half.r, open.r * 0.5f, 0.03f);
    t.map_occlusion = 1.0f;                     // as baked: red 0 is black
    pass->set_ao_tuning(t);
    EXPECT_LT(render_floor().r, 1e-3f);
}

// Red lowers the probe reflection on a smooth metal floor (specular
// occlusion). The floor is fully metal, so it has no diffuse: all that is
// read here is the reflection of the red wall. The probes are recaptured
// before each compared render, as in the capture test below.
TEST_F(BridgePbrFrame, OrmOcclusionLowersTheReflection) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    ASSERT_TRUE(pass->pbr_enabled());
    auto reflected = [&](float red) {
        set_map(assets::Material::StageSlot::Orm, {red, 0.05f, 1.0f, 1.0f});
        pass->request_probe_capture();
        return render_floor();
    };
    const glm::vec3 open = reflected(1.0f);
    const glm::vec3 occluded = reflected(0.3f);
    EXPECT_GT(open.r, 0.05f);
    EXPECT_GT(open.r, open.g * 1.5f);           // the floor shows the red wall
    EXPECT_LT(occluded.r, open.r * 0.8f);
    EXPECT_GT(occluded.r, 0.0f);
    // The dial at 0 gives the open reflection back exactly.
    renderer::BridgeAoTuning off;
    off.map_occlusion = 0.0f;
    pass->set_ao_tuning(off);
    const glm::vec3 dial0 = reflected(0.3f);
    for (int i = 0; i < 3; ++i) EXPECT_EQ(dial0[i], open[i]) << i;
}

// Emission is not occluded: with no received light the floor shows its
// emissive map alone, the same under a red-0 map as under a red-1 one.
TEST_F(BridgePbrFrame, OrmOcclusionNeverDarkensEmission) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Emissive, {0.5f, 0.5f, 0.5f, 1.0f});
    renderer::Lighting dark;
    dark.ambient = glm::vec3(0.0f);
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 open = render_floor_with(dark);
    set_map(assets::Material::StageSlot::Orm, {0.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 occluded = render_floor_with(dark);
    EXPECT_NEAR(open.r, 0.5f * renderer::kEmissiveScale, 3e-3f);
    for (int i = 0; i < 3; ++i) EXPECT_EQ(occluded[i], open[i]) << i;
    // And in a lit room the glow survives a fully occluded texel whole.
    const glm::vec3 lit = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(lit[i], open[i], 1e-5f) << i;
}

// An _orm map on a UV-less mesh is harmless: every uv is 0, so the whole
// mesh reads the map's one texel there. Finite, non-negative, not black,
// and the plain mix of that texel.
TEST_F(BridgePbrFrame, OrmOcclusionOnAUvLessMeshIsHarmless) {
    model = make_corner(/*with_uvs=*/false);
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 no_map = render_floor();
    set_map(assets::Material::StageSlot::Orm, {0.5f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 with_map = render_floor();
    EXPECT_GT(no_map.r, 0.1f);
    for (int i = 0; i < 3; ++i) {
        EXPECT_TRUE(std::isfinite(with_map[i])) << i;
        EXPECT_GT(with_map[i], 0.0f) << i;
        // G 1 / B 0 are the channel defaults, so only the occlusion differs.
        EXPECT_NEAR(with_map[i], no_map[i] * 0.5f, 0.03f) << i;
    }
}

// "AO Only" (debug view 3) shows the map's occlusion on the PBR path, and
// never on the legacy one.
TEST_F(BridgePbrFrame, AoOnlyViewShowsTheMapOcclusionOnThePbrPathOnly) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {0.5f, 1.0f, 0.0f, 1.0f});
    pass->set_debug_view(renderer::BridgeDebugView::AoOnly);
    EXPECT_NEAR(render_floor().r, 0.5f, 2.0f / 255.0f);   // screen-space AO is off: 1 x occ
    pass->set_pbr_enabled(false);
    EXPECT_EQ(render_floor().r, 1.0f);
    pass->set_pbr_enabled(true);
    pass->set_debug_view(renderer::BridgeDebugView::Off);
}

// Comm sets (legacy shading) never read the occlusion: a red-0 map leaves a
// comm set's floor exactly as a red-1 map does.
TEST_F(BridgePbrFrame, OrmOcclusionNeverReachesACommSet) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 open = render_as_comm_set();
    set_map(assets::Material::StageSlot::Orm, {0.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 occluded = render_as_comm_set();
    EXPECT_GT(open.r, 0.1f);
    for (int i = 0; i < 3; ++i) EXPECT_EQ(occluded[i], open[i]) << i;
}

// The probe CAPTURE path reads metalness from the ORM map's blue channel and
// occlusion from its red. The WALL carries the map and the smooth metal floor
// shows the wall only through the probe, recaptured before each compared
// render. Positive control: a fully metal wall (B 1) has no diffuse in the
// capture, so the reflected red drops; that is the capture branch being seen.
// Then a wall whose red is 0.5 reflects less than the same wall with red 1:
// the capture applies the map after its own ceiling, as the view does, so a
// reflected surface agrees with the surface itself. (The capture's roughness
// read feeds only the discarded specular of its spots/area lights, so it
// cannot show in a probe; nothing to test there.)
TEST_F(BridgePbrFrame, ProbeCaptureReadsMetalnessFromBlueAndOcclusionFromRed) {
    use_red_wall_corner();
    set_floor_override(/*rough=*/0.05f, /*metal=*/1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    ASSERT_TRUE(pass->pbr_enabled());
    auto reflected = [&](glm::vec4 wall_orm) {
        set_map_on(1, assets::Material::StageSlot::Orm, wall_orm);
        pass->request_probe_capture();
        return render_floor();
    };
    const glm::vec3 dielectric = reflected({1.0f, 0.5f, 0.0f, 1.0f});
    const glm::vec3 metal = reflected({1.0f, 0.5f, 1.0f, 1.0f});
    EXPECT_GT(dielectric.r, 0.05f);
    EXPECT_GT(dielectric.r, dielectric.g * 1.5f);   // the floor shows the red wall
    EXPECT_LT(metal.r, dielectric.r * 0.5f);        // a metal wall drops out of the probe
    const glm::vec3 bright_r = reflected({1.0f, 0.5f, 0.5f, 1.0f});
    const glm::vec3 dark_r = reflected({0.5f, 0.5f, 0.5f, 1.0f});
    EXPECT_LT(dark_r.r, bright_r.r * 0.8f);         // an occluded wall reflects less
    EXPECT_GT(dark_r.r, 0.01f);                     // and still some
}

// With no `_orm` map the white fallback on unit 5 is never read as a map:
// the channels fall to the per-shape override, then the defaults.
TEST_F(BridgePbrFrame, NoOrmMapUsesOverrideThenDefault) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    pass->set_debug_view(renderer::BridgeDebugView::Roughness);
    EXPECT_NEAR(render_floor().r, 1.0f, 1e-3f);    // default roughness 1
    pass->set_debug_view(renderer::BridgeDebugView::Metalness);
    EXPECT_NEAR(render_floor().r, 0.0f, 1e-3f);    // default metalness 0
    pass->set_material_overrides(handle(), {{0, 0.3f, 0.7f}});
    pass->set_debug_view(renderer::BridgeDebugView::Roughness);
    EXPECT_NEAR(render_floor().r, 0.3f, 1e-3f);
    pass->set_debug_view(renderer::BridgeDebugView::Metalness);
    EXPECT_NEAR(render_floor().r, 0.7f, 1e-3f);
    pass->set_debug_view(renderer::BridgeDebugView::Off);
}

// Units 1/5 are unbound when render() returns: the next pass never inherits
// a bridge map.
TEST_F(BridgePbrFrame, MapUnitsAreUnboundAfterRender) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Bump, {0.5f, 0.5f, 1.0f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1.0f, 0.5f, 0.0f, 1.0f});
    render_floor();
    for (GLenum unit : {GL_TEXTURE1, GL_TEXTURE5}) {
        glActiveTexture(unit);
        GLint bound = -1;
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
        EXPECT_EQ(bound, 0) << (unit - GL_TEXTURE0);
    }
    glActiveTexture(GL_TEXTURE0);
}

// ── Reflection probes (plan Task 6) ─────────────────────────────────────────

TEST_F(BridgePbrFrame, ASmoothMetalFloorReflectsTheRedWall) {
    use_red_wall_corner();
    set_floor_override(/*rough=*/0.05f, /*metal=*/1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_scales({1.0f, 1.0f, 1.0f, 1.0f, 1.0f});
    pass->request_probe_capture();
    const glm::vec3 c = render_floor();
    EXPECT_GT(c.r, c.g * 1.5f);                 // the floor shows red
    EXPECT_GT(c.r, 0.05f);
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

TEST_F(BridgePbrFrame, RoughFloorReflectsLessDistinctly) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    set_floor_override(0.05f, 1.0f);
    const glm::vec3 smooth = render_floor();
    set_floor_override(1.0f, 1.0f);
    const glm::vec3 rough = render_floor();
    EXPECT_GT(smooth.r - smooth.g, rough.r - rough.g);
}

// The state cross-fade (spec §4.2) runs in C++ on the bridge dt: green
// settled -> red; 0.25 s on, both bases contribute; 0.5 s on, only red.
TEST_F(BridgePbrFrame, StateChangeCrossFadesTheBases) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_scales({2.0f, 0.5f, 0.5f, 0.5f, 0.5f});          // green probe 4x brighter
    pass->request_probe_capture();
    const float green = render_floor().r;                            // every probe lands
    ASSERT_TRUE(pass->probes_settled());
    EXPECT_FLOAT_EQ(pass->base_weight(0), 1.0f);
    pass->set_probe_state(2, 0.0f);                                  // red: paused, no move
    EXPECT_FLOAT_EQ(pass->base_weight(0), 1.0f);
    EXPECT_NEAR(render_floor().r, green, 1e-4f);
    pass->set_probe_state(2, 0.25f);
    EXPECT_NEAR(pass->base_weight(0), 0.5f, 1e-5f);
    EXPECT_NEAR(pass->base_weight(2), 0.5f, 1e-5f);
    const float mid = render_floor().r;
    pass->set_probe_state(2, 0.25f);
    EXPECT_FLOAT_EQ(pass->base_weight(0), 0.0f);
    EXPECT_FLOAT_EQ(pass->base_weight(2), 1.0f);
    const float red = render_floor().r;
    EXPECT_GT(green, red);
    EXPECT_LT(mid, green - 1e-3f);
    EXPECT_GT(mid, red + 1e-3f);
    pass->set_probe_state(2, 1.0f);                                  // settled: stays
    EXPECT_NEAR(render_floor().r, red, 1e-5f);
}

// Spec §9.5: the probe holds a lit room CAPPED like the view (the diffuse
// ceiling, 0.88), so a reflection of lit surfaces never reaches bloom -- not
// even a white mirror (metal 1, F0 = 1) of a white room captured 40x too
// bright. Only emitters (none yet) may bloom through a reflection.
TEST_F(BridgePbrFrame, ReflectionOfALitRoomNeverReachesTheThreshold) {
    for (float scale : {1.0f, 40.0f}) {
        model = make_two_mesh_corner({1.0f, 1.0f, 1.0f}, {1.0f, 1.0f, 1.0f});
        floor_mesh = 0;
        sample_ = {25.0f, 0.0f, 0.0f};
        set_floor_override(0.05f, 1.0f);
        pass->set_probe_origin({60.0f, 0.0f, 40.0f});
        pass->set_probe_scales({scale, scale, scale, scale, scale});
        pass->request_probe_capture();
        const glm::vec3 c = render_floor();
        EXPECT_GT(c.r, 0.1f) << scale;           // it really reflects the room
        EXPECT_LT(std::max(c.r, std::max(c.g, c.b)), renderer::kBloomThreshold) << scale;
    }
}

// ...while specular itself stays UNCAPPED (spec §9.5): a spot's direct
// highlight on a smooth white metal floor goes past the bloom threshold.
// The spot sits on the camera's mirror ray about the sample point, (25,0,0):
// the eye is at +(35, 0, 90) from it, the spot at half that, mirrored in x.
TEST_F(BridgePbrFrame, ASpotHighlightOnSmoothMetalMayExceedTheThreshold) {
    model = make_two_mesh_corner({1.0f, 1.0f, 1.0f}, {1.0f, 0.0f, 0.0f});
    floor_mesh = 0;
    sample_ = {25.0f, 0.0f, 0.0f};
    set_floor_override(0.25f, 1.0f);             // no probe: only the spot lights it
    const glm::vec3 spot_pos{25.0f - 17.5f, 0.0f, 45.0f};
    pass->set_spots({{spot_pos, glm::normalize(sample_ - spot_pos),
                      std::cos(glm::radians(20.0f)), std::cos(glm::radians(30.0f)),
                      200.0f, glm::vec3(2000.0f)}});
    const glm::vec3 c = render_floor();
    EXPECT_GT(std::max(c.r, std::max(c.g, c.b)), renderer::kBloomThreshold);
}

TEST_F(BridgePbrFrame, NoCaptureMeansNoSpecularAndNoGlError) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_floor_override(0.05f, 1.0f);
    const glm::vec3 c = render_floor();          // u_has_probe = 0
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    // A metal floor with no probe has neither diffuse nor specular.
    EXPECT_LT(std::max(c.r, std::max(c.g, c.b)), 1e-3f);
}

// The captured room is sampled straight along R in debug view 9: the probe at
// (60, 0, 40) looking along the floor's mirror direction sees the red wall.
TEST_F(BridgePbrFrame, ProbeMirrorViewShowsTheCapture) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    pass->set_debug_view(renderer::BridgeDebugView::ProbeMirror);
    const glm::vec3 c = render_floor();
    pass->set_debug_view(renderer::BridgeDebugView::Off);
    EXPECT_GT(c.r, 0.05f);
    EXPECT_GT(c.r, c.g * 1.5f);
}

// The capture draws the room diffuse-only: the reflecting floor's own metal
// (black in the capture) and the viewscreen must not end up in the probe.
// A wall the capture saw RED stays red in the reflection after the wall's
// texture changes, until the next capture -- the probe is never per-frame.
TEST_F(BridgePbrFrame, ProbesAreNotRecapturedEveryFrame) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    const glm::vec3 first = render_floor();
    ASSERT_TRUE(pass->probes_settled());
    const std::vector<int> once = completed();
    for (int c : once) EXPECT_EQ(c, 1);
    // Repaint the wall blue in place (same model handle): no recapture --
    // no step runs at all once the queue is settled, at any step budget.
    model->textures[1] = solid_1x1({0.0f, 0.0f, 1.0f, 1.0f});
    const glm::vec3 again = render_floor();
    pass->set_probe_steps_per_frame(1);
    for (int i = 0; i < 20; ++i) render_floor();
    EXPECT_EQ(completed(), once);
    pass->set_probe_steps_per_frame(0);
    EXPECT_GT(again.r, again.b);
    EXPECT_NEAR(again.r, first.r, 1e-3f);
    pass->request_probe_capture();               // now it does
    const glm::vec3 after = render_floor();
    EXPECT_GT(after.b, after.r);
}

// A different bridge model (handle change) marks the probes dirty by itself.
TEST_F(BridgePbrFrame, ANewBridgeModelRecapturesTheProbes) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    EXPECT_GT(render_floor().r, 0.05f);
    auto old = std::move(model);                 // keep the old handle unique
    use_red_wall_corner({0.0f, 0.0f, 1.0f});
    set_floor_override(0.05f, 1.0f);
    const glm::vec3 c = render_floor();          // no request_probe_capture()
    EXPECT_GT(c.b, c.r * 1.5f);
}

// reset_probes() (mission swap) drops the captures: no specular until the
// next request.
TEST_F(BridgePbrFrame, ResetProbesDropsTheReflection) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    EXPECT_GT(render_floor().r, 0.05f);
    pass->reset_probes();
    // The array's probes go too, not just the request.
    for (int i = 0; i < pass->probe_count(); ++i) EXPECT_FALSE(pass->probe_valid(i)) << i;
    EXPECT_FALSE(pass->probes_valid());
    const glm::vec3 c = render_floor();
    EXPECT_LT(std::max(c.r, std::max(c.g, c.b)), 1e-3f);
    EXPECT_TRUE(pass->probes_settled());         // nothing queued until a request
}

// Units 7/8/9 (probe array, BRDF LUT) are unbound when render() returns.
TEST_F(BridgePbrFrame, ProbeUnitsAreUnboundAfterRender) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probes_valid());
    for (GLenum unit : {GL_TEXTURE7, GL_TEXTURE8}) {
        glActiveTexture(unit);
        GLint bound = -1;
        glGetIntegerv(GL_TEXTURE_BINDING_CUBE_MAP, &bound);
        EXPECT_EQ(bound, 0) << (unit - GL_TEXTURE0);
        glGetIntegerv(GL_TEXTURE_BINDING_CUBE_MAP_ARRAY, &bound);
        EXPECT_EQ(bound, 0) << (unit - GL_TEXTURE0);
    }
    glActiveTexture(GL_TEXTURE9);
    GLint lut = -1;
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &lut);
    EXPECT_EQ(lut, 0);
    glActiveTexture(GL_TEXTURE0);
}

// Comm sets keep legacy shading even once probes exist.
TEST_F(BridgePbrFrame, CommSetIgnoresTheProbes) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_pbr_enabled(false);
    const glm::vec3 legacy = render_floor();
    pass->set_pbr_enabled(true);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    render_floor();                              // captures
    const glm::vec3 comm = render_as_comm_set();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(comm[i], legacy[i], 1e-4f) << i;
}

// Cost of one capture of every probe (logged, not asserted).
TEST_F(BridgePbrFrame, CaptureCostIsLogged) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    render_floor();                              // warm: shaders, LUT
    pass->request_probe_capture();
    render_floor();                              // warm: probe allocation
    glFinish();
    const auto t0 = std::chrono::steady_clock::now();
    pass->request_probe_capture();
    render_floor();
    glFinish();
    const auto t1 = std::chrono::steady_clock::now();
    render_floor();
    glFinish();
    const auto t2 = std::chrono::steady_clock::now();
    const double with_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    const double plain_ms = std::chrono::duration<double, std::milli>(t2 - t1).count();
    std::printf("[bridge-probe] capture of all %d probes in one frame: ~%.2f ms (frame with "
                "capture %.2f ms, without %.2f ms)\n", pass->probe_count(),
                with_ms - plain_ms, with_ms, plain_ms);
    // One production step (steps per frame 1): the cost a frame really pays.
    pass->set_probe_steps_per_frame(renderer::kBridgeProbeStepsPerFrame);
    pass->request_probe_capture();
    double worst_ms = 0.0, total_ms = 0.0;
    int frames = 0;
    while (!pass->probes_settled() && frames < 500) {
        glFinish();
        const auto s0 = std::chrono::steady_clock::now();
        render_floor();
        glFinish();
        const double ms = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now() - s0).count() - plain_ms;
        worst_ms = std::max(worst_ms, ms);
        total_ms += ms;
        ++frames;
    }
    std::printf("[bridge-probe] time-sliced: %d frames, ~%.2f ms per step on average, "
                "worst ~%.2f ms\n", frames, frames ? total_ms / frames : 0.0, worst_ms);
}

// Box projection: from a probe at (200, 0, 40) the floor's raw mirror
// direction (-35, 0, 90) leaves the room through the open top (z = 554 at
// x = 0: black). Projected against the room's AABB it lands on the wall at
// (0, 0, ~64), which the probe sees red. Without the projection this is black.
TEST_F(BridgePbrFrame, BoxProjectionFindsTheWallFromAnOffsetProbe) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({200.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    const glm::vec3 c = render_floor();
    EXPECT_GT(c.r, 0.05f);
    EXPECT_GT(c.r, c.g * 1.5f);
}

// Officers are excluded from the capture: a green "officer" panel standing
// between the probe and the red wall is drawn in the view but never captured,
// so the floor still reflects red.
TEST_F(BridgePbrFrame, OfficersAreNotInTheProbes) {
    use_red_wall_corner();
    officer = make_green_officer();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    const glm::vec3 c = render_floor();
    EXPECT_GT(c.r, 0.05f);
    EXPECT_GT(c.r, c.g * 1.5f);
}

// Characters reflect nothing (2026-10-13): BC's officer textures paint hair
// and cloth near-black, so the default dielectric sheen (F0 0.04) became most
// of what showed and washed the heads out grey. With a captured probe and a
// spot on the officer, the Specular-only view reads black on the officer and
// still shows the room's reflection on the floor beside it.
TEST_F(BridgePbrFrame, OfficersReflectNothing) {
    use_red_wall_corner();
    officer = make_green_officer();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    pass->set_spots({{{40.0f, 0.0f, 20.0f}, {-1.0f, 0.0f, 0.0f},
                      std::cos(glm::radians(30.0f)), std::cos(glm::radians(60.0f)),
                      200.0f, glm::vec3(1.0f) * 2000.0f}});
    pass->set_debug_view(renderer::BridgeDebugView::SpecularOnly);
    sample_ = {70.0f, 0.0f, 0.0f};
    const glm::vec3 floor = render_floor();
    sample_ = {5.0f, 0.0f, 20.0f};
    const glm::vec3 off = render_floor();
    pass->set_debug_view(renderer::BridgeDebugView::Off);
    EXPECT_GT(floor.r + floor.g + floor.b, 0.01f);   // the room still reflects
    EXPECT_LT(off.r + off.g + off.b, 1e-4f);
}

// ...and gives up no diffuse to a reflection it no longer makes: under one
// spot, no ambient and no probe, an officer texel is plain Lambert -- no
// (1 - F) cut. The light skims the panel from below while the eye looks down
// at it (V.H ~ 0.37), where Schlick's grazing term alone, F0 or not, would
// take ~10% of the diffuse.
TEST_F(BridgePbrFrame, OfficerDiffuseHasNoFresnelLoss) {
    officer = make_green_officer();
    sample_ = {5.0f, 0.0f, 20.0f};
    const glm::vec3 spot_pos(8.0f, 0.0f, -10.0f);
    const glm::vec3 to_spot = spot_pos - sample_;
    const float d = glm::length(to_spot);
    const glm::vec3 L = to_spot / d;
    const float range = 200.0f;
    const float radiance = 5700.0f;   // ~0.2 linear: under the diffuse ceiling's knee
    pass->set_spots({{spot_pos, -L,
                      std::cos(glm::radians(30.0f)), std::cos(glm::radians(60.0f)),
                      range, glm::vec3(radiance)}});
    renderer::Lighting dark;
    dark.ambient = glm::vec3(0.0f);
    const glm::vec3 c = render_floor_with(dark);
    const glm::vec3 N(1.0f, 0.0f, 0.0f);
    const float lambert = (1.0f / renderer::pbr::kPi) * radiance
                        * renderer::pbr::spot_falloff(d, range) * glm::dot(N, L);
    const float want = renderer::pbr::encode(glm::vec3(lambert)).g;
    EXPECT_NEAR(c.g, want, 0.004f);
    EXPECT_LT(c.r + c.b, 1e-4f);
}

// The Bridge Editor's Refresh swaps a rebuilt model in under the same handle.
// Textures are no probe-signature input, so the pass is told: every probe
// recaptures, and the box is measured again from the model drawn now.
TEST_F(BridgePbrFrame, AReloadedModelRecapturesEveryProbe) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    const std::vector<int> first = completed();
    pass->model_reloaded(handle());
    EXPECT_FALSE(pass->probes_settled());
    render_floor();
    EXPECT_TRUE(pass->probes_settled());
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    const std::vector<int> second = completed();
    ASSERT_EQ(first.size(), second.size());
    for (std::size_t i = 0; i < first.size(); ++i) EXPECT_EQ(second[i], first[i] + 1) << i;
}

// A map_occlusion step requeues the probes (the capture reads it); a step of
// a dial the capture does not read leaves them settled.
TEST_F(BridgePbrFrame, AMapOcclusionChangeRecapturesTheProbes) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    const std::vector<int> first = completed();
    renderer::BridgeAoTuning t;
    t.radius = 12.0f;
    pass->set_ao_tuning(t);
    EXPECT_TRUE(pass->probes_settled());
    t.map_occlusion = 0.5f;
    pass->set_ao_tuning(t);
    EXPECT_FALSE(pass->probes_settled());
    render_floor();
    EXPECT_TRUE(pass->probes_settled());
    const std::vector<int> second = completed();
    ASSERT_EQ(first.size(), second.size());
    for (std::size_t i = 0; i < first.size(); ++i) EXPECT_EQ(second[i], first[i] + 1) << i;
}

// A request made before any bridge is drawn (the host requests at bridge
// load, possibly before the instance exists) stays pending: it is not spent
// capturing an empty, black room.
TEST_F(BridgePbrFrame, ARequestWaitsForABridgeToCapture) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    scenegraph::World empty;
    target.resize(kWin, kWin);
    target.bind();
    glViewport(0, 0, kWin, kWin);
    pass->render(empty, corner_camera(kWin, kWin), *p, lookup_fn, default_lighting());
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    EXPECT_FALSE(pass->probes_settled());
    const glm::vec3 c = render_floor();
    EXPECT_TRUE(pass->probes_settled());
    EXPECT_GT(c.r, c.g * 1.5f);
}

// ── Capture scheduler (spec 2026-10-17-bridge-reflection-layers §4.7) ──────
//
// One step (a cube face or a prefilter mip) per frame in production: the
// shown state's base lands first, a recapture never blanks a valid probe,
// and a probe in flight draws every face from the snapshot its first step
// took.

namespace {
/// A steady spot on the wall where the floor's mirror ray lands, with the
/// same capture colour in every state.
renderer::BridgeSpot wall_spot(float capture) {
    renderer::BridgeSpot sp{{30.0f, 0.0f, 64.0f}, {-1.0f, 0.0f, 0.0f},
                            std::cos(glm::radians(30.0f)), std::cos(glm::radians(45.0f)),
                            200.0f, glm::vec3(0.0f)};
    sp.has_capture = true;
    for (auto& c : sp.capture_radiance) c = glm::vec3(capture);
    return sp;
}

/// Largest per-channel difference between two read_probe results.
float max_diff(const std::vector<glm::vec3>& a, const std::vector<glm::vec3>& b) {
    if (a.size() != b.size()) return 1e30f;
    float m = 0.0f;
    for (std::size_t i = 0; i < a.size(); ++i) {
        const glm::vec3 d = glm::abs(a[i] - b[i]);
        m = std::max(m, std::max(d.r, std::max(d.g, d.b)));
    }
    return m;
}
}  // namespace

TEST_F(BridgePbrFrame, CaptureIsSpreadAcrossFrames) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    pass->request_probe_capture();
    render_floor();
    EXPECT_FALSE(pass->probes_settled());
    for (int i = 0; i < pass->probe_count(); ++i) EXPECT_FALSE(pass->probe_valid(i)) << i;
    EXPECT_FALSE(pass->probes_valid());
    const int steps = pass->steps_per_probe();
    ASSERT_GT(steps, 1);
    for (int i = 1; i < steps - 1; ++i) render_floor();
    EXPECT_FALSE(pass->probe_valid(0));          // one step short
    render_floor();
    EXPECT_TRUE(pass->probe_valid(0));           // exactly one probe-length of frames
    EXPECT_TRUE(pass->probes_valid());
    EXPECT_FALSE(pass->probe_valid(1));
    EXPECT_FALSE(pass->probes_settled());
    // The rest fill in, one step a frame: 5 probes x steps frames in all.
    EXPECT_EQ(settle(), (pass->probe_count() - 1) * steps);
    for (int i = 0; i < pass->probe_count(); ++i) EXPECT_TRUE(pass->probe_valid(i)) << i;
}

// The shown state (set_probe_state's target, not the alert level) lands first.
TEST_F(BridgePbrFrame, TheShownStatesBaseLandsFirst) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    pass->set_alert_level(1);
    pass->set_probe_state(2, 0.0f);
    pass->request_probe_capture();
    for (int i = 0; i < pass->steps_per_probe(); ++i) render_floor();
    EXPECT_TRUE(pass->probe_valid(2));
    EXPECT_TRUE(pass->probes_valid());
    EXPECT_FALSE(pass->probe_valid(0));
    EXPECT_FALSE(pass->probe_valid(1));
}

TEST_F(BridgePbrFrame, ARedOnlyEditRequeuesOnlyTheRedBase) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    renderer::BridgeSpot sp = wall_spot(500.0f);
    pass->set_spots({sp});
    pass->request_probe_capture();
    ASSERT_LT(settle(), 500);
    const std::vector<int> before = completed();
    sp.capture_radiance[2] = glm::vec3(2000.0f);
    pass->set_spots({sp});
    EXPECT_FALSE(pass->probes_settled());
    int frames = 0;
    while (!pass->probes_settled() && frames < 500) {
        render_floor();
        ++frames;
        EXPECT_TRUE(pass->probe_valid(2)) << frames;   // never blanked mid-recapture
    }
    EXPECT_EQ(frames, pass->steps_per_probe());
    const std::vector<int> after = completed();
    ASSERT_EQ(after.size(), before.size());
    for (std::size_t i = 0; i < after.size(); ++i)
        EXPECT_EQ(after[i], before[i] + (i == 2 ? 1 : 0)) << i;
}

TEST_F(BridgePbrFrame, AnInputChangeMidCaptureFinishesThenRequeuesOnce) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    renderer::BridgeSpot sp = wall_spot(500.0f);
    pass->set_spots({sp});
    pass->request_probe_capture();
    ASSERT_LT(settle(), 500);
    const std::vector<int> c0 = completed();
    sp.capture_radiance[0] = glm::vec3(1000.0f);  // green only
    pass->set_spots({sp});
    render_floor();
    render_floor();                              // base 0 in flight, two steps in
    sp.capture_radiance[0] = glm::vec3(1500.0f);  // a change mid-capture
    pass->set_spots({sp});
    const int steps = pass->steps_per_probe();
    for (int i = 2; i < steps; ++i) render_floor();
    EXPECT_EQ(pass->probe_captures_completed(0), c0[0] + 1);   // finished, not restarted
    EXPECT_FALSE(pass->probes_settled());                      // ...and requeued
    EXPECT_EQ(settle(), steps);                                // once
    const std::vector<int> c1 = completed();
    for (std::size_t i = 0; i < c1.size(); ++i)
        EXPECT_EQ(c1[i], c0[i] + (i == 0 ? 2 : 0)) << i;
}

// Every face of a probe in flight draws from the snapshot its first step
// took: a change after face 0 does not reach faces 1-5 (face 1, -X, holds
// the lit wall).
TEST_F(BridgePbrFrame, EveryFaceOfAProbeDrawsFromItsSnapshot) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    pass->set_spots({wall_spot(2000.0f)});
    pass->request_probe_capture();
    ASSERT_LT(settle(), 500);
    std::vector<glm::vec3> lit, dark, mixed;
    ASSERT_TRUE(pass->read_probe(0, 0, lit));
    pass->set_spots({wall_spot(0.0f)});
    ASSERT_LT(settle(), 500);
    ASSERT_TRUE(pass->read_probe(0, 0, dark));
    ASSERT_GT(max_diff(lit, dark), 0.05f);       // the spot really shows in the probe
    pass->set_spots({wall_spot(2000.0f)});
    render_floor();                              // snapshot: lit; face 0 drawn
    pass->set_spots({wall_spot(0.0f)});
    for (int i = 1; i < pass->steps_per_probe(); ++i) render_floor();
    ASSERT_TRUE(pass->read_probe(0, 0, mixed));
    EXPECT_LT(max_diff(mixed, lit), 1e-3f);
}

TEST_F(BridgePbrFrame, ANewBridgeModelMidCaptureDiscardsTheInFlightProbe) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    pass->request_probe_capture();
    for (int i = 0; i < 3; ++i) render_floor();  // base 0 in flight
    auto old = std::move(model);                 // keep the old handle unique
    use_red_wall_corner({0.0f, 0.0f, 1.0f});
    set_floor_override(0.05f, 1.0f);
    const int steps = pass->steps_per_probe();
    for (int i = 3; i < steps; ++i) render_floor();
    EXPECT_EQ(pass->probe_captures_completed(0), 0);   // the old room never landed
    EXPECT_FALSE(pass->probe_valid(0));
    for (int i = 0; i < 3; ++i) render_floor();
    EXPECT_EQ(pass->probe_captures_completed(0), 1);   // one probe-length after the swap
    ASSERT_LT(settle(), 500);
    const glm::vec3 c = render_floor();
    EXPECT_GT(c.b, c.r * 1.5f);                  // the new room
}

// A new bridge model (spec 2026-10-17 §4.7, ruling R7) drops every probe and
// every base weight: frame by frame, the floor never reflects the old red
// room -- nothing at all until the new room's shown base lands, then it.
TEST_F(BridgePbrFrame, ANewBridgeModelNeverReflectsTheOldRoom) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    ASSERT_GT(render_floor().r, 0.05f);          // the old room, settled
    ASSERT_TRUE(pass->probes_settled());
    pass->set_probe_steps_per_frame(1);
    auto old = std::move(model);                 // keep the old handle unique
    use_red_wall_corner({0.0f, 0.0f, 1.0f});
    set_floor_override(0.05f, 1.0f);
    int frames = 0, dark = 0;
    while (!pass->probes_settled() && frames < 500) {
        const glm::vec3 c = render_floor();
        ++frames;
        EXPECT_LT(c.r, 0.01f) << frames;         // never the old room
        if (!pass->probe_valid(0)) {
            ++dark;
            EXPECT_LT(std::max(c.r, std::max(c.g, c.b)), 1e-3f) << frames;
        } else {
            EXPECT_GT(c.b, 0.05f) << frames;     // the new room, at once
        }
    }
    EXPECT_EQ(dark, pass->steps_per_probe() - 1);
    EXPECT_FLOAT_EQ(pass->base_weight(0), 1.0f);
}

TEST_F(BridgePbrFrame, ARequestMidCaptureRestartsTheProbe) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_steps_per_frame(1);
    pass->request_probe_capture();
    for (int i = 0; i < 3; ++i) render_floor();
    pass->request_probe_capture();
    const int steps = pass->steps_per_probe();
    for (int i = 3; i < steps; ++i) render_floor();
    EXPECT_EQ(pass->probe_captures_completed(0), 0);
    for (int i = 0; i < 3; ++i) render_floor();
    EXPECT_EQ(pass->probe_captures_completed(0), 1);
}

// The probe storage follows the layer count: a new layer is queued and
// captured, the bases untouched; a dropped one is freed.
TEST_F(BridgePbrFrame, ALayerAddedIsQueuedAndARemovedOneFreed) {
    use_red_wall_corner();
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    const std::vector<int> bases = completed();
    pass->set_probe_layers({0});
    EXPECT_FALSE(pass->probes_settled());
    EXPECT_FALSE(pass->probe_valid(renderer::kBridgeStates));
    render_floor();
    EXPECT_TRUE(pass->probes_settled());
    EXPECT_TRUE(pass->probe_valid(renderer::kBridgeStates));
    EXPECT_EQ(pass->probe_captures_completed(renderer::kBridgeStates), 1);
    for (int i = 0; i < renderer::kBridgeStates; ++i)
        EXPECT_EQ(pass->probe_captures_completed(i), bases[static_cast<std::size_t>(i)]) << i;
    pass->set_probe_layers({});
    render_floor();
    EXPECT_TRUE(pass->probes_settled());
    EXPECT_FALSE(pass->probe_valid(renderer::kBridgeStates));
    for (int i = 0; i < renderer::kBridgeStates; ++i) EXPECT_TRUE(pass->probe_valid(i)) << i;
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// ── Reflection layers (spec 2026-10-17 §4.2) ───────────────────────────────

namespace {
/// A member of layer 0 at red: in no base (capture colour 0 in every state),
/// `at_peak` in the layer, live radiance 0 (the view never sees it lit). It
/// lights a disc of the wall round (0, 0, z): z = 64 is where the floor's
/// box-projected mirror ray lands; z = 194 where the unprojected ray from the
/// probe at (60, 0, 40) does (the debug views).
renderer::BridgeSpot layer_spot(glm::vec3 at_peak, float z = 64.0f) {
    renderer::BridgeSpot sp = wall_spot(0.0f);
    sp.position.z = z;
    sp.layer[2] = 0;
    sp.layer_radiance[2] = at_peak;
    return sp;
}
}  // namespace

// The layer adds its reflection x its live value: 1 brighter than 0, 0.5
// between, and at 0 the floor is exactly the room without the member.
TEST_F(BridgePbrFrame, ALayerAddsItsWeightedReflection) {
    use_red_wall_corner({0.6f, 0.6f, 0.6f});    // a grey wall
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_state(2, 0.0f);
    pass->request_probe_capture();
    const glm::vec3 room = render_floor();       // no member, no layer
    pass->set_spots({layer_spot({2000.0f, 0.0f, 0.0f})});
    pass->set_probe_layers({2});
    pass->set_layer_values({0.0f});
    const glm::vec3 off = render_floor();
    ASSERT_TRUE(pass->probes_settled());
    ASSERT_TRUE(pass->probe_valid(renderer::kBridgeStates));
    pass->set_layer_values({1.0f});
    const glm::vec3 on = render_floor();
    pass->set_layer_values({0.5f});
    const glm::vec3 half = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(off[i], room[i], 1e-4f) << i;
    EXPECT_GT(on.r, off.r + 0.05f);
    EXPECT_NEAR(on.g, off.g, 1e-4f);             // a red light adds red only
    EXPECT_GT(half.r, off.r + 1e-3f);
    EXPECT_LT(half.r, on.r - 1e-3f);
    // A layer weighs by its state's base: green shown, the red layer is out.
    pass->set_probe_state(0, 1.0f);
    pass->set_layer_values({1.0f});
    const glm::vec3 green = render_floor();
    EXPECT_FLOAT_EQ(pass->base_weight(2), 0.0f);
    EXPECT_NEAR(green.r, green.g, 1e-3f);        // the grey room, no red
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// A re-plan that changes a layer's identity (spec §4.4: a quality drop, an
// edit adding an animated material earlier) never shows another layer's old
// content: layers {green, red} -> {red} moves the red layer into slot 5,
// which held the green layer's capture. Slot 5 reads as absent (no entry)
// until the red layer's own capture lands, then shows it.
TEST_F(BridgePbrFrame, AReplannedLayerIsNotSampledUntilItsCaptureLands) {
    use_red_wall_corner({0.6f, 0.6f, 0.6f});    // a grey wall
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_state(2, 0.0f);              // red shown
    pass->request_probe_capture();
    const glm::vec3 room = render_floor();       // no member, no layer
    // The green layer's member (layer 0 at green) lights red; the red
    // layer's (layer 1 at red) green. Same geometry: the bases never requeue.
    renderer::BridgeSpot a = layer_spot({2000.0f, 0.0f, 0.0f});
    a.layer[2] = -1;
    a.layer[0] = 0;
    a.layer_radiance[0] = {2000.0f, 0.0f, 0.0f};
    renderer::BridgeSpot b = layer_spot({0.0f, 2000.0f, 0.0f});
    b.layer[2] = 1;
    pass->set_spots({a, b});
    pass->set_probe_layers({0, 2}, {11u, 22u});
    pass->set_layer_values({1.0f, 1.0f});
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    ASSERT_TRUE(pass->probe_valid(renderer::kBridgeStates));
    const std::vector<int> before = completed();

    // The re-plan: only the red layer is left, now layer 0 (slot 5).
    pass->set_probe_steps_per_frame(1);
    a.layer[0] = -1;
    b.layer[2] = 0;
    pass->set_spots({a, b});
    pass->set_probe_layers({2}, {22u});
    pass->set_layer_values({1.0f});
    EXPECT_FALSE(pass->probe_valid(renderer::kBridgeStates));
    int frames = 0;
    while (!pass->probe_valid(renderer::kBridgeStates) && frames < 500) {
        const glm::vec3 c = render_floor();
        ++frames;
        if (pass->probe_valid(renderer::kBridgeStates)) break;
        for (int i = 0; i < 3; ++i) EXPECT_NEAR(c[i], room[i], 1e-4f) << frames << " " << i;
    }
    EXPECT_EQ(frames, pass->steps_per_probe());   // its own capture, nothing first
    for (int i = 0; i < renderer::kBridgeStates; ++i)
        EXPECT_EQ(pass->probe_captures_completed(i), before[static_cast<std::size_t>(i)]) << i;
    const glm::vec3 after = render_floor();
    EXPECT_GT(after.g, room.g + 0.05f);          // the red layer's own (green) member
    EXPECT_NEAR(after.r, room.r, 1e-4f);         // never the green layer's red one
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// The same identity at the same index keeps the layer's capture: a re-push
// of an unchanged plan (every editor action) samples it on the very next frame.
TEST_F(BridgePbrFrame, AnUnchangedLayerIdentityKeepsItsCapture) {
    use_red_wall_corner({0.6f, 0.6f, 0.6f});
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_state(2, 0.0f);
    pass->set_spots({layer_spot({2000.0f, 0.0f, 0.0f})});
    pass->set_probe_layers({2}, {22u});
    pass->set_layer_values({1.0f});
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probe_valid(renderer::kBridgeStates));
    pass->set_probe_layers({2}, {22u});
    EXPECT_TRUE(pass->probe_valid(renderer::kBridgeStates));
    EXPECT_TRUE(pass->probes_settled());
}

// Debug view 11 shows the layer entries alone (a green member over a grey
// room reads pure green, and black at value 0); view 9 shows the composed
// reflection, bases and layers.
TEST_F(BridgePbrFrame, ReflectionLayersViewShowsOnlyLayers) {
    use_red_wall_corner({0.6f, 0.6f, 0.6f});
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_state(2, 0.0f);
    pass->set_spots({layer_spot({0.0f, 2000.0f, 0.0f}, 194.0f)});
    pass->set_probe_layers({2});
    pass->set_layer_values({1.0f});
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    pass->set_debug_view(renderer::BridgeDebugView::ReflectionLayers);
    const glm::vec3 layers = render_floor();
    pass->set_debug_view(renderer::BridgeDebugView::ProbeMirror);
    const glm::vec3 composed = render_floor();
    pass->set_layer_values({0.0f});
    pass->set_debug_view(renderer::BridgeDebugView::ReflectionLayers);
    const glm::vec3 none = render_floor();
    pass->set_debug_view(renderer::BridgeDebugView::Off);
    EXPECT_GT(layers.g, 0.05f);
    EXPECT_LT(layers.r, 1e-3f);                  // no base in it
    EXPECT_LT(layers.b, 1e-3f);
    EXPECT_GT(composed.r, 0.05f);                // the grey room...
    EXPECT_GT(composed.g, composed.r + 0.05f);   // ...plus the green layer
    EXPECT_LT(std::max(none.r, std::max(none.g, none.b)), 1e-4f);
}

TEST(BridgeProbeStepsTuning, OneStepPerFrameInProduction) {
    EXPECT_EQ(renderer::kBridgeProbeStepsPerFrame, 1);
}

// ── Alert ambient scale lives in the pass (Task 6 fix round 1) ─────────────

// The probes capture at ambient x probe scale only: with probe scales (1, 1)
// a capture taken at alert scale 1.5 reflects exactly what one at 1.0 does.
TEST_F(BridgePbrFrame, CaptureIgnoresTheAlertAmbientScale) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);             // metal floor: reflection only
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_scales({1.0f, 1.0f, 1.0f, 1.0f, 1.0f});
    pass->set_alert_ambient_scale(1.5f);
    pass->request_probe_capture();
    const glm::vec3 at_15 = render_floor();
    pass->set_alert_ambient_scale(1.0f);
    pass->request_probe_capture();
    const glm::vec3 at_10 = render_floor();
    EXPECT_GT(at_10.r, 0.05f);
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(at_15[i], at_10[i], 1e-4f) << i;
}

// The main view's lit floor follows the alert scale; a comm set never does.
TEST_F(BridgePbrFrame, AlertScaleBrightensTheMainViewOnly) {
    set_base({0.4f, 0.4f, 0.4f, 1.0f});
    EXPECT_FLOAT_EQ(pass->alert_ambient_scale(), 1.0f);
    const glm::vec3 main_10 = render_floor();
    const glm::vec3 comm_10 = render_as_comm_set();
    pass->set_alert_ambient_scale(1.5f);
    const glm::vec3 main_15 = render_floor();
    const glm::vec3 comm_15 = render_as_comm_set();
    EXPECT_GT(main_15.r, main_10.r + 0.02f);
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(comm_15[i], comm_10[i], 1e-6f) << i;
}

// ── Static spot lights (plan Task 7) ───────────────────────────────────────

TEST_F(BridgePbrFrame, SpotLightsTheFloorInsideItsCone) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 dark = render_floor();
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f},
                      std::cos(glm::radians(20.0f)), std::cos(glm::radians(30.0f)),
                      200.0f, glm::vec3(1.0f) * 2000.0f}});
    EXPECT_GT(render_floor().r, dark.r + 0.05f);
}

TEST_F(BridgePbrFrame, SpotDoesNotLightOutsideItsCone) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 dark = render_floor();
    // Pointing away along +y: the floor point at x=70 is outside the cone.
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 1.0f, 0.0f},
                      std::cos(glm::radians(10.0f)), std::cos(glm::radians(15.0f)),
                      200.0f, glm::vec3(1.0f) * 2000.0f}});
    EXPECT_NEAR(render_floor().r, dark.r, 1e-3f);
}

TEST_F(BridgePbrFrame, SpotsBeyondTheCapAreDroppedAndCounted) {
    std::vector<renderer::BridgeSpot> many(renderer::kBridgeMaxSpots + 3,
        renderer::BridgeSpot{{0, 0, 50}, {0, 0, -1}, 0.9f, 0.8f, 100.0f, glm::vec3(1.0f)});
    EXPECT_EQ(pass->set_spots(many), 3u);
    EXPECT_EQ(pass->spot_count(), static_cast<std::size_t>(renderer::kBridgeMaxSpots));
    render_floor();
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

TEST_F(BridgePbrFrame, ASpotNeverMakesLitDiffuseBloom) {
    set_base({1, 1, 1, 1});
    set_floor_override(1.0f, 0.0f);   // fully rough dielectric: almost all diffuse
    pass->set_spots({{{70.0f, 0.0f, 20.0f}, {0.0f, 0.0f, -1.0f}, 0.95f, 0.9f, 200.0f,
                      glm::vec3(1.0f) * 1.0e6f}});
    const glm::vec3 c = render_floor();
    // Diffuse is capped; only the (small, rough) specular may add above it.
    EXPECT_LT(c.r, renderer::kBridgeLighting.diffuse_max + 0.25f);
}

// Setting spots -- including clearing them -- changes the room the probes
// hold, so the probes they read need a capture: their signatures move (the
// binding needs no extra call). Nothing is queued before the first request.
TEST_F(BridgePbrFrame, SettingSpotsMarksTheProbesDirty) {
    EXPECT_TRUE(pass->probes_settled());         // no request yet: nothing queued
    pass->set_spots({{{0, 0, 50}, {0, 0, -1}, 0.9f, 0.8f, 100.0f, glm::vec3(1.0f)}});
    EXPECT_TRUE(pass->probes_settled());
    use_red_wall_corner();
    pass->request_probe_capture();
    EXPECT_FALSE(pass->probes_settled());
    render_floor();                              // captures
    EXPECT_TRUE(pass->probes_settled());
    pass->set_spots({});
    EXPECT_FALSE(pass->probes_settled());
}

// Clearing the spots uploads a count of 0: the floor is exactly as unlit.
TEST_F(BridgePbrFrame, ClearingTheSpotsRestoresTheFloor) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 dark = render_floor();
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f}, 0.94f, 0.87f,
                      200.0f, glm::vec3(2000.0f)}});
    EXPECT_GT(render_floor().r, dark.r + 0.05f);
    pass->set_spots({});
    EXPECT_NEAR(render_floor().r, dark.r, 1e-5f);
}

// Comm sets get u_spot_count = 0: their legacy shading ignores the spots.
TEST_F(BridgePbrFrame, CommSetIgnoresTheSpots) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 before = render_as_comm_set();
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f}, 0.94f, 0.87f,
                      200.0f, glm::vec3(2000.0f)}});
    const glm::vec3 after = render_as_comm_set();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(after[i], before[i], 1e-6f) << i;
}

// The probe capture INCLUDES the spots' diffuse (static lights are steady):
// a spot on the red wall where the floor's mirror ray lands, (0, 0, ~64),
// brightens the reflection. The spot is far outside its cone for the floor
// itself, so the change can only come through the probe.
TEST_F(BridgePbrFrame, ProbeCaptureIncludesTheSpotsDiffuse) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);             // metal floor: reflection only
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    const glm::vec3 unlit = render_floor();
    pass->set_spots({{{30.0f, 0.0f, 64.0f}, {-1.0f, 0.0f, 0.0f},
                      std::cos(glm::radians(30.0f)), std::cos(glm::radians(45.0f)),
                      200.0f, glm::vec3(2000.0f)}});
    const glm::vec3 lit = render_floor();        // set_spots re-dirtied the probes
    EXPECT_GT(lit.r, unlit.r + 0.05f);
    EXPECT_GT(lit.r, lit.g * 1.5f);              // still the red wall
}

// By default the MAIN AO never multiplies a spot: with no ambient (the
// downlight is zero, so only the spot lights the floor), the floor in the
// wall's corner -- where the AO is dark -- reads the same with AO on and off.
// (The detail AO does reach lights by default, after the diffuse ceiling, so
// it is switched off here; main_direct / main_final opt the main AO in.)
TEST_F(BridgePbrFrame, MainAoNeverDarkensASpotByDefault) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    sample_ = {4.0f, 0.0f, 0.0f};
    renderer::Lighting none;
    none.ambient = glm::vec3(0.0f);
    renderer::BridgeAoTuning main_only;
    main_only.detail_samples = 0;
    main_only.detail_final = 0.0f;
    pass->set_ao_tuning(main_only);
    pass->set_spots({{{4.0f, 0.0f, 40.0f}, {0.0f, 0.0f, -1.0f}, 0.9f, 0.8f, 200.0f,
                      glm::vec3(2000.0f)}});
    const glm::vec3 no_ao = render_floor_with(none);
    pass->set_ao_enabled(true);
    const glm::vec3 with_ao = render_floor_with(none);
    EXPECT_GT(no_ao.r, 0.05f);
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(with_ao[i], no_ao[i], 2e-3f) << i;
}

// clear_spots() (the host's session reset) empties the spots WITHOUT marking
// the probes dirty: reset_probes() beside it has just dropped the request.
TEST_F(BridgePbrFrame, ClearSpotsEmptiesWithoutDirtyingTheProbes) {
    pass->request_probe_capture();
    pass->set_spots({{{0, 0, 50}, {0, 0, -1}, 0.9f, 0.8f, 100.0f, glm::vec3(1.0f)}});
    ASSERT_FALSE(pass->probes_settled());
    pass->reset_probes();                        // drops the pending request
    pass->clear_spots();
    EXPECT_EQ(pass->spot_count(), 0u);
    EXPECT_TRUE(pass->probes_settled());
}

// set_spots normalises the axis and keeps the outer edge outside the inner
// one: a non-unit axis and swapped cosines light the floor like the clean spot.
TEST_F(BridgePbrFrame, SetSpotsNormalisesTheAxisAndOrdersTheCone) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const float ci = std::cos(glm::radians(20.0f)), co = std::cos(glm::radians(30.0f));
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f}, ci, co, 200.0f,
                      glm::vec3(2000.0f)}});
    const glm::vec3 clean = render_floor();
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -5.0f}, ci, co, 200.0f,
                      glm::vec3(2000.0f)}});
    const glm::vec3 long_axis = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(long_axis[i], clean[i], 1e-4f) << i;
    // Swapped (cos_inner < cos_outer): the cone is NOT dark everywhere.
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f}, co, ci, 200.0f,
                      glm::vec3(2000.0f)}});
    EXPECT_GT(render_floor().r, 0.0f);
    const glm::vec3 swapped = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_TRUE(std::isfinite(swapped[i])) << i;
    // A zero axis falls back to straight down, never NaN.
    pass->set_spots({{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, 0.0f}, ci, co, 200.0f,
                      glm::vec3(2000.0f)}});
    const glm::vec3 zero_axis = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(zero_axis[i], clean[i], 1e-4f) << i;
}

// ── Final-review fix wave ──────────────────────────────────────────────────

// Finding 1: set_spots dirties the probes only when the SANITISED list
// changes. An alert change re-pushes an identical list (or, with no file, an
// empty one over an empty one) every time -- that must not cost a recapture.
TEST_F(BridgePbrFrame, SettingTheSameSpotsAgainDoesNotDirtyTheProbes) {
    use_red_wall_corner();
    const renderer::BridgeSpot s{{0, 0, 50}, {0, 0, -1}, 0.9f, 0.8f, 100.0f, glm::vec3(1.0f)};
    pass->set_spots({s});
    pass->request_probe_capture();
    render_floor();                              // captures
    ASSERT_TRUE(pass->probes_settled());
    pass->set_spots({s});
    EXPECT_TRUE(pass->probes_settled());
    // Equal AFTER normalisation: a long axis and swapped cosines sanitise to
    // the list already held.
    renderer::BridgeSpot raw = s;
    raw.direction = {0.0f, 0.0f, -7.0f};
    pass->set_spots({raw});
    EXPECT_TRUE(pass->probes_settled());
    // Equal AFTER truncation: the spots beyond the cap never count.
    std::vector<renderer::BridgeSpot> many(renderer::kBridgeMaxSpots, s);
    pass->set_spots(many);
    EXPECT_FALSE(pass->probes_settled());  // 1 -> 32: a real change
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    std::vector<renderer::BridgeSpot> more = many;
    more.push_back(renderer::BridgeSpot{{9, 9, 9}, {1, 0, 0}, 0.5f, 0.4f, 10.0f, glm::vec3(5.0f)});
    EXPECT_EQ(pass->set_spots(more), 1u);
    EXPECT_TRUE(pass->probes_settled());
    // Any field differing is a change.
    renderer::BridgeSpot moved = s;
    moved.radiance = glm::vec3(2.0f);
    pass->set_spots({moved});
    EXPECT_FALSE(pass->probes_settled());
}

TEST_F(BridgePbrFrame, EmptySpotsOverEmptySpotsIsANoOp) {
    pass->request_probe_capture();
    render_floor();                              // captures
    ASSERT_TRUE(pass->probes_settled());
    pass->set_spots({});
    EXPECT_TRUE(pass->probes_settled());
    pass->set_spots({});
    EXPECT_TRUE(pass->probes_settled());
}

// Finding 1 (editor half): the probe capture reads the per-shape metalness,
// so a CHANGED override set dirties the probes in the pass -- and an
// identical re-push (the editor re-pushes after every dispatched action,
// no-ops included) does not. clear_material_overrides() is a session reset,
// paired with reset_probes(), which leaves nothing queued.
TEST_F(BridgePbrFrame, MaterialOverridesDirtyTheProbesOnlyWhenTheyChange) {
    use_red_wall_corner();
    pass->request_probe_capture();
    render_floor();
    EXPECT_TRUE(pass->probes_settled());
    set_floor_override(0.05f, 1.0f);
    EXPECT_FALSE(pass->probes_settled());
    render_floor();                              // captures
    ASSERT_TRUE(pass->probes_settled());
    set_floor_override(0.05f, 1.0f);             // identical re-push
    EXPECT_TRUE(pass->probes_settled());
    set_floor_override(0.05f, 0.5f);             // a real edit
    EXPECT_FALSE(pass->probes_settled());
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    pass->set_material_overrides(handle() + 1, {{floor_mesh, 0.05f, 0.5f}});  // another model
    EXPECT_FALSE(pass->probes_settled());
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    pass->clear_material_overrides();
    pass->reset_probes();
    EXPECT_TRUE(pass->probes_settled());
    pass->request_probe_capture();
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    pass->set_material_overrides(0, {});        // none over none
    EXPECT_TRUE(pass->probes_settled());
}

// Finding 2: the ambient diffuse weight is (1 - F_schlick_rough), so the
// default material (rough 1, metal 0) loses only F0 = 4% of its diffuse at
// ANY angle -- ~1.8% once encoded. With plain Schlick a grazing view
// (NdotV ~ 0.1) lost ~1/3 of the floor's brightness when PBR was turned on.
TEST_F(BridgePbrFrame, GrazingDefaultMaterialMatchesLegacy) {
    set_base({0.6f, 0.5f, 0.4f, 1.0f});
    sample_ = {70.0f, 0.0f, 0.0f};
    eye_ = {250.0f, 0.0f, 18.0f};                // NdotV = 18 / 180.9 ~ 0.0995
    target_ = sample_;
    pass->set_pbr_enabled(false);
    const glm::vec3 legacy = render_floor();
    pass->set_pbr_enabled(true);
    const glm::vec3 pbr = render_floor();
    ASSERT_GT(legacy.r, 0.05f);
    for (int i = 0; i < 3; ++i)
        EXPECT_NEAR(pbr[i], legacy[i], 0.03f * legacy[i] + 1e-3f) << i;
}

// Finding 4: the probes hold the room lit by the bridge lighting, so a
// CHANGED bridge lighting (ambient: the only Lighting field the pass reads)
// recaptures them by itself, once a first capture exists. The wall is
// repainted blue in place after the first capture, so a recapture shows as
// a blue reflection and a kept capture as a red one.
TEST_F(BridgePbrFrame, ABridgeLightingChangeRecapturesTheProbes) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);             // metal floor: reflection only
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    renderer::Lighting a = default_lighting();
    EXPECT_GT(render_floor_with(a).r, 0.05f);    // captured red
    model->textures[1] = solid_1x1({0.0f, 0.0f, 1.0f, 1.0f});
    const glm::vec3 same = render_floor_with(a);  // same lighting: kept
    EXPECT_GT(same.r, same.b);
    renderer::Lighting b = a;
    b.ambient = glm::vec3(0.5f, 0.6f, 0.7f);
    const glm::vec3 changed = render_floor_with(b);
    EXPECT_GT(changed.b, changed.r);             // recaptured: now blue
    EXPECT_TRUE(pass->probes_settled());
}

// The alert scale lives in the pass and never reaches a capture: changing
// it recaptures nothing.
TEST_F(BridgePbrFrame, AnAlertScaleChangeDoesNotRecaptureTheProbes) {
    use_red_wall_corner();
    set_floor_override(0.05f, 1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    EXPECT_GT(render_floor().r, 0.05f);
    model->textures[1] = solid_1x1({0.0f, 0.0f, 1.0f, 1.0f});
    pass->set_alert_ambient_scale(1.5f);
    const glm::vec3 c = render_floor();
    EXPECT_GT(c.r, c.b);                         // still the red capture
}

// Before any capture a lighting change is not a request: the first capture
// waits for the bridge load's own request.
TEST_F(BridgePbrFrame, ALightingChangeBeforeAnyCaptureRequestsNothing) {
    use_red_wall_corner();
    render_floor_with(default_lighting());
    renderer::Lighting b = default_lighting();
    b.ambient = glm::vec3(0.2f);
    render_floor_with(b);
    EXPECT_TRUE(pass->probes_settled());
    EXPECT_FALSE(pass->probes_valid());
}

// ── Emissive sibling maps (task 17) ─────────────────────────────────────────

namespace {
assets::Material emissive_material(int e, int y, int r) {
    using S = assets::Material::StageSlot;
    assets::Material m;
    m.stages[static_cast<std::size_t>(S::Emissive)].texture_index = e;
    m.stages[static_cast<std::size_t>(S::EmissiveYellow)].texture_index = y;
    m.stages[static_cast<std::size_t>(S::EmissiveRed)].texture_index = r;
    return m;
}
}  // namespace

assets::Material emissive_material4(int e, int y, int r, int s) {
    assets::Material m = emissive_material(e, y, r);
    m.stages[static_cast<std::size_t>(assets::Material::StageSlot::EmissiveSpecial)]
        .texture_index = s;
    return m;
}

TEST(BridgeEmissiveSelect, SpecialTakesItsOwnMapElseTheDefault) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material4(4, 5, 6, 7), 4), 7);
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material4(4, 5, 6, -1), 4), 4);
}

TEST(BridgeEmissiveSelect, OfflineTakesTheDefaultForMaterialGlows) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material4(4, 5, 6, 7), 3), 4);
}

TEST(BridgeEmissiveSelect, GreenTakesTheDefault) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, 5, 6), 0), 4);
}

TEST(BridgeEmissiveSelect, YellowAndRedTakeTheirVariants) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, 5, 6), 1), 5);
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, 5, 6), 2), 6);
}

TEST(BridgeEmissiveSelect, MissingVariantFallsBackToTheDefault) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, -1, -1), 1), 4);
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, -1, -1), 2), 4);
}

// Spec §11.1: yellow and red share the alert look, so red tries the yellow
// map before the default.
TEST(BridgeEmissiveSelect, RedFallsBackToYellowBeforeTheDefault) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, 5, -1), 2), 5);
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(-1, 5, -1), 2), 5);
}

TEST(BridgeEmissiveSelect, UnknownAlertLevelIsGreen) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, 5, 6), 3), 4);
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(4, 5, 6), -1), 4);
}

TEST(BridgeEmissiveSelect, NoMapsIsNone) {
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(-1, -1, -1), 0), -1);
    // A variant with no default still serves its own alert level.
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(-1, 5, -1), 1), 5);
    EXPECT_EQ(renderer::bridge_emissive_texture(emissive_material(-1, 5, -1), 0), -1);
}

TEST(BridgeEmissiveSelect, ScaleIsOne) {
    EXPECT_FLOAT_EQ(renderer::kEmissiveScale, 1.0f);
}

TEST_F(BridgePbrFrame, AlertLevelDefaultsToGreen) {
    EXPECT_EQ(pass->alert_level(), 0);
    pass->set_alert_level(2);
    EXPECT_EQ(pass->alert_level(), 2);
}

// The emissive term adds AFTER the diffuse ceiling, so it can reach bloom --
// on both the PBR and the legacy path.
TEST_F(BridgePbrFrame, EmissiveMapAddsAboveTheDiffuseCeiling) {
    set_base({1, 1, 1, 1});
    renderer::Lighting bright;
    bright.ambient = glm::vec3(8.0f);
    for (bool pbr_on : {true, false}) {
        pass->set_pbr_enabled(pbr_on);
        const glm::vec3 capped = render_floor_with(bright);
        ASSERT_LT(std::max({capped.r, capped.g, capped.b}), renderer::kBloomThreshold) << pbr_on;
        model->materials[0].stages[static_cast<std::size_t>(
            assets::Material::StageSlot::Emissive)].texture_index = -1;
        set_map(assets::Material::StageSlot::Emissive, {0.5f, 0.5f, 0.5f, 1.0f});
        const glm::vec3 lit = render_floor_with(bright);
        EXPECT_GT(lit.r, renderer::kBloomThreshold) << pbr_on;
        EXPECT_NEAR(lit.r, capped.r + 0.5f * renderer::kEmissiveScale, 2e-3f) << pbr_on;
        model->materials[0].stages[static_cast<std::size_t>(
            assets::Material::StageSlot::Emissive)].texture_index = -1;
    }
    pass->set_pbr_enabled(true);
}

TEST_F(BridgePbrFrame, BlackEmissiveMapLeavesThePixelUnchanged) {
    set_base({0.6f, 0.5f, 0.4f, 1.0f});
    const glm::vec3 before = render_floor();
    set_map(assets::Material::StageSlot::Emissive, {0, 0, 0, 1});
    const glm::vec3 after = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(after[i], before[i], 1e-5f) << i;
}

// Alpha is ignored: RGB is the emitted colour.
TEST_F(BridgePbrFrame, EmissiveAlphaIsIgnored) {
    set_base({0, 0, 0, 1});
    set_map(assets::Material::StageSlot::Emissive, {0.0f, 0.5f, 0.0f, 0.0f});
    EXPECT_NEAR(render_floor().g, 0.5f, 3e-3f);
}

// A black albedo leaves the pixel = the emissive alone, so the chosen variant
// reads back by hue: default red, yellow-alert green, red-alert blue.
TEST_F(BridgePbrFrame, AlertLevelPicksTheEmissiveVariant) {
    set_base({0, 0, 0, 1});
    set_map(assets::Material::StageSlot::Emissive, {0.5f, 0, 0, 1});
    set_map(assets::Material::StageSlot::EmissiveYellow, {0, 0.5f, 0, 1});
    set_map(assets::Material::StageSlot::EmissiveRed, {0, 0, 0.5f, 1});
    pass->set_alert_level(0);
    glm::vec3 c = render_floor();
    EXPECT_NEAR(c.r, 0.5f, 3e-3f); EXPECT_NEAR(c.g, 0.0f, 1e-3f); EXPECT_NEAR(c.b, 0.0f, 1e-3f);
    pass->set_alert_level(1);
    c = render_floor();
    EXPECT_NEAR(c.r, 0.0f, 1e-3f); EXPECT_NEAR(c.g, 0.5f, 3e-3f); EXPECT_NEAR(c.b, 0.0f, 1e-3f);
    pass->set_alert_level(2);
    c = render_floor();
    EXPECT_NEAR(c.r, 0.0f, 1e-3f); EXPECT_NEAR(c.g, 0.0f, 1e-3f); EXPECT_NEAR(c.b, 0.5f, 3e-3f);
    // No red variant: red alert falls back to the YELLOW map (spec §11.1).
    model->materials[0].stages[static_cast<std::size_t>(
        assets::Material::StageSlot::EmissiveRed)].texture_index = -1;
    c = render_floor();
    EXPECT_NEAR(c.r, 0.0f, 1e-3f); EXPECT_NEAR(c.g, 0.5f, 3e-3f); EXPECT_NEAR(c.b, 0.0f, 1e-3f);
}

// The alert choice is the MAIN bridge view's: a comm set (another ship's
// room) always shows the default emissive.
TEST_F(BridgePbrFrame, CommSetShowsTheDefaultEmissiveWhateverTheAlert) {
    set_base({0, 0, 0, 1});
    set_map(assets::Material::StageSlot::Emissive, {0.5f, 0, 0, 1});
    set_map(assets::Material::StageSlot::EmissiveRed, {0, 0, 0.5f, 1});
    pass->set_alert_level(2);
    const glm::vec3 c = render_as_comm_set();
    EXPECT_NEAR(c.r, 0.5f, 3e-3f);
    EXPECT_NEAR(c.b, 0.0f, 1e-3f);
}

// Debug views show no emissive: "light only" (2) is received light, and the
// channel views (6, 7) show their channel exactly.
TEST_F(BridgePbrFrame, DebugViewsShowNoEmissive) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    for (auto v : {renderer::BridgeDebugView::LightOnly, renderer::BridgeDebugView::Roughness}) {
        pass->set_debug_view(v);
        model->materials[0].stages[static_cast<std::size_t>(
            assets::Material::StageSlot::Emissive)].texture_index = -1;
        const glm::vec3 before = render_floor();
        set_map(assets::Material::StageSlot::Emissive, {0.5f, 0.5f, 0.5f, 1.0f});
        const glm::vec3 after = render_floor();
        for (int i = 0; i < 3; ++i)
            EXPECT_NEAR(after[i], before[i], 1e-5f) << static_cast<int>(v) << " " << i;
    }
    pass->set_debug_view(renderer::BridgeDebugView::Off);
}

// Probe captures hold the glow (spec 2026-10-17-bridge-reflection-layers D1;
// this test asserted the opposite before): a black wall that glows green
// shows green in a smooth metal floor's reflection, through both legacy
// cubes (green = base 0, yellow/red = base 1).
TEST_F(BridgePbrFrame, ProbeCaptureIncludesEmissive) {
    use_red_wall_corner(/*wall=*/{0.0f, 0.0f, 0.0f});
    model->textures.push_back(solid_1x1({0.0f, 1.0f, 0.0f, 1.0f}));
    model->materials[1].stages[static_cast<std::size_t>(
        assets::Material::StageSlot::Emissive)].texture_index =
        static_cast<int>(model->textures.size()) - 1;
    set_floor_override(/*rough=*/0.05f, /*metal=*/1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->set_probe_scales({1.0f, 1.0f, 1.0f, 1.0f, 1.0f});
    pass->request_probe_capture();
    for (int state : {0, 1}) {
        pass->set_probe_state(state, 1.0f);      // settled on that state's base
        const glm::vec3 c = render_floor();
        EXPECT_FLOAT_EQ(pass->base_weight(state), 1.0f) << state;
        EXPECT_GT(c.g, 0.3f) << state;
        EXPECT_LT(c.r, 0.02f) << state;
    }
}

TEST_F(BridgePbrFrame, EmissiveUnitIsUnboundAfterRender) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Emissive, {0.5f, 0.5f, 0.5f, 1.0f});
    render_floor();
    glActiveTexture(GL_TEXTURE0 + renderer::kBridgeEmissiveUnit);
    GLint bound = -1;
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
    EXPECT_EQ(bound, 0);
    glActiveTexture(GL_TEXTURE0);
}

// ── Emitter glow (spec 2026-10-08-bridge-emitters §11.2) ───────────────────

TEST_F(BridgePbrFrame, FlatGlowAddsItsColour) {
    set_base({0, 0, 0, 1});
    pass->set_glow(handle(), {{0, 2, {0.4f, 0.2f, 0.1f}, 0.0f}});
    const glm::vec3 c = render_floor();
    EXPECT_NEAR(c.r, 0.4f, 3e-3f); EXPECT_NEAR(c.g, 0.2f, 3e-3f); EXPECT_NEAR(c.b, 0.1f, 3e-3f);
}

// level 1 removes the received light (the dip), so the pixel is the glow
// alone: albedo x rgb.
TEST_F(BridgePbrFrame, TextureGlowIsTheAlbedoTimesItsColour) {
    set_base({0.5f, 0.25f, 0.1f, 1.0f});
    pass->set_glow(handle(), {{0, 1, {2.0f, 2.0f, 2.0f}, 1.0f}});
    const glm::vec3 c = render_floor();
    EXPECT_NEAR(c.r, 1.0f, 5e-3f); EXPECT_NEAR(c.g, 0.5f, 5e-3f); EXPECT_NEAR(c.b, 0.2f, 5e-3f);
}

// src emissive multiplies the alert's map, and REPLACES the texture-level
// default (which would add another 0.5).
TEST_F(BridgePbrFrame, EmissiveGlowMultipliesTheMapAndReplacesTheDefault) {
    set_base({0, 0, 0, 1});
    set_map(assets::Material::StageSlot::Emissive, {0.5f, 0.5f, 0.5f, 1.0f});
    pass->set_glow(handle(), {{0, 0, {0.2f, 0.4f, 1.0f}, 0.0f}});
    const glm::vec3 c = render_floor();
    EXPECT_NEAR(c.r, 0.1f, 3e-3f); EXPECT_NEAR(c.g, 0.2f, 3e-3f); EXPECT_NEAR(c.b, 0.5f, 3e-3f);
}

TEST_F(BridgePbrFrame, GlowLevelDipsTheReceivedLight) {
    set_base({1, 1, 1, 1});
    const glm::vec3 lit = render_floor();
    ASSERT_GT(lit.r, 0.1f);
    pass->set_glow(handle(), {{0, 2, {0.0f, 0.0f, 0.0f}, 0.0f}});
    EXPECT_NEAR(render_floor().r, lit.r, 1e-4f);          // level 0: an ordinary receiver
    pass->set_glow(handle(), {{0, 2, {0.0f, 0.0f, 0.0f}, 0.5f}});
    // The dip halves LINEAR received light; displayed that is ~0.73x (the
    // 2.2 curve), so only bound it.
    const float half = render_floor().r;
    EXPECT_GT(half, 0.3f * lit.r);
    EXPECT_LT(half, 0.95f * lit.r);
    pass->set_glow(handle(), {{0, 2, {0.0f, 0.0f, 0.0f}, 1.0f}});
    EXPECT_LT(render_floor().r, 1e-3f);
}

// The dip is for DIFFUSE only: a glowing screen is still glass, and keeps its
// reflection at any level. A smooth metal floor shows the red wall through
// the probe; a black glow at level 1 on it changes nothing.
TEST_F(BridgePbrFrame, GlowLevelNeverDimsTheReflection) {
    use_red_wall_corner();
    set_floor_override(/*rough=*/0.05f, /*metal=*/1.0f);
    pass->set_probe_origin({60.0f, 0.0f, 40.0f});
    pass->request_probe_capture();
    ASSERT_TRUE(pass->pbr_enabled());
    render_floor();   // first render captures the probes; compare settled frames
    const glm::vec3 plain = render_floor();
    ASSERT_GT(plain.r, 0.05f);
    ASSERT_GT(plain.r, plain.g * 1.5f);                  // the floor shows the red wall
    pass->set_glow(handle(), {{0, 2, {0.0f, 0.0f, 0.0f}, 1.0f}});
    const glm::vec3 glowing = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(glowing[i], plain[i], 1e-4f) << i;
}

TEST_F(BridgePbrFrame, GlowAppliesOnlyToItsMeshAndModel) {
    set_base({0, 0, 0, 1});
    pass->set_glow(handle(), {{1, 2, {0.5f, 0.5f, 0.5f}, 0.0f}});   // another mesh
    EXPECT_LT(render_floor().r, 1e-3f);
    pass->set_glow(handle() + 1, {{0, 2, {0.5f, 0.5f, 0.5f}, 0.0f}}); // another model
    EXPECT_LT(render_floor().r, 1e-3f);
    pass->clear_glow();
    EXPECT_EQ(pass->glow_count(), 0u);
}

TEST_F(BridgePbrFrame, ACommSetNeverGlows) {
    set_base({0, 0, 0, 1});
    pass->set_glow(handle(), {{0, 2, {0.5f, 0.5f, 0.5f}, 0.0f}});
    EXPECT_LT(render_as_comm_set().r, 1e-3f);
}

TEST_F(BridgePbrFrame, GlowNeverDirtiesTheProbes) {
    pass->request_probe_capture();
    render_floor();                              // captures
    ASSERT_TRUE(pass->probes_settled());
    pass->set_glow(handle(), {{0, 2, {1.0f, 1.0f, 1.0f}, 1.0f}});
    EXPECT_TRUE(pass->probes_settled());
}

// Spec §11.4: capture colours dirty the probes; live colours never do.
TEST_F(BridgePbrFrame, LiveSpotColourNeverDirtiesTheProbes) {
    renderer::BridgeSpot sp{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f}, 0.9f, 0.5f, 200.0f,
                            glm::vec3(0.0f)};
    sp.has_capture = true;
    sp.capture_radiance[0] = glm::vec3(100.0f);
    pass->request_probe_capture();
    render_floor();                              // captures
    ASSERT_TRUE(pass->probes_settled());
    pass->set_spots({sp});
    EXPECT_FALSE(pass->probes_settled());
    render_floor();
    ASSERT_TRUE(pass->probes_settled());
    pass->set_spot_radiance({glm::vec3(5000.0f)});
    EXPECT_TRUE(pass->probes_settled());
    sp.radiance = glm::vec3(7.0f);                         // live differs, capture same
    pass->set_spots({sp});
    EXPECT_TRUE(pass->probes_settled());
    sp.capture_radiance[1] = glm::vec3(3.0f);
    pass->set_spots({sp});
    EXPECT_FALSE(pass->probes_settled());
}

TEST_F(BridgePbrFrame, LiveSpotColourLightsTheFloor) {
    set_base({1, 1, 1, 1});
    renderer::Lighting dark;
    dark.ambient = glm::vec3(0.0f);
    renderer::BridgeSpot sp{{70.0f, 0.0f, 60.0f}, {0.0f, 0.0f, -1.0f}, 0.9f, 0.5f, 200.0f,
                            glm::vec3(0.0f)};
    sp.has_capture = true;
    pass->set_spots({sp});
    EXPECT_LT(render_floor_with(dark).r, 1e-3f);
    pass->set_spot_radiance({glm::vec3(2000.0f)});
    EXPECT_GT(render_floor_with(dark).r, 0.05f);
    pass->set_spot_radiance({glm::vec3(2000.0f), glm::vec3(1.0f)});   // extra entry ignored
    pass->set_spot_radiance({});                                       // missing: kept
    EXPECT_GT(render_floor_with(dark).r, 0.05f);
}

// Spec §13.1: at offline the texture-level default goes dark, but a
// material glow through the emission map still lights (reserve power).
TEST_F(BridgePbrFrame, OfflineDarkensTheDefaultButNotAMaterialGlow) {
    set_base({0, 0, 0, 1});
    set_map(assets::Material::StageSlot::Emissive, {0.5f, 0.5f, 0.5f, 1.0f});
    pass->set_alert_level(renderer::kBridgeStateOffline);
    EXPECT_LT(render_floor().r, 1e-3f);
    pass->set_glow(handle(), {{0, 0, {1.0f, 1.0f, 1.0f}, 0.0f}});
    EXPECT_NEAR(render_floor().r, 0.5f, 3e-3f);
    pass->clear_glow();
    pass->set_alert_level(0);
}

// ── Area lights: strips and panels (spec §16.3) ──────────────────────────────

namespace {
renderer::BridgeAreaLight area(glm::vec3 c, glm::vec3 u, glm::vec3 v, float range,
                               glm::vec3 radiance) {
    renderer::BridgeAreaLight a;
    a.center = c; a.half_u = u; a.half_v = v; a.range = range; a.radiance = radiance;
    return a;
}
}  // namespace

TEST_F(BridgePbrFrame, AnAreaLightLightsTheFloorInFrontOfIt) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 dark = render_floor();
    // 20 x 20 panel over the sample point, emitting down (cross(u, v) = -z).
    pass->set_area_lights({area({70, 0, 40}, {10, 0, 0}, {0, -10, 0}, 300.0f, glm::vec3(10.0f))});
    EXPECT_GT(render_floor().r, dark.r + 0.05f);
}

TEST_F(BridgePbrFrame, AnAreaLightFacingAwayLightsNothing) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 dark = render_floor();
    pass->set_area_lights({area({70, 0, 40}, {10, 0, 0}, {0, 10, 0}, 300.0f, glm::vec3(10.0f))});
    EXPECT_NEAR(render_floor().r, dark.r, 1e-3f);
}

TEST_F(BridgePbrFrame, NoAreaLightsRendersExactlyAsBefore) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    const glm::vec3 before = render_floor();
    EXPECT_EQ(pass->set_area_lights({}), 0u);
    const glm::vec3 after = render_floor();
    EXPECT_EQ(before, after);
}

TEST_F(BridgePbrFrame, AreaLightsBeyondTheCapAreDroppedAndCounted) {
    std::vector<renderer::BridgeAreaLight> many(
        renderer::kBridgeMaxAreaLights + 3,
        area({0, 0, 50}, {1, 0, 0}, {0, -1, 0}, 100.0f, glm::vec3(1.0f)));
    EXPECT_EQ(pass->set_area_lights(many), 3u);
    EXPECT_EQ(pass->area_light_count(), static_cast<std::size_t>(renderer::kBridgeMaxAreaLights));
    render_floor();
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

TEST_F(BridgePbrFrame, SettingAreaLightsMarksTheProbesDirtyButColoursDoNot) {
    use_red_wall_corner();
    pass->request_probe_capture();
    render_floor();                              // captures
    ASSERT_TRUE(pass->probes_settled());
    pass->set_area_lights({area({0, 0, 50}, {1, 0, 0}, {0, -1, 0}, 100.0f, glm::vec3(1.0f))});
    EXPECT_FALSE(pass->probes_settled());
    render_floor();                              // captures
    EXPECT_TRUE(pass->probes_settled());
    pass->set_area_radiance({glm::vec3(5.0f)});
    EXPECT_TRUE(pass->probes_settled());
    pass->set_area_lights({});
    EXPECT_FALSE(pass->probes_settled());
}

TEST_F(BridgePbrFrame, AnAreaLightNeverMakesLitDiffuseBloom) {
    set_base({1, 1, 1, 1});
    set_floor_override(1.0f, 0.0f);
    // 100, not 1e4: specular is deliberately UNCAPPED (spec §9.5), so a huge
    // radiance on a close, overhead, fully-rough panel pushes it past the
    // bound too -- that's correct, not a bug. 100 still drives diffuse ~10x
    // past the ceiling (proving the cap) while keeping the rough-dielectric
    // specular small.
    pass->set_area_lights({area({70, 0, 10}, {50, 0, 0}, {0, -50, 0}, 300.0f, glm::vec3(100.0f))});
    EXPECT_LT(render_floor().r, renderer::kBridgeLighting.diffuse_max + 0.25f);
}

// Spec §16.8: two JOINED halves of a strip light the floor under their joint
// like the one strip they replace; unjoined, their highlights add.
TEST_F(BridgePbrFrame, JoinedStripHalvesMatchOneStripAtTheJoint) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_floor_override(0.3f, 0.0f);                       // glossy enough to show the highlight
    sample_ = {70.0f, 0.0f, 0.0f};
    // V = normalize((0, 0.6, 1)), zero x-component: the strip runs along x
    // one unit above the floor, so the reflection's nearest point on each
    // half clamps to that half's OWN joined end -- exactly the joint.
    //
    // Deliberately NEAR-FIELD (the strip sits 1 unit above the sampled
    // floor point): this is the regime of the live bug (a snapped strip
    // washing the surface it sits close to). At FAR field (the strip ~20
    // units up) the joined measurement comes in ~9% below the single
    // rectangle's -- a known limit of the join weighting (spec §16.8,
    // "Known limit") -- so this test does not exercise that distance.
    eye_ = {70.0f, 30.0f, 50.0f};
    target_ = sample_;
    auto strip = [&](glm::vec3 c, float half_len, int joins) {
        renderer::BridgeAreaLight a = area(c, {half_len, 0, 0}, {0, -0.25f, 0}, 300.0f,
                                           glm::vec3(2.0f));
        a.joins = joins;
        return a;
    };
    pass->set_area_lights({strip({70, 0, 1}, 20.0f, 0)});
    const float one = render_floor().r;
    pass->set_area_lights({strip({60, 0, 1}, 10.0f, 2), strip({80, 0, 1}, 10.0f, 1)});
    const float joined = render_floor().r;
    pass->set_area_lights({strip({60, 0, 1}, 10.0f, 0), strip({80, 0, 1}, 10.0f, 0)});
    const float unjoined = render_floor().r;
    // Review item 10 (deferred T4): tightened from 0.02 (measured diff
    // 0.0025) to 0.008 -- two 8-bit colour steps (1/255 ~ 0.0039 each).
    EXPECT_NEAR(joined, one, 0.008f);
    EXPECT_GT(unjoined, joined + 0.01f);                  // the doubling this guards against
}

// ── A spot projects its surface's texture ──────────────────────────────────
// Spec 2026-12-14-bridge-spot-texture-projection.
namespace {

// A 2x2 RGBA8 texture, NEAREST: (u<.5, v<.5) red, (u>.5, v<.5) green,
// (u<.5, v>.5) blue, (u>.5, v>.5) white.
assets::Texture quadrant_2x2() {
    GLuint t = 0;
    glGenTextures(1, &t);
    glBindTexture(GL_TEXTURE_2D, t);
    const unsigned char px[16] = {255, 0, 0, 255,   0, 255, 0, 255,
                                  0, 0, 255, 255,   255, 255, 255, 255};
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 2, 2, 0, GL_RGBA, GL_UNSIGNED_BYTE, px);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glBindTexture(GL_TEXTURE_2D, 0);
    return assets::Texture(t, 2, 2, false);
}

// Grey floor (mesh 0) and a "lamp" quad on the wall x = 0 (mesh 1): y in
// [-50, 50] -> U 0..1, z in [10, 110] -> V 0..1, textured with `lamp`.
// with_uvs false: every uv of the lamp is 0 (a mesh authored without UVs).
std::unique_ptr<assets::Model> make_lamp_room(assets::Texture lamp, bool with_uvs = true) {
    auto m = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {0.0f, 0.0f, 0.0f});
    const glm::vec3 c[4] = {{0, -50, 10}, {0, 50, 10}, {0, 50, 110}, {0, -50, 110}};
    assets::MeshCpu cpu;
    append_quad(cpu, c, {1, 0, 0}, glm::ivec2(-1));
    for (auto& v : cpu.vertices)
        v.uv = with_uvs ? glm::vec2((v.position.y + 50.0f) / 100.0f,
                                    (v.position.z - 10.0f) / 100.0f)
                        : glm::vec2(0.0f);
    cpu.material_index = 1;
    cpu.node_index = 0;
    m->meshes[1] = assets::upload_mesh(cpu);
    m->meshes[1].set_cpu_data(cpu);
    m->textures[1] = std::move(lamp);
    return m;
}

bool finite3(glm::vec3 v) {
    return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

}  // namespace

class BridgeSpotProjectionFrame : public BridgePbrFrame {
protected:
    const glm::vec3 spot_pos_{1.0f, 0.0f, 60.0f};
    const glm::vec3 centre_{25.0f, 0.0f, 0.0f};   // where the beam meets the floor
    renderer::BridgeSpot spot() const {
        return {spot_pos_, glm::normalize(centre_ - spot_pos_),
                std::cos(glm::radians(20.0f)), std::cos(glm::radians(30.0f)),
                300.0f, glm::vec3(4000.0f)};
    }
    /// spot(), projecting the lamp (mesh 1) with the frame the binding
    /// would resolve for it.
    renderer::BridgeSpot projecting(float soft = 0.0f, float roll = 0.0f) const {
        const renderer::MeshUvFrame f =
            renderer::mesh_uv_frame(*model, glm::mat3(1.0f), 1);
        EXPECT_TRUE(f.valid);
        renderer::BridgeSpot sp = spot();
        sp.project_mesh = 1;
        sp.project_soft = soft;
        sp.project_roll = roll;
        sp.project_uv_min = f.uv_min;
        sp.project_uv_max = f.uv_max;
        sp.project_u = f.u_dir;
        sp.project_v = f.v_dir;
        return sp;
    }
    void project(float soft = 0.0f, float roll = 0.0f) {
        pass->set_spots({projecting(soft, roll)}, handle());
    }
    glm::vec3 at(glm::vec3 floor_point) {
        sample_ = floor_point;
        renderer::Lighting dark;
        dark.ambient = {0.0f, 0.0f, 0.0f};
        return render_floor_with(dark);
    }
    void expect_same(glm::vec3 a, glm::vec3 b) {
        for (int i = 0; i < 3; ++i) EXPECT_EQ(a[i], b[i]) << i;
    }
};

TEST_F(BridgeSpotProjectionFrame, TheLampsUvFrameFollowsItsSurface) {
    model = make_lamp_room(quadrant_2x2());
    const renderer::MeshUvFrame f = renderer::mesh_uv_frame(*model, glm::mat3(1.0f), 1);
    ASSERT_TRUE(f.valid);
    EXPECT_NEAR(f.uv_min.x, 0.0f, 1e-5f);
    EXPECT_NEAR(f.uv_max.y, 1.0f, 1e-5f);
    EXPECT_GT(f.u_dir.y, 0.99f);     // U runs along world +y on the lamp
    EXPECT_GT(f.v_dir.z, 0.99f);     // V runs along world +z
    EXPECT_FALSE(renderer::mesh_uv_frame(*model, glm::mat3(1.0f), 7).valid);
    EXPECT_FALSE(renderer::mesh_uv_frame(*model, glm::mat3(1.0f), -1).valid);
}

// Each quadrant of the lamp's texture lands on the floor the same way up as
// it sits on the lamp: more U toward world +y, more V further from the wall
// (the lamp's +z, tipped onto the floor by the spot's downward axis).
TEST_F(BridgeSpotProjectionFrame, EachTextureQuadrantLandsWhereTheSurfaceShowsIt) {
    model = make_lamp_room(quadrant_2x2());
    pass->set_spots({spot()});
    const glm::vec3 plain = at({17.0f, -10.0f, 0.0f});
    ASSERT_GT(plain.r, 0.05f);
    EXPECT_NEAR(plain.r, plain.g, 1e-3f);
    project();
    const glm::vec3 red = at({17.0f, -10.0f, 0.0f});
    const glm::vec3 green = at({17.0f, 10.0f, 0.0f});
    const glm::vec3 blue = at({33.0f, -10.0f, 0.0f});
    const glm::vec3 white = at({33.0f, 10.0f, 0.0f});
    EXPECT_NEAR(red.r, plain.r, 1e-3f);          // a full-bright texel passes all the light
    EXPECT_LT(red.g, 1e-3f);   EXPECT_LT(red.b, 1e-3f);
    EXPECT_GT(green.g, 0.05f); EXPECT_LT(green.r, 1e-3f); EXPECT_LT(green.b, 1e-3f);
    EXPECT_GT(blue.b, 0.05f);  EXPECT_LT(blue.r, 1e-3f);  EXPECT_LT(blue.g, 1e-3f);
    EXPECT_GT(white.r, 0.05f);
    EXPECT_NEAR(white.r, white.g, 1e-3f);
    EXPECT_NEAR(white.r, white.b, 1e-3f);
    // A plain list replaces it: the frame without the option, exactly.
    pass->set_spots({spot()});
    expect_same(at({17.0f, -10.0f, 0.0f}), plain);
}

// A black texture blocks the light; a white one changes nothing.
TEST_F(BridgeSpotProjectionFrame, BlackBlocksAndWhitePasses) {
    model = make_lamp_room(solid_1x1({1, 1, 1, 1}));
    pass->set_spots({spot()});
    const glm::vec3 plain = at(centre_);
    project(0.3f);
    const glm::vec3 white = at(centre_);
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(white[i], plain[i], 1e-4f) << i;
    model = make_lamp_room(solid_1x1({0, 0, 0, 1}));
    project(0.3f);
    const glm::vec3 black = at(centre_);
    EXPECT_LT(black.r, 1e-3f);
    ASSERT_GT(plain.r, 0.05f);
}

// The option is a probe-signature input: turning it on queues a recapture,
// and the capture itself shows the projected (here: blocked) light. Pushing
// the same list again queues nothing.
TEST_F(BridgeSpotProjectionFrame, TheOptionRecapturesTheProbesOnce) {
    model = make_lamp_room(solid_1x1({0, 0, 0, 1}));
    pass->set_spots({spot()});
    pass->request_probe_capture();
    at(centre_);
    ASSERT_TRUE(pass->probes_settled());
    project();
    EXPECT_FALSE(pass->probes_settled());
    at(centre_);
    EXPECT_TRUE(pass->probes_settled());
    project();
    EXPECT_TRUE(pass->probes_settled());
}

// Every projection input moves the signature (so any change recaptures).
TEST_F(BridgeSpotProjectionFrame, EveryProjectionInputIsInTheProbeSignature) {
    model = make_lamp_room(quadrant_2x2());
    const renderer::BridgeSpot base = projecting(0.25f, 10.0f);
    pass->set_spots({base}, handle());
    const std::uint64_t sig = pass->probe_signature(0);
    auto differs = [&](renderer::BridgeSpot sp, unsigned long long h, const char* what) {
        pass->set_spots({sp}, h);
        EXPECT_NE(pass->probe_signature(0), sig) << what;
    };
    renderer::BridgeSpot sp = base;
    sp.project_mesh = 0;                 differs(sp, handle(), "mesh");
    sp = base; sp.project_soft = 0.5f;   differs(sp, handle(), "soft");
    sp = base; sp.project_roll = 20.0f;  differs(sp, handle(), "roll");
    sp = base; sp.project_uv_min.x = 0.25f; differs(sp, handle(), "uv min x");
    sp = base; sp.project_uv_min.y = 0.25f; differs(sp, handle(), "uv min y");
    sp = base; sp.project_uv_max.x = 0.75f; differs(sp, handle(), "uv max x");
    sp = base; sp.project_uv_max.y = 0.75f; differs(sp, handle(), "uv max y");
    sp = base; sp.project_u = {0, 0, 1};  differs(sp, handle(), "u axis");
    sp = base; sp.project_v = {0, 1, 0};  differs(sp, handle(), "v axis");
    differs(base, handle() + 8, "model (the texture's identity)");
    differs(spot(), handle(), "off");
    pass->set_spots({base}, handle());
    EXPECT_EQ(pass->probe_signature(0), sig);
}

// Roll and softness are held to the ranges the lighting document accepts.
TEST_F(BridgeSpotProjectionFrame, RollAndSoftnessAreClamped) {
    model = make_lamp_room(quadrant_2x2());
    auto sig = [&](float soft, float roll) {
        project(soft, roll);
        return pass->probe_signature(0);
    };
    EXPECT_EQ(sig(0.0f, 400.0f), sig(0.0f, 90.0f));
    EXPECT_EQ(sig(0.0f, -400.0f), sig(0.0f, -90.0f));
    EXPECT_NE(sig(0.0f, 90.0f), sig(0.0f, -90.0f));
    EXPECT_EQ(sig(7.0f, 0.0f), sig(1.0f, 0.0f));
    EXPECT_EQ(sig(-3.0f, 0.0f), sig(0.0f, 0.0f));
    // ...and in the frame: a roll past the range draws as the range's end.
    project(0.0f, 90.0f);
    const glm::vec3 quarter = at({17.0f, -10.0f, 0.0f});
    project(0.0f, 135.0f);
    expect_same(at({17.0f, -10.0f, 0.0f}), quarter);
}

// A projection that cannot be used leaves an ordinary spot: never a NaN.
TEST_F(BridgeSpotProjectionFrame, AnUnusableProjectionLightsPlain) {
    model = make_lamp_room(solid_1x1({0, 0, 0, 1}));
    pass->set_spots({spot()});
    const glm::vec3 plain = at(centre_);
    ASSERT_GT(plain.r, 0.05f);
    const std::uint64_t plain_sig = pass->probe_signature(0);   // after a draw: the room's box is known
    const float nan = std::numeric_limits<float>::quiet_NaN();
    const float inf = std::numeric_limits<float>::infinity();
    auto expect_plain = [&](renderer::BridgeSpot sp, unsigned long long h, const char* what) {
        pass->set_spots({sp}, h);
        EXPECT_EQ(pass->probe_signature(0), plain_sig) << what;
        const glm::vec3 c = at(centre_);
        for (int i = 0; i < 3; ++i) EXPECT_EQ(c[i], plain[i]) << what << " " << i;
    };
    renderer::BridgeSpot sp = projecting();
    expect_plain(sp, 0, "no model");
    sp.project_roll = nan;      expect_plain(sp, handle(), "roll nan");
    sp = projecting(); sp.project_soft = inf;    expect_plain(sp, handle(), "soft inf");
    sp = projecting(); sp.project_uv_max.x = nan; expect_plain(sp, handle(), "uv nan");
    sp = projecting(); sp.project_u.y = nan;      expect_plain(sp, handle(), "u nan");
    sp = projecting(); sp.project_v.z = inf;      expect_plain(sp, handle(), "v inf");
    // A mesh the model does not have, or a model that is gone: plain light.
    sp = projecting(); sp.project_mesh = 99;
    pass->set_spots({sp}, handle());
    expect_same(at(centre_), plain);
    pass->set_spots({projecting()}, handle() + 8);     // lookup() finds nothing
    expect_same(at(centre_), plain);
}

// Five projecting spots: the first four project, the fifth lights plain, and
// the draw stays clean.
TEST_F(BridgeSpotProjectionFrame, OnlyFourSpotsProject) {
    model = make_lamp_room(solid_1x1({0, 0, 0, 1}));
    const renderer::BridgeSpot sp = projecting();
    pass->set_spots({sp, sp, sp, sp, sp}, handle());
    const glm::vec3 five = at(centre_);
    pass->set_spots({spot()});
    const glm::vec3 one_plain = at(centre_);
    ASSERT_GT(one_plain.r, 0.05f);
    // Four blocked by the black texture, the fifth lights plain.
    for (int i = 0; i < 3; ++i) EXPECT_NEAR(five[i], one_plain[i], 1e-4f) << i;
}

// Roll 90 turns the picture a quarter turn about the beam (clockwise seen
// from the light): each quadrant's colour moves to the neighbouring one.
// Roll 0 is the frame without the field.
TEST_F(BridgeSpotProjectionFrame, RollTurnsThePictureAboutTheBeam) {
    model = make_lamp_room(quadrant_2x2());
    const glm::vec3 pts[4] = {{17.0f, -10.0f, 0.0f}, {17.0f, 10.0f, 0.0f},
                              {33.0f, -10.0f, 0.0f}, {33.0f, 10.0f, 0.0f}};
    renderer::BridgeSpot unset = projecting();
    pass->set_spots({unset}, handle());                       // roll left at its default
    glm::vec3 unrolled[4];
    for (int i = 0; i < 4; ++i) unrolled[i] = at(pts[i]);     // red, green, blue, white
    project(0.0f, 0.0f);
    for (int i = 0; i < 4; ++i) expect_same(at(pts[i]), unrolled[i]);
    project(0.0f, 90.0f);
    const glm::vec3 a = at(pts[0]), b = at(pts[1]), c = at(pts[2]), d = at(pts[3]);
    EXPECT_GT(a.b, 0.05f); EXPECT_LT(a.r, 1e-3f); EXPECT_LT(a.g, 1e-3f);   // was red: now blue
    EXPECT_GT(b.r, 0.05f); EXPECT_LT(b.g, 1e-3f); EXPECT_LT(b.b, 1e-3f);   // was green: now red
    EXPECT_GT(c.r, 0.05f); EXPECT_NEAR(c.r, c.g, 1e-3f); EXPECT_NEAR(c.r, c.b, 1e-3f);  // white
    EXPECT_GT(d.g, 0.05f); EXPECT_LT(d.r, 1e-3f); EXPECT_LT(d.b, 1e-3f);   // was white: now green
}

// A mesh authored without UVs projects the whole texture through a stable
// frame: with a flat texture that is a uniform tint, never black or NaN.
TEST_F(BridgeSpotProjectionFrame, AMeshWithoutUvsTintsTheLight) {
    model = make_lamp_room(solid_1x1({1.0f, 0.5f, 0.0f, 1.0f}), /*with_uvs=*/false);
    const renderer::MeshUvFrame f = renderer::mesh_uv_frame(*model, glm::mat3(1.0f), 1);
    ASSERT_TRUE(f.valid);
    EXPECT_EQ(f.uv_min, glm::vec2(0.0f));
    EXPECT_EQ(f.uv_max, glm::vec2(1.0f));
    EXPECT_EQ(f.u_dir, glm::vec3(0.0f));
    EXPECT_EQ(f.v_dir, glm::vec3(0.0f));
    pass->set_spots({spot()});
    const glm::vec3 plain = at(centre_);
    project(0.5f);
    const glm::vec3 tinted = at(centre_);
    ASSERT_TRUE(finite3(tinted));
    EXPECT_NEAR(tinted.r, plain.r, 1e-3f);       // red passes whole
    EXPECT_GT(tinted.g, 0.02f);                  // green in part
    EXPECT_LT(tinted.g, plain.g - 0.02f);
    EXPECT_LT(tinted.b, 1e-3f);                  // blue not at all
}

// A zero-area UV box (handed in directly) is one texel for the whole cone.
TEST_F(BridgeSpotProjectionFrame, AZeroAreaUvBoxIsAUniformTint) {
    model = make_lamp_room(quadrant_2x2());
    renderer::BridgeSpot sp = projecting();
    sp.project_uv_min = sp.project_uv_max = {0.75f, 0.25f};   // the green texel
    pass->set_spots({sp}, handle());
    for (glm::vec3 pt : {glm::vec3{17.0f, -10.0f, 0.0f}, glm::vec3{33.0f, 10.0f, 0.0f}}) {
        const glm::vec3 c = at(pt);
        ASSERT_TRUE(finite3(c));
        EXPECT_GT(c.g, 0.05f);
        EXPECT_LT(c.r, 1e-3f);
        EXPECT_LT(c.b, 1e-3f);
    }
}

// The cone's extremes (a needle, a half-space, an axis along the surface)
// and a degenerate U/V frame never put a NaN in the frame.
TEST_F(BridgeSpotProjectionFrame, ExtremeConesAndFramesStayFinite) {
    model = make_lamp_room(quadrant_2x2());
    // The third is outside the default cone and on screen (pixel 233, 41).
    const glm::vec3 pts[3] = {centre_, {17.0f, -10.0f, 0.0f}, {60.0f, 40.0f, 0.0f}};
    auto check = [&](renderer::BridgeSpot sp, const char* what) {
        pass->set_spots({sp}, handle());
        for (glm::vec3 pt : pts) {
            const glm::vec3 c = at(pt);
            EXPECT_TRUE(finite3(c)) << what;
            EXPECT_GE(std::min({c.r, c.g, c.b}), 0.0f) << what;
        }
    };
    renderer::BridgeSpot sp = projecting();
    sp.cos_inner = sp.cos_outer = 1.0f;          check(sp, "outer 0 degrees");
    sp = projecting(); sp.cos_inner = 0.5f; sp.cos_outer = 0.0f;   check(sp, "outer 90 degrees");
    sp = projecting(); sp.cos_inner = 0.0f; sp.cos_outer = -1.0f;  check(sp, "outer 180 degrees");
    sp = projecting(); sp.direction = {1.0f, 0.0f, 0.0f};          check(sp, "axis along the floor");
    sp = projecting(); sp.project_u = sp.project_v = sp.direction; check(sp, "U and V along the axis");
    sp = projecting(); sp.project_v = sp.project_u;                check(sp, "U parallel to V");
    sp = projecting(); sp.project_u = glm::vec3(0.0f);             check(sp, "no U");
    sp = projecting(); sp.direction = {0.0f, 0.0f, -1.0f};
    sp.project_u = sp.project_v = glm::vec3(0.0f);                 check(sp, "no frame, axis down");
}

// The projected textures' units are the pass's own: nothing stays bound on
// them, and the passes that never run the spots draw as they did.
TEST_F(BridgeSpotProjectionFrame, TheProjectionUnitsDoNotLeak) {
    model = make_lamp_room(solid_1x1({0, 0, 0, 1}));
    officer = make_green_officer();              // the skinned sub-pass shares the program state
    project();
    // Units other passes keep textures on across frames (the hull-decal
    // masks 8..11, whose "fallback is bound" cache the opaque pass trusts;
    // the planet atlas 12; the rock-puff hash 13) must come back untouched.
    const assets::Texture sentinel = solid_1x1({1, 0, 1, 1});
    for (int unit = 8; unit <= 13; ++unit) {
        glActiveTexture(static_cast<GLenum>(GL_TEXTURE0 + unit));
        glBindTexture(GL_TEXTURE_2D, sentinel.id());
    }
    glActiveTexture(GL_TEXTURE0);
    GLint max_units = 0;
    glGetIntegerv(GL_MAX_COMBINED_TEXTURE_IMAGE_UNITS, &max_units);
    ASSERT_LE(renderer::kBridgeSpotProjUnit0 + renderer::kBridgeMaxSpotProjections, max_units);
    at(centre_);                                 // render_impl checks glGetError
    for (int unit = 8; unit <= 13; ++unit) {
        if (unit == 9 || unit == 10) continue;   // the bridge pass's own BRDF LUT / emissive units
        glActiveTexture(static_cast<GLenum>(GL_TEXTURE0 + unit));
        GLint bound = -1;
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
        EXPECT_EQ(static_cast<GLuint>(bound), sentinel.id()) << unit;
        glBindTexture(GL_TEXTURE_2D, 0);
    }
    for (int k = 0; k < renderer::kBridgeMaxSpotProjections; ++k) {
        glActiveTexture(static_cast<GLenum>(GL_TEXTURE0 + renderer::kBridgeSpotProjUnit0 + k));
        GLint bound = -1;
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
        EXPECT_EQ(bound, 0) << k;
    }
    glActiveTexture(GL_TEXTURE0);
}

// Comm sets and the legacy (non-PBR) path never light from the spots, so a
// projecting spot changes nothing there.
TEST_F(BridgeSpotProjectionFrame, CommSetsAndTheLegacyPathIgnoreAProjectingSpot) {
    model = make_lamp_room(solid_1x1({1, 1, 1, 1}));
    sample_ = centre_;
    pass->set_spots({});
    const glm::vec3 comm = render_as_comm_set();
    pass->set_pbr_enabled(false);
    const glm::vec3 legacy = render_floor();
    pass->set_pbr_enabled(true);
    project();
    expect_same(render_as_comm_set(), comm);
    pass->set_pbr_enabled(false);
    expect_same(render_floor(), legacy);
}

// clear_spots drops the projection with the spots.
TEST_F(BridgeSpotProjectionFrame, ClearingTheSpotsClearsTheProjection) {
    model = make_lamp_room(solid_1x1({0, 0, 0, 1}));
    at(centre_);                                 // a draw: the room's box is known
    const std::uint64_t empty_sig = pass->probe_signature(0);
    project();
    pass->clear_spots();
    EXPECT_EQ(pass->probe_signature(0), empty_sig);
    pass->set_spots({spot()});
    const glm::vec3 plain = at(centre_);
    EXPECT_GT(plain.r, 0.05f);                   // not blocked by the old black slide
}

// The blur level comes from the size of the texture that is bound.
TEST(BridgeSpotProjectionLod, FollowsTheBoundTexturesSize) {
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(0.5f, 256, 256), 3.5f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(1.0f, 1024, 64), 9.0f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(0.5f, 1024, 1024),
                    renderer::spot_projection_lod(0.5f, 256, 256) + 1.0f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(0.0f, 512, 512), 0.0f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(1.0f, 1, 1), 0.0f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(1.0f, 2, 2), 0.0f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(1.0f, 0, 0), 0.0f);
    EXPECT_FLOAT_EQ(renderer::spot_projection_lod(9.0f, 256, 256), 7.0f);
}
