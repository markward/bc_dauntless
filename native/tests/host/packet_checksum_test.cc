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


// ── Members the packet SHARES with main (Task 10 fix round 1): a write that
// skipped the copy-on-write clone must move the hash. Each test writes into
// the shared block the way a broken Cow::mutate would (in place, through the
// const the packet holds). ─────────────────────────────────────────────────

template <class T>
T& in_place(const T& shared) { return const_cast<T&>(shared); }

TEST(PacketChecksum, SeesASharedDecalBlockWrittenInPlace) {
    auto pkt = sample_packet();
    const auto h = packet_checksum(*pkt);
    in_place(pkt->world.get(first_id())->decals.get())
        .add(glm::vec3(1, 0, 0), glm::vec3(0, 0, 1), 1.0f, 1.0f,
             scenegraph::WeaponClass::Scorch, 0.0f);
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesASharedHullDamageBlockWrittenInPlace) {
    auto pkt = sample_packet();
    const auto h = packet_checksum(*pkt);
    in_place(pkt->world.get(first_id())->hull_damage.get())
        .add(glm::vec3(1, 0, 0), glm::vec3(0, 0, 1), 1.0f, 1.0f,
             scenegraph::HullDamageKind::Surface);
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesSharedSpeckAndPuffInstances) {
    auto pkt = sample_packet();
    pkt->rocks.specks.instances =
        std::make_shared<const std::vector<renderer::rockfield::RockSpeckGpu>>(2);
    pkt->rocks.puffs.instances =
        std::make_shared<const std::vector<renderer::rockfield::PuffGpu>>(2);
    auto h = packet_checksum(*pkt);
    in_place(*pkt->rocks.specks.instances)[1].radius += 1.0f;
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    in_place(*pkt->rocks.puffs.instances)[0].weight += 0.5f;
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesTheDof) {
    auto pkt = sample_packet();
    const auto h = packet_checksum(*pkt);
    pkt->dof.focus_gu += 1.0f;
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesTheShields) {
    auto pkt = sample_packet();
    pkt->shields.register_instance(first_id(), renderer::ShieldMode::Ellipsoid, 1.0f,
                                   glm::vec4(1.0f), glm::vec3(0.0f), glm::vec3(1.0f));
    const auto h = packet_checksum(*pkt);
    pkt->shields.push_hit(first_id(), glm::vec3(1, 0, 0), glm::vec4(1.0f), 1.0f, 0.0);
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesTheModelsInHandleOrder) {
    auto a = sample_packet();
    auto b = sample_packet();
    const auto m7 = std::make_shared<const assets::Model>();
    const auto m9 = std::make_shared<const assets::Model>();
    a->models.emplace(7, m7);
    a->models.emplace(9, m9);
    b->models.emplace(9, m9);   // the other insertion order: same hash
    b->models.emplace(7, m7);
    EXPECT_EQ(packet_checksum(*a), packet_checksum(*b));
    const auto h = packet_checksum(*a);
    in_place(*m9).meshes.emplace_back();      // a model main changed in place
    EXPECT_NE(packet_checksum(*a), h);
    const auto h2 = packet_checksum(*a);
    a->models[7] = std::make_shared<const assets::Model>();   // another model
    EXPECT_NE(packet_checksum(*a), h2);
}

TEST(PacketChecksum, SeesTheRockFields) {
    auto pkt = sample_packet();
    auto h = packet_checksum(*pkt);
    pkt->rocks.minors.minors.emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->rocks.minors.fragments[3].emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->rocks.far.rocks.push_back({1, 0, 1.0f});
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->rocks.near.meshes.push_back({});
    pkt->rocks.near.meshes.back().items.emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->rocks.near_small_frags.emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->rocks.far_catalogue_serial += 1;
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, SeesTheNonPodSettings) {
    auto pkt = sample_packet();
    auto h = packet_checksum(*pkt);
    pkt->settings.viewscreen_bars.name = "a name long enough to live on the heap, not inline";
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->settings.starmap_scene.discs.emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->settings.system_nebula.flashes.emplace_back();
    EXPECT_NE(packet_checksum(*pkt), h);
    h = packet_checksum(*pkt);
    pkt->settings.decal_overrides[5].mesh_masks.push_back(1);
    EXPECT_NE(packet_checksum(*pkt), h);
}

TEST(PacketChecksum, AVerifierSeesAWriteDuringTheDraw) {
    // The draw checks the packet before it draws AND after: main runs its
    // whole next tick while this packet draws, so a write in that window
    // shows only in the second hash.
    auto pkt = sample_packet();
    pkt->checksum = packet_checksum(*pkt);
    dauntless::host::PacketChecksumCheck check(*pkt, pkt->world);
    in_place(pkt->world.get(first_id())->hull_damage.get())
        .add(glm::vec3(1, 0, 0), glm::vec3(0, 0, 1), 1.0f, 1.0f,
             scenegraph::HullDamageKind::Surface);
    const auto r = check.finish();
    EXPECT_TRUE(r.before_ok);
    EXPECT_FALSE(r.after_ok);
}

TEST(PacketChecksum, AVerifierPassesAnUntouchedPacket) {
    auto pkt = sample_packet();
    pkt->checksum = packet_checksum(*pkt);
    dauntless::host::PacketChecksumCheck check(*pkt, pkt->world);
    const auto r = check.finish();
    EXPECT_TRUE(r.before_ok);
    EXPECT_TRUE(r.after_ok);
}

}  // namespace
