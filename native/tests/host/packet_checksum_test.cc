// native/tests/host/packet_checksum_test.cc
//
// The frame packet's checksum (packet_checksum.h; render-thread plan Task
// 10): FNV-1a 64 over the draw records a packet carries, recorded on main by
// build_packet and recomputed by render_packet before it draws. These pin
// that every record the stress test relies on moves the hash, and that the
// hash reads the world it is GIVEN (the one the draw reads), so a draw that
// read main's live world instead of the packet's snapshot would mismatch.
#include <gtest/gtest.h>

#include <vector>

#include <glm/gtc/matrix_transform.hpp>

#include "packet_checksum.h"

namespace {

using dauntless::host::packet_checksum;

// A packet with a little of everything the checksum covers.
std::unique_ptr<renderer::FramePacket> sample_packet() {
    auto pkt = std::make_unique<renderer::FramePacket>();
    pkt->serial = 3;
    pkt->fb_w = 640;
    pkt->fb_h = 480;
    pkt->now = 1.5;
    pkt->dt = 0.016f;
    const auto a = pkt->world.create_instance(7);
    const auto b = pkt->world.create_instance(9);
    pkt->world.set_world_transform(a, glm::translate(glm::mat4(1.0f), glm::vec3(1, 2, 3)));
    pkt->world.set_bone_palette(b, {glm::mat4(1.0f), glm::mat4(2.0f)});
    pkt->torpedoes.resize(2);
    pkt->phaser_beams.resize(1);
    pkt->dynamic_lights.resize(3);
    pkt->suns.resize(1);
    return pkt;
}

scenegraph::InstanceId first_id() { return scenegraph::InstanceId{0, 1}; }
scenegraph::InstanceId second_id() { return scenegraph::InstanceId{1, 1}; }

TEST(PacketChecksum, StableOverTheSamePacket) {
    const auto pkt = sample_packet();
    EXPECT_EQ(packet_checksum(*pkt), packet_checksum(*pkt));
    EXPECT_EQ(packet_checksum(*pkt), packet_checksum(*pkt, pkt->world));
}

TEST(PacketChecksum, SeesAnInstanceTransform) {
    auto pkt = sample_packet();
    const auto before = packet_checksum(*pkt);
    pkt->world.set_world_transform(first_id(),
                                   glm::translate(glm::mat4(1.0f), glm::vec3(1, 2, 3.5f)));
    EXPECT_NE(packet_checksum(*pkt), before);
}

TEST(PacketChecksum, SeesVisibility) {
    auto pkt = sample_packet();
    const auto before = packet_checksum(*pkt);
    pkt->world.set_visible(second_id(), false);
    EXPECT_NE(packet_checksum(*pkt), before);
}

TEST(PacketChecksum, SeesTheModelHandle) {
    auto pkt = sample_packet();
    const auto before = packet_checksum(*pkt);
    pkt->world.get(second_id())->model_handle = 10;
    EXPECT_NE(packet_checksum(*pkt), before);
}

TEST(PacketChecksum, SeesABonePalette) {
    auto pkt = sample_packet();
    const auto before = packet_checksum(*pkt);
    pkt->world.set_bone_palette(second_id(), {glm::mat4(1.0f), glm::mat4(3.0f)});
    EXPECT_NE(packet_checksum(*pkt), before);
}

TEST(PacketChecksum, SeesAnInstanceDestroyed) {
    auto pkt = sample_packet();
    const auto before = packet_checksum(*pkt);
    pkt->world.destroy_instance(second_id());
    EXPECT_NE(packet_checksum(*pkt), before);
}

TEST(PacketChecksum, SeesThePerFrameVectors) {
    auto pkt = sample_packet();
    auto h = packet_checksum(*pkt);
    pkt->torpedoes[1].world_pos.x += 1.0f;
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->phaser_beams.pop_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->dynamic_lights[0].radius += 1.0f;
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->suns.emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesTheSettings) {
    auto pkt = sample_packet();
    auto h = packet_checksum(*pkt);
    pkt->settings.toggles.hdr = !pkt->settings.toggles.hdr;
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->settings.decal_game_time += 1.0f;
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->settings.bridge.alert_level += 1;
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesTheViews) {
    auto pkt = sample_packet();
    auto h = packet_checksum(*pkt);
    pkt->camera.eye.x += 1.0f;
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->fb_w += 1;
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, HashesTheWorldItIsGiven) {
    // The draw passes the world it reads: a live world that moved on since
    // the packet's snapshot must not hash as the snapshot.
    const auto pkt = sample_packet();
    scenegraph::World live = pkt->world;
    EXPECT_EQ(packet_checksum(*pkt, live), packet_checksum(*pkt));
    live.set_world_transform(first_id(), glm::mat4(1.0f));
    EXPECT_NE(packet_checksum(*pkt, live), packet_checksum(*pkt));
}

}  // namespace
