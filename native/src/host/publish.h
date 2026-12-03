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
/// holds every model the snapshot names.
std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared);

/// Task 5 bridge, deleted by Task 6: frame() still draws from the feeds, so
/// it hands the moved vectors straight back after build_packet.
void return_moved_feeds(renderer::FramePacket& pkt);

}  // namespace dauntless::host
