// native/tests/host/frame_packet_test.cc
//
// The frame packet's assembly (publish_core.h; render-thread spec 6.3): the
// models every snapshot instance names are held by shared ownership, the
// per-frame vectors Python rebuilds every frame leave their feeds empty, and
// the ones that persist are copied. build_packet (publish.cc) hands the
// host's globals to the same assemble_packet; Python is never involved.
#include <gtest/gtest.h>

#include <memory>
#include <unordered_map>

#include <assets/model.h>

#include "publish_core.h"

namespace {

using dauntless::host::PacketSources;
using dauntless::host::PreparedFrame;
using dauntless::host::assemble_packet;

// One of each feed, standing in for the host's globals.
struct Feeds {
    scenegraph::World world;
    scenegraph::Camera camera, bridge_camera;
    renderer::DofParams dof;
    std::vector<renderer::SunDescriptor> suns;
    std::vector<glm::vec4> dust_planets;
    std::vector<renderer::NebulaVolume> nebulae;
    std::vector<renderer::NebulaWakePoint> nebula_wake;
    std::vector<renderer::GodrayFlash> nebula_godrays;
    std::vector<renderer::HullDischarge> hull_discharges;
    std::vector<renderer::LensFlareDescriptor> lens_flares;
    std::vector<renderer::Backdrop> backdrops;
    std::vector<renderer::DynamicLightDescriptor> dynamic_lights;
    std::vector<renderer::ParticleEmitterDescriptor> particle_emitters;
    std::vector<renderer::TorpedoDescriptor> torpedoes;
    std::vector<renderer::PhaserBeamDescriptor> phaser_beams;
    std::vector<renderer::PhaserBeamDescriptor> tractor_beams;
    std::vector<renderer::ShockwaveDescriptor> shockwaves;
    std::vector<renderer::WarpInFlashDescriptor> warp_in_flashes;
    std::vector<renderer::HitVfxDescriptor> hit_vfx;
    std::vector<renderer::CloakShipDescriptor> cloak_ships;
    renderer::RunningLightStore running_lights;
    std::vector<renderer::PhaserBeamDescriptor> spv_overlay_beams;
    std::vector<renderer::SubsystemPin> subsystem_pins;
    std::vector<renderer::DebugCylinder> debug_cylinders;
    std::vector<renderer::DebugBox> debug_boxes;
    std::vector<renderer::DebugSphere> debug_spheres;
    std::vector<renderer::DebugCone> debug_cones;
    std::unordered_map<scenegraph::ModelHandle, std::shared_ptr<const assets::Model>> loaded;

    PacketSources sources() {
        return PacketSources{
            .world = world,
            .model_of = [this](scenegraph::ModelHandle h)
                -> std::shared_ptr<const assets::Model> {
                auto it = loaded.find(h);
                return it == loaded.end() ? nullptr : it->second;
            },
            .camera = camera,
            .bridge_camera = bridge_camera,
            .dof = dof,
            .suns = suns,
            .dust_planets = dust_planets,
            .nebulae = nebulae,
            .nebula_wake = nebula_wake,
            .nebula_godrays = nebula_godrays,
            .hull_discharges = hull_discharges,
            .lens_flares = lens_flares,
            .backdrops = backdrops,
            .dynamic_lights = dynamic_lights,
            .particle_emitters = particle_emitters,
            .torpedoes = torpedoes,
            .phaser_beams = phaser_beams,
            .tractor_beams = tractor_beams,
            .shockwaves = shockwaves,
            .warp_in_flashes = warp_in_flashes,
            .hit_vfx = hit_vfx,
            .cloak_ships = cloak_ships,
            .running_lights = running_lights,
            .spv_overlay_beams = spv_overlay_beams,
            .subsystem_pins = subsystem_pins,
            .debug_cylinders = debug_cylinders,
            .debug_boxes = debug_boxes,
            .debug_spheres = debug_spheres,
            .debug_cones = debug_cones,
        };
    }
};

TEST(FramePacket, HoldsEveryReferencedModel) {
    Feeds f;
    auto m1 = std::make_shared<const assets::Model>();
    const auto m2 = std::make_shared<const assets::Model>();
    const auto unused = std::make_shared<const assets::Model>();
    f.loaded = {{1, m1}, {2, m2}, {3, unused}};
    f.world.create_instance(1);
    f.world.create_instance(1);                  // the same model twice
    const auto hidden = f.world.create_instance(2);
    f.world.set_visible(hidden, false);          // the hologram draws hidden hulls
    const auto gone = f.world.create_instance(3);
    f.world.destroy_instance(gone);              // a dead slot names no model
    f.world.create_instance(0);                  // no model
    f.world.create_instance(99);                 // unresolved handle

    auto pkt = assemble_packet(PreparedFrame{}, 7, f.sources());
    ASSERT_NE(pkt, nullptr);
    EXPECT_EQ(pkt->models.size(), 2u);
    ASSERT_EQ(pkt->models.count(1), 1u);
    ASSERT_EQ(pkt->models.count(2), 1u);
    EXPECT_EQ(pkt->models.at(1), m1);
    EXPECT_EQ(pkt->models.at(2), m2);

    // Shared ownership: the packet keeps a model main has dropped.
    std::weak_ptr<const assets::Model> w1 = m1;
    f.loaded.clear();
    m1.reset();
    EXPECT_FALSE(w1.expired());
    pkt.reset();
    EXPECT_TRUE(w1.expired());
}

TEST(FramePacket, VectorsMovedOut) {
    Feeds f;
    f.camera.eye = glm::vec3(1.0f, 2.0f, 3.0f);
    f.bridge_camera.eye = glm::vec3(4.0f, 5.0f, 6.0f);
    f.dof.focus_gu = 12.0f;
    f.world.resolve_render_space(glm::dvec3(100.0, 0.0, 0.0));
    const auto ship = f.world.create_instance(0);
    f.world.get(ship)->hull_damage.mutate().add(glm::vec3(0.0f), glm::vec3(0.0f, 0.0f, 1.0f),
                                                1.0f, 1.0f, scenegraph::HullDamageKind::Surface);

    f.suns.resize(2);
    f.dust_planets.resize(3);
    f.nebulae.resize(1);
    f.nebula_wake.resize(4);
    f.nebula_godrays.resize(1);
    f.hull_discharges.resize(2);
    f.lens_flares.resize(1);
    f.backdrops.resize(2);
    f.dynamic_lights.resize(3);
    f.particle_emitters.resize(2);
    f.torpedoes.resize(1);
    f.phaser_beams.resize(2);
    f.tractor_beams.resize(1);
    f.shockwaves.resize(1);
    f.warp_in_flashes.resize(1);
    f.hit_vfx.resize(2);
    f.cloak_ships.resize(1);
    f.running_lights.set(ship, {renderer::RunningLight{}}, 0.0f);
    f.spv_overlay_beams.resize(1);
    f.subsystem_pins.resize(2);
    f.debug_cylinders.resize(1);
    f.debug_boxes.resize(1);
    f.debug_spheres.resize(1);
    f.debug_cones.resize(1);

    PreparedFrame prep;
    prep.fb_w = 640;
    prep.fb_h = 480;
    prep.now = 3.5;
    prep.dt = 0.25f;
    const auto pkt = assemble_packet(prep, 42, f.sources());
    ASSERT_NE(pkt, nullptr);

    // Views.
    EXPECT_EQ(pkt->serial, 42u);
    EXPECT_EQ(pkt->fb_w, 640);
    EXPECT_EQ(pkt->fb_h, 480);
    EXPECT_DOUBLE_EQ(pkt->now, 3.5);
    EXPECT_FLOAT_EQ(pkt->dt, 0.25f);
    EXPECT_EQ(pkt->camera.eye, glm::vec3(1.0f, 2.0f, 3.0f));
    EXPECT_EQ(pkt->bridge_camera.eye, glm::vec3(4.0f, 5.0f, 6.0f));
    EXPECT_FLOAT_EQ(pkt->dof.focus_gu, 12.0f);
    EXPECT_EQ(pkt->render_origin, glm::dvec3(100.0, 0.0, 0.0));

    // The world is the draw snapshot, sharing the damage block.
    ASSERT_NE(pkt->world.get(ship), nullptr);
    EXPECT_EQ(&pkt->world.get(ship)->hull_damage.get(),
              &f.world.get(ship)->hull_damage.get());

    // Rebuilt every frame: moved, the feed left empty.
    EXPECT_EQ(pkt->suns.size(), 2u);
    EXPECT_EQ(pkt->dust_planets.size(), 3u);
    EXPECT_EQ(pkt->nebulae.size(), 1u);
    EXPECT_EQ(pkt->nebula_wake.size(), 4u);
    EXPECT_EQ(pkt->nebula_godrays.size(), 1u);
    EXPECT_EQ(pkt->hull_discharges.size(), 2u);
    EXPECT_EQ(pkt->lens_flares.size(), 1u);
    EXPECT_TRUE(f.suns.empty());
    EXPECT_TRUE(f.dust_planets.empty());
    EXPECT_TRUE(f.nebulae.empty());
    EXPECT_TRUE(f.nebula_wake.empty());
    EXPECT_TRUE(f.nebula_godrays.empty());
    EXPECT_TRUE(f.hull_discharges.empty());
    EXPECT_TRUE(f.lens_flares.empty());

    // Persisting: copied, the feed kept for the next frame.
    EXPECT_EQ(pkt->backdrops.size(), 2u);
    EXPECT_EQ(pkt->dynamic_lights.size(), 3u);
    EXPECT_EQ(pkt->particle_emitters.size(), 2u);
    EXPECT_EQ(pkt->torpedoes.size(), 1u);
    EXPECT_EQ(pkt->phaser_beams.size(), 2u);
    EXPECT_EQ(pkt->tractor_beams.size(), 1u);
    EXPECT_EQ(pkt->shockwaves.size(), 1u);
    EXPECT_EQ(pkt->warp_in_flashes.size(), 1u);
    EXPECT_EQ(pkt->hit_vfx.size(), 2u);
    EXPECT_EQ(pkt->cloak_ships.size(), 1u);
    EXPECT_EQ(pkt->running_lights.size(), 1u);
    EXPECT_EQ(pkt->spv_overlay_beams.size(), 1u);
    EXPECT_EQ(pkt->subsystem_pins.size(), 2u);
    EXPECT_EQ(pkt->debug_cylinders.size(), 1u);
    EXPECT_EQ(pkt->debug_boxes.size(), 1u);
    EXPECT_EQ(pkt->debug_spheres.size(), 1u);
    EXPECT_EQ(pkt->debug_cones.size(), 1u);
    EXPECT_EQ(f.backdrops.size(), 2u);
    EXPECT_EQ(f.dynamic_lights.size(), 3u);
    EXPECT_EQ(f.particle_emitters.size(), 2u);
    EXPECT_EQ(f.torpedoes.size(), 1u);
    EXPECT_EQ(f.phaser_beams.size(), 2u);
    EXPECT_EQ(f.tractor_beams.size(), 1u);
    EXPECT_EQ(f.shockwaves.size(), 1u);
    EXPECT_EQ(f.warp_in_flashes.size(), 1u);
    EXPECT_EQ(f.hit_vfx.size(), 2u);
    EXPECT_EQ(f.cloak_ships.size(), 1u);
    EXPECT_EQ(f.running_lights.size(), 1u);
    EXPECT_EQ(f.spv_overlay_beams.size(), 1u);
    EXPECT_EQ(f.subsystem_pins.size(), 2u);
    EXPECT_EQ(f.debug_cylinders.size(), 1u);
    EXPECT_EQ(f.debug_boxes.size(), 1u);
    EXPECT_EQ(f.debug_spheres.size(), 1u);
    EXPECT_EQ(f.debug_cones.size(), 1u);
}

}  // namespace
