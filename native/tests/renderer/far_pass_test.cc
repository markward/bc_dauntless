// native/tests/renderer/far_pass_test.cc
//
// FarPass (far-tier spec §3, "Impostor geometry"): each distant catalogue rock
// is ONE camera-facing quad per instance, drawn by impostor.vert LINKED WITH
// the existing opaque.frag (compiled with IMPOSTOR_VIEWS) and textured from
// the rock's 64-view impostor atlas, blending the views around the eye
// (rock-blend, 2026-10-03; impostor_blend_gl_test.cc pins the blend). These
// tests pin:
//   * the atlas's row order against the screen (u_uv_flip_y) -- AtlasOrientation;
//   * the sense of the atlas normal (n.right, n.up, n.dir) as opaque.frag
//     rebuilds it -- LightingSide;
//   * that an impostor of a sphere looks like the sphere's mesh drawn through
//     draw_model from the baked direction -- MatchesTheMeshWithinTolerance;
//   * one instanced draw per non-empty bin that has an atlas.
//
// The atlas is rasterised HERE, on the CPU, from an analytic sphere using the
// bake's own view basis (renderer::far::make_view_basis, a copy of
// native/src/rockgen/src/impostor.cc:make_basis) and the bake's own screen
// mapping (screen.y = (half - sy) / (2 half) * size: y grows DOWN in a cell),
// so the test atlas is laid out exactly as rockgen lays out a real one.
//
// The GL fixture follows minor_pass_test.cc: a hidden renderer::Window,
// GTEST_SKIP only when no GL context exists, pixel readback.

#include <gtest/gtest.h>
#include <array>

#include <glad/glad.h>
#include <glm/glm.hpp>
#include <glm/gtc/matrix_transform.hpp>

#include <renderer/far_field.h>
#include <renderer/far_pass.h>
#include <renderer/frame.h>
#include <renderer/hdr_target.h>
#include <renderer/pipeline.h>
#include <renderer/scuff_texture.h>
#include <renderer/speck.h>
#include <renderer/window.h>

#include <assets/material.h>
#include <assets/mesh.h>
#include <assets/model.h>
#include <assets/texture.h>

#include <scenegraph/camera.h>
#include <scenegraph/world.h>

// skinned_bridge_test.cc defines STB_IMAGE_WRITE_IMPLEMENTATION in this
// binary; include the same header copy so the declarations match it.
#include "../../third_party/glfw/deps/stb_image_write.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>
#ifdef _WIN32
#include <process.h>
#else
#include <unistd.h>
#endif

#include "support/content_root.h"

namespace {

namespace far = renderer::far;

constexpr int kW = 128;
constexpr int kH = 128;

// Every catalogue rock's bound radius at load scale 1 (constraints.md).
constexpr float kBoundMu = 57.142857f;
// The bake's per-view cell size and grid (rock-blend: 8x8 octahedral, 64 px).
constexpr int kViewSize = 64;
constexpr int kGrid = 8;
// A near-level baked view: oct (i, j) = (4, 6), (a, b) = (1/7, 5/7), so
// dir (glTF) = (1, 1, 5) / sqrt(27), dir.y = 0.19 (an even grid has no
// exactly level view).
constexpr int kLevelView = 6 * kGrid + 4;

const glm::vec3 kRed(200.0f, 60.0f, 40.0f);
const glm::vec3 kBlue(40.0f, 70.0f, 200.0f);

// rockgen's impostor_view_dirs(): the 8x8 octahedral layout, glTF frame.
std::vector<glm::vec3> view_dirs() { return far::oct_view_dirs(kGrid); }

struct Atlas {
    assets::Image albedo;
    assets::Image normal;
};

// The 64-view atlas of a sphere of radius kBoundMu (glTF frame) whose upper
// hemisphere (glTF +y == BC +Z) is `upper` and lower is `lower`, laid out as
// rockgen's bake_impostor lays it out: view v in cell (v % 8, v / 8), half
// extent = radius * 1.02, screen y DOWN, normal = (n.right, n.up, n.dir).
Atlas sphere_atlas(glm::vec3 upper, glm::vec3 lower) {
    const int canvas = kGrid * kViewSize;
    Atlas a;
    for (assets::Image* img : {&a.albedo, &a.normal}) {
        img->width = img->height = static_cast<std::uint32_t>(canvas);
        img->format = assets::Image::Format::RGBA8;
        img->pixels.assign(static_cast<std::size_t>(canvas) * canvas * 4, 0);
    }
    const float R = kBoundMu;
    const float half = R * 1.02f;
    const auto dirs = view_dirs();
    for (int view = 0; view < kGrid * kGrid; ++view) {
        const far::ViewBasis b = far::make_view_basis(dirs[static_cast<std::size_t>(view)]);
        const int ox = (view % kGrid) * kViewSize;
        const int oy = (view / kGrid) * kViewSize;
        for (int py = 0; py < kViewSize; ++py) {
            for (int px = 0; px < kViewSize; ++px) {
                // Inverse of the bake's screen mapping at the pixel centre.
                const float sx = ((static_cast<float>(px) + 0.5f) / kViewSize * 2.0f - 1.0f) * half;
                const float sy = (1.0f - (static_cast<float>(py) + 0.5f) / kViewSize * 2.0f) * half;
                const float rr = sx * sx + sy * sy;
                if (rr > R * R) continue;
                const float z = std::sqrt(R * R - rr);
                const glm::vec3 p = sx * b.right + sy * b.up + z * b.dir;
                const glm::vec3 n = p / R;
                const glm::vec3 c = p.y > 0.0f ? upper : lower;
                const std::size_t i =
                    (static_cast<std::size_t>(oy + py) * canvas + static_cast<std::size_t>(ox + px)) * 4;
                a.albedo.pixels[i + 0] = static_cast<std::uint8_t>(c.r);
                a.albedo.pixels[i + 1] = static_cast<std::uint8_t>(c.g);
                a.albedo.pixels[i + 2] = static_cast<std::uint8_t>(c.b);
                a.albedo.pixels[i + 3] = 255;
                const glm::vec3 nv(glm::dot(n, b.right), glm::dot(n, b.up), glm::dot(n, b.dir));
                for (int k = 0; k < 3; ++k)
                    a.normal.pixels[i + static_cast<std::size_t>(k)] = static_cast<std::uint8_t>(
                        glm::clamp(nv[k] * 0.5f + 0.5f, 0.0f, 1.0f) * 255.0f);
                a.normal.pixels[i + 3] = 255;
            }
        }
    }
    return a;
}

// The same sphere as a mesh in BC model axes (glTF positions through
// far::gltf_to_bc()), with a 1x64 base texture: rows 0..31 `upper`, 32..63
// `lower`, and v = stack / stacks from the glTF +y pole, so v < 0.5 is the
// upper hemisphere. An even stack count puts a ring exactly on the equator.
assets::Model make_sphere_model(glm::vec3 upper, glm::vec3 lower) {
    const glm::mat3 M = far::gltf_to_bc();
    const int stacks = 48, slices = 64;
    const float R = kBoundMu;
    assets::MeshCpu cpu;
    for (int i = 0; i <= stacks; ++i) {
        const float th = 3.14159265f * static_cast<float>(i) / stacks;
        for (int j = 0; j <= slices; ++j) {
            const float ph = 2.0f * 3.14159265f * static_cast<float>(j) / slices;
            const glm::vec3 g(std::sin(th) * std::cos(ph), std::cos(th), std::sin(th) * std::sin(ph));
            assets::MeshCpu::Vertex v;
            v.position = M * (g * R);
            v.normal = M * g;
            v.uv = glm::vec2(static_cast<float>(j) / slices, static_cast<float>(i) / stacks);
            cpu.vertices.push_back(v);
        }
    }
    auto idx = [&](int i, int j) { return static_cast<std::uint32_t>(i * (slices + 1) + j); };
    auto tri = [&](std::uint32_t a, std::uint32_t b, std::uint32_t c) {
        const glm::vec3 A = cpu.vertices[a].position, B = cpu.vertices[b].position,
                        C = cpu.vertices[c].position;
        const glm::vec3 n = glm::cross(B - A, C - A);
        if (glm::length(n) < 1e-6f) return;               // pole sliver
        if (glm::dot(n, A + B + C) < 0.0f) std::swap(b, c);   // CCW from outside
        cpu.indices.insert(cpu.indices.end(), {a, b, c});
    };
    for (int i = 0; i < stacks; ++i)
        for (int j = 0; j < slices; ++j) {
            tri(idx(i, j), idx(i + 1, j), idx(i + 1, j + 1));
            tri(idx(i, j), idx(i + 1, j + 1), idx(i, j + 1));
        }
    cpu.material_index = 0;

    assets::Model m;
    m.meshes.push_back(assets::upload_mesh(cpu));
    assets::Node node;
    node.parent_index = -1;
    node.local_transform = glm::mat4(1.0f);
    node.meshes = {0};
    m.nodes.push_back(node);
    m.root_node = 0;

    assets::Image img;
    img.width = 1;
    img.height = 64;
    img.format = assets::Image::Format::RGBA8;
    for (int row = 0; row < 64; ++row) {
        const glm::vec3 c = row < 32 ? upper : lower;
        img.pixels.insert(img.pixels.end(), {static_cast<std::uint8_t>(c.r),
                                             static_cast<std::uint8_t>(c.g),
                                             static_cast<std::uint8_t>(c.b), 255});
    }
    m.textures.push_back(assets::upload_image(img, /*generate_mipmaps=*/false));

    assets::Material mat;
    mat.diffuse = glm::vec3(1.0f);
    mat.emissive = glm::vec3(0.0f);
    mat.stages[static_cast<std::size_t>(assets::Material::StageSlot::Base)].texture_index = 0;
    m.materials.push_back(mat);
    return m;
}

std::uint64_t handle_of(const assets::Model& m) {
    return static_cast<std::uint64_t>(reinterpret_cast<std::uintptr_t>(&m));
}

const assets::Model* lookup_handle(std::uint64_t h) {
    return reinterpret_cast<const assets::Model*>(static_cast<std::uintptr_t>(h));
}

// The baked view `view`'s direction and in-plane axes in BC axes, for a rock
// at the identity rotation -- exactly what FarField::build emits.
struct BcView { glm::vec3 dir, right, up; };
BcView bc_view(int view) {
    const glm::mat3 M = far::gltf_to_bc();
    const far::ViewBasis b = far::make_view_basis(view_dirs()[static_cast<std::size_t>(view)]);
    return {M * b.dir, M * b.right, M * b.up};
}

// One impostor of radius `r` at `centre` (identity rotation), seen from
// baked view `view`'s direction -- far::make_impostor, so exactly that one
// view at weight 1 -- fully on (dither weight 1).
far::ImpostorBin one_impostor_bin(int rock, int view, glm::vec3 centre, float r) {
    far::ImpostorBin bin;
    bin.rock = rock;
    bin.items.push_back(far::make_impostor(view_dirs(), centre + bc_view(view).dir * 8.0f, centre,
                                           glm::mat3(1.0f), r, -1.0f));
    return bin;
}

class FarPassGLTest : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window> w;
    std::unique_ptr<renderer::Pipeline> pipeline;

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(kW, kH, "far-pass-test", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        pipeline = std::make_unique<renderer::Pipeline>();
    }

    void TearDown() override {
        if (!w) return;
        renderer::reset_scuff_normal_texture();
        renderer::reset_decal_mask_sampler();
        renderer::reset_model_radius_cache();
    }

    // A camera `dist` away along the baked view `view`, BC +Z up (level for a
    // near-horizontal view), framing a rock of radius 1 at `centre`.
    static scenegraph::Camera view_camera(int view, glm::vec3 centre, float dist) {
        scenegraph::Camera c;
        c.eye = centre + bc_view(view).dir * dist;
        c.target = centre;
        c.up = glm::vec3(0.0f, 0.0f, 1.0f);
        c.fov_y_rad = glm::radians(35.0f);
        c.aspect = 1.0f;
        c.near = 0.1f;
        c.far = 100.0f;
        return c;
    }

    void clear_framebuffer() {
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        glViewport(0, 0, kW, kH);
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glEnable(GL_DEPTH_TEST);
        glDepthMask(GL_TRUE);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    }

    std::vector<unsigned char> read_frame() const {
        glBindFramebuffer(GL_READ_FRAMEBUFFER, 0);
        std::vector<unsigned char> buf(static_cast<std::size_t>(kW * kH * 4));
        glReadPixels(0, 0, kW, kH, GL_RGBA, GL_UNSIGNED_BYTE, buf.data());
        return buf;
    }

    static bool lit(const std::vector<unsigned char>& buf, int i) {
        return buf[static_cast<std::size_t>(i) * 4] + buf[static_cast<std::size_t>(i) * 4 + 1] +
                   buf[static_cast<std::size_t>(i) * 4 + 2] > 0;
    }

    static int lit_pixels(const std::vector<unsigned char>& buf) {
        int n = 0;
        for (int i = 0; i < kW * kH; ++i) n += lit(buf, i) ? 1 : 0;
        return n;
    }

    std::vector<unsigned char> draw_impostors(renderer::FarPass& pass,
                                              const std::vector<far::ImpostorBin>& bins,
                                              const scenegraph::Camera& cam,
                                              const renderer::Lighting& lighting) {
        clear_framebuffer();
        pass.render_impostors(bins, cam, *pipeline, lighting, /*ambient_scale=*/1.0f,
                              /*rim_strength=*/0.0f);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
        return read_frame();
    }

    std::vector<unsigned char> draw_major(const assets::Model& model, const glm::mat4& world,
                                          const scenegraph::Camera& cam,
                                          const renderer::Lighting& lighting) {
        clear_framebuffer();
        scenegraph::World sg;
        const auto iid = sg.create_instance(static_cast<scenegraph::ModelHandle>(handle_of(model)));
        sg.set_world_transform(iid, world);
        renderer::FrameSubmitter submitter;
        submitter.submit_opaque_instance(
            sg, iid, cam, *pipeline,
            [](scenegraph::ModelHandle h) { return lookup_handle(h); }, lighting);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
        return read_frame();
    }
};

}  // namespace

// A rock whose upper half (BC +Z) is red and lower half blue, drawn as an
// impostor with the camera level, shows red in the upper half of the screen
// and blue in the lower. Pins u_uv_flip_y: the wrong value swaps the halves.
TEST_F(FarPassGLTest, AtlasOrientation) {
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    ASSERT_TRUE(pass.atlas_loaded(0));

    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    ASSERT_LT(std::abs(bc_view(kLevelView).dir.z), 0.2f) << "precondition: a near-level view";
    ASSERT_GT(bc_view(kLevelView).up.z, 0.98f) << "precondition: the view's up is BC +Z";
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);

    renderer::Lighting l;            // flat ambient only: the colour is the albedo
    l.ambient = glm::vec3(1.0f);
    const auto px = draw_impostors(pass, {one_impostor_bin(0, kLevelView, centre, 1.0f)}, cam, l);
    ASSERT_GT(lit_pixels(px), kW * kH / 10) << "the impostor is on screen";

    int red_up = 0, blue_up = 0, red_down = 0, blue_down = 0;
    for (int y = 0; y < kH; ++y)
        for (int x = 0; x < kW; ++x) {
            const std::size_t i = (static_cast<std::size_t>(y) * kW + x) * 4;
            if (!lit(px, y * kW + x)) continue;
            const bool red = px[i] > px[i + 2] + 40;
            const bool blue = px[i + 2] > px[i] + 40;
            // Readback row 0 is the BOTTOM. The view looks 11 degrees down
            // (an even oct grid has no level view), which drops the equator
            // ~5 px below centre: compare bands clear of it.
            const bool upper = y >= kH / 2 + 8, lower = y < kH / 2 - 8;
            red_up += upper && red;
            blue_up += upper && blue;
            red_down += lower && red;
            blue_down += lower && blue;
        }
    EXPECT_GT(red_up, 10 * std::max(1, blue_up)) << "upper half of the screen is red";
    EXPECT_GT(blue_down, 10 * std::max(1, red_down)) << "lower half of the screen is blue";
}

// Lit from BC +Z, the upper rows of the impostor are brighter than the lower
// rows. The quad's geometric normal is the (near-horizontal) view direction,
// so only the atlas normal can make that so. Pins u_normal_flip_g.
TEST_F(FarPassGLTest, LightingSide) {
    const glm::vec3 grey(180.0f, 180.0f, 180.0f);
    const Atlas atlas = sphere_atlas(grey, grey);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);

    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;
    l.ambient = glm::vec3(0.05f);
    l.directional_count = 1;
    l.directional_dir_ws[0] = glm::vec3(0.0f, 0.0f, 1.0f);   // toward the light
    l.directional_color[0] = glm::vec3(1.0f);
    const auto px = draw_impostors(pass, {one_impostor_bin(0, kLevelView, centre, 1.0f)}, cam, l);
    ASSERT_GT(lit_pixels(px), kW * kH / 10);

    double upper = 0.0, lower = 0.0;
    int n_upper = 0, n_lower = 0;
    for (int y = 0; y < kH; ++y)
        for (int x = 0; x < kW; ++x) {
            if (!lit(px, y * kW + x)) continue;
            const std::size_t i = (static_cast<std::size_t>(y) * kW + x) * 4;
            const double lum = px[i] + px[i + 1] + px[i + 2];
            if (y >= kH / 2) { upper += lum; ++n_upper; } else { lower += lum; ++n_lower; }
        }
    ASSERT_GT(n_upper, 0);
    ASSERT_GT(n_lower, 0);
    EXPECT_GT(upper / n_upper, 2.0 * (lower / n_lower))
        << "upper mean " << upper / n_upper << " lower mean " << lower / n_lower;
}

// The same sphere drawn through draw_model from the exact baked direction and
// through render_impostors: the mean RGB over the silhouette agrees within 10%
// per channel, and the silhouettes agree on >= 90% of their union.
TEST_F(FarPassGLTest, MatchesTheMeshWithinTolerance) {
    const int view = 5;   // an oblique view: dir.y (glTF) = 0.3125
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    const assets::Model sphere = make_sphere_model(kRed, kBlue);
    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const float r = 1.0f;
    const scenegraph::Camera cam = view_camera(view, centre, 8.0f);

    const BcView v = bc_view(view);
    renderer::Lighting l;
    l.ambient = glm::vec3(0.15f);
    l.directional_count = 1;
    l.directional_dir_ws[0] = glm::normalize(v.dir + 0.8f * v.up + 0.4f * v.right);
    l.directional_color[0] = glm::vec3(1.0f, 0.95f, 0.9f);

    const glm::mat4 world = glm::scale(glm::mat4(1.0f), glm::vec3(r / kBoundMu));
    const auto a = draw_major(sphere, world, cam, l);

    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    const auto b = draw_impostors(pass, {one_impostor_bin(0, view, centre, r)}, cam, l);
    ASSERT_EQ(pass.last_draw_calls(), 1);

    int both = 0, either = 0;
    double sum_a[3] = {0, 0, 0}, sum_b[3] = {0, 0, 0};
    int n_a = 0, n_b = 0;
    for (int i = 0; i < kW * kH; ++i) {
        const bool la = lit(a, i), lb = lit(b, i);
        both += la && lb;
        either += la || lb;
        for (int k = 0; k < 3; ++k) {
            if (la) sum_a[k] += a[static_cast<std::size_t>(i) * 4 + static_cast<std::size_t>(k)];
            if (lb) sum_b[k] += b[static_cast<std::size_t>(i) * 4 + static_cast<std::size_t>(k)];
        }
        n_a += la;
        n_b += lb;
    }
    ASSERT_GT(n_a, kW * kH / 10) << "the mesh is on screen";
    ASSERT_GT(n_b, 0) << "the impostor is on screen";
    const double agree = static_cast<double>(both) / either;
    std::printf("[far_pass_test] silhouette IoU %.4f; mean RGB mesh (%.1f %.1f %.1f) "
                "impostor (%.1f %.1f %.1f)\n",
                agree, sum_a[0] / n_a, sum_a[1] / n_a, sum_a[2] / n_a, sum_b[0] / std::max(1, n_b),
                sum_b[1] / std::max(1, n_b), sum_b[2] / std::max(1, n_b));
    EXPECT_GE(agree, 0.90) << "silhouette IoU " << agree;
    for (int k = 0; k < 3; ++k) {
        const double ma = sum_a[k] / n_a, mb = sum_b[k] / n_b;
        EXPECT_LE(std::abs(ma - mb), 0.10 * ma)
            << "channel " << k << ": mesh mean " << ma << ", impostor mean " << mb;
    }
}

// One draw per non-empty bin with an atlas. An empty bin draws nothing; a bin
// whose atlas file is missing is skipped (and its index stays unloaded). The
// count accumulates until reset_counts().
TEST_F(FarPassGLTest, DrawCountIsOnePerBinWithAnAtlas) {
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    renderer::FarPass pass;
    pass.set_atlas_paths({{"/nonexistent/far_pass_test/a0.png", "/nonexistent/far_pass_test/n0.png"},
                          {"/nonexistent/far_pass_test/a1.png", "/nonexistent/far_pass_test/n1.png"},
                          {"/nonexistent/far_pass_test/a2.png", "/nonexistent/far_pass_test/n2.png"},
                          {"/nonexistent/far_pass_test/a3.png", "/nonexistent/far_pass_test/n3.png"}});
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    pass.debug_set_atlas(1, atlas.albedo, atlas.normal);
    pass.debug_set_atlas(3, atlas.albedo, atlas.normal);

    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;
    l.ambient = glm::vec3(1.0f);

    std::vector<far::ImpostorBin> bins;
    bins.push_back(one_impostor_bin(0, kLevelView, centre + glm::vec3(0.0f, -1.5f, 0.0f), 0.5f));
    bins.push_back(far::ImpostorBin{1, {}});                                     // empty
    bins.push_back(one_impostor_bin(2, kLevelView, centre, 0.5f));               // no atlas
    bins.push_back(one_impostor_bin(3, kLevelView, centre + glm::vec3(0.0f, 1.5f, 0.0f), 0.5f));

    pass.reset_counts();
    const auto px = draw_impostors(pass, bins, cam, l);
    EXPECT_EQ(pass.last_draw_calls(), 2);
    EXPECT_GT(lit_pixels(px), 0);
    EXPECT_FALSE(pass.atlas_loaded(2)) << "a missing file leaves the index unloaded";
    EXPECT_TRUE(pass.atlas_loaded(3));

    draw_impostors(pass, bins, cam, l);
    EXPECT_EQ(pass.last_draw_calls(), 4) << "counts accumulate until reset_counts()";
    pass.reset_counts();
    EXPECT_EQ(pass.last_draw_calls(), 0);

    // Nothing but an empty bin and an atlas-less bin: no draw, no pixels.
    const auto none = draw_impostors(pass, {bins[1], bins[2]}, cam, l);
    EXPECT_EQ(pass.last_draw_calls(), 0);
    EXPECT_EQ(lit_pixels(none), 0);
}

// A failed atlas is not remembered across set_atlas_paths: paths that failed
// once are retried after a new path list arrives (here, a real committed atlas).
TEST_F(FarPassGLTest, SetAtlasPathsForgetsFailures) {
    const std::string dir =
        (test_support::project_root() / "native" / "assets" / "rocks" / "majors" /
         "carbonaceous_01").string();
    renderer::FarPass pass;
    pass.set_atlas_paths({{"/nonexistent/far_pass_test/a0.png", "/nonexistent/far_pass_test/n0.png"}});
    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;
    l.ambient = glm::vec3(1.0f);
    const std::vector<far::ImpostorBin> bins = {one_impostor_bin(0, kLevelView, centre, 0.5f)};

    pass.reset_counts();
    draw_impostors(pass, bins, cam, l);
    ASSERT_EQ(pass.last_draw_calls(), 0) << "precondition: the missing atlas failed";

    pass.set_atlas_paths({{dir + "/impostor_base.png", dir + "/impostor_normal.png"}});
    pass.reset_counts();
    draw_impostors(pass, bins, cam, l);
    EXPECT_EQ(pass.last_draw_calls(), 1) << "new paths are tried, not the remembered failure";
    EXPECT_TRUE(pass.atlas_loaded(0));
}

// has_atlas loads lazily and reports a missing file as false.
TEST_F(FarPassGLTest, HasAtlasReportsAMissingFile) {
    renderer::FarPass pass;
    pass.set_atlas_paths({{"/nonexistent/far_pass_test/a0.png", "/nonexistent/far_pass_test/n0.png"}});
    EXPECT_FALSE(pass.has_atlas(0));
    EXPECT_FALSE(pass.has_atlas(5)) << "no path at all";
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    EXPECT_TRUE(pass.has_atlas(0));
}

// dilate_coverage spreads colour into alpha-0 texels and never changes alpha.
TEST(FarPassCpu, DilateCoverage) {
    assets::Image img;
    img.width = 3;
    img.height = 1;
    img.format = assets::Image::Format::RGBA8;
    img.pixels = {0, 0, 0, 0, 100, 150, 200, 255, 0, 0, 0, 0};
    renderer::dilate_coverage(img, 1);
    EXPECT_EQ(img.pixels[0], 100);
    EXPECT_EQ(img.pixels[3], 0);
    EXPECT_EQ(img.pixels[8], 100);
    EXPECT_EQ(img.pixels[11], 0);
    EXPECT_EQ(img.pixels[7], 255);
}

// Rings: a texel two steps from the coverage is filled only by a second pass.
TEST(FarPassCpu, DilateCoverageGrowsOneRingPerPass) {
    assets::Image img;
    img.width = 3;
    img.height = 1;
    img.format = assets::Image::Format::RGBA8;
    img.pixels = {90, 30, 10, 255, 0, 0, 0, 0, 0, 0, 0, 0};
    assets::Image one = img;
    renderer::dilate_coverage(one, 1);
    EXPECT_EQ(one.pixels[4], 90);
    EXPECT_EQ(one.pixels[8], 0) << "two rings away: not reached by one pass";
    renderer::dilate_coverage(img, 2);
    EXPECT_EQ(img.pixels[8], 90);
    EXPECT_EQ(img.pixels[9], 30);
    EXPECT_EQ(img.pixels[11], 0);
}

// ---- Specks (far-tier Task 6) --------------------------------------------

namespace {

constexpr int kFluxSize = 256;

// A camera `dist` away from `centre` along baked view `view`, BC +Z up, 35
// degree fov, square: the flux test's view for a rock at p = 2 px.
scenegraph::Camera flux_camera(int view, glm::vec3 centre, float dist) {
    scenegraph::Camera c;
    c.eye = centre + bc_view(view).dir * dist;
    c.target = centre;
    c.up = glm::vec3(0.0f, 0.0f, 1.0f);
    c.fov_y_rad = glm::radians(35.0f);
    c.aspect = 1.0f;
    c.near = 1.0f;
    c.far = 2000.0f;
    return c;
}

// Clear `t` to black, run `draw`, and return sum(r + g + b) over every pixel
// of the RGBA16F colour target, read back as floats.
template <class F>
double hdr_flux(renderer::HdrTarget& t, F&& draw) {
    t.bind();
    glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
    glEnable(GL_DEPTH_TEST);
    glDepthMask(GL_TRUE);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    draw();
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    std::vector<float> px(static_cast<std::size_t>(t.width()) * t.height() * 4);
    glBindFramebuffer(GL_READ_FRAMEBUFFER, t.fbo());
    glReadPixels(0, 0, t.width(), t.height(), GL_RGBA, GL_FLOAT, px.data());
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    double sum = 0.0;
    for (std::size_t i = 0; i < px.size(); i += 4) sum += px[i] + px[i + 1] + px[i + 2];
    return sum;
}

}  // namespace

// Flux continuity (spec §5): the same rock at p = 2 px drawn as a mesh, as an
// impostor and as a speck: summed linear radiance within 25% of each other.
TEST_F(FarPassGLTest, FluxContinuityAtTwoPixels) {
    // The target first: HdrTarget::resize binds on the ACTIVE unit.
    renderer::HdrTarget target;
    target.resize(kFluxSize, kFluxSize);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, 0);

    const glm::vec3 grey8(150.0f, 150.0f, 150.0f);
    const glm::vec3 avg_albedo = grey8 / 255.0f;
    const Atlas atlas = sphere_atlas(grey8, grey8);
    const assets::Model sphere = make_sphere_model(grey8, grey8);

    const int view = kLevelView;
    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const float r = 1.0f;
    const float p = 2.0f;
    scenegraph::Camera cam = flux_camera(view, centre, 1.0f);
    const float k = far::pixels_per_gu(cam.proj_matrix(), static_cast<float>(kFluxSize));
    cam = flux_camera(view, centre, r * k / p);

    const BcView v = bc_view(view);
    renderer::Lighting l;
    l.ambient = glm::vec3(0.05f);
    l.directional_count = 1;
    l.directional_dir_ws[0] = glm::normalize(v.dir + 0.8f * v.up + 0.4f * v.right);
    l.directional_color[0] = glm::vec3(1.0f, 0.95f, 0.9f);

    const glm::mat4 world = glm::scale(glm::mat4(1.0f), glm::vec3(r / kBoundMu));
    const double mesh = hdr_flux(target, [&] {
        scenegraph::World sg;
        const auto iid = sg.create_instance(static_cast<scenegraph::ModelHandle>(handle_of(sphere)));
        sg.set_world_transform(iid, world);
        renderer::FrameSubmitter submitter;
        submitter.submit_opaque_instance(
            sg, iid, cam, *pipeline,
            [](scenegraph::ModelHandle h) { return lookup_handle(h); }, l);
    });

    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    const double impostor = hdr_flux(target, [&] {
        pass.render_impostors({one_impostor_bin(0, view, centre, r)}, cam, *pipeline, l,
                              /*ambient_scale=*/1.0f, /*rim_strength=*/0.0f);
    });
    const double speck = hdr_flux(target, [&] {
        pass.render_specks({renderer::SpeckGpu{centre, p, avg_albedo, 1.0f}}, cam, *pipeline, l,
                           /*ambient_scale=*/1.0f, /*speck_gain=*/1.0f, kFluxSize, kFluxSize);
    });

    std::printf("[far_pass_test] flux at p = 2 px: mesh %.4f impostor %.4f speck %.4f\n", mesh,
                impostor, speck);
    ASSERT_GT(mesh, 0.0);
    EXPECT_NEAR(impostor, mesh, 0.25 * mesh);
    EXPECT_NEAR(speck, mesh, 0.25 * mesh);
    EXPECT_NEAR(speck, impostor, 0.25 * impostor);
}

// Premultiplied output, exactly: a lit speck with p < 1 (so a < 1 per texel)
// over white reads c*a + (1 - a). Straight alpha would read c*a*a + (1 - a).
// The ambient is scaled by ambient_scale as set_ambient_uniforms scales it.
// A non-empty list is one draw; GL state, including the blend function, is
// restored.
TEST_F(FarPassGLTest, SpeckOccludesABrightBackground) {
    renderer::HdrTarget target;            // first: resize binds on the ACTIVE unit
    target.resize(kW, kH);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, 0);

    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;                  // ambient only: c = albedo * ambient * scale
    l.ambient = glm::vec3(1.0f);
    l.directional_count = 0;               // Lighting defaults to one sun
    const float ambient_scale = 0.5f;
    const glm::vec3 albedo(0.6f, 0.4f, 0.2f);
    const float p = 0.8f;
    const float a = 3.14159265f * p * p / 4.0f;
    const glm::vec3 expect = albedo * ambient_scale * a + glm::vec3(1.0f - a);

    target.bind();
    glClearColor(1.0f, 1.0f, 1.0f, 1.0f);
    glEnable(GL_DEPTH_TEST);
    glDepthMask(GL_TRUE);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE);     // a caller's blend function, to be kept

    renderer::FarPass pass;
    pass.reset_counts();
    pass.render_specks({}, cam, *pipeline, l, ambient_scale, 1.0f, kW, kH);
    EXPECT_EQ(pass.last_draw_calls(), 0) << "an empty list draws nothing";
    pass.render_specks({renderer::SpeckGpu{centre, p, albedo, 1.0f}}, cam, *pipeline, l,
                       ambient_scale, 1.0f, kW, kH);
    EXPECT_EQ(pass.last_draw_calls(), 1);
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));

    std::vector<float> px(static_cast<std::size_t>(kW) * kH * 4);
    glBindFramebuffer(GL_READ_FRAMEBUFFER, target.fbo());
    glReadPixels(0, 0, kW, kH, GL_RGBA, GL_FLOAT, px.data());
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    int touched = 0;
    for (std::size_t i = 0; i < px.size(); i += 4) {
        if (px[i] == 1.0f && px[i + 1] == 1.0f && px[i + 2] == 1.0f) continue;
        ++touched;
        for (int k = 0; k < 3; ++k)
            EXPECT_NEAR(px[i + static_cast<std::size_t>(k)], expect[k], 2.0f / 255.0f)
                << "texel " << i / 4 << " channel " << k;
    }
    EXPECT_EQ(touched, 4) << "p < 1: exactly the 2x2 block";

    // State is restored: blending off, depth writes on, the blend function kept.
    EXPECT_FALSE(glIsEnabled(GL_BLEND));
    GLboolean depth_write = GL_FALSE;
    glGetBooleanv(GL_DEPTH_WRITEMASK, &depth_write);
    EXPECT_TRUE(depth_write);
    GLint src = 0, dst = 0;
    glGetIntegerv(GL_BLEND_SRC_RGB, &src);
    glGetIntegerv(GL_BLEND_DST_RGB, &dst);
    EXPECT_EQ(src, GL_SRC_ALPHA);
    EXPECT_EQ(dst, GL_ONE);
    glBlendFunc(GL_ONE, GL_ZERO);
}

namespace {

// Speck-only flux (sum r+g+b over a float readback) of one ambient-lit speck
// of radius `p` px, its centre shifted by (ox, oy) framebuffer pixels from a
// pixel corner (the 256x256 target's centre).
struct SpeckFluxRig {
    renderer::Pipeline& pipeline;
    renderer::HdrTarget& target;
    renderer::FarPass pass;
    scenegraph::Camera cam = flux_camera(kLevelView, glm::vec3(0.0f), 100.0f);
    renderer::Lighting light;
    glm::vec3 albedo{0.5f, 0.4f, 0.3f};

    explicit SpeckFluxRig(renderer::Pipeline& p, renderer::HdrTarget& t) : pipeline(p), target(t) {
        light.ambient = glm::vec3(1.0f);
        light.directional_count = 0;       // Lighting defaults to one sun
    }

    double flux(float p, float ox, float oy) {
        const float k = far::pixels_per_gu(cam.proj_matrix(), static_cast<float>(kFluxSize));
        const float gu_per_px = glm::length(cam.eye - cam.target) / k;
        const glm::vec3 fwd = glm::normalize(cam.target - cam.eye);
        const glm::vec3 right = glm::normalize(glm::cross(fwd, cam.up));
        const glm::vec3 up = glm::cross(right, fwd);
        const glm::vec3 pos = cam.target + (ox * right + oy * up) * gu_per_px;
        return hdr_flux(target, [&] {
            pass.render_specks({renderer::SpeckGpu{pos, p, albedo, 1.0f}}, cam, pipeline, light,
                               1.0f, 1.0f, kFluxSize, kFluxSize);
        });
    }

    // pi p^2 * sum(albedo * ambient): the flux an area-weighted speck owes.
    double expected(float p) const {
        return 3.14159265 * p * p * (albedo.r + albedo.g + albedo.b);
    }
};

}  // namespace

// Ruling R12: speck flux is pi p^2 * colour on both sides of the p = 1 seam
// between the square and the disc, and through the band.
TEST_F(FarPassGLTest, SpeckFluxScalesAsPSquaredAcrossTheSeam) {
    renderer::HdrTarget target;
    target.resize(kFluxSize, kFluxSize);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, 0);
    SpeckFluxRig rig(*pipeline, target);
    for (float p : {0.99f, 1.0f, 1.01f, 1.5f, 2.0f}) {
        const double got = rig.flux(p, 0.0f, 0.0f);
        std::printf("[far_pass_test] speck flux p %.2f: %.4f (expected %.4f, ratio %.4f)\n", p,
                    got, rig.expected(p), got / rig.expected(p));
        EXPECT_NEAR(got / rig.expected(p), 1.0, 0.05) << "p = " << p;
    }
}

// Ruling R12: sub-pixel motion does not make a speck shimmer. 16 offsets (a
// 4x4 grid of quarter pixels, including the exact half-pixel alignments) at
// p = 1.0 and 1.5 (the ruling), and at 1.25, 1.75 and 1.9, where the disc
// carries most of the square -> disc cross-fade: max/min flux <= 1.10.
TEST_F(FarPassGLTest, SpeckFluxIsSteadyUnderSubPixelMotion) {
    renderer::HdrTarget target;
    target.resize(kFluxSize, kFluxSize);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, 0);
    SpeckFluxRig rig(*pipeline, target);
    for (float p : {1.0f, 1.25f, 1.5f, 1.75f, 1.9f}) {
        double lo = 1e30, hi = 0.0;
        for (int i = 0; i < 4; ++i)
            for (int j = 0; j < 4; ++j) {
                const double f = rig.flux(p, 0.25f * i, 0.25f * j);
                lo = std::min(lo, f);
                hi = std::max(hi, f);
            }
        std::printf("[far_pass_test] speck shimmer p %.2f: min %.4f max %.4f max/min %.4f\n", p,
                    lo, hi, hi / lo);
        ASSERT_GT(lo, 0.0);
        EXPECT_LE(hi / lo, 1.10) << "p = " << p;
    }
}

// Rock-fields Task 14: the screen-door dither only DISCARDS -- every pixel a
// dithered impostor keeps must shade exactly as the solid impostor's pixel
// there. (Live symptom: dithered sprites drew as RGB-tinted smooth blobs.)
TEST_F(FarPassGLTest, DitheredImpostorKeepsTheSolidShading) {
    const glm::vec3 grey(150.0f, 150.0f, 150.0f);
    const Atlas atlas = sphere_atlas(grey, grey);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    const glm::vec3 centre(0.0f, 0.0f, 0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;
    l.ambient = glm::vec3(0.2f);
    l.directional_count = 1;
    l.directional_dir_ws[0] = glm::normalize(glm::vec3(0.3f, -0.5f, 0.8f));
    l.directional_color[0] = glm::vec3(1.0f);

    const auto solid = draw_impostors(pass, {one_impostor_bin(0, kLevelView, centre, 1.0f)}, cam, l);
    ASSERT_GT(lit_pixels(solid), kW * kH / 10);
    for (const float dither : {-0.5f, 0.5f, -0.25f, 0.75f}) {
        far::ImpostorBin bin = one_impostor_bin(0, kLevelView, centre, 1.0f);
        bin.items[0].axis_y_dither.w = dither;
        const auto px = draw_impostors(pass, {bin}, cam, l);
        int kept = 0, worst = 0;
        for (int i = 0; i < kW * kH; ++i) {
            if (!lit(px, i)) continue;
            ++kept;
            for (int k = 0; k < 3; ++k) {
                const std::size_t j = static_cast<std::size_t>(i) * 4 + static_cast<std::size_t>(k);
                worst = std::max(worst, std::abs(int(px[j]) - int(solid[j])));
            }
        }
        EXPECT_GT(kept, 0) << "dither " << dither;
        EXPECT_LE(worst, 2) << "dither " << dither << ": a kept pixel shades differently";
    }
}

// Rock-fields perf (2026-10-03): REPORTS the CPU cost of render_impostors at
// ~85 sprites over 18 atlases against the same sprites in ONE bin, to decide
// whether packing atlases into one texture is worth it. Asserts nothing about
// time.
TEST_F(FarPassGLTest, ImpostorDrawCpuCostPerBinReport) {
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    renderer::FarPass pass;
    for (int i = 0; i < 18; ++i) pass.debug_set_atlas(i, atlas.albedo, atlas.normal);
    const scenegraph::Camera cam = view_camera(kLevelView, glm::vec3(0.0f), 8.0f);
    renderer::Lighting l;
    l.ambient = glm::vec3(1.0f);
    std::vector<far::ImpostorBin> many, one(1);
    for (int b = 0; b < 18; ++b) {
        far::ImpostorBin bin = one_impostor_bin(b, kLevelView, glm::vec3(0.1f * b, 0, 0), 0.05f);
        for (int k = 0; k < 4; ++k) bin.items.push_back(bin.items.front());
        many.push_back(bin);
        for (const auto& it : bin.items) one[0].items.push_back(it);
    }
    clear_framebuffer();
    for (const auto* set : {&many, &one}) {
        pass.render_impostors(*set, cam, *pipeline, l, 1.0f, 0.0f);   // warm (programs, buffers)
        glFinish();
        constexpr int kCalls = 200;
        const auto t0 = std::chrono::steady_clock::now();
        for (int i = 0; i < kCalls; ++i) pass.render_impostors(*set, cam, *pipeline, l, 1.0f, 0.0f);
        const double ms = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now() - t0).count() / kCalls;
        glFinish();
        std::printf("[impostor draw bench] %zu bins, %zu sprites: render_impostors CPU %.4f ms/call\n",
                    set->size(), set == &many ? std::size_t{90} : one[0].items.size(), ms);
    }
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// ── Rock fade (2026-10-03): translucent impostors ─────────────────────────────
// Distant rock impostors fade by real translucency, not the screen door:
// render_impostors_blended draws premultiplied (alpha =
// far::impostor_fade_alpha(axis_y_dither.w)), depth-tested, without depth writes.
namespace {
renderer::Lighting fade_lighting() {
    renderer::Lighting l;
    l.ambient = glm::vec3(0.2f);
    l.directional_count = 1;
    l.directional_dir_ws[0] = glm::normalize(glm::vec3(0.3f, -0.5f, 0.8f));
    l.directional_color[0] = glm::vec3(1.0f);
    return l;
}
far::ImpostorBin bin_with(int rock, glm::vec3 centre, float r, float dither) {
    far::ImpostorBin b = one_impostor_bin(rock, kLevelView, centre, r);
    b.items[0].axis_y_dither.w = dither;
    return b;
}
// Pixels lit in `ref` whose 4-neighbours are lit too (no silhouette edge).
std::vector<int> interior(const std::vector<unsigned char>& ref, int w, int h) {
    auto on = [&](int x, int y) {
        const std::size_t i = (static_cast<std::size_t>(y) * w + x) * 4;
        return ref[i] + ref[i + 1] + ref[i + 2] > 0;
    };
    std::vector<int> v;
    for (int y = 1; y < h - 1; ++y)
        for (int x = 1; x < w - 1; ++x)
            if (on(x, y) && on(x - 1, y) && on(x + 1, y) && on(x, y - 1) && on(x, y + 1))
                v.push_back(y * w + x);
    return v;
}
// Mean |luminance(p) - luminance(right neighbour)| over `px` (interior pixels).
double neighbour_variation(const std::vector<unsigned char>& f, const std::vector<int>& px) {
    double s = 0.0;
    for (int i : px) {
        const std::size_t a = static_cast<std::size_t>(i) * 4, b = a + 4;
        s += std::abs((f[a] + f[a + 1] + f[a + 2]) - (f[b] + f[b + 1] + f[b + 2])) / 3.0;
    }
    return px.empty() ? 0.0 : s / static_cast<double>(px.size());
}
}  // namespace

TEST_F(FarPassGLTest, BlendedImpostorIsTranslucentWithoutAGrid) {
    const glm::vec3 grey(150.0f, 150.0f, 150.0f);
    const Atlas atlas = sphere_atlas(grey, grey);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    const glm::vec3 centre(0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    const renderer::Lighting l = fade_lighting();

    const auto solid = draw_impostors(pass, {bin_with(0, centre, 1.0f, 0.0f)}, cam, l);
    const std::vector<int> in = interior(solid, kW, kH);
    ASSERT_GT(in.size(), static_cast<std::size_t>(kW * kH / 10));
    const auto dithered = draw_impostors(pass, {bin_with(0, centre, 1.0f, -0.5f)}, cam, l);

    for (const float dither : {-0.5f, 0.25f}) {   // alpha 0.5 (fading in), 0.75 (fading out)
        const float alpha = far::impostor_fade_alpha(dither);
        clear_framebuffer();
        pass.render_impostors_blended({bin_with(0, centre, 1.0f, dither)}, cam, *pipeline, l, 1.0f, 0.0f);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
        const auto blended = read_frame();
        int worst = 0;
        for (int i : in)
            for (int k = 0; k < 3; ++k) {
                const std::size_t j = static_cast<std::size_t>(i) * 4 + static_cast<std::size_t>(k);
                const int want = static_cast<int>(std::lround(alpha * solid[j]));
                worst = std::max(worst, std::abs(int(blended[j]) - want));
            }
        EXPECT_LE(worst, 2) << "alpha " << alpha << ": not alpha x the solid shading over black";
        if (dither < 0.0f) {
            const double vb = neighbour_variation(blended, in), vd = neighbour_variation(dithered, in);
            std::printf("[rock fade] neighbour variation: blended %.2f, dithered %.2f\n", vb, vd);
            EXPECT_GT(vd, 20.0) << "precondition: the screen door shows a grid";
            EXPECT_LT(vb, 0.1 * vd) << "a translucent impostor shows no grid";
        }
    }
}

TEST_F(FarPassGLTest, BlendedImpostorIsDepthTestedAndWritesNoDepth) {
    const Atlas red = sphere_atlas(kRed, kRed), blue = sphere_atlas(kBlue, kBlue);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, red.albedo, red.normal);
    pass.debug_set_atlas(1, blue.albedo, blue.normal);
    const glm::vec3 centre(0.0f);
    const glm::vec3 nearer = centre + bc_view(kLevelView).dir * 2.0f;   // toward the eye
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;
    l.ambient = glm::vec3(1.0f);

    // An opaque rock in front: the translucent one behind it is hidden there.
    const auto front_only = draw_impostors(pass, {bin_with(0, nearer, 0.4f, 0.0f)}, cam, l);
    pass.render_impostors_blended({bin_with(1, centre, 1.0f, -0.5f)}, cam, *pipeline, l, 1.0f, 0.0f);
    const auto front_then_fade = read_frame();
    int covered = 0, shown = 0;
    for (int i = 0; i < kW * kH; ++i) {
        const std::size_t j = static_cast<std::size_t>(i) * 4;
        if (lit(front_only, i)) {
            ++covered;
            for (int k = 0; k < 3; ++k) EXPECT_EQ(front_then_fade[j + k], front_only[j + k]) << i;
        } else if (lit(front_then_fade, i)) {
            ++shown;
        }
    }
    EXPECT_GT(covered, 50);
    EXPECT_GT(shown, 50) << "the translucent rock shows around the opaque one";

    // A translucent rock in front writes no depth: an opaque rock drawn
    // after it, behind it, still lands everywhere it covers.
    const auto back_only = draw_impostors(pass, {bin_with(1, centre, 1.0f, 0.0f)}, cam, l);
    clear_framebuffer();
    pass.render_impostors_blended({bin_with(0, nearer, 0.4f, -0.5f)}, cam, *pipeline, l, 1.0f, 0.0f);
    pass.render_impostors({bin_with(1, centre, 1.0f, 0.0f)}, cam, *pipeline, l, 1.0f, 0.0f);
    const auto fade_then_back = read_frame();
    int overlap = 0;
    for (int i = 0; i < kW * kH; ++i) {
        if (!lit(back_only, i)) continue;
        ++overlap;
        const std::size_t j = static_cast<std::size_t>(i) * 4;
        for (int k = 0; k < 3; ++k) EXPECT_EQ(fade_then_back[j + k], back_only[j + k]) << i;
    }
    EXPECT_GT(overlap, 50);
}

TEST_F(FarPassGLTest, BlendedImpostorsRestoreStateAndLeaveTheOpaquePathUnchanged) {
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    const glm::vec3 centre(0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    const renderer::Lighting l = fade_lighting();
    const auto solid = draw_impostors(pass, {bin_with(0, centre, 1.0f, 0.0f)}, cam, l);
    const auto dithered = draw_impostors(pass, {bin_with(0, centre, 1.0f, -0.5f)}, cam, l);

    clear_framebuffer();
    glDisable(GL_BLEND);
    glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE, GL_ZERO, GL_ONE_MINUS_SRC_ALPHA);
    glActiveTexture(GL_TEXTURE3);
    pass.render_impostors_blended({bin_with(0, centre, 1.0f, -0.5f)}, cam, *pipeline, l, 1.0f, 0.0f);
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    GLint src_rgb = 0, dst_rgb = 0, src_a = 0, dst_a = 0, unit = 0, vao = -1;
    glGetIntegerv(GL_BLEND_SRC_RGB, &src_rgb);
    glGetIntegerv(GL_BLEND_DST_RGB, &dst_rgb);
    glGetIntegerv(GL_BLEND_SRC_ALPHA, &src_a);
    glGetIntegerv(GL_BLEND_DST_ALPHA, &dst_a);
    glGetIntegerv(GL_ACTIVE_TEXTURE, &unit);
    glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &vao);
    EXPECT_EQ(src_rgb, GL_SRC_ALPHA);
    EXPECT_EQ(dst_rgb, GL_ONE);
    EXPECT_EQ(src_a, GL_ZERO);
    EXPECT_EQ(dst_a, GL_ONE_MINUS_SRC_ALPHA);
    EXPECT_FALSE(glIsEnabled(GL_BLEND));
    EXPECT_TRUE(glIsEnabled(GL_DEPTH_TEST));
    GLboolean depth_write = GL_FALSE;
    glGetBooleanv(GL_DEPTH_WRITEMASK, &depth_write);
    EXPECT_TRUE(depth_write);
    EXPECT_EQ(unit, GL_TEXTURE0);
    EXPECT_EQ(vao, 0);
    glBlendFunc(GL_ONE, GL_ZERO);

    // The blend mode is per-draw program state: never left on.
    EXPECT_EQ(draw_impostors(pass, {bin_with(0, centre, 1.0f, 0.0f)}, cam, l), solid);
    EXPECT_EQ(draw_impostors(pass, {bin_with(0, centre, 1.0f, -0.5f)}, cam, l), dithered);
}

// Solid impostors on a multisampled target take their silhouette through
// alpha-to-coverage (f7de7164); it must be ON for that draw and OFF -- the
// capability and the program's u_alpha_to_coverage -- once render_impostors
// returns, so nothing drawn after inherits it. Observed through the draw
// itself: an atlas whose coverage is 0.55 everywhere inside the silhouette
// sharpens to ~0.65 coverage, so with A2C on only part of each pixel's
// samples are written and the resolved interior is dimmer than the same rock
// with full coverage; without A2C every sample is written (same brightness).
TEST_F(FarPassGLTest, SolidImpostorsUseAlphaToCoverageOnMsaaAndLeaveItOff) {
    const glm::vec3 grey(150.0f, 150.0f, 150.0f);
    const Atlas full = sphere_atlas(grey, grey);
    Atlas partial = sphere_atlas(grey, grey);
    for (std::size_t i = 3; i < partial.albedo.pixels.size(); i += 4)
        if (partial.albedo.pixels[i] != 0) partial.albedo.pixels[i] = 140;   // coverage ~0.55
    renderer::FarPass pass;
    pass.debug_set_atlas(0, full.albedo, full.normal);
    pass.debug_set_atlas(1, partial.albedo, partial.normal);
    const glm::vec3 centre(0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    const renderer::Lighting l = fade_lighting();

    // A 4x MSAA colour + depth target, resolved into a single-sample one.
    GLuint ms_fbo = 0, ms_rb[2] = {0, 0}, rs_fbo = 0, rs_rb = 0;
    glGenFramebuffers(1, &ms_fbo);
    glGenRenderbuffers(2, ms_rb);
    glBindRenderbuffer(GL_RENDERBUFFER, ms_rb[0]);
    glRenderbufferStorageMultisample(GL_RENDERBUFFER, 4, GL_RGBA8, kW, kH);
    glBindRenderbuffer(GL_RENDERBUFFER, ms_rb[1]);
    glRenderbufferStorageMultisample(GL_RENDERBUFFER, 4, GL_DEPTH_COMPONENT24, kW, kH);
    glBindFramebuffer(GL_FRAMEBUFFER, ms_fbo);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, ms_rb[0]);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_RENDERBUFFER, ms_rb[1]);
    ASSERT_EQ(glCheckFramebufferStatus(GL_FRAMEBUFFER), static_cast<GLenum>(GL_FRAMEBUFFER_COMPLETE));
    glGenFramebuffers(1, &rs_fbo);
    glGenRenderbuffers(1, &rs_rb);
    glBindRenderbuffer(GL_RENDERBUFFER, rs_rb);
    glRenderbufferStorage(GL_RENDERBUFFER, GL_RGBA8, kW, kH);
    glBindFramebuffer(GL_FRAMEBUFFER, rs_fbo);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, rs_rb);
    ASSERT_EQ(glCheckFramebufferStatus(GL_FRAMEBUFFER), static_cast<GLenum>(GL_FRAMEBUFFER_COMPLETE));

    const GLuint program = pipeline->impostor_shader().program();
    const GLint a2c_loc = glGetUniformLocation(program, "u_alpha_to_coverage");
    ASSERT_GE(a2c_loc, 0);
    auto draw_ms = [&](int rock) {
        glBindFramebuffer(GL_FRAMEBUFFER, ms_fbo);
        glViewport(0, 0, kW, kH);
        glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
        glEnable(GL_DEPTH_TEST);
        glDepthMask(GL_TRUE);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        pass.render_impostors({bin_with(rock, centre, 1.0f, 0.0f)}, cam, *pipeline, l, 1.0f, 0.0f);
        EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
        // Left as found: the capability off, the program's flag 0.
        EXPECT_FALSE(glIsEnabled(GL_SAMPLE_ALPHA_TO_COVERAGE));
        GLint flag = -1;
        glGetUniformiv(program, a2c_loc, &flag);
        EXPECT_EQ(flag, 0);
        glBindFramebuffer(GL_READ_FRAMEBUFFER, ms_fbo);
        glBindFramebuffer(GL_DRAW_FRAMEBUFFER, rs_fbo);
        glBlitFramebuffer(0, 0, kW, kH, 0, 0, kW, kH, GL_COLOR_BUFFER_BIT, GL_NEAREST);
        glBindFramebuffer(GL_FRAMEBUFFER, rs_fbo);
        std::vector<unsigned char> buf(static_cast<std::size_t>(kW * kH * 4));
        glReadPixels(0, 0, kW, kH, GL_RGBA, GL_UNSIGNED_BYTE, buf.data());
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        return buf;
    };
    const auto f = draw_ms(0), p = draw_ms(1);
    const std::vector<int> in = interior(f, kW, kH);
    ASSERT_GT(in.size(), static_cast<std::size_t>(kW * kH / 10));
    double sum_f = 0.0, sum_p = 0.0;
    for (int i : in)
        for (int k = 0; k < 3; ++k) {
            sum_f += f[static_cast<std::size_t>(i) * 4 + static_cast<std::size_t>(k)];
            sum_p += p[static_cast<std::size_t>(i) * 4 + static_cast<std::size_t>(k)];
        }
    ASSERT_GT(sum_f, 0.0);
    std::printf("[a2c] interior brightness, coverage 0.55 / 1.0: %.3f\n", sum_p / sum_f);
    EXPECT_LT(sum_p / sum_f, 0.9) << "partial coverage wrote every sample: A2C was off for the MSAA draw";
    EXPECT_GT(sum_p / sum_f, 0.2) << "partial coverage drew (almost) nothing";

    // A single-sample target: no A2C (the screen-fixed threshold instead), state untouched.
    clear_framebuffer();
    GLint samples = -1;
    glGetIntegerv(GL_SAMPLES, &samples);
    if (samples <= 1) {
        pass.render_impostors({bin_with(1, centre, 1.0f, 0.0f)}, cam, *pipeline, l, 1.0f, 0.0f);
        EXPECT_FALSE(glIsEnabled(GL_SAMPLE_ALPHA_TO_COVERAGE));
    }
    glDeleteFramebuffers(1, &ms_fbo);
    glDeleteFramebuffers(1, &rs_fbo);
    glDeleteRenderbuffers(2, ms_rb);
    glDeleteRenderbuffers(1, &rs_rb);
}

namespace dauntless_nan_debug { void set_enabled(bool); }

// The non-finite probe (u_nan_debug) parks a cause code in alpha; the blend
// path must not overwrite it with the fade alpha.
TEST_F(FarPassGLTest, BlendedImpostorKeepsTheNanDebugCauseCode) {
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    renderer::FarPass pass;
    pass.debug_set_atlas(0, atlas.albedo, atlas.normal);
    const glm::vec3 centre(0.0f);
    const scenegraph::Camera cam = view_camera(kLevelView, centre, 8.0f);
    renderer::Lighting l;
    const float nan = std::numeric_limits<float>::quiet_NaN();
    l.ambient = glm::vec3(nan);                           // poisons the lit colour
    l.directional_count = 0;
    renderer::HdrTarget t;
    t.resize(kW, kH);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, 0);
    t.bind();
    glViewport(0, 0, kW, kH);
    glClearColor(0.0f, 0.0f, 0.0f, 0.0f);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    dauntless_nan_debug::set_enabled(true);
    pass.render_impostors_blended({bin_with(0, centre, 1.0f, -0.5f)}, cam, *pipeline, l, 1.0f, 0.0f);
    dauntless_nan_debug::set_enabled(false);
    std::vector<float> px(static_cast<std::size_t>(kW) * kH * 4);
    glBindFramebuffer(GL_READ_FRAMEBUFFER, t.fbo());
    glReadPixels(0, 0, kW, kH, GL_RGBA, GL_FLOAT, px.data());
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    const float centre_alpha = px[(static_cast<std::size_t>(kH / 2) * kW + kW / 2) * 4 + 3];
    EXPECT_GE(centre_alpha, 1.5f) << "the cause code was overwritten by the fade alpha";
}

// ---- Atlases decoded off the main thread (warp-tunnel preload, task 5) ----
//
// prefetch_atlases() decodes + dilates every unloaded atlas on worker threads;
// pump_atlas_uploads(n) uploads at most n READY ones (GL) and returns how many
// are still pending; atlas_for waits on a pending decode instead of decoding
// again. The atlases are small PNGs written here, one directory per process.

namespace {

namespace fs = std::filesystem;

inline int current_pid() {
#ifdef _WIN32
    return _getpid();
#else
    return static_cast<int>(::getpid());
#endif
}

class FarPassPrefetchTest : public FarPassGLTest {
protected:
    fs::path dir;

    void SetUp() override {
        FarPassGLTest::SetUp();
        if (IsSkipped()) return;
        dir = fs::temp_directory_path() /
              ("far_pass_prefetch_" + std::to_string(current_pid()));
        fs::create_directories(dir);
    }

    void TearDown() override {
        std::error_code ec;
        if (!dir.empty()) fs::remove_all(dir, ec);
        FarPassGLTest::TearDown();
    }

    // A 16x16 RGBA PNG: the left half covered in `shade`, the right half
    // transparent (so dilation has something to do).
    std::string write_png(const std::string& name, std::uint8_t shade) {
        constexpr int kSide = 16;
        std::vector<std::uint8_t> px(static_cast<std::size_t>(kSide) * kSide * 4, 0);
        for (int y = 0; y < kSide; ++y)
            for (int x = 0; x < kSide / 2; ++x) {
                std::uint8_t* d = &px[(static_cast<std::size_t>(y) * kSide + x) * 4];
                d[0] = shade; d[1] = shade; d[2] = shade; d[3] = 255;
            }
        const fs::path path = dir / name;
        EXPECT_NE(stbi_write_png(path.string().c_str(), kSide, kSide, 4, px.data(), kSide * 4), 0);
        return path.string();
    }

    std::vector<std::pair<std::string, std::string>> atlas_paths(int n) {
        std::vector<std::pair<std::string, std::string>> out;
        for (int i = 0; i < n; ++i)
            out.emplace_back(write_png("a" + std::to_string(i) + ".png", 100),
                             write_png("n" + std::to_string(i) + ".png", 128));
        return out;
    }

    // Pump one upload per call until nothing is pending (bounded: a worker
    // that never finishes fails the test instead of hanging it).
    static void pump_until_done(renderer::FarPass& pass) {
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(20);
        while (pass.pump_atlas_uploads(1) > 0) {
            ASSERT_LT(std::chrono::steady_clock::now(), deadline) << "pending decodes never finished";
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
    }
};

}  // namespace

TEST_F(FarPassPrefetchTest, PrefetchThenPumpInstallsAll) {
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(3));
    pass.prefetch_atlases();
    for (int i = 0; i < 3; ++i) EXPECT_FALSE(pass.atlas_loaded(i)) << "prefetch uploads nothing";
    pump_until_done(pass);
    for (int i = 0; i < 3; ++i) EXPECT_TRUE(pass.atlas_loaded(i)) << "rock " << i;
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0);
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

TEST_F(FarPassPrefetchTest, PumpRespectsBudget) {
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(3));
    pass.prefetch_atlases();
    pass.debug_wait_atlas_decodes();   // all three ready
    EXPECT_EQ(pass.pump_atlas_uploads(2), 1);
    int loaded = 0;
    for (int i = 0; i < 3; ++i) loaded += pass.atlas_loaded(i) ? 1 : 0;
    EXPECT_EQ(loaded, 2);
    EXPECT_EQ(pass.pump_atlas_uploads(0), 1) << "a zero budget uploads nothing";
    EXPECT_EQ(pass.pump_atlas_uploads(2), 0);
    for (int i = 0; i < 3; ++i) EXPECT_TRUE(pass.atlas_loaded(i));
}

TEST_F(FarPassPrefetchTest, AtlasForWaitsOnPending) {
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(2));
    const Atlas atlas = sphere_atlas(kRed, kBlue);
    pass.debug_set_atlas(1, atlas.albedo, atlas.normal);   // loaded: never decoded
    pass.prefetch_atlases();
    pass.prefetch_atlases();                               // pending: not decoded twice
    EXPECT_TRUE(pass.has_atlas(0)) << "atlas_for waits on the pending decode";
    EXPECT_TRUE(pass.atlas_loaded(0));
    EXPECT_EQ(pass.debug_decode_count(), 2) << "one albedo + one normal, decoded once";
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0) << "the waited-on entry is no longer pending";
    pass.prefetch_atlases();                               // loaded: nothing to do
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0);
    EXPECT_EQ(pass.debug_decode_count(), 2);
}

TEST_F(FarPassPrefetchTest, BadPathIsRememberedAsFailed) {
    renderer::FarPass pass;
    auto paths = atlas_paths(1);
    paths.emplace_back((dir / "missing_a.png").string(), (dir / "missing_n.png").string());
    pass.set_atlas_paths(paths);
    pass.prefetch_atlases();
    pump_until_done(pass);
    EXPECT_TRUE(pass.atlas_loaded(0));
    EXPECT_FALSE(pass.atlas_loaded(1));
    const int decodes = pass.debug_decode_count();
    EXPECT_FALSE(pass.has_atlas(1)) << "the worker's failure is remembered";
    pass.prefetch_atlases();
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0) << "a remembered failure is not prefetched again";
    EXPECT_EQ(pass.debug_decode_count(), decodes) << "and not decoded again";

    // A pending decode that fails, reached through atlas_for: nullptr, remembered.
    renderer::FarPass lazy;
    lazy.set_atlas_paths({{(dir / "gone_a.png").string(), (dir / "gone_n.png").string()}});
    lazy.prefetch_atlases();
    EXPECT_FALSE(lazy.has_atlas(0));
    EXPECT_EQ(lazy.pump_atlas_uploads(4), 0);
    EXPECT_FALSE(lazy.has_atlas(0));
}

// New paths drop decodes of the old ones: nothing stale is installed.
TEST_F(FarPassPrefetchTest, SetAtlasPathsDropsPendingDecodes) {
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(2));
    pass.prefetch_atlases();
    pass.set_atlas_paths({});
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0);
    EXPECT_FALSE(pass.atlas_loaded(0));
    EXPECT_FALSE(pass.atlas_loaded(1));
}

// A pass destroyed with decodes in flight neither crashes nor leaks a worker.
TEST_F(FarPassPrefetchTest, DestroyWithPendingDecodes) {
    auto pass = std::make_unique<renderer::FarPass>();
    pass->set_atlas_paths(atlas_paths(3));
    pass->prefetch_atlases();
    pass.reset();
    SUCCEED();
}

// A catalogue rock with no impostor has empty paths: prefetch leaves it alone
// (no worker, no warning), exactly as the lazy path never loads it.
TEST_F(FarPassPrefetchTest, PrefetchSkipsRocksWithNoAtlasPath) {
    renderer::FarPass pass;
    auto paths = atlas_paths(1);
    paths.emplace_back("", "");
    pass.set_atlas_paths(paths);
    pass.prefetch_atlases();
    pass.debug_wait_atlas_decodes();
    EXPECT_EQ(pass.debug_decode_count(), 2) << "only rock 0's two images";
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0);
    EXPECT_TRUE(pass.atlas_loaded(0));
    EXPECT_FALSE(pass.atlas_loaded(1));
}

// The workers feed themselves: every prefetched atlas decodes with no pump at
// all (at mission load the main thread is busy for seconds; perf-register
// P-11), at most kMaxAtlasDecodesInFlight at once, each once. Decoded is not
// installed: they stay pending until the pump uploads them.
TEST_F(FarPassPrefetchTest, PrefetchDecodesEveryAtlasWithoutAPump) {
    constexpr int kN = renderer::kMaxAtlasDecodesInFlight + 3;
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(kN));
    pass.prefetch_atlases();
    pass.debug_wait_atlas_decodes();
    EXPECT_EQ(pass.debug_decode_count(), 2 * kN) << "queued atlases start without a pump";
    EXPECT_GE(pass.debug_max_decodes_in_flight(), 1);
    EXPECT_LE(pass.debug_max_decodes_in_flight(), renderer::kMaxAtlasDecodesInFlight)
        << "no more workers than the cap";
    for (int i = 0; i < kN; ++i) EXPECT_FALSE(pass.atlas_loaded(i)) << "rock " << i;
    EXPECT_EQ(pass.pump_atlas_uploads(0), kN) << "decoded, not installed: still pending";
    EXPECT_EQ(pass.pump_atlas_uploads(kN), 0);
    for (int i = 0; i < kN; ++i) EXPECT_TRUE(pass.atlas_loaded(i)) << "rock " << i;
    EXPECT_EQ(pass.debug_decode_count(), 2 * kN) << "each atlas decoded once";
}

// Workers exit once the queue is empty; a later prefetch (new paths: the next
// mission's catalogue push) starts fresh ones without a pump.
TEST_F(FarPassPrefetchTest, APrefetchAfterTheWorkersExitStartsNewOnes) {
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(2));
    pass.prefetch_atlases();
    pass.debug_wait_atlas_decodes();
    EXPECT_EQ(pass.debug_decode_count(), 4);
    pass.set_atlas_paths(atlas_paths(3));   // drops the two decoded, uninstalled
    pass.prefetch_atlases();
    pass.debug_wait_atlas_decodes();
    EXPECT_EQ(pass.debug_decode_count(), 4 + 6);
    EXPECT_EQ(pass.pump_atlas_uploads(3), 0);
    for (int i = 0; i < 3; ++i) EXPECT_TRUE(pass.atlas_loaded(i)) << "rock " << i;
}

// atlas_for on a queued atlas no worker has taken loads it itself and takes
// it off the queue, so no worker decodes it again. Workers held back so the
// atlas is still queued when atlas_for runs.
TEST_F(FarPassPrefetchTest, AtlasForOnQueuedIndexLoadsOnce) {
    constexpr int kN = renderer::kMaxAtlasDecodesInFlight + 2;
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(kN));
    pass.debug_pause_decode_workers(true);
    pass.prefetch_atlases();
    EXPECT_TRUE(pass.has_atlas(kN - 1));
    EXPECT_TRUE(pass.atlas_loaded(kN - 1));
    EXPECT_EQ(pass.debug_decode_count(), 2) << "loaded on the main thread, no worker ran";
    EXPECT_EQ(pass.pump_atlas_uploads(0), kN - 1) << "no longer queued";
    pass.debug_pause_decode_workers(false);
    pump_until_done(pass);
    for (int i = 0; i < kN; ++i) EXPECT_TRUE(pass.atlas_loaded(i)) << "rock " << i;
    EXPECT_EQ(pass.debug_decode_count(), 2 * kN) << "the queued one decoded once";
}

// New paths drop the queue too: nothing queued for the old paths ever starts.
TEST_F(FarPassPrefetchTest, SetAtlasPathsClearsTheQueue) {
    constexpr int kN = renderer::kMaxAtlasDecodesInFlight + 2;
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(kN));
    pass.debug_pause_decode_workers(true);
    pass.prefetch_atlases();
    pass.set_atlas_paths({});
    pass.debug_pause_decode_workers(false);
    EXPECT_EQ(pass.pump_atlas_uploads(4), 0);
    EXPECT_EQ(pass.debug_decodes_in_flight(), 0);
    EXPECT_EQ(pass.debug_decode_count(), 0) << "nothing queued for the old paths started";
    for (int i = 0; i < kN; ++i) EXPECT_FALSE(pass.atlas_loaded(i));
}

// Render-thread spec §4: far_set_catalogue, far_prefetch_atlases and
// far_pump_atlas_uploads run on main, which will hold no GL context and must
// never wait on the render thread's work (drop_decodes joins the decode
// workers). The request_* front only records; apply_requests() -- the render
// thread, each frame -- performs them in call order: new paths (dropping the
// old decodes), then a prefetch, then the upload budget summed since the last
// apply.
TEST_F(FarPassPrefetchTest, RequestsRunAtTheNextApplyNotAtTheCall) {
    renderer::FarPass pass;
    pass.request_atlas_paths(atlas_paths(3));
    pass.request_prefetch();
    EXPECT_EQ(pass.debug_decodes_in_flight(), 0) << "request_prefetch decoded at the call";
    EXPECT_EQ(pass.request_atlas_uploads(0), 1)
        << "an unapplied prefetch counts as pending: the caller keeps pumping";
    pass.apply_requests();
    EXPECT_EQ(pass.debug_decodes_in_flight(), 3);
    pass.debug_wait_atlas_decodes();
    EXPECT_EQ(pass.request_atlas_uploads(2), 3) << "pending as of the last apply";
    for (int i = 0; i < 3; ++i)
        EXPECT_FALSE(pass.atlas_loaded(i)) << "request_atlas_uploads uploaded at the call";
    pass.apply_requests();
    int loaded = 0;
    for (int i = 0; i < 3; ++i) loaded += pass.atlas_loaded(i) ? 1 : 0;
    EXPECT_EQ(loaded, 2) << "the stored budget, spent once";
    EXPECT_EQ(pass.request_atlas_uploads(0), 1);
    pass.apply_requests();
    EXPECT_EQ(pass.request_atlas_uploads(0), 1) << "a budget is spent by one apply only";
    pass.request_atlas_uploads(0);
    pass.apply_requests();
    EXPECT_EQ(pass.request_atlas_uploads(1), 1);
    pass.apply_requests();
    EXPECT_EQ(pass.request_atlas_uploads(0), 0);
    for (int i = 0; i < 3; ++i) EXPECT_TRUE(pass.atlas_loaded(i)) << "rock " << i;
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

TEST_F(FarPassPrefetchTest, RequestAtlasPathsDropsDecodesAtTheApplyNotAtTheCall) {
    renderer::FarPass pass;
    pass.set_atlas_paths(atlas_paths(2));
    pass.debug_pause_decode_workers(true);   // queued: the drop's job to clear
    pass.prefetch_atlases();
    pass.request_atlas_paths({});
    EXPECT_EQ(pass.debug_decodes_in_flight(), 2) << "the drop ran on the caller";
    pass.apply_requests();
    EXPECT_EQ(pass.debug_decodes_in_flight(), 0);
    pass.debug_pause_decode_workers(false);
    EXPECT_EQ(pass.debug_decode_count(), 0) << "nothing for the old paths started";
}

// A prefetch requested BEFORE new paths is for the old paths, which the path
// change drops -- as the two calls made immediately would.
TEST_F(FarPassPrefetchTest, APrefetchRequestedBeforeNewPathsIsDropped) {
    renderer::FarPass pass;
    pass.request_atlas_paths(atlas_paths(2));
    pass.apply_requests();
    pass.request_prefetch();
    pass.request_atlas_paths(atlas_paths(1));
    pass.apply_requests();
    EXPECT_EQ(pass.debug_decodes_in_flight(), 0);
    EXPECT_EQ(pass.request_atlas_uploads(0), 0);
}

// Review fix (Task 4, round 1): apply_requests() takes the prefetch request
// under the lock, then runs it outside the lock. A request_atlas_uploads()
// from main in that window must still see "pending" -- not the previous
// apply's count (0 here), which would let warp_preload.ready() release the
// tunnel and far_tier stop pumping before a single atlas has uploaded.
TEST_F(FarPassPrefetchTest, APumpBetweenTheTakeAndThePublishStillSeesPending) {
    renderer::FarPass pass;
    pass.request_atlas_paths(atlas_paths(2));
    pass.apply_requests();
    ASSERT_EQ(pass.request_atlas_uploads(0), 0) << "rig: nothing published yet";
    pass.request_prefetch();
    int seen_in_window = -1;
    pass.set_apply_window_hook_for_test(
        [&] { seen_in_window = pass.request_atlas_uploads(0); });
    pass.apply_requests();
    pass.set_apply_window_hook_for_test({});
    EXPECT_GE(seen_in_window, 1) << "a prefetch being applied reported nothing pending";
    EXPECT_EQ(pass.request_atlas_uploads(0), 2) << "the apply's own count";
}
