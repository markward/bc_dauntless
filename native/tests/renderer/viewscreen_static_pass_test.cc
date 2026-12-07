#include <gtest/gtest.h>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <string>
#include <memory>
#include <vector>
#include <glad/glad.h>
#include <renderer/window.h>
#include <renderer/pipeline.h>
#include <renderer/hdr_target.h>
#include <renderer/viewscreen_static_pass.h>

static std::vector<float> read_center(int w, int h) {
    std::vector<float> buf(static_cast<size_t>(w) * h * 4);
    glReadPixels(0, 0, w, h, GL_RGBA, GL_FLOAT, buf.data());
    return buf;  // pixel 0 is enough for a solid fill
}

TEST(ViewscreenStaticPass, BlendsNoiseOverFeed) {
    std::unique_ptr<renderer::Window> win;
    try { win = std::make_unique<renderer::Window>(16, 16, "vs-static", false); }
    catch (const std::runtime_error& e) { GTEST_SKIP() << e.what(); }

    renderer::Pipeline pipe;
    renderer::HdrTarget target;
    target.resize(16, 16);
    target.bind();
    glClearColor(0.2f, 0.4f, 0.6f, 1.0f);          // "feed"
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

    // Inject a 1x1 mid-grey noise texture directly (bypass file load).
    renderer::ViewscreenStaticPass pass;
    pass.set_solid_noise_for_test(0.8f);            // helper: 1x1 (0.8,0.8,0.8)
    pass.render(pipe.viewscreen_static_shader(), /*intensity=*/0.5f, /*t=*/0.0);

    auto px = read_center(16, 16);
    // mix(0.2, 0.8, 0.5) = 0.5 ; mix(0.4,0.8,0.5)=0.6 ; mix(0.6,0.8,0.5)=0.7
    EXPECT_NEAR(px[0], 0.5f, 0.02f);
    EXPECT_NEAR(px[1], 0.6f, 0.02f);
    EXPECT_NEAR(px[2], 0.7f, 0.02f);
}

TEST(ViewscreenStaticPass, IntensityZeroLeavesFeed) {
    std::unique_ptr<renderer::Window> win;
    try { win = std::make_unique<renderer::Window>(16, 16, "vs-static0", false); }
    catch (const std::runtime_error& e) { GTEST_SKIP() << e.what(); }
    renderer::Pipeline pipe;
    renderer::HdrTarget target; target.resize(16, 16); target.bind();
    glClearColor(0.2f, 0.4f, 0.6f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    renderer::ViewscreenStaticPass pass;
    pass.set_solid_noise_for_test(0.8f);
    pass.render(pipe.viewscreen_static_shader(), 0.0f, 0.0);
    auto px = read_center(16, 16);
    EXPECT_NEAR(px[0], 0.2f, 0.001f);
    EXPECT_NEAR(px[1], 0.4f, 0.001f);
    EXPECT_NEAR(px[2], 0.6f, 0.001f);
}

// Render-thread spec §4: set_viewscreen_static_source runs on main, which will
// hold no GL context. The paths are stored; the frames load (decode + GL
// upload) at the pass's next draw, on the render thread. has_textures() --
// which frame() gates the draw on -- is true while a load is pending.
TEST(ViewscreenStaticPass, SetTexturesLoadsAtTheNextDrawNotAtTheCall) {
    std::unique_ptr<renderer::Window> win;
    try { win = std::make_unique<renderer::Window>(16, 16, "vs-static-defer", false); }
    catch (const std::runtime_error& e) { GTEST_SKIP() << e.what(); }
    renderer::Pipeline pipe;
    renderer::HdrTarget target; target.resize(16, 16); target.bind();

    // A 1x1 uncompressed 32-bit TGA, top-left origin.
    const auto path = (std::filesystem::temp_directory_path() /
                       "vs_static_defer_test.tga").string();
    {
        const std::uint8_t tga[22] = {0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                      1, 0, 1, 0, 32, 0x28,
                                      200, 200, 200, 255};
        std::ofstream out(path, std::ios::binary);
        out.write(reinterpret_cast<const char*>(tga), sizeof(tga));
    }
    renderer::ViewscreenStaticPass pass;
    pass.set_textures({path});
    EXPECT_EQ(pass.frame_count(), 0) << "set_textures made a GL call";
    EXPECT_TRUE(pass.has_textures()) << "a pending load must still reach the draw";
    pass.render(pipe.viewscreen_static_shader(), 0.5f, 0.0);
    EXPECT_EQ(pass.frame_count(), 1) << "the draw loads the stored paths";
    pass.set_textures({path});                  // unchanged: nothing to do
    pass.render(pipe.viewscreen_static_shader(), 0.0f, 0.0);
    EXPECT_EQ(pass.frame_count(), 1);
    pass.set_textures({});
    EXPECT_EQ(pass.frame_count(), 1) << "set_textures made a GL call";
    pass.render(pipe.viewscreen_static_shader(), 0.0f, 0.0);   // intensity 0 still applies
    EXPECT_EQ(pass.frame_count(), 0);
    EXPECT_FALSE(pass.has_textures());
    EXPECT_EQ(glGetError(), static_cast<GLenum>(GL_NO_ERROR));
    std::error_code ec;
    std::filesystem::remove(path, ec);
}
