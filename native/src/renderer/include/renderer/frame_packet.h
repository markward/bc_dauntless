// native/src/renderer/include/renderer/frame_packet.h
//
// One frame's draw input (render-thread spec 2026-12-03 §5, §6.3). Main builds
// it (dauntless::host::build_packet, native/src/host/publish.cc) after the
// frame's CPU work; the draw of frame N reads only this while main builds
// N+1. So it holds everything it names by value or by shared ownership:
// nothing in it aliases main-side state.
//   - world: World::snapshot_for_draw(), whose hull damage and decals share
//     the live blocks copy-on-write (scenegraph/cow.h);
//   - models: a reference on every model the snapshot's instances name, so a
//     model main drops stays alive until this packet retires;
//   - the per-frame vectors: moved out of main's feeds when Python rebuilds
//     them every frame, copied when they persist across frames (publish.cc
//     lists which, and why).
//   - settings: the scene settings (scene_settings.h), copied;
//   - shields: main's shield registry, ticked to `now` when the frame draws
//     space, copied;
//   - rocks: each rock field's draw state after main's step (the near band
//     already built for the frame's one space camera);
//   - cef: the newest painted CEF bitmap, a buffer held until the draw
//     releases it (spec 6.7);
//   - requests: main's one-shot requests since the previous packet (spec
//     6.6, 6.8), each executed once by this packet's draw.
#pragma once

#include <array>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include <glm/glm.hpp>

#include <assets/asset.h>
#include <renderer/cef_frame_ref.h>
#include <renderer/cloak_pass.h>
#include <renderer/debug_volume_pass.h>
#include <renderer/dof.h>
#include <renderer/frame.h>
#include <renderer/hull_discharge_pass.h>
#include <renderer/nebula_godray_pass.h>
#include <renderer/nebula_pass.h>
#include <renderer/nebula_wake_pass.h>
#include <renderer/far_field.h>
#include <renderer/minor_field.h>
#include <renderer/rock_near.h>
#include <renderer/rock_puffs.h>
#include <renderer/rock_speck.h>
#include <renderer/running_light_store.h>
#include <renderer/scene_settings.h>
#include <renderer/shield_state.h>
#include <renderer/subsystem_pin_pass.h>
#include <scenegraph/camera.h>
#include <scenegraph/world.h>

namespace renderer {

/// The one space render a frame makes, decided on main (prepare_frame) so the
/// near band can be built there for its camera: the main view outside bridge
/// view, the viewscreen's scene feed in bridge view, or none (viewer mode,
/// bridge view with the screen off or on a comm feed).
enum class SpaceView : std::uint8_t { None, Main, Viewscreen };

/// The rock fields as the draw reads them (spec 6.3 "Rock fields").
struct RockFieldsDraw {
    minors::MinorField::DrawState minors;
    far::FarField::DrawState far;
    /// The near band, built on main for `FramePacket::space_camera` when the
    /// far tier, its pass and the minor pass exist (near_built).
    bool near_built = false;
    rockfield::NearOutput near;
    float near_lod0_pixel_radius = 0.0f;
    rockfield::SpeckBand::DrawState specks;
    float speck_in_gu = 0.0f;        // the near band's large billboard edge
    float speck_in_fade_gu = 0.0f;   // and its fade (effective dials)
    rockfield::PuffField::DrawState puffs;
    /// The near band's fragments by list slot (catalogue order).
    std::vector<minors::Fragment> near_small_frags, near_large_frags;
    /// Bumped by main on every far_set_catalogue: a new catalogue (new atlas
    /// paths) clears the impostors the draw found unloadable.
    std::uint64_t far_catalogue_serial = 0;
};

/// Main's one-shot requests since the previous packet (spec 6.3 "Requests"),
/// moved into the packet that follows them and executed once by its draw
/// (render_frame.cc). A request a JS->Python handler makes during the CEF pump
/// lands in the NEXT packet (the pump runs after build_packet), as it landed
/// in the next frame() before the split.
struct FrameRequests {
    /// request_frame_png: write the finished frame (overlay included) here.
    std::optional<std::string> png_path;
    /// nonfinite_probe_set_enabled ran: a dump the probe left pending
    /// belongs to the old configuration and is dropped.
    bool nonfinite_dump = false;
    /// set_swap_interval: applied before this packet's present.
    std::optional<int> swap_interval;
    /// request_bridge_probe_capture: recapture every bridge probe.
    bool bridge_probe_capture = false;
};

struct FramePacket {
    /// Monotonic from 1; the GPU queue's publish / retire bracket.
    std::uint64_t serial = 0;
    /// DAUNTLESS_RENDER_CHECKSUM=1 only: the checksum of this packet's draw
    /// records at build (native/src/host/packet_checksum.h), which the draw
    /// recomputes before it draws. Empty when the switch is off.
    std::optional<std::uint64_t> checksum;

    // ── Views ────────────────────────────────────────────────────────────
    int fb_w = 0, fb_h = 0;
    double now = 0.0;
    /// The render clock at hand-over (publish, after advance_render_clock):
    /// the phaser pass's scroll time, which the draw used to read live. On
    /// the render thread the live clock is main's, already moving on.
    double draw_now = 0.0;
    float dt = 0.0f;
    scenegraph::Camera camera, bridge_camera;
    glm::dvec3 render_origin{0.0};
    DofParams dof;
    /// Framebuffer / window height: pins, reticle and star map keep their
    /// apparent size on HiDPI (read from the window on main).
    float device_scale = 1.0f;
    /// The frame's one space render and its camera (aspect set) and target
    /// height; the viewscreen RTT size main's sizer chose (viewscreen on).
    SpaceView space_view = SpaceView::None;
    scenegraph::Camera space_camera;
    float space_target_h = 0.0f;
    int viewscreen_w = 0, viewscreen_h = 0;

    SceneSettings settings;
    ShieldRegistry shields;
    RockFieldsDraw rocks;

    // ── The scene ────────────────────────────────────────────────────────
    scenegraph::World world;   // draw snapshot
    /// Every model the draw touches: those `world` references (alive
    /// instances, visible or not) and the rock catalogue's fragment models
    /// (rocks.minors / near_*_frags lod0 and lod1), drawn outside `world`.
    std::unordered_map<scenegraph::ModelHandle,
                       std::shared_ptr<const assets::Model>> models;

    // ── Per-frame vectors, the element types the passes take ─────────────
    // Moved: Python rebuilds them every frame (host_loop
    // _push_environment_feeds).
    std::vector<SunDescriptor> suns;
    std::vector<glm::vec4> dust_planets;   // xyz = render pos, w = radius
    std::vector<NebulaVolume> nebulae;
    std::vector<NebulaWakePoint> nebula_wake;
    std::vector<GodrayFlash> nebula_godrays;
    std::vector<HullDischarge> hull_discharges;
    std::vector<LensFlareDescriptor> lens_flares;
    // Copied: they persist across frames.
    std::vector<Backdrop> backdrops;
    std::vector<DynamicLightDescriptor> dynamic_lights;   // resolved
    std::vector<ParticleEmitterDescriptor> particle_emitters;
    std::vector<TorpedoDescriptor> torpedoes;
    std::vector<PhaserBeamDescriptor> phaser_beams;
    std::vector<PhaserBeamDescriptor> tractor_beams;
    std::vector<ShockwaveDescriptor> shockwaves;
    std::vector<WarpInFlashDescriptor> warp_in_flashes;
    std::vector<HitVfxDescriptor> hit_vfx;
    std::vector<CloakShipDescriptor> cloak_ships;
    RunningLightStore running_lights;
    // Ship Property Viewer overlays (developer only), copied.
    std::vector<PhaserBeamDescriptor> spv_overlay_beams;
    std::vector<SubsystemPin> subsystem_pins;
    std::vector<DebugCylinder> debug_cylinders;
    std::vector<DebugBox> debug_boxes;
    std::vector<DebugSphere> debug_spheres;
    std::vector<DebugCone> debug_cones;

    /// The newest painted CEF bitmap (ui_cef::take_frame, taken after the
    /// pump); the draw uploads it and releases the buffer.
    CefFrameRef cef;
    FrameRequests requests;
};

}  // namespace renderer
