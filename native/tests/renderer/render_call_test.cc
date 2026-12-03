// renderer::render_call (renderer/render_call.h, spec 2026-12-03-render-
// thread-design §4/§6.4): a rare, small GL call from main runs on the render
// thread and main blocks for its result. Inline (no render thread, or already
// on it) it runs the callable directly.
#include <gtest/gtest.h>

#include <renderer/gpu_queue.h>
#include <renderer/render_call.h>
#include <renderer/thread_role.h>

#include <atomic>
#include <chrono>
#include <stdexcept>
#include <string>
#include <thread>

namespace {

// Drains the process GPU queue on its own thread, marked as the render
// thread, until stopped: a stand-in for Task 9's render thread.
class FakeRenderThread {
public:
    FakeRenderThread() {
        thread_ = std::thread([this] {
            renderer::mark_render_thread();
            marked_.store(true);
            while (!stop_.load()) {
                renderer::gpu_queue().drain();
                std::this_thread::sleep_for(std::chrono::microseconds(200));
            }
        });
        while (!marked_.load()) std::this_thread::yield();
    }
    ~FakeRenderThread() {
        stop_.store(true);
        thread_.join();
        renderer::reset_thread_roles_for_test();
    }
    std::thread::id id() const { return thread_.get_id(); }

private:
    std::atomic<bool> stop_{false};
    std::atomic<bool> marked_{false};
    std::thread thread_;
};

}  // namespace

TEST(RenderCall, RunsInlineWithNoRenderThread) {
    renderer::reset_thread_roles_for_test();
    const std::size_t queued = renderer::gpu_queue().pending_jobs();
    std::thread::id ran_on;
    const int v = renderer::render_call([&] {
        ran_on = std::this_thread::get_id();
        return 42;
    });
    EXPECT_EQ(v, 42);
    EXPECT_EQ(ran_on, std::this_thread::get_id()) << "inline: the caller's thread";
    EXPECT_EQ(renderer::gpu_queue().pending_jobs(), queued) << "inline pushes no job";
}

TEST(RenderCall, InlineVoidCallRuns) {
    renderer::reset_thread_roles_for_test();
    int ran = 0;
    renderer::render_call([&] { ++ran; });
    EXPECT_EQ(ran, 1);
}

TEST(RenderCall, InlinePropagatesAnException) {
    renderer::reset_thread_roles_for_test();
    EXPECT_THROW(renderer::render_call([]() -> int { throw std::runtime_error("boom"); }),
                 std::runtime_error);
}

TEST(RenderCall, ThreadedRunsOnTheRenderThreadAndReturnsItsValue) {
    renderer::reset_thread_roles_for_test();
    renderer::mark_main_thread();
    FakeRenderThread render;
    std::thread::id ran_on;
    const std::string v = renderer::render_call([&] {
        ran_on = std::this_thread::get_id();
        return std::string("pixel");
    });
    EXPECT_EQ(v, "pixel");
    EXPECT_EQ(ran_on, render.id()) << "threaded: the render thread runs it";
}

TEST(RenderCall, ThreadedPropagatesAnExceptionThroughTheFuture) {
    renderer::reset_thread_roles_for_test();
    renderer::mark_main_thread();
    FakeRenderThread render;
    try {
        renderer::render_call([]() -> int { throw std::runtime_error("no context"); });
        FAIL() << "the render thread's exception must reach the caller";
    } catch (const std::runtime_error& e) {
        EXPECT_STREQ(e.what(), "no context");
    }
    int ran = 0;
    renderer::render_call([&] { ++ran; });
    EXPECT_EQ(ran, 1) << "a void call blocks until it has run";
}
