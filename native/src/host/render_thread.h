// native/src/host/render_thread.h
//
// The render thread (render-thread spec 6.1, 6.2, 6.8, 6.12).
// init() (host_bindings.cc) builds one after every pass exists and the GL caps
// are read, unless the draw runs inline (DAUNTLESS_RENDER_INLINE=1, the test
// path); publish.cc's hand_over and wait_for_render forward to it, and
// shutdown() stops it before the GL teardown.
//
// Ownership: from construction to stop() the GL context is current on this
// thread only. Main keeps the window (poll, size, cursor, fullscreen) and
// builds packets; the thread draws them. It never takes the GIL and never
// calls Python (spec 6.1).
//
// Pacing, strictly one frame (spec 6.2): hand_over(N+1) puts the packet in a
// one-slot mailbox and waits ("main.wait_render") until the thread has TAKEN
// it, which it does only once it has finished N. So main builds N+1 while N
// draws, never further ahead, and a packet never queues behind another.
//
// The thread's loop, per packet:
//   1. apply main's profiler requests (enable, reset, GPU switches), then
//      begin the render timer's frame (both under the CGL lock: the GPU
//      timer's queries are GL);
//   2. wait for a packet ("render.wait_packet"), draining the GPU queue while
//      it waits ("render.idle_uploads", entered only when the queue has due
//      work; under the CGL lock, as 3, but NEVER across the wait itself:
//      main may be waiting for the lock in AppKit's update): GpuQueue::wait_for_work wakes on a push (so a blocking
//      render_call between packets runs at once) or a kick (a packet, a
//      stop, a profiler request), and times out every 1 ms. A profiler
//      request arriving here drops the frame begun in 1 (FrameTimer::
//      drop_frame) and the loop goes back to 1; so does any other exit that
//      skips 4 (stop, an exception: FrameDropGuard);
//   3. draw it (publish.h render_side_draw, scope "render"): the GPU queue's
//      drain and the passes' pending applies ("render.uploads"),
//      render_packet, the CEF buffer's release, the swap ("present"), all
//      under the CGL lock (macOS; render-thread.md "CGL lock"); the
//      packet retires on every exit, a throw included (publish_core.h
//      run_handed_over);
//   4. end the timer's frame (under the CGL lock); hand main a copy of the timer (FrameTimerView)
//      and of the draw's products (render_frame.h RetiredDraw); count the
//      packet completed.
//
// Errors: an exception from any
// part of the loop (the draw, or the requests, the timer, the idle drain and
// the retired copy around it) is kept, the thread takes no more packets and
// exits, and the next hand_over or wait_idle on main
// throws std::runtime_error("render thread: " + what), every time after that
// too. No hang: every wait on main also ends when the thread has failed or
// exited. stop() still joins it.
//
// Exit (stop, or a failure): mark_render_thread_stopped(), close the GPU queue
// (a render_call pushed after this is refused and throws), one last drain (a
// job pushed before the close still runs; under the CGL lock), release the
// context. stop() then
// makes the context current on main and gives main the render role back, so
// shutdown's GL teardown runs there.
//
// Test-only switches, read once at construction (environment, not bindings):
//   DAUNTLESS_RENDER_TEST_DELAY_MS=<ms>   sleep that long in every draw;
//   DAUNTLESS_RENDER_TEST_THROW_AT=<n>    throw from the n-th packet's draw;
//   DAUNTLESS_RENDER_TEST_THROW_AFTER=<n> throw once the n-th packet retired
//                                         (outside the draw);
//   DAUNTLESS_RENDER_TEST_START_FAIL=1    std::thread "fails" to start, so
//                                         the constructor's fallback runs.
#pragma once

#include <condition_variable>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include <renderer/frame_packet.h>
#include <renderer/frame_timer.h>

#include "render_frame.h"

struct GLFWwindow;

namespace dauntless::host {

class RenderThread {
public:
    /// Main: unbind the context here, start the thread, and return once it
    /// holds the context and the render role. If the thread cannot be made,
    /// the context is current on main again and the exception propagates.
    RenderThread(RenderContext& ctx, GLFWwindow* window);
    /// stop() if it was not called.
    ~RenderThread();

    RenderThread(const RenderThread&) = delete;
    RenderThread& operator=(const RenderThread&) = delete;

    /// Main: blocks until the PREVIOUS packet was taken (it was, when this
    /// returned last time), places `packet`, and blocks until the thread has
    /// taken it. Throws after a failure (the packet's CEF buffer released).
    void hand_over(std::unique_ptr<renderer::FramePacket> packet);
    /// Main: every packet handed over drawn and retired, every profiler
    /// request applied, and every GPU-queue job pushed before this call run.
    /// Throws after a failure.
    void wait_idle();
    /// Main: stop taking packets, join, make the context current on main and
    /// give main the render role. Idempotent. Never throws for a failure.
    void stop();

    /// Main: run `fn` on the render timer, on the render thread, before its
    /// next frame begins; `fn` also runs on main's shadow copy of the timer's
    /// switches, so view() answers what main asked at once.
    void post_profiler(const std::function<void(renderer::FrameTimer&)>& fn);
    /// Main: the render timer as of the last frame the thread finished; while
    /// a request is still unapplied, the shadow's (empty readings, main's
    /// switches). enabled / gpu_requested / gpu_focus are always main's.
    renderer::FrameTimerView timer_view() const;
    /// Main: the products of the newest packet finished since the last call.
    std::optional<RetiredDraw> take_retired();
    /// Any thread: packets handed over and not finished yet (a failed
    /// packet stays counted).
    std::uint64_t in_flight() const;

private:
    void run();
    /// One pass of run()'s loop: false once stop() asked it to end. Throws
    /// whatever the pass threw (run() turns it into the failure).
    bool loop_once(renderer::FrameTimer& timer, std::uint64_t& drawn);
    [[noreturn]] void throw_failure(std::unique_lock<std::mutex>& lk);
    void apply_profiler_requests(renderer::FrameTimer& timer);

    RenderContext& ctx_;
    GLFWwindow* window_;
    int test_delay_ms_ = 0;
    std::uint64_t test_throw_at_ = 0;
    std::uint64_t test_throw_after_ = 0;

    mutable std::mutex m_;
    std::condition_variable cv_;   // main's waits: taken, completed, fence, failure, exit
    std::unique_ptr<renderer::FramePacket> mailbox_;
    std::uint64_t handed_ = 0;      // packets placed in the mailbox (main)
    std::uint64_t completed_ = 0;   // packets finished (render)
    bool started_ = false;
    bool stop_ = false;
    bool failed_ = false;
    bool exited_ = false;
    bool stopped_ = false;          // stop() ran (main)
    std::string error_what_;
    std::uint64_t fence_asked_ = 0;
    std::uint64_t fence_reached_ = 0;

    std::vector<std::function<void(renderer::FrameTimer&)>> profiler_requests_;
    std::uint64_t profiler_asked_ = 0;     // requests posted (main)
    std::uint64_t profiler_applied_ = 0;   // requests applied (render)
    renderer::FrameTimerView snapshot_;
    std::uint64_t snapshot_gen_ = 0;       // profiler_applied_ when taken
    renderer::FrameTimer shadow_;          // main only: the switches main set

    std::optional<RetiredDraw> retired_;

    std::thread thread_;
};

}  // namespace dauntless::host
