// native/src/host/publish.cc -- build_packet, hand_over, wait_for_render:
// see publish.h.
#include "publish.h"

#include <cstdio>
#include <cstdlib>
#include <functional>
#include <optional>
#include <stdexcept>
#include <utility>

#include <renderer/frame_timer.h>
#include <renderer/gpu_queue.h>
#include <renderer/thread_role.h>

#ifdef DAUNTLESS_ENABLE_CEF
#include <ui_cef/cef_lifecycle.h>
#endif

#include "host_globals.h"
#include "publish_core.h"
#include "render_frame.h"
#include "render_thread.h"

namespace dauntless::host {

std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared) {
    static std::uint64_t s_serial = 0;
    auto pkt = assemble_packet(prepared, ++s_serial, globals::packet_sources());
    globals::finish_settings(pkt->settings);
    // Published from here on, for the GPU queue: a free handed over after
    // this (a JS->Python handler in this frame's pump, the next sim) may name
    // something this packet draws, so it waits for this packet to retire.
    renderer::gpu_queue().note_published(pkt->serial);
    return pkt;
}

void release_cef_buffer(int buffer) {
#ifdef DAUNTLESS_ENABLE_CEF
    dauntless::ui_cef::release_frame(buffer);
#else
    (void)buffer;
#endif
}

void render_side_draw(RenderContext& ctx, const renderer::FramePacket& pkt,
                      const std::function<void()>& release,
                      const std::function<void()>& before_draw) {
    DAUNTLESS_FRAME_SCOPE("render");
    {
        // GPU resource queue (spec 6.4): the GL objects for everything
        // loaded since the last frame, and the frees the frames before this
        // one no longer draw. Then the state main-side bindings stored for
        // the GL thread (spec 4): the far pass's catalogue / prefetch /
        // upload-budget requests, and a system nebula profile set or cleared
        // since the last frame (its render() also applies, but a clear must
        // free the textures when nothing draws).
        DAUNTLESS_FRAME_SCOPE("render.uploads");
        renderer::gpu_queue().drain();
        if (ctx.far_pass) ctx.far_pass->apply_requests();
        if (ctx.system_nebula_pass) ctx.system_nebula_pass->apply_pending();
    }
    if (before_draw) before_draw();
    render_packet(ctx, pkt);
    release();   // uploaded: main may paint into this buffer again
    {
        // Under vsync (glfwSwapInterval(1)) this scope IS the wait for the
        // next refresh. A large `present` with small siblings means the frame
        // finished early and blocked, not that presenting is slow.
        DAUNTLESS_FRAME_SCOPE("present");
        ctx.window->swap_buffers();
    }
}

namespace {

// The render thread, while one runs (init to shutdown, unless inline).
std::unique_ptr<RenderThread> g_render_thread;
// Inline: the products of the draw hand_over just ran.
std::optional<RetiredDraw> g_inline_retired;

}  // namespace

void hand_over(std::unique_ptr<renderer::FramePacket> packet) {
    DAUNTLESS_ASSERT_MAIN();
    if (g_render_thread) {
        g_render_thread->hand_over(std::move(packet));
        return;
    }
    // Inline: the render side's frame on this thread. Its serial brackets the
    // draw, so a GPU free handed over while it draws waits for it to retire.
    const renderer::FramePacket& pkt = *packet;
    RenderContext& ctx = globals::g_render_ctx;
    renderer::ScopedCurrentFrameTimer use_render(renderer::frame_timer_render());
    renderer::FrameTimer& timer = renderer::frame_timer_render();
    timer.begin_frame();
    run_handed_over(pkt, renderer::gpu_queue(), release_cef_buffer,
                    [&](const std::function<void()>& release) {
                        render_side_draw(ctx, pkt, release, {});
                    });
    timer.end_frame();
    g_inline_retired = capture_retired(ctx);
}

void wait_for_render() {
    // Inline (or no thread yet / any more): hand_over drew and retired every
    // packet before publish returned, and a job queued since runs at the next
    // hand_over's drain or, for a render_call, at once. Nothing in flight.
    if (!g_render_thread) return;
    if (renderer::on_main_thread()) {
        DAUNTLESS_FRAME_SCOPE(kScopeMainWaitRender);
        g_render_thread->wait_idle();
    } else {
        g_render_thread->wait_idle();
    }
}

void drain_render_for_lifetime(const char* who) noexcept {
    try {
        wait_for_render();
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[render-thread] %s after a failure: %s\n", who, e.what());
    } catch (...) {
        std::fprintf(stderr, "[render-thread] %s after a failure\n", who);
    }
}

void start_render_thread(RenderContext& ctx, GLFWwindow* window) {
    DAUNTLESS_ASSERT_MAIN();
    if (g_render_thread) throw std::runtime_error("start_render_thread: one is running");
    g_render_thread = std::make_unique<RenderThread>(ctx, window);
    // A process that exits without shutdown() (an exception past the host
    // loop's own) must not destroy the GPU queue and the timers under a
    // running thread, nor a joinable std::thread (std::terminate): stop it
    // first. Registered after both statics exist, so it runs before they die.
    static const bool s_at_exit = [] {
        std::atexit([] {
            if (g_render_thread) {
                g_render_thread->stop();
                g_render_thread.reset();
            }
        });
        return true;
    }();
    (void)s_at_exit;
}

void stop_render_thread() {
    DAUNTLESS_ASSERT_MAIN();
    if (!g_render_thread) return;
    // Spec 6.10: nothing may still draw a packet that names what shutdown
    // destroys. After a failure the thread draws nothing: log and go on, so
    // shutdown() still returns.
    drain_render_for_lifetime("shutdown");
    g_render_thread->stop();
    g_render_thread.reset();
}

renderer::FrameTimerView render_timer_view() {
    if (g_render_thread) return g_render_thread->timer_view();
    return renderer::frame_timer_render().view();
}

void render_timer_request(const std::function<void(renderer::FrameTimer&)>& fn) {
    if (g_render_thread) g_render_thread->post_profiler(fn);
    else fn(renderer::frame_timer_render());
}

std::optional<RetiredDraw> take_retired_draw() {
    if (g_render_thread) return g_render_thread->take_retired();
    return std::exchange(g_inline_retired, std::nullopt);
}

}  // namespace dauntless::host
