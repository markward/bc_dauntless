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
// Scene settings (Task 6) and frame requests (Task 7) join it later.
#pragma once

#include <array>
#include <cstdint>
#include <memory>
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
#include <renderer/running_light_store.h>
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

    // ── The scene ────────────────────────────────────────────────────────
    scenegraph::World world;   // draw snapshot
    /// Every model `world` references (alive instances, visible or not).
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
};

}  // namespace renderer
