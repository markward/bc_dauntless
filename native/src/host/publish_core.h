// native/src/host/publish_core.h
//
// The frame packet's assembly (render-thread spec 6.3), apart from where its
// inputs live: build_packet (publish.cc) hands it the host's globals through
// PacketSources (host_bindings.cc packet_sources), the gtests their own
// (native/tests/host/frame_packet_test.cc). Also the hand-over's retire
// guarantee (run_handed_over, native/tests/host/publish_hand_over_test.cc).
// Header-only, so host_tests compiles it without the bindings. No GL, no
// Python.
#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include <renderer/frame_packet.h>
#include <renderer/gpu_queue.h>

#include "frame_prepare.h"

namespace dauntless::host {

/// Everything a packet is built from. References, so a source left out is a
/// compile error at the one place that wires the globals.
struct PacketSources {
    const scenegraph::World& world;
    /// A model handle's loaded asset by shared ownership, or nullptr.
    std::function<std::shared_ptr<const assets::Model>(scenegraph::ModelHandle)> model_of;
    const scenegraph::Camera& camera;
    const scenegraph::Camera& bridge_camera;
    const renderer::DofParams& dof;

    // Rebuilt by Python every frame (host_loop _push_environment_feeds, run
    // before every r.frame() of the game loop): MOVED out, left empty.
    std::vector<renderer::SunDescriptor>& suns;
    std::vector<glm::vec4>& dust_planets;
    std::vector<renderer::NebulaVolume>& nebulae;
    std::vector<renderer::NebulaWakePoint>& nebula_wake;
    std::vector<renderer::GodrayFlash>& nebula_godrays;
    std::vector<renderer::HullDischarge>& hull_discharges;
    std::vector<renderer::LensFlareDescriptor>& lens_flares;

    // Persist across frames: COPIED.
    //  - backdrops: set_backdrops runs only when the list changes;
    //  - the combat feeds (lights, particles, torpedoes, beams, shockwaves,
    //    warp-in flashes, hit VFX): pushed only on a frame that ran the sim
    //    (_push_combat_render_data); a frozen frame (pause, DevTools, the
    //    Ship Property Viewer) redraws the last lists;
    //  - cloak ships: pushed only while a session exists; read back by
    //    cloak_ships_current;
    //  - running lights: a per-instance store filled at spawn;
    //  - the viewer overlays: set while the viewer is open, cleared once on
    //    its close edge.
    const std::vector<renderer::Backdrop>& backdrops;
    const std::vector<renderer::DynamicLightDescriptor>& dynamic_lights;
    const std::vector<renderer::ParticleEmitterDescriptor>& particle_emitters;
    const std::vector<renderer::TorpedoDescriptor>& torpedoes;
    const std::vector<renderer::PhaserBeamDescriptor>& phaser_beams;
    const std::vector<renderer::PhaserBeamDescriptor>& tractor_beams;
    const std::vector<renderer::ShockwaveDescriptor>& shockwaves;
    const std::vector<renderer::WarpInFlashDescriptor>& warp_in_flashes;
    const std::vector<renderer::HitVfxDescriptor>& hit_vfx;
    const std::vector<renderer::CloakShipDescriptor>& cloak_ships;
    const renderer::RunningLightStore& running_lights;
    const std::vector<renderer::PhaserBeamDescriptor>& spv_overlay_beams;
    const std::vector<renderer::SubsystemPin>& subsystem_pins;
    const std::vector<renderer::DebugCylinder>& debug_cylinders;
    const std::vector<renderer::DebugBox>& debug_boxes;
    const std::vector<renderer::DebugSphere>& debug_spheres;
    const std::vector<renderer::DebugCone>& debug_cones;

    // The draw reads only the packet (Task 6):
    //  - the scene settings, copied (build_packet then fills the renderer-
    //    side toggles and the stash-derived fields);
    //  - main's shield registry: ticked to `now` on a frame that draws space
    //    (the shield submit did it there), then copied;
    //  - each rock field's draw state after main's step; the near band's
    //    output, built by prepare_frame for the frame's space camera, MOVED;
    //  - the near band's fragments by list slot, copied, and the far
    //    catalogue's serial;
    //  - main's frame requests, taken (left empty).
    const renderer::SceneSettings& settings;
    renderer::ShieldRegistry& shields;
    const renderer::minors::MinorField& minor_field;
    const renderer::far::FarField& far_field;
    const renderer::rockfield::NearField& near_field;
    const renderer::rockfield::SpeckBand& speck_band;
    const renderer::rockfield::PuffField& puff_field;
    renderer::rockfield::NearOutput& near_out;
    const std::vector<renderer::minors::Fragment>& near_small_frags;
    const std::vector<renderer::minors::Fragment>& near_large_frags;
    std::uint64_t far_catalogue_serial;
    renderer::FrameRequests& requests;
};

/// Build packet `serial` from `prepared` and `src`.
inline std::unique_ptr<renderer::FramePacket> assemble_packet(
        const PreparedFrame& prepared, std::uint64_t serial, const PacketSources& src) {
    auto pkt = std::make_unique<renderer::FramePacket>();
    pkt->serial = serial;
    pkt->fb_w = prepared.fb_w;
    pkt->fb_h = prepared.fb_h;
    pkt->now = prepared.now;
    pkt->dt = prepared.dt;
    pkt->camera = src.camera;
    pkt->bridge_camera = src.bridge_camera;
    pkt->render_origin = src.world.render_origin();
    pkt->dof = src.dof;
    pkt->device_scale = prepared.device_scale;
    pkt->space_view = prepared.space_view;
    pkt->space_camera = prepared.space_camera;
    pkt->space_target_h = prepared.space_target_h;
    pkt->viewscreen_w = prepared.viewscreen_w;
    pkt->viewscreen_h = prepared.viewscreen_h;
    pkt->settings = src.settings;
    if (prepared.space_view != renderer::SpaceView::None) src.shields.tick_all(prepared.now);
    pkt->shields = src.shields;

    pkt->world = src.world.snapshot_for_draw();
    // Handle 0 and an unresolved handle name no model.
    auto hold = [&](scenegraph::ModelHandle h) {
        if (h == 0 || pkt->models.count(h) != 0) return;
        if (auto m = src.model_of(h)) pkt->models.emplace(h, std::move(m));
    };
    // Every alive instance, visible or not (the hologram re-draws a hidden
    // hull).
    pkt->world.for_each_alive(
        [&](const scenegraph::Instance& inst) { hold(inst.model_handle); });

    // Rock fields. The catalogue's fragment models are drawn by handle,
    // outside the world, so the packet holds them too.
    auto& rocks = pkt->rocks;
    rocks.minors = src.minor_field.draw_state();
    rocks.far = src.far_field.draw_state();
    rocks.near_built = prepared.near_built;
    rocks.near = std::move(src.near_out);
    src.near_out = {};
    rocks.near_lod0_pixel_radius = src.minor_field.dials().lod0_pixel_radius;
    rocks.specks = src.speck_band.draw_state();
    rocks.speck_in_gu = src.near_field.effective_dials().large.billboard_gu;
    rocks.speck_in_fade_gu = src.near_field.effective_dials().fade_gu;
    rocks.puffs = src.puff_field.draw_state();
    rocks.near_small_frags = src.near_small_frags;
    rocks.near_large_frags = src.near_large_frags;
    rocks.far_catalogue_serial = src.far_catalogue_serial;
    for (const auto& [family, frags] : rocks.minors.fragments)
        for (const auto& fr : frags) { hold(fr.lod0); hold(fr.lod1); }
    for (const auto* frags : {&rocks.near_small_frags, &rocks.near_large_frags})
        for (const auto& fr : *frags) { hold(fr.lod0); hold(fr.lod1); }

    pkt->requests = std::move(src.requests);
    src.requests = {};

    auto take = [](auto& feed) {
        auto out = std::move(feed);
        feed.clear();   // a moved-from vector is valid but unspecified
        return out;
    };
    pkt->suns = take(src.suns);
    pkt->dust_planets = take(src.dust_planets);
    pkt->nebulae = take(src.nebulae);
    pkt->nebula_wake = take(src.nebula_wake);
    pkt->nebula_godrays = take(src.nebula_godrays);
    pkt->hull_discharges = take(src.hull_discharges);
    pkt->lens_flares = take(src.lens_flares);

    pkt->backdrops = src.backdrops;
    pkt->dynamic_lights = src.dynamic_lights;
    pkt->particle_emitters = src.particle_emitters;
    pkt->torpedoes = src.torpedoes;
    pkt->phaser_beams = src.phaser_beams;
    pkt->tractor_beams = src.tractor_beams;
    pkt->shockwaves = src.shockwaves;
    pkt->warp_in_flashes = src.warp_in_flashes;
    pkt->hit_vfx = src.hit_vfx;
    pkt->cloak_ships = src.cloak_ships;
    pkt->running_lights = src.running_lights;
    pkt->spv_overlay_beams = src.spv_overlay_beams;
    pkt->subsystem_pins = src.subsystem_pins;
    pkt->debug_cylinders = src.debug_cylinders;
    pkt->debug_boxes = src.debug_boxes;
    pkt->debug_spheres = src.debug_spheres;
    pkt->debug_cones = src.debug_cones;
    return pkt;
}

/// The render side's frame for `pkt` between its publish and its retirement
/// (hand_over, publish.cc). `draw(release)` does the work; it calls
/// release() once its CEF upload is done (the ruling's order: draw, release,
/// present). Once draw returns OR throws, the CEF buffer is released (if draw
/// did not) and `queue` retires pkt.serial.
template <class Draw>
void run_handed_over(const renderer::FramePacket& pkt, renderer::GpuQueue& queue,
                     const std::function<void(int)>& release_cef, Draw&& draw) {
    queue.note_published(pkt.serial);
    // Every exit path: a draw that throws must not leave the paint buffer
    // held (a later paint into it would wait forever) nor the serial
    // unretired (every later free would wait behind it).
    struct Retire {
        const renderer::FramePacket& pkt;
        renderer::GpuQueue& queue;
        const std::function<void(int)>& release_cef;
        bool released = false;
        void release() {
            if (released) return;
            released = true;
            release_cef(pkt.cef.buffer);
        }
        ~Retire() {
            release();
            queue.note_retired(pkt.serial);
        }
    } retire{pkt, queue, release_cef};
    const std::function<void()> release = [&retire] { retire.release(); };
    draw(release);
}

}  // namespace dauntless::host
