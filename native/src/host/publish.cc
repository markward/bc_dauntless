// native/src/host/publish.cc -- build_packet: see publish.h.
#include "publish.h"

#include "host_globals.h"
#include "publish_core.h"

namespace dauntless::host {

std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared) {
    static std::uint64_t s_serial = 0;
    auto pkt = assemble_packet(prepared, ++s_serial, globals::packet_sources());
    globals::finish_settings(pkt->settings);
    return pkt;
}

}  // namespace dauntless::host
