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
//   7. advance_render_clock()
//   8. hand_over(packet)                    scope "hand_over"
//   9. main's mirrors of the retired draw (RenderStats, far fades, ...)
// all inside main's "publish" scope. The packet is built before the poll and
// the pump, so what a JS->Python handler writes there lands in the NEXT
// packet, exactly as it landed in the next frame() before the split.
#pragma once

#include <memory>

#include <renderer/frame_packet.h>

#include "frame_prepare.h"

namespace dauntless::host {

/// This frame's packet from the host's main-side state (publish_core.h
/// assemble_packet over host_globals.h packet_sources): serials count from
/// 1; the vectors Python rebuilds every frame are moved out of their feeds,
/// the persisting ones copied; the world is World::snapshot_for_draw; models
/// holds every model the draw touches; the settings are g_settings completed
/// by finish_settings (renderer toggles, decal overrides, stashes); main's
/// frame requests are taken.
std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared);

/// Main: hand `packet` to the render side. Inline (the only mode until the
/// render thread exists, plan Task 9) it runs the render side's frame on
/// this thread, under the render timer (frame_timer_render): the GPU queue's
/// drain and the passes' pending applies (scope "render.uploads"),
/// render_packet, the CEF buffer's release, the swap (scope "present"), and
/// the packet's retirement. The release and the retirement happen on every
/// exit, a throw from the draw included (publish_core.h run_handed_over).
/// Returns with the packet retired.
void hand_over(std::unique_ptr<renderer::FramePacket> packet);

/// Main: return once every published packet has retired and the GPU queue
/// is empty (spec 6.6, 6.10), so main may read or reset render-side state.
/// Inline every packet has retired before frame() returns: a no-op. Waits
/// are timed as "main.wait_render". Called first by reset_frame_state (init,
/// shutdown), shutdown, cef_shutdown, read_pixel, the render-object
/// readbacks, and set_game_root / set_project_asset_root: the first-run
/// paths.configure() re-entry reaches the native side only through those two
/// (engine/host_loop.py), with the host live, and the draw's lazy asset loads
/// read the roots. Python calls it (_h.wait_for_render) before reading a PNG
/// or probe result it requested.
void wait_for_render();

/// Profiler scope names that only the threaded mode enters, registered here
/// so the report and the docs name the same rows (frame-profiler.md):
/// main's wait for the render side, and the render thread's wait for a
/// packet.
inline constexpr const char* kScopeMainWaitRender = "main.wait_render";
inline constexpr const char* kScopeRenderWaitPacket = "render.wait_packet";

}  // namespace dauntless::host
