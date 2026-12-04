// native/tests/renderer/gl_context_lock_test.cc
//
// The macOS CGL context lock the render thread shares with main
// (docs/reference/engine/render-thread.md, "CGL lock"):
//   - Window::cgl_context() is the window's context, or null off Apple;
//   - renderer::GlContextLock holds it (a no-op for null);
//   - a resize or a move on main waits while another thread (the render
//     thread's draw) holds it. GLFW's delegate calls [NSOpenGLContext update],
//     which on macOS 26 takes the lock itself (-[NSOpenGLContext lock] ->
//     CGLLockContext, sampled 2026-12-04); the vendored GLFW takes it around
//     the call too (native/third_party/glfw/PATCHES.md). These tests pin the
//     behaviour the render thread needs, not which of the two supplies it;
//   - CGLLockContext is recursive on one thread, which is what makes the GLFW
//     patch's lock safe to nest around AppKit's. The design never nests it
//     otherwise.
#include <gtest/gtest.h>

#include <renderer/gl_context_lock.h>
#include <renderer/window.h>

#include <GLFW/glfw3.h>

#include <atomic>
#include <chrono>
#include <future>
#include <stdexcept>
#include <thread>

#ifdef __APPLE__
#include <OpenGL/OpenGL.h>
#endif

namespace {

using Clock = std::chrono::steady_clock;

TEST(GlContextLock, NullContextIsANoOp) {
    renderer::GlContextLock lock(nullptr);
    SUCCEED();
}

#ifdef __APPLE__

TEST(GlContextLock, WindowExposesItsCglContext) {
    try {
        renderer::Window w(64, 64, "cgl-context", /*visible=*/false);
        // The constructor makes the context current on this thread.
        EXPECT_NE(w.cgl_context(), nullptr);
        EXPECT_EQ(w.cgl_context(), static_cast<void*>(CGLGetCurrentContext()));
    } catch (const std::runtime_error& e) {
        GTEST_SKIP() << "no GL context available: " << e.what();
    }
}

TEST(GlContextLock, HeldGuardExcludesAnotherThread) {
    try {
        renderer::Window w(64, 64, "cgl-exclude", /*visible=*/false);
        auto* cgl = static_cast<CGLContextObj>(w.cgl_context());
        ASSERT_NE(cgl, nullptr);
        std::atomic<bool> got{false};
        std::thread other;
        {
            renderer::GlContextLock lock(w.cgl_context());
            other = std::thread([&] {
                CGLLockContext(cgl);
                got = true;
                CGLUnlockContext(cgl);
            });
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            EXPECT_FALSE(got.load()) << "the other thread took a held lock";
        }
        other.join();
        EXPECT_TRUE(got.load());
    } catch (const std::runtime_error& e) {
        GTEST_SKIP() << "no GL context available: " << e.what();
    }
}

// The recursion probe: two CGLLockContext calls on one thread. Run on a
// worker with a timeout, so a non-recursive lock shows as a deadlock the
// test can report instead of a hang.
TEST(GlContextLock, CglLockIsRecursiveOnOneThread) {
    try {
        renderer::Window w(64, 64, "cgl-recursion", /*visible=*/false);
        auto* cgl = static_cast<CGLContextObj>(w.cgl_context());
        ASSERT_NE(cgl, nullptr);
        std::promise<void> done;
        std::future<void> f = done.get_future();
        std::thread probe([cgl, &done] {
            CGLLockContext(cgl);
            CGLLockContext(cgl);   // deadlocks here if not recursive
            CGLUnlockContext(cgl);
            CGLUnlockContext(cgl);
            done.set_value();
        });
        if (f.wait_for(std::chrono::seconds(2)) != std::future_status::ready) {
            // Stuck holding the lock: leak the thread and the window (their
            // teardown would wait on the lock) and fail.
            probe.detach();
            new renderer::Window(std::move(w));
            FAIL() << "CGLLockContext is NOT recursive: a second lock on one "
                      "thread deadlocked";
        }
        probe.join();
    } catch (const std::runtime_error& e) {
        GTEST_SKIP() << "no GL context available: " << e.what();
    }
}

// While another thread holds the lock (the render thread's draw), a resize or
// a move on main reaches [NSOpenGLContext update] and waits for it.
template <class Op>
void expect_op_waits_for_lock(renderer::Window& w, Op&& op) {
    auto* cgl = static_cast<CGLContextObj>(w.cgl_context());
    ASSERT_NE(cgl, nullptr);
    // As in the game: the context is current on the drawing thread, not main.
    glfwMakeContextCurrent(nullptr);
    std::promise<void> held;
    std::atomic<long long> released_at{0};
    std::thread drawer([&] {
        renderer::GlContextLock lock(w.cgl_context());
        held.set_value();
        std::this_thread::sleep_for(std::chrono::milliseconds(200));
        released_at = Clock::now().time_since_epoch().count();
    });
    held.get_future().wait();
    op();
    const long long done_at = Clock::now().time_since_epoch().count();
    drawer.join();
    EXPECT_GE(done_at, released_at.load())
        << "the window op finished while another thread held the CGL lock";
}

TEST(GlContextLock, GlfwResizeWaitsForTheLock) {
    try {
        renderer::Window w(320, 240, "cgl-resize", /*visible=*/false);
        expect_op_waits_for_lock(w, [&] {
            glfwSetWindowSize(w.native_handle(), 400, 300);
            w.poll_events();
        });
    } catch (const std::runtime_error& e) {
        GTEST_SKIP() << "no GL context available: " << e.what();
    }
}

TEST(GlContextLock, GlfwMoveWaitsForTheLock) {
    try {
        renderer::Window w(320, 240, "cgl-move", /*visible=*/false);
        int x = 0, y = 0;
        glfwGetWindowPos(w.native_handle(), &x, &y);
        expect_op_waits_for_lock(w, [&] {
            glfwSetWindowPos(w.native_handle(), x + 40, y + 30);
            w.poll_events();
        });
    } catch (const std::runtime_error& e) {
        GTEST_SKIP() << "no GL context available: " << e.what();
    }
}

#else

TEST(GlContextLock, WindowHasNoCglContextOffApple) {
    try {
        renderer::Window w(64, 64, "cgl-context", /*visible=*/false);
        EXPECT_EQ(w.cgl_context(), nullptr);
    } catch (const std::runtime_error& e) {
        GTEST_SKIP() << "no GL context available: " << e.what();
    }
}

#endif

}  // namespace
