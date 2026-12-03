// native/src/host/publish.cc -- build_packet, hand_over, wait_for_render:
// see publish.h.
#include "publish.h"

#include <functional>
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

namespace dauntless::host {

std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared) {
    static std::uint64_t s_serial = 0;
    auto pkt = assemble_packet(prepared, ++s_serial, globals::packet_sources());
    globals::finish_settings(pkt->settings);
    return pkt;
}

namespace {

// The CEF paint buffer a packet carries, back to ui_cef (spec 6.7).
void release_cef_buffer(int buffer) {
#ifdef DAUNTLESS_ENABLE_CEF
    dauntless::ui_cef::release_frame(buffer);
#else
    (void)buffer;
#endif
}

// The render side's frame for one packet (spec 6.2): what the render
// thread's loop runs per packet from Task 9; inline, hand_over runs it here.
// `release` hands the CEF buffer back; run_handed_over (publish_core.h) does
// it, and retires the packet, on every exit, a throw included.
void render_side_frame(RenderContext& ctx, const renderer::FramePacket& pkt,
                       const std::function<void()>& release) {
    renderer::ScopedCurrentFrameTimer use_render(renderer::frame_timer_render());
    renderer::FrameTimer& timer = renderer::frame_timer_render();
    timer.begin_frame();
    {
        DAUNTLESS_FRAME_SCOPE("render");
        {
            // GPU resource queue (spec 6.4): the GL objects for everything
            // loaded since the last frame, and the frees the frames before
            // this one no longer draw. Then the state main-side bindings
            // stored for the GL thread (spec 4): the far pass's catalogue /
            // prefetch / upload-budget requests, and a system nebula profile
            // set or cleared since the last frame (its render() also
            // applies, but a clear must free the textures when nothing
            // draws).
            DAUNTLESS_FRAME_SCOPE("render.uploads");
            renderer::gpu_queue().drain();
            if (ctx.far_pass) ctx.far_pass->apply_requests();
            if (ctx.system_nebula_pass) ctx.system_nebula_pass->apply_pending();
        }
        render_packet(ctx, pkt);
        release();   // uploaded: main may paint into this buffer again
        {
            // Under vsync (glfwSwapInterval(1)) this scope IS the wait for
            // the next refresh. A large `present` with small siblings means
            // the frame finished early and blocked, not that presenting is
            // slow.
            DAUNTLESS_FRAME_SCOPE("present");
            ctx.window->swap_buffers();
        }
    }
    timer.end_frame();
}

}  // namespace

void hand_over(std::unique_ptr<renderer::FramePacket> packet) {
    DAUNTLESS_ASSERT_MAIN();
    // Inline: the render side's frame on this thread. Its serial brackets the
    // draw, so a GPU free handed over while it draws waits for it to retire.
    const renderer::FramePacket& pkt = *packet;
    run_handed_over(pkt, renderer::gpu_queue(), release_cef_buffer,
                    [&pkt](const std::function<void()>& release) {
                        render_side_frame(globals::g_render_ctx, pkt, release);
                    });
}

void wait_for_render() {
    // Inline (the only mode until the render thread exists, plan Task 9):
    // hand_over drew and retired every packet before publish returned, and
    // a job queued since then runs at the next hand_over's drain or, for a
    // render_call, at once. Nothing is in flight; nothing to wait for. Task
    // 9's threaded mode waits here, timed as kScopeMainWaitRender.
}

}  // namespace dauntless::host
