// native/src/host/render_frame.h
//
// The draw of one frame (render-thread spec 6.1 and 6.3):
// render_packet reads ONLY its FramePacket and the render-owned objects in
// RenderContext. render_frame.cc includes no other host header and names no
// host global (CTest RenderFrameIsolation.*, tests/unit/
// test_render_frame_isolation.py), because it runs on the render thread while
// main builds the next packet: anything main can write is a data race there.
//
// RenderContext is built by init() (host_bindings.cc) and torn down by
// shutdown(); between them main does not touch it, except where listed:
//   - init(), shutdown() and reset_frame_state() (spec 6.10: lifetimes; the
//     render side is drained first once a thread exists);
//   - passes with a main-side half (SystemNebulaPass's profile/star/flash
//     setters and its pending upload, FarPass's request_* and the viewscreen
//     static pass's set_textures, which store requests the draw applies),
//     and the bridge pass's heavier setters (material overrides, spots, area
//     lights, glow, glow captures, probe layers and state, layer values,
//     probe capture, panel reload) that are not settings yet;
//   - readbacks of render state through bindings (spec 6.6), after
//     wait_for_render() (publish.h). The stat mirror publish makes at the end
//     of frame() reads a RetiredDraw copy the render side took (below), never
//     the context.
// MinorPass caches a VAO per model's mesh buffers, built at draw time: it is
// render-owned and reads models only through the packet.
#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <glm/glm.hpp>

#include <renderer/atmosphere_pass.h>
#include <renderer/backdrop_pass.h>
#include <renderer/bloom_pass.h>
#include <renderer/bridge_pass.h>
#include <renderer/cloak_pass.h>
#include <renderer/debug_volume_pass.h>
#include <renderer/dof_pass.h>
#include <renderer/dust_pass.h>
#include <renderer/far_field.h>
#include <renderer/far_pass.h>
#include <renderer/filmic_pass.h>
#include <renderer/frame.h>
#include <renderer/frame_packet.h>
#include <renderer/gizmo_pass.h>
#include <renderer/hdr_msaa_target.h>
#include <renderer/hdr_target.h>
#include <renderer/hit_vfx_pass.h>
#include <renderer/hologram_pass.h>
#include <renderer/hull_discharge_pass.h>
#include <renderer/hull_fill_cache.h>
#include <renderer/ldr_target.h>
#include <renderer/lens_flare_hdr_pass.h>
#include <renderer/lens_flare_pass.h>
#include <renderer/minor_field.h>
#include <renderer/minor_pass.h>
#include <renderer/motion_blur_pass.h>
#include <renderer/nebula_godray_pass.h>
#include <renderer/nebula_pass.h>
#include <renderer/nebula_volumetric_pass.h>
#include <renderer/nebula_wake_pass.h>
#include <renderer/nonfinite_probe.h>
#include <renderer/particle_pass.h>
#include <renderer/phaser_pass.h>
#include <renderer/pipeline.h>
#include <renderer/planet_detail_pass.h>
#include <renderer/resolve_pass.h>
#include <renderer/rock_near.h>
#include <renderer/running_light_pass.h>
#include <renderer/shadow_map_target.h>
#include <renderer/shield_pass.h>
#include <renderer/shockwave_pass.h>
#include <renderer/smaa_pass.h>
#include <renderer/speck.h>
#include <renderer/starmap_pass.h>
#include <renderer/subsystem_pin_pass.h>
#include <renderer/sun_pass.h>
#include <renderer/system_nebula_pass.h>
#include <renderer/target_reticle_pass.h>
#include <renderer/torpedo_pass.h>
#include <renderer/viewscreen_bars_pass.h>
#include <renderer/viewscreen_static_pass.h>
#include <renderer/warp_in_flash_pass.h>
#include <renderer/window.h>

#include "frame_dump.h"   // dump_default_framebuffer_png: a GL readback, no state
#include "packet_checksum.h"   // render_packet compares the packet's checksum

namespace dauntless::host {

/// What a draw counted or chose, for the profiler and the rock / hull /
/// planet-detail bindings Python reads. Zeroed by render_packet, summed over
/// the frame's drawn cameras. Main never reads it here: the render side
/// copies it into a RetiredDraw at the end of the packet's frame, and publish
/// (host_bindings.cc mirror_retired_draw) mirrors that copy. Inline, Python
/// after frame() reads this frame's draw, as before the split; threaded,
/// hand_over returns once the render thread has TAKEN this frame's packet,
/// so the newest copy is the previous packet's draw.
struct RenderStats {
    int minor_draw_calls = 0;
    int minor_drawn = 0;
    int far_impostors = 0;
    int far_specks = 0;
    int far_draw_calls = 0;
    renderer::HullDrawStats shadow_hull;
    int near_meshes = 0;
    int near_billboards = 0;   // solid/dithered + translucent
    int near_fading = 0;       // translucent (rock fade)
    int rock_specks_drawn = 0;
    int rock_puffs_drawn = 0;
    renderer::HullDrawStats opaque_hull;   // the opaque submit, every camera
    /// The planet surface-detail clipmap's target after this draw.
    std::optional<scenegraph::InstanceId> planet_detail_target;
};

/// The developer non-finite probe's render-side counters; publish mirrors
/// frames / hits / dumps / last_cells to main after the packet retires,
/// once the draw has applied main's latest counter reset.
struct NonfiniteProbeState {
    long long frames = 0;      // frames probed
    long long hits = 0;        // frames holding a non-finite texel
    int dumps = 0;
    bool dump_pending = false;   // set at probe time, serviced before the swap
    std::vector<std::pair<int, int>> last_cells;   // grid coords, bottom-left origin
    std::uint64_t applied_reset_serial = 0;        // SceneSettings::nfprobe_counter_reset_serial
};

struct RenderContext {
    // ── GL owners, built in init() ──────────────────────────────────────
    renderer::Window* window = nullptr;   // main owns the window (spec 6.8)
    std::unique_ptr<renderer::Pipeline> pipeline;
    std::unique_ptr<renderer::FrameSubmitter> submitter;
    std::unique_ptr<renderer::BackdropPass> backdrop_pass;
    std::unique_ptr<renderer::SunPass> sun_pass;
    std::unique_ptr<renderer::AtmospherePass> atmosphere_pass;
    std::unique_ptr<renderer::planet_detail::PlanetDetailPass> planet_detail;
    std::unique_ptr<renderer::DustPass> dust_pass;
    std::unique_ptr<renderer::MinorPass> minor_pass;
    std::unique_ptr<renderer::FarPass> far_pass;
    std::unique_ptr<renderer::NebulaPass> nebula_pass;
    std::unique_ptr<renderer::NebulaVolumetricPass> nebula_volumetric_pass;
    std::unique_ptr<renderer::SystemNebulaPass> system_nebula_pass;
    std::unique_ptr<renderer::NebulaGodrayPass> nebula_godray_pass;
    std::unique_ptr<renderer::ShieldPass> shield_pass;
    std::unique_ptr<renderer::LensFlarePass> lens_flare_pass;
    std::unique_ptr<renderer::TorpedoPass> torpedo_pass;
    std::unique_ptr<renderer::ShockwavePass> shockwave_pass;
    std::unique_ptr<renderer::WarpInFlashPass> warp_in_flash_pass;
    std::unique_ptr<renderer::HitVfxPass> hit_vfx_pass;
    std::unique_ptr<renderer::HullDischargePass> hull_discharge_pass;
    std::unique_ptr<renderer::RunningLightPass> running_light_pass;
    std::unique_ptr<renderer::NebulaWakePass> nebula_wake_pass;
    std::unique_ptr<renderer::ParticlePass> particle_pass;
    std::unique_ptr<renderer::PhaserPass> phaser_pass;
    std::unique_ptr<renderer::HologramPass> hologram_pass;
    std::unique_ptr<renderer::CloakRefractionPass> cloak_pass;
    std::unique_ptr<renderer::HullFillCache> fill_cache;
    std::unique_ptr<renderer::SubsystemPinPass> subsystem_pin_pass;
    std::unique_ptr<renderer::DebugVolumePass> debug_volume_pass;
    std::unique_ptr<renderer::GizmoPass> gizmo_pass;
    std::unique_ptr<renderer::TargetReticlePass> target_reticle_pass;
    std::unique_ptr<renderer::StarMapPass> starmap_pass;
    std::unique_ptr<renderer::BridgePass> bridge_pass;
    std::unique_ptr<renderer::ViewscreenStaticPass> viewscreen_static_pass;
    std::unique_ptr<renderer::ViewscreenBarsPass> viewscreen_bars_pass;
    std::unique_ptr<renderer::HdrTarget> hdr_target;
    std::unique_ptr<renderer::HdrMsaaTarget> msaa_target;
    std::unique_ptr<renderer::HdrTarget> viewscreen_hdr;
    std::unique_ptr<renderer::BloomPass> bloom_pass;
    std::unique_ptr<renderer::NonfiniteProbe> nonfinite_probe;
    std::unique_ptr<renderer::LensFlareHdrPass> lens_flare_hdr_pass;
    std::unique_ptr<renderer::ResolvePass> resolve_pass;
    std::unique_ptr<renderer::LdrTarget> ldr_target;
    std::unique_ptr<renderer::LdrTarget> ldr_target2;   // SMAA -> filmic intermediate
    std::unique_ptr<renderer::FilmicPass> filmic_pass;
    std::unique_ptr<renderer::SmaaPass> smaa_pass;
    std::unique_ptr<renderer::MotionBlurPass> motion_blur_pass;
    std::unique_ptr<renderer::DofPass> dof_pass;
    std::unique_ptr<renderer::HdrTarget> dof_target;
    std::unique_ptr<renderer::ShadowMapTarget> shadow_target;

    // ── Render-owned state carried from frame to frame ──────────────────
    bool sky_dirty = true;              // cubemap needs (re)baking
    bool sky_last_procedural = false;   // procedural-toggle state at the last frame
    float sky_bake_time = 0.0f;         // the baked sky's u_time (long-lens direct draw reuses it)
    std::uint64_t applied_sky_serial = 0;
    glm::mat4 prev_viewproj{1.0f};      // previous exterior frame proj*view
    glm::dvec3 prev_viewproj_origin{0.0};   // the render origin it was in
    bool have_prev_viewproj = false;    // false until the first exterior frame
    std::uint64_t applied_history_serial = 0;   // SceneSettings::history_reset_serial
    std::uint64_t speck_uploaded_version = 0;   // SpeckBand version last uploaded
    std::uint64_t puff_uploaded_version = 0;    // PuffField version last uploaded
    /// Catalogue rocks whose impostor atlas could not load: dropped from
    /// every packet's far draw state from then on (FarField::drop_impostor
    /// on the copy). Cleared with a new far pass (reset_frame_state) and by
    /// a new catalogue (the packet's far_catalogue_serial changes).
    std::unordered_set<int> far_dropped;
    std::uint64_t applied_far_catalogue_serial = 0;
    /// The far tier's per-instance fades this frame (key = index << 32 |
    /// generation), which the opaque passes read in place of the packet
    /// instance's far_fade (FrameSubmitter::set_far_fades). publish mirrors
    /// them into main's still-flagged instances while the tier is on
    /// (render_mirror.h mirror_far_fades).
    std::unordered_map<std::uint64_t, float> far_fades;
    NonfiniteProbeState nfprobe;
    RenderStats stats;

    // Per-camera scratch, reused so the vectors keep their capacity.
    renderer::far::FarField::DrawState far_state;
    renderer::far::FarOutput far_out;
    std::vector<renderer::minors::Bin> minor_target_bins;
    std::vector<renderer::SpeckGpu> minor_specks;
    std::vector<renderer::SpeckGpu> far_speck_staging;
};

/// What main mirrors of one finished draw (host_bindings.cc
/// mirror_retired_draw): a copy the render side takes at the end of the
/// packet's frame, so main never reads RenderContext while the render thread
/// draws the next packet. Inline it is taken right
/// after the draw, which is what main used to read in place.
struct RetiredDraw {
    RenderStats stats;
    long long nf_frames = 0;
    long long nf_hits = 0;
    int nf_dumps = 0;
    std::vector<std::pair<int, int>> nf_last_cells;
    std::uint64_t nf_applied_reset_serial = 0;
    std::unordered_map<std::uint64_t, float> far_fades;
};

/// The window's CGL context for renderer::GlContextLock (null off Apple, or
/// with no window): docs/reference/engine/render-thread.md, "CGL lock".
inline void* cgl_context_of(const RenderContext& ctx) {
    return ctx.window != nullptr ? ctx.window->cgl_context() : nullptr;
}

/// Render side: the copy of `ctx`'s draw products main mirrors.
inline RetiredDraw capture_retired(const RenderContext& ctx) {
    RetiredDraw r;
    r.stats = ctx.stats;
    r.nf_frames = ctx.nfprobe.frames;
    r.nf_hits = ctx.nfprobe.hits;
    r.nf_dumps = ctx.nfprobe.dumps;
    r.nf_last_cells = ctx.nfprobe.last_cells;
    r.nf_applied_reset_serial = ctx.nfprobe.applied_reset_serial;
    r.far_fades = ctx.far_fades;
    return r;
}

/// Draw `pkt` (spec 6.3) into the back buffer: reads only `pkt` and `ctx`,
/// executes the packet's requests (FrameRequests) and uploads its CEF frame.
/// It neither presents nor releases the CEF buffer: hand_over (publish.h)
/// does both after it. Never calls Python or ui_cef::pump (spec 6.1).
void render_packet(RenderContext& ctx, const renderer::FramePacket& pkt);

}  // namespace dauntless::host
