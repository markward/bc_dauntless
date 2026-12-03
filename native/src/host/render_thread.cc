// native/src/host/render_thread.cc -- the render thread: see render_thread.h.
#include "render_thread.h"

#include <GLFW/glfw3.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include <utility>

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
    thread_ = std::thread([this] { run(); });
    // Main must not post to the render side before the thread holds the
    // render role: until then every thread passes for the render thread, and
    // render_post / render_call would run GL here, with no context.
    std::unique_lock<std::mutex> lk(m_);
    cv_.wait(lk, [this] { return started_; });
}

RenderThread::~RenderThread() { stop(); }

void RenderThread::throw_failure(std::unique_lock<std::mutex>& lk) {
    const std::string what = failed_ ? error_what_ : std::string("stopped");
    error_ = nullptr;   // reported here; take_error() has nothing left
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

std::exception_ptr RenderThread::take_error() {
    std::lock_guard<std::mutex> lk(m_);
    return std::exchange(error_, nullptr);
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
    // A request the thread has not applied yet (each one resets the timer):
    // main's switches with no readings.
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
    for (;;) {
        apply_profiler_requests(timer);
        timer.begin_frame();

        // 1. Wait for a packet, draining the GPU queue meanwhile (spec 6.4).
        std::unique_ptr<renderer::FramePacket> pkt;
        bool stopping = false;
        bool requests = false;
        timer.push(kScopeRenderWaitPacket);
        for (;;) {
            {
                std::lock_guard<std::mutex> lk(m_);
                if (stop_) { stopping = true; break; }
                // Before the packet: a switch main flipped before handing it
                // over applies to its frame.
                if (!profiler_requests_.empty()) { requests = true; break; }
                if (mailbox_) { pkt = std::move(mailbox_); break; }
            }
            renderer::gpu_queue().drain();
            renderer::gpu_queue().wait_for_work(kIdleWait);
        }
        timer.pop();
        if (stopping) break;
        // Every request resets the timer, so the frame begun above is
        // dropped with it.
        if (requests) continue;
        cv_.notify_all();   // taken: main's hand_over returns

        // 2-7. Draw, release the CEF buffer, swap, retire.
        // CGL-LOCK POINT (Task 0 verdict pending): render steps 3-6 (the
        // drain, render_packet, the CEF release, the swap) would hold the
        // CGL context lock here, paired with main's poll_events (publish).
        ++drawn;
        try {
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
        } catch (const std::exception& e) {
            std::lock_guard<std::mutex> lk(m_);
            failed_ = true;
            error_what_ = e.what();
            error_ = std::current_exception();
        } catch (...) {
            std::lock_guard<std::mutex> lk(m_);
            failed_ = true;
            error_what_ = "unknown exception";
            error_ = std::current_exception();
        }
        if (failed_) {   // written only by this thread
            std::fprintf(stderr, "[render-thread] the draw failed: %s\n",
                         error_what_.c_str());
            break;
        }
        // The packet dies here, on the render thread: the last reference to
        // a model it held frees that model's GL names through the GPU queue.
        pkt.reset();
        timer.end_frame();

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
    }

    // Exit: no render_call may wait on this thread from here on.
    renderer::mark_render_thread_stopped();
    renderer::gpu_queue().close();
    renderer::gpu_queue().drain();
    glfwMakeContextCurrent(nullptr);
    {
        std::lock_guard<std::mutex> lk(m_);
        exited_ = true;
    }
    cv_.notify_all();
}

}  // namespace dauntless::host
