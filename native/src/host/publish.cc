// native/src/host/publish.cc -- build_packet: see publish.h.
#include "publish.h"

#include "host_globals.h"
#include "publish_core.h"

namespace dauntless::host {

std::unique_ptr<renderer::FramePacket> build_packet(const PreparedFrame& prepared) {
    static std::uint64_t s_serial = 0;
    return assemble_packet(prepared, ++s_serial, globals::packet_sources());
}

void return_moved_feeds(renderer::FramePacket& pkt) {
    const PacketSources src = globals::packet_sources();
    src.suns = std::move(pkt.suns);
    src.dust_planets = std::move(pkt.dust_planets);
    src.nebulae = std::move(pkt.nebulae);
    src.nebula_wake = std::move(pkt.nebula_wake);
    src.nebula_godrays = std::move(pkt.nebula_godrays);
    src.hull_discharges = std::move(pkt.hull_discharges);
    src.lens_flares = std::move(pkt.lens_flares);
}

}  // namespace dauntless::host
