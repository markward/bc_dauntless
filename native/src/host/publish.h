// native/src/host/publish.h
//
// Publishing a frame (render-thread spec 6.3): the packet the draw of this
// frame reads, built on main after prepare_frame. Internal to native/src/host.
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
/// by finish_settings (renderer toggles, decal overrides, stashes).
std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared);

}  // namespace dauntless::host
