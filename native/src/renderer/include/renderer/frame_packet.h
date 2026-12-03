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
//     already built for the frame's one space camera).
// Frame requests (Task 7) join it later.
#pragma once

#include <array>
#include <cstdint>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

#include <glm/glm.hpp>

#include <assets/asset.h>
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

/// The newest CEF bitmap for the render side to upload (spec 6.7). Defined
/// here so the renderer never includes ui_cef. pixels == nullptr: nothing new
/// since the last packet. Filled by Task 7.
struct CefFrameRef {
    const std::uint8_t* pixels = nullptr;
    int w = 0, h = 0, stride = 0;
    std::vector<std::array<int, 4>> dirty;
    std::uint64_t generation = 0;
    int buffer = -1;
};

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
};

struct FramePacket {
    /// Monotonic from 1; the GPU queue's publish / retire bracket.
    std::uint64_t serial = 0;

    // ── Views ────────────────────────────────────────────────────────────
    int fb_w = 0, fb_h = 0;
    double now = 0.0;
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

    CefFrameRef cef;   // Task 7
    /// request_frame_png's path, taken by this packet (Task 7 folds it into
    /// the frame requests). Empty: none.
    std::string frame_png_path;
};

}  // namespace renderer
