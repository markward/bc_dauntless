// native/src/host/render_thread.cc -- the render thread: see render_thread.h.
#include "render_thread.h"

#include <GLFW/glfw3.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include <system_error>
#include <utility>

#include <renderer/gl_context_lock.h>
#include <renderer/gpu_queue.h>
#include <renderer/thread_role.h>

#include "publish.h"
#include "publish_core.h"

namespace dauntless::host {

namespace {

// The idle wait's backstop: a push or a kick wakes it at once.
constexpr auto kIdleWait = std::chrono::milliseconds(1);

long long env_number(const char* name) {
    const char* s = std::getenv(name);
    if (s == nullptr || *s == '\0') return 0;
    char* end = nullptr;
    const long long v = std::strtoll(s, &end, 10);
    return (end != nullptr && *end == '\0' && v > 0) ? v : 0;
}

}  // namespace

RenderThread::RenderThread(RenderContext& ctx, GLFWwindow* window)
    : ctx_(ctx), window_(window) {
    DAUNTLESS_ASSERT_MAIN();
    test_delay_ms_ = static_cast<int>(env_number("DAUNTLESS_RENDER_TEST_DELAY_MS"));
    test_throw_at_ = static_cast<std::uint64_t>(env_number("DAUNTLESS_RENDER_TEST_THROW_AT"));
    test_throw_after_ =
        static_cast<std::uint64_t>(env_number("DAUNTLESS_RENDER_TEST_THROW_AFTER"));
    // The switches main set before the thread existed (the timer is quiet:
    // nothing draws yet).
    renderer::FrameTimer& timer = renderer::frame_timer_render();
    shadow_.set_enabled(timer.enabled());
    shadow_.set_gpu_requested(timer.gpu_requested());
    shadow_.set_gpu_focus(timer.gpu_focus());
    snapshot_ = timer.view();

    renderer::gpu_queue().reopen();   // a previous render thread closed it
    // Spec 6.8: the context leaves main for good (until stop()).
    glfwMakeContextCurrent(nullptr);
    try {
        if (env_number("DAUNTLESS_RENDER_TEST_START_FAIL") != 0)
            throw std::system_error(
                std::make_error_code(std::errc::resource_unavailable_try_again),
                "DAUNTLESS_RENDER_TEST_START_FAIL");
        thread_ = std::thread([this] { run(); });
    } catch (...) {
        // No thread (std::thread throws std::system_error when the OS will
        // not make one): the context goes back to main, as it was, and the
        // caller decides (start_render_thread draws inline).
        glfwMakeContextCurrent(window_);
        throw;
    }
    // Main must not post to the render side before the thread holds the
    // render role: until then every thread passes for the render thread, and
    // render_post / render_call would run GL here, with no context.
    std::unique_lock<std::mutex> lk(m_);
    cv_.wait(lk, [this] { return started_; });
}

RenderThread::~RenderThread() { stop(); }

void RenderThread::throw_failure(std::unique_lock<std::mutex>& lk) {
    const std::string what = failed_ ? error_what_ : std::string("stopped");
    lk.unlock();
    throw std::runtime_error("render thread: " + what);
}

void RenderThread::hand_over(std::unique_ptr<renderer::FramePacket> packet) {
    DAUNTLESS_ASSERT_MAIN();
    std::unique_lock<std::mutex> lk(m_);
    if (failed_ || exited_) {
        const int buffer = packet->cef.buffer;
        lk.unlock();
        release_cef_buffer(buffer);   // no draw will hand it back
        lk.lock();
        throw_failure(lk);
    }
    // Strict one-frame pacing: the previous packet was taken before the last
    // hand_over returned, so the slot is empty.
    mailbox_ = std::move(packet);
    ++handed_;
    lk.unlock();
    renderer::gpu_queue().kick();
    lk.lock();
    {
        DAUNTLESS_FRAME_SCOPE(kScopeMainWaitRender);
        cv_.wait(lk, [this] { return !mailbox_ || failed_ || exited_; });
    }
    if (mailbox_) {
        // Never taken: the thread failed (or exited) first.
        std::unique_ptr<renderer::FramePacket> back = std::move(mailbox_);
        --handed_;
        lk.unlock();
        release_cef_buffer(back->cef.buffer);
        back.reset();
        lk.lock();
        throw_failure(lk);
    }
    if (failed_) throw_failure(lk);
}

void RenderThread::wait_idle() {
    std::unique_lock<std::mutex> lk(m_);
    cv_.wait(lk, [this] {
        return failed_ || exited_
            || (completed_ == handed_ && profiler_applied_ == profiler_asked_);
    });
    if (failed_) throw_failure(lk);
    if (exited_) return;
    // Every job pushed before this call: a fence job behind them (the queue
    // runs jobs FIFO). A push refused by a closed queue means the thread made
    // its last drain already.
    const std::uint64_t token = ++fence_asked_;
    lk.unlock();
    const bool queued = renderer::gpu_queue().push_if_open([this, token] {
        {
            std::lock_guard<std::mutex> g(m_);
            if (token > fence_reached_) fence_reached_ = token;
        }
        cv_.notify_all();
    });
    lk.lock();
    if (queued)
        cv_.wait(lk, [this, token] { return fence_reached_ >= token || exited_; });
    if (failed_) throw_failure(lk);
}

void RenderThread::stop() {
    DAUNTLESS_ASSERT_MAIN();
    {
        std::lock_guard<std::mutex> lk(m_);
        if (stopped_) return;
        stopped_ = true;
        stop_ = true;
    }
    renderer::gpu_queue().kick();
    if (thread_.joinable()) thread_.join();
    // The context and the render role come back to main for the GL teardown
    // (shutdown) and any render_call made from here on (it runs inline). The
    // stopped mark stays: a render_call from another thread still throws.
    glfwMakeContextCurrent(window_);
    renderer::mark_render_thread();
    renderer::mark_render_thread_stopped();
    // A packet handed over but never taken (the thread failed first) holds a
    // CEF buffer.
    std::unique_ptr<renderer::FramePacket> left;
    {
        std::lock_guard<std::mutex> lk(m_);
        left = std::move(mailbox_);
    }
    if (left) release_cef_buffer(left->cef.buffer);
}

void RenderThread::post_profiler(const std::function<void(renderer::FrameTimer&)>& fn) {
    DAUNTLESS_ASSERT_MAIN();
    fn(shadow_);
    {
        std::lock_guard<std::mutex> lk(m_);
        profiler_requests_.push_back(fn);
        ++profiler_asked_;
    }
    renderer::gpu_queue().kick();
}

renderer::FrameTimerView RenderThread::timer_view() const {
    renderer::FrameTimerView v;
    bool fresh = false;
    {
        std::lock_guard<std::mutex> lk(m_);
        fresh = snapshot_gen_ == profiler_asked_;
        if (fresh) v = snapshot_;
    }
    // A request the thread has not applied yet: main's switches with no
    // readings. One that changes a switch resets the timer when applied; one
    // that sets an unchanged value resets nothing, and the readings are only
    // hidden until the thread has applied it.
    if (!fresh) v = shadow_.view();
    v.enabled = shadow_.enabled();
    v.gpu_requested = shadow_.gpu_requested();
    v.gpu_focus = shadow_.gpu_focus();
    return v;
}

std::optional<RetiredDraw> RenderThread::take_retired() {
    std::lock_guard<std::mutex> lk(m_);
    return std::exchange(retired_, std::nullopt);
}

std::uint64_t RenderThread::in_flight() const {
    std::lock_guard<std::mutex> lk(m_);
    return handed_ - completed_;
}

void RenderThread::apply_profiler_requests(renderer::FrameTimer& timer) {
    std::vector<std::function<void(renderer::FrameTimer&)>> requests;
    std::uint64_t asked = 0;
    {
        std::lock_guard<std::mutex> lk(m_);
        if (profiler_requests_.empty()) return;
        requests.swap(profiler_requests_);
        asked = profiler_asked_;
    }
    for (auto& fn : requests) fn(timer);
    renderer::FrameTimerView view = timer.view();
    {
        std::lock_guard<std::mutex> lk(m_);
        profiler_applied_ = asked;
        snapshot_ = std::move(view);
        snapshot_gen_ = asked;
    }
    cv_.notify_all();
}

void RenderThread::run() {
    glfwMakeContextCurrent(window_);
    renderer::mark_render_thread();
    renderer::ScopedCurrentFrameTimer use_render(renderer::frame_timer_render());
    renderer::FrameTimer& timer = renderer::frame_timer_render();
    {
        std::lock_guard<std::mutex> lk(m_);
        started_ = true;
    }
    cv_.notify_all();

    std::uint64_t drawn = 0;
    // The WHOLE loop body is under the catch: the draw, and
    // around it the profiler requests, the timer's frame, the idle drain,
    // the timer view and capture_retired. An exception from any of them is
    // this thread's failure, reported on main; none may reach std::terminate.
    try {
        while (loop_once(timer, drawn)) {
        }
    } catch (const std::exception& e) {
        std::lock_guard<std::mutex> lk(m_);
        failed_ = true;
        error_what_ = e.what();
    } catch (...) {
        std::lock_guard<std::mutex> lk(m_);
        failed_ = true;
        error_what_ = "unknown exception";
    }
    if (failed_)   // written only by this thread
        std::fprintf(stderr, "[render-thread] failed: %s\n", error_what_.c_str());

    // Exit: no render_call may wait on this thread from here on.
    renderer::mark_render_thread_stopped();
    renderer::gpu_queue().close();
    {
        renderer::GlContextLock cgl(cgl_context_of(ctx_));   // GL: see the idle drain
        renderer::gpu_queue().drain();
    }
    glfwMakeContextCurrent(nullptr);
    {
        std::lock_guard<std::mutex> lk(m_);
        exited_ = true;
    }
    cv_.notify_all();
}

bool RenderThread::loop_once(renderer::FrameTimer& timer, std::uint64_t& drawn) {
    // The frame profiler's GPU timer (DAUNTLESS_PROFILE_GPU=1) issues GL
    // queries in begin_frame (the probe, and resolve's reads of an old
    // frame), push/pop, end_frame and drop_frame: each runs under the CGL
    // lock, like the draw (render-thread.md "CGL lock"), but only briefly.
    void* const cgl = cgl_context_of(ctx_);
    {
        renderer::GlContextLock lock(cgl);
        apply_profiler_requests(timer);
        timer.begin_frame();
    }
    // Every exit that skips end_frame below (stop, a profiler request, an
    // exception) drops the frame, with the context still current here, and
    // under the CGL lock (drop_frame may end a GPU query).
    struct LockedFrameDrop {
        renderer::FrameTimer& timer;
        void* cgl;
        ~LockedFrameDrop() {
            renderer::GlContextLock lock(cgl);
            timer.drop_frame();
        }
    } drop_if_left_open{timer, cgl};
    auto locked_timer = [&](auto&& op) {
        renderer::GlContextLock lock(cgl);
        op();
    };

    // 1. Wait for a packet, draining the GPU queue meanwhile (spec 6.4).
    // NEVER hold the CGL lock across this wait: main, waiting for the lock in
    // AppKit's [NSOpenGLContext update] (a resize inside poll_events), would
    // never hand over the packet this thread waits for: a deadlock. Lock only
    // around each GL step in it (the timer's push/pop, the idle drain).
    std::unique_ptr<renderer::FramePacket> pkt;
    bool requests = false;
    locked_timer([&] { timer.push(kScopeRenderWaitPacket); });
    for (;;) {
        {
            std::lock_guard<std::mutex> lk(m_);
            if (stop_) return false;
            // Before the packet: a switch main flipped before handing it
            // over applies to its frame.
            if (!profiler_requests_.empty()) { requests = true; break; }
            if (mailbox_) { pkt = std::move(mailbox_); break; }
        }
        // What the idle drain runs (uploads, frees, a render_call) is work,
        // not waiting: timed apart from the wait, and only when there is
        // some, so an idle wait stays one row.
        if (renderer::gpu_queue().has_due_work()) {
            // Uploads and frees are GL on the shared context: under the CGL
            // lock, as the draw (render-thread.md "CGL lock"), with the
            // timer's pop and push around them. Released before the wait.
            renderer::GlContextLock lock(cgl);
            timer.pop();
            {
                DAUNTLESS_FRAME_SCOPE(kScopeRenderIdleUploads);
                renderer::gpu_queue().drain();
            }
            timer.push(kScopeRenderWaitPacket);
        }
        renderer::gpu_queue().wait_for_work(kIdleWait);
    }
    locked_timer([&] { timer.pop(); });
    if (requests) {
        // The frame begun above holds only this wait. Abandon it (the
        // guard's drop): the requests apply at the top of the next pass (one
        // may reset the timer, another change nothing), and that pass begins
        // afresh.
        return true;
    }
    cv_.notify_all();   // taken: main's hand_over returns

    // 2-7. Draw, release the CEF buffer, swap, retire. render_side_draw holds
    // the CGL lock over the drain, render_packet, the CEF release and the
    // swap (render-thread.md "CGL lock").
    ++drawn;
    {
        const renderer::FramePacket& p = *pkt;
        run_handed_over(p, renderer::gpu_queue(), release_cef_buffer,
                        [&](const std::function<void()>& release) {
                            render_side_draw(ctx_, p, release, [&] {
                                if (test_delay_ms_ > 0)
                                    std::this_thread::sleep_for(
                                        std::chrono::milliseconds(test_delay_ms_));
                                if (test_throw_at_ != 0 && drawn == test_throw_at_)
                                    throw std::runtime_error(
                                        "DAUNTLESS_RENDER_TEST_THROW_AT: packet "
                                        + std::to_string(drawn));
                            });
                        });
    }
    // The packet dies here, on the render thread: the last reference to a
    // model it held frees that model's GL names through the GPU queue.
    pkt.reset();
    locked_timer([&] { timer.end_frame(); });
    if (test_throw_after_ != 0 && drawn == test_throw_after_)
        throw std::runtime_error("DAUNTLESS_RENDER_TEST_THROW_AFTER: packet "
                                 + std::to_string(drawn));

    // 8. Main's copies of the timer and of the draw's products.
    renderer::FrameTimerView view;
    const bool timed = timer.enabled();
    if (timed) view = timer.view();
    RetiredDraw retired = capture_retired(ctx_);
    {
        std::lock_guard<std::mutex> lk(m_);
        if (timed) {
            snapshot_ = std::move(view);
            snapshot_gen_ = profiler_applied_;
        }
        retired_ = std::move(retired);
        ++completed_;
    }
    cv_.notify_all();
    return true;
}

}  // namespace dauntless::host
