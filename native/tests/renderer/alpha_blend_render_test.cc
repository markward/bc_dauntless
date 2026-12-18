// native/tests/renderer/alpha_blend_render_test.cc
// GL render tests for the space pass's blended phase (NiAlphaProperty
// transparency, spec 2026-11-12 §6.2): a shape whose material enables
// blending draws after every solid shape, sorted far to near, through its
// authored blend factors, writing no depth, with the glow added on top of
// the base-alpha-weighted colour.
//
// Like TangentBasisTest (frame_test.cc), these need a GL context and the
// shader pipeline only: no BC content. Every quad is synthetic.
#include <gtest/gtest.h>

#include <renderer/frame.h>
#include <renderer/pipeline.h>
#include <renderer/window.h>

#include <glm/gtc/matrix_transform.hpp>

#include <scenegraph/camera.h>
#include <scenegraph/world.h>

#include <assets/mesh.h>
#include <assets/model.h>
#include <assets/texture.h>

#include <array>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <vector>

namespace alpha_probe {

constexpr int   kSize = 256;
constexpr float kEyeZ = 3.0f;
// At the camera's default 60-degree vertical FOV and eye z = 3, the z = 0
// plane spans +/-1.732 world units across the 256 px viewport.
constexpr float kHalfSpan = 1.7320508f;

int pixel_for_x(float x) {
    return static_cast<int>(kSize / 2 + x / kHalfSpan * (kSize / 2));
}

assets::Image rgba(unsigned char r, unsigned char g, unsigned char b,
                   unsigned char a, unsigned int side = 2) {
    assets::Image img;
    img.width  = side;
    img.height = side;
    img.format = assets::Image::Format::RGBA8;
    img.pixels.resize(static_cast<std::size_t>(side) * side * 4);
    for (unsigned int i = 0; i < side * side; ++i) {
        img.pixels[i * 4 + 0] = r;
        img.pixels[i * 4 + 1] = g;
        img.pixels[i * 4 + 2] = b;
        img.pixels[i * 4 + 3] = a;
    }
    return img;
}

// A z = 0 quad over [x0, x1] x [y0, y1], facing +Z (CCW from the camera).
assets::MeshCpu quad_cpu(float x0, float x1, float y0, float y1, int material) {
    assets::MeshCpu cpu;
    cpu.material_index = material;
    cpu.node_index     = 0;
    auto push = [&cpu](float x, float y, float u, float v) {
        assets::MeshCpu::Vertex vt;
        vt.position = glm::vec3(x, y, 0.0f);
        vt.normal   = glm::vec3(0.0f, 0.0f, 1.0f);
        vt.uv       = glm::vec2(u, v);
        cpu.vertices.push_back(vt);
    };
    push(x0, y0, 0.0f, 0.0f);
    push(x1, y0, 1.0f, 0.0f);
    push(x1, y1, 1.0f, 1.0f);
    push(x0, y1, 0.0f, 1.0f);
    cpu.indices = {0, 1, 2, 0, 2, 3};
    return cpu;
}

void add_mesh(assets::Model& model, const assets::MeshCpu& cpu) {
    assets::Mesh mesh = assets::upload_mesh(cpu);
    mesh.set_cpu_data(cpu);
    model.meshes.push_back(std::move(mesh));
}

// A plain lit material on texture `base_tex`. `blended` turns on the
// standard (6, 7) SRC_ALPHA / ONE_MINUS_SRC_ALPHA pair.
assets::Material material(int base_tex, bool blended) {
    using Slot = assets::Material::StageSlot;
    assets::Material mat;
    mat.diffuse  = glm::vec3(1.0f);
    mat.specular = glm::vec3(0.0f);
    mat.emissive = glm::vec3(0.0f);
    mat.stages[static_cast<std::size_t>(Slot::Base)].texture_index = base_tex;
    if (blended) {
        mat.blend_enabled    = true;
        mat.blend_src_factor = 6;
        mat.blend_dst_factor = 7;
    }
    return mat;
}

void single_node(assets::Model& model, std::vector<int> meshes) {
    assets::Node node;
    node.name   = "alpha_probe";
    node.meshes = std::move(meshes);
    model.nodes.push_back(node);
    model.root_node = 0;
}

// One quad of half-size `half` centred on the origin, base `base`.
std::unique_ptr<assets::Model> make_quad(const assets::Image& base, bool blended,
                                         float half = 1.0f) {
    auto model = std::make_unique<assets::Model>();
    add_mesh(*model, quad_cpu(-half, half, -half, half, 0));
    model->textures.push_back(assets::upload_image(base, false));
    model->materials.push_back(material(0, blended));
    single_node(*model, {0});
    return model;
}

const renderer::FrameSubmitter::ModelLookup& lookup() {
    static const renderer::FrameSubmitter::ModelLookup kLookup =
        [](scenegraph::ModelHandle h) -> const assets::Model* {
            return reinterpret_cast<const assets::Model*>(h);
        };
    return kLookup;
}

scenegraph::Camera camera() {
    scenegraph::Camera cam;
    cam.eye    = glm::vec3(0.0f, 0.0f, kEyeZ);
    cam.target = glm::vec3(0.0f);
    cam.up     = glm::vec3(0.0f, 1.0f, 0.0f);
    cam.aspect = 1.0f;
    return cam;
}

// One directional light along +Z (toward the camera), no ambient: a white
// diffuse quad facing the camera lights to full white.
renderer::Lighting light() {
    renderer::Lighting l;
    l.ambient               = glm::vec3(0.0f);
    l.directional_count     = 1;
    l.directional_dir_ws[0] = glm::vec3(0.0f, 0.0f, 1.0f);
    l.directional_color[0]  = glm::vec3(1.0f);
    return l;
}

scenegraph::InstanceId place(scenegraph::World& world, const assets::Model& model,
                             glm::vec3 at) {
    auto iid = world.create_instance(reinterpret_cast<scenegraph::ModelHandle>(&model));
    world.set_world_transform(iid, glm::translate(glm::mat4(1.0f), at));
    return iid;
}

void clear_blue() {
    glViewport(0, 0, kSize, kSize);
    glClearColor(0.0f, 0.0f, 1.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    // Fresh heap models can recycle addresses: drop cached bounds.
    renderer::reset_model_radius_cache();
}

void solid(renderer::FrameSubmitter& s, const scenegraph::World& w, renderer::Pipeline& p,
           float t = 0.0f) {
    s.submit_opaque_in_pass(w, camera(), p, lookup(), light(), scenegraph::Pass::Space, t);
}

void blended(renderer::FrameSubmitter& s, const scenegraph::World& w, renderer::Pipeline& p,
             float t = 0.0f) {
    s.submit_blended_in_pass(w, camera(), p, lookup(), light(), scenegraph::Pass::Space, t);
}

// Clear to blue, then the solid phase and the blended phase.
void render(renderer::FrameSubmitter& s, const scenegraph::World& w, renderer::Pipeline& p,
            float t = 0.0f) {
    clear_blue();
    solid(s, w, p, t);
    blended(s, w, p, t);
}

std::array<int, 3> pixel(int x, int y) {
    unsigned char px[4] = {0, 0, 0, 0};
    glReadPixels(x, y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px);
    return {px[0], px[1], px[2]};
}

std::array<int, 3> centre() { return pixel(kSize / 2, kSize / 2); }

std::vector<unsigned char> read_frame() {
    std::vector<unsigned char> buf(static_cast<std::size_t>(kSize) * kSize * 4);
    glReadPixels(0, 0, kSize, kSize, GL_RGBA, GL_UNSIGNED_BYTE, buf.data());
    return buf;
}

}  // namespace alpha_probe

class AlphaBlendRenderTest : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window>   w;
    std::unique_ptr<renderer::Pipeline> p;

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(alpha_probe::kSize, alpha_probe::kSize,
                                                   "alpha-blend-render", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        p = std::make_unique<renderer::Pipeline>();
    }
};

using namespace alpha_probe;

TEST_F(AlphaBlendRenderTest, BlendedTexelWithZeroAlphaShowsBackground) {
    auto quad = make_quad(rgba(255, 255, 255, 0), /*blended=*/true);
    scenegraph::World world;
    place(world, *quad, glm::vec3(0.0f));
    renderer::FrameSubmitter s;
    render(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto c = centre();
    EXPECT_GT(c[2], 200) << "an alpha-0 texel must leave the blue background";
    EXPECT_LT(c[0], 30) << "an alpha-0 texel must not draw the white texture";
}

TEST_F(AlphaBlendRenderTest, BlendedTexelWithFullAlphaShowsTexture) {
    auto quad = make_quad(rgba(255, 255, 255, 255), /*blended=*/true);
    scenegraph::World world;
    place(world, *quad, glm::vec3(0.0f));
    renderer::FrameSubmitter s;
    render(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    EXPECT_GT(centre()[0], 200) << "an alpha-255 texel must draw the texture";
}

TEST_F(AlphaBlendRenderTest, GlowShowsWhereBaseAlphaIsZero) {
    using Slot = assets::Material::StageSlot;
    // A GREEN alpha-0 base (not white): drawn opaque it would show green
    // and cover the blue, so the test cannot pass on a solid draw.
    auto quad = make_quad(rgba(0, 255, 0, 0), /*blended=*/true);
    quad->textures.push_back(assets::upload_image(rgba(255, 0, 0, 255), false));
    quad->materials[0].stages[static_cast<std::size_t>(Slot::Glow)].texture_index = 1;
    scenegraph::World world;
    place(world, *quad, glm::vec3(0.0f));   // Instance::emissive_scale defaults to 1
    renderer::FrameSubmitter s;
    render(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto c = centre();
    EXPECT_GT(c[0], 150) << "the glow is not weighted by the base alpha";
    EXPECT_GT(c[2], 150) << "the background still shows through the alpha-0 base";
    EXPECT_LT(c[1], 60) << "the alpha-0 base colour must not show";
}

// Controller ruling 2: the blended quad is drawn FIRST, on its own, and only
// then the solid green quad behind it. If the blended draw wrote depth the
// green would fail the depth test.
TEST_F(AlphaBlendRenderTest, BlendedShapeWritesNoDepth) {
    auto front = make_quad(rgba(255, 255, 255, 0), /*blended=*/true);
    auto behind = make_quad(rgba(0, 255, 0, 255), /*blended=*/false);
    scenegraph::World blended_world;
    place(blended_world, *front, glm::vec3(0.0f, 0.0f, 0.5f));
    scenegraph::World solid_world;
    place(solid_world, *behind, glm::vec3(0.0f));
    renderer::FrameSubmitter s;
    clear_blue();
    blended(s, blended_world, *p);
    glEnable(GL_DEPTH_TEST);
    solid(s, solid_world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    EXPECT_GT(centre()[1], 150) << "the blended quad wrote depth and hid the green quad";
}

TEST_F(AlphaBlendRenderTest, FarBlendedDrawsBeforeNear) {
    auto red = make_quad(rgba(255, 0, 0, 255), /*blended=*/true);
    auto green = make_quad(rgba(0, 255, 0, 255), /*blended=*/true);
    scenegraph::World world;
    place(world, *green, glm::vec3(0.0f, 0.0f, 0.5f));   // the near one, created first
    place(world, *red, glm::vec3(0.0f));
    renderer::FrameSubmitter s;
    render(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto c = centre();
    EXPECT_GT(c[1], 150) << "the near (green) quad must draw last";
    EXPECT_LT(c[0], 100);
}

// Review Focus 1: a model mixing solid and blended meshes keeps its solid
// mesh in the solid phase, and the blended mesh is not drawn solid.
TEST_F(AlphaBlendRenderTest, SolidMeshesOfMixedModelStillDraw) {
    auto model = std::make_unique<assets::Model>();
    add_mesh(*model, quad_cpu(-1.6f, -0.2f, -0.7f, 0.7f, 0));   // solid red, left
    add_mesh(*model, quad_cpu(0.2f, 1.6f, -0.7f, 0.7f, 1));     // blended alpha 0, right
    model->textures.push_back(assets::upload_image(rgba(255, 0, 0, 255), false));
    model->textures.push_back(assets::upload_image(rgba(255, 255, 255, 0), false));
    model->materials.push_back(material(0, /*blended=*/false));
    model->materials.push_back(material(1, /*blended=*/true));
    single_node(*model, {0, 1});
    scenegraph::World world;
    place(world, *model, glm::vec3(0.0f));
    const int left = pixel_for_x(-0.9f), right = pixel_for_x(0.9f), mid = kSize / 2;

    renderer::FrameSubmitter s;
    clear_blue();
    solid(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    auto l = pixel(left, mid);
    auto r = pixel(right, mid);
    EXPECT_GT(l[0], 200) << "the solid mesh draws in the solid phase";
    EXPECT_LT(l[2], 30);
    EXPECT_LT(r[0], 30) << "the blended mesh must not draw in the solid phase";
    EXPECT_GT(r[2], 200);

    blended(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    l = pixel(left, mid);
    r = pixel(right, mid);
    EXPECT_GT(l[0], 200) << "the solid mesh survives the blended phase";
    EXPECT_LT(l[2], 30);
    EXPECT_LT(r[0], 30) << "the alpha-0 blended mesh leaves the background";
    EXPECT_GT(r[2], 200);
}

// Review Focus 3: a frame with a blended phase leaves no state that changes
// a later solid frame, and the blended phase never touches a solid pixel it
// does not cover.
TEST_F(AlphaBlendRenderTest, SolidFrameUnchangedAfterBlendedFrame) {
    auto solid_quad = make_quad(rgba(200, 120, 40, 255), /*blended=*/false, 0.7f);
    auto blend_quad = make_quad(rgba(255, 255, 255, 128), /*blended=*/true, 0.7f);
    blend_quad->materials[0].alpha = 0.5f;
    renderer::FrameSubmitter s;

    scenegraph::World solid_only;
    place(solid_only, *solid_quad, glm::vec3(-0.9f, 0.0f, 0.0f));
    render(s, solid_only, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto first = read_frame();

    scenegraph::World blended_only;
    place(blended_only, *blend_quad, glm::vec3(0.0f));
    render(s, blended_only, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);

    render(s, solid_only, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    EXPECT_TRUE(read_frame() == first) << "a blended frame changed the next solid frame";

    scenegraph::World both;
    place(both, *solid_quad, glm::vec3(-0.9f, 0.0f, 0.0f));
    place(both, *blend_quad, glm::vec3(0.9f, 0.0f, 0.0f));
    render(s, both, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto mixed = read_frame();
    // The blended phase did run: the right half shows the half-blended quad.
    const auto r = pixel(pixel_for_x(0.9f), kSize / 2);
    EXPECT_GT(r[0], 30) << "the blended quad must draw (the phase ran)";
    std::size_t differing = 0;
    for (int y = 0; y < kSize; ++y)
        for (int x = 0; x < kSize / 2; ++x)
            for (int ch = 0; ch < 4; ++ch) {
                const std::size_t i = (static_cast<std::size_t>(y) * kSize + x) * 4 + ch;
                if (mixed[i] != first[i]) ++differing;
            }
    EXPECT_EQ(differing, 0u) << "the solid quad's half changed when a blended quad drew";
}

// Review Focus 4: the alpha of the drawn flip frame decides, not source 0's.
TEST_F(AlphaBlendRenderTest, AnimatedFrameAlphaDecides) {
    auto quad = make_quad(rgba(255, 255, 255, 0), /*blended=*/true);
    quad->textures.push_back(assets::upload_image(rgba(255, 255, 255, 255), false));
    assets::TextureAnimation anim;
    anim.texture_indices = {0, 1};
    anim.delta = 1.0;
    quad->texture_animations.push_back(anim);
    quad->materials[0].animation_index = 0;
    scenegraph::World world;
    place(world, *quad, glm::vec3(0.0f));
    renderer::FrameSubmitter s;

    render(s, world, *p, /*t=*/0.0f);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    auto c = centre();
    EXPECT_GT(c[2], 200) << "frame 0 (alpha 0) shows the background";
    EXPECT_LT(c[0], 30);

    render(s, world, *p, /*t=*/1.0f);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    c = centre();
    EXPECT_GT(c[0], 200) << "frame 1 (alpha 255) shows the texture";
}

// Review Focus 5 (controller ruling 3): NiMaterialProperty alpha scales the
// base alpha. Relative to the same quad at material alpha 1.
TEST_F(AlphaBlendRenderTest, MaterialAlphaHalfBlends) {
    auto quad = make_quad(rgba(255, 255, 255, 255), /*blended=*/true);
    scenegraph::World world;
    place(world, *quad, glm::vec3(0.0f));
    renderer::FrameSubmitter s;

    quad->materials[0].alpha = 1.0f;
    render(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto full = centre();

    quad->materials[0].alpha = 0.5f;
    render(s, world, *p);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto half = centre();

    ASSERT_GT(full[0], 0);
    EXPECT_GE(half[0], 0.35 * full[0]) << "r_half " << half[0] << " r_full " << full[0];
    EXPECT_LE(half[0], 0.65 * full[0]) << "r_half " << half[0] << " r_full " << full[0];
    EXPECT_GT(half[2], 100) << "the background shows through at material alpha 0.5";
}

// Spec §5 / §6.5: the single-instance path (the SPV hull-texture view's only
// hull render) must not lose blended meshes. Alpha 255 shows the texture
// (the mesh is drawn), alpha 0 shows the background (it is blended), and the
// GL state is back to solid defaults afterwards.
TEST_F(AlphaBlendRenderTest, OpaqueInstanceDrawsBlendedMeshes) {
    for (const unsigned char alpha : {static_cast<unsigned char>(255),
                                      static_cast<unsigned char>(0)}) {
        auto quad = make_quad(rgba(255, 255, 255, alpha), /*blended=*/true);
        scenegraph::World world;
        const auto iid = place(world, *quad, glm::vec3(0.0f));
        renderer::FrameSubmitter s;
        clear_blue();
        s.submit_opaque_instance(world, iid, camera(), *p, lookup(), light());
        ASSERT_EQ(glGetError(), GL_NO_ERROR);
        const auto c = centre();
        if (alpha == 255) {
            EXPECT_GT(c[0], 200) << "alpha 255: the blended mesh must draw";
        } else {
            EXPECT_GT(c[2], 200) << "alpha 0: the blended mesh must blend";
            EXPECT_LT(c[0], 30) << "alpha 0: the blended mesh must blend";
        }
        EXPECT_FALSE(glIsEnabled(GL_BLEND));
        GLboolean depth_mask = GL_FALSE;
        glGetBooleanv(GL_DEPTH_WRITEMASK, &depth_mask);
        EXPECT_TRUE(depth_mask == GL_TRUE);
    }
}

// The same for submit_opaque, the test entry point.
TEST_F(AlphaBlendRenderTest, SubmitOpaqueDrawsBlendedMeshes) {
    for (const unsigned char alpha : {static_cast<unsigned char>(255),
                                      static_cast<unsigned char>(0)}) {
        auto quad = make_quad(rgba(255, 255, 255, alpha), /*blended=*/true);
        scenegraph::World world;
        place(world, *quad, glm::vec3(0.0f));
        renderer::FrameSubmitter s;
        clear_blue();
        s.submit_opaque(world, camera(), *p, lookup(), light());
        ASSERT_EQ(glGetError(), GL_NO_ERROR);
        const auto c = centre();
        if (alpha == 255) {
            EXPECT_GT(c[0], 200) << "alpha 255: the blended mesh must draw";
        } else {
            EXPECT_GT(c[2], 200) << "alpha 0: the blended mesh must blend";
            EXPECT_LT(c[0], 30) << "alpha 0: the blended mesh must blend";
        }
        EXPECT_FALSE(glIsEnabled(GL_BLEND));
        GLboolean depth_mask = GL_FALSE;
        glGetBooleanv(GL_DEPTH_WRITEMASK, &depth_mask);
        EXPECT_TRUE(depth_mask == GL_TRUE);
    }
}

// The blended phase counts its own load and leaves the solid phase's alone.
TEST_F(AlphaBlendRenderTest, BlendedPhaseCountsIntoItsOwnStats) {
    auto solid_quad = make_quad(rgba(255, 0, 0, 255), /*blended=*/false, 0.7f);
    auto blend_quad = make_quad(rgba(255, 255, 255, 128), /*blended=*/true, 0.7f);
    scenegraph::World world;
    place(world, *solid_quad, glm::vec3(-0.9f, 0.0f, 0.0f));
    place(world, *blend_quad, glm::vec3(0.9f, 0.0f, 0.0f));
    renderer::FrameSubmitter s;
    clear_blue();
    solid(s, world, *p);
    const renderer::HullDrawStats after_solid = s.opaque_stats();
    EXPECT_EQ(after_solid.instances, 2);
    EXPECT_EQ(after_solid.mesh_draws, 1) << "the blended mesh is not drawn solid";
    blended(s, world, *p);
    EXPECT_EQ(s.opaque_stats().instances, after_solid.instances);
    EXPECT_EQ(s.opaque_stats().mesh_draws, after_solid.mesh_draws);
    EXPECT_EQ(s.blended_stats().instances, 1);
    EXPECT_EQ(s.blended_stats().mesh_draws, 1);
    s.reset_blended_stats();
    EXPECT_EQ(s.blended_stats().instances, 0);
    EXPECT_EQ(s.blended_stats().mesh_draws, 0);
}

// A blended mesh casts no solid shadow: the shadow-depth pass skips it.
TEST_F(AlphaBlendRenderTest, ShadowDepthSkipsBlendedMeshes) {
    for (const bool second_blended : {true, false}) {
        auto model = std::make_unique<assets::Model>();
        add_mesh(*model, quad_cpu(-1.6f, -0.2f, -0.7f, 0.7f, 0));
        add_mesh(*model, quad_cpu(0.2f, 1.6f, -0.7f, 0.7f, 1));
        model->textures.push_back(assets::upload_image(rgba(255, 0, 0, 255), false));
        model->textures.push_back(assets::upload_image(rgba(255, 255, 255, 128), false));
        model->materials.push_back(material(0, false));
        model->materials.push_back(material(1, second_blended));
        single_node(*model, {0, 1});
        scenegraph::World world;
        const auto iid = place(world, *model, glm::vec3(0.0f));
        world.set_rim_eligible(iid, true);
        renderer::ShadowLight shadow_light;
        shadow_light.view_proj = glm::ortho(-5.0f, 5.0f, -5.0f, 5.0f, -5.0f, 5.0f);
        renderer::reset_model_radius_cache();
        renderer::HullDrawStats stats;
        renderer::submit_shadow_depth(world, shadow_light, *p, lookup(), &stats);
        ASSERT_EQ(glGetError(), GL_NO_ERROR);
        EXPECT_EQ(stats.instances, 1);
        EXPECT_EQ(stats.mesh_draws, second_blended ? 1 : 2);
    }
}

// A solid draw_model on the program a blended draw_model just used starts in
// solid output (u_blend_output 0), with no reset between the two calls:
// uniforms persist per program. The solid quad's texture carries alpha 128
// (no NiAlphaProperty, so it is opaque): an inherited blended mode would
// scale its colour by that alpha.
TEST_F(AlphaBlendRenderTest, SolidDrawModelAfterBlendedDrawModelStartsSolid) {
    auto solid_quad = make_quad(rgba(200, 120, 40, 128), /*blended=*/false, 0.7f);
    auto blend_quad = make_quad(rgba(255, 255, 255, 128), /*blended=*/true, 0.7f);
    blend_quad->materials[0].alpha = 0.5f;
    renderer::Shader& prog = p->opaque_shader();
    // One submitter frame configures the program's camera and lights.
    {
        renderer::FrameSubmitter s;
        scenegraph::World world;
        place(world, *solid_quad, glm::vec3(0.0f));
        render(s, world, *p);
        ASSERT_EQ(glGetError(), GL_NO_ERROR);
    }
    const assets::Texture white = assets::upload_image(rgba(255, 255, 255, 255), false);
    const assets::Texture black = assets::upload_image(rgba(0, 0, 0, 255), false);
    const scenegraph::DamageDecalRing decals;
    const std::array<scenegraph::Instance::GlowRegion,
                     scenegraph::Instance::kMaxGlowRegions> glow{};
    auto draw = [&](const assets::Model& m, renderer::BlendSelect blend) {
        renderer::draw_model(m, glm::mat4(1.0f), prog, p->skinned_shader(), white.id(),
                             black.id(), 0.0f, decals, glow, 0.0f, 1.0f, {}, {}, 0,
                             nullptr, nullptr, -1, nullptr, glm::vec3(0.0f), nullptr,
                             false, nullptr, nullptr, false, blend);
    };

    clear_blue();
    prog.use();
    prog.set_int("u_blend_output", 0);
    draw(*solid_quad, renderer::BlendSelect::Solid);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    const auto alone = read_frame();

    // The blended draw leaves its output mode on the program (GL_BLEND stays
    // off: only the uniform matters here); the frame is cleared after it.
    draw(*blend_quad, renderer::BlendSelect::Blended);
    glBlendFunc(GL_ONE, GL_ZERO);
    clear_blue();
    draw(*solid_quad, renderer::BlendSelect::Solid);
    ASSERT_EQ(glGetError(), GL_NO_ERROR);
    EXPECT_TRUE(read_frame() == alone)
        << "the solid draw inherited the blended draw's output mode";
}
