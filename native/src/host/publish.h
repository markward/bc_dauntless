// native/src/host/publish.h
//
// Publishing a frame (render-thread spec 6.2, 6.3, 6.7): the packet the draw
// of this frame reads, built on main after prepare_frame, and its hand-over
// to the render side. Internal to native/src/host.
//
// The frame binding is publish (host_bindings.cc), in this order:
//   1. prepare_frame()                      scope "prepare"
//   2. build_packet()                       scope "build_packet"
//   3. the key / mouse previous-state snapshot
//   4. poll_events()                        scope "poll_events"
//   5. ui_cef::pump()                       scope "cef.pump"
//   6. packet->cef = ui_cef::take_frame()
//   7. advance_render_clock(), packet->draw_now = render_now()
//   8. hand_over(packet)                    scope "hand_over"
//   9. main's mirrors of the newest retired draw (RetiredDraw: RenderStats,
//      far fades, ...): inline this frame's, threaded the previous one's
//      (render_thread.h: hand_over returns once its packet is TAKEN)
// all inside main's "publish" scope. The packet is built before the poll and
// the pump, so what a JS->Python handler writes there lands in the NEXT
// packet, exactly as it landed in the next frame() before the split.
#pragma once

#include <functional>
#include <memory>
#include <optional>

#include <renderer/frame_packet.h>
#include <renderer/frame_timer.h>

#include "frame_prepare.h"
#include "render_frame.h"

struct GLFWwindow;

namespace dauntless::host {

/// This frame's packet from the host's main-side state (publish_core.h
/// assemble_packet over host_globals.h packet_sources): serials count from
/// 1; the vectors Python rebuilds every frame are moved out of their feeds,
/// the persisting ones copied; the world is World::snapshot_for_draw; models
/// holds every model the draw touches; the settings are g_settings completed
/// by finish_settings (renderer toggles, decal overrides, stashes); main's
/// frame requests are taken.
std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared);

/// Main: hand `packet` to the render side.
///  - Threaded (a render thread runs: render_thread.h): into its mailbox;
///    returns once the thread has TAKEN it (strict one-frame pacing, spec
///    6.2), timed as "main.wait_render". Throws std::runtime_error("render
///    thread: ...") once the thread has failed.
///  - Inline (DAUNTLESS_RENDER_INLINE=1, the test path): the render side's
///    frame on this thread under the render timer (frame_timer_render):
///    render_side_draw, then the packet's retirement. Returns with it
///    retired.
/// Either way the CEF buffer's release and the retirement happen on every
/// exit, a throw from the draw included (publish_core.h run_handed_over).
void hand_over(std::unique_ptr<renderer::FramePacket> packet);

/// Main: return once every published packet has been drawn and retired, every
/// profiler request applied, and every GPU-queue job pushed before the call
/// run (spec 6.6, 6.10), so main may read or reset render-side state. Inline,
/// or with no render thread (before init, after shutdown): a no-op. Waits are
/// timed as "main.wait_render" (on main). Throws like hand_over after a
/// render-thread failure. Never needs main's CEF pump or the GIL, so a
/// JS->Python handler inside the pump may call it (set_game_root does).
/// Called first by reset_frame_state (init, shutdown), shutdown, cef_shutdown,
/// read_pixel, the render-object readbacks, and set_game_root /
/// set_project_asset_root: the first-run paths.configure() re-entry reaches
/// the native side only through those two (engine/host_loop.py), with the
/// host live, and the draw's lazy asset loads read the roots. Python calls it
/// (_h.wait_for_render) before reading a PNG or probe result it requested.
void wait_for_render();

/// Main: wait_for_render for a lifetime boundary (spec 6.10): cef_shutdown,
/// reset_frame_state, shutdown. Returns once the render side is idle, or
/// once the render thread has failed or exited; a failure is logged (with
/// `who`), never thrown: it was raised already, at the frame() or
/// wait_for_render() that met it, and the game's teardown (host_loop's run
/// loop `finally`: cef_shutdown, then shutdown) must still run all of it.
void drain_render_for_lifetime(const char* who) noexcept;

/// Main (init, after every pass exists and the GL caps are read): hand the
/// context to a new render thread. Not called inline. If the thread cannot
/// be made (std::thread throws), logs it and leaves the draw inline, the
/// context current on main.
void start_render_thread(RenderContext& ctx, GLFWwindow* window);
/// Main (shutdown, first): wait_for_render (a failure is logged, not
/// thrown), then stop the thread; the context is current on main again and
/// main holds the render role. No-op without a render thread.
void stop_render_thread();

/// Main, at process exit (the module's Python atexit): if a render thread
/// still runs (no shutdown() ran), log it and stop_render_thread(). A no-op
/// after shutdown, inline, or with no thread.
void stop_render_thread_at_exit();

/// The render side's draw of one packet (scope "render"): the GPU queue's
/// drain and the passes' pending applies ("render.uploads"), `before_draw`
/// (the render thread's test switches; may be empty), render_packet,
/// `release` (the CEF buffer goes back to main), the swap ("present"). On the
/// render thread, or inline on main, with the render timer current. All of
/// it under the CGL lock (macOS; render-thread.md "CGL lock").
void render_side_draw(RenderContext& ctx, const renderer::FramePacket& pkt,
                      const std::function<void()>& release,
                      const std::function<void()>& before_draw);

/// The CEF paint buffer `buffer` back to ui_cef (no-op without CEF, or -1).
void release_cef_buffer(int buffer);

/// Main: the render timer's readings for the profiler bindings: the render
/// thread's latest copy, or the timer itself with no thread running.
renderer::FrameTimerView render_timer_view();
/// Main: change the render timer (enable, reset, GPU switches): applied by
/// the render thread before its next frame, or at once with no thread.
void render_timer_request(const std::function<void(renderer::FrameTimer&)>& fn);

/// Packets handed to the render thread and not finished yet; 0 inline or
/// with no render thread. Recorded by reset_frame_state once its drain
/// returns (frame_state_debug "render_in_flight_at_reset").
std::uint64_t render_packets_in_flight();

/// Main: the newest finished draw's products not mirrored yet, or nothing.
std::optional<RetiredDraw> take_retired_draw();

/// Profiler scope names that only the threaded mode enters, registered here
/// so the report and the docs name the same rows (frame-profiler.md):
/// main's wait for the render side, and the render thread's wait for a
/// packet.
inline constexpr const char* kScopeMainWaitRender = "main.wait_render";
inline constexpr const char* kScopeRenderWaitPacket = "render.wait_packet";
/// The render thread's GPU-queue drain while it waits for a packet (uploads,
/// frees, a render_call from main), timed apart from the wait, at the wait's
/// depth. Not "render.uploads": that row sits under "render", and one name at
/// two depths in a frame merges into the first's row (FrameTimer::push).
inline constexpr const char* kScopeRenderIdleUploads = "render.idle_uploads";

}  // namespace dauntless::host
