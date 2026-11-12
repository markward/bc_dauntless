// native/tests/renderer/bridge_blend_test.cc
//
// NiAlphaProperty blending on bridge and comm-screen sets (spec
// 2026-11-12-nialphaproperty-transparency §6.4): a set shape whose material
// enables blending draws see-through, after the set's solid shapes, with no
// depth write; a solid room renders byte-identically beside it. Drawn
// through the real BridgePass and bridge.frag. Skips cleanly without a GL
// context. Room: bridge_test_room.h's two-mesh corner.
#include <gtest/gtest.h>
#include <glad/glad.h>

#include "bridge_test_room.h"

#include <renderer/bridge_pass.h>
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
#include <assets/skeleton.h>
#include <assets/texture.h>

#include <glm/glm.hpp>

#include <algorithm>
#include <cstddef>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {

constexpr int kWin = 256;

using bridge_test_room::append_quad;
using bridge_test_room::lookup_fn;
using bridge_test_room::make_two_mesh_corner;
using bridge_test_room::solid_1x1;

// The view: straight at the red wall (x = 0) from x = 150, centred at
// height 60. Screen right is +Y, screen up is +Z.
const glm::vec3 kEye = {150.0f, 0.0f, 60.0f};
const glm::vec3 kTarget = {0.0f, 0.0f, 60.0f};

scenegraph::Camera wall_camera() {
    scenegraph::Camera cam;
    cam.eye = kEye;
    cam.target = kTarget;
    cam.up = {0.0f, 0.0f, 1.0f};
    cam.aspect = 1.0f;
    cam.near = 0.5f;
    cam.far = 2000.0f;
    return cam;
}

// Adds a quad in the plane x = `x` (60 by default) (normal +X, facing the camera) spanning
// y0..y1, z0..z1, with a 1x1 `rgba` Base and a blending (6, 7) material. It
// is walked FIRST (ahead of the floor and the wall), so it only shows the
// wall behind it when it is drawn after the solid shapes and writes no
// depth.
void add_blended_quad(assets::Model& m, float y0, float y1, float z0, float z1,
                      glm::vec4 rgba, float x = 60.0f, bool no_sorter = false) {
    const glm::vec3 c[4] = {{x, y0, z0}, {x, y1, z0}, {x, y1, z1}, {x, y0, z1}};
    assets::MeshCpu cpu;
    append_quad(cpu, c, {1, 0, 0}, glm::ivec2(1, 2));
    cpu.material_index = static_cast<int>(m.materials.size());
    cpu.node_index = 0;
    m.meshes.push_back(assets::upload_mesh(cpu));
    m.meshes.back().set_cpu_data(cpu);
    m.textures.push_back(solid_1x1(rgba));
    assets::Material mat;
    mat.stages[static_cast<std::size_t>(assets::Material::StageSlot::Base)].texture_index =
        static_cast<int>(m.textures.size()) - 1;
    mat.blend_enabled = true;
    mat.blend_src_factor = 6;   // SRC_ALPHA
    mat.blend_dst_factor = 7;   // ONE_MINUS_SRC_ALPHA
    mat.no_sorter = no_sorter;
    m.materials.push_back(mat);
    auto& walk = m.nodes[0].meshes;
    walk.insert(walk.begin(), static_cast<int>(m.meshes.size()) - 1);
}

// A one-bone skinned "officer" (sub-pass B draws any Pass::Bridge model with
// a skeleton): one opaque quad in the plane x = `x`, facing the camera,
// spanning y0..y1, z0..z1, with a 1x1 `rgb` Base. The bone is identity at
// bind, so the palette leaves the quad where it is authored.
std::unique_ptr<assets::Model> make_quad_officer(float x, float y0, float y1, float z0,
                                                 float z1, glm::vec3 rgb) {
    auto m = std::make_unique<assets::Model>();
    const glm::vec3 c[4] = {{x, y0, z0}, {x, y1, z0}, {x, y1, z1}, {x, y0, z1}};
    assets::MeshCpu cpu;
    append_quad(cpu, c, {1, 0, 0}, glm::ivec2(1, 2));
    for (auto& v : cpu.vertices) {
        v.bone_indices = glm::u8vec4(0, 0, 0, 0);
        v.bone_weights = glm::u8vec4(255, 0, 0, 0);
    }
    cpu.material_index = 0;
    cpu.node_index = 0;
    m->meshes.push_back(assets::upload_mesh(cpu));
    m->meshes.back().set_cpu_data(cpu);
    m->textures.push_back(solid_1x1(glm::vec4(rgb, 1.0f)));
    assets::Material mat;
    mat.stages[static_cast<std::size_t>(assets::Material::StageSlot::Base)].texture_index = 0;
    m->materials.push_back(mat);
    assets::Node root;
    root.name = "root";
    root.parent_index = -1;
    root.local_transform = glm::mat4(1.0f);
    root.meshes = {0};
    m->nodes.push_back(std::move(root));
    m->root_node = 0;
    assets::Bone bone;
    bone.name = "Bip01";
    m->skeleton.bones.push_back(bone);
    m->skeleton.root_bone_index = 0;
    return m;
}

class BridgeBlend : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window> w;
    std::unique_ptr<renderer::Pipeline> p;
    std::unique_ptr<renderer::BridgePass> pass;
    renderer::HdrTarget target;

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(kWin, kWin, "bridge-blend-test", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        p = std::make_unique<renderer::Pipeline>();
        pass = std::make_unique<renderer::BridgePass>();
        pass->set_ao_enabled(false);
    }

    /// Renders `model` as the main bridge (Pass::Bridge, no set filter) and
    /// returns the RGBA float pixels, bottom row first. `officer` (a skinned
    /// model, sub-pass B) is drawn beside it when given.
    std::vector<float> render(const assets::Model& model,
                              const assets::Model* officer = nullptr) {
        scenegraph::World world;
        auto iid = world.create_instance(
            reinterpret_cast<scenegraph::ModelHandle>(&model));
        world.set_world_transform(iid, glm::mat4(1.0f));
        world.set_pass(iid, scenegraph::Pass::Bridge);
        if (officer != nullptr) {
            auto oid = world.create_instance(
                reinterpret_cast<scenegraph::ModelHandle>(officer));
            world.set_world_transform(oid, glm::mat4(1.0f));
            world.set_pass(oid, scenegraph::Pass::Bridge);
        }
        // A bright set: a wall-facing (+X) white surface gets the downlight's
        // middle share, which at ambient 0.6 reads only ~0.37.
        renderer::Lighting lighting;
        lighting.ambient = {1.5f, 1.5f, 1.5f};
        target.resize(kWin, kWin);
        target.bind();
        glViewport(0, 0, kWin, kWin);
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        pass->render(world, wall_camera(), *p, lookup_fn, lighting,
                     scenegraph::Pass::Bridge, 0);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
        std::vector<float> px(static_cast<std::size_t>(kWin) * kWin * 4);
        glReadPixels(0, 0, kWin, kWin, GL_RGBA, GL_FLOAT, px.data());
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        return px;
    }

    static glm::ivec2 to_screen(glm::vec3 p_world) {
        const scenegraph::Camera cam = wall_camera();
        const glm::vec4 clip = cam.proj_matrix() * cam.view_matrix() * glm::vec4(p_world, 1.0f);
        const glm::vec2 ndc = glm::vec2(clip) / clip.w;
        return {static_cast<int>((ndc.x * 0.5f + 0.5f) * kWin),
                static_cast<int>((ndc.y * 0.5f + 0.5f) * kWin)};
    }

    /// Mean RGB over the 9x9 block at the centre of the view.
    static glm::vec3 centre_mean(const std::vector<float>& px) {
        glm::vec3 sum(0.0f);
        int n = 0;
        for (int y = kWin / 2 - 4; y <= kWin / 2 + 4; ++y)
            for (int x = kWin / 2 - 4; x <= kWin / 2 + 4; ++x) {
                const std::size_t i = (static_cast<std::size_t>(y) * kWin + x) * 4;
                sum += glm::vec3(px[i], px[i + 1], px[i + 2]);
                ++n;
            }
        return sum / static_cast<float>(n);
    }
};

}  // namespace

TEST_F(BridgeBlend, BlendedShapeShowsWallBehind) {
    // The quad covers the view's centre, in front of the red wall.
    {
        auto room = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
        add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {1.0f, 1.0f, 1.0f, 0.0f});
        const glm::vec3 c = centre_mean(render(*room));
        // Alpha 0: the wall shows through, untouched by the quad.
        EXPECT_GT(c.r, 0.2f) << c.r << " " << c.g << " " << c.b;
        EXPECT_LT(c.g, 0.1f * c.r) << c.r << " " << c.g << " " << c.b;
        EXPECT_LT(c.b, 0.1f * c.r) << c.r << " " << c.g << " " << c.b;
    }
    {
        auto room = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
        add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {1.0f, 1.0f, 1.0f, 1.0f});
        const glm::vec3 c = centre_mean(render(*room));
        // Alpha 255: the white quad covers the wall (the downlight shades it).
        for (int i = 0; i < 3; ++i)
            EXPECT_GT(c[i], 150.0f / 255.0f) << i << ": " << c.r << " " << c.g << " " << c.b;
    }
}

TEST_F(BridgeBlend, SolidRoomUnchanged) {
    // The floor's texture carries alpha 0.5 (no NiAlphaProperty, so it is
    // opaque): a solid draw that inherited a blended output mode would show.
    auto alone = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
    alone->textures[0] = solid_1x1({0.6f, 0.6f, 0.6f, 0.5f});
    auto with_quad = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
    with_quad->textures[0] = solid_1x1({0.6f, 0.6f, 0.6f, 0.5f});
    // A half-transparent quad in the view's top-left corner (-Y is screen
    // left, +Z screen up).
    constexpr float y0 = -50.0f, y1 = -30.0f, z0 = 85.0f, z1 = 105.0f;
    add_blended_quad(*with_quad, y0, y1, z0, z1, {0.2f, 0.9f, 0.3f, 0.5f});

    // The quad's screen box, 2 px wider, must sit in the top-left quadrant.
    const glm::ivec2 a = to_screen({60.0f, y0, z0});
    const glm::ivec2 b = to_screen({60.0f, y1, z1});
    const int x_lo = std::min(a.x, b.x) - 2, x_hi = std::max(a.x, b.x) + 2;
    const int y_lo = std::min(a.y, b.y) - 2, y_hi = std::max(a.y, b.y) + 2;
    ASSERT_GE(x_lo, 0);
    ASSERT_LT(x_hi, kWin / 2);
    ASSERT_GT(y_lo, kWin / 2);
    ASSERT_LT(y_hi, kWin);

    const std::vector<float> before = render(*alone);
    const std::vector<float> with = render(*with_quad);
    // And after it: no GL state or uniform leaks into the next frame.
    const std::vector<float> after = render(*alone);

    // The blended draw really happened inside its box.
    const glm::ivec2 mid = (a + b) / 2;
    const std::size_t mi = (static_cast<std::size_t>(mid.y) * kWin + mid.x) * 4;
    EXPECT_NE(std::memcmp(&before[mi], &with[mi], 3 * sizeof(float)), 0);

    int diffs_outside = 0;
    for (int y = 0; y < kWin; ++y)
        for (int x = 0; x < kWin; ++x) {
            if (x >= x_lo && x <= x_hi && y >= y_lo && y <= y_hi) continue;
            const std::size_t i = (static_cast<std::size_t>(y) * kWin + x) * 4;
            if (std::memcmp(&before[i], &with[i], 4 * sizeof(float)) != 0) ++diffs_outside;
        }
    EXPECT_EQ(diffs_outside, 0);
    EXPECT_EQ(std::memcmp(before.data(), after.data(), before.size() * sizeof(float)), 0);
}

TEST_F(BridgeBlend, SortsFarToNearUnlessNoSorter) {
    // Two half-transparent quads over the view's centre: green near (x = 90),
    // blue far (x = 60). add_blended_quad puts each new quad first in the
    // walk, so green (added last) walks first: near, then far -- the order a
    // sort must undo.
    {
        auto room = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
        add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {0.0f, 0.0f, 1.0f, 0.5f}, 60.0f);
        add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {0.0f, 1.0f, 0.0f, 0.5f}, 90.0f);
        const glm::vec3 c = centre_mean(render(*room));
        // Sorted far to near: blue, then green over it.
        EXPECT_GT(c.g, c.b * 1.3f) << c.r << " " << c.g << " " << c.b;
    }
    {
        auto room = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
        add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {0.0f, 0.0f, 1.0f, 0.5f}, 60.0f,
                         /*no_sorter=*/true);
        add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {0.0f, 1.0f, 0.0f, 0.5f}, 90.0f,
                         /*no_sorter=*/true);
        const glm::vec3 c = centre_mean(render(*room));
        // "No sorter": walk order, green (near) first, then blue over it.
        EXPECT_GT(c.b, c.g * 1.3f) << c.r << " " << c.g << " " << c.b;
    }
}

TEST_F(BridgeBlend, BlendedShapeDrawsOverOfficers) {
    // A blue officer (x = 30) stands between the red wall and a half-
    // transparent green set shape (x = 60), all over the view's centre. The
    // officer writes depth; the blended shape must draw after it (after every
    // solid writer, spec 2026-11-12 §6.4), so the centre is green over blue.
    // Drawn before the officers, the shape would blend over the wall and the
    // officer would then overwrite it: no green at all.
    auto room = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
    add_blended_quad(*room, -15.0f, 15.0f, 45.0f, 75.0f, {0.0f, 1.0f, 0.0f, 0.5f});
    auto officer = make_quad_officer(30.0f, -20.0f, 20.0f, 40.0f, 80.0f, {0.0f, 0.0f, 1.0f});
    const glm::vec3 c = centre_mean(render(*room, officer.get()));
    EXPECT_GT(c.g, 0.1f) << c.r << " " << c.g << " " << c.b;
    EXPECT_GT(c.b, 0.1f) << c.r << " " << c.g << " " << c.b;
    EXPECT_LT(c.r, 0.1f * c.b) << c.r << " " << c.g << " " << c.b;
}

TEST_F(BridgeBlend, OfficerAloneCoversTheWall) {
    // The control for the test above: the officer quad really draws, opaque
    // and blue, over the wall at the view's centre.
    auto room = make_two_mesh_corner({0.6f, 0.6f, 0.6f}, {1.0f, 0.0f, 0.0f});
    auto officer = make_quad_officer(30.0f, -20.0f, 20.0f, 40.0f, 80.0f, {0.0f, 0.0f, 1.0f});
    const glm::vec3 c = centre_mean(render(*room, officer.get()));
    EXPECT_GT(c.b, 0.2f) << c.r << " " << c.g << " " << c.b;
    EXPECT_LT(c.r, 0.1f * c.b) << c.r << " " << c.g << " " << c.b;
    EXPECT_LT(c.g, 0.1f * c.b) << c.r << " " << c.g << " " << c.b;
}
