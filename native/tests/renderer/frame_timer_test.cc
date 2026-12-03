// native/tests/renderer/frame_timer_test.cc
//
// The GPU-timer choice and the GL_TIME_ELAPSED scope rule, without a GL
// context. The GL behaviour (spans actually measured, no timestamp query ever
// issued on a 0-bit driver, no stall) is covered by
// tests/host/test_frame_profiler_gl.py.
#include "renderer/frame_timer.h"

#include <gtest/gtest.h>

#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

using renderer::FrameTimer;
using GpuTimer = renderer::FrameTimer::GpuTimer;

TEST(FrameTimerGpuTimer, TimestampWhenTheDriverDeclaresATimestampCounter) {
    EXPECT_EQ(FrameTimer::choose_gpu_timer(64, 32), GpuTimer::Timestamp);
    EXPECT_EQ(FrameTimer::choose_gpu_timer(36, 0), GpuTimer::Timestamp);
}

TEST(FrameTimerGpuTimer, ElapsedWhenTheTimestampCounterHasZeroBits) {
    // Apple's GL-over-Metal (measured 2026-10-08): GL_TIMESTAMP 0 bits,
    // GL_TIME_ELAPSED 32 bits.
    EXPECT_EQ(FrameTimer::choose_gpu_timer(0, 32), GpuTimer::Elapsed);
}

TEST(FrameTimerGpuTimer, NoneWhenNeitherCounterHasBits) {
    EXPECT_EQ(FrameTimer::choose_gpu_timer(0, 0), GpuTimer::None);
    // glGetQueryiv leaves its output untouched on error; the caller seeds -1.
    EXPECT_EQ(FrameTimer::choose_gpu_timer(-1, -1), GpuTimer::None);
}

TEST(FrameTimerGpuTimer, ElapsedTimesOnlyTheChildrenOfTheFrameScope) {
    // GL_TIME_ELAPSED cannot nest: one query active per target. The frame
    // scope (depth 0) encloses everything, so the queries go one level down,
    // where scopes are strictly sequential.
    EXPECT_FALSE(FrameTimer::elapsed_times_depth(0));
    EXPECT_TRUE(FrameTimer::elapsed_times_depth(1));
    EXPECT_FALSE(FrameTimer::elapsed_times_depth(2));
    EXPECT_FALSE(FrameTimer::elapsed_times_depth(5));
}

TEST(FrameTimerGpuTimer, ADisabledTimerHasNoGpuTimer) {
    FrameTimer t;
    EXPECT_EQ(t.gpu_timer(), GpuTimer::None);
}

// GPU timing is opt-in. With it on, the timer queries make the CPU wait for
// the GPU every frame on Apple's GL, adding about the GPU frame time
// (docs/reference/engine/perf-register.md, M-6 / SIG-019), so a default capture must
// not issue them.
TEST(FrameTimerGpuTimer, GpuTimingIsOffByDefault) {
    FrameTimer t;
    EXPECT_FALSE(t.gpu_requested());
}

TEST(FrameTimerGpuTimer, NotRequestedMeansNoGpuTimerWhateverTheDriverOffers) {
    EXPECT_EQ(FrameTimer::select_gpu_timer(false, 64, 32), GpuTimer::None);
    EXPECT_EQ(FrameTimer::select_gpu_timer(false, 0, 32), GpuTimer::None);
}

TEST(FrameTimerGpuTimer, RequestedFollowsTheDriversCounterBits) {
    EXPECT_EQ(FrameTimer::select_gpu_timer(true, 64, 32), GpuTimer::Timestamp);
    EXPECT_EQ(FrameTimer::select_gpu_timer(true, 0, 32), GpuTimer::Elapsed);
    EXPECT_EQ(FrameTimer::select_gpu_timer(true, 0, 0), GpuTimer::None);
}

TEST(FrameTimerGpuTimer, RequestingGpuTimingIsRemembered) {
    FrameTimer t;
    t.set_gpu_requested(true);
    EXPECT_TRUE(t.gpu_requested());
    t.set_gpu_requested(false);
    EXPECT_FALSE(t.gpu_requested());
}

// M-1 (docs/reference/engine/perf-register.md): GL_TIME_ELAPSED cannot nest, so on
// Apple's GL only the top-level passes get a GPU figure. A GPU FOCUS names
// nested scopes to time anyway: while one is open, its depth-1 ancestor's
// query is suspended and resumed after, so the ancestor still totals every
// segment, the focus scope included.
TEST(FrameTimerGpuFocus, NoFocusByDefault) {
    FrameTimer t;
    EXPECT_TRUE(t.gpu_focus().empty());
    EXPECT_FALSE(t.is_gpu_focus("space.opaque"));
}

TEST(FrameTimerGpuFocus, FocusNamesAreRememberedAndMatchedExactly) {
    FrameTimer t;
    t.set_gpu_focus({"space.opaque", "rock.puffs.draw"});
    EXPECT_EQ(t.gpu_focus().size(), 2u);
    EXPECT_TRUE(t.is_gpu_focus("space.opaque"));
    EXPECT_TRUE(t.is_gpu_focus("rock.puffs.draw"));
    EXPECT_FALSE(t.is_gpu_focus("space"));
    EXPECT_FALSE(t.is_gpu_focus("space.opaque.x"));
    t.set_gpu_focus({});
    EXPECT_FALSE(t.is_gpu_focus("space.opaque"));
}

TEST(FrameTimerGpuFocus, OnlyANestedFocusScopeWithNoFocusOpenSplitsTheQuery) {
    // depth 1 is already timed; depth 0 is the frame; a focus scope inside
    // another open focus scope stays untimed (its time is in the outer one).
    EXPECT_FALSE(FrameTimer::focus_splits(0, true, false));
    EXPECT_FALSE(FrameTimer::focus_splits(1, true, false));
    EXPECT_TRUE(FrameTimer::focus_splits(2, true, false));
    EXPECT_TRUE(FrameTimer::focus_splits(4, true, false));
    EXPECT_FALSE(FrameTimer::focus_splits(3, true, true));
    EXPECT_FALSE(FrameTimer::focus_splits(3, false, false));
}

// ── Two timers (render-thread spec 6.9) ──────────────────────────────────────
// Main's half of the frame and the render side's are timed apart; a scope
// lands on the CALLING thread's current timer. None of these issue GL: every
// timer here is GPU-incapable (the render timer probes the driver on its
// first enabled frame, which needs a context: tests/host covers it).

namespace {
std::vector<std::string> raw_names(const FrameTimer& t) {
    std::vector<std::string> out;
    for (const auto& r : t.last_frame_raw()) out.push_back(r.name);
    return out;
}
}  // namespace

TEST(FrameTimerThreads, AScopeLandsOnTheCallingThreadsCurrentTimer) {
    FrameTimer a(false), b(false);
    a.set_enabled(true);
    b.set_enabled(true);
    a.begin_frame();
    b.begin_frame();
    {
        renderer::ScopedCurrentFrameTimer use_a(a);
        DAUNTLESS_FRAME_SCOPE("on_a");
        {
            renderer::ScopedCurrentFrameTimer use_b(b);
            DAUNTLESS_FRAME_SCOPE("on_b");
        }
        DAUNTLESS_FRAME_SCOPE("on_a_again");
    }
    a.end_frame();
    b.end_frame();
    EXPECT_EQ(raw_names(a), (std::vector<std::string>{"on_a", "on_a_again"}));
    EXPECT_EQ(raw_names(b), (std::vector<std::string>{"on_b"}));
    // Restored: no scoped timer left, so the thread's timer is main's.
    EXPECT_EQ(&renderer::frame_timer(), &renderer::frame_timer_main());
}

TEST(FrameTimerThreads, EachThreadHasItsOwnCurrentTimer) {
    FrameTimer other(false);
    renderer::FrameTimer* seen_there = nullptr;
    std::thread t([&] {
        renderer::ScopedCurrentFrameTimer use(other);
        seen_there = &renderer::frame_timer();
    });
    t.join();
    EXPECT_EQ(seen_there, &other);
    EXPECT_EQ(&renderer::frame_timer(), &renderer::frame_timer_main());
}

TEST(FrameTimerThreads, TheMainTimerNeverTimesTheGpu) {
    FrameTimer& m = renderer::frame_timer_main();
    EXPECT_FALSE(m.gpu_capable());
    EXPECT_TRUE(renderer::frame_timer_render().gpu_capable());
    m.set_gpu_requested(true);
    EXPECT_FALSE(m.gpu_requested());
    // Enabled with no GL context: a GPU-capable timer would probe the driver
    // here; main's issues no GL call at all.
    m.set_enabled(true);
    m.begin_frame();
    { DAUNTLESS_FRAME_SCOPE("publish"); }
    m.end_frame();
    EXPECT_EQ(m.gpu_timer(), GpuTimer::None);
    EXPECT_EQ(raw_names(m), (std::vector<std::string>{"publish"}));
    m.set_enabled(false);
}

// Render-thread Task 9: main reads the render thread's timer through a copy
// the render thread takes at the end of each frame (FrameTimer is not
// thread-safe), so the copy must carry every reading the profiler bindings
// report.
TEST(FrameTimerThreads, AViewCopiesEveryReading) {
    renderer::FrameTimer t(/*gpu_capable=*/false);
    t.set_enabled(true);
    t.set_gpu_focus({"space.opaque"});
    for (int i = 0; i < 6; ++i) {
        t.begin_frame();
        t.push("render");
        t.push("render.uploads");
        t.pop();
        t.pop();
        t.end_frame();
    }
    const renderer::FrameTimerView v = t.view();
    EXPECT_TRUE(v.enabled);
    EXPECT_EQ(v.frames_resolved, t.frames_resolved());
    EXPECT_GT(v.frames_resolved, 0u);
    ASSERT_EQ(v.results.size(), t.results().size());
    for (std::size_t i = 0; i < v.results.size(); ++i) {
        EXPECT_EQ(v.results[i].name, t.results()[i].name);
        EXPECT_EQ(v.results[i].depth, t.results()[i].depth);
        EXPECT_EQ(v.results[i].calls, t.results()[i].calls);
        EXPECT_EQ(v.results[i].cpu_ms, t.results()[i].cpu_ms);
    }
    ASSERT_EQ(v.last_raw.size(), 2u);
    EXPECT_EQ(v.last_raw[1].name, "render.uploads");
    EXPECT_EQ(v.last_raw_cpu_ms, t.last_frame_raw_cpu_ms());
    EXPECT_EQ(v.frame_cpu_ms, t.frame_cpu_ms());
    EXPECT_EQ(v.gpu_focus, t.gpu_focus());
    EXPECT_EQ(v.gpu_requested, t.gpu_requested());
    EXPECT_EQ(v.gpu_timer, t.gpu_timer());
    EXPECT_EQ(v.timestamp_bits, t.timestamp_bits());
    EXPECT_EQ(v.elapsed_bits, t.elapsed_bits());
}

// Render-thread Task 10 (carried item 9): the render thread begins a frame
// before it waits for a packet; a profiler request arriving in the wait
// abandons that frame explicitly rather than beginning another over it.
TEST(FrameTimerThreads, ADroppedFrameLeavesNoTrace) {
    renderer::FrameTimer t(/*gpu_capable=*/false);
    t.set_enabled(true);
    t.begin_frame();
    t.push("first");
    t.pop();
    t.end_frame();
    t.begin_frame();
    t.push("dropped");
    t.push("left_open");   // an early exit with a scope still open
    t.drop_frame();
    t.push("after_drop");  // no frame open: ignored
    t.pop();
    t.end_frame();         // no frame open: records nothing
    ASSERT_EQ(t.last_frame_raw().size(), 1u);
    EXPECT_EQ(t.last_frame_raw()[0].name, "first");
    t.drop_frame();        // nothing open: a no-op
    t.begin_frame();
    t.push("kept");
    t.pop();
    t.end_frame();
    ASSERT_EQ(t.last_frame_raw().size(), 1u);
    EXPECT_EQ(t.last_frame_raw()[0].name, "kept");
    EXPECT_EQ(t.last_frame_raw()[0].depth, 0);
    for (int i = 0; i < FrameTimer::kRingDepth; ++i) {
        t.begin_frame();
        t.end_frame();
    }
    // The two ended frames resolved, the newest last; the dropped one never
    // did.
    EXPECT_EQ(t.frames_resolved(), 2u);
    std::vector<std::string> names;
    for (const auto& r : t.results()) names.push_back(r.name);
    EXPECT_EQ(names, (std::vector<std::string>{"kept"}));
}

// The render side's frame on an exit that skips end_frame (the render
// thread's loop leaving on stop or an exception, the inline hand_over's draw
// throwing): the guard declared after begin_frame drops it, so nothing it
// opened is left running into the next frame.
TEST(FrameTimerThreads, AGuardDropsAFrameLeftOpenByAnException) {
    renderer::FrameTimer t(/*gpu_capable=*/false);
    t.set_enabled(true);
    t.begin_frame();
    t.push("first");
    t.pop();
    t.end_frame();
    try {
        t.begin_frame();
        renderer::FrameDropGuard guard(t);
        t.push("thrown_out_of");
        throw std::runtime_error("the draw failed");
    } catch (const std::runtime_error&) {
    }
    t.end_frame();   // dropped: no frame open, so this records nothing
    ASSERT_EQ(t.last_frame_raw().size(), 1u);
    EXPECT_EQ(t.last_frame_raw()[0].name, "first");
}

TEST(FrameTimerThreads, AGuardDropsAFrameLeftOpenByAnEarlyReturn) {
    renderer::FrameTimer t(/*gpu_capable=*/false);
    t.set_enabled(true);
    auto loop_once = [&t](bool stop) {
        t.begin_frame();
        renderer::FrameDropGuard guard(t);
        t.push(stop ? "stopped" : "drawn");
        if (stop) return false;
        t.pop();
        t.end_frame();
        return true;   // the guard's drop after end_frame is a no-op
    };
    EXPECT_TRUE(loop_once(false));
    ASSERT_EQ(t.last_frame_raw().size(), 1u);
    EXPECT_EQ(t.last_frame_raw()[0].name, "drawn");
    EXPECT_FALSE(loop_once(true));
    t.end_frame();
    ASSERT_EQ(t.last_frame_raw().size(), 1u);
    EXPECT_EQ(t.last_frame_raw()[0].name, "drawn");
}
