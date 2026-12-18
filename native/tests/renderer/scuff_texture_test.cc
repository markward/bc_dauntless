// renderer::prewarm_scuff_normal_texture (renderer/scuff_texture.h, render-
// thread spec §4): the boot prewarm runs on main, which will hold no GL
// context. It decodes the 12.6 MB map on the caller and pushes the upload onto
// the GPU queue; the render thread's next drain makes the texture.
#include <gtest/gtest.h>

#include <renderer/asset_path.h>
#include <renderer/gpu_queue.h>
#include <renderer/scuff_texture.h>
#include <renderer/window.h>

#include "support/content_root.h"

#include <glad/glad.h>

#include <memory>
#include <stdexcept>
#include <string>

namespace {

class ScuffTextureTest : public ::testing::Test {
protected:
    std::unique_ptr<renderer::Window> w;
    std::string saved_root;

    void SetUp() override {
        try {
            w = std::make_unique<renderer::Window>(16, 16, "scuff-texture-test", false);
        } catch (const std::runtime_error& e) {
            GTEST_SKIP() << "no GL context: " << e.what();
        }
        saved_root = renderer::project_asset_root();
        renderer::set_project_asset_root(
            (test_support::project_root() / "native" / "assets").string());
        renderer::set_scuff_normal_texture_override(0);
        renderer::reset_scuff_normal_texture();
        renderer::gpu_queue().drain();   // nothing left over from another test
    }
    void TearDown() override {
        if (!w) return;
        renderer::gpu_queue().drain();
        renderer::reset_scuff_normal_texture();
        renderer::set_project_asset_root(saved_root);
    }
};

}  // namespace

TEST_F(ScuffTextureTest, PrewarmUploadsInAGpuQueueJobNotAtTheCall) {
    const std::size_t before = renderer::gpu_queue().pending_jobs();
    renderer::prewarm_scuff_normal_texture();
    EXPECT_EQ(renderer::scuff_normal_texture_id(), 0u) << "prewarm made a GL call";
    EXPECT_EQ(renderer::gpu_queue().pending_jobs(), before + 1) << "one upload job";
    renderer::gpu_queue().drain();
    const unsigned int id = renderer::scuff_normal_texture_id();
    ASSERT_NE(id, 0u) << "the drain made no texture -- the test proves nothing";
    EXPECT_TRUE(glIsTexture(id));
    EXPECT_EQ(renderer::ensure_scuff_normal_texture(), id) << "the draw reuses it";
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
}

// A host shutdown between the prewarm and the drain resets the texture; the
// queued upload must not then install a texture into the dead session (its
// id would be reused by the next context for something else).
TEST_F(ScuffTextureTest, AResetBeforeTheDrainDropsThePrewarmUpload) {
    renderer::prewarm_scuff_normal_texture();
    renderer::reset_scuff_normal_texture();
    renderer::gpu_queue().drain();
    EXPECT_EQ(renderer::scuff_normal_texture_id(), 0u);
}
