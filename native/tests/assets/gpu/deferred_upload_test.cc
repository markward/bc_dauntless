// Deferred asset uploads (spec 2026-12-03-render-thread-design §6.4): with
// the host's hooks set, upload_image / upload_mesh return at once with GL
// names 0 and queue the GL work on renderer::gpu_queue(); destructors hand
// their deletes to the queue too. The draw side sees the names after drain().
#include <gtest/gtest.h>

#include <assets/gpu_names.h>
#include <assets/mesh.h>
#include <assets/model.h>
#include <assets/texture.h>
#include <glad/glad.h>
#include <renderer/gpu_queue.h>
#include <renderer/thread_role.h>

#include "gl_fixture.h"

#include <cstdint>
#include <memory>

namespace {

assets::Image image_2x2() {
    assets::Image img;
    img.width = 2;
    img.height = 2;
    img.format = assets::Image::Format::RGBA8;
    img.pixels.assign(2 * 2 * 4, 0x7F);
    return img;
}

assets::MeshCpu triangle() {
    assets::MeshCpu cpu;
    cpu.vertices.resize(3);
    cpu.vertices[1].position = {1.0f, 0.0f, 0.0f};
    cpu.vertices[2].position = {0.0f, 1.0f, 0.0f};
    cpu.indices = {0, 1, 2};
    return cpu;
}

// The process-wide queue keeps its serials across tests: take a fresh one.
std::uint64_t next_packet_serial() {
    static std::uint64_t serial = 1000;
    return ++serial;
}

class DeferredUpload : public assets_test::GLContext {
protected:
    void SetUp() override {
        GLContext::SetUp();
        // The fixture thread draws: id()/vao() assert the render role.
        renderer::mark_render_thread();
        assets::set_gl_upload_hook(
            [](assets::GlWork job) { renderer::gpu_queue().push(std::move(job)); });
        assets::set_gl_release_hook(
            [](assets::GlWork f) { renderer::gpu_queue().defer_free(std::move(f)); });
    }
    void TearDown() override {
        renderer::gpu_queue().drain_all_for_shutdown();
        assets::set_gl_upload_hook({});
        assets::set_gl_release_hook({});
        renderer::reset_thread_roles_for_test();
        GLContext::TearDown();
    }
};

}  // namespace

TEST_F(DeferredUpload, NamesZeroUntilDrain) {
    auto tex = assets::upload_image(image_2x2(), /*generate_mipmaps=*/false);
    EXPECT_EQ(tex.id(), 0u) << "the GL work is queued, not run";
    EXPECT_EQ(tex.width(), 2u) << "CPU-side description is there at once";
    EXPECT_EQ(tex.height(), 2u);
    renderer::gpu_queue().drain();
    ASSERT_NE(tex.id(), 0u);
    EXPECT_TRUE(glIsTexture(tex.id()));
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

TEST_F(DeferredUpload, MovedTextureSeesTheUploadedName) {
    auto a = assets::upload_image(image_2x2(), false);
    assets::Texture b = std::move(a);  // the job writes the shared names
    renderer::gpu_queue().drain();
    EXPECT_EQ(a.id(), 0u);
    EXPECT_TRUE(glIsTexture(b.id()));
}

TEST_F(DeferredUpload, MeshNamesZeroUntilDrain) {
    const auto cpu = triangle();
    auto mesh = assets::upload_mesh(cpu);
    EXPECT_EQ(mesh.vao(), 0u);
    EXPECT_EQ(mesh.index_count(), 3u);
    renderer::gpu_queue().drain();
    ASSERT_NE(mesh.vao(), 0u);
    EXPECT_TRUE(glIsVertexArray(mesh.vao()));
    EXPECT_TRUE(glIsBuffer(mesh.vbo()));
    EXPECT_TRUE(glIsBuffer(mesh.ebo()));
}

TEST_F(DeferredUpload, DestructorDefers) {
    assets::TextureRef names;
    {
        auto tex = assets::upload_image(image_2x2(), false);
        names = tex.gpu_names();
    }  // destroyed before its upload ran
    EXPECT_EQ(renderer::gpu_queue().pending_frees(), 1u) << "the delete is queued";
    renderer::gpu_queue().drain();  // the job creates, then the free deletes
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    EXPECT_EQ(names->tex, 0u) << "created and freed";
    EXPECT_EQ(renderer::gpu_queue().pending_frees(), 0u);
}

TEST_F(DeferredUpload, DestructorOfAnUploadedTextureWaitsForRetire) {
    renderer::gpu_queue().drain();
    auto tex = assets::upload_image(image_2x2(), false);
    renderer::gpu_queue().drain();
    const GLuint id = tex.id();
    ASSERT_TRUE(glIsTexture(id));
    const std::uint64_t packet = next_packet_serial();
    renderer::gpu_queue().note_published(packet);
    { assets::Texture gone = std::move(tex); }
    renderer::gpu_queue().drain();
    EXPECT_TRUE(glIsTexture(id)) << "the published packet may still draw it";
    renderer::gpu_queue().note_retired(packet);
    renderer::gpu_queue().drain();
    EXPECT_FALSE(glIsTexture(id));
}

TEST_F(DeferredUpload, NowUploadsIgnoreTheHook) {
    auto tex = assets::upload_image_now(image_2x2(), false);
    EXPECT_TRUE(glIsTexture(tex.id()));
    auto mesh = assets::upload_mesh_now(triangle());
    EXPECT_TRUE(glIsVertexArray(mesh.vao()));
    EXPECT_EQ(renderer::gpu_queue().pending_jobs(), 0u);
}

// Review Focus 2 (plan Task 3 Step 5): a model the cache evicts while a
// packet still holds it keeps its GL objects until that packet retires. The
// shared_ptr copy stands in for the packet's reference.
TEST_F(DeferredUpload, EvictedModelOutlivesPacket) {
    auto cache_ref = std::make_shared<assets::Model>();
    cache_ref->textures.push_back(assets::upload_image(image_2x2(), false));
    cache_ref->meshes.push_back(assets::upload_mesh(triangle()));
    renderer::gpu_queue().drain();
    std::shared_ptr<const assets::Model> packet_ref = cache_ref;
    const GLuint tex = packet_ref->textures[0].id();
    const GLuint vao = packet_ref->meshes[0].vao();
    ASSERT_TRUE(glIsTexture(tex));
    ASSERT_TRUE(glIsVertexArray(vao));

    const std::uint64_t packet = next_packet_serial();
    renderer::gpu_queue().note_published(packet);
    cache_ref.reset();  // evicted: the packet's copy keeps the model
    renderer::gpu_queue().drain();
    EXPECT_TRUE(glIsTexture(tex));
    EXPECT_TRUE(glIsVertexArray(vao));

    packet_ref.reset();  // the last reference: deletes handed over
    renderer::gpu_queue().drain();
    EXPECT_TRUE(glIsTexture(tex)) << "the packet has not retired";
    EXPECT_TRUE(glIsVertexArray(vao));

    renderer::gpu_queue().note_retired(packet);
    renderer::gpu_queue().drain();
    EXPECT_FALSE(glIsTexture(tex));
    EXPECT_FALSE(glIsVertexArray(vao));
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}
