// native/src/host/host_bindings.cc
//
// pybind11 module exposing the renderer host API to Python. Built as both:
//   1. A standalone Python extension module (_dauntless_host.so) for pytest.
//   2. Statically linked into open_stbc (registered via
//      PyImport_AppendInittab before Py_InitializeEx).
//
// Full renderer + Python host bindings: init/shutdown manage the window and
// GL context lifetime; frame() runs all render passes; Python drives sim state
// through the remaining bindings.

#include "host_bindings.h"
#include "aitree.h"
#include "collision_stops.h"
#include "event_bus.h"
#include "instance_dict.h"
#include "method_getters.h"
#include "method_table.h"
#include "proximity_pass.h"
#include "set_members.h"
#include "refusals.h"
#include "native_context.h"
#include "pyhelp.h"
#include "kernel_drivers.h"
#include "render_feeds.h"
#include "launch_cache.h"
#include "part_slots.h"
#include "set_frames.h"
#include "mirror_globals.h"
#include "class_facts.h"
#include "step_drivers.h"
#include "timer_bindings.h"
#include "properties_native.h"
#include "objects_native.h"
#include "nebula_sensor.h"
#include "ship_motion_native.h"
#include "travel_native.h"
#include "articulation_native.h"
#include "subsystem_deliveries.h"
#include "death_native.h"
#include "dev_log.h"
#include "ai_teardown_native.h"
#include "cxx_errors.h"
#include "breakup_native.h"
#include "rocks_native.h"
#include "weapons_native.h"
#include "watcher_native.h"
#include "torpedoes_native.h"
#include "ammo_native.h"
#include "subsystems_native.h"
#include "promotion_native.h"
#include "shuttle_native.h"
#include "radiation_chunk.h"
#include "perception_native.h"
#include "sensor_contacts_native.h"
#include "sensor_queries.h"
#include "ships_native.h"
#include "object_ids.h"
#include "time_slice_bindings.h"
#include "tick_queues.h"
#include "ai_native_objects.h"
#include "focus_edges.h"
#include "evalfunc_verdict.h"
#include "ai_mutators.h"
#include "ai_ids.h"
#include "presentation_rng.h"
#include "game_rng.h"
#include "offmain_queue.h"
#include "store_offmain.h"
#include "collision_doors.h"
#include "combat_drain.h"
#include "row_register.h"
#include "frames_rows.h"
#include "vfx_bindings.h"
#include "hit_present.h"
#include "instance_id_type.h"
#include "native_base.h"
#include "k2_present.h"
#include "effect_drain.h"
#include "particle_records.h"
#include "death_walk.h"
#include "countdown_walks.h"
#include "damage_queues.h"
#include "mesh_queries.h"
#include "instance_ops.h"
#include "debris_chunks.h"
#include "render_roster.h"
#include "hide_mask.h"
#include "render_reconcile.h"
#include "audio_attach.h"
#include "contacts_refresh.h"
#include "geometry_type_bindings.h"
#include "damage_bindings.h"
#include "ai_memo_bindings.h"
#include "fire_script_bindings.h"
#include "proximity_query_bindings.h"
#include "set_index_bindings.h"
#include "k1_session_bindings.h"
#include "kernel_bindings.h"
#include "render_host_state.h"
#include "host_globals.h"
#include "frame_prepare.h"
#include "packet_checksum.h"
#include "publish.h"
#include "publish_core.h"
#include "render_mirror.h"
#include "camera_fx_state.h"
#include "cinematic_bindings.h"
#include "field_strength_bindings.h"
#include "preprocessor_entry_bindings.h"
#include "transform_bindings.h"
#include "torpedo_scan_bindings.h"
#include "mirror_store_bindings.h"
#include "articulation_bindings.h"
#include "motion_bindings.h"
#include "subsystem_stage_bindings.h"
#include "k0_charging_bindings.h"
#include "roster_bindings.h"
#include "collision_bindings.h"
#include "defensive_cloak_bindings.h"
#include "warp_state_bindings.h"
#include "environment_bindings.h"
#include "sensor_kernel_bindings.h"
#include "combat_geometry_bindings.h"
#include "k1_fire_control_bindings.h"
#include "k2_beam_bindings.h"
#include "render_feed_bindings.h"
#include "k3_torpedo_bindings.h"
#include "effect_queue_bindings.h"
#include "step_scan_bindings.h"
#include "k4_eligibility_bindings.h"
#include "compute_release_bindings.h"
#include "set_index.h"
#include "subsystem_match.h"
#include "rock_ghosts.h"

#include <algorithm>
#include <cstring>
#include <exception>

#include <pybind11/operators.h>
#include <pybind11/pybind11.h>
#include <structmember.h>
#include <pybind11/stl.h>
#include <audio/python_binding.h>
#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/published_poses.h"
#include "dauntless/combat/render_feed.h"
#include "dauntless/interp_buffer.h"
#include "dauntless/transform_store.h"
#include "platform/relaunch.h"

#include <glad/glad.h>
#include <GLFW/glfw3.h>
#include <renderer/window.h>
#include <renderer/render_clock.h>
#include <renderer/thread_role.h>
#include <renderer/gpu_queue.h>
#include <renderer/render_call.h>
#include <renderer/text_input.h>
#include <renderer/pipeline.h>
#include <renderer/plating_damage.h>
#include <renderer/part_severance_check.h>
#include <renderer/part_severance_jobs.h>
#include <renderer/structure_parts_cache.h>
#include <renderer/bone_palette.h>
#include <renderer/head_center.h>
#include <renderer/animation_update.h>
#include <renderer/channel_binder.h>
#include <renderer/frame.h>
#include <renderer/scuff_texture.h>
#include <renderer/frame_timer.h>
#include <renderer/lighting.h>
#include <renderer/dynamic_lights.h>
#include <renderer/backdrop_pass.h>
#include <renderer/sun_pass.h>
#include <renderer/atmosphere_pass.h>
#include <renderer/planet_detail_pass.h>
#include <renderer/dust_pass.h>
#include <renderer/minor_field.h>
#include <renderer/minor_pass.h>
#include <renderer/far_field.h>
#include <renderer/far_pass.h>
#include <renderer/rock_near.h>
#include <renderer/rock_speck.h>
#include <renderer/rock_puffs.h>
#include <renderer/nebula_pass.h>
#include <renderer/nebula_volumetric_pass.h>
#include <renderer/nebula_atmosphere.h>
#include <renderer/system_nebula_pass.h>
#include <renderer/nebula_godray_pass.h>
#include <renderer/shield_pass.h>
#include <renderer/lens_flare_pass.h>
#include <renderer/lens_flare_hdr_pass.h>
#include <renderer/torpedo_pass.h>
#include <renderer/hit_vfx_pass.h>
#include <renderer/hull_discharge_pass.h>
#include <atomic>
#include <chrono>
#include <thread>
#include <renderer/running_light_pass.h>
#include <renderer/running_light_store.h>
#include <renderer/nebula_wake_pass.h>
#include <renderer/shockwave_pass.h>
#include <renderer/warp_in_flash_pass.h>
#include <renderer/particle_pass.h>
#include <renderer/phaser_pass.h>
#include <renderer/hologram_pass.h>
#include <renderer/cloak_pass.h>
#include <renderer/breach_venting.h>  // venting descriptor builder
#include <renderer/breach_debris.h>  // debris descriptor builder
#include <renderer/hull_fill_cache.h>
#include <renderer/subsystem_pin_pass.h>
#include <renderer/debug_volume_pass.h>
#include <renderer/gizmo_pass.h>
#include <renderer/target_reticle_pass.h>
#include <renderer/starmap_pass.h>
#include <renderer/letterbox_pass.h>
#include <renderer/bridge_pass.h>
#include <renderer/bridge_quality.h>
#include <renderer/viewscreen_bars_pass.h>
#include <renderer/viewscreen_static_pass.h>
#include <renderer/hdr_target.h>
#include <renderer/hdr_msaa_target.h>
#include <renderer/gl_caps.h>
#include <renderer/bloom_pass.h>
#include <renderer/nonfinite_probe.h>
#include "frame_dump.h"
#include <renderer/resolve_pass.h>
#include <renderer/ldr_target.h>
#include <renderer/smaa_pass.h>
#include <renderer/filmic_pass.h>
#include <renderer/motion_blur_pass.h>
#include <renderer/motion_blur_shutter.h>
#include <renderer/motion_blur_skip.h>
#include <renderer/render_origin.h>
#include <renderer/dof_pass.h>
#include <renderer/aabb.h>
#include <renderer/viewscreen_rtt_size.h>
#include <renderer/shadow_light.h>
#include <renderer/shadow_map_target.h>
#include <renderer/asset_path.h>
#include <renderer/ray_trace.h>
#include <renderer/glow_region.h>
#include <renderer/glow_impulse.h>
#include <renderer/node_anim.h>
#include <renderer/bridge_node_anim_store.h>
#include <renderer/model_parts.h>
#include <scenegraph/world.h>
#include <scenegraph/camera.h>
#include <scenegraph/damage_decals.h>
#include <assets/cache.h>
#include <assets/decal_override.h>
#include <assets/hull_source.h>
#include <assets/mesh_fix.h>
#include <assets/model_compose.h>
#include <assets/smoothing_probe.h>
#include <assets/texture.h>
#include <nif/file.h>
#include <nif/scene_camera.h>
#include <platform/folder_picker.h>

#include <glm/gtc/type_ptr.hpp>
#include <glm/gtc/matrix_inverse.hpp>
#include <array>
#include <cstdio>
#include <unordered_set>
#include "bridge_highlight.h"
#include "developer_mode.h"
#include "model_identity_maps.h"

#ifdef DAUNTLESS_ENABLE_CEF
#include "ui_cef/cef_lifecycle.h"
#endif

#include <cerrno>
#include <cmath>
#include <limits>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <map>
#include <fstream>
#include <iterator>
#include <memory>
#include <optional>
#include <span>
#include <variant>
#include <stdexcept>
#include <string>
#include <tuple>
#include <unordered_map>
#include <functional>
#include <vector>

// Main's one-shot requests for the next packet (renderer::FrameRequests,
// frame_packet.h): request_frame_png, nonfinite_probe_set_enabled,
// set_swap_interval and request_bridge_probe_capture write it; build_packet
// takes it (render-thread spec 6.3 "Requests").
static renderer::FrameRequests g_frame_requests;
// Bumped by far_set_catalogue; the packet carries it so the draw clears the
// impostors it found unloadable when a new catalogue arrives.
static std::uint64_t g_far_catalogue_serial = 0;
// Main's record of the swap interval: the window's at init(), then whatever
// set_swap_interval last asked for (the draw applies it from the packet).
// swap_interval() and the profiler report read this, never the window.
static int g_swap_interval = -1;
// Test-only:
// DAUNTLESS_RENDER_TEST_RESIZE_AT=<n>, read at init(), has publish grow the
// window before the n-th frame's poll, standing in for an OS resize that
// poll_events delivers while the render thread draws. 0 = off.
static int g_test_resize_at = 0;
static int g_publish_count = 0;
// Test-only: DAUNTLESS_RENDER_TEST_WINDOW_OPS=<p>, read at init(), has
// publish run the next op of a fixed cycle (grow, shrink, move, fullscreen
// on, off, iconify, restore) every p publishes, before poll_events. 0 = off.
// Headless skips fullscreen and iconify/restore. The period counter resets
// each time it fires and the op index wraps at 7, so neither overflows.
static int g_test_window_ops = 0;
static int g_window_ops_tick = 0;
static int g_window_ops_next = 0;
static int g_window_ops_number = 0;        // op log counter, wraps
static int g_window_ops_restore_wait = 0;  // publishes the restore op has waited
static int g_window_ops_move_dir = 1;      // move alternates +/-
static bool g_window_ops_start_fs = false; // fullscreen state at cycle start
// Test-only: the most packets still
// in flight on the render thread that any reset_frame_state() since init()
// found when it began clearing state, after its drain. Must be 0;
// frame_state_debug reports it. The most, not the last: shutdown resets
// once the thread has stopped, which would hide an earlier reset's.
static std::uint64_t g_render_in_flight_at_reset = 0;
// Mirrors of the last retired draw that only this file reads (publish's
// mirror_retired_draw): the opaque hull load and the planet surface-detail
// target.
static renderer::HullDrawStats g_opaque_hull_stats;
static std::optional<scenegraph::InstanceId> g_planet_detail_target;

namespace py = pybind11;

// The globals frame_prepare.cc shares (host_globals.h), seen unqualified here.
using namespace dauntless::host::globals;

// Toggle for the HDR resolve pass. Defined in frame.cc (librenderer).
// Forward-declared here (before the anonymous namespace) so frame() inside
// the anonymous namespace can call dauntless_hdr::enabled().
namespace dauntless_hdr {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
namespace dauntless_hdr_lens_flare {
    bool enabled();                   // defined in frame.cc
    void set_enabled(bool v);         // defined in frame.cc
    float strength_scale();           // defined in frame.cc
    void set_strength_scale(float v); // defined in frame.cc
}
// (star_scale / set_star_scale: camera_fx_state.h.)
namespace dauntless_procedural_sky {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
// Developer diagnostic: opaque.frag reports the non-finite shading term as a
// code in alpha. Driven from nonfinite_probe_set_enabled (see below).
namespace dauntless_nan_debug {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
// Toggle for sun shadow maps. Defined in frame.cc. Forward-declared here so
// frame() can gate the shadow depth pre-pass on dauntless_shadows::enabled().
namespace dauntless_shadows {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
namespace dauntless_filmic {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
    float ambient_scale();     // defined in frame.cc (0.8 when on, 1.0 when off)
}
// (dauntless_motion_blur's enabled / set_enabled: camera_fx_state.h.)
// Depth-of-field state. `enabled` is the Camera Realism master; `params`
// arrives whole from Python each frame. Deliberately no tuned defaults here
// -- engine/cameras/dof.py is the single home for every look-affecting
// number, so that tuning needs no rebuild.
namespace dauntless_dof {
namespace {
// Off by default: Camera Realism's default level (Medium) leaves DOF off;
// only High turns it on.
bool                 g_enabled = false;
renderer::DofParams  g_params;
// Near-field bleed: separate from params, which Python replaces whole each
// frame. Default on (Camera Realism High's review decides); the cinematic
// director sets it. Mirrored into g_params.near_bleed, so the packet's DOF
// copy (packet_sources) carries it to the draw.
bool                 g_near_bleed = true;
}
// External (camera_fx_state.h): the cinematic adapter overrides them.
bool enabled() { return g_enabled; }
void set_enabled(bool e) { g_enabled = e; }
const renderer::DofParams& params() { return g_params; }
void set_params(const renderer::DofParams& p) {
    g_params = p;
    g_params.near_bleed = g_near_bleed;
}
bool near_bleed() { return g_near_bleed; }
void set_near_bleed(bool v) {
    g_near_bleed = v;
    g_params.near_bleed = v;
}
}  // namespace dauntless_dof
namespace dauntless_warp_vfx {
    float streak_intensity(); float flash_intensity();
    glm::vec3 travel_dir();
    void set_streak(float); void set_flash(float); void set_travel(glm::vec3);
}
namespace dauntless_dash_vfx {
    float intensity();          // defined in frame.cc
    void set_intensity(float v); // defined in frame.cc
}
namespace dauntless_volumetric_nebulae {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
namespace dauntless_nebula_lightning {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
// Opaque-pass Fresnel rim gate + scale. Defined in frame.cc. The minor-rock
// pass draws outside FrameSubmitter, so it computes u_rim_strength here.
namespace dauntless_rim {
    bool enabled();            // defined in frame.cc
    float strength_scale();    // defined in frame.cc (kStrengthScale)
}
namespace dauntless_ambient_gradient {
    float strength();          // defined in frame.cc
    void  set_strength(float);  // defined in frame.cc
    void  set_enabled(bool);    // defined in frame.cc
}

// (Outside the anonymous namespace since Task 3 slice 3.12: the render feed
// bindings read it, render_host_state.h.)
scenegraph::World g_world;
namespace {
// The structure-severance checks running off the main thread
// (hull_split_parts; part_severance_jobs.h). Keyed by g_world's ids: cleared
// (without waiting) wherever g_world is reset, and an instance's job is
// forgotten when it is destroyed.
renderer::SeveranceJobs g_severance_jobs;

// What to add to a point computed from `inst.world` (RENDER space) to put it
// back in VIEW space: the origin that world was last resolved against, for a
// Space-pass instance; zero for Bridge/Comm, which never move with it. The
// bindings that hand inst->world-derived points to Python (node worlds,
// surface points, bounds, head centre) return VIEW space through this.
glm::dvec3 view_offset_of(const scenegraph::Instance& inst) {
    return inst.pass == scenegraph::Pass::Space ? g_world.render_origin()
                                                : glm::dvec3(0.0);
}

renderer::Lighting& g_lighting = g_settings.lighting;
// Separate lighting state for the bridge pass. Populated by the Python
// host loop via set_bridge_lighting() each tick, mirroring the space
// pass's set_lighting() flow. Decoupled because the bridge interior's
// ambient is authored on its own SetClass and is typically much
// brighter than the space scene's.
renderer::Lighting& g_bridge_lighting = g_settings.bridge_lighting;
// Ambient multiplier for the bridge INTERIOR only: the alert-level scale
// (engine/bridge_lighting.py -- green x1.5, yellow/red x1.0). Applied
// where the main bridge pass renders, never to the comm-set RTT feed — the
// viewscreen shows another ship's room, whose lighting must not follow our
// alert level.
float& g_bridge_ambient_scale = g_settings.bridge.alert_ambient_scale;
// The colour twin of g_bridge_ambient_scale (white = none): the bridge's own
// ambient colour for the shown status. Same lifetime and reset.
glm::vec3& g_bridge_ambient_tint = g_settings.bridge.alert_ambient_tint;
// Player alert level (0 green, 1 yellow, 2 red) choosing the bridge's
// emissive sibling-map variant (BridgePass::set_alert_level). Per-frame
// state like g_bridge_ambient_scale: pushed every frame by host_loop, reset
// to green by reset_frame_state() (init and shutdown).
int& g_bridge_alert_level = g_settings.bridge.alert_level;
// Bridge AO quality preset (Low/Medium/High), set via set_bridge_quality().
// Applied to g_bridge_pass's AO settings both where it is constructed and on
// every set_bridge_quality() call, so a quality change takes effect even
// mid-mission without waiting for the next init().
renderer::BridgeQuality& g_bridge_quality = g_settings.bridge.quality;
// Bridge AO kernel look, from the developer dials (engine/bridge_ao_dials.py)
// via set_bridge_ao_tuning(). Applied where g_bridge_pass is constructed and
// on every call. Session-wide like the dials themselves: init() keeps it.
renderer::BridgeAoTuning& g_bridge_ao_tuning = g_settings.bridge.ao_tuning;
// Developer Options -> Lighting tab "Bridge Debug View" (see
// renderer::BridgeDebugView). set_bridge_debug_view is a no-op without
// --developer, so this stays 0 (Off) in production regardless of what
// Python sends.
int& g_bridge_debug_view = g_settings.bridge.debug_view;
// Developer-only bridge editor selection tint (set_bridge_highlight). Held
// here, not only on the pass, so it survives the pass being (re)created and
// is readable headless (bridge_highlight()). model 0 = none.
dauntless::BridgeHighlight g_bridge_highlight;
// Bridge reflection probes (set_bridge_probe_*; production, NOT developer-
// gated). Held here as well as on the pass, so values set before init() --
// or across a pass re-creation -- are applied when the pass is constructed
// (the g_bridge_highlight pattern). `capture_pending` is a request made while
// no pass existed; init() hands it on and clears it. reset_frame_state() does
// NOT touch this stash -- it runs at the start of init(), and clearing here
// would drop exactly the values init() exists to apply.
struct BridgeProbeSettings {
    glm::vec3 origin{0.0f};
    std::array<float, renderer::kBridgeStates> scales{1.0f, 1.0f, 1.0f, 1.0f, 1.0f};
    std::array<glm::vec3, renderer::kBridgeStates> tints{
        glm::vec3{1.0f}, glm::vec3{1.0f}, glm::vec3{1.0f}, glm::vec3{1.0f},
        glm::vec3{1.0f}};
    bool capture_pending = false;
};
BridgeProbeSettings g_bridge_probe;
// The stashed probe tints as a tuple of (r, g, b) tuples (test snapshots).
py::tuple bridge_probe_tints_tuple() {
    py::tuple out(renderer::kBridgeStates);
    for (int i = 0; i < renderer::kBridgeStates; ++i) {
        const glm::vec3 t = g_bridge_probe.tints[static_cast<std::size_t>(i)];
        out[static_cast<std::size_t>(i)] = py::make_tuple(t.x, t.y, t.z);
    }
    return out;
}
std::vector<renderer::Backdrop> g_backdrops;
bool& g_sky_dirty = g_render_ctx.sky_dirty;   // cubemap needs (re)baking (render-owned)
bool& g_sky_last_procedural = g_render_ctx.sky_last_procedural;
std::unique_ptr<renderer::BackdropPass>& g_backdrop_pass = g_render_ctx.backdrop_pass;
std::vector<renderer::SunDescriptor> g_suns;
std::vector<glm::vec4> g_dust_planets;   // xyz = world pos, w = radius
float& g_dust_profile = g_settings.dust_profile;   // radial-profile `dust` column at the camera, 0-1
std::unique_ptr<renderer::SunPass>& g_sun_pass = g_render_ctx.sun_pass;
// Planet atmosphere shells (docs/superpowers/specs/2026-10-07-planet-atmosphere-design.md §5).
std::unique_ptr<renderer::AtmospherePass>& g_atmosphere_pass = g_render_ctx.atmosphere_pass;
// Planet surface detail (spec 2026-10-08 §5.5): one target planet's clipmap,
// baked once per frame from g_camera; sampled by every space render.
std::unique_ptr<renderer::planet_detail::PlanetDetailPass>& g_planet_detail = g_render_ctx.planet_detail;
std::unique_ptr<renderer::DustPass>& g_dust_pass = g_render_ctx.dust_pass;
// Minor rocks (docs/superpowers/specs/2026-10-01-minor-rocks-design.md). The
// field is pure CPU state stepped in prepare_frame()'s xform_sync block; the pass owns
// GL (VAOs, instance buffer) and lives with the context like the other passes.
std::unique_ptr<renderer::MinorPass>& g_minor_pass = g_render_ctx.minor_pass;
// Reused per-target bins: each drawn target re-bins the field against its own
// camera and height (MinorField::build_bins), never the step's g_camera bins.
std::vector<renderer::minors::Bin>& g_minor_target_bins = g_render_ctx.minor_target_bins;
// Far tier (docs/superpowers/specs/2026-10-01-far-tier-design.md). The field
// is pure CPU state, built per DRAWN camera in render_space_geometry (main
// view or viewscreen RTT); the pass owns GL (atlases, VAOs) like g_minor_pass.
std::unique_ptr<renderer::FarPass>& g_far_pass = g_render_ctx.far_pass;
// Atlas paths by catalogue index (far_set_catalogue). Like the FarField's
// catalogue they outlive a session -- not mission content -- and init() hands
// them to each new FarPass, so a catalogue pushed with the host down draws.
std::vector<std::pair<std::string, std::string>> g_far_atlas_paths;
// Rock-field puffs: soft lit billboards placed by the field density,
// drawn in the MSAA pass after every opaque writer.
bool& g_rock_puffs_enabled = g_settings.rock_puffs_enabled;
renderer::rockfield::PuffField g_puff_field;
// Rock-field speck band (2026-10-04): the near
// band's large rocks past their billboard edge as GPU-faded specks.
// The SpeckBand::version() last uploaded: a swap or a clear() moves the
// band's version, so a cleared band uploads (and draws) nothing at once.
std::uint64_t& g_speck_uploaded_version = g_render_ctx.speck_uploaded_version;
// The last camera's build; reused across cameras so the vectors keep their
// capacity. Its specks and g_minor_specks draw in ONE render_specks call.
renderer::far::FarOutput& g_far_out = g_render_ctx.far_out;
std::vector<renderer::SpeckGpu>& g_minor_specks = g_render_ctx.minor_specks;
std::vector<renderer::SpeckGpu>& g_far_speck_staging = g_render_ctx.far_speck_staging;
// Instance keys currently flagged (far_set_rocks): an instance unflagged, or
// every one when the tier is disabled/cleared, gets far_fade written back to 0
// so a stale fade can never hide its mesh.
std::vector<std::uint64_t> g_far_flagged_keys;
// The last frame's shadow-caster load (frame profiler `hulls:` line); the
// opaque half lives on g_submitter (opaque_stats), reset beside this.
// Rock fields near band (docs/superpowers/specs/2026-10-02-rock-fields-design.md).
// Pure CPU state streamed + stepped in prepare_frame()'s xform_sync block around the
// player (or the main camera), built per DRAWN camera in render_space_geometry
// and drawn through g_minor_pass (meshes) and g_far_pass (billboards). Gated
// on g_far_enabled with the rest of the far tier.
renderer::rockfield::NearOutput& g_near_out = g_near_out_main;
// What NearField was last handed (far_set_catalogue), and each list slot's
// fragment (lod0/lod1 handles + bound) for the near FragmentLookup. Model
// handles die with the session, so reset_frame_state empties all three.
renderer::rockfield::NearCatalogue g_near_catalogue;
std::vector<renderer::minors::Fragment> g_near_small_frags;
std::vector<renderer::minors::Fragment> g_near_large_frags;
std::vector<renderer::NebulaVolume> g_nebulae;
std::vector<renderer::NebulaWakePoint> g_nebula_wake;   // world pos, faded strength, pod size
std::unique_ptr<renderer::NebulaPass>& g_nebula_pass = g_render_ctx.nebula_pass;
std::unique_ptr<renderer::NebulaVolumetricPass>& g_nebula_volumetric_pass = g_render_ctx.nebula_volumetric_pass;
// System-scale nebula (star-centred atmosphere). On in production: frame()
// runs it whenever Volumetric Nebulae is on and a profile is pushed.
std::unique_ptr<renderer::SystemNebulaPass>& g_system_nebula_pass = g_render_ctx.system_nebula_pass;
std::vector<renderer::GodrayFlash> g_nebula_godrays;
std::unique_ptr<renderer::NebulaGodrayPass>& g_nebula_godray_pass = g_render_ctx.nebula_godray_pass;
std::unique_ptr<renderer::ShieldPass>& g_shield_pass = g_render_ctx.shield_pass;
std::vector<renderer::LensFlareDescriptor> g_lens_flares;
std::unique_ptr<renderer::LensFlarePass>& g_lens_flare_pass = g_render_ctx.lens_flare_pass;
}  // namespace
// (Outside the anonymous namespace since Task 3 slice 3.1: the kernel
// bindings write these feeds, render_host_state.h.)
std::vector<renderer::TorpedoDescriptor>   g_torpedoes;
namespace {
std::unique_ptr<renderer::TorpedoPass>& g_torpedo_pass = g_render_ctx.torpedo_pass;
}  // namespace
// (Outside the anonymous namespace since Task 3 slice 3.1: the kernel
// bindings write these feeds, render_host_state.h.)
// Full-replace per-frame dynamic-light list (Task 10). Empty in production
// until Task 11 wires a real emitter (torpedo glow); consumed only by the
// Space-pass opaque submit below.
std::vector<renderer::DynamicLightDescriptor> g_dynamic_lights;
// The torpedo lights the last combat_torpedo_feed built (native torpedo feed,
// phase 6 follow-up 1b), held for the set_dynamic_lights_budgeted call that
// follows it in the same frame; `ready` is consumed by that call, so a light
// list is never blended twice or from a feed that threw.
std::vector<renderer::DynamicLightDescriptor> g_torpedo_lights_pending;
// The explosion lights the same combat_torpedo_feed built from the native
// explosion-light table (vfx_bindings.h; Stage 9+10 Task D2), blended with
// the torpedo lights by set_dynamic_lights_budgeted under the same `ready`.
std::vector<renderer::DynamicLightDescriptor> g_explosion_lights_pending;
bool g_torpedo_lights_ready = false;
namespace {
std::vector<renderer::ShockwaveDescriptor> g_shockwaves;
std::unique_ptr<renderer::ShockwavePass>& g_shockwave_pass = g_render_ctx.shockwave_pass;
// Warp-in flashes (warp-in spec 6.3): full-replace per-frame list and the
// "warp in" dial look, both pushed by host_loop every frame.
std::vector<renderer::WarpInFlashDescriptor> g_warp_in_flashes;
renderer::WarpInFlashParams&                 g_warp_in_flash_params = g_settings.warp_in_flash_params;
std::unique_ptr<renderer::WarpInFlashPass>& g_warp_in_flash_pass = g_render_ctx.warp_in_flash_pass;
std::vector<renderer::HitVfxDescriptor>    g_hit_vfx;
std::unique_ptr<renderer::HitVfxPass>& g_hit_vfx_pass = g_render_ctx.hit_vfx_pass;
std::vector<renderer::HullDischarge>       g_hull_discharges;
std::unique_ptr<renderer::HullDischargePass>& g_hull_discharge_pass = g_render_ctx.hull_discharge_pass;

// Ship running lights (running-lights spec §4.4). The store is per-instance
// and Python-fed at spawn; levels arrive every frame.
renderer::RunningLightStore                  g_running_lights;
renderer::RunningLightDials&                 g_running_light_dials = g_settings.running_light_dials;
bool&                                        g_running_lights_enabled = g_settings.running_lights_enabled;
std::unique_ptr<renderer::RunningLightPass>& g_running_light_pass = g_render_ctx.running_light_pass;
std::unique_ptr<renderer::NebulaWakePass>& g_nebula_wake_pass = g_render_ctx.nebula_wake_pass;
std::vector<renderer::ParticleEmitterDescriptor> g_particle_emitters;
std::unique_ptr<renderer::ParticlePass>& g_particle_pass = g_render_ctx.particle_pass;
}  // namespace
// (Outside the anonymous namespace since Task 3 slice 3.1: the kernel
// bindings write these feeds, render_host_state.h.)
std::vector<renderer::PhaserBeamDescriptor> g_phaser_beams;
// Tractor beams reuse the weapon-agnostic PhaserBeamDescriptor + PhaserPass —
// only the data list is separate (honest naming; rendered by g_phaser_pass).
std::vector<renderer::PhaserBeamDescriptor> g_tractor_beams;
namespace {
std::vector<renderer::PhaserBeamDescriptor> g_spv_overlay_beams;
std::unique_ptr<renderer::PhaserPass>& g_phaser_pass = g_render_ctx.phaser_pass;
renderer::HologramShip&                      g_hologram_ship = g_settings.hologram_ship;
std::unique_ptr<renderer::HologramPass>& g_hologram_pass = g_render_ctx.hologram_pass;
// Cloaking ships drawn as refractive shells this frame (set each frame from
// Python via set_cloak_ships). The pass bends + chromatically disperses the
// scene behind each hull; empty list → zero GL work.
std::vector<renderer::CloakShipDescriptor>   g_cloak_ships;
std::unique_ptr<renderer::CloakRefractionPass>& g_cloak_pass = g_render_ctx.cloak_pass;
// Shared static hull fill cache: each hull's ORIGINAL fill volume (its
// _vox.nif) as a GL_R8 3D texture, built once per hull source path. Read by
// the hull interior pass (the left-the-ship test behind a plating cut). Owns
// GL textures; lives/dies with the GL context.
std::unique_ptr<renderer::HullFillCache>& g_fill_cache = g_render_ctx.fill_cache;
std::vector<renderer::SubsystemPin>          g_subsystem_pins;
std::unique_ptr<renderer::SubsystemPinPass>& g_subsystem_pin_pass = g_render_ctx.subsystem_pin_pass;
// Developer debug overlay (Ship Property Viewer "Glow Regions" toggle):
// world-space wireframe cylinders set each frame from Python. Empty list →
// zero GL work; only rendered in viewer_mode.
std::vector<renderer::DebugCylinder>         g_debug_cylinders;
std::vector<renderer::DebugBox>              g_debug_boxes;
std::vector<renderer::DebugSphere>           g_debug_spheres;
std::vector<renderer::DebugCone>             g_debug_cones;
std::unique_ptr<renderer::DebugVolumePass>& g_debug_volume_pass = g_render_ctx.debug_volume_pass;
// Ship Property Viewer transform gizmo: three coloured arrows set each frame
// from Python. length == 0 -> hidden (production frames never touch it, so
// the render path stays byte-identical when unset).
renderer::GizmoPass::Gizmo&                  g_transform_gizmo = g_settings.transform_gizmo;
std::unique_ptr<renderer::GizmoPass>& g_gizmo_pass = g_render_ctx.gizmo_pass;
renderer::TargetReticle&                     g_target_reticle = g_settings.target_reticle;
std::unique_ptr<renderer::TargetReticlePass>& g_target_reticle_pass = g_render_ctx.target_reticle_pass;
// Helm -> Set Course star map. Drawn into a scissored sub-rect of FBO 0 after
// the post chain resolves and before ui_cef::composite(), so the map is not
// tonemapped and the CEF modal chrome lands on top of it. It has its OWN
// camera (an orbit rig anchored on the player's system, driven from
// engine/ui/star_map.py) -- g_camera is the gameplay camera and is still
// rendering the live scene around the modal.
renderer::StarMapScene&                      g_starmap_scene = g_settings.starmap_scene;
scenegraph::Camera&                          g_starmap_camera = g_settings.starmap_camera;
std::unique_ptr<renderer::StarMapPass>& g_starmap_pass = g_render_ctx.starmap_pass;
glm::vec3& g_hologram_bg = g_settings.hologram_bg;
// Ship Property Viewer render mode: when true, the inspected ship is drawn with
// its real hull textures (full opaque lighting) instead of the Fresnel
// hologram. Default false = hologram. Only consulted while g_hologram_ship is
// active (i.e. the viewer is open).
bool&     g_spv_hull_mode = g_settings.spv_hull_mode;
std::unique_ptr<renderer::HdrTarget>& g_hdr_target = g_render_ctx.hdr_target;
// Multisample target for the opaque space pass. Constructed unconditionally
// but allocates NO GL objects until resize() is called with samples >= 2,
// which only happens when the player has actually selected an MSAA mode.
std::unique_ptr<renderer::HdrMsaaTarget>& g_msaa_target = g_render_ctx.msaa_target;
std::unique_ptr<renderer::HdrTarget>& g_viewscreen_hdr = g_render_ctx.viewscreen_hdr;
std::unique_ptr<renderer::BloomPass>& g_bloom_pass = g_render_ctx.bloom_pass;
// Developer-only NaN/Inf detector for the HDR target. Off by default even under
// --developer: it inspects every texel and does a synchronous readback.
std::unique_ptr<renderer::NonfiniteProbe>& g_nonfinite_probe = g_render_ctx.nonfinite_probe;
bool&       g_nfprobe_enabled   = g_settings.nfprobe_enabled;
std::string& g_nfprobe_dump_dir = g_settings.nfprobe_dump_dir;   // absolute; empty = no PNG dumps
int&        g_nfprobe_max_dumps = g_settings.nfprobe_max_dumps;   // cap so a steady source can't fill the disk
int         g_nfprobe_dumps     = 0;
long long   g_nfprobe_frames    = 0;         // frames probed
long long   g_nfprobe_hits      = 0;         // frames holding a non-finite texel
std::vector<std::pair<int, int>> g_nfprobe_last_cells;  // grid coords, bottom-left origin
std::unique_ptr<renderer::LensFlareHdrPass>& g_lens_flare_hdr_pass = g_render_ctx.lens_flare_hdr_pass;  // image-based screen-space flare
std::unique_ptr<renderer::ResolvePass>& g_resolve_pass = g_render_ctx.resolve_pass;
std::unique_ptr<renderer::LdrTarget>& g_ldr_target = g_render_ctx.ldr_target;
std::unique_ptr<renderer::LdrTarget>& g_ldr_target2 = g_render_ctx.ldr_target2;   // SMAA→filmic intermediate
std::unique_ptr<renderer::FilmicPass>& g_filmic_pass = g_render_ctx.filmic_pass;
std::unique_ptr<renderer::SmaaPass>& g_smaa_pass = g_render_ctx.smaa_pass;
std::unique_ptr<renderer::MotionBlurPass>& g_motion_blur_pass = g_render_ctx.motion_blur_pass;
std::unique_ptr<renderer::DofPass>& g_dof_pass = g_render_ctx.dof_pass;
std::unique_ptr<renderer::HdrTarget>& g_dof_target = g_render_ctx.dof_target;
glm::mat4& g_prev_viewproj = g_render_ctx.prev_viewproj;   // previous exterior frame proj*view
glm::dvec3& g_prev_viewproj_origin = g_render_ctx.prev_viewproj_origin;
bool&     g_have_prev_viewproj = g_render_ctx.have_prev_viewproj;   // false until first exterior frame
// Sun shadow map: depth-only caster FBO rendered once per frame from the sun's
// POV (see frame()), shared by the main view and the viewscreen RTT. Owned here
// so its GL handles are released in shutdown() while the context is current.
std::unique_ptr<renderer::ShadowMapTarget>& g_shadow_target = g_render_ctx.shadow_target;
bool& g_smaa_enabled = g_settings.smaa_enabled;   // post-process SMAA 1x; default on. Set by smaa_set_enabled.
// Requested MSAA sample count for the opaque space pass. 0 == off, which is
// the stock path: no multisample target is allocated and no blit occurs.
// Set by msaa_set_samples; clamped against GL_MAX_SAMPLES at apply time.
int& g_msaa_samples = g_settings.msaa_samples;
// GL_MAX_SAMPLES, read once by init() with the context current
// (query_gl_caps) so msaa_max_samples answers main without a GL call
// (render-thread spec §4). 0 with no host.
int g_gl_max_samples = 0;

// Bridge pass state. Camera is set from Python via set_bridge_camera each
// tick when bridge mode is active. The pass renders after the dust pass;
// see frame().
scenegraph::Camera g_bridge_camera;

// The viewscreen render-to-texture feed (16:9) is sized each frame to the
// viewscreen mesh's on-screen pixel height (renderer/viewscreen_rtt_size.h),
// so it sharpens with the window instead of staying 640x360. The model box is
// cached for the one viewscreen handle; cleared in reset_frame_state because
// handles are reissued.
renderer::viewscreen_rtt::Sizer g_viewscreen_rtt_sizer;
std::optional<std::pair<unsigned long long, renderer::Aabb>> g_viewscreen_aabb;

// Active scene source: when set (and no comm source is active), frame() renders
// the main exterior scene from this camera into the viewscreen RTT instead of
// the fixed forward g_camera feed. Drives ViewscreenZoomTarget (host_loop
// _viewscreen_scene_feed). active == false → byte-identical forward feed.
using SceneSource = renderer::ViewscreenScene;
SceneSource& g_scene_source = g_settings.scene_source;

// The viewscreen feed's target (set_viewscreen_target_instance, pushed every
// frame by host_loop): on the viewscreen render only this hull gets decks and
// rooms behind its holes (renderer/hull_interior_policy.h). nullopt = none.
std::optional<scenegraph::InstanceId>& g_viewscreen_target = g_settings.viewscreen_target;

// Rooms near distance (InteriorPolicy::near_gu) for the main view: the
// policy is rebuilt per render from this. Only Developer Options -> "Hull
// damage" writes it (set_interior_near_gu); production keeps the default.
float& g_interior_near_gu = g_settings.interior_near_gu;

// Viewscreen static/"snow" overlay: composited over the viewscreen RTT after
// the feed (comm or forward) is rendered. on/intensity are pushed per frame by
// host_loop (intensity = SDK fMin/fMax flicker); textures come from the
// "View Screen Static" icon group paths resolved in Python.
renderer::ViewscreenStatic& g_viewscreen_static = g_settings.viewscreen_static;
std::unique_ptr<renderer::ViewscreenStaticPass>& g_viewscreen_static_pass = g_render_ctx.viewscreen_static_pass;

// Target name / range bands drawn INTO the viewscreen RTT on the scene (target)
// feed only. Pushed per frame by host_loop; font loaded once at init.
renderer::ViewscreenBars& g_viewscreen_bars = g_settings.viewscreen_bars;
std::unique_ptr<renderer::ViewscreenBarsPass>& g_viewscreen_bars_pass = g_render_ctx.viewscreen_bars_pass;

struct LoadedModel {
    std::filesystem::path nif_path;
    assets::ModelHandle handle;
    // Federation registry / hull-name swap key (BC ReplaceTexture). Empty for
    // the common no-replacement load. Part of the dedupe identity so two ships
    // of the same class with DIFFERENT registries get distinct handles, while
    // same-registry hulls collapse onto one.
    std::string replacements_key;
    // True only for models built by assemble_officer. Those models are wrapped
    // in a non-const shared_ptr (owned, mutable) so load_instance_clip can
    // safely const_cast and append clips. Cache-loaded models (load_model_impl)
    // are genuinely const; is_officer=false prevents any const_cast on them.
    bool is_officer = false;
    // Idempotency cache for load_instance_clip: maps the path string passed to
    // the call → first clip index appended for that path.  Keyed by the raw
    // path string so the lookup is exact-match (same as the dedup in
    // load_model_impl).  Only populated for officer models (is_officer=true).
    std::unordered_map<std::string, int> appended_clips;
    // What an INTERIOR load was asked for, kept so reload_bridge_model can
    // ask the cache for the same model again (the Bridge Editor's Refresh).
    // Null for every other model.
    struct InteriorLoad {
        std::vector<std::filesystem::path>      search_paths;
        std::vector<assets::TextureReplacement> replacements;
        std::vector<assets::DecalRequest>       decals;
        std::vector<std::filesystem::path>      overlay_dirs;
    };
    std::shared_ptr<const InteriorLoad> interior_load;
};

std::unique_ptr<assets::AssetCache> g_cache;
// Hull-decal mask textures for set_instance_decals overrides, loaded once per
// path. Owns GL textures (uploads queued, deletes deferred through the GPU
// queue): cleared in shutdown() after every override that names them is
// dropped and before the queue's final drain, and again in init().
assets::DecalMaskCache g_decal_mask_cache;
std::vector<LoadedModel> g_loaded_models;  // index = our public ModelHandle - 1

// get_instance_head_center's memo. Keyed by model handle, which init() and
// shutdown() reissue, so both clear it beside g_loaded_models.
renderer::HeadCenterCache g_head_center_cache;

// Resolve a model handle to its loaded asset (or nullptr). File-scope so both
// frame()'s draw lookup and the get_instance_bounds binding share one path.
}  // namespace
// Outside the anonymous namespace: prepare_frame (frame_prepare.cc) resolves
// models through it. Declared in host_globals.h.
const assets::Model* dauntless::host::globals::resolve_model(scenegraph::ModelHandle h) {
    if (h == 0 || h > g_loaded_models.size()) return nullptr;
    return g_loaded_models[h - 1].handle.get();
}
// Declared in host_globals.h; build_packet's inputs (publish.cc).
dauntless::host::PacketSources dauntless::host::globals::packet_sources() {
    return dauntless::host::PacketSources{
        .world = g_world,
        // The storage resolve_model reads, by shared ownership.
        .model_of = [](scenegraph::ModelHandle h) -> std::shared_ptr<const assets::Model> {
            if (h == 0 || h > g_loaded_models.size()) return nullptr;
            return g_loaded_models[h - 1].handle;
        },
        .camera = g_camera,
        .bridge_camera = g_bridge_camera,
        .dof = dauntless_dof::params(),
        .suns = g_suns,
        .dust_planets = g_dust_planets,
        .nebulae = g_nebulae,
        .nebula_wake = g_nebula_wake,
        .nebula_godrays = g_nebula_godrays,
        .hull_discharges = g_hull_discharges,
        .lens_flares = g_lens_flares,
        .backdrops = g_backdrops,
        .dynamic_lights = g_dynamic_lights,
        .particle_emitters = g_particle_emitters,
        .torpedoes = g_torpedoes,
        .phaser_beams = g_phaser_beams,
        .tractor_beams = g_tractor_beams,
        .shockwaves = g_shockwaves,
        .warp_in_flashes = g_warp_in_flashes,
        .hit_vfx = g_hit_vfx,
        .cloak_ships = g_cloak_ships,
        .running_lights = g_running_lights,
        .spv_overlay_beams = g_spv_overlay_beams,
        .subsystem_pins = g_subsystem_pins,
        .debug_cylinders = g_debug_cylinders,
        .debug_boxes = g_debug_boxes,
        .debug_spheres = g_debug_spheres,
        .debug_cones = g_debug_cones,
        .settings = g_settings,
        .shields = g_shield_registry,
        .minor_field = g_minor_field,
        .far_field = g_far_field,
        .near_field = g_near_field,
        .speck_band = g_speck_band,
        .puff_field = g_puff_field,
        .near_out = g_near_out_main,
        .near_small_frags = g_near_small_frags,
        .near_large_frags = g_near_large_frags,
        .far_catalogue_serial = g_far_catalogue_serial,
        .requests = g_frame_requests,
    };
}
// Declared in host_globals.h.
const std::vector<renderer::minors::Fragment>& dauntless::host::globals::near_small_frags() {
    return g_near_small_frags;
}
const std::vector<renderer::minors::Fragment>& dauntless::host::globals::near_large_frags() {
    return g_near_large_frags;
}
namespace {

// The pose every gameplay point query reads (native motion phase 3a): the
// SIM pose, composed from the live transform store through the instance's
// sim source plus its per-set VIEW offset -- never the drawn (possibly
// interpolated) world_linear/world_translation_d. drawn=true, no source, or
// a stale source (the object was collected; a recycled slot is never read)
// gives the drawn pose. Inside the published-pose read window (phase 4,
// published_poses.h) the slot's published pose stands in for the store
// read, the rule detail::xform follows; a slot not published reads live.
struct HitPose {
    glm::mat3 linear;
    glm::dvec3 translation;
};
HitPose hit_pose_of(const scenegraph::Instance& inst, bool drawn) {
    if (!drawn && inst.sim_xform_index >= 0) {
        const auto& store = dauntless::transform_store();
        const auto i = static_cast<std::uint32_t>(inst.sim_xform_index);
        if (store.valid(i, inst.sim_xform_generation)) {
            HitPose p;
            dauntless::compose_world_linear_translation(
                dauntless::combat::read_pose(store, i,
                                             inst.sim_xform_generation),
                inst.sim_scale, p.linear, p.translation);
            p.translation += inst.sim_view_offset;
            return p;
        }
    }
    return {inst.world_linear, inst.world_translation_d};
}

// Native render interpolation (phase 3c). Snapshots are keyed by the render
// instance's id (index << 32 | generation), so a recycled instance slot never
// inherits one; the poses are set-local and unscaled (the sim source's scale
// and view offset are applied at compose). Cleared by reset_frame_state().
dauntless::InterpBuffer g_interp;
// The pose interp_compose last drew for each instance: what a handover freezes.
std::unordered_map<dauntless::InterpBuffer::Key, dauntless::Pose> g_interp_drawn;
// The one handover blend (the player's) and the instance it eases.
dauntless::HandoverBlend g_handover;
dauntless::InterpBuffer::Key g_handover_key = 0;

dauntless::InterpBuffer::Key interp_key(scenegraph::InstanceId id) {
    return (static_cast<std::uint64_t>(id.index) << 32) | id.generation;
}

// The instance's live sim-source pose; false for no source or a stale one.
bool sim_source_pose(const scenegraph::Instance& inst, dauntless::Pose& out) {
    if (inst.sim_xform_index < 0) return false;
    const auto& store = dauntless::transform_store();
    const auto i = static_cast<std::uint32_t>(inst.sim_xform_index);
    if (!store.valid(i, inst.sim_xform_generation)) return false;
    out = store.at(i);
    return true;
}

// Drop an instance's snapshots, last drawn pose and (if it is the eased one)
// the handover.
void interp_forget(dauntless::InterpBuffer::Key k) {
    g_interp.erase(k);
    g_interp_drawn.erase(k);
    if (k == g_handover_key) g_handover.cancel();
}

// The bodies of set_instance_sim_source, interp_track and interp_snap,
// shared with the native ship render feed (render_feed_ships) so the two
// callers cannot drift. All no-ops on a stale id.
void apply_sim_source(scenegraph::InstanceId id, int index,
                      std::uint32_t generation, double scale,
                      const glm::dvec3& view_offset) {
    auto* inst = g_world.get(id);
    if (inst == nullptr) return;
    inst->sim_xform_index = index < 0 ? -1 : index;
    inst->sim_xform_generation = generation;
    inst->sim_scale = scale;
    inst->sim_view_offset = view_offset;
}

void apply_interp_track(scenegraph::InstanceId id, bool track, bool compose) {
    auto* inst = g_world.get(id);
    if (inst == nullptr) return;
    const auto k = interp_key(id);
    if (!track) {
        inst->interp_track = false;
        inst->interp_compose = false;
        inst->interp_live = false;
        interp_forget(k);
        return;
    }
    inst->interp_track = true;
    inst->interp_compose = compose;
    dauntless::Pose p{};
    if (!g_interp.has(k) && sim_source_pose(*inst, p)) {
        g_interp.capture(k, p);  // new: prev = cur = live
    }
}

void apply_interp_snap(scenegraph::InstanceId id) {
    const auto* inst = g_world.get(id);
    dauntless::Pose p{};
    if (inst != nullptr && inst->interp_track && sim_source_pose(*inst, p)) {
        g_interp.snap(interp_key(id), p);
    }
}

}  // namespace
// (Outside the anonymous namespace: the cinematic adapter reads drawn poses,
// render_host_state.h.)
// The DRAWN pose of a tracked instance, the one interp_sample returns and
// interp_compose draws: the live store pose for an interp_live instance (when
// its source is valid), else lerp(prev, cur, alpha), then the handover blend
// for the eased instance. A tracked instance with no snapshot yet seeds from
// its source first. False when there is nothing to draw.
bool interp_drawn_pose(const scenegraph::Instance& inst, double alpha,
                       dauntless::Pose& out) {
    if (!inst.interp_track) return false;
    const auto k = interp_key(inst.id);
    dauntless::Pose truth{};
    if (!(inst.interp_live && sim_source_pose(inst, truth))) {
        if (!g_interp.has(k)) {
            dauntless::Pose seed{};
            if (!sim_source_pose(inst, seed)) return false;
            g_interp.capture(k, seed);
        }
        g_interp.sample(k, alpha, truth);
    }
    out = (k == g_handover_key && g_handover.active()) ? g_handover.blend(truth)
                                                       : truth;
    return true;
}
namespace {

// The instance_translation binding's body: the instance's double VIEW-space
// hit-pose translation, or nullopt for a stale id. Shared with K2's trace
// hooks (install_combat_trace_hooks).
std::optional<glm::dvec3> instance_translation_for_python(
    scenegraph::InstanceId id, bool drawn = false) {
    const auto* inst = g_world.get(id);
    if (inst == nullptr) return std::nullopt;
    return hit_pose_of(*inst, drawn).translation;
}

// The shield_hit binding's body: ONE implementation, two callers -- the
// binding (pybind has already narrowed its Python floats) and the K2
// drain's native presentation (combat_k2_drain; it narrows the same way).
// Callers pass an INSTANCE-RELATIVE point (the world hit minus
// instance_translation, formed in double), but the state stores BODY so the
// splash rides the hull instead of being left behind as the ship flies on.
// Convert here, once, inverting only rotation*scale — never a large
// translation (the floating render origin). No shield pass (headless) or an
// unknown instance drops the hit — the pass would drop it anyway.
void push_shield_hit(scenegraph::InstanceId id, const glm::vec3& point,
                     const glm::vec4& rgba, float intensity, float radius) {
    if (!g_shield_pass) return;
    const auto* inst = g_world.get(id);
    if (inst == nullptr) return;
    const glm::vec3 body = scenegraph::relative_to_body(
        hit_pose_of(*inst, /*drawn=*/false).linear, point);
    // Main's registry (the packet carries a copy for the draw).
    g_shield_registry.push_hit(id, body, rgba, intensity, renderer::render_now(), radius);
}

// The ray_trace_mesh binding's body: ONE implementation, two callers -- the
// binding (pybind has already narrowed its Python floats) and the K2 kernel's
// trace hook (install_combat_trace_hooks; the kernel narrows the same way).
// Native combat spec 2026-10-31-native-combat-k2-beams §4.2: the kernel gets
// the renderer's own compiled trace, at this TU's flags, never a recompile.
// nullopt is the binding's None. Throws combat::StaleInstance (a
// std::runtime_error: the binding still raises RuntimeError with the same
// message) for a stale id, std::runtime_error for no model handle.
std::optional<renderer::RayHit> trace_instance_for_python(
    scenegraph::InstanceId id, const glm::vec3& o, glm::vec3 d, float max_dist,
    bool rest_pose, bool drawn = false) {
    auto* inst = g_world.get(id);
    if (inst == nullptr) {
        throw dauntless::combat::StaleInstance(
            "ray_trace_mesh: invalid InstanceId");
    }
    const auto h = inst->model_handle;
    if (h == 0 || h > g_loaded_models.size()) {
        throw std::runtime_error("ray_trace_mesh: instance has no model");
    }
    const assets::Model* model = g_loaded_models[h - 1].handle.get();
    if (model == nullptr) return std::nullopt;

    const float dlen = glm::length(d);
    if (dlen < 1e-9f) return std::nullopt;
    d /= dlen;
    if (!std::isfinite(max_dist) || max_dist <= 0.0f) return std::nullopt;

    // Trace against the pose the instance is DRAWN at, not its rest pose.
    // Without &inst->node_overrides a raised Bird of Prey wing is visible but
    // unhittable, and -- because combat._resolve_impact_point runs this trace
    // and part_severance attributes damage from the point it returns -- a
    // wing shot while raised would accumulate nothing and never come off.
    // Instance-relative ray, rotation*scale inverted only: a ship 1e6 GU out
    // traces with the precision of one at the origin. rest_pose: the NIF's
    // rest geometry instead (authored, rest-frame content such as DamageTool
    // volumes). The pose is whatever g_world was last synced to; nothing
    // here re-syncs it (K2 map 8.3.9). The pose is the hit pose (sim unless
    // drawn), whose translation instance_translation_for_python returns.
    return renderer::ray_trace_instance_linear(
        *model, hit_pose_of(*inst, drawn).linear, o, d, max_dist,
        rest_pose ? nullptr : &inst->node_overrides);
}

// K2's trace hooks: the two bodies above on g_world, touching no Python
// (the kernel calls them inside its compute, with the GIL released).
dauntless::combat::TraceHooks combat_trace_hooks() {
    namespace cb = dauntless::combat;
    cb::TraceHooks hooks;
    hooks.translation = [](cb::InstanceId id) -> std::optional<cb::Vec3> {
        const auto t = instance_translation_for_python({id.index, id.generation});
        if (!t) return std::nullopt;
        return cb::Vec3{t->x, t->y, t->z};
    };
    hooks.trace = [](cb::InstanceId id, const float o[3], const float d[3],
                     float max_dist) -> std::optional<cb::TraceHit> {
        const auto hit = trace_instance_for_python(
            {id.index, id.generation}, glm::vec3(o[0], o[1], o[2]),
            glm::vec3(d[0], d[1], d[2]), max_dist, /*rest_pose=*/false);
        if (!hit) return std::nullopt;
        return cb::TraceHit{{hit->point.x, hit->point.y, hit->point.z},
                            {hit->normal.x, hit->normal.y, hit->normal.z},
                            hit->t};
    };
    return hooks;
}

// Shared by set_bridge_spots and set_bridge_area_lights: a float3 tuple as a
// glm::vec3, and a finite-components check used to drop a row whose
// position/direction/colour carries a NaN or Inf -- one reaching the shader
// becomes a NaN bloom square.
glm::vec3 bridge_v3(const std::tuple<float, float, float>& t) {
    return glm::vec3(std::get<0>(t), std::get<1>(t), std::get<2>(t));
}
bool bridge_finite3(const glm::vec3& a) {
    return std::isfinite(a.x) && std::isfinite(a.y) && std::isfinite(a.z);
}

// One light's per-state probe-capture data (spec 2026-10-17 §4.1): five
// LINEAR colours in state order (what the base probe of each state sees),
// the animation layer each state's member belongs to (-1 = none) and the
// at-peak colour it adds to that layer.
struct BridgeCaptureRow {
    glm::vec3 caps[renderer::kBridgeStates] = {};
    int layers[renderer::kBridgeStates] = {-1, -1, -1, -1, -1};
    glm::vec3 layer_rgbs[renderer::kBridgeStates] = {};
};

using BridgeV3 = std::tuple<float, float, float>;

// Parses one (caps5, layers5, layer_rgbs5) triple, shared by the light rows
// and the glow rows. False on a cast failure or any list not of length 5.
bool parse_bridge_capture_row(py::handle item, BridgeCaptureRow* out) {
    try {
        auto t = item.cast<std::tuple<std::vector<BridgeV3>, std::vector<int>,
                                      std::vector<BridgeV3>>>();
        const auto& caps = std::get<0>(t);
        const auto& layers = std::get<1>(t);
        const auto& rgbs = std::get<2>(t);
        const std::size_t n = static_cast<std::size_t>(renderer::kBridgeStates);
        if (caps.size() != n || layers.size() != n || rgbs.size() != n) return false;
        for (std::size_t i = 0; i < n; ++i) {
            out->caps[i] = bridge_v3(caps[i]);
            out->layers[i] = layers[i];
            out->layer_rgbs[i] = bridge_v3(rgbs[i]);
        }
        return true;
    } catch (const py::cast_error&) {
        return false;
    }
}

// Parses the optional per-light probe-capture rows shared by set_bridge_spots
// and set_bridge_area_lights (spec 2026-10-08-bridge-emitters §11.4 / §16.3,
// 2026-10-17 §4.1): one (caps5, layers5, layer_rgbs5) per light row, in row
// order. Returns an empty vector for None, a cast failure, or a length
// mismatch against `n` -- in every one of those cases the caller's rule is
// "no captures: the probes see the live colour", so an empty return means
// exactly that to both bindings.
std::vector<BridgeCaptureRow> parse_bridge_captures(py::object captures, std::size_t n) {
    std::vector<BridgeCaptureRow> rows;
    if (captures.is_none()) return rows;
    try {
        for (auto item : captures) {
            BridgeCaptureRow r;
            if (!parse_bridge_capture_row(item, &r)) return {};
            rows.push_back(r);
        }
    } catch (const py::error_already_set&) {
        return {};
    }
    if (rows.size() != n) return {};
    return rows;
}

// True when every colour of the row, scaled by `k`, is finite.
bool bridge_capture_finite(const BridgeCaptureRow& r, float k) {
    for (int i = 0; i < renderer::kBridgeStates; ++i)
        if (!bridge_finite3(r.caps[i] * k) || !bridge_finite3(r.layer_rgbs[i] * k)) return false;
    return true;
}

// Copies a parsed row onto a light's capture fields, colours x `k`.
template <typename Light>
void apply_bridge_capture(Light& l, const BridgeCaptureRow& r, float k) {
    l.has_capture = true;
    for (int i = 0; i < renderer::kBridgeStates; ++i) {
        l.capture_radiance[i] = r.caps[i] * k;
        l.layer[i] = r.layers[i];
        l.layer_radiance[i] = r.layer_rgbs[i] * k;
    }
}

// Tracks key state from the previous frame() so key_pressed can detect
// rising edges. Only keys that have been queried via key_pressed appear
// here; lookup misses (key never queried) are treated as "previously up".
std::unordered_map<int, bool> g_prev_key_state;
// One translator for the whole process: the OSR browser is a singleton
// (ui_cef's own statics), so there is exactly one key-capture stream to
// pair. cef_send_text_events feeds every drained frame's events through it
// in order; cef_reset_text_translator forgets held keys at a capture
// boundary (engine/ui/text_capture.py calls it on both focus gain and
// release) so a key still down across that boundary can never emit an
// orphaned KEYUP into a page that never saw its KEYDOWN.
renderer::TextEventTranslator g_text_translator;
// Mouse-button rising/falling-edge detection. Mirrors g_prev_key_state.
std::unordered_map<int, bool> g_prev_mouse_state;
std::unique_ptr<renderer::Pipeline>& g_pipeline = g_render_ctx.pipeline;

// Parse one Python decal entry -- a 7-sequence (shape, origin3, u_axis3,
// v_axis3, normal3, depth, mask_path), exactly `hull_decals.DecalSpec` --
// into a native DecalRequest. Returns false (leaving *out untouched) on
// wrong arity or a non-numeric field; never throws. Mirrors model_build.cc's
// apply_decals tolerance: a malformed entry must not stop a ship load
// (spec S5), so the caller skips it and warns once instead of propagating
// a TypeError out of load_model.
bool parse_decal_request(const py::handle& item, assets::DecalRequest* out) {
    try {
        auto seq = item.cast<py::sequence>();
        if (seq.size() != 7) return false;

        auto parse_vec3 = [](py::handle h) -> glm::vec3 {
            auto v = h.cast<py::sequence>();
            if (v.size() != 3) throw std::runtime_error("decal vector arity");
            return glm::vec3(v[0].cast<float>(), v[1].cast<float>(), v[2].cast<float>());
        };

        assets::DecalRequest req;
        req.shape  = seq[0].cast<std::string>();
        req.origin = parse_vec3(seq[1]);
        req.u_axis = parse_vec3(seq[2]);
        req.v_axis = parse_vec3(seq[3]);
        req.normal = parse_vec3(seq[4]);
        req.depth  = seq[5].cast<float>();
        req.mask   = seq[6].cast<std::string>();
        *out = std::move(req);
        return true;
    } catch (const std::exception&) {
        return false;
    }
}

scenegraph::ModelHandle load_model_impl(
    const std::string& nif_path,
    const py::object& texture_search_path,
    const py::object& texture_replacements,
    const py::object& decals,
    float scale,
    bool geosphere,
    bool interior,
    const std::vector<std::string>& sibling_overlay_dirs) {
    if (!g_window) {
        throw std::runtime_error("load_model: init must be called first (asset uploads are queued for the host's frame())");
    }

    // Accept either a single str or a sequence of strs. Ship NIFs whose
    // textures live in their own per-ship directory plus a shared
    // SharedTextures/<class>/<LOD> fallback need the multi-dir form;
    // legacy single-path callers stay unchanged.
    std::vector<std::filesystem::path> search_paths;
    if (py::isinstance<py::str>(texture_search_path)) {
        search_paths.emplace_back(texture_search_path.cast<std::string>());
    } else {
        for (auto item : texture_search_path) {
            search_paths.emplace_back(item.cast<std::string>());
        }
    }

    // Federation registry / hull-name swaps: a list of (old_substring,
    // new_texture) pairs. None / empty leaves the model byte-identical.
    std::vector<assets::TextureReplacement> replacements;
    std::string rep_key;
    if (!texture_replacements.is_none()) {
        for (auto item : texture_replacements) {
            auto pair = item.cast<py::sequence>();
            assets::TextureReplacement r;
            r.old_substring = pair[0].cast<std::string>();
            r.new_texture   = pair[1].cast<std::string>();
            rep_key += r.old_substring + '=' + r.new_texture + ';';
            replacements.push_back(std::move(r));
        }
    }

    // Hull-name decals: a list of 7-sequences (see parse_decal_request).
    // Every entry is passed on and folded into the dedupe key below; the
    // caps (16 placements, 4 distinct masks) are enforced by build_model.
    // None / empty leaves the model byte-identical, same as replacements.
    // Malformed entries are skipped (not thrown) and warned once, keyed by
    // nif_path + index so a mission that reloads the same bad decal list
    // every frame doesn't spam stderr.
    static std::unordered_set<std::string> warned_malformed_decals;
    std::vector<assets::DecalRequest> decal_requests;
    if (!decals.is_none()) {
        std::size_t index = 0;
        for (auto item : decals) {
            assets::DecalRequest req;
            if (parse_decal_request(item, &req)) {
                // Geometry included (lossless): an SPV placement edit keeps
                // shape + mask, and must not dedupe onto the stale handle.
                rep_key += "|decals:" + assets::decal_request_key(req);
                decal_requests.push_back(std::move(req));
            } else {
                const std::string key = nif_path + "|decal-arg|" + std::to_string(index);
                if (warned_malformed_decals.insert(key).second) {
                    std::fprintf(stderr,
                        "load_model: malformed decal entry %zu for %s "
                        "(expected a 7-sequence of shape, origin, u_axis, "
                        "v_axis, normal, depth, mask_path); skipping\n",
                        index, nif_path.c_str());
                }
            }
            ++index;
        }
    }

    // Uniform import scale (glTF only): folded into rep_key only when it
    // differs from the default, so every existing key (NIF loads, and glTF
    // loads at scale 1.0) stays byte-identical. Formatted by the same helper
    // as Model::source (%.6g) -- std::to_string's %f collapses tiny scales
    // (1e-7 and 2e-7 both "0.000000") onto one handle.
    if (scale != 1.0f) {
        const std::string src = assets::hull_source_string(nif_path, scale);
        rep_key += "|scale:" + src.substr(src.rfind("#s=") + 3);
    }

    // Planet geosphere LOD replacement (spec
    // docs/superpowers/specs/2026-10-06-planet-geosphere-design.md): folded
    // into rep_key like scale, so a plain and a geosphere load of the same
    // NIF are distinct cached handles.
    if (geosphere) {
        rep_key += "|geosphere";
    }

    // Interior load flag (spec 2026-10-08-bridge-lighting-baseline-design.md
    // §3): folded into rep_key like geosphere, so a plain and an interior
    // load of the same NIF are distinct cached handles.
    if (interior) {
        rep_key += "|interior";
    }

    // Sibling-overlay search list for the bridge PBR roughness/metalness/
    // normal maps (spec 2026-10-09-bridge-pbr §9.2/§9.3): folded into rep_key
    // like interior, so two loads differing only in this list are distinct
    // cached entries.
    std::vector<std::filesystem::path> overlay_dirs;
    overlay_dirs.reserve(sibling_overlay_dirs.size());
    for (const auto& d : sibling_overlay_dirs) {
        overlay_dirs.emplace_back(d);
        rep_key += "|overlay:" + d;
    }

    // Dedupe by (nif_path, replacements, decals): callers that load the same
    // NIF + registry + decal set for multiple ships get the same handle and
    // the underlying assets::AssetCache::load isn't even called a second
    // time. Distinct registries or decal sets on the same NIF correctly
    // produce distinct handles.
    std::filesystem::path canonical = nif_path;
    for (std::size_t i = 0; i < g_loaded_models.size(); ++i) {
        if (g_loaded_models[i].nif_path == canonical &&
            g_loaded_models[i].replacements_key == rep_key) {
            return static_cast<scenegraph::ModelHandle>(i + 1);
        }
    }
    if (!g_cache) {
        assets::AssetCache::Config cfg;
        // Shield pass (model_aabb + skin-mesh build) walks mesh.cpu_data().
        // Without retention every Mesh::cpu_data() returns nullopt and the
        // shield bubble collapses to zero size.
        cfg.keep_cpu_data = true;
        // Resolved at EACH load, not captured here: the project asset root
        // is set once at boot (host_loop), after this cache may already
        // exist for tests, so a lambda -- not a stored path -- keeps this
        // live if that ever changes.
        cfg.mesh_fix_dir = [] {
            return std::filesystem::path(renderer::project_asset_root()) / "mesh_fixes";
        };
        g_cache = std::make_unique<assets::AssetCache>(std::move(cfg));
    }
    auto handle = g_cache->load(nif_path, search_paths, replacements, decal_requests, scale, geosphere, interior, overlay_dirs);
    LoadedModel lm;
    lm.nif_path         = std::move(canonical);
    lm.handle           = std::move(handle);
    lm.replacements_key = std::move(rep_key);
    if (interior) {
        lm.interior_load = std::make_shared<const LoadedModel::InteriorLoad>(
            LoadedModel::InteriorLoad{search_paths, replacements, decal_requests,
                                      overlay_dirs});
    }
    g_loaded_models.push_back(std::move(lm));
    return static_cast<scenegraph::ModelHandle>(g_loaded_models.size());
}

// Per-frame state that Python pushes and frame() consumes. Called from BOTH
// init() and shutdown() so the two can never disagree about what a fresh
// session looks like.
//
// THE INVARIANT: any global frame() reads, and that a Python binding can write
// while the host is down, must be cleared by init() as well as shutdown(). The
// _dauntless_host module object outlives an init/shutdown pair and none of the
// setters check for a window, so anything pushed between sessions is stale
// content rendered into what the next caller believes is a fresh scene.
//
// It first surfaced as a test-isolation failure (tests/host/
// test_backdrops_integration's empty-backdrop row is asserted FLAT; it read 53
// with no preceding tests, 63 after 39, and 77-94 after 636 -- monotonic in how
// much leftover VFX had piled up), but the bug is not confined to tests:
// anything that re-inits the host inherits the previous scene's beams,
// torpedoes, lights, debris, hologram mode and reticle.
//
// Pinned by tests/host/test_init_resets_frame_state.py, which dirties every
// reachable global and then diffs the source of the two functions so the NEXT
// descriptor list cannot be added to one end only.
//
// NOT here, deliberately: g_world, g_loaded_models, the model-radius cache and
// the pass objects. Those own GL handles or are rebuilt by init(), and their
// ORDER relative to the GL-context teardown in shutdown() is load-bearing.
// Far tier: a FarField key is minor_instance_key()'s (index << 32 | generation).
scenegraph::Instance* far_instance_of(std::uint64_t key) {
    const scenegraph::InstanceId id{static_cast<std::uint32_t>(key >> 32),
                                    static_cast<std::uint32_t>(key & 0xffffffffu)};
    return g_world.get(id);
}

// Write far_fade = 0 (mesh only) on every currently flagged instance that
// still exists. Called whenever the tier stops owning those fades: disabled,
// cleared, or a rock unflagged (far_set_rocks).
void far_zero_fades(const std::vector<std::uint64_t>& keys) {
    for (const std::uint64_t key : keys)
        if (scenegraph::Instance* inst = far_instance_of(key)) inst->far_fade = 0.0f;
}

void reset_frame_state() {
    // A lifetime boundary drains the render side first (spec 6.10): a packet
    // still being drawn names what this resets. Inline: nothing in flight.
    // A render-thread failure is logged, not raised again (publish.h).
    dauntless::host::drain_render_for_lifetime("reset_frame_state");
    g_render_in_flight_at_reset = std::max(g_render_in_flight_at_reset,
                                           dauntless::host::render_packets_in_flight());
    g_interp.clear();
    g_interp_drawn.clear();
    g_handover.cancel();
    g_viewscreen_target.reset();
    g_viewscreen_aabb.reset();
    g_lighting = renderer::Lighting{};
    g_bridge_lighting = renderer::Lighting{};
    g_bridge_ambient_scale = 1.0f;
    g_bridge_ambient_tint = glm::vec3(1.0f);
    g_bridge_alert_level = 0;
    g_bridge_quality = renderer::kDefaultBridgeQuality;
    g_bridge_pass_enabled = false;
    g_viewscreen_enabled = false;
    g_backdrops.clear();
    g_sky_dirty = true;
    g_suns.clear();
    g_dust_planets.clear();
    g_dust_profile = 0.0f;
    g_nebula_godrays.clear();
    g_nebulae.clear();
    g_nebula_wake.clear();

    // Sixteen per-frame descriptor lists: twelve VFX + four debug volumes.
    g_torpedoes.clear();
    g_phaser_beams.clear();
    g_tractor_beams.clear();
    g_hit_vfx.clear();
    g_shockwaves.clear();
    g_warp_in_flashes.clear();
    g_warp_in_flash_params = renderer::WarpInFlashParams{};
    g_particle_emitters.clear();
    g_dynamic_lights.clear();
    g_torpedo_lights_pending.clear();
    g_explosion_lights_pending.clear();
    g_torpedo_lights_ready = false;
    g_lens_flares.clear();
    g_hull_discharges.clear();
    g_running_lights.clear();
    g_cloak_ships.clear();
    g_subsystem_pins.clear();
    g_debug_cylinders.clear();
    g_debug_boxes.clear();
    g_debug_spheres.clear();
    g_debug_cones.clear();

    // Ship Property Viewer state. g_hologram_only_mode is the worst of these
    // to leak: it makes frame() skip the entire space scene and bridge pass.
    g_spv_overlay_beams.clear();
    g_hologram_ship = renderer::HologramShip{};
    g_hologram_only_mode = false;
    g_spv_hull_mode = false;
    g_transform_gizmo.length = 0.0f;   // hidden until Python sets a gizmo

    g_target_reticle = renderer::TargetReticle{};
    g_starmap_scene = renderer::StarMapScene{};

    // Bridge editor tint: its model handle dies with this session's models.
    g_bridge_highlight = dauntless::BridgeHighlight{};
    // Bridge PBR state (material overrides, spots, probe captures) lives in
    // g_bridge_pass, which is null at BOTH call sites: shutdown() destroys it
    // before calling this, and init() calls this before building a fresh one.
    // So nothing here resets it -- a new session gets a new BridgePass, and
    // a mid-session bridge swap is BridgeRuntime.attach()'s job (it clears
    // and re-pushes). The g_bridge_probe stash is deliberately kept -- see
    // its declaration.

    // Motion blur reprojects against the previous exterior frame's viewproj.
    // Left set, frame 1 of a new session smears against the OLD camera.
    g_have_prev_viewproj = false;

    // The floating render origin: a new session starts at (0,0,0). Left set,
    // the next session's first frames draw every Space instance offset by
    // the last session's camera eye until Python pushes its own origin.
    g_render_origin = glm::dvec3(0.0);

    // Rising/falling-edge maps: a stale entry reports a phantom key/button
    // release on the first frame of the next session.
    g_prev_key_state.clear();
    g_prev_mouse_state.clear();

    // g_covered (native/src/renderer/letterbox_pass.cc) is a TU-static, not
    // owned by this file, and _pump_letterbox re-establishes it from Python
    // state every frame before r.frame() runs -- but letterbox_set() is a
    // binding like any other and can be called with the host down, so zero it
    // here with the rest.
    renderer::letterbox::set_covered(0.0f);

    // Per-instance decal overrides (set_instance_decals). Keyed by full
    // InstanceId and borrowing g_decal_mask_cache's texture ids: a new
    // session's world recycles ids from scratch, so none may survive.
    renderer::clear_instance_decal_overrides();

    // Minor rocks: clouds, fragment tables, pending contacts and the player's
    // previous pose all belong to the old session. MinorPass VAOs are keyed
    // on model handles, which a new session reissues from 1.
    g_minor_field.clear();
    g_minor_field.reset_player();
    g_minor_field.set_dials({});
    g_minors_enabled = true;
    g_minor_player.reset();
    g_minor_draw_calls = 0;
    g_minor_drawn = 0;
    g_minor_target_bins.clear();
    g_minor_player_aabbs.clear();
    // Belt-and-braces: on both real paths the pass is null here (init() calls
    // this before make_unique; shutdown() resets the pass first), and a fresh
    // pass has no VAOs. It guards a future caller that resets mid-session.
    if (g_minor_pass) g_minor_pass->forget_models();

    // Far tier: sources, flagged rocks and frame belong to the old
    // session (the catalogue is not mission content and survives). Flagged
    // keys name instances of the old world, which init()/shutdown() have
    // already replaced, so there is no fade to write back here.
    g_far_field.clear();
    g_far_field.set_dials({});
    g_far_enabled = true;
    g_rock_specks_enabled = true;
    g_rock_puffs_enabled = true;
    g_puff_field.clear();
    g_puff_field.set_dials({});
    g_rock_puffs_drawn = 0;
    g_speck_band.set_catalogue({}, {});
    g_speck_band.set_sources({});
    g_speck_band.set_dials({});
    g_speck_band.set_near_dials({});
    g_speck_uploaded_version = 0;   // a fresh FarPass: upload whatever the band holds
    g_rock_specks_drawn = 0;
    g_far_out = {};
    g_minor_specks.clear();
    g_far_speck_staging.clear();
    g_far_flagged_keys.clear();
    g_minor_field.set_specks(true, g_far_field.dials().tiers.p_min);
    g_far_impostors = 0;
    g_far_specks = 0;
    g_far_draw_calls = 0;
    // Near band: cells, contacts and sweep state belong to the old session,
    // and the catalogue's model handles are reissued by the new one.
    g_near_catalogue = {};
    g_near_small_frags.clear();
    g_near_large_frags.clear();
    g_near_field.set_catalogue({});
    g_near_field.set_sources({});
    g_near_field.set_dials({});
    g_near_field.clear();
    g_near_field.reset_player();
    g_near_out = {};
    g_near_shield_inflate = 0.0f;
    g_near_player.reset();
    g_near_meshes = 0;
    g_near_billboards = 0;
    g_near_fading = 0;

    // Settings that once lived on a pass, which a new pass reset to its
    // defaults (a value set with the host down was dropped):
    // the bridge viewscreen model, off texture and brightness, its wall
    // clock and PBR switch, the cloak's look, the dust toggle; and main's
    // shield registry, which lived in the shield pass.
    g_settings.bridge.viewscreen_model = 0;
    g_settings.bridge.viewscreen_off_texture.clear();
    g_settings.bridge.viewscreen_brightness = 1.0f;
    g_settings.bridge.wall_time = 0.0;
    g_settings.bridge.pbr_enabled = true;
    g_settings.cloak = renderer::CloakDials{};
    g_settings.dust_enabled = true;
    g_shield_registry = renderer::ShieldRegistry{};
    // The request serials and the render side's record of them, both ends
    // (spec 6.10: a lifetime boundary resets both sides); the far tier's
    // render-side drops and fades and the puff upload (a fresh FarPass).
    g_settings.sky_rebake_serial = 0;
    g_settings.history_reset_serial = 0;
    g_settings.nfprobe_counter_reset_serial = 0;
    g_render_ctx.applied_sky_serial = 0;
    g_render_ctx.applied_history_serial = 0;
    g_render_ctx.nfprobe.applied_reset_serial = 0;
    g_render_ctx.far_dropped.clear();
    // The catalogue (and its serial, main's) survives; the draw's record of
    // it starts again, which costs one clear of an already empty set.
    g_render_ctx.applied_far_catalogue_serial = 0;
    g_render_ctx.far_fades.clear();
    g_render_ctx.puff_uploaded_version = 0;
    // Main's frame requests belong to the session (a bridge probe
    // capture asked for with the host down waits in g_bridge_probe instead),
    // and the mirrors of the last retired draw that only this file holds.
    g_frame_requests = renderer::FrameRequests{};
    g_opaque_hull_stats = renderer::HullDrawStats{};
    g_planet_detail_target.reset();
}

void init(int width, int height, const std::string& title) {
    renderer::mark_main_thread();
    renderer::configure_render_clock_from_env();
    renderer::configure_render_inline_from_env();
    if (g_window) {
        throw std::runtime_error("_dauntless_host: init called while host already initialized");
    }
    // Visible by default. Tests that need offscreen can set OPEN_STBC_HOST_HEADLESS=1.
    bool visible = std::getenv("OPEN_STBC_HOST_HEADLESS") == nullptr;
    g_window = std::make_unique<renderer::Window>(width, height, title, visible);
    {
        const char* r = std::getenv("DAUNTLESS_RENDER_TEST_RESIZE_AT");
        g_test_resize_at = r != nullptr ? std::atoi(r) : 0;
        g_publish_count = 0;
        const char* w = std::getenv("DAUNTLESS_RENDER_TEST_WINDOW_OPS");
        g_test_window_ops = w != nullptr ? std::atoi(w) : 0;
        g_window_ops_tick = 0;
        g_window_ops_next = 0;
        g_window_ops_number = 0;
        g_window_ops_restore_wait = 0;
        g_window_ops_move_dir = 1;
        g_window_ops_start_fs = false;
    }
    // DAUNTLESS_RENDER_CHECKSUM, once, before the render thread starts.
    dauntless::host::configure_packet_checksum_from_env();
    g_render_ctx.window = g_window.get();   // the draw swaps it (spec 6.8)
    g_swap_interval = g_window->swap_interval();   // the window's default
    // Asset uploads and GL deletes go through the GPU resource queue (spec
    // 2026-12-03-render-thread §6.4): load_model and friends return with the
    // CPU side built and GL names 0, and frame() drains the queue before it
    // draws. shutdown() runs what is left and clears both hooks.
    assets::set_gl_upload_hook(
        [](assets::GlWork job) { renderer::gpu_queue().push(std::move(job)); });
    assets::set_gl_release_hook(
        [](assets::GlWork free_fn) { renderer::gpu_queue().defer_free(std::move(free_fn)); });
    g_pipeline = std::make_unique<renderer::Pipeline>();
    g_gl_max_samples = renderer::query_gl_caps().max_samples;
    g_submitter = std::make_unique<renderer::FrameSubmitter>();
    g_world = scenegraph::World{};
    g_severance_jobs.clear();
    g_loaded_models.clear();
    // ModelHandles are reissued from 1 after every g_loaded_models.clear();
    // drop the renderer's per-handle bounding-radius cache in lockstep or a
    // new model recycled onto an old handle inherits the old model's radius.
    renderer::reset_model_radius_cache();
    g_head_center_cache.clear();
    g_bridge_node_anims.clear();
    g_bridge_node_ids.clear();
    // Everything frame() consumes and Python can push: see reset_frame_state().
    g_render_in_flight_at_reset = 0;   // a new session's record
    reset_frame_state();
    // Empty after any shutdown(); cleared here too so the two ends agree.
    g_decal_mask_cache.clear();
    g_backdrop_pass = std::make_unique<renderer::BackdropPass>();
    g_sun_pass = std::make_unique<renderer::SunPass>();
    g_atmosphere_pass = std::make_unique<renderer::AtmospherePass>();
    g_planet_detail = std::make_unique<renderer::planet_detail::PlanetDetailPass>();
    g_dust_pass = std::make_unique<renderer::DustPass>();
    g_minor_pass = std::make_unique<renderer::MinorPass>();
    g_far_pass = std::make_unique<renderer::FarPass>();
    g_far_pass->set_atlas_paths(g_far_atlas_paths);
    g_nebula_pass = std::make_unique<renderer::NebulaPass>();
    g_nebula_volumetric_pass = std::make_unique<renderer::NebulaVolumetricPass>();
    g_system_nebula_pass = std::make_unique<renderer::SystemNebulaPass>();
    g_nebula_godray_pass = std::make_unique<renderer::NebulaGodrayPass>();
    g_shockwave_pass = std::make_unique<renderer::ShockwavePass>();
    g_warp_in_flash_pass = std::make_unique<renderer::WarpInFlashPass>();
    g_shield_pass = std::make_unique<renderer::ShieldPass>();
    g_lens_flare_pass = std::make_unique<renderer::LensFlarePass>();
    g_torpedo_pass = std::make_unique<renderer::TorpedoPass>();
    g_hit_vfx_pass = std::make_unique<renderer::HitVfxPass>();
    g_hull_discharge_pass = std::make_unique<renderer::HullDischargePass>();
    g_running_light_pass = std::make_unique<renderer::RunningLightPass>();
    g_nebula_wake_pass = std::make_unique<renderer::NebulaWakePass>();
    g_particle_pass = std::make_unique<renderer::ParticlePass>();
    g_phaser_pass        = std::make_unique<renderer::PhaserPass>();
    g_hologram_pass      = std::make_unique<renderer::HologramPass>();
    g_cloak_pass         = std::make_unique<renderer::CloakRefractionPass>();
    g_fill_cache         = std::make_unique<renderer::HullFillCache>();
    g_subsystem_pin_pass  = std::make_unique<renderer::SubsystemPinPass>();
    g_debug_volume_pass   = std::make_unique<renderer::DebugVolumePass>();
    g_gizmo_pass          = std::make_unique<renderer::GizmoPass>();
    g_target_reticle_pass = std::make_unique<renderer::TargetReticlePass>();
    g_starmap_pass        = std::make_unique<renderer::StarMapPass>();
    g_bridge_pass         = std::make_unique<renderer::BridgePass>();
    g_bridge_pass->set_ao_settings(renderer::ao_settings_for(g_bridge_quality));
    g_bridge_pass->set_ao_tuning(g_bridge_ao_tuning);
    g_bridge_pass->set_highlight(g_bridge_highlight.model,
                                 g_bridge_highlight.selected,
                                 g_bridge_highlight.hover);
    g_bridge_pass->set_alert_ambient_scale(g_bridge_ambient_scale);
    g_bridge_pass->set_alert_ambient_tint(g_bridge_ambient_tint);
    g_bridge_pass->set_alert_level(g_bridge_alert_level);
    g_bridge_pass->set_probe_origin(g_bridge_probe.origin);
    g_bridge_pass->set_probe_scales(g_bridge_probe.scales);
    g_bridge_pass->set_probe_tints(g_bridge_probe.tints);
    if (g_bridge_probe.capture_pending) g_bridge_pass->request_probe_capture();
    g_bridge_probe.capture_pending = false;
    g_viewscreen_static_pass = std::make_unique<renderer::ViewscreenStaticPass>();
    g_viewscreen_bars_pass = std::make_unique<renderer::ViewscreenBarsPass>();
    g_hdr_target      = std::make_unique<renderer::HdrTarget>();
    g_msaa_target     = std::make_unique<renderer::HdrMsaaTarget>();
    g_viewscreen_hdr  = std::make_unique<renderer::HdrTarget>();
    // No alpha or negative reader (bridge.frag's alpha test only ever sees 1,
    // so it discards less, never more): half the bandwidth of RGBA16F. The
    // main scene + MSAA twin pick theirs per frame (nonfinite probe).
    g_viewscreen_hdr->set_color_format(renderer::HdrColorFormat::R11g11b10f);
    g_bloom_pass   = std::make_unique<renderer::BloomPass>();
    g_nonfinite_probe = std::make_unique<renderer::NonfiniteProbe>();
    g_lens_flare_hdr_pass = std::make_unique<renderer::LensFlareHdrPass>();
    g_resolve_pass = std::make_unique<renderer::ResolvePass>();
    g_ldr_target   = std::make_unique<renderer::LdrTarget>();
    g_ldr_target2  = std::make_unique<renderer::LdrTarget>();
    g_filmic_pass  = std::make_unique<renderer::FilmicPass>();
    g_smaa_pass    = std::make_unique<renderer::SmaaPass>();
    g_motion_blur_pass = std::make_unique<renderer::MotionBlurPass>();
    g_dof_pass   = std::make_unique<renderer::DofPass>();
    g_dof_target = std::make_unique<renderer::HdrTarget>();
    // dof.frag writes .rgb and alpha 1 (CoC comes from depth, not alpha).
    g_dof_target->set_color_format(renderer::HdrColorFormat::R11g11b10f);
    g_shadow_target = std::make_unique<renderer::ShadowMapTarget>();
    g_shadow_target->resize(2048, 2048);
    g_prev_frame_time_seconds = renderer::render_now();
    // Every pass exists and the GL caps are read (g_gl_max_samples): the
    // context moves to the render thread for good (spec 6.1, 6.8), unless the
    // draw runs inline (DAUNTLESS_RENDER_INLINE=1, the test path). Headless
    // game runs are threaded too (spec 6.11).
    if (!renderer::render_inline())
        dauntless::host::start_render_thread(g_render_ctx, g_window->native_handle());
}

void shutdown() {
    // The render side first (spec 6.10): nothing may still draw a packet that
    // names what is destroyed below. Threaded: wait_for_render, then the
    // render thread stops and the context is current on main again, with
    // the render role, for the GL teardown below (a render-thread failure is
    // logged there, so shutdown still returns). Inline: nothing in flight.
    dauntless::host::stop_render_thread();
    dauntless::host::drain_render_for_lifetime("shutdown");
    // Destroy GL-handle owners BEFORE the GL context (g_window) goes away.
    // Order matters: pipeline shaders and the submitter's white-fallback
    // texture are GL objects that must be released while the context is
    // still current.
    g_submitter.reset();
    g_pipeline.reset();
    // Release the session-scoped collision-scuff normal map
    // (renderer/scuff_texture.h) while this context is still current;
    // otherwise its id leaks into the next init()'s context and collides with
    // a texture of another type there (GL_INVALID_OPERATION).
    renderer::reset_scuff_normal_texture();
    // And for the hull-name decal masks' shared clamp sampler (units 8-11,
    // frame.cc).
    renderer::reset_decal_mask_sampler();
    // set_instance_decals masks: drop the overrides that borrow their ids
    // first, then release the textures while this context is current.
    renderer::clear_instance_decal_overrides();
    g_decal_mask_cache.clear();
    g_loaded_models.clear();
    // Handle-recycling hazard: see the matching call in init(). Pure CPU
    // state (no GL), safe regardless of context currency.
    renderer::reset_model_radius_cache();
    g_head_center_cache.clear();
    g_bridge_node_anims.clear();
    g_bridge_node_ids.clear();
    g_cache.reset();
    g_world = scenegraph::World{};
    g_severance_jobs.clear();
    g_backdrop_pass.reset();  // releases sphere + texture caches while the
                              // GL context is still alive.
    g_sun_pass.reset();
    g_atmosphere_pass.reset();   // releases the shell mesh (GL alive)
    g_planet_detail.reset();     // releases the clipmap atlas (GL alive)
    g_dust_pass.reset();
    g_minor_pass.reset();     // releases VAOs + instance buffer (GL alive)
    g_far_pass.reset();       // releases atlases + VAOs + buffers (GL alive)
    g_nebula_pass.reset();
    g_nebula_volumetric_pass.reset();
    g_system_nebula_pass.reset();
    g_nebula_godray_pass.reset();
    g_shield_pass.reset();
    g_lens_flare_pass.reset();
    g_torpedo_pass.reset();
    g_shockwave_pass.reset();
    g_warp_in_flash_pass.reset();
    g_hit_vfx_pass.reset();
    g_hull_discharge_pass.reset();
    g_running_light_pass.reset();
    g_nebula_wake_pass.reset();
    g_particle_pass.reset();
    g_phaser_pass.reset();
    g_hologram_pass.reset();
    g_cloak_pass.reset();
    g_fill_cache.reset();    // releases the hull fill 3D textures (GL alive)
    g_subsystem_pin_pass.reset();
    g_debug_volume_pass.reset();
    g_gizmo_pass.reset();
    g_target_reticle_pass.reset();
    g_starmap_pass.reset();
    g_bridge_pass.reset();
    g_viewscreen_static_pass.reset();
    g_viewscreen_bars_pass.reset();
    g_bloom_pass.reset();
    g_nonfinite_probe.reset();
    g_lens_flare_hdr_pass.reset();
    g_motion_blur_pass.reset();
    g_dof_target.reset();
    g_dof_pass.reset();
    g_smaa_pass.reset();
    g_filmic_pass.reset();
    g_ldr_target2.reset();
    g_ldr_target.reset();
    g_resolve_pass.reset();
    g_hdr_target.reset();
    g_msaa_target.reset();
    g_viewscreen_hdr.reset();
    g_shadow_target.reset();
    // Every GL owner above has handed its deletes to the GPU queue, and
    // uploads may still be queued: run all of it while the context is
    // current. Then unhook, so a Texture / Mesh that dies after this (none
    // should) cannot queue a delete into the NEXT session's context, where
    // its name would belong to some other object.
    renderer::gpu_queue().drain_all_for_shutdown();
    assets::set_gl_upload_hook({});
    assets::set_gl_release_hook({});
    g_render_ctx.window = nullptr;
    g_window.reset();
    g_swap_interval = -1;
    g_gl_max_samples = 0;
    // Every descriptor list, flag and cached matrix frame() consumes. Shared
    // with init() so the two ends cannot drift -- see reset_frame_state(). It
    // is pure CPU state, so it is safe here, after the GL context is gone.
    reset_frame_state();
}

bool should_close() {
    return !g_window || g_window->should_close();
}

// The viewscreen feed height wanted this frame: the viewscreen mesh's
// on-screen footprint through the bridge camera at fw x fh. nullopt when no
// viewscreen mesh is drawn or none of it is on screen, so the sizer keeps
// the size it has.
std::optional<int> viewscreen_wanted_height(int fw, int fh) {
    if (!g_bridge_pass || fw <= 0 || fh <= 0) return std::nullopt;
    const unsigned long long handle = g_settings.bridge.viewscreen_model;
    if (handle == 0) return std::nullopt;
    if (!g_viewscreen_aabb || g_viewscreen_aabb->first != handle) {
        const assets::Model* m = resolve_model(handle);
        if (m == nullptr) return std::nullopt;
        g_viewscreen_aabb.emplace(handle, renderer::compute_model_aabb(*m));
    }
    const renderer::Aabb& box = g_viewscreen_aabb->second;
    scenegraph::Camera cam = g_bridge_camera;
    cam.aspect = static_cast<float>(fw) / static_cast<float>(fh);
    const glm::mat4 view_proj = cam.proj_matrix() * cam.view_matrix();
    std::optional<renderer::viewscreen_rtt::PixelExtent> px;
    g_world.for_each_visible_in_pass(scenegraph::Pass::Bridge,
        [&](const scenegraph::Instance& inst) {
            if (inst.model_handle != handle) return;
            const auto e = renderer::viewscreen_rtt::projected_extent_px(
                view_proj, inst.world, box.center - box.half_extents,
                box.center + box.half_extents, fw, fh);
            if (!e) return;
            if (!px) px = e;
            else px = renderer::viewscreen_rtt::PixelExtent{
                std::max(px->w, e->w), std::max(px->h, e->h)};
        });
    if (!px) return std::nullopt;
    return renderer::viewscreen_rtt::height_for_extent(*px);
}

}  // namespace

// Declared in host_globals.h: prepare_frame sizes the viewscreen RTT on main.
std::pair<int, int> dauntless::host::globals::viewscreen_rtt_size(int fw, int fh,
                                                                  double now) {
    const int vs_h = g_viewscreen_rtt_sizer.update(viewscreen_wanted_height(fw, fh), now);
    return {renderer::viewscreen_rtt::width_for_height(vs_h), vs_h};
}

// Declared in host_globals.h: the packet's settings that g_settings does not
// hold itself.
void dauntless::host::globals::finish_settings(renderer::SceneSettings& out) {
    renderer::snapshot_renderer_settings(out);
    out.dof_enabled = dauntless_dof::enabled();
    out.letterbox_covered = renderer::letterbox::covered();
    out.bridge.highlight_model = g_bridge_highlight.model;
    out.bridge.highlight_selected = g_bridge_highlight.selected;
    out.bridge.highlight_hover = g_bridge_highlight.hover;
    out.bridge.probe_origin = g_bridge_probe.origin;
    out.bridge.probe_scales = g_bridge_probe.scales;
    out.bridge.probe_tints = g_bridge_probe.tints;
    out.system_nebula = g_system_nebula_pass ? g_system_nebula_pass->draw_state()
                                             : renderer::SystemNebulaDrawState{};
}

namespace {

// Main's mirrors of the newest retired draw (render-thread spec 6.6: Python
// reads main-side data), run at the end of publish, after hand_over, from the
// copy the render side took when that draw finished (render_frame.h
// RetiredDraw; publish.h take_retired_draw), never from RenderContext:
//   - inline, Python after frame() reads this frame's draw, as it did when
//     the draw wrote these in place; threaded, hand_over returns once the
//     render thread has TAKEN this frame's packet, so the newest finished
//     draw is the previous packet's (one frame behind, spec 6.2);
//   - a JS->Python handler in the NEXT frame's pump reads the same values
//     Python read at the end of this frame;
//   - main's own writes stay authoritative: far fades are written only to
//     rocks still flagged while the tier is on (render_mirror.h), and the
//     non-finite counters only once the draw has applied main's latest
//     counter reset (a probe re-enabled after this packet was built keeps
//     its zeros until a draw has reset).
// No finished draw since the last mirror (the first threaded frame): nothing
// changes.
void mirror_retired_draw() {
    std::optional<dauntless::host::RetiredDraw> retired =
        dauntless::host::take_retired_draw();
    if (!retired) return;
    const dauntless::host::RenderStats& st = retired->stats;
    g_minor_draw_calls = st.minor_draw_calls;
    g_minor_drawn = st.minor_drawn;
    g_far_impostors = st.far_impostors;
    g_far_specks = st.far_specks;
    g_far_draw_calls = st.far_draw_calls;
    g_shadow_hull_stats = st.shadow_hull;
    g_opaque_hull_stats = st.opaque_hull;
    g_near_meshes = st.near_meshes;
    g_near_billboards = st.near_billboards;
    g_near_fading = st.near_fading;
    g_rock_specks_drawn = st.rock_specks_drawn;
    g_rock_puffs_drawn = st.rock_puffs_drawn;
    g_planet_detail_target = st.planet_detail_target;
    if (g_settings.nfprobe_counter_reset_serial == retired->nf_applied_reset_serial) {
        g_nfprobe_frames = retired->nf_frames;
        g_nfprobe_hits = retired->nf_hits;
        g_nfprobe_dumps = retired->nf_dumps;
        g_nfprobe_last_cells = std::move(retired->nf_last_cells);
    }
    dauntless::host::mirror_far_fades(g_world, retired->far_fades,
                                      g_far_flagged_keys, g_far_enabled);
}

// The frame binding (render-thread spec 6.2, 6.7; publish.h lists the
// order). Main's half runs under the main timer's "publish" scope; the draw
// runs under the render timer inside hand_over.
void publish() {
    if (!g_window || !g_pipeline || !g_submitter) {
        throw std::runtime_error("_dauntless_host: frame called before init");
    }
    // The RAII scope outlives end_frame() below (both are at function scope);
    // that is fine and intended: end_frame() force-closes any scope still
    // open, and the trailing pop() on an already-ended frame is ignored.
    renderer::FrameTimer& timer = renderer::frame_timer_main();
    timer.begin_frame();
    DAUNTLESS_FRAME_SCOPE("publish");

    // Main-side CPU work (spec 6.5): transforms, render space, attached
    // lights, minor / near rock steps, the frame's space view and its near
    // build, animation. No GL.
    dauntless::host::PreparedFrame prepared;
    {
        DAUNTLESS_FRAME_SCOPE("prepare");
        prepared = dauntless::host::prepare_frame();
    }
    // This frame's packet (spec 6.3; publish.h): everything the draw reads,
    // main's frame requests included. Built BEFORE the poll and the pump:
    // what a JS->Python handler writes there goes into the next packet.
    std::unique_ptr<renderer::FramePacket> pkt;
    {
        DAUNTLESS_FRAME_SCOPE("build_packet");
        pkt = dauntless::host::build_packet(prepared);
    }
    // The cameras' aspects as this frame draws them (the draw sets its own
    // copies): main's camera takes the framebuffer's, the bridge camera too
    // when the bridge pass draws. Before the pump, where the draw used to
    // write them, so a handler there reads this frame's.
    {
        const int fw = pkt->fb_w, fh = pkt->fb_h;
        if (fh > 0) {
            g_camera.aspect = static_cast<float>(fw) / static_cast<float>(fh);
            const auto& s = pkt->settings;
            if (!s.hologram_only_mode && s.bridge_pass_enabled && g_bridge_pass)
                g_bridge_camera.aspect = static_cast<float>(fw) / static_cast<float>(fh);
        }
    }

    // Snapshot tracked keys' current state BEFORE poll_events. The next
    // tick's Python sees the post-poll state as `now` and this pre-poll
    // state as `prev`, so any change made by this poll surfaces as a
    // rising edge. (Snapshotting AFTER poll would make now==prev for
    // every Python call, silently breaking key_pressed.)
    for (auto& [k, prev] : g_prev_key_state) {
        // Through the gate, like every other key read: a raw glfwGetKey here
        // would make prev disagree with key_pressed's gated `now`.
        prev = g_window->key_state(k);
    }
    for (auto& [b, prev] : g_prev_mouse_state) {
        prev = (glfwGetMouseButton(g_window->native_handle(), b) == GLFW_PRESS);
    }
    // GLFW poll BEFORE CEF pump: on macOS both drain from the same NSApp
    // event queue, and CefDoMessageLoopWork() consumes keyboard events
    // (we observed SPACE / digit / R presses being lost when CEF pumped
    // first). Polling GLFW first guarantees the GL window's window owner
    // gets first crack at the OS event queue; CEF then drains whatever
    // it needs for its own internal work afterward.
    {
        DAUNTLESS_FRAME_SCOPE("poll_events");
        // Counted only under the test switch, and only up to it: an int
        // bumped every frame of a long session would overflow (signed:
        // undefined).
        if (g_test_resize_at > 0 && g_publish_count < g_test_resize_at
            && ++g_publish_count == g_test_resize_at) {
            // CGL lock: none on main (ruled 2026-12-04). AppKit locks inside
            // [NSOpenGLContext update]; a render frame straddling this resize
            // may draw once at the old size (render-thread.md "CGL lock").
            int ww = 0, wh = 0;
            g_window->window_size(&ww, &wh);
            glfwSetWindowSize(g_window->native_handle(), ww + 64, wh + 36);
        }
        if (g_test_window_ops > 0 && ++g_window_ops_tick >= g_test_window_ops) {
            g_window_ops_tick = 0;
            static const char* const kNames[7] = {
                "grow", "shrink", "move", "fullscreen on", "fullscreen off",
                "iconify", "restore"};
            const int op = g_window_ops_next;
            const bool headless = std::getenv("OPEN_STBC_HOST_HEADLESS") != nullptr;
            GLFWwindow* gw = g_window->native_handle();
            bool advance = true;
            auto log_op = [&](const char* suffix) {
                g_window_ops_number = g_window_ops_number % 1000000 + 1;
                std::fprintf(stderr, "[render-test] window op %d: %s%s\n",
                             g_window_ops_number, kNames[op], suffix);
            };
            if (op == 0) g_window_ops_start_fs = g_window->is_fullscreen();
            if (headless && op >= 3) {
                log_op(" skipped (headless)");
            } else if (op <= 2 && g_window->is_fullscreen()) {
                // A resize or move of a fullscreen window changes the display mode.
                log_op(" skipped (fullscreen)");
            } else if (op == 6 && glfwGetWindowAttrib(gw, GLFW_ICONIFIED) == 0
                       && g_window_ops_restore_wait < 300) {
                // Restore only works once the iconify animation has landed.
                if (g_window_ops_restore_wait++ == 0) log_op(" deferred");
                advance = false;
                g_window_ops_tick = g_test_window_ops - 1;   // retry next publish
            } else {
                if (op == 6 && g_window_ops_restore_wait >= 300) log_op(" gave up");
                else log_op("");
                int ww = 0, wh = 0;
                g_window->window_size(&ww, &wh);
                switch (op) {
                case 0:  // CGL lock: none on main, as the test resize above
                         // (render-thread.md "CGL lock").
                    glfwSetWindowSize(gw, ww + 64, wh + 36);
                    break;
                case 1:  // CGL lock: as the grow above.
                    glfwSetWindowSize(gw, ww > 128 ? ww - 64 : ww,
                                      wh > 72 ? wh - 36 : wh);
                    break;
                case 2:  // CGL lock: none on main, as the grow.
                    {
                        int px = 0, py = 0;
                        glfwGetWindowPos(gw, &px, &py);
                        glfwSetWindowPos(gw, px + 24 * g_window_ops_move_dir,
                                         py + 16 * g_window_ops_move_dir);
                        g_window_ops_move_dir = -g_window_ops_move_dir;
                    }
                    break;
                case 3:
                case 4:
                    // Window::set_fullscreen (glfwSetWindowMonitor), the same
                    // path the set_fullscreen binding takes, with the swap
                    // interval re-applied through the next packet. CGL lock:
                    // none on main, as the grow.
                    g_window->set_fullscreen(op == 3);
                    if (g_swap_interval >= 0)
                        g_frame_requests.swap_interval = g_swap_interval;
                    break;
                case 5:  // CGL lock: none on main, as the grow.
                    glfwIconifyWindow(gw);
                    break;
                case 6:  // CGL lock: as the iconify above.
                    glfwRestoreWindow(gw);
                    g_window_ops_restore_wait = 0;
                    // End of the cycle: leave the window as the cycle found it.
                    if (g_window->is_fullscreen() != g_window_ops_start_fs) {
                        // Window::set_fullscreen, as op 3/4.
                        g_window->set_fullscreen(g_window_ops_start_fs);
                        if (g_swap_interval >= 0)
                            g_frame_requests.swap_interval = g_swap_interval;
                    }
                    break;
                }
            }
            if (advance) g_window_ops_next = (g_window_ops_next + 1) % 7;
        }
        // CGL lock: not held over the poll (ruled 2026-12-04), so main waits
        // for the draw only inside AppKit's [NSOpenGLContext update], which
        // takes it itself. A mouse-drag resize runs in here; whether its
        // one-frame size race shows is Monday's live check
        // (render-thread.md "CGL lock").
        g_window->poll_events();
    }
    {
        // Pump CEF's message loop (may deliver OnPaint synchronously into
        // the paint buffers' write buffer; JS->Python handlers run here,
        // on main, with no draw settings installed). Runs AFTER poll_events
        // to avoid stealing keyboard events from GLFW (see above). The
        // scope is entered without CEF too, so main's rows are the same in
        // every build.
        DAUNTLESS_FRAME_SCOPE("cef.pump");
#ifdef DAUNTLESS_ENABLE_CEF
        dauntless::ui_cef::pump();
#endif
    }
#ifdef DAUNTLESS_ENABLE_CEF
    // The newest painted bitmap, this pump's paints included (spec 6.7): the
    // draw uploads it, then hand_over releases the buffer.
    pkt->cef = dauntless::ui_cef::take_frame();
#endif
    // The fixed test clock (DAUNTLESS_FIXED_CLOCK_STEP) steps once per
    // published packet; the real clock ignores this. The packet carries the
    // clock as it stands now, which the phaser scroll read live when the
    // draw ran here.
    renderer::advance_render_clock();
    pkt->draw_now = renderer::render_now();
    {
        DAUNTLESS_FRAME_SCOPE("hand_over");
        dauntless::host::hand_over(std::move(pkt));
    }
    mirror_retired_draw();
    timer.end_frame();
}

// A fire-and-forget write to a render-owned pass from main (render_call
// without the wait): the job holds its values by copy and runs on the render
// side -- at once when this thread is the render thread (inline mode, or
// before any render thread exists), else at the render thread's next
// GPU-queue drain. A job reaches its pass through g_render_ctx
// when it RUNS, so one that outlives the pass finds none and does nothing.
template <class F>
void render_post(F&& job) {
    if (renderer::on_render_thread()) job();
    else renderer::gpu_queue().push(std::forward<F>(job));
}

// The profiler bindings' readings by thread name (render-thread spec 6.9):
// "main" (publish) or "render" (the draw). FrameTimer is not thread-safe, so
// main never reads the render timer while a render thread runs: it reads the
// copy the thread took at the end of its last frame (publish.h
// render_timer_view), and changes it through render_timer_request.
renderer::FrameTimerView profiler_view(const std::string& thread) {
    if (thread == "main") return renderer::frame_timer_main().view();
    if (thread == "render") return dauntless::host::render_timer_view();
    throw py::value_error("profiler: thread must be \"main\" or \"render\", not \""
                          + thread + "\"");
}

// Re-derive the resolved ambient gradient from whatever directionals
// g_lighting currently holds. Called from set_lighting (once per frame,
// after the directionals are populated) and from the two knob setters so
// a change bites on the next frame rather than waiting for Python's next
// lighting push.
void resolve_ambient_gradient() {
    const renderer::AmbientGradient ag = renderer::ambient_gradient_from_lights(
        g_lighting.directional_dir_ws, g_lighting.directional_color,
        g_lighting.directional_count, dauntless_ambient_gradient::strength());
    g_lighting.ambient_dir_ws   = ag.dir_ws;
    g_lighting.ambient_gradient = ag.strength;
}

}  // namespace

// The renderer's per-frame VFX lists, for the native VFX feeds
// (vfx_bindings.h; Stage 9+10 Task D2).
namespace dauntless::host::vfx {
std::vector<renderer::HitVfxDescriptor>& sink_hit_vfx() { return g_hit_vfx; }
std::vector<renderer::ShockwaveDescriptor>& sink_shockwaves() { return g_shockwaves; }
std::vector<renderer::WarpInFlashDescriptor>& sink_warp_in_flashes() {
    return g_warp_in_flashes;
}
renderer::WarpInFlashParams& sink_warp_in_flash_params() {
    return g_warp_in_flash_params;
}
}  // namespace dauntless::host::vfx

// The renderer's particle-emitter list, for the native particle feed
// (particle_records.h; Stage 9+10 Task D3).
namespace dauntless::host::particles {
std::vector<renderer::ParticleEmitterDescriptor>& sink_particle_emitters() {
    return g_particle_emitters;
}
}  // namespace dauntless::host::particles

// Toggle for the opaque-pass Fresnel rim term. Defined in frame.cc.
namespace dauntless_rim {
    void set_enabled(bool v);  // defined in frame.cc
}
// dauntless_shadows is forward-declared earlier (before frame()).
// Normal mapping controls. Defined in frame.cc.
namespace dauntless_normal_map {
    void set_enabled(bool v);
    void set_strength(float v);
    void set_flip_green(bool v);
}
// SPIKE (damage redesign): hull-plating layer params. Defined in frame.cc.
namespace dauntless_plating {
    extern float g_params[renderer::plating::kParamCount];
    const float* param_defaults();  // kParamCount shipped values, never written
}

// Surface tear that first crosses the breach wear pushes ONE BreachEvent
// (venting + debris readers); Internal blasts already call breach_burst.
static std::uint64_t next_breach_seed() {
    static std::uint64_t s_counter = 0;
    return ++s_counter * 6364136223846793005ull;
}
// The record is in its node's REST frame; `rest_to_posed` (the inverse of
// that node's rest fix, identity for the body) puts the event back where the
// part is DRAWN now: venting is placed through the instance world, i.e. in the
// posed body frame. The event does not follow the part afterwards. The molten
// rim does: it is drawn from the record's node and REST centre, which the
// event carries too (BreachEvent::node / center_rest).
static void vent_on_breach_crossing(scenegraph::Instance& inst,
                                    const scenegraph::HullDamageAddResult& r,
                                    std::uint32_t kind, const glm::mat4& rest_to_posed) {
    if (kind != 1u || r.index < 0) return;
    const float breach = dauntless_plating::g_params[16];
    if (!(r.wear_before < breach && breach <= r.wear_after)) return;
    const auto& rec = inst.hull_damage.get().records()[static_cast<std::size_t>(r.index)];
    inst.breach_events.push(glm::vec3(rest_to_posed * glm::vec4(rec.centre_body, 1.0f)),
                            0.5f * rec.reach,
                            glm::mat3(rest_to_posed) * rec.normal_body,
                            g_decal_game_time, next_breach_seed(),
                            rec.node, rec.centre_body);
}

// The node a wear hit is recorded on, and the map from the POSED body frame
// into that node's REST frame (layered damage phase 4 §2.1), found by
// GEOMETRY (renderer::attribute_to_rest_frame: the nearest rest triangle
// under each part's rest correction). An unposed instance (no node
// overrides) that is not rigged is the body with no work at all. `rest_frame`
// -- a point the writer already holds in the rest frame (authored DamageTool
// volumes) -- and any point on a RIGGED instance at the identity pose are
// attributed in REST space (renderer::attribute_rest_point: the nearest rest
// triangle's own node) and never converted. On a rigged instance in a
// partial pose, a hit on a chain with no override also takes its triangle's
// own node (Ruling 7).
struct WearNode {
    int       node = -1;
    glm::mat4 to_rest{1.0f};
    glm::mat4 to_posed{1.0f};
};
// `posed_point`: the body-frame point as given (rest-frame when rest_frame).
static WearNode wear_node_for(const scenegraph::Instance& inst, const glm::vec3& posed_point,
                              bool rest_frame) {
    WearNode w;
    // Unposed and unrigged: the body, with no work at all.
    if (!rest_frame && inst.node_overrides.empty() && !inst.rigged) return w;
    const assets::Model* m = resolve_model(inst.model_handle);
    if (m == nullptr) return w;
    // A rigged hull at the identity pose (no overrides): posed == rest, so
    // the rest-space answer is exact -- and it keeps the hit on its part's
    // own node for when the part swings later.
    if (rest_frame || inst.node_overrides.empty()) {
        w.node = renderer::attribute_rest_point(*m, inst.node_overrides, posed_point).node;
        return w;                                // identity both ways
    }
    const renderer::RestAttribution a =
        renderer::attribute_to_rest_frame(*m, inst.node_overrides, posed_point);
    // A rigged hull in a PARTIAL pose (Ruling 7): a hit on a part whose chain
    // has no override right now (owner -1, so posed == rest there and to_rest
    // is identity) is filed on the struck triangle's own node, exactly as at
    // the identity pose above, so it stays on the part when the part swings.
    // An unrigged (SPV-posed) hull keeps the body.
    w.node = (a.node < 0 && inst.rigged) ? a.own_node : a.node;
    w.to_rest = a.to_rest;
    w.to_posed = glm::inverse(a.to_rest);
    return w;
}



/// The dict -> (profile, look) parse shared by set_system_nebula_profile,
/// system_nebula_prebuild and system_nebula_prebuilt, so all three key the
/// table cache identically. Throws ValueError on mismatched rows.
static std::pair<renderer::atmosphere::RadialProfile,
                 renderer::atmosphere::LookParams>
parse_system_nebula_profile(const py::dict& d) {
    renderer::atmosphere::RadialProfile p;
    p.r = d["r"].cast<std::vector<float>>();
    p.nebula = d["nebula"].cast<std::vector<float>>();
    if (p.r.empty() || p.r.size() != p.nebula.size())
        throw py::value_error(
            "system nebula profile: 'r' and 'nebula' must be "
            "non-empty and the same length");
    p.k_sys = d["k_sys"].cast<float>();
    p.star_radius = d["star_radius"].cast<float>();
    auto rgb3 = [&](const char* key) {
        auto t = d[key].cast<std::tuple<float, float, float>>();
        return glm::vec3(std::get<0>(t), std::get<1>(t), std::get<2>(t));
    };
    p.cloud_rgb = rgb3("cloud_rgb");
    p.star_rgb = rgb3("star_rgb");
    renderer::atmosphere::LookParams look;
    if (d.contains("g"))       look.g = d["g"].cast<float>();
    if (d.contains("floor"))   look.floor = d["floor"].cast<float>();
    if (d.contains("scatter")) look.scatter = d["scatter"].cast<float>();
    if (d.contains("far_gu"))  look.far_gu = d["far_gu"].cast<float>();
    return {std::move(p), look};
}

static renderer::PhaserBeamDescriptor beam_from_dict(const py::dict& d) {
    renderer::PhaserBeamDescriptor b;
    auto e = d["emitter"].cast<std::tuple<float, float, float>>();
    auto t = d["target"].cast<std::tuple<float, float, float>>();
    auto c = d["color"].cast<std::tuple<float, float, float, float>>();
    b.emitter_world = {std::get<0>(e), std::get<1>(e), std::get<2>(e)};
    b.target_world  = {std::get<0>(t), std::get<1>(t), std::get<2>(t)};
    b.color         = {std::get<0>(c), std::get<1>(c), std::get<2>(c), std::get<3>(c)};
    b.width         = d["width"].cast<float>();
    b.u_tiles       = d.contains("u_tiles") ? d["u_tiles"].cast<float>() : 1.0f;
    b.num_sides        = d.contains("num_sides")        ? d["num_sides"].cast<int>()          : 6;
    b.taper_radius     = d.contains("taper_radius")     ? d["taper_radius"].cast<float>()     : 0.01f;
    b.taper_ratio      = d.contains("taper_ratio")      ? d["taper_ratio"].cast<float>()      : 0.25f;
    b.taper_min_length = d.contains("taper_min_length") ? d["taper_min_length"].cast<float>() : 5.0f;
    b.taper_max_length = d.contains("taper_max_length") ? d["taper_max_length"].cast<float>() : 30.0f;
    b.perimeter_tile   = d.contains("perimeter_tile")   ? d["perimeter_tile"].cast<float>()   : 1.0f;
    b.texture_speed    = d.contains("texture_speed")    ? d["texture_speed"].cast<float>()    : 0.0f;
    b.end_width_scale  = d.contains("end_width_scale")  ? d["end_width_scale"].cast<float>()  : 1.0f;
    return b;
}

// One 20-tuple per descriptor (test oracle for the native beam feed): every
// float is the float32 widened to a Python float, so the value is exact.
static py::list beams_debug(const std::vector<renderer::PhaserBeamDescriptor>& v) {
    py::list out;
    for (const auto& b : v)
        out.append(py::make_tuple(
            b.emitter_world.x, b.emitter_world.y, b.emitter_world.z,
            b.target_world.x, b.target_world.y, b.target_world.z,
            b.color.r, b.color.g, b.color.b, b.color.a,
            b.width, b.u_tiles, b.num_sides, b.taper_radius, b.taper_ratio,
            b.taper_min_length, b.taper_max_length, b.perimeter_tile,
            b.texture_speed, b.end_width_scale));
    return out;
}

// The bodies of the set_glow_region_dim / _gain / _impulse bindings, shared
// with the native glow controller (render_feed_glow_update) so the two
// cannot drift. A stale id, an out-of-range or inactive region: no-op.
static scenegraph::Instance::GlowRegion* live_glow_region(scenegraph::InstanceId id,
                                                     int region_index) {
    auto* inst = g_world.get(id);
    if (inst == nullptr) return nullptr;
    if (region_index < 0 ||
        region_index >= static_cast<int>(inst->glow_regions.size()))
        return nullptr;
    auto& n = inst->glow_regions[static_cast<std::size_t>(region_index)];
    return n.active ? &n : nullptr;
}

static glm::vec3 glow_gate_axis(float x, float y, float z) {
    // Gate axis is a direction (model space) -- normalize, no scale.
    const glm::vec3 a(x, y, z);
    const float len = glm::length(a);
    return (len > 1e-6f) ? (a / len) : glm::vec3(0.0f);
}

static void apply_glow_dim(scenegraph::InstanceId id, int region_index,
                           float dim_target, float disable_time,
                           float flicker) {
    auto* n = live_glow_region(id, region_index);
    if (n == nullptr) return;
    n->dim_target = dim_target;
    n->disable_time = disable_time;
    n->flicker = flicker;
}

static void apply_glow_gain(scenegraph::InstanceId id, int region_index,
                            float gain,
                            std::tuple<float, float, float> gate_axis) {
    auto* n = live_glow_region(id, region_index);
    if (n == nullptr) return;
    n->gain = gain;
    n->impulse = false;   // a plain gain (warp regions) wins
    n->gain_axis = glow_gate_axis(std::get<0>(gate_axis),
                                  std::get<1>(gate_axis),
                                  std::get<2>(gate_axis));
}

static void apply_glow_impulse(scenegraph::InstanceId id, int region_index,
                               float start_frac, float target_frac, float t0,
                               bool powered,
                               std::tuple<float, float, float> gate_axis) {
    auto* n = live_glow_region(id, region_index);
    if (n == nullptr) return;
    n->impulse = true;
    n->imp_start = start_frac;
    n->imp_target = target_frac;
    n->imp_t0 = t0;
    n->imp_powered = powered;
    n->gain_axis = glow_gate_axis(std::get<0>(gate_axis),
                                  std::get<1>(gate_axis),
                                  std::get<2>(gate_axis));
}

// Apply the glow controller's ops (render_feed.h render_feed_glow_update)
// through the bindings' own bodies, narrowing each double as pybind narrows
// Python's float arguments. `log`, a list or None: one tuple per op, in
// engine.renderer's argument order (the differential's record).
void apply_glow_ops(const std::vector<dauntless::combat::GlowOp>& ops,
                    const std::vector<scenegraph::InstanceId>& ids,
                    const std::vector<py::handle>& objs,
                    const py::object& log) {
    namespace cb = dauntless::combat;
    const bool record = !log.is_none();
    const cb::GlowTwins tw = cb::glow_twins();
    const auto axis = [](const cb::Vec3& v) {
        return std::make_tuple(static_cast<float>(v[0]),
                               static_cast<float>(v[1]),
                               static_cast<float>(v[2]));
    };
    const auto axis_py = [](const cb::Vec3& v) {
        return py::make_tuple(v[0], v[1], v[2]);
    };
    for (const cb::GlowOp& op : ops) {
        const scenegraph::InstanceId id = ids[op.row];
        const py::handle obj = objs[op.row];
        switch (op.kind) {
        case cb::GlowOpKind::Dim:
            apply_glow_dim(id, op.idx, static_cast<float>(op.a),
                           static_cast<float>(op.b), static_cast<float>(op.c));
            if (record)
                log.attr("append")(py::make_tuple("glow_dim", obj, op.idx,
                                                  op.a, op.b, op.c));
            break;
        case cb::GlowOpKind::Impulse:
            apply_glow_impulse(id, op.idx, static_cast<float>(op.a),
                               static_cast<float>(op.b),
                               static_cast<float>(op.c), op.powered,
                               axis(tw.impulse_aft_axis));
            if (record)
                log.attr("append")(py::make_tuple(
                    "glow_impulse", obj, op.idx, op.a, op.b, op.c, op.powered,
                    axis_py(tw.impulse_aft_axis)));
            break;
        case cb::GlowOpKind::Gain:
            apply_glow_gain(id, op.idx, static_cast<float>(op.a),
                            axis(tw.warp_whole_axis));
            if (record)
                log.attr("append")(py::make_tuple(
                    "glow_gain", obj, op.idx, op.a,
                    axis_py(tw.warp_whole_axis)));
            break;
        }
    }
}

// Apply the ship render feed's ops (render_feed.h render_feed_ships /
// render_feed_interp_mode) to the renderer, through the same bodies as the
// set_emissive_scale / set_instance_sim_source / interp_snap / interp_track
// / interp_set_live bindings. ids[op.row] is the instance, objs[op.row] its
// Python iid; `log` (a list, or None in production) gets one tuple per op.
void apply_ship_ops(const std::vector<dauntless::combat::ShipOp>& ops,
                    const std::vector<scenegraph::InstanceId>& ids,
                    const std::vector<py::handle>& objs,
                    const py::object& log) {
    namespace cb = dauntless::combat;
    const bool record = !log.is_none();
    for (const cb::ShipOp& op : ops) {
        const scenegraph::InstanceId id = ids[op.row];
        const py::handle obj = objs[op.row];
        switch (op.kind) {
        case cb::ShipOpKind::Emissive:
            // set_emissive_scale's float parameter.
            g_world.set_emissive_scale(id, static_cast<float>(op.value));
            if (record)
                log.attr("append")(py::make_tuple("emissive", obj, op.value));
            break;
        case cb::ShipOpKind::SimSource:
            // host_io.set_instance_sim_source's int(index), int(generation)
            // into the binding's int / uint32.
            apply_sim_source(id, static_cast<int>(op.index),
                             static_cast<std::uint32_t>(op.generation),
                             op.value,
                             glm::dvec3(op.off[0], op.off[1], op.off[2]));
            if (record)
                log.attr("append")(py::make_tuple(
                    "sim_source", obj, op.index, op.generation, op.value,
                    py::make_tuple(op.off[0], op.off[1], op.off[2])));
            break;
        case cb::ShipOpKind::Snap:
            apply_interp_snap(id);
            if (record) log.attr("append")(py::make_tuple("snap", obj));
            break;
        case cb::ShipOpKind::Track:
            apply_interp_track(id, true, true);
            if (record)
                log.attr("append")(py::make_tuple("track", obj, true));
            break;
        case cb::ShipOpKind::Live:
            if (auto* inst = g_world.get(id)) inst->interp_live = op.live;
            if (record)
                log.attr("append")(py::make_tuple("live", obj, op.live));
            break;
        }
    }
}

// One set_dynamic_lights dict, parsed (shared by set_dynamic_lights and
// set_dynamic_lights_budgeted, so the two cannot drift).
renderer::DynamicLightDescriptor dynamic_light_from_dict(const py::dict& d) {
    renderer::DynamicLightDescriptor l;
    auto pos = d["position"].cast<std::tuple<float, float, float>>();
    l.pos_a = {std::get<0>(pos), std::get<1>(pos), std::get<2>(pos)};
    // position_b and instance_id are the two optional keys
    // parsed unconditionally here: a point light is a
    // degenerate segment (pos_b == pos_a), so absent/None both
    // collapse to that same default rather than raising.
    if (d.contains("position_b") && !d["position_b"].is_none()) {
        auto pos_b = d["position_b"].cast<std::tuple<float, float, float>>();
        l.pos_b = {std::get<0>(pos_b), std::get<1>(pos_b), std::get<2>(pos_b)};
    } else {
        l.pos_b = l.pos_a;
    }
    auto c = d["color"].cast<std::tuple<float, float, float>>();
    l.color = {std::get<0>(c), std::get<1>(c), std::get<2>(c)};
    l.radius    = d["radius"].cast<float>();
    l.intensity = d["intensity"].cast<float>();
    // Optional cone keys (default: not a cone). Point/strip omit all.
    if (d.contains("direction") && !d["direction"].is_none()) {
        auto dir = d["direction"].cast<std::tuple<float, float, float>>();
        l.direction = {std::get<0>(dir), std::get<1>(dir), std::get<2>(dir)};
    }
    if (d.contains("up") && !d["up"].is_none()) {
        auto up = d["up"].cast<std::tuple<float, float, float>>();
        l.up = {std::get<0>(up), std::get<1>(up), std::get<2>(up)};
    }
    if (d.contains("spot_tan_x") && !d["spot_tan_x"].is_none()) {
        l.spot_tan_x = d["spot_tan_x"].cast<float>();
    }
    if (d.contains("spot_tan_y") && !d["spot_tan_y"].is_none()) {
        l.spot_tan_y = d["spot_tan_y"].cast<float>();
    }
    // Optional attachment (second optional key after position_b).
    // Set => the geometry above is BODY-frame and frame()
    // resolves it through inst->world after the store sweep.
    // Absent/None => world-space, byte-identical to before.
    if (d.contains("instance_id") && !d["instance_id"].is_none())
        l.instance_id = d["instance_id"].cast<scenegraph::InstanceId>();
    return l;
}

// Test oracle for the native torpedo feed: one tuple per TorpedoDescriptor,
// every field in struct order (23), strings as str, floats float32 widened.
static py::list torpedoes_debug_rows(const std::vector<renderer::TorpedoDescriptor>& v) {
    auto v3 = [](const glm::vec3& a) { return py::make_tuple(a.x, a.y, a.z); };
    auto v4 = [](const glm::vec4& a) { return py::make_tuple(a.x, a.y, a.z, a.w); };
    py::list out;
    for (const auto& t : v)
        out.append(py::make_tuple(
            v3(t.world_pos), t.core_texture, v4(t.core_color),
            t.core_size_a, t.core_size_b,
            t.glow_texture, v4(t.glow_color),
            t.glow_size_a, t.glow_size_b, t.glow_size_c,
            t.flares_texture, v4(t.flares_color), t.num_flares,
            t.flares_size_a, t.flares_size_b, t.age, t.id, t.is_disruptor,
            v3(t.forward), v4(t.shell_color), v4(t.bolt_core_color),
            t.bolt_length, t.bolt_width));
    return out;
}

// Same for DynamicLightDescriptor (11 entries, struct order; the
// instance id as index, generation).
static py::list dynamic_lights_debug_rows(const std::vector<renderer::DynamicLightDescriptor>& v) {
    py::list out;
    for (const auto& l : v)
        out.append(py::make_tuple(
            py::make_tuple(l.pos_a.x, l.pos_a.y, l.pos_a.z),
            py::make_tuple(l.pos_b.x, l.pos_b.y, l.pos_b.z),
            py::make_tuple(l.color.x, l.color.y, l.color.z),
            l.radius, l.intensity,
            py::make_tuple(l.direction.x, l.direction.y, l.direction.z),
            l.spot_tan_x,
            py::make_tuple(l.up.x, l.up.y, l.up.z),
            l.spot_tan_y, l.instance_id.index, l.instance_id.generation));
    return out;
}

// Parse-only: extract the embedded set camera (frustum + world transform)
// from a NIF without any GL context or asset-cache entry. Feeds
// MissionLib.SetupBridgeSet's embedded-camera path via ModelManager.CloneCamera.
static py::object parse_set_camera_impl(const std::string& nif_abs_path) {
    std::filesystem::path path = nif_abs_path;
    if (!std::filesystem::exists(path)) return py::none();
    nif::File f;
    try {
        f = nif::load(path);
    } catch (const std::exception&) {
        return py::none();
    }
    auto cam = nif::find_first_camera(f);
    if (!cam.has_value()) return py::none();
    py::dict d;
    d["position"] = py::make_tuple(cam->position[0], cam->position[1],
                                   cam->position[2]);
    d["rotation"] = py::make_tuple(
        cam->rotation[0], cam->rotation[1], cam->rotation[2],
        cam->rotation[3], cam->rotation[4], cam->rotation[5],
        cam->rotation[6], cam->rotation[7], cam->rotation[8]);
    d["frustum"] = py::make_tuple(cam->frustum[0], cam->frustum[1],
                                  cam->frustum[2], cam->frustum[3]);
    d["near"] = cam->near_distance;
    d["far"] = cam->far_distance;
    return d;
}

namespace {

/// Block-array index whose `file.block_ids` entry equals `link_id`, or
/// npos. Mirrors mesh_fix.cc's local index_of (not exported); nif_shapes
/// needs its own copy to resolve property/image links.
std::size_t nif_shapes_index_of(const nif::File& file, std::uint32_t link_id) {
    for (std::size_t i = 0; i < file.block_ids.size(); ++i)
        if (file.block_ids[i] == link_id) return i;
    return std::string::npos;
}

/// The part of `path` after the last '/' or '\\'.
std::string nif_shapes_basename(const std::string& path) {
    auto pos = path.find_last_of("/\\");
    return pos == std::string::npos ? path : path.substr(pos + 1);
}

/// Block-array index of the NiNode whose child_links resolves to `idx`, or
/// npos if `idx` is unparented. Mirrors mesh_fix.cc's local parent_of (not
/// exported); nif_shapes needs its own copy for the ancestor texture walk.
std::size_t nif_shapes_parent_of(const nif::File& file, std::size_t idx) {
    for (std::size_t i = 0; i < file.blocks.size(); ++i) {
        const auto* node = std::get_if<nif::NiNode>(&file.blocks[i]);
        if (!node) continue;
        for (std::uint32_t link : node->child_links)
            if (nif_shapes_index_of(file, link) == idx) return i;
    }
    return std::string::npos;
}

/// Append the basename of the NiImage `img_link` resolves to, if any, to
/// `out` -- only for external (on-disk) images; embedded images have no
/// filename to report.
void nif_shapes_collect_image(const nif::File& file, std::uint32_t img_link,
                               std::vector<std::string>* out) {
    std::size_t idx = nif_shapes_index_of(file, img_link);
    if (idx == std::string::npos || idx >= file.blocks.size()) return;
    const auto* img = std::get_if<nif::NiImage>(&file.blocks[idx]);
    if (!img || img->use_external == 0 || img->file_name.empty()) return;
    out->push_back(nif_shapes_basename(img->file_name));
}


/// The NiImage link `tp` draws as its static Base: its own image_link, or --
/// when that is 0 and its controller is a NiFlipController (BC's stock
/// EBridge authoring, and the mesh-fix flipbook op) -- the controller's
/// source 0, mirroring model_build.cc's flip_image_override_for_prop.
std::uint32_t nif_shapes_property_image(const nif::File& file,
                                        const nif::NiTextureProperty& tp) {
    if (tp.image_link != 0 || tp.obj.controller_link == 0) return tp.image_link;
    std::size_t idx = nif_shapes_index_of(file, tp.obj.controller_link);
    if (idx == std::string::npos || idx >= file.blocks.size()) return 0;
    const auto* ctrl = std::get_if<nif::NiFlipController>(&file.blocks[idx]);
    return ctrl && !ctrl->image_links.empty() ? ctrl->image_links[0] : 0;
}

/// The loader's own parse + fix path, in memory (shared by nif_shapes and
/// set_smoothing_report). None-equivalent: returns false when the file is
/// missing or unparsable; throws on a fix parse failure or refusal.
bool load_nif_with_fix(const std::string& nif_abs_path,
                       const std::optional<std::string>& fix_json, nif::File* out) {
    std::filesystem::path path = nif_abs_path;
    if (!std::filesystem::exists(path)) return false;
    try {
        *out = nif::load(path);
    } catch (const std::exception&) {
        return false;
    }
    if (fix_json) {
        std::string err;
        auto fix = assets::parse_mesh_fix(*fix_json, &err);
        if (!fix) throw std::runtime_error("mesh fix parse failed: " + err);
        err = assets::apply_mesh_fix(*out, *fix);
        if (!err.empty()) throw std::runtime_error("mesh fix refused: " + err);
    }
    return true;
}

}  // namespace

static py::object set_smoothing_report_impl(const std::string& nif_abs_path,
                                            const std::string& fix_json) {
    nif::File f;
    if (!load_nif_with_fix(nif_abs_path, fix_json, &f)) return py::none();
    py::list out;
    for (const auto& r : assets::probe_smoothing(f)) {
        py::dict d;
        d["block"] = r.block;
        d["a"] = r.a;
        d["b"] = r.b;
        d["found"] = r.found;
        d["joined_a"] = r.joined_a;
        d["joined_b"] = r.joined_b;
        out.append(std::move(d));
    }
    return std::move(out);
}

// Read-only geometry dump for the mesh-fix generator (tools/gen_mesh_fixes.py):
// one dict per NiTriShape, in block order, with world-space vertices/normals,
// UV set 0, triangles, texture basenames and the hidden flag. Parse-only, no
// GL context, and applies no mesh fix -- callers see the raw stock geometry.
static py::object nif_shapes_impl(const std::string& nif_abs_path,
                                  const std::optional<std::string>& fix_json) {
    nif::File f;
    // The loader's own path (AssetCache::load), in memory: lets the
    // shape-diff tool verify a fix before it is written.
    if (!load_nif_with_fix(nif_abs_path, fix_json, &f)) return py::none();

    py::list out;
    for (std::size_t i = 0; i < f.blocks.size(); ++i) {
        const auto* shape = std::get_if<nif::NiTriShape>(&f.blocks[i]);
        if (!shape) continue;

        py::dict d;
        d["block"] = static_cast<int>(i);
        d["name"] = shape->av.obj.name;
        d["added"] = std::binary_search(f.added_shape_blocks.begin(),
                                        f.added_shape_blocks.end(),
                                        static_cast<std::uint32_t>(i));

        std::vector<std::string> textures;
        for (std::uint32_t link : shape->av.property_links) {
            std::size_t idx = nif_shapes_index_of(f, link);
            if (idx == std::string::npos || idx >= f.blocks.size()) continue;
            const auto& b = f.blocks[idx];
            if (const auto* tp = std::get_if<nif::NiTextureProperty>(&b)) {
                nif_shapes_collect_image(f, nif_shapes_property_image(f, *tp), &textures);
            } else if (const auto* mtp = std::get_if<nif::NiMultiTextureProperty>(&b)) {
                for (const auto& elem : mtp->elements) {
                    if (elem.has_image) nif_shapes_collect_image(f, elem.image_link, &textures);
                }
            }
        }
        // DBridge's NiTextureProperty sits on an ancestor NiNode, inherited
        // rather than owned by the shape (final-review F1). Mirror the
        // renderer's own ancestor walk (model_build.cc:gather_material_inputs):
        // walk up, nearest ancestor with any texture wins. Never touches
        // `textures` when the shape already has its own (gen_mesh_fixes.py's
        // "ID" lookup and its drift test depend on that).
        if (textures.empty()) {
            std::size_t cur = i;
            while (true) {
                const std::size_t parent_idx = nif_shapes_parent_of(f, cur);
                if (parent_idx == std::string::npos || parent_idx >= f.blocks.size()) break;
                const auto* parent_node = std::get_if<nif::NiNode>(&f.blocks[parent_idx]);
                if (!parent_node) break;
                std::vector<std::string> ancestor_textures;
                for (std::uint32_t link : parent_node->av.property_links) {
                    std::size_t idx = nif_shapes_index_of(f, link);
                    if (idx == std::string::npos || idx >= f.blocks.size()) continue;
                    const auto& b = f.blocks[idx];
                    if (const auto* tp = std::get_if<nif::NiTextureProperty>(&b)) {
                        nif_shapes_collect_image(f, nif_shapes_property_image(f, *tp), &ancestor_textures);
                    } else if (const auto* mtp = std::get_if<nif::NiMultiTextureProperty>(&b)) {
                        for (const auto& elem : mtp->elements) {
                            if (elem.has_image) nif_shapes_collect_image(f, elem.image_link, &ancestor_textures);
                        }
                    }
                }
                if (!ancestor_textures.empty()) { textures = std::move(ancestor_textures); break; }
                cur = parent_idx;
            }
        }
        d["textures"] = textures;

        const nif::NiTriShapeData* data = nullptr;
        std::size_t data_idx = nif_shapes_index_of(f, shape->data_link);
        if (data_idx != std::string::npos && data_idx < f.blocks.size())
            data = std::get_if<nif::NiTriShapeData>(&f.blocks[data_idx]);

        // Parent NiNode name (label only; identity is the block index).
        std::string parent_name;
        for (std::size_t p = 0; p < f.blocks.size() && parent_name.empty(); ++p) {
            const auto* node = std::get_if<nif::NiNode>(&f.blocks[p]);
            if (!node) continue;
            for (std::uint32_t link : node->child_links)
                if (nif_shapes_index_of(f, link) == i) { parent_name = node->av.obj.name; break; }
        }
        d["parent"] = parent_name;
        d["data_block"] = (data_idx != std::string::npos && data_idx < f.blocks.size())
                              ? static_cast<int>(data_idx) : -1;
        {
            const glm::mat4 w = assets::nif_block_world(f, i);
            py::list wl;
            for (int c = 0; c < 4; ++c)
                for (int r = 0; r < 4; ++r) wl.append(w[c][r]);
            d["world"] = wl;
        }

        py::list vertices, normals, uvs, triangles, colors, uvs1;
        if (data) {
            const glm::mat4 world = assets::nif_block_world(f, i);
            const glm::mat3 normal_mat = glm::mat3(world);
            for (const auto& v : data->vertices) {
                const glm::vec4 wp = world * glm::vec4(v.x, v.y, v.z, 1.0f);
                vertices.append(py::make_tuple(wp.x, wp.y, wp.z));
            }
            for (const auto& n : data->normals) {
                const glm::vec3 wn = glm::normalize(normal_mat * glm::vec3(n.x, n.y, n.z));
                normals.append(py::make_tuple(wn.x, wn.y, wn.z));
            }
            if (!data->uv_sets.empty()) {
                for (const auto& uv : data->uv_sets[0]) {
                    uvs.append(py::make_tuple(uv.u, uv.v));
                }
            }
            for (const auto& t : data->triangles) {
                triangles.append(py::make_tuple(t[0], t[1], t[2]));
            }
            if (data->has_vertex_colors) {
                for (const auto& c : data->vertex_colors)
                    colors.append(py::make_tuple(c.r, c.g, c.b, c.a));
            }
            if (data->uv_sets.size() >= 2) {
                for (const auto& uv : data->uv_sets[1]) uvs1.append(py::make_tuple(uv.u, uv.v));
            }
        }
        d["vertices"] = vertices;
        d["normals"] = normals;
        d["uvs"] = uvs;
        d["triangles"] = triangles;
        d["colors"] = colors;
        d["uvs1"] = uvs1;
        d["hidden"] = (shape->av.flags & 0x0001u) != 0;

        out.append(d);
    }
    return out;
}

// Block count of the unmodified file (an added shape k lands at N+2k, N+2k+1).
py::object nif_block_count_impl(const std::string& nif_abs_path) {
    nif::File f;
    if (!load_nif_with_fix(nif_abs_path, std::nullopt, &f)) return py::none();
    return py::int_(f.blocks.size());
}

// ── Minor rocks: Python <-> renderer::minors conversions ───────────────────
namespace {

namespace mr = renderer::minors;

std::uint64_t minor_instance_key(const scenegraph::InstanceId& id) {
    return (static_cast<std::uint64_t>(id.index) << 32) | id.generation;
}

glm::vec3 vec3_of(const py::handle& o) {
    const auto t = o.cast<std::tuple<float, float, float>>();
    return {std::get<0>(t), std::get<1>(t), std::get<2>(t)};
}
glm::dvec3 dvec3_of(const py::handle& o) {
    const auto t = o.cast<std::tuple<double, double, double>>();
    return {std::get<0>(t), std::get<1>(t), std::get<2>(t)};
}
glm::mat4 mat4_of(const std::vector<float>& m16, const char* what) {
    if (m16.size() != 16)
        throw std::runtime_error(std::string(what) + ": need 16 floats (column-major)");
    return glm::make_mat4(m16.data());
}

// A float32 dial as the Python float it was written as: the shortest decimal
// that round-trips to the same float (0.05f -> 0.05, not 0.05000000074505806),
// so dials() compares equal to engine/rocks/minor_dials.py's DEFAULTS.
double py_float(float v) {
    char buf[32];
    for (int prec = 6; prec <= 9; ++prec) {
        std::snprintf(buf, sizeof buf, "%.*g", prec, static_cast<double>(v));
        if (std::strtof(buf, nullptr) == v) break;
    }
    return std::strtod(buf, nullptr);
}

std::vector<mr::DebrisSpec> debris_of(const py::handle& list) {
    std::vector<mr::DebrisSpec> out;
    if (list.is_none()) return out;
    for (const auto& item : list.cast<py::list>()) {
        const auto d = item.cast<py::dict>();
        mr::DebrisSpec s;
        s.offset = vec3_of(d["offset"]);
        s.v0 = vec3_of(d["v0"]);
        s.radius = d["radius"].cast<float>();
        s.seed = d["seed"].cast<std::uint32_t>();
        out.push_back(s);
    }
    return out;
}

mr::CloudDesc cloud_desc_of(const py::dict& d) {
    mr::CloudDesc c;
    c.id = d["id"].cast<std::uint32_t>();
    const auto anchor = d["anchor"].cast<std::string>();
    if (anchor == "instance") c.anchor = mr::Anchor::Instance;
    else if (anchor == "point") c.anchor = mr::Anchor::Point;
    else if (anchor == "free") c.anchor = mr::Anchor::Free;
    else throw std::runtime_error("minors: unknown anchor '" + anchor + "'");
    if (d.contains("instance") && !d["instance"].is_none())
        c.instance_key = minor_instance_key(d["instance"].cast<scenegraph::InstanceId>());
    c.point = dvec3_of(d["point"]);
    c.velocity = vec3_of(d["velocity"]);
    c.t0 = d["t0"].cast<double>();
    c.shell_inner = d["shell_inner"].cast<float>();
    c.shell_outer = d["shell_outer"].cast<float>();
    c.falloff = d["falloff"].cast<float>();
    c.count = d["count"].cast<int>();
    c.r_min = d["r_min"].cast<float>();
    c.r_max = d["r_max"].cast<float>();
    c.size_exponent = d["size_exponent"].cast<float>();
    c.family = d["family"].cast<int>();
    c.seed = d["seed"].cast<std::uint32_t>();
    c.orbit_rate = d["orbit_rate"].cast<float>();
    c.fade_in = d["fade_in"].cast<bool>();
    c.debris = debris_of(d.contains("debris") ? py::handle(d["debris"]) : py::handle(py::none()));
    return c;
}

// (lod0, lod1, bound_mu) or, far tier, (lod0, lod1, bound_mu, (r, g, b)):
// the 4th element is the fragment's speck albedo (catalogue avg_albedo).
std::vector<mr::Fragment> fragments_of(const std::vector<py::tuple>& entries) {
    std::vector<mr::Fragment> out;
    out.reserve(entries.size());
    for (const auto& e : entries) {
        if (e.size() != 3 && e.size() != 4)
            throw py::value_error("fragment entry must be (lod0, lod1, bound_mu[, (r, g, b)])");
        mr::Fragment f;
        f.lod0 = e[0].cast<std::uint64_t>();
        f.lod1 = e[1].cast<std::uint64_t>();
        f.bound_radius_mu = e[2].cast<float>();
        if (e.size() == 4) {
            const auto rgb = e[3].cast<std::tuple<float, float, float>>();
            f.albedo = glm::vec3(std::get<0>(rgb), std::get<1>(rgb), std::get<2>(rgb));
        }
        out.push_back(f);
    }
    return out;
}

// Each key read with `contains`; an omitted key resets to the struct default
// (the system_nebula_set_dials convention).
mr::Dials dials_of(const py::dict& d) {
    mr::Dials o;
    auto f = [&](const char* k, float& v) { if (d.contains(k)) v = d[k].cast<float>(); };
    auto i = [&](const char* k, int& v) { if (d.contains(k)) v = d[k].cast<int>(); };
    f("min_pixel_radius", o.min_pixel_radius);
    f("lod0_pixel_radius", o.lod0_pixel_radius);
    f("tumble_min", o.tumble_min);
    f("tumble_max", o.tumble_max);
    f("cloud_fade_in_seconds", o.cloud_fade_in_seconds);
    f("contact_margin_gu", o.contact_margin_gu);
    f("shove_transfer", o.shove_transfer);
    f("shove_min_gups", o.shove_min_gups);
    f("shove_damp_seconds", o.shove_damp_seconds);
    f("shove_tumble", o.shove_tumble);
    f("shove_lateral", o.shove_lateral);
    i("max_shoves_per_frame", o.max_shoves_per_frame);
    f("teleport_gu", o.teleport_gu);
    f("contact_cooldown_s", o.contact_cooldown_s);
    f("debris_damp_seconds", o.debris_damp_seconds);
    return o;
}

py::dict dials_dict(const mr::Dials& o) {
    py::dict d;
    d["min_pixel_radius"] = py_float(o.min_pixel_radius);
    d["lod0_pixel_radius"] = py_float(o.lod0_pixel_radius);
    d["tumble_min"] = py_float(o.tumble_min);
    d["tumble_max"] = py_float(o.tumble_max);
    d["cloud_fade_in_seconds"] = py_float(o.cloud_fade_in_seconds);
    d["contact_margin_gu"] = py_float(o.contact_margin_gu);
    d["shove_transfer"] = py_float(o.shove_transfer);
    d["shove_min_gups"] = py_float(o.shove_min_gups);
    d["shove_damp_seconds"] = py_float(o.shove_damp_seconds);
    d["shove_tumble"] = py_float(o.shove_tumble);
    d["shove_lateral"] = py_float(o.shove_lateral);
    d["max_shoves_per_frame"] = o.max_shoves_per_frame;
    d["teleport_gu"] = py_float(o.teleport_gu);
    d["contact_cooldown_s"] = py_float(o.contact_cooldown_s);
    d["debris_damp_seconds"] = py_float(o.debris_damp_seconds);
    return d;
}

// ── Far tier: Python <-> renderer::far conversions ─────────────────────────
namespace rf = renderer::far;

std::vector<int> ints_of(const py::handle& o) { return o.cast<std::vector<int>>(); }
std::vector<float> floats_of(const py::handle& o) { return o.cast<std::vector<float>>(); }

rf::Population population_of(const py::dict& d) {
    rf::Population p;
    p.kind = d["kind"].cast<int>();
    p.density_at_1 = d["density_at_1"].cast<float>();
    p.a_lo = d["a_lo"].cast<float>();
    p.a_hi = d["a_hi"].cast<float>();
    p.size = rf::PowerLaw{d["r_min"].cast<float>(), d["r_max"].cast<float>(),
                          d["exponent"].cast<float>()};
    p.rocks = ints_of(d["rocks"]);
    p.weights = floats_of(d["weights"]);
    if (p.rocks.size() != p.weights.size())
        throw py::value_error("far population: rocks and weights differ in length");
    p.albedo = vec3_of(d["albedo"]);
    return p;
}

// Keys exactly DiscSource.to_native() (engine side, far-tier plan Task 9).
// Optional (tile fields, 2026-10-02): shape ("disc" | "sphere"),
// procedural, view_space, sphere_radius_gu, sphere_edge_frac -- a missing
// key keeps the DiscSource default (a disc source as before).
rf::DiscSource disc_source_of(const py::dict& d) {
    rf::DiscSource s;
    s.id = d["id"].cast<std::uint32_t>();
    s.frame = d["frame"].cast<std::string>();
    s.centre = dvec3_of(d["centre"]);
    s.normal = vec3_of(d["normal"]);
    for (const auto& row : d["table"].cast<py::list>()) {
        const auto t = row.cast<std::tuple<float, float>>();
        s.table.emplace_back(std::get<0>(t), std::get<1>(t));
    }
    s.outer_fade_gu = d["outer_fade_gu"].cast<float>();
    s.scale_height_frac = d["scale_height_frac"].cast<float>();
    s.scale_height_min_gu = d["scale_height_min_gu"].cast<float>();
    s.seed = d["seed"].cast<std::uint32_t>();
    for (const auto& reg : d["explicit_regions"].cast<py::list>()) {
        const auto t = reg.cast<py::tuple>();
        if (t.size() != 2)
            throw py::value_error("far explicit region must be ((x, y, z), r)");
        s.explicit_regions.emplace_back(dvec3_of(t[0]), t[1].cast<double>());
    }
    for (const auto& pop : d["populations"].cast<py::list>())
        s.pops.push_back(population_of(pop.cast<py::dict>()));
    if (d.contains("shape")) {
        const auto shape = d["shape"].cast<std::string>();
        if (shape == "disc") s.shape = rf::DiscSource::Shape::Disc;
        else if (shape == "sphere") s.shape = rf::DiscSource::Shape::Sphere;
        else throw py::value_error("far source shape must be 'disc' or 'sphere', not '" + shape + "'");
    }
    if (d.contains("procedural")) s.procedural = d["procedural"].cast<bool>();
    if (d.contains("view_space")) s.view_space = d["view_space"].cast<bool>();
    if (d.contains("sphere_radius_gu")) s.sphere_radius_gu = d["sphere_radius_gu"].cast<float>();
    if (d.contains("sphere_edge_frac")) s.sphere_edge_frac = d["sphere_edge_frac"].cast<float>();
    // Field noise (every shape, 2026-10-02): omitted = off.
    if (d.contains("noise_scale_gu")) s.noise_scale_gu = d["noise_scale_gu"].cast<float>();
    // Contrast lives in [0, 1] (rock-fields R1): noise_m_bound = 1 + contrast.
    if (d.contains("noise_contrast"))
        s.noise_contrast = std::clamp(d["noise_contrast"].cast<float>(), 0.0f, 1.0f);
    if (d.contains("noise_octaves")) s.noise_octaves = d["noise_octaves"].cast<int>();
    if (d.contains("noise_sharpness")) s.noise_sharpness = std::max(0.0f, d["noise_sharpness"].cast<float>());
    if (d.contains("shape_warp")) s.shape_warp = std::clamp(d["shape_warp"].cast<float>(), 0.0f, 0.9f);
    if (d.contains("shape_warp_scale_gu")) s.shape_warp_scale_gu = d["shape_warp_scale_gu"].cast<float>();
    return s;
}

// An omitted key resets to its default (dials_of's convention).
rf::FarDials far_dials_of(const py::dict& d) {
    rf::FarDials o;
    auto f = [&](const char* k, float& v) { if (d.contains(k)) v = d[k].cast<float>(); };
    f("imp_hi", o.tiers.imp_hi);
    f("imp_lo", o.tiers.imp_lo);
    f("speck_hi", o.tiers.speck_hi);
    f("speck_lo", o.tiers.speck_lo);
    f("p_min", o.tiers.p_min);
    f("speck_gain", o.speck_gain);
    return o;
}

// The near band's keys of the same dict (far_dials.py near_* +
// collide_cooldown_s); an omitted key resets to its default. cell_gu is
// floored at 1 GU (Task 4 review: with NearField::stream's 33-cells-per-axis
// cap, a tiny cell would otherwise shrink the streamed range to nothing).
renderer::rockfield::NearDials near_dials_of(const py::dict& d) {
    renderer::rockfield::NearDials o;
    auto f = [&](const std::string& k, float& v) { if (d.contains(k)) v = d[k.c_str()].cast<float>(); };
    auto i = [&](const std::string& k, int& v) { if (d.contains(k)) v = d[k.c_str()].cast<int>(); };
    for (auto [name, c] : {std::pair<const char*, renderer::rockfield::NearClassDials*>{"small", &o.small},
                           {"large", &o.large}}) {
        const std::string p = std::string("near_") + name + "_";
        f(p + "density", c->density);
        f(p + "r_min", c->r_min);
        f(p + "r_max", c->r_max);
        f(p + "exponent", c->exponent);
        f(p + "cell_gu", c->cell_gu);
        f(p + "mesh_gu", c->mesh_gu);
        f(p + "billboard_gu", c->billboard_gu);
        i(p + "max", c->max_instances);
        c->cell_gu = std::max(c->cell_gu, 1.0f);
    }
    f("near_fade_gu", o.fade_gu);
    f("near_tumble_scale", o.tumble_scale);
    f("large_ramp_lo", o.large_ramp_lo);
    f("large_ramp_hi", o.large_ramp_hi);
    f("near_dash_collapse_step_gu", o.dash_collapse_step_gu);
    f("near_large_min_px", o.large_min_px);
    f("near_small_min_px", o.small_min_px);
    f("near_stream_margin_gu", o.stream_margin_gu);
    f("collide_cooldown_s", o.collide_cooldown_s);
    return o;
}

// The speck band's keys of the same dict (far_dials.py speck_*).
renderer::rockfield::SpeckDials speck_dials_of(const py::dict& d) {
    renderer::rockfield::SpeckDials o;
    auto f = [&](const char* k, float& v) { if (d.contains(k)) v = d[k].cast<float>(); };
    f("speck_out_gu", o.out_gu);
    f("speck_out_fade_gu", o.out_fade_gu);
    f("speck_keep_d0_gu", o.keep_d0_gu);
    f("speck_keep_band", o.keep_band);
    f("speck_keep_power", o.keep_power);
    f("speck_restream_gu", o.restream_gu);
    f("speck_band_gain", o.gain);
    return o;
}

// The puffs' keys of the same dict (far_dials.py puff_*).
renderer::rockfield::PuffDials puff_dials_of(const py::dict& d) {
    renderer::rockfield::PuffDials o;
    auto f = [&](const char* k, float& v) { if (d.contains(k)) v = d[k].cast<float>(); };
    if (d.contains("puff_count")) o.count = std::clamp(d["puff_count"].cast<int>(), 0, 20000);
    f("puff_size_frac", o.size_frac);
    f("puff_opacity", o.opacity);
    f("puff_brightness", o.brightness);
    f("puff_start_gu", o.start_gu);
    f("puff_ramp_gu", o.ramp_gu);
    f("puff_near_fade", o.near_fade);
    if (d.contains("puff_belt_count")) o.belt_count = std::clamp(d["puff_belt_count"].cast<int>(), 0, 50000);
    f("puff_belt_size_h", o.belt_size_h);
    return o;
}

py::list near_contacts_list(const std::vector<renderer::rockfield::NearContact>& contacts) {
    py::list out;
    for (const auto& c : contacts) {
        py::dict d;
        d["point"] = py::make_tuple(c.point_view.x, c.point_view.y, c.point_view.z);
        d["normal"] = py::make_tuple(c.normal.x, c.normal.y, c.normal.z);
        d["rock_centre"] = py::make_tuple(c.rock_centre_view.x, c.rock_centre_view.y,
                                          c.rock_centre_view.z);
        d["rock_radius"] = c.rock_radius;
        d["rel_speed"] = c.rel_speed;
        d["pen"] = c.pen;
        d["key"] = c.key;
        out.append(d);
    }
    return out;
}

py::list contacts_list(std::vector<mr::Contact> contacts) {
    py::list out;
    for (const auto& c : contacts) {
        py::dict d;
        d["point"] = py::make_tuple(c.point_view.x, c.point_view.y, c.point_view.z);
        d["radius"] = c.radius;
        d["rel_speed"] = c.rel_speed;
        out.append(d);
    }
    return out;
}

py::dict stats_dict(const mr::Stats& s) {
    py::dict d;
    d["clouds"] = s.clouds;
    d["minors"] = s.minors;
    d["drawn"] = s.drawn;
    d["bins"] = s.bins;
    return d;
}

// ── Planet surface-detail type table: Python <-> TypeParams (spec 2026-10-08
// §7 dev tuning). get/set each hand-list the same 16 field names side by
// side, in the same order -- NOT one genuinely shared table, so nothing
// here stops them drifting apart on their own; what actually guards that is
// tests/unit/test_planet_surface_type_params_binding.py's
// test_get_set_round_trip_for_every_type (fix round 1, M1).
// `ridged` is included (the binding is a generic struct accessor) even
// though the "surface" dial group never dials it.
py::dict type_params_to_dict(const renderer::planet_detail::TypeParams& p) {
    py::dict d;
    d["base_wavelength_gu"] = p.base_wavelength_gu;
    d["max_octaves"] = p.max_octaves;
    d["gain"] = p.gain;
    d["ridged"] = p.ridged;
    d["amplitude"] = p.amplitude;
    d["bump"] = p.bump;
    d["albedo"] = p.albedo;
    d["roughness"] = p.roughness;
    d["roughness_var"] = p.roughness_var;
    d["crack_width"] = p.crack_width;
    d["stretch"] = p.stretch;
    d["warp"] = p.warp;
    d["gas_rate_gups"] = p.gas_rate_gups;
    d["gas_period_s"] = p.gas_period_s;
    d["coast_k"] = p.coast_k;
    d["coast_a"] = p.coast_a;
    return d;
}

// Main's copy of the surface type table (get/set_surface_type_params): the
// render side's live_params is written only by the jobs set posts, so main
// never reads it while the render thread bakes from it. Starts at the
// defaults, as live_params does; nothing else writes either table.
std::array<renderer::planet_detail::TypeParams, 6>& surface_type_params_shadow() {
    static std::array<renderer::planet_detail::TypeParams, 6> table = [] {
        std::array<renderer::planet_detail::TypeParams, 6> t{};
        for (int i = 0; i <= 5; ++i)
            t[static_cast<std::size_t>(i)] = renderer::planet_detail::default_params(
                static_cast<renderer::planet_detail::SurfaceType>(i));
        return t;
    }();
    return table;
}

void apply_type_params_from_dict(renderer::planet_detail::TypeParams& p, const py::dict& params) {
    for (auto item : params) {
        const std::string key = item.first.cast<std::string>();
        const float v = item.second.cast<float>();
        if (key == "base_wavelength_gu") p.base_wavelength_gu = v;
        else if (key == "max_octaves") p.max_octaves = static_cast<int>(v);
        else if (key == "gain") p.gain = v;
        else if (key == "ridged") p.ridged = v;
        else if (key == "amplitude") p.amplitude = v;
        else if (key == "bump") p.bump = v;
        else if (key == "albedo") p.albedo = v;
        else if (key == "roughness") p.roughness = v;
        else if (key == "roughness_var") p.roughness_var = v;
        else if (key == "crack_width") p.crack_width = v;
        else if (key == "stretch") p.stretch = v;
        else if (key == "warp") p.warp = v;
        else if (key == "gas_rate_gups") p.gas_rate_gups = v;
        else if (key == "gas_period_s") p.gas_period_s = v;
        else if (key == "coast_k") p.coast_k = v;
        else if (key == "coast_a") p.coast_a = v;
        else throw py::value_error("set_surface_type_params: unknown field '" + key + "'");
    }
}

}  // namespace

namespace {
// Body-frame conversion shared by damage_decal_add and hull_damage_add so the
// two cannot drift: point is INSTANCE-RELATIVE, radius game units -> model
// units (s = |world's X column|, the uniform NIF->world scale).
struct BodyFramePoint {
    glm::vec3 point;
    glm::vec3 normal;
    float     radius_model;
};
// Game units -> model units; also used by hull_damage_add_body, whose point is
// already in the body frame but whose radius is still game units.
// Both read the SIM hit pose: their points are gameplay hit points.
float radius_to_model(const scenegraph::Instance& inst, float radius) {
    const float s = glm::length(hit_pose_of(inst, /*drawn=*/false).linear[0]);
    return (s > 0.0f) ? radius / s : radius;
}
BodyFramePoint to_body_frame(const scenegraph::Instance& inst,
                             const glm::vec3& world_point,
                             const glm::vec3& world_normal, float radius) {
    const glm::mat3 linear = hit_pose_of(inst, /*drawn=*/false).linear;
    return {scenegraph::relative_to_body(linear, world_point),
            scenegraph::dir_to_body(linear, world_normal),
            radius_to_model(inst, radius)};
}
}  // namespace

// combat_k2_scan_rows's and combat_step_scan's bodies and K2's post-walk
// delivery guard and last hits: kernel_bindings.{h,cc} (Task 3 slice 3.1).

// The k2_dict_of using-declaration (its user is the emitter feed):
// render_feed_bindings.cc; k2_contact_fields (combat_k2_rests'):
// k2_beam_bindings.cc (Task 3 slice 3.12).

// THE COLLISION STEP'S INPUTS (g_coll_*) and its frame skips:
// collision_bindings.{h,cc} (Task 3 slice 3.12).

// The kernel_session::ComputeTaken / compute_take using-declarations
// (combat_compute_take's): compute_release_bindings.cc (Task 3 slice
// 3.12).

// THE COLLISION WALK'S SEGMENT (collision_stops::coll_snapshot_probe,
// coll_next_step): collision_bindings.cc (Task 3 slice 3.12).

// THE K1 LAUNCH MODULES, the K1, K0 and subsystem-stage queue appends, the
// K0 session's begin and K1's step: kernel_bindings.{h,cc} (Task 3 slice
// 3.1).

namespace {

// combat_motion_step's modes (kMotionWalk*): motion_bindings.h (Task 3
// slice 3.12).
}  // namespace

// The raw-reference helpers (pyhelp): pyhelp.h.

// ── The pending-free list and the native base type: native_base.{h,cc}
// (C runtime phase 2 Task 5; it replaced the RowToken of Stage 7e Task 2).

// ── The mesh-query bodies (mesh_queries.h; Stage 9+10 Task C3) ─────────────
// ONE body each for the binding of the same name and damage_queues.cc's
// native record laying. Moved here from the bindings' lambdas unchanged.
namespace dauntless::host::mesh_queries {

scenegraph::ModelHandle instance_model(scenegraph::InstanceId id) {
    auto* in = g_world.get(id);
    return in ? in->model_handle : 0;
}

std::vector<PartBounds> instance_parts(scenegraph::InstanceId id) {
    // SHIP units out: the SPV, articulation's derived per-part boxes and
    // hardpoint mounts all work in ship units, and this is the only place
    // the model-unit geometry meets them. MODEL_TO_SHIP == BC_MODEL_SCALE.
    constexpr float kModelToShip = 0.01f;
    std::vector<PartBounds> out;
    auto* inst = g_world.get(id);
    if (inst == nullptr) return out;          // stale id -> empty
    const assets::Model* model = resolve_model(inst->model_handle);
    if (model == nullptr) return out;
    for (const auto& p : renderer::model_parts(*model)) {
        if (!p.has_bounds) continue;          // no geometry, no part
        PartBounds b;
        b.name = p.name;
        b.parent = p.parent;
        b.candidate = p.candidate;
        const float lo[3] = {p.bounds_min.x * kModelToShip, p.bounds_min.y * kModelToShip,
                             p.bounds_min.z * kModelToShip};
        const float hi[3] = {p.bounds_max.x * kModelToShip, p.bounds_max.y * kModelToShip,
                             p.bounds_max.z * kModelToShip};
        for (int i = 0; i < 3; ++i) {
            b.lo[i] = lo[i];
            b.hi[i] = hi[i];
        }
        out.push_back(std::move(b));
    }
    return out;
}

std::string nearest_part(scenegraph::ModelHandle h, const float point[3]) {
    // SHIP units in, like model_nodes' bounds out.
    constexpr float kShipToModel = 100.0f;
    const assets::Model* model = resolve_model(h);
    if (model == nullptr) return "";
    const glm::vec3 p(point[0] * kShipToModel, point[1] * kShipToModel,
                      point[2] * kShipToModel);
    return renderer::nearest_model_part(*model, p);
}

std::optional<V3d> translation(scenegraph::InstanceId id) {
    const auto t = instance_translation_for_python(id);
    if (!t) return std::nullopt;
    return V3d{t->x, t->y, t->z};
}

void shield_hit(scenegraph::InstanceId id, const float point[3],
                float intensity, float radius) {
    push_shield_hit(id, glm::vec3(point[0], point[1], point[2]),
                    glm::vec4(0.0f), intensity, radius);
}

std::optional<Hit> ray_trace(scenegraph::InstanceId id, const float origin[3],
                             const float direction[3], float max_dist,
                             bool rest_pose) {
    const auto hit = trace_instance_for_python(
        id, glm::vec3(origin[0], origin[1], origin[2]),
        glm::vec3(direction[0], direction[1], direction[2]), max_dist,
        rest_pose);
    if (!hit) return std::nullopt;
    Hit h;
    h.point = {hit->point.x, hit->point.y, hit->point.z};
    h.normal = {hit->normal.x, hit->normal.y, hit->normal.z};
    h.t = hit->t;
    return h;
}

void hull_damage_add(scenegraph::InstanceId id, const float point[3],
                     const float normal[3], float radius, float wear,
                     std::uint32_t kind, bool rest_frame) {
    if (kind != 1u && kind != 3u) return;  // only Surface/Internal
    auto* inst = g_world.get(id);
    if (inst == nullptr) return;  // stale id -- drop silently
    const glm::vec3 pw(point[0], point[1], point[2]);
    const glm::vec3 nw(normal[0], normal[1], normal[2]);
    // Same body-frame conversion as damage_decal_add: pw is
    // INSTANCE-RELATIVE; radius game-units -> model units. Then
    // into the struck part's REST frame.
    const auto bf = to_body_frame(*inst, pw, nw, radius);
    const WearNode wn = wear_node_for(*inst, bf.point, rest_frame);
    const auto r = inst->hull_damage.mutate().add(
        glm::vec3(wn.to_rest * glm::vec4(bf.point, 1.0f)),
        glm::mat3(wn.to_rest) * bf.normal, bf.radius_model, wear,
        static_cast<scenegraph::HullDamageKind>(kind), wn.node);
    vent_on_breach_crossing(*inst, r, kind, wn.to_posed);
}

void hull_damage_add_body(scenegraph::InstanceId id, const float point[3],
                          const float normal[3], float radius, float wear,
                          std::uint32_t kind, bool rest_frame) {
    if (kind != 1u && kind != 3u) return;  // only Surface/Internal
    auto* inst = g_world.get(id);
    if (inst == nullptr) return;  // stale id -- drop silently
    const glm::vec3 pb(point[0], point[1], point[2]);
    const glm::vec3 nb(normal[0], normal[1], normal[2]);
    const WearNode wn = wear_node_for(*inst, pb, rest_frame);
    const auto r = inst->hull_damage.mutate().add(
        glm::vec3(wn.to_rest * glm::vec4(pb, 1.0f)), glm::mat3(wn.to_rest) * nb,
        radius_to_model(*inst, radius), wear,
        static_cast<scenegraph::HullDamageKind>(kind), wn.node);
    vent_on_breach_crossing(*inst, r, kind, wn.to_posed);
}

std::optional<V3d> view_offset(scenegraph::InstanceId id) {
    const auto* inst = g_world.get(id);
    if (inst == nullptr) return std::nullopt;
    return V3d{inst->sim_view_offset.x, inst->sim_view_offset.y,
               inst->sim_view_offset.z};
}

void damage_decal_add(scenegraph::InstanceId id, const float point[3],
                      const float normal[3], float radius, float intensity,
                      std::uint32_t weapon_class, float time,
                      const float tangent[3], float dent) {
    if (weapon_class > 2u) return;  // unknown weapon class — drop silently
    auto* inst = g_world.get(id);
    if (inst == nullptr) return;  // stale id — drop silently
    const glm::vec3 pw(point[0], point[1], point[2]);
    const glm::vec3 nw(normal[0], normal[1], normal[2]);
    // pw is INSTANCE-RELATIVE (floating render origin).
    const auto bf = to_body_frame(*inst, pw, nw, radius);
    const glm::vec3 pb = bf.point;
    const glm::vec3 nb = bf.normal;
    const glm::vec3 tw(tangent[0], tangent[1], tangent[2]);
    // Zero stays zero (dir_to_body returns a length-0 input
    // unchanged); the ring then derives a perpendicular.
    const glm::vec3 tb = scenegraph::dir_to_body(
        hit_pose_of(*inst, /*drawn=*/false).linear, tw);
    // Convert radius game-units -> NIF/model units here (the same
    // space as pb), so the ring's merge test and the shader both work
    // in model units. s = |world's X column| = the uniform NIF->world
    // scale baked into inst->world.
    const float radius_model = bf.radius_model;
    inst->decals.mutate().add(pb, nb, radius_model, intensity,
                     static_cast<scenegraph::WeaponClass>(weapon_class),
                     time, tb, dent);
}

void breach_burst(scenegraph::InstanceId id, const float body_point_gu[3],
                  float radius_gu) {
    auto* inst = g_world.get(id);
    if (inst == nullptr) return;
    const float s = glm::length(glm::vec3(inst->world[0]));
    const float inv_s = (s > 0.0f) ? 1.0f / s : 1.0f;
    const glm::vec3 pb(body_point_gu[0] * inv_s, body_point_gu[1] * inv_s,
                       body_point_gu[2] * inv_s);
    const glm::vec3 nb = (glm::length(pb) > 1e-4f) ? glm::normalize(pb)
                                                    : glm::vec3(0.f, 0.f, 1.f);
    // The body (node -1): its rest frame is the body frame. The rim
    // is therefore drawn in the BODY frame: a burst on a POSED part
    // glows on body meshes near that point, or nowhere (accepted:
    // a sub-floor component's transient VFX; venting and debris use
    // the posed point as given).
    inst->breach_events.push(pb, radius_gu * inv_s, nb, g_decal_game_time,
                             next_breach_seed(), /*node=*/-1, pb);
}

std::optional<std::pair<V3d, V3d>> world_to_body(scenegraph::InstanceId id,
                                                 const float point[3],
                                                 const float normal[3],
                                                 bool drawn) {
    auto* inst = g_world.get(id);
    if (inst == nullptr) return std::nullopt;  // stale id
    const glm::vec3 pw(point[0], point[1], point[2]);
    const glm::vec3 nw(normal[0], normal[1], normal[2]);
    // pw is INSTANCE-RELATIVE (floating render origin).
    const glm::mat3 linear = hit_pose_of(*inst, drawn).linear;
    const glm::vec3 pb = scenegraph::relative_to_body(linear, pw);
    const glm::vec3 nb = scenegraph::dir_to_body(linear, nw);
    return std::make_pair(V3d{pb.x, pb.y, pb.z}, V3d{nb.x, nb.y, nb.z});
}

}  // namespace dauntless::host::mesh_queries

// ── The render-instance bodies (instance_ops.h; Stage 11+12 Task C2) ───────
// ONE body each for the binding of the same name and debris_chunks.cc's
// native chunk tick. Moved here from the bindings' lambdas unchanged.
namespace dauntless::host::instance_ops {

void destroy(scenegraph::InstanceId id) {
    // g_world.destroy_instance silently no-ops on a stale id (index
    // reused by a later generation, or already-destroyed). Guard the
    // purge below the same way: only fire it when this id was
    // actually the CURRENT occupant of that index. Without this, a
    // double-destroy on a stale id whose index has since been
    // recycled by a live instance would wipe that live instance's
    // bridge node-anim clips out from under it.
    const bool was_valid = g_world.is_valid(id);
    g_world.destroy_instance(id);
    if (was_valid) {
        g_running_lights.erase(id);
        g_severance_jobs.forget(id);   // its result is never applied
        interp_forget(interp_key(id));  // never inherited
        // Purge any bridge node-anim state keyed on this index BEFORE
        // it can be recycled by a new instance in the same Python step
        // (the lazy per-frame sweep in update_bridge_node_anims runs
        // too late if teardown+reload happen inside a single frame).
        g_bridge_node_anims.stop(id.index);
        g_bridge_node_ids.erase(id.index);
        // Its set_instance_decals override (keyed on the full id,
        // so unreachable anyway -- but not leaked).
        renderer::clear_instance_decal_override(id);
    }
}

void set_world_transform(scenegraph::InstanceId id, const double m[16]) {
    // Row-major DOUBLES from Python (pybind converts Python floats
    // losslessly); glm is column-major. Rotation*scale narrows to
    // float here (bounded, precision is fine); the translation
    // column stays double until the render origin is subtracted.
    glm::mat3 linear;
    for (int r = 0; r < 3; ++r)
        for (int c = 0; c < 3; ++c)
            linear[c][r] = static_cast<float>(m[r * 4 + c]);
    g_world.set_world_transform_d(id, linear, glm::dvec3(m[3], m[7], m[11]));
}

void set_visible(scenegraph::InstanceId id, bool v) { g_world.set_visible(id, v); }

void set_cloak_ships(
    const std::vector<std::pair<scenegraph::InstanceId, float>>& ships) {
    g_cloak_ships.clear();
    g_cloak_ships.reserve(ships.size());
    for (const auto& s : ships) g_cloak_ships.push_back({s.first, s.second});
}

}  // namespace dauntless::host::instance_ops

// THE KERNEL BINDINGS' BODIES (kernel_drivers.h): kernel_bindings.cc (Task
// 3 slice 3.1).

// combat_row_object's METH_O function and combat_unregister's body
// (combat_drain.h): mirror_store_bindings.cc (Task 3 slice 3.12).

PYBIND11_MODULE(_dauntless_host, m) {
    m.doc() = "dauntless renderer + sim host bindings";

    // A process that leaves without shutdown() (an exception past the host
    // loop's own) stops the render thread from Python's atexit, which runs
    // inside Py_Finalize: before any C++ static the draw touched is destroyed,
    // which the C atexit in publish.cc (the backstop) is not. Main thread;
    // the GIL is held, which is safe: the render thread never takes it.
    py::module_::import("atexit").attr("register")(py::cpp_function(
        [] { dauntless::host::stop_render_thread_at_exit(); }));

    // The version-tag helper's self-probe allocates: run it here, never first
    // from a scan that must not (instance_dict.h, type_tag). A failure turns
    // every tag cache off (exact, slower): say so once, or a future CPython's
    // rule change shows up only as an unexplained slowdown.
    if (!dauntless::host::type_tag_ensure_probe()) {
        std::fprintf(stderr,
                     "[_dauntless_host] type version tag self-probe failed "
                     "on Python %s: every tag cache is off (exact, slower)\n",
                     Py_GetVersion());
    }

    // Process-global developer-mode flag. Set in host_main.cc from --developer.
    // When loaded standalone (e.g. pytest), defaults to False; tests can
    // monkey-patch this attribute to exercise enabled code paths.
    m.attr("developer_mode") = dauntless::is_developer_mode();

    m.def("init", &init,
          py::arg("width"), py::arg("height"), py::arg("title"),
          "Open a window and initialise the renderer.");
    m.def("shutdown", &shutdown);

    m.def("set_game_root",
          [](const std::string& root) {
              // The first-run paths.configure() re-entry lands here with the
              // host live (spec 6.10): the draw's lazy asset loads read this
              // string, so the render side drains first.
              dauntless::host::wait_for_render();
              renderer::set_game_root(root);
          },
          py::arg("root"),
          "Absolute path to the BC game install. Every relative asset path "
          "the renderer resolves is joined onto this. Default is the literal "
          "\"game\" (cwd-relative). Callable more than once.");

    m.def("set_project_asset_root",
          [](const std::string& root) {
              // As set_game_root: draw-time loads read it (spec 6.10).
              dauntless::host::wait_for_render();
              renderer::set_project_asset_root(root);
          },
          py::arg("root"),
          "Absolute path to the checkout's native/assets: project-authored "
          "renderer textures (the collision-scuff normal map) resolve against "
          "this, never the BC install. Pushed at boot beside set_game_root.");

    m.def("prewarm_scuff_normal_texture",
          []() { renderer::prewarm_scuff_normal_texture(); },
          "Load the collision-scuff normal map now rather than on the first "
          "scuff drawn: 12.6 MB, ~0.6 s in that frame in Debug "
          "(perf-register P-11). Decodes on the caller; the GL upload is "
          "queued for the next frame()'s GPU queue drain. Call after "
          "set_project_asset_root.");

    m.def("set_asset_overrides",
          [](const std::map<std::string, std::string>& overrides) {
              // As set_game_root: draw-time loads read the map, and boot
              // installs it after init() started the render thread.
              dauntless::host::wait_for_render();
              renderer::set_asset_overrides(overrides);
          },
          py::arg("overrides"),
          "Install mod asset overrides, keyed by case-folded relative path.");

    m.def("pick_folder",
          [](const std::string& title, const std::string& message)
              -> std::optional<std::string> {
              // The panel is modal and blocks for as long as the player
              // takes to answer. Holding the GIL across that would freeze
              // every other Python thread for the duration.
              py::gil_scoped_release release;
              return dauntless::platform::pick_folder(title, message);
          },
          py::arg("title"), py::arg("message"),
          "Show a native folder chooser and return the chosen absolute "
          "path. Returns None when the player cancels -- and also when "
          "this platform has no implementation, which callers must treat "
          "identically. title names the window; message is the "
          "explanatory line inside the panel.");

    // Introspection for tests/host/test_init_resets_frame_state.py: everything
    // reset_frame_state() clears, reduced to a count or a flag. Deliberately
    // read-only and deliberately covering EVERY member of that function -- the
    // test asserts the key set, so dropping one here fails loudly rather than
    // quietly shrinking the coverage. Safe with the host down; touches no GL.
    m.def("frame_state_debug",
          []() {
              // Reads render-side state too (the passes' histories, the
              // applied serials): after the render side has drawn every
              // published packet (spec 6.6; test-only).
              dauntless::host::wait_for_render();
              py::dict d;
              // Not state the reset clears: what the resets found.
              d["render_in_flight_at_reset"] = g_render_in_flight_at_reset;
              d["phaser_beams"]       = g_phaser_beams.size();
              d["tractor_beams"]      = g_tractor_beams.size();
              d["spv_overlay_beams"]  = g_spv_overlay_beams.size();
              d["torpedoes"]          = g_torpedoes.size();
              d["hit_vfx"]            = g_hit_vfx.size();
              d["shockwaves"]         = g_shockwaves.size();
              d["warp_in_flashes"]    = g_warp_in_flashes.size();
              d["warp_in_flash_intensity"] = py_float(g_warp_in_flash_params.intensity);
              d["particle_emitters"]  = g_particle_emitters.size();
              d["dynamic_lights"]     = g_dynamic_lights.size();
              d["lens_flares"]        = g_lens_flares.size();
              d["hull_discharges"]    = g_hull_discharges.size();
              d["cloak_ships"]        = g_cloak_ships.size();
              d["subsystem_pins"]     = g_subsystem_pins.size();
              d["debug_cylinders"]    = g_debug_cylinders.size();
              d["debug_boxes"]        = g_debug_boxes.size();
              d["debug_spheres"]      = g_debug_spheres.size();
              d["debug_cones"]        = g_debug_cones.size();
              d["backdrops"]          = g_backdrops.size();
              d["suns"]               = g_suns.size();
              d["dust_planets"]       = g_dust_planets.size();
              d["nebulae"]            = g_nebulae.size();
              d["nebula_wake"]        = g_nebula_wake.size();
              d["nebula_godrays"]     = g_nebula_godrays.size();
              d["hologram_ship_active"]   = g_hologram_ship.active;
              d["hologram_only_mode"]     = g_hologram_only_mode;
              d["spv_hull_mode"]          = g_spv_hull_mode;
              d["instance_decal_overrides"] = renderer::instance_decal_override_count();
              d["target_reticle_visible"] = g_target_reticle.visible;
              d["starmap_enabled"]        = g_starmap_scene.enabled;
              d["viewscreen_enabled"]     = g_viewscreen_enabled;
              d["bridge_pass_enabled"]    = g_bridge_pass_enabled;
              d["transform_gizmo_length"] = g_transform_gizmo.length;
              // Render state as the next draw will find it: a history reset
              // or a sky rebake main asked for and the draw has not applied
              // yet already counts (render_frame.cc apply_setting_requests).
              const bool history_kept =
                  g_settings.history_reset_serial == g_render_ctx.applied_history_serial;
              d["have_prev_viewproj"]     = g_have_prev_viewproj && history_kept;
              d["render_origin"] = py::make_tuple(
                  g_render_origin.x, g_render_origin.y, g_render_origin.z);
              d["dust_motion_history"] =
                  g_dust_pass && history_kept ? g_dust_pass->has_motion_history() : false;
              // The legacy volumetric pass only; the system pass (which draws
              // the volumes with Volumetric Nebulae on) keeps no history
              // since 2026-10-19.
              d["nebula_history"] =
                  g_nebula_volumetric_pass && history_kept
                  && g_nebula_volumetric_pass->has_history();
              d["letterbox_covered"]      = renderer::letterbox::covered();
              d["sky_dirty"]              = g_sky_dirty
                  || g_settings.sky_rebake_serial != g_render_ctx.applied_sky_serial;
              d["prev_input_edges"]       = g_prev_key_state.size()
                                          + g_prev_mouse_state.size();
              d["minor_clouds"]           = g_minor_field.cloud_count();
              d["minors_enabled"]         = g_minors_enabled;
              d["minor_player"]           = g_minor_player.has_value();
              d["minor_shove_min_gups"]   = py_float(g_minor_field.dials().shove_min_gups);
              d["minor_aabb_cache"]       = g_minor_player_aabbs.size();
              d["far_sources"]            = g_far_field.source_count();
              d["far_rocks"]              = g_far_field.rock_count();
              d["far_enabled"]            = g_far_enabled;
              d["far_p_min"]              = py_float(g_far_field.dials().tiers.p_min);
              d["near_player"]            = g_near_player.has_value();
              return d;
          },
          "Test-only snapshot of the per-frame state reset_frame_state() owns: "
          "list lengths and flag values. Never call this from game code.");
    m.def("should_close", &should_close);
    m.def("frame", &publish);
    m.def("load_model", &load_model_impl,
          py::arg("nif_path"), py::arg("texture_search_path"),
          py::arg("texture_replacements") = py::none(),
          py::arg("decals") = py::none(),
          py::arg("scale") = 1.0f,
          py::arg("geosphere") = false,
          py::arg("interior") = false,
          py::arg("sibling_overlay_dirs") = std::vector<std::string>{});
    m.def("parse_set_camera", &parse_set_camera_impl,
          "Extract the embedded camera (frustum + world transform) from a set "
          "NIF, or None. Parse-only; no GL context required.");
    m.def("set_smoothing_report", &set_smoothing_report_impl,
          py::arg("abs_path"), py::arg("fix_json"),
          "Parse a set NIF, apply the mesh fix (fix_json is the file's text), "
          "build it as an interior set loads (normals generated, no GL), and "
          "return one dict per authored smoothing edge: block, a, b, found, "
          "joined_a, joined_b. None if the file is missing or unparsable; a "
          "fix that fails to parse or is refused raises RuntimeError.");
    m.def("nif_shapes", &nif_shapes_impl,
          py::arg("abs_path"), py::arg("fix_json") = py::none(),
          "Every NiTriShape in a NIF, in block order: block index, name, "
          "texture basenames, world-space vertices/normals, UV set 0, "
          "triangles, hidden flag. None if the file is missing or fails to "
          "parse. Parse-only, no GL context; applies no mesh fix. Feeds "
          "tools/gen_mesh_fixes.py. Also: world (16 floats, column-major, "
          "data frame -> model), parent node name, data_block, per-vertex "
          "colors (or []), UV set 1 (or []). With fix_json (a mesh-fix file's "
          "text), the fix is parsed and applied in memory first, exactly as the "
          "loader does; a parse failure or refusal raises RuntimeError. Each dict "
          "also has added (bool): True for a shape the fix appended.");

    m.def("nif_block_count", &nif_block_count_impl, py::arg("abs_path"),
          "Block count of a NIF as parsed, before any mesh fix (an added shape "
          "k becomes blocks N+2k and N+2k+1). None if the file is missing or "
          "fails to parse.");

    // A VALUE (index, generation): equal and hashed by value in C slots
    // (instance_id_type.h).
    dauntless::host::instance_id::install(m);

    m.def("create_instance",
          [](scenegraph::ModelHandle h) { return g_world.create_instance(h); },
          py::arg("model"));
    m.def("destroy_instance",
          [](scenegraph::InstanceId id) {
              dauntless::host::instance_ops::destroy(id);
          },
          py::arg("id"));
    m.def("set_world_transform",
          [](scenegraph::InstanceId id, const std::vector<double>& m) {
              if (m.size() != 16) {
                  throw std::runtime_error("set_world_transform: need 16 doubles");
              }
              dauntless::host::instance_ops::set_world_transform(id, m.data());
          },
          py::arg("id"), py::arg("mat4"),
          "Push an instance's VIEW-space pose as a row-major 4x4 of doubles. "
          "The translation column is kept in double; the renderer subtracts "
          "the render origin (set_render_origin) before narrowing to float. "
          "Unbinds any transform-store slot (a push wins over a binding).");
    m.def("set_render_origin",
          [](double x, double y, double z) {
              g_render_origin = glm::dvec3(x, y, z);
          },
          py::arg("x"), py::arg("y"), py::arg("z"),
          "The floating render origin, in VIEW space (doubles). Each frame the "
          "renderer subtracts it from every Space-pass instance's double "
          "translation before narrowing to float; Bridge and Comm instances "
          "never move with it. Takes effect at the next frame(). The camera "
          "(set_camera) must then be supplied in the same render space.");
    m.def("reset_render_origin",
          []() {
              // A discontinuity, not camera travel: zero the origin AND make
              // every pass that remembers last frame's origin forget it, so
              // the jump is never read as a smear or reprojected history.
              g_render_origin = glm::dvec3(0.0);
              // The dust pass's motion history, the volumetric nebula's
              // history and the motion blur's previous view-projection are
              // dropped at the next draw (render_frame.cc).
              ++g_settings.history_reset_serial;
          },
          "Reset the floating render origin to (0,0,0) for a new mission, and "
          "drop the origin-dependent history of the dust, volumetric-nebula "
          "and motion-blur passes. Use set_render_origin for per-frame moves.");
    m.def("instance_translation",
          [](scenegraph::InstanceId id, bool drawn) -> py::object {
              const auto t = instance_translation_for_python(id, drawn);
              if (!t) return py::none();
              return py::make_tuple(t->x, t->y, t->z);
          },
          py::arg("iid"), py::arg("drawn") = false,
          "The instance's VIEW-space hit-pose translation (x, y, z) in double, "
          "or None for a stale id: the SIM pose when a sim source is set "
          "(set_instance_sim_source), else -- or with drawn=True -- the drawn "
          "pose. Subtract it (in double) from a world point to form the "
          "INSTANCE-RELATIVE points the mesh queries take (ray_trace_mesh, "
          "shield_hit, hull_damage_add, world_to_body, damage_decal_add), "
          "and add it back to ray_trace_mesh's hit; pass the same drawn flag "
          "to both.");
    m.def("set_instance_sim_source",
          [](scenegraph::InstanceId id, int index, std::uint32_t generation,
             double scale, std::tuple<double, double, double> view_offset) {
              apply_sim_source(id, index, generation, scale,
                               glm::dvec3(std::get<0>(view_offset),
                                          std::get<1>(view_offset),
                                          std::get<2>(view_offset)));
          },
          py::arg("iid"), py::arg("index"), py::arg("generation"),
          py::arg("scale"), py::arg("view_offset"),
          "Give a render instance its SIM pose source: a transform-store slot, "
          "uniform scale and per-set VIEW offset. Gameplay point queries "
          "(instance_translation, ray_trace_mesh, world_to_body, shield_hit, "
          "damage_decal_add, hull_damage_add, instance_surface_points) then "
          "compose the pose from the live store instead of the drawn matrix. "
          "index < 0 clears; a stale handle reads the drawn pose.");
    m.def("set_instance_transform_slot",
          [](scenegraph::InstanceId id, int index, std::uint32_t generation,
             double scale) {
              // Compose once now, so an instance realized between frames is
              // already in place for everything that reads inst->world outside
              // frame() (world_to_body, damage_decal_add, hull_damage_add,
              // ray_trace_mesh) instead of sitting at identity until the next
              // frame. Cheap: one instance, not a sweep.
              //
              // Order matters: set_world_transform() unbinds by construction
              // (a push always wins over a binding), so the composed matrix
              // is pushed FIRST and set_transform_slot() re-binds SECOND —
              // otherwise this "compose once" step would immediately undo
              // the very binding this function exists to create.
              if (index >= 0) {
                  auto& store = dauntless::transform_store();
                  const auto i = static_cast<std::uint32_t>(index);
                  if (store.valid(i, generation)) {
                      glm::mat3 linear;
                      glm::dvec3 translation;
                      dauntless::compose_world_linear_translation(
                          store.at(i), scale, linear, translation);
                      g_world.set_world_transform_d(id, linear, translation);
                  }
              }
              g_world.set_transform_slot(id, index, generation, scale);
          },
          py::arg("iid"), py::arg("index"), py::arg("generation"),
          py::arg("scale"),
          "Bind a render instance to a transform-store slot plus a uniform "
          "scale. The renderer composes its world matrix from the store each "
          "frame, so the transform never crosses into Python. index < 0 "
          "unbinds and restores the explicit set_world_transform path.");

    // Native render interpolation (phase 3c): the frame-end capture, the
    // compose and the player's live mode + handover. All no-ops on a stale
    // iid. Composed from Python at the end of _sync_instance_transforms,
    // never inside frame() (tests/host/test_attached_lights_resolve_ordering).
    m.def("interp_track",
          [](scenegraph::InstanceId id, bool track, bool compose) {
              apply_interp_track(id, track, compose);
          },
          py::arg("iid"), py::arg("track"), py::arg("compose"),
          "Track a render instance in the native interpolation buffer (its "
          "sim source is snapshotted by interp_capture); compose=True also "
          "draws it in interp_compose. A newly tracked instance captures at "
          "once (prev = cur = live). track=False erases it.");
    m.def("interp_roll", []() { g_interp.roll(); },
          "Start a tick batch: prev = cur for every tracked instance.");
    m.def("interp_reseat",
          []() {
              g_world.for_each_alive([](scenegraph::Instance& inst) {
                  dauntless::Pose p{};
                  if (inst.interp_track && sim_source_pose(inst, p)) {
                      g_interp.set_previous(interp_key(inst.id), p);
                  }
              });
          },
          "prev = the live store pose for every tracked instance with a "
          "valid sim source (a multi-tick frame, before its last tick).");
    m.def("interp_capture",
          []() {
              g_world.for_each_alive([](scenegraph::Instance& inst) {
                  dauntless::Pose p{};
                  if (inst.interp_track && sim_source_pose(inst, p)) {
                      g_interp.capture(interp_key(inst.id), p);
                  }
              });
          },
          "The frame-end publish: cur = the live store pose for every tracked "
          "instance with a valid sim source; a stale source is skipped (its "
          "last snapshot is kept).");
    m.def("interp_snap",
          [](scenegraph::InstanceId id) { apply_interp_snap(id); },
          py::arg("iid"),
          "prev = cur = the live store pose: a discontinuity for one instance.");
    m.def("interp_reset_all",
          []() {
              g_interp.clear();
              g_interp_drawn.clear();
              g_handover.cancel();
          },
          "Drop every snapshot, last drawn pose and the handover (scene "
          "discontinuity). Tracked flags stay; the next capture re-seeds.");
    m.def("interp_set_live",
          [](scenegraph::InstanceId id, bool live) {
              if (auto* inst = g_world.get(id)) inst->interp_live = live;
          },
          py::arg("iid"), py::arg("live"),
          "A live instance is drawn from its sim source's store pose instead "
          "of the lerp (the manually flown player).");
    m.def("interp_handover_begin",
          [](scenegraph::InstanceId id) {
              if (!g_world.is_valid(id)) return;
              const auto k = interp_key(id);
              const auto it = g_interp_drawn.find(k);
              if (it == g_interp_drawn.end()) return;
              g_handover.begin(it->second);
              g_handover_key = k;
          },
          py::arg("iid"),
          "Freeze the pose interp_compose last drew for iid and ease from it "
          "to the true drawn pose over 0.36 s (re-freezes when active). One "
          "blend, one instance; a no-op when iid was never composed.");
    m.def("interp_handover_advance",
          [](double dt) { g_handover.advance(dt); }, py::arg("dt"),
          "Move the handover window on by dt seconds.");
    m.def("interp_handover_cancel", []() { g_handover.cancel(); },
          "Drop the handover: the eased instance is drawn at its true pose.");
    m.def("interp_handover_active", []() { return g_handover.active(); },
          "True while a handover is still being eased out.");
    m.def("interp_sample",
          [](scenegraph::InstanceId id, double alpha) -> py::object {
              const auto* inst = g_world.get(id);
              dauntless::Pose p{};
              if (inst == nullptr || !interp_drawn_pose(*inst, alpha, p)) {
                  return py::none();
              }
              return py::make_tuple(
                  py::make_tuple(p.pos[0], p.pos[1], p.pos[2]),
                  py::make_tuple(p.rot[0], p.rot[1], p.rot[2], p.rot[3],
                                 p.rot[4], p.rot[5], p.rot[6], p.rot[7],
                                 p.rot[8]));
          },
          py::arg("iid"), py::arg("alpha"),
          "The DRAWN pose interp_compose draws: live or lerp, then the "
          "handover blend. Set-local, no scale, no view offset: "
          "((x, y, z), row-major rot9), or None for an untracked or stale "
          "iid or one with nothing to draw.");
    m.def("interp_compose",
          [](double alpha) {
              g_world.for_each_alive([alpha](scenegraph::Instance& inst) {
                  if (!inst.interp_compose) return;
                  dauntless::Pose p{};
                  if (!interp_drawn_pose(inst, alpha, p)) return;
                  glm::mat3 linear;
                  glm::dvec3 translation;
                  dauntless::compose_world_linear_translation(
                      p, inst.sim_scale, linear, translation);
                  // The push clears interp_compose (a push wins); restore it.
                  g_world.set_world_transform_d(
                      inst.id, linear, translation + inst.sim_view_offset);
                  inst.interp_compose = true;
                  g_interp_drawn[interp_key(inst.id)] = p;
              });
          },
          py::arg("alpha"),
          "Draw every compose-tracked instance at its drawn pose "
          "(interp_sample) times its sim scale plus its view offset, and keep "
          "that pose as its last drawn one (what a handover freezes). Call "
          "before frame(), never from it.");

    // TEST-ONLY: runs the exact per-frame store->instance sweep frame() runs,
    // without needing a GL context. Named _test_only_ (not just _debug_) so
    // its status is unmistakable at every call site — this is production
    // machinery (sync_instance_transforms_from_store, defined above) exposed
    // purely so headless tests can exercise it deterministically; it is not
    // gated behind developer mode because pytest never goes through
    // host_main.cc's argv parsing, so dauntless::is_developer_mode() would
    // read permanently false there and silently no-op every caller.
    m.def("_test_only_sync_instance_transforms",
          []() {
              dauntless::host::sync_instance_transforms_from_store();
              g_world.resolve_render_space(g_render_origin);
          },
          "Test hook: run the per-frame store->instance sweep (and the render "
          "origin resolve) that frame() runs, without needing a GL context.");

    // TEST-ONLY: the render interpolation twins (dauntless/interp_buffer.h),
    // so tests/host/test_native_interp_twin.py can pin them against the
    // deleted Python lerp's and handover smoother's recorded answers
    // (tests/fixtures/transform_buffer_vectors.json.gz) element for element.
    m.def("_test_only_interp_lerp",
          [](const std::array<double, 3>& prev_pos,
             const std::array<double, 9>& prev_rot,
             const std::array<double, 3>& cur_pos,
             const std::array<double, 9>& cur_rot, double alpha) {
              dauntless::Pose prev{}, cur{};
              std::copy(prev_pos.begin(), prev_pos.end(), prev.pos);
              std::copy(prev_rot.begin(), prev_rot.end(), prev.rot);
              std::copy(cur_pos.begin(), cur_pos.end(), cur.pos);
              std::copy(cur_rot.begin(), cur_rot.end(), cur.rot);
              const dauntless::Pose out = dauntless::lerp_pose(prev, cur, alpha);
              std::array<double, 3> pos{};
              std::array<double, 9> rot{};
              std::copy(out.pos, out.pos + 3, pos.begin());
              std::copy(out.rot, out.rot + 9, rot.begin());
              return std::make_pair(pos, rot);
          },
          py::arg("prev_pos"), py::arg("prev_rot9"), py::arg("cur_pos"),
          py::arg("cur_rot9"), py::arg("alpha"),
          "TEST ONLY: dauntless::lerp_pose, the deleted Python lerp_transform's twin. "
          "Rotations are row-major nine doubles. Returns (pos3, rot9).");
    m.def("_test_only_handover_blend",
          [](const std::array<double, 3>& frozen_pos,
             const std::array<double, 9>& frozen_rot,
             const std::array<double, 3>& truth_pos,
             const std::array<double, 9>& truth_rot, double elapsed) {
              dauntless::Pose frozen{}, truth{};
              std::copy(frozen_pos.begin(), frozen_pos.end(), frozen.pos);
              std::copy(frozen_rot.begin(), frozen_rot.end(), frozen.rot);
              std::copy(truth_pos.begin(), truth_pos.end(), truth.pos);
              std::copy(truth_rot.begin(), truth_rot.end(), truth.rot);
              dauntless::HandoverBlend blend;
              blend.begin(frozen);
              blend.advance(elapsed);
              const dauntless::Pose out = blend.blend(truth);
              std::array<double, 3> pos{};
              std::array<double, 9> rot{};
              std::copy(out.pos, out.pos + 3, pos.begin());
              std::copy(out.rot, out.rot + 9, rot.begin());
              return std::make_pair(pos, rot);
          },
          py::arg("frozen_pos"), py::arg("frozen_rot9"), py::arg("truth_pos"),
          py::arg("truth_rot9"), py::arg("elapsed"),
          "TEST ONLY: dauntless::HandoverBlend after begin(frozen) and "
          "advance(elapsed), blended toward truth. Returns (pos3, rot9).");

    m.def("set_instance_bone_palette",
          [](scenegraph::InstanceId id,
             const std::vector<std::array<float, 16>>& mats) {
              // Clamp to the shader's u_bones[kMaxBones] just like
              // build_bone_palette does, so this path can't overflow the
              // uniform array on stricter GL drivers.
              const std::size_t n = std::min(mats.size(), renderer::kMaxBones);
              std::vector<glm::mat4> palette;
              palette.reserve(n);
              // glm is column-major; Python sends each mat4 as 16 floats in
              // column-major order (column 0, then column 1, ...).
              for (std::size_t i = 0; i < n; ++i)
                  palette.push_back(glm::make_mat4(mats[i].data()));
              g_world.set_bone_palette(id, std::move(palette));
          },
          py::arg("id"), py::arg("matrices"),
          "Set an instance's skinning palette (list of column-major mat4 as "
          "16 floats). Empty list restores the model's bind pose.");
    m.def("set_officer_face",
          [](scenegraph::InstanceId id, const std::string& slot_a,
             const std::string& slot_b, float mix) {
              scenegraph::Instance* in = g_world.get(id);
              if (!in) return;
              const assets::Model* m = resolve_model(in->model_handle);
              if (!m) return;
              // Resolve a slot name to its Model::textures index; the bridge
              // pass turns that into a GL id at draw time (the texture's
              // upload may still be queued here). "neutral" (or any unknown
              // slot) -> -1, which the renderer falls back to the head's own
              // base texture for.
              auto slot_index = [&](const std::string& slot) -> int {
                  if (slot == "neutral") return -1;
                  auto it = m->face_textures.find(slot);
                  return it != m->face_textures.end() ? it->second : -1;
              };
              g_world.set_officer_face(id, slot_index(slot_a), slot_index(slot_b), mix);
          },
          py::arg("id"), py::arg("slot_a"), py::arg("slot_b"), py::arg("mix"),
          "Lip-sync: blend an officer instance's head face texture between two "
          "slots ('neutral','a','e','u','blink1','blink2','eyesclosed') by mix "
          "in [0,1]. 'neutral' = the head's own base texture. No-op for a bad "
          "id or a non-officer model.");
    m.def("set_officer_jaw",
          [](scenegraph::InstanceId id, float openness) {
              g_world.set_officer_jaw(id, openness);
          },
          py::arg("id"), py::arg("openness"),
          "Lip-sync: set an officer's jaw openness in [0,1]; drives the "
          "Bip01 Ponytail1 bone. 0 = closed (rest). No-op for a bad id.");
    m.def("add_officer_hit_sway",
          [](scenegraph::InstanceId id, float dir_x, float dir_y,
             float peak_deg, float delay_s, float rise_s, float settle_s) {
              constexpr float kDegToRad = 3.14159265358979f / 180.0f;
              g_world.add_officer_hit_sway(
                  id, dir_x, dir_y, peak_deg * kDegToRad,
                  renderer::render_now() + static_cast<double>(delay_s),
                  rise_s, settle_s);
          },
          py::arg("id"), py::arg("dir_x"), py::arg("dir_y"),
          py::arg("peak_deg"), py::arg("delay_s"), py::arg("rise_s"),
          py::arg("settle_s"),
          "Add a hit-sway impulse to an officer instance: lean toward "
          "(dir_x, dir_y) by peak_deg, starting delay_s from now, rising over "
          "rise_s and settling over settle_s. No-op for a bad id.");
    // Bind a clip onto an instance's channel table. Returns bones bound
    // (0 = dead clip on this skeleton — BC's silent no-op).
    auto bind_instance_clip = [](scenegraph::InstanceId id, int clip_index,
                                 const renderer::BindOptions& opts) -> int {
        scenegraph::Instance* in = g_world.get(id);
        if (!in) return 0;
        const assets::Model* m = resolve_model(in->model_handle);
        if (!m) return 0;
        return renderer::bind_clip(*in, *m, clip_index, opts, renderer::render_now());
    };

    m.def("set_instance_animation",
          [bind_instance_clip](scenegraph::InstanceId id, int clip_index,
                               bool loop, bool sample_at_start) {
              renderer::BindOptions o;
              o.loop = loop;
              o.root_motion = true;
              o.use_clip_base = true;
              o.hold_at_start = sample_at_start;
              bind_instance_clip(id, clip_index, o);
          },
          py::arg("iid"), py::arg("clip_index"), py::arg("loop") = false,
          py::arg("sample_at_start") = false,
          "SP2: bind model.animations[clip_index]'s name-matched tracks onto "
          "this instance's bone channels (full clip: root motion applied, "
          "omitted channels fall back to the clip's own rest pose). loop=false "
          "plays once and holds; sample_at_start holds frame 0.");

    m.def("set_instance_rest_pose",
          [](scenegraph::InstanceId id, int clip_index, bool at_start) {
              scenegraph::Instance* in = g_world.get(id);
              if (!in) return;
              const assets::Model* m = resolve_model(in->model_handle);
              if (!m) return;
              renderer::set_rest_pose(*in, *m, clip_index, at_start);
          },
          py::arg("iid"), py::arg("clip_index"), py::arg("at_start") = false,
          "Freeze the officer's placement pose: sample the clip once "
          "(at_start=true → first frame, else last) into the per-bone rest "
          "locals and unbind every channel. Snap — no blend (BC positioning).");

    m.def("restore_rest_pose",
          [](scenegraph::InstanceId id) {
              scenegraph::Instance* in = g_world.get(id);
              if (!in || !in->anim.has_rest) return;
              renderer::clear_channels(*in);
          },
          py::arg("iid"),
          "Snap the instance back to its stored rest pose (AT_DEFAULT): "
          "unbind every channel; bones fall back to the placement locals.");

    m.def("anim_blend_set",
          [](float cap_s, float short_factor, int curve) {
              if (!dauntless::is_developer_mode()) return;
              renderer::set_blend_params({cap_s, short_factor, curve});
          },
          py::arg("cap_s") = 0.34f, py::arg("short_factor") = 0.75f,
          py::arg("curve") = 0,
          "DEV ONLY (--developer; no-op otherwise): live-tune the animation "
          "blend-in dials. BC defaults: cap 0.34 s, short-clip factor 0.75, "
          "curve 0 = linear (1 = smoothstep). anim_blend_set(0, 0, 0) disables "
          "blending entirely for A/B against the structural swap.");

    m.def("play_instance_idle",
          [bind_instance_clip](scenegraph::InstanceId id, int clip_index) {
              renderer::BindOptions o;
              o.loop = true;
              o.blend = true;
              bind_instance_clip(id, clip_index, o);
          },
          py::arg("iid"), py::arg("clip_index"),
          "Loop an idle (e.g. breathing) on the clip's name-matched bones; "
          "every other bone keeps its current channel or rest local. Loops "
          "until a later bind takes its bones (per-bone last-bind-wins).");

    m.def("play_instance_gesture",
          [bind_instance_clip](scenegraph::InstanceId id, int clip_index) {
              renderer::BindOptions o;
              o.blend = true;
              bind_instance_clip(id, clip_index, o);
          },
          py::arg("iid"), py::arg("clip_index"),
          "Play a transient gesture on the clip's name-matched bones only: "
          "those bones clamp+hold at the last frame until the next bind; all "
          "other bones keep running their idle (BC's non-exclusive layering). "
          "A clip matching zero bones binds nothing — BC's exact-strcmp "
          "channel join makes dead clips silent no-ops by construction.");

    m.def("play_instance_walk",
          [bind_instance_clip](scenegraph::InstanceId id, int clip_index) {
              renderer::BindOptions o;
              o.root_motion = true;
              o.use_clip_base = true;
              o.blend = true;
              bind_instance_clip(id, clip_index, o);
          },
          py::arg("iid"), py::arg("clip_index"),
          "Play a walk clip WITH ROOT MOTION: the baked Bip01 root translation "
          "moves the character across the set. Plays once and settles at the "
          "last frame. Bones the clip does not track keep their channels "
          "(BC walk-ons are non-exclusive).");

    m.def("debug_instance_anim",
          [](scenegraph::InstanceId id) {
              py::list out;
              scenegraph::Instance* in = g_world.get(id);
              if (!in) return out;
              const assets::Model* m = resolve_model(in->model_handle);
              for (std::size_t i = 0; i < in->anim.channels.size(); ++i) {
                  const auto& ch = in->anim.channels[i];
                  if (ch.clip_index < 0) continue;
                  py::dict d;
                  d["bone"] = (m && i < m->skeleton.bones.size())
                                  ? m->skeleton.bones[i].name
                                  : std::to_string(i);
                  d["clip"] = ch.clip_index;
                  d["start"] = ch.start_wall_time;
                  d["loop"] = ch.loop;
                  d["settled"] = ch.settled;
                  d["blend_in_s"] = ch.blend_in_s;
                  out.append(d);
              }
              return out;
          },
          py::arg("iid"),
          "DEV: list this instance's BOUND bone channels "
          "[{bone, clip, start, loop, settled, blend_in_s}]. Empty for a bad "
          "id or an instance with no bound channels.");

    m.def("debug_bone_palette_row",
          [](scenegraph::InstanceId id, const std::string& bone_name)
              -> py::object {
              scenegraph::Instance* in = g_world.get(id);
              if (!in) return py::none();
              const assets::Model* m = resolve_model(in->model_handle);
              if (!m) return py::none();
              for (std::size_t i = 0; i < m->skeleton.bones.size(); ++i) {
                  if (m->skeleton.bones[i].name != bone_name) continue;
                  if (i >= in->bone_palette.size()) return py::none();
                  const glm::mat4& p = in->bone_palette[i];
                  py::list row;
                  for (int c = 0; c < 4; ++c)
                      for (int r = 0; r < 4; ++r) row.append(p[c][r]);
                  return row;
              }
              return py::none();
          },
          py::arg("iid"), py::arg("bone_name"),
          "DEV: the named bone's current 4x4 palette matrix as 16 floats "
          "(column-major), or None if the id/bone/palette is missing. Live "
          "oracle: grep stdout while printing this per frame — body bones "
          "keep oscillating through a gesture, the gesture bone plays it.");

    // ── Bridge-node (non-skinned) animation bindings ─────────────────────────
    m.def("play_instance_node_anim",
          [](scenegraph::InstanceId id, int clip_index, bool loop, bool reverse) {
              auto* in = g_world.get(id);
              if (!in) return;
              const assets::Model* m = resolve_model(in->model_handle);
              if (!m || clip_index < 0 ||
                  clip_index >= static_cast<int>(m->animations.size())) return;
              g_bridge_node_ids[id.index] = id;
              g_bridge_node_anims.play(id.index,
                                       "embedded:" + std::to_string(clip_index),
                                       m->animations[clip_index],   // owned copy
                                       renderer::render_now(), loop, reverse);
          },
          py::arg("iid"), py::arg("clip_index"), py::arg("loop") = false,
          py::arg("reverse") = false,
          "Play the instance model's embedded animations[clip_index] on its "
          "node hierarchy (non-skinned; e.g. bridge doors baked into DBridge.nif).");

    m.def("play_instance_node_clip",
          [](scenegraph::InstanceId id, const std::string& path, bool loop,
             bool reverse) {
              auto* in = g_world.get(id);
              if (!in) return;
              auto clips = assets::load_animation_clips(
                  renderer::resolve_asset_path(path));
              if (clips.empty()) return;               // NIF had no clips
              g_bridge_node_ids[id.index] = id;
              g_bridge_node_anims.play(id.index, path, std::move(clips[0]),
                                       renderer::render_now(), loop, reverse);
          },
          py::arg("iid"), py::arg("path"), py::arg("loop") = false,
          py::arg("reverse") = false,
          "Load an EXTERNAL NIF's first clip and play it on this instance's node "
          "hierarchy (e.g. db_chair_*_face_capt.nif rotating a 'console seat NN' "
          "node). The clip is held host-side; the const bridge model is never "
          "mutated.");

    m.def("stop_instance_node_anim",
          [](scenegraph::InstanceId id) {
              g_bridge_node_anims.stop(id.index);
              g_bridge_node_ids.erase(id.index);
              auto* in = g_world.get(id);
              if (in) in->node_overrides.clear();      // snap back to static
          },
          py::arg("iid"),
          "Stop any bridge-node clip on this instance and clear its node "
          "overrides (snaps the geometry back to its static pose).");

    m.def("_debug_bridge_node_anim_active_count",
          [](std::uint32_t instance_index) {
              return g_bridge_node_anims.active_count(instance_index);
          },
          py::arg("instance_index"),
          "Test-only introspection: how many bridge-node clips are active on "
          "this instance INDEX (not id). Exists so the destroy_instance "
          "stale-id purge guard can be regression-tested without a GL context.");

    m.def("instance_node_world",
          [](scenegraph::InstanceId id, const std::string& node_name,
             bool animated) -> py::object {
              auto* in = g_world.get(id);
              if (!in) return py::none();
              const assets::Model* m = resolve_model(in->model_handle);
              if (!m) return py::none();
              // Resolve robustly to the OVERRIDDEN duplicate: BC bridge models
              // NEST two nodes with the same name (e.g. "console seat 01" — an
              // outer PLACED node and its identity-local mesh child), and the
              // chair clip's override lands on the PLACED one. A naive
              // first-match could read the other (un-animated) duplicate, so a
              // coupling would see anim == rest (no motion).
              int idx = renderer::resolve_overridden_node(
                  *m, node_name, in->node_overrides);
              if (idx < 0) return py::none();
              static const std::unordered_map<int, glm::mat4> kEmpty;
              auto worlds = renderer::compose_node_worlds(
                  *m, in->world, animated ? in->node_overrides : kEmpty);
              const glm::mat4& w = worlds[idx];
              std::vector<double> out(16);             // ROW-MAJOR for Python
              for (int r = 0; r < 4; ++r)
                  for (int c = 0; c < 4; ++c) out[r * 4 + c] = w[c][r];
              // VIEW space: add back the render origin inst->world has
              // subtracted (Space pass only), in double.
              const glm::dvec3 o = view_offset_of(*in);
              out[3] += o.x; out[7] += o.y; out[11] += o.z;
              return py::cast(out);
          },
          py::arg("iid"), py::arg("node_name"), py::arg("animated") = true,
          "Return the named node's VIEW-space world transform as 16 doubles "
          "(row-major), or None if the instance/node is absent. animated=True "
          "applies the current node overrides; False composes the static "
          "locals (rest).");

    m.def("model_nodes",
          [](scenegraph::InstanceId id) {
              py::list out;
              for (const auto& b : dauntless::host::mesh_queries::instance_parts(id)) {
                  py::dict d;
                  d["name"] = b.name;
                  d["parent"] = b.parent;
                  d["candidate"] = b.candidate;
                  d["bounds_min"] = py::make_tuple(b.lo[0], b.lo[1], b.lo[2]);
                  d["bounds_max"] = py::make_tuple(b.hi[0], b.hi[1], b.hi[2]);
                  out.append(std::move(d));
              }
              return out;
          },
          py::arg("instance_id"),
          "Return [{name, parent, candidate, bounds_min, bounds_max}, ...] for "
          "every named node in this instance's model that has geometry "
          "somewhere in its subtree, bounds in SHIP units. `candidate` marks "
          "the nodes a human would call a part (renderer::model_parts).");

    // ── Per-instance decal override (SPV live preview) ───────────────────
    // Spec 2026-09-28-spv-decal-editing-design.md §2.5. Never throws: a bad
    // entry is skipped (warned once), an unknown id / a host that is down is
    // a no-op, and every per-decal fault (unknown shape, degenerate
    // projector, unloadable mask) skips that decal inside
    // build_decal_override.
    m.def("set_instance_decals",
          [](scenegraph::InstanceId id, const py::object& decals) {
              if (decals.is_none()) {
                  renderer::clear_instance_decal_override(id);
                  return;
              }
              // The host is down: nothing would drain the masks' queued
              // uploads (or the release hook would be unset).
              if (!g_window) return;
              const scenegraph::Instance* inst = g_world.get(id);
              if (inst == nullptr) return;  // stale / unknown id
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr) return;

              static std::unordered_set<std::string> warned_malformed;
              std::vector<assets::DecalRequest> requests;
              std::size_t index = 0;
              try {
                  for (auto item : decals) {
                      assets::DecalRequest req;
                      if (parse_decal_request(item, &req)) {
                          requests.push_back(std::move(req));
                      } else if (warned_malformed.insert(
                                     model->source.string() + "|" +
                                     std::to_string(index)).second) {
                          std::fprintf(stderr,
                              "set_instance_decals: malformed decal entry %zu "
                              "for %s (expected a 7-sequence of shape, origin, "
                              "u_axis, v_axis, normal, depth, mask_path); "
                              "skipping\n",
                              index, model->source.string().c_str());
                      }
                      ++index;
                  }
              } catch (const std::exception&) {
                  // `decals` itself is not iterable: nothing to draw.
                  std::fprintf(stderr,
                      "set_instance_decals: decals must be a list or None; "
                      "ignoring\n");
                  return;
              }
              renderer::set_instance_decal_override(
                  id, assets::build_decal_override(
                          *model, requests,
                          [](const std::filesystem::path& p) {
                              return g_decal_mask_cache.get(p);
                          }));
          },
          py::arg("instance_id"), py::arg("decals"),
          "Replace this instance's baked hull decals for drawing with `decals` "
          "(the load_model decal entry shape: (shape_or_empty, origin, "
          "u_axis, v_axis, normal, depth, mask_path), body frame, at most 16 "
          "entries sharing at most 4 distinct masks), "
          "or None to go back to the baked list. An empty list draws none. "
          "Masks load once per path, and again when the file mtime changes. "
          "Never raises.");
    m.def("instance_decal_override_size",
          [](scenegraph::InstanceId id) -> std::optional<std::size_t> {
              const auto* ov = renderer::instance_decal_override(id);
              if (ov == nullptr) return std::nullopt;
              return ov->decals.size();
          },
          py::arg("instance_id"),
          "Number of decals this instance's set_instance_decals override "
          "draws, or None when it draws its baked list.");

    // ── Part articulation (BoP wings) ────────────────────────────────────
    // Python owns the POSE (engine/appc/articulation.py, advanced on the sim
    // tick) and builds its matrix (part_pose.matrix4_model, the one place
    // ship units become model units); this binding just installs it.
    m.def("set_instance_node_transform",
          [](scenegraph::InstanceId id, const std::string& node_name,
             const std::vector<float>& m16) -> bool {
              // A full rigid pose per node (spec 2026-09-25 §5): the override
              // becomes M * local, M column-major in the node's PARENT
              // (model) space, MODEL units. Identity clears the override so a
              // part at its NIF pose leaves an EMPTY map (static node walk).
              if (m16.size() != 16) return false;
              auto* in = g_world.get(id);
              if (!in) return false;
              const assets::Model* m2 = resolve_model(in->model_handle);
              if (!m2) return false;
              const int idx = renderer::resolve_overridden_node(
                  *m2, node_name, in->node_overrides);
              if (idx < 0) return false;
              glm::mat4 M(1.0f);
              for (int c = 0; c < 4; ++c)
                  for (int r = 0; r < 4; ++r)
                      M[c][r] = m16[static_cast<std::size_t>(c * 4 + r)];
              if (M == glm::mat4(1.0f)) {
                  in->node_overrides.erase(idx);
                  return true;
              }
              in->node_overrides[idx] =
                  M * m2->nodes[static_cast<std::size_t>(idx)].local_transform;
              return true;
          },
          py::arg("iid"), py::arg("node_name"), py::arg("m16"),
          "Set a named node's pose: override = M * local, M a column-major "
          "4x4 (16 floats) in the node's PARENT space, MODEL units. Identity "
          "clears the override. False when the instance, model or node is "
          "absent, or m16 is not 16 values.");

    // The model handle an instance was created from. Appendage severance draws
    // a severed part as a SECOND INSTANCE OF THE SAME MODEL with every other
    // part hidden, so it needs the parent's handle to create that copy. Voxel
    // chunks never needed this because the native side instances them itself.
    m.def("instance_model",
          [](scenegraph::InstanceId id) -> scenegraph::ModelHandle {
              return dauntless::host::mesh_queries::instance_model(id);
          },
          py::arg("iid"),
          "The model handle behind an instance, or 0 when it is absent.");

    // Hide or show ONE named node's whole subtree, by overriding its local
    // transform with the ZERO matrix: compose_node_worlds chains
    // parent_world * local, so every descendant collapses to a point and its
    // triangles become zero-area (drawn, but covering no pixels).
    //
    // Used by appendage severance to take a wing off the ship and to show ONLY
    // that wing on its debris chunk -- both are the same model, so one binding
    // serves both ends. Reuses the articulation override map rather than adding
    // a second per-node channel: hide and rotate write the SAME
    // node_overrides[idx] slot, so whichever one is called LAST wins outright
    // -- there is no ordering or priority enforced here in C++.
    //
    // That means a re-posed transform call on an already-hidden node WOULD
    // overwrite the hide (and, with the identity, ERASE it permanently). This
    // binding cannot see severance state to refuse that call, so the
    // guarantee that it never happens lives entirely on the Python side:
    // host_loop._sync_ship_articulation skips any part
    // part_severance.is_detached() reports as gone before it ever reaches
    // set_instance_node_transform, and articulation.part_transform_point
    // applies the same guard to mount points. See
    // tests/unit/test_part_severance.py's render-sync regression test for the
    // failure this once was.
    m.def("set_instance_node_hidden",
          [](scenegraph::InstanceId id, const std::string& node_name,
             bool hidden) -> bool {
              auto* in = g_world.get(id);
              if (!in) return false;
              const assets::Model* m2 = resolve_model(in->model_handle);
              if (!m2) return false;
              const int idx = renderer::resolve_overridden_node(
                  *m2, node_name, in->node_overrides);
              if (idx < 0) return false;
              if (hidden) {
                  in->node_overrides[idx] = glm::mat4(0.0f);
              } else {
                  in->node_overrides.erase(idx);
              }
              return true;
          },
          py::arg("iid"), py::arg("node_name"), py::arg("hidden"),
          "Collapse (or restore) a named node's subtree. Hiding writes the zero "
          "matrix as its local transform; showing erases the override, so the "
          "node returns to the model's authored local. False when the instance, "
          "model or node is absent.");

    m.def("clear_instance_node_overrides",
          [](scenegraph::InstanceId id) -> bool {
              auto* in = g_world.get(id);
              if (!in) return false;
              in->node_overrides.clear();
              return true;
          },
          py::arg("iid"),
          "Drop every node override on an instance (returns it to its static "
          "pose). False when the instance is absent.");

    m.def("instance_surface_points",
          [](scenegraph::InstanceId id, bool drawn) -> py::object {
              auto* in = g_world.get(id);
              if (!in) return py::none();
              const assets::Model* mdl = resolve_model(in->model_handle);
              if (!mdl) return py::none();
              std::vector<std::tuple<double, double, double>> out;
              out.reserve(mdl->surface_points.size());
              if (!drawn && in->sim_xform_index >= 0) {
                  // The hit pose (sim unless its source is stale): its
                  // translation is already VIEW space, in double.
                  const HitPose hp = hit_pose_of(*in, false);
                  for (const glm::vec3& p : mdl->surface_points) {
                      const glm::dvec3 w =
                          glm::dvec3(hp.linear * p) + hp.translation;
                      out.emplace_back(w.x, w.y, w.z);
                  }
                  return py::cast(out);
              }
              const glm::dvec3 o = view_offset_of(*in);
              for (const glm::vec3& p : mdl->surface_points) {
                  glm::vec4 w = in->world * glm::vec4(p, 1.0f);  // model -> render
                  out.emplace_back(w.x + o.x, w.y + o.y, w.z + o.z);
              }
              return py::cast(out);
          },
          py::arg("iid"), py::arg("drawn") = false,
          "VIEW-space sample of the instance model's hull surface points "
          "(spread across the hull) for VFX anchoring and "
          "GetRandomPointOnModel: on the SIM pose when a sim source is set, "
          "else -- or with drawn=True -- on the drawn pose.");

    m.def("load_animation_clips",
          [](const std::string& path) {
              py::list clips_out;
              for (const auto& clip :
                   assets::load_animation_clips(renderer::resolve_asset_path(path))) {
                  py::dict d;
                  d["name"] = clip.name;
                  d["duration"] = clip.duration_seconds;
                  py::list tracks_out;
                  for (const auto& tr : clip.tracks) {
                      py::dict td;
                      td["node"] = tr.target_node_name;
                      py::list tl;
                      for (const auto& k : tr.translation)
                          tl.append(py::make_tuple(k.time, k.value.x,
                                                   k.value.y, k.value.z));
                      td["translation"] = tl;
                      py::list rl;
                      for (const auto& k : tr.rotation)
                          rl.append(py::make_tuple(k.time, k.value.x,
                                                   k.value.y, k.value.z,
                                                   k.value.w));
                      td["rotation"] = rl;
                      tracks_out.append(td);
                  }
                  d["tracks"] = tracks_out;
                  clips_out.append(d);
              }
              return clips_out;
          },
          py::arg("path"),
          "Parse a NIF's keyframe controllers into animation clips: "
          "[{name, duration, tracks:[{node, translation:[(t,x,y,z)], "
          "rotation:[(t,x,y,z,w)]}]}]. Quaternions are (x,y,z,w).");
    m.def("set_visible",
          [](scenegraph::InstanceId id, bool v) {
              dauntless::host::instance_ops::set_visible(id, v);
          },
          py::arg("id"), py::arg("visible"));
    m.def("instance_visible",
          [](scenegraph::InstanceId id) -> py::object {
              const scenegraph::Instance* inst = g_world.get(id);
              if (inst == nullptr) return py::none();
              return py::bool_(inst->visible);
          },
          py::arg("id"),
          "The renderer's visible flag for the instance (None for a stale "
          "id): the state the hide mask's flush (hide_mask.h) and the other "
          "set_visible writers left.");
    m.def("set_rim_eligible",
          [](scenegraph::InstanceId id, bool eligible) {
              g_world.set_rim_eligible(id, eligible);
          },
          py::arg("id"), py::arg("eligible"),
          "Mark an instance as a ship hull eligible for the Fresnel rim "
          "term. Default false (planets stay rim-free).");
    m.def("set_rim_strength",
          [](scenegraph::InstanceId id, float strength) {
              g_world.set_rim_strength(id, strength);
          },
          py::arg("id"), py::arg("strength"),
          "Fresnel rim intensity for a rim-eligible instance. Authored by "
          "the hardpoint stats' 'SpecularCoef'; defaults to 0.1 when the "
          "ship does not define one.");
    m.def("set_instance_rigged",
          [](scenegraph::InstanceId id, bool rigged) -> bool {
              auto* in = g_world.get(id);
              if (in == nullptr) return false;
              in->rigged = rigged;
              return true;
          },
          py::arg("iid"), py::arg("rigged"),
          "Flag an instance as carrying an articulation rig. A rigged hull at "
          "the identity pose (no node overrides) still files each wear hit on "
          "the part it struck, so the damage follows the part when it swings "
          "(layered damage phase 4). False for a stale id.");
    m.def("set_surface_rock",
          [](scenegraph::InstanceId id, bool rock) {
              g_world.set_surface_rock(id, rock);
          },
          py::arg("id"), py::arg("rock"),
          "Mark an instance as rock: rock craters, no venting, grey debris.");
    m.def("set_emissive_scale",
          [](scenegraph::InstanceId id, float scale) {
              g_world.set_emissive_scale(id, scale);
          },
          py::arg("id"), py::arg("scale"),
          "Scale an instance's self-illumination (material emissive + glow "
          "map). 1.0 = normal, 0.0 = destroyed/dark hull.");
    m.def("set_instance_atmosphere",
          [](scenegraph::InstanceId id, py::object params) {
              scenegraph::Instance::Atmosphere a;
              if (!params.is_none()) {
                  auto t = params.cast<py::tuple>();
                  auto c = t[0].cast<std::array<float, 3>>();
                  auto s = t[1].cast<std::array<float, 3>>();
                  a.enabled = true;
                  a.color = {c[0], c[1], c[2]};
                  a.sunset_color = {s[0], s[1], s[2]};
                  a.thickness = t[2].cast<float>();
                  a.density = t[3].cast<float>();
                  a.limb = t[4].cast<float>();
                  // intensity (shell-halo brightness multiplier only) is an
                  // OPTIONAL 6th element added after this binding shipped;
                  // a 5-tuple caller keeps the struct default (9.0).
                  if (t.size() >= 6) a.intensity = t[5].cast<float>();
                  // mie (grey Mie strength) is an OPTIONAL 7th element;
                  // 5- and 6-tuple callers keep the struct default (0.2).
                  if (t.size() >= 7) a.mie = t[6].cast<float>();
              }
              g_world.set_atmosphere(id, a);
          },
          py::arg("id"), py::arg("params"),
          "Planet atmosphere (spec 2026-10-07): None disables; else "
          "(color, sunset_color, thickness, density, limb[, intensity[, mie]]), "
          "colours linear RGB; intensity defaults to 9.0 and mie to 0.2 "
          "when omitted.");
    m.def("set_instance_surface",
          [](scenegraph::InstanceId id, py::object params) {
              scenegraph::Instance::Surface s;
              if (!params.is_none()) {
                  auto t = params.cast<py::tuple>();
                  if (t.size() != 8) throw py::value_error("set_instance_surface: expected an 8-tuple");
                  s.type = t[0].cast<int>();
                  // type indexes the 6-entry live-params table (0 none .. 5 ocean).
                  if (s.type < 0 || s.type > 5)
                      throw py::value_error("set_instance_surface: type must be in [0, 5]");
                  auto o = t[1].cast<std::array<float, 3>>();
                  s.ocean = {o[0], o[1], o[2]};
                  s.has_ocean = t[2].cast<bool>();
                  s.ocean_tol = t[3].cast<float>();
                  s.strength = t[4].cast<float>();
                  s.albedo = t[5].cast<float>();
                  s.scale = t[6].cast<float>();
                  s.seed = t[7].cast<std::uint32_t>();
              }
              g_world.set_surface(id, s);
          },
          py::arg("id"), py::arg("params"),
          "Planet surface detail (spec 2026-10-08): None disables; else "
          "(type, ocean_rgb, has_ocean, ocean_tolerance, strength, albedo, scale, seed).");

    // ── Planet surface-detail developer tuning (spec 2026-10-08 §7) ────────
    m.def("planet_detail_target_type",
          []() -> int {
              // Main's mirror of the target the last retired draw chose
              // (publish): the dial readout asks every frame.
              if (!g_planet_detail_target) return 0;
              const scenegraph::Instance* inst = g_world.get(*g_planet_detail_target);
              return inst ? inst->surface.type : 0;
          },
          "The planet surface-detail clipmap's current target's Surface.type, "
          "or 0 (none) with no target.");
    m.def("get_surface_type_params",
          [](int type) {
              if (type < 0 || type > 5)
                  throw py::value_error("get_surface_type_params: type out of range");
              return type_params_to_dict(surface_type_params_shadow()[
                  static_cast<std::size_t>(type)]);
          },
          py::arg("type"),
          "The live (dev-tunable) TypeParams for one surface type, as a dict.");
    m.def("set_surface_type_params",
          [](int type, py::dict params) {
              if (type < 0 || type > 5)
                  throw py::value_error("set_surface_type_params: type out of range");
              // The draw's bake reads live_params on the render side; main
              // reads and edits its own copy (never live_params, which the
              // render thread may be writing), and the whole new value goes
              // over (parsed here, where an unknown key raises). Two sets
              // in a row both land: each starts from main's copy.
              const auto t = static_cast<renderer::planet_detail::SurfaceType>(type);
              renderer::planet_detail::TypeParams p =
                  surface_type_params_shadow()[static_cast<std::size_t>(type)];
              apply_type_params_from_dict(p, params);
              surface_type_params_shadow()[static_cast<std::size_t>(type)] = p;
              render_post([t, p] { renderer::planet_detail::live_params(t) = p; });
          },
          py::arg("type"), py::arg("params"),
          "Write named fields into live_params(type); unknown keys raise. Shape "
          "fields (base_wavelength_gu, max_octaves, gain, ridged, amplitude, "
          "crack_width, stretch, warp) change the baked field's shape_hash, "
          "which PlanetDetailPass detects and cold-refills; the other fields "
          "apply at the next bake with no extra wiring.");
    m.def("set_planet_detail_budget",
          [](long long cost) {
              render_post([cost] { if (g_planet_detail) g_planet_detail->set_budget(cost); });
          },
          py::arg("cost"),
          "Per-frame bake cost budget for the planet surface-detail clipmap "
          "(spec default 65536*8).");
    m.def("set_planet_detail_debug",
          [](bool on) {
              render_post([on] { if (g_planet_detail) g_planet_detail->set_debug(on); });
          },
          py::arg("on"), "Tint the sampled clipmap level (debug visualisation).");

    m.def("create_bridge_instance",
          [](scenegraph::ModelHandle h) {
              auto id = g_world.create_instance(h);
              g_world.set_pass(id, scenegraph::Pass::Bridge);
              return id;
          },
          py::arg("model"),
          "Like create_instance but tags the new instance for the bridge pass.");

    m.def("create_comm_instance",
          [](scenegraph::ModelHandle h) {
              auto id = g_world.create_instance(h);
              g_world.set_pass(id, scenegraph::Pass::Comm);
              return id;
          },
          py::arg("model"),
          "Like create_instance but tags the new instance for the comm pass.");

    m.def("set_comm_set_id",
          [](scenegraph::InstanceId id, unsigned int set_id) {
              g_world.set_comm_set_id(id, set_id);
          },
          py::arg("iid"), py::arg("set_id"));

    // Developer-only (SP1): load a skinned character NIF and spawn one instance
    // framed in front of the active camera, tagged for the active pass (bridge
    // or space), with identity rotation. Character body textures live next to
    // the NIF (e.g. BodyMaleL/body.tga), so the texture search path is the NIF's
    // own directory. Reuses load_model_impl/create_instance/set_world_transform
    // — no special skinned-spawn path is needed: a non-empty skeleton routes the
    // instance through the skinned draw branch automatically.
    m.def("spawn_test_character",
          [](const std::string& nif_path) {
              std::filesystem::path tex_dir =
                  std::filesystem::path(nif_path).parent_path();
              auto handle = load_model_impl(nif_path, py::cast(tex_dir.string()),
                                            py::none(), py::none(), 1.0f, false, false,
                                            {});
              auto id = g_world.create_instance(handle);

              // The host owns the cameras + pass state, so it places the
              // character in front of the *active* camera (bridge if the bridge
              // pass is live, else the space/exterior camera) and tags the
              // *active* pass, so the preview is visible wherever we are.
              const bool bridge = g_bridge_pass_enabled && g_bridge_pass;
              const scenegraph::Camera& cam = bridge ? g_bridge_camera : g_camera;

              // Bounds-aware framing: the instance has an identity transform
              // (scale 1), so the model-local AABB is the world-space AABB. Use
              // the center→corner distance (length of the AABB half-extents),
              // matching get_instance_bounds, and the AABB center to recentre —
              // a character NIF's origin sits at its feet, so placing the origin
              // (rather than the centre) on the view ray rides the body up out of
              // frame. Fall back to a sane radius if the model has no CPU bounds.
              float radius = 3.0f;
              glm::vec3 center(0.0f);
              if (const assets::Model* model = resolve_model(handle)) {
                  const renderer::Aabb box = renderer::compute_model_aabb(*model);
                  const float r = glm::length(box.half_extents);
                  if (r > 0.0f) radius = r;
                  center = box.center;
              }

              glm::vec3 fwd = cam.target - cam.eye;
              const float len = glm::length(fwd);
              fwd = (len > 1e-4f) ? fwd / len : glm::vec3(0.0f, 0.0f, -1.0f);
              // Frame point ~2.5 radii ahead (margin around the body), then shift
              // so the AABB *centre* lands there rather than the model origin.
              const glm::vec3 frame_point = cam.eye + fwd * (radius * 2.5f);
              const glm::vec3 pos = frame_point - center;

              // `pos` is in the camera's space. The space camera is pushed in
              // RENDER space (relative to g_render_origin, the origin Python
              // set alongside it), and set_world_transform_d takes VIEW
              // space -- so add the origin back once, or the resolve would
              // subtract it a second time. The bridge camera is not Space.
              const glm::dvec3 view_pos =
                  glm::dvec3(pos) + (bridge ? glm::dvec3(0.0) : g_render_origin);
              g_world.set_pass(id, bridge ? scenegraph::Pass::Bridge
                                          : scenegraph::Pass::Space);
              g_world.set_world_transform_d(id, glm::mat3(1.0f), view_pos);
              return id;
          },
          py::arg("nif_path"),
          "Developer-only: spawn a skinned NIF framed in front of the active "
          "camera, tagged for the active pass (bridge or space). Returns its "
          "InstanceId.");

    // SP3: compose a bridge officer from a body NIF (skinned, owns the Bip01
    // skeleton + animations) and a separate head NIF. The head's meshes are
    // welded onto the body skeleton (authored multi-bone skin weights kept,
    // remapped by name onto body bone indices, with alias bones absorbing
    // any bind-pose mismatch) so the pair renders as ONE skinned bridge
    // instance sharing one skeleton + palette.
    //
    // body_tex / head_tex are per-officer skin FILE paths (str), resolved by
    // the caller the same way NIF paths are (absolute, or relative to cwd).
    // BC officer skins are differently-NAMED .tga files than the basename the
    // NIF embeds ("body.tga"), so a search-dir lookup can never select them;
    // compose_officer_model overrides the loaded material's Base stage via
    // set_base_texture. Empty / omitted -> keep the NIF's authored default; a
    // missing path warns and keeps the default (never crashes).
    //
    // Returns a fresh ModelHandle for the composed model (not deduped/cached —
    // each composed officer is a distinct asset). Mirrors load_model_impl's
    // handle registration.
    m.def("assemble_officer",
          [](const std::string& body_nif, const std::string& head_nif,
             const py::object& body_tex, const py::object& head_tex,
             const py::object& placement_nif, bool sample_at_start,
             const py::dict& face_images)
              -> scenegraph::ModelHandle {
              if (!g_window) {
                  throw std::runtime_error(
                      "assemble_officer: init must be called first "
                      "(asset uploads are queued for the host's frame())");
              }
              auto as_path = [](const py::object& o)
                  -> std::filesystem::path {
                  if (o.is_none()) return {};
                  return std::filesystem::path(o.cast<std::string>());
              };

              // Lip-sync face textures: {slot: path}. None values skipped.
              std::map<std::string, std::filesystem::path> faces;
              for (auto item : face_images) {
                  if (item.second.is_none()) continue;
                  faces[item.first.cast<std::string>()] =
                      std::filesystem::path(item.second.cast<std::string>());
              }

              assets::Model composed = assets::compose_officer_model(
                  body_nif, as_path(body_tex),
                  head_nif, as_path(head_tex),
                  "Bip01 Head", faces);

              // SP2: keep the skeleton; load the placement clip so the
              // per-frame animation updater can pose it through the GPU bone
              // palette. No node-walk, no skeleton clear. The Python caller
              // forwards sample_at_start to set_instance_animation (it picks the
              // clip START for "move-to-L1" clips), so it is unused here.
              (void)sample_at_start;
              const std::filesystem::path placement = as_path(placement_nif);
              if (!placement.empty()) {
                  composed.animations = assets::load_animation_clips(placement);
              }

              // Register as a new handle. compose_officer_model bypasses
              // g_cache (it builds owned, mutable models so the head's textures
              // can be moved into the body), so we wrap the composed model in a
              // shared_ptr<const Model> directly — the same handle type the
              // cache hands out. nif_path is the body NIF for diagnostics; this
              // entry is never matched by load_model_impl's dedupe (it compares
              // against single-NIF loads), which is intended.
              // Resolution 1: store as non-const shared_ptr so that
              // load_instance_clip can later const_cast the pointer and append
              // clips without UB.  The implicit conversion to ModelHandle
              // (shared_ptr<const Model>) is valid and the externally-visible
              // type is unchanged.
              assets::ModelHandle handle =
                  std::make_shared<assets::Model>(std::move(composed));
              LoadedModel lm;
              lm.nif_path   = std::filesystem::path(body_nif);
              lm.handle     = std::move(handle);
              lm.is_officer = true;
              g_loaded_models.push_back(std::move(lm));
              return static_cast<scenegraph::ModelHandle>(g_loaded_models.size());
          },
          py::arg("body_nif"), py::arg("head_nif"),
          py::arg("body_tex") = py::none(), py::arg("head_tex") = py::none(),
          py::arg("placement_nif") = py::none(),
          py::arg("sample_at_start") = false,
          py::arg("face_images") = py::dict(),
          "Developer/SP3: compose a bridge officer from a body NIF + head NIF, "
          "grafting the head onto the body's 'Bip01 Head' node. "
          "body_tex/head_tex are per-officer skin .tga FILE paths (str) that "
          "override the body/head materials' Base stage; omit to keep the NIF "
          "default. If placement_nif (str) is given, its placement clip is "
          "loaded into the composed model's animations[0] (the skeleton is "
          "KEPT); the caller then calls set_instance_animation to play it "
          "through the GPU bone palette. sample_at_start is unused here (the "
          "caller forwards it to set_instance_animation). Returns a "
          "ModelHandle.");

    // Task 4: attach a gesture/reaction NIF's animation clips to an already-
    // assembled officer model at runtime.  Returns the first new clip index so
    // the caller can drive set_instance_animation with it.
    //
    // Idempotent per (model, path): if the same path has already been appended
    // to this instance's model the stored index is returned without re-appending,
    // so the Task-5 controller can call this freely on every gesture start.
    m.def("load_instance_clip",
          [](scenegraph::InstanceId id, const std::string& path) -> int {
              auto* inst = g_world.get(id);
              if (!inst) return -1;
              auto h = inst->model_handle;
              if (h == 0 || h > static_cast<scenegraph::ModelHandle>(
                                     g_loaded_models.size())) return -1;
              auto& lm = g_loaded_models[h - 1];

              // Guard: only officer models (assemble_officer) own a mutable
              // Model underneath the const ModelHandle. Cache-loaded models
              // (load_model_impl, is_officer=false) are genuinely const —
              // const_cast on them is undefined behaviour and must never happen.
              if (!lm.is_officer) return -1;

              // Idempotency: if we've already appended clips from this path,
              // return the cached first-clip index without touching the model.
              auto it = lm.appended_clips.find(path);
              if (it != lm.appended_clips.end()) return it->second;

              // assemble_officer stored a non-const Model under the const
              // ModelHandle, so const_cast is defined behaviour here (the
              // is_officer guard above ensures we never reach this for
              // cache-loaded const models).
              assets::Model* m_ptr =
                  const_cast<assets::Model*>(lm.handle.get());
              if (!m_ptr) return -1;

              int first = static_cast<int>(m_ptr->animations.size());
              for (auto& clip :
                       assets::load_animation_clips(
                           renderer::resolve_asset_path(path))) {
                  m_ptr->animations.push_back(std::move(clip));
              }
              if (static_cast<int>(m_ptr->animations.size()) == first)
                  return -1;  // NIF had no clips — nothing appended

              lm.appended_clips[path] = first;
              return first;
          },
          py::arg("iid"), py::arg("path"),
          "Append a NIF's animation clips to this officer instance's model. "
          "Returns the first new clip index (>= 1 when a placement clip is at "
          "index 0), or -1 on failure. Idempotent: repeated calls with the same "
          "path return the same index without re-appending. Officer models are "
          "per-instance (assemble_officer never dedupes), so this is safe.");

    m.def("set_bridge_camera",
          [](std::tuple<float,float,float> eye,
             std::tuple<float,float,float> target,
             std::tuple<float,float,float> up,
             float fov_y_rad, float near, float far) {
              g_bridge_camera.eye    = {std::get<0>(eye),    std::get<1>(eye),    std::get<2>(eye)};
              g_bridge_camera.target = {std::get<0>(target), std::get<1>(target), std::get<2>(target)};
              g_bridge_camera.up     = {std::get<0>(up),     std::get<1>(up),     std::get<2>(up)};
              g_bridge_camera.fov_y_rad = fov_y_rad;
              g_bridge_camera.near = near;
              g_bridge_camera.far  = far;
              if (g_window) {
                  int fw = 0, fh = 0;
                  g_window->framebuffer_size(&fw, &fh);
                  if (fh > 0) g_bridge_camera.aspect = static_cast<float>(fw) / static_cast<float>(fh);
              }
          },
          py::arg("eye"), py::arg("target"), py::arg("up"),
          py::arg("fov_y_rad"), py::arg("near"), py::arg("far"),
          "Set the bridge pass camera. No-op until bridge_pass_set_enabled(True).");

    m.def("bridge_pass_set_enabled",
          [](bool enabled) { g_bridge_pass_enabled = enabled; },
          py::arg("enabled"),
          "Enable or disable the bridge render pass.");
    m.def("set_viewscreen_model",
          [](unsigned long long h) { g_settings.bridge.viewscreen_model = h; });
    m.def("set_viewscreen_off_texture",
          [](const std::string& path) {
              g_settings.bridge.viewscreen_off_texture = path;
          }, py::arg("path"));
    m.def("set_viewscreen_enabled",
          [](bool on) { g_viewscreen_enabled = on; });
    m.def("set_viewscreen_brightness",
          [](float b) { g_settings.bridge.viewscreen_brightness = b; },
          py::arg("b"));
    m.def("set_viewscreen_comm_source",
          [](unsigned int set_id,
             std::tuple<float,float,float> eye,
             std::tuple<float,float,float> target,
             std::tuple<float,float,float> up,
             float fov_y_rad, float near, float far) {
              g_comm_source.active = true;
              g_comm_source.set_id = set_id;
              g_comm_source.cam.eye    = {std::get<0>(eye),    std::get<1>(eye),    std::get<2>(eye)};
              g_comm_source.cam.target = {std::get<0>(target), std::get<1>(target), std::get<2>(target)};
              g_comm_source.cam.up     = {std::get<0>(up),     std::get<1>(up),     std::get<2>(up)};
              g_comm_source.cam.fov_y_rad = fov_y_rad;
              g_comm_source.cam.near = near;
              g_comm_source.cam.far  = far;
          },
          py::arg("set_id"), py::arg("eye"), py::arg("target"),
          py::arg("up"), py::arg("fov_y_rad"), py::arg("near"), py::arg("far"));
    m.def("clear_viewscreen_comm_source",
          []() { g_comm_source.active = false; });
    m.def("set_viewscreen_scene_source",
          [](std::tuple<float,float,float> eye,
             std::tuple<float,float,float> target,
             std::tuple<float,float,float> up,
             float fov_y_rad, float near, float far) {
              g_scene_source.active = true;
              g_scene_source.cam.eye    = {std::get<0>(eye),    std::get<1>(eye),    std::get<2>(eye)};
              g_scene_source.cam.target = {std::get<0>(target), std::get<1>(target), std::get<2>(target)};
              g_scene_source.cam.up     = {std::get<0>(up),     std::get<1>(up),     std::get<2>(up)};
              g_scene_source.cam.fov_y_rad = fov_y_rad;
              g_scene_source.cam.near = near;
              g_scene_source.cam.far  = far;
          },
          py::arg("eye"), py::arg("target"), py::arg("up"),
          py::arg("fov_y_rad"), py::arg("near"), py::arg("far"));
    m.def("clear_viewscreen_scene_source",
          []() { g_scene_source.active = false; });
    m.def("set_viewscreen_target_instance",
          [](py::object iid) {
              if (py::isinstance<scenegraph::InstanceId>(iid)) {
                  g_viewscreen_target = iid.cast<scenegraph::InstanceId>();
              } else if (py::isinstance<py::int_>(iid) && iid.cast<long long>() == -1) {
                  g_viewscreen_target.reset();
              } else {
                  throw py::type_error(
                      "set_viewscreen_target_instance: an InstanceId, or -1 for none");
              }
          },
          py::arg("iid"),
          "The viewscreen feed's target hull (an InstanceId), or -1 for none. On "
          "the viewscreen render only this hull draws decks and rooms behind its "
          "holes; every other hull's holes are painted as far wreckage.");
    m.def("set_viewscreen_static_source",
          [](std::vector<std::string> paths) {
              // Stored: the pass loads the frames at its next draw.
              if (g_viewscreen_static_pass)
                  g_viewscreen_static_pass->set_textures(paths);
          }, py::arg("paths"));
    m.def("set_viewscreen_bars",
          [](const std::string& name, const std::string& detail,
             std::tuple<int,int,int> dot) {
              g_viewscreen_bars.visible = true;
              g_viewscreen_bars.name = name;
              g_viewscreen_bars.detail = detail;
              g_viewscreen_bars.dot_rgb = {std::get<0>(dot) / 255.0f,
                                           std::get<1>(dot) / 255.0f,
                                           std::get<2>(dot) / 255.0f};
          }, py::arg("name"), py::arg("detail"), py::arg("dot_rgb"));
    m.def("clear_viewscreen_bars",
          []() { g_viewscreen_bars.visible = false; });
    m.def("set_viewscreen_static",
          [](bool on, float intensity) {
              g_viewscreen_static.on = on;
              g_viewscreen_static.intensity = intensity;
          }, py::arg("on"), py::arg("intensity"));

    m.def("set_camera",
          [](std::tuple<float,float,float> eye,
             std::tuple<float,float,float> target,
             std::tuple<float,float,float> up,
             float fov_y_rad, float near, float far) {
              g_camera.eye = {std::get<0>(eye), std::get<1>(eye), std::get<2>(eye)};
              g_camera.target = {std::get<0>(target), std::get<1>(target), std::get<2>(target)};
              g_camera.up = {std::get<0>(up), std::get<1>(up), std::get<2>(up)};
              g_camera.fov_y_rad = fov_y_rad;
              g_camera.near = near;
              g_camera.far = far;
              if (g_window) {
                  int fw = 0, fh = 0;
                  g_window->framebuffer_size(&fw, &fh);
                  if (fh > 0) g_camera.aspect = static_cast<float>(fw) / static_cast<float>(fh);
              }
          },
          py::arg("eye"), py::arg("target"), py::arg("up"),
          py::arg("fov_y_rad"), py::arg("near"), py::arg("far"));

    m.def("set_lighting",
          [](std::tuple<float,float,float> ambient,
             const std::vector<std::tuple<
                 std::tuple<float,float,float>,
                 std::tuple<float,float,float>>>& directionals) {
              g_lighting.ambient = {std::get<0>(ambient),
                                    std::get<1>(ambient),
                                    std::get<2>(ambient)};
              int n = std::min(static_cast<int>(directionals.size()),
                               renderer::Lighting::MaxDirectionals);
              g_lighting.directional_count = n;
              for (int i = 0; i < n; ++i) {
                  const auto& [dir, col] = directionals[i];
                  glm::vec3 d{std::get<0>(dir), std::get<1>(dir), std::get<2>(dir)};
                  float len = glm::length(d);
                  g_lighting.directional_dir_ws[i] =
                      (len > 1e-6f) ? d / len : glm::vec3(0.0f, 1.0f, 0.0f);
                  g_lighting.directional_color[i] = {
                      std::get<0>(col), std::get<1>(col), std::get<2>(col)};
              }
              // Resolve the gradient ONCE PER FRAME, here -- not in the draw
              // path. submit_opaque_instance runs per instance, so reducing
              // the lights there would repeat this for every ship.
              resolve_ambient_gradient();
          },
          py::arg("ambient"), py::arg("directionals"),
          "Set the global lighting state used by the next frame()'s opaque pass.");

    m.def("set_bridge_lighting",
          [](std::tuple<float,float,float> ambient,
             const std::vector<std::tuple<
                 std::tuple<float,float,float>,
                 std::tuple<float,float,float>>>& directionals) {
              g_bridge_lighting.ambient = {std::get<0>(ambient),
                                           std::get<1>(ambient),
                                           std::get<2>(ambient)};
              int n = std::min(static_cast<int>(directionals.size()),
                               renderer::Lighting::MaxDirectionals);
              g_bridge_lighting.directional_count = n;
              for (int i = 0; i < n; ++i) {
                  const auto& [dir, col] = directionals[i];
                  glm::vec3 d{std::get<0>(dir), std::get<1>(dir), std::get<2>(dir)};
                  float len = glm::length(d);
                  g_bridge_lighting.directional_dir_ws[i] =
                      (len > 1e-6f) ? d / len : glm::vec3(0.0f, 1.0f, 0.0f);
                  g_bridge_lighting.directional_color[i] = {
                      std::get<0>(col), std::get<1>(col), std::get<2>(col)};
              }
          },
          py::arg("ambient"), py::arg("directionals"),
          "Set the bridge pass's lighting state, applied each frame() when "
          "the bridge pass is enabled. Separate from set_lighting (which "
          "feeds the space scene).");

    m.def("set_bridge_ambient_tint",
          [](float r, float g, float b) {
              g_bridge_ambient_tint = glm::vec3(r, g, b);
          },
          py::arg("r"), py::arg("g"), py::arg("b"),
          "Ambient colour for the bridge INTERIOR render only (white = none): "
          "the bridge's own colour for the shown status, multiplied in beside "
          "set_bridge_ambient_scale. Never the comm-set viewscreen feed.");

    m.def("set_bridge_ambient_scale",
          [](float s) {
              g_bridge_ambient_scale = s;

          },
          py::arg("scale"),
          "Ambient multiplier for the bridge INTERIOR render only: the "
          "alert-level scale (engine/bridge_lighting.py: green x1.5, "
          "yellow/red x1.0). The comm-set viewscreen feed always renders with the "
          "unscaled bridge lighting, so viewscreen brightness stays constant "
          "across alert levels. Default 1.0.");

    m.def("set_bridge_alert_level",
          [](int level) {
              g_bridge_alert_level = level;

          },
          py::arg("level"),
          "Bridge state (0 green, 1 yellow, 2 red, 3 offline, 4 special; anything else reads as "
          "green) choosing each bridge material's emissive sibling map "
          "(<stem>_emissive / _emissive_y / _emissive_r, falling back to the "
          "default). Main bridge view only; comm sets show the default. Hard "
          "switch. Default 0; init() and shutdown() reset it.");

    m.def("set_bridge_quality",
          [](int q) {
              g_bridge_quality = renderer::clamp_bridge_quality(q);

          },
          py::arg("level"),
          "Bridge rendering quality: 0 Low, 1 Medium (default), 2 High. "
          "Out-of-range clamps. Drives the bridge AO's sample count and "
          "target resolution scale.");

    m.def("reload_bridge_panels",
          [] {
              render_post([] { if (g_bridge_pass) g_bridge_pass->reload_panels(); });
          },
          "Developer reload: re-probe every Lottie bridge panel's files and "
          "clear the warning set. No-op before the bridge pass exists.");

    // The Bridge Editor's Refresh (spec 2026-12-14-bridge-editor-refresh):
    // the instance's interior model is built again from the files on disk
    // and swapped in under the SAME model handle, so the instance and all
    // that is keyed by handle or mesh index (overrides, glow, spots,
    // projections, the highlight) carry over. The build runs here, on main;
    // its GL uploads are queued like any load's, the old model's GL objects
    // are freed once no frame in flight draws it, and the bridge pass is told
    // on the render side (boxes, Lottie panels, probes).
    m.def("reload_bridge_model",
          [](py::object instance_id) -> py::object {
              if (instance_id.is_none() || !g_cache) return py::none();
              scenegraph::Instance* inst = nullptr;
              try {
                  inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
              } catch (const py::cast_error&) {
                  inst = nullptr;   // not an InstanceId: treated as stale
              }
              if (inst == nullptr) return py::none();
              const auto h = inst->model_handle;
              if (h == 0 || h > g_loaded_models.size()) return py::none();
              LoadedModel& lm = g_loaded_models[h - 1];
              if (!lm.interior_load) return py::none();
              const auto args = lm.interior_load;
              assets::ReloadReport report;
              py::dict out;
              py::list failed;
              try {
                  auto fresh = g_cache->reload(
                      lm.nif_path, args->search_paths, args->replacements,
                      args->decals, 1.0f, /*geosphere=*/false, /*interior=*/true,
                      args->overlay_dirs, &report, lm.handle);
                  out["textures"] = static_cast<int>(fresh->textures.size());
                  lm.handle = std::move(fresh);
                  out["error"] = "";
              } catch (const std::exception& e) {
                  // The NIF itself did not load: the bridge stays as it was.
                  out["textures"] = 0;
                  out["error"] = std::string(e.what());
              }
              // Names cross as BYTES (a file name is whatever is on disk).
              for (const auto& f : report.failed_files) failed.append(py::bytes(f));
              out["failed"] = std::move(failed);
              render_post([h] {
                  if (!g_bridge_pass) return;
                  g_bridge_pass->model_reloaded(h);
                  // The overhead shadow's maps hold the old geometry.
                  g_bridge_pass->invalidate_sky_shadow();
              });
              return out;
          },
          py::arg("instance_id"),
          "Developer reload: build the instance's INTERIOR model again from "
          "disk (NIF, mesh fix, every texture and sibling map, Lottie files) "
          "and swap it in under the same model handle. Returns {textures, "
          "failed, error}: the model's texture count, the names (BYTES) of "
          "files found but not decoded (each keeps its previous texture when "
          "it had one), and the reason when the model itself did not load "
          "(nothing is swapped then). None for a stale id or a model that was "
          "not loaded as an interior. Never raises.");

    m.def("set_bridge_ao_tuning",
          [](float radius, float strength, float bias, float bias_dist,
             float bias_facing, float min_len, float main_direct,
             float main_final, int detail_samples,
             float detail_radius, float detail_strength, float detail_bias,
             float detail_direct, float detail_final, float map_occlusion) {
              g_bridge_ao_tuning = {radius, strength, bias, bias_dist,
                                    bias_facing, min_len, main_direct,
                                    main_final, detail_samples,
                                    detail_radius, detail_strength, detail_bias,
                                    detail_direct, detail_final,
                                    map_occlusion};

          },
          py::arg("radius"), py::arg("strength"), py::arg("bias"),
          py::arg("bias_dist"), py::arg("bias_facing"), py::arg("min_len"),
          py::arg("main_direct"), py::arg("main_final"),
          py::arg("detail_samples"), py::arg("detail_radius"),
          py::arg("detail_strength"), py::arg("detail_bias"),
          py::arg("detail_direct"), py::arg("detail_final"),
          py::arg("map_occlusion"),
          "Bridge AO kernel look (renderer::BridgeAoTuning): the main kernel's "
          "radius/strength/bias, its distance bias and how far that is scaled "
          "by grazing (0..1), its shortest sample as a fraction of the radius, "
          "how much of it darkens spot/area diffuse or applies after the "
          "diffuse ceiling (0..1), the small detail kernel (0 samples = off) and how much of it also "
          "darkens spot/area diffuse or applies after the diffuse ceiling (0..1), "
          "and how much of a material's baked _orm occlusion is applied (0..1). "
          "Developer dials.");

    m.def("bridge_quality",
          [] { return static_cast<int>(g_bridge_quality); },
          "Current bridge rendering quality level (see set_bridge_quality).");

    m.def("set_bridge_debug_view",
          [](int v) {
              if (!dauntless::is_developer_mode()) return;
              v = std::clamp(v, 0, 13);   // 12/13: overhead shadow only / off
              g_bridge_debug_view = v;   // the draw applies it (BridgeSettings)
          },
          py::arg("view"),
          "DEV ONLY (--developer; no-op otherwise): Developer Options -> "
          "Lighting tab's Bridge Debug View row. 0 Off, 1 Normals, "
          "2 Light Only, 3 AO Only, 4 Triangle ID, 5 Mesh ID, 6 Roughness, "
          "7 Metalness, 8 Specular Only, 9 Probe Mirror, 10 Map Normals, "
          "11 Reflection Layers (6-11 show only where bridge PBR runs).");

    // Bridge PBR per-shape material overrides (spec 2026-10-08-bridge-emitters
    // §9.2 source B). Production data: NOT developer-gated. None / stale clears.
    m.def("set_bridge_material_overrides",
          [](py::object instance_id, std::vector<std::tuple<int, float, float>> overrides) {
              if (!g_bridge_pass) return;
              auto clear = [] {
                  render_post([] { if (g_bridge_pass) g_bridge_pass->clear_material_overrides(); });
              };
              if (instance_id.is_none()) { clear(); return; }
              scenegraph::Instance* inst = nullptr;
              try {
                  inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
              } catch (const py::cast_error&) {
                  inst = nullptr;   // not an InstanceId: treated as stale
              }
              if (inst == nullptr) { clear(); return; }
              std::vector<renderer::BridgeMaterialOverride> v;
              v.reserve(overrides.size());
              for (const auto& [mesh, r, mt] : overrides) v.push_back({mesh, r, mt});
              render_post([h = inst->model_handle, v = std::move(v)]() mutable {
                  if (g_bridge_pass) g_bridge_pass->set_material_overrides(h, std::move(v));
              });
          },
          py::arg("instance_id"), py::arg("overrides"),
          "Per-mesh roughness/metalness overrides for the bridge (mesh, rough, metal; "
          "< 0 = none). None or a stale id clears. Never raises.");

    // Overhead shadow, per bridge (spec 2026-12-16-bridge-overhead-shadow
    // §5.4): strength and the meshes that cast no shadow. Production data:
    // NOT developer-gated. None / stale clears. The pass is touched only on
    // the render thread.
    m.def("set_bridge_shadow",
          [](py::object instance_id, float strength, std::vector<int> excluded) {
              if (!g_bridge_pass) return;
              auto clear = [] {
                  render_post([] { if (g_bridge_pass) g_bridge_pass->clear_sky_shadow(); });
              };
              if (instance_id.is_none()) { clear(); return; }
              scenegraph::Instance* inst = nullptr;
              try {
                  inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
              } catch (const py::cast_error&) {
                  inst = nullptr;   // not an InstanceId: treated as stale
              }
              if (inst == nullptr) { clear(); return; }
              render_post([h = inst->model_handle, strength,
                           v = std::move(excluded)]() mutable {
                  if (g_bridge_pass) g_bridge_pass->set_sky_shadow(h, strength, std::move(v));
              });
          },
          py::arg("instance_id"), py::arg("strength"), py::arg("excluded"),
          "The bridge's overhead shadow: strength (0..2, clamped; 0 = off; a "
          "non-finite one keeps the previous) and the mesh indices of the "
          "instance's model that cast no shadow (one outside the model is "
          "ignored). None or a stale id clears (default strength, nothing "
          "excluded). Never raises.");

    // Bridge static spot lights (spec 2026-10-08-bridge-emitters §9.6, plan
    // 2026-10-09-bridge-pbr Task 7). Production: NOT developer-gated. Each
    // spot is (pos3, dir3, inner_deg, outer_deg, range, (r, g, b), intensity);
    // inner_deg / outer_deg are HALF-angles from the axis. Degrees ->
    // cosines, direction normalised, colour x intensity -> radiance. A spot
    // with ANY non-finite input (position, direction before normalising,
    // angles, range, colour, intensity) is dropped -- a NaN reaching the
    // shader becomes a NaN bloom square. Returns the dropped count: invalid
    // spots PLUS valid ones beyond kBridgeMaxSpots (also before init(), when
    // nothing is stored: the spots are pushed at bridge load, after the pass
    // exists). BridgePass::set_spots marks the probes dirty itself when the
    // list changed. Never raises for a stale/empty state.
    //
    // Texture projection (spec 2026-12-14-bridge-spot-texture-projection):
    // `projections` names rows of THIS call's `spots` by their input index,
    // and each is resolved onto the spot built from that row before any row
    // is dropped, so a spot and its projection reach the pass together and a
    // dropped row can never move a projection onto another light.
    m.def("set_bridge_spots",
          [](const std::vector<std::tuple<std::tuple<float, float, float>,
                                          std::tuple<float, float, float>,
                                          float, float, float,
                                          std::tuple<float, float, float>,
                                          float>>& spots,
             py::object captures, py::object instance_id,
             py::object projections) -> std::size_t {
              // Which input rows project (row -> mesh, soft, roll), and the
              // model their meshes belong to. Anything unusable (no rows, a
              // stale id, a bad cast) leaves every spot plain.
              std::unordered_map<std::size_t, std::tuple<int, float, float>> proj;
              const scenegraph::Instance* proj_inst = nullptr;
              const assets::Model* proj_model = nullptr;
              if (!projections.is_none() && !instance_id.is_none()) {
                  try {
                      for (const auto& [row, mesh, soft, roll] : projections.cast<
                               std::vector<std::tuple<int, int, float, float>>>())
                          if (row >= 0)
                              proj[static_cast<std::size_t>(row)] = {mesh, soft, roll};
                      if (!proj.empty())
                          proj_inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
                  } catch (const py::cast_error&) {
                      proj.clear();
                  } catch (const py::error_already_set&) {
                      proj.clear();
                  }
                  if (proj_inst != nullptr) proj_model = resolve_model(proj_inst->model_handle);
              }
              const unsigned long long proj_handle =
                  proj_model != nullptr ? proj_inst->model_handle : 0;
              // Spec 2026-10-08-bridge-emitters §11.4: per-spot probe-capture
              // colours (green, yellow/red), in input order, x that spot's
              // intensity. A length mismatch ignores them (the PBR-step rule:
              // the captures see the radiance).
              const std::vector<BridgeCaptureRow> caps =
                  parse_bridge_captures(captures, spots.size());
              std::vector<renderer::BridgeSpot> v;
              v.reserve(spots.size());
              std::size_t invalid = 0;
              std::size_t index = 0;
              for (const auto& s : spots) {
                  const std::size_t i = index++;
                  const auto& [pos, dir, inner_deg, outer_deg, range, rgb, intensity] = s;
                  if (!bridge_finite3(bridge_v3(pos)) || !bridge_finite3(bridge_v3(dir)) ||
                      !bridge_finite3(bridge_v3(rgb)) ||
                      !std::isfinite(inner_deg) || !std::isfinite(outer_deg) ||
                      !std::isfinite(range) || !std::isfinite(intensity) ||
                      !bridge_finite3(bridge_v3(rgb) * intensity) ||
                      (!caps.empty() && !bridge_capture_finite(caps[i], intensity))) {
                      ++invalid;
                      continue;
                  }
                  renderer::BridgeSpot sp;
                  sp.position = bridge_v3(pos);
                  const glm::vec3 d = bridge_v3(dir);
                  const float len = glm::length(d);
                  // A zero / non-finite axis points straight down (-Z, the
                  // bridge's floor) rather than feeding NaN to the shader.
                  sp.direction = (std::isfinite(len) && len > 1e-6f)
                      ? d / len : glm::vec3(0.0f, 0.0f, -1.0f);
                  // The outer edge is never inside the inner one.
                  const float inner = std::clamp(inner_deg, 0.0f, 180.0f);
                  const float outer = std::clamp(std::max(outer_deg, inner), 0.0f, 180.0f);
                  sp.cos_inner = std::cos(glm::radians(inner));
                  sp.cos_outer = std::cos(glm::radians(outer));
                  sp.range = std::max(range, 0.0f);
                  sp.radiance = bridge_v3(rgb) * intensity;
                  if (!caps.empty()) apply_bridge_capture(sp, caps[i], intensity);
                  if (proj_model != nullptr) {
                      if (const auto it = proj.find(i); it != proj.end()) {
                          const auto& [mesh, soft, roll] = it->second;
                          // The mesh's UV box and U/V world axes, from its
                          // CPU data. BridgePass::set_spots clamps soft and
                          // roll and refuses non-finite values.
                          const renderer::MeshUvFrame f = renderer::mesh_uv_frame(
                              *proj_model, proj_inst->world_linear, mesh);
                          if (f.valid) {
                              sp.project_mesh = mesh;
                              sp.project_soft = soft;
                              sp.project_roll = roll;
                              sp.project_uv_min = f.uv_min;
                              sp.project_uv_max = f.uv_max;
                              sp.project_u = f.u_dir;
                              sp.project_v = f.v_dir;
                          }
                      }
                  }
                  v.push_back(sp);
              }
              const std::size_t cap = static_cast<std::size_t>(renderer::kBridgeMaxSpots);
              const std::size_t over_cap = v.size() > cap ? v.size() - cap : 0;
              if (!g_bridge_pass) return invalid + over_cap;
              // The pass counts what it keeps: on the render side, main
              // blocked for the answer.
              return invalid + [&v, over_cap, proj_handle]() -> std::size_t {
                  py::gil_scoped_release release;
                  return renderer::render_call([&v, over_cap, proj_handle] {
                      return g_bridge_pass
                          ? g_bridge_pass->set_spots(std::move(v), proj_handle) : over_cap;
                  });
              }();
          },
          py::arg("spots"), py::arg("captures") = py::none(),
          py::arg("instance_id") = py::none(), py::arg("projections") = py::none(),
          "Static bridge spot lights: [(pos3, dir3, inner_deg, outer_deg, range, "
          "(r, g, b), intensity)]; inner_deg/outer_deg are HALF-angles from the "
          "axis. Spots with any non-finite value are dropped; the rest keep the "
          "first 32. Returns the dropped count (invalid + over the cap). Marks "
          "the reflection probes dirty when the list differs from the current "
          "one (never for an identical list). Never raises for a stale state. "
          "captures (optional): [((r,g,b) green, (r,g,b) yellow/red)] per spot, x "
          "its intensity: what each probe capture sees; the live colour "
          "(set_bridge_spot_colours) then never recaptures (spec "
          "2026-10-08-bridge-emitters §11.4). A length mismatch ignores them. "
          "projections (optional, with instance_id = the bridge instance): "
          "[(row, mesh, soft 0..1, roll_deg -90..90)], row an index into THIS "
          "call's spots: that spot projects the mesh's Base texture across its "
          "outer cone (spec 2026-12-14-bridge-spot-texture-projection). soft and "
          "roll are clamped; a non-finite one, an unknown mesh, a stale id or a "
          "row that is dropped projects nothing, and never moves to another spot.");

    m.def("set_bridge_spot_colours",
          [](const std::vector<std::tuple<float, float, float>>& radiance) {
              if (!g_bridge_pass) return;
              std::vector<glm::vec3> v;
              v.reserve(radiance.size());
              for (const auto& [r, g, b] : radiance) v.emplace_back(r, g, b);
              render_post([v = std::move(v)] {
                  if (g_bridge_pass) g_bridge_pass->set_spot_radiance(v);
              });
          },
          py::arg("radiance"),
          "Live LINEAR radiance per bridge spot, in set_bridge_spots order (spec "
          "2026-10-08-bridge-emitters §11.4). Extra entries ignored, missing kept, "
          "non-finite -> 0. Never dirties the probes; no-op before init.");

    // Static bridge area lights (spec 2026-10-08-bridge-emitters §16.3): rows
    // (centre, half_u, half_v, range, rgb, intensity); each emits toward
    // cross(half_u, half_v). A row with any non-finite value, a zero-size
    // rectangle (|half_u x half_v| < 1e-8) or range <= 0 is dropped -- a NaN
    // normal reaching the shader becomes a NaN bloom square. Returns the
    // dropped count (invalid + over kBridgeMaxAreaLights; also before init).
    // Captures as set_bridge_spots. BridgePass marks the probes dirty itself.
    m.def("set_bridge_area_lights",
          [](const std::vector<std::tuple<std::tuple<float, float, float>,
                                          std::tuple<float, float, float>,
                                          std::tuple<float, float, float>,
                                          float,
                                          std::tuple<float, float, float>,
                                          float>>& areas,
             py::object captures, py::object joins) -> std::size_t {
              const std::vector<BridgeCaptureRow> caps =
                  parse_bridge_captures(captures, areas.size());
              // Spec §16.8: per-row join bits (pbr::area_join_weight), in
              // input order; anything unusable means no joins.
              std::vector<int> join_bits;
              if (!joins.is_none()) {
                  try {
                      join_bits = joins.cast<std::vector<int>>();
                  } catch (const py::cast_error&) {
                      join_bits.clear();
                  }
                  if (join_bits.size() != areas.size()) join_bits.clear();
              }
              std::vector<renderer::BridgeAreaLight> v;
              v.reserve(areas.size());
              std::size_t invalid = 0, index = 0;
              for (const auto& a : areas) {
                  const std::size_t i = index++;
                  const auto& [c, u, w, range, rgb, intensity] = a;
                  const glm::vec3 hu = bridge_v3(u), hv = bridge_v3(w);
                  if (!bridge_finite3(bridge_v3(c)) || !bridge_finite3(hu) ||
                      !bridge_finite3(hv) || !bridge_finite3(bridge_v3(rgb)) ||
                      !std::isfinite(range) || !(range > 0.0f) || !std::isfinite(intensity) ||
                      !bridge_finite3(bridge_v3(rgb) * intensity) ||
                      !(glm::length(glm::cross(hu, hv)) >= 1e-8f) ||
                      (!caps.empty() && !bridge_capture_finite(caps[i], intensity))) {
                      ++invalid;
                      continue;
                  }
                  renderer::BridgeAreaLight al;
                  al.center = bridge_v3(c);
                  al.half_u = hu;
                  al.half_v = hv;
                  al.range = range;
                  al.radiance = bridge_v3(rgb) * intensity;
                  if (!caps.empty()) apply_bridge_capture(al, caps[i], intensity);
                  if (!join_bits.empty()) al.joins = join_bits[i] & 3;
                  v.push_back(al);
              }
              const std::size_t cap = static_cast<std::size_t>(renderer::kBridgeMaxAreaLights);
              const std::size_t over_cap = v.size() > cap ? v.size() - cap : 0;
              if (!g_bridge_pass) return invalid + over_cap;
              // The pass counts what it keeps: on the render side, main
              // blocked for the answer.
              return invalid + [&v, over_cap]() -> std::size_t {
                  py::gil_scoped_release release;
                  return renderer::render_call([&v, over_cap] {
                      return g_bridge_pass ? g_bridge_pass->set_area_lights(std::move(v)) : over_cap;
                  });
              }();
          },
          py::arg("areas"), py::arg("captures") = py::none(), py::arg("joins") = py::none(),
          "Static bridge area lights (strips / panels): [(centre3, half_u3, half_v3, "
          "range, (r, g, b), intensity)], emitting toward cross(half_u, half_v). "
          "Invalid rows (non-finite, zero size, range <= 0) are dropped; the rest "
          "keep the first 32. Returns the dropped count. captures as "
          "set_bridge_spots. joins: per-row join bits, bit 0 = joined at -u, bit 1 = "
          "at +u, spec §16.8; a wrong length is ignored. Never raises for a stale "
          "state.");

    m.def("set_bridge_area_colours",
          [](const std::vector<std::tuple<float, float, float>>& radiance) {
              if (!g_bridge_pass) return;
              std::vector<glm::vec3> v;
              v.reserve(radiance.size());
              for (const auto& [r, g, b] : radiance) v.emplace_back(r, g, b);
              render_post([v = std::move(v)] {
                  if (g_bridge_pass) g_bridge_pass->set_area_radiance(v);
              });
          },
          py::arg("radiance"),
          "Live LINEAR radiance per bridge area light, in set_bridge_area_lights "
          "order. Extra entries ignored, missing kept, non-finite -> 0. Never "
          "dirties the probes; no-op before init.");

    m.def("set_bridge_glow",
          [](py::object instance_id,
             const std::vector<std::tuple<int, int, std::tuple<float, float, float>, float>>& glow) {
              if (!g_bridge_pass) return;
              scenegraph::Instance* inst = nullptr;
              if (!instance_id.is_none()) {
                  try {
                      inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
                  } catch (const py::cast_error&) {
                      inst = nullptr;   // not an InstanceId: treated as stale
                  }
              }
              if (inst == nullptr) {
                  render_post([] { if (g_bridge_pass) g_bridge_pass->clear_glow(); });
                  return;
              }
              std::vector<renderer::BridgeGlow> v;
              v.reserve(glow.size());
              for (const auto& [mesh, src, rgb, level] : glow) {
                  const glm::vec3 c(std::get<0>(rgb), std::get<1>(rgb), std::get<2>(rgb));
                  if (src < 0 || src > 2 || !std::isfinite(c.x) || !std::isfinite(c.y) ||
                      !std::isfinite(c.z) || !std::isfinite(level))
                      continue;
                  v.push_back({mesh, src, c, level});
              }
              render_post([h = inst->model_handle, v = std::move(v)]() mutable {
                  if (g_bridge_pass) g_bridge_pass->set_glow(h, std::move(v));
              });
          },
          py::arg("instance_id"), py::arg("glow"),
          "Per-mesh emitter glow for the bridge (spec 2026-10-08-bridge-emitters "
          "§11.2): [(mesh, src 0 emissive map / 1 albedo / 2 flat, (r,g,b) display "
          "space, level)]. None or a stale id clears; invalid entries are dropped. "
          "Never dirties the probes; never raises.");

    m.def("set_bridge_pbr_enabled",
          [](bool on) {
              if (!dauntless::is_developer_mode()) return;
              g_settings.bridge.pbr_enabled = on;
          },
          py::arg("on"), "Developer-only A/B: bridge PBR on/off (default on).");

    // Bridge reflection probes (spec 2026-10-08-bridge-emitters §9.3, plan
    // 2026-10-09-bridge-pbr Task 6). Production: NOT developer-gated. Before
    // init() they only stash their values, which init() applies.
    m.def("set_bridge_probe_origin",
          [](std::tuple<float, float, float> p) {
              g_bridge_probe.origin = glm::vec3(std::get<0>(p), std::get<1>(p),
                                                std::get<2>(p));

          },
          py::arg("origin"),
          "Bridge reflection probe capture point (x, y, z), bridge world space "
          "(the captain's-chair eye). Takes effect at the next capture.");

    m.def("set_bridge_probe_scales",
          [](const std::vector<float>& scales) {
              if (scales.size() != static_cast<std::size_t>(renderer::kBridgeStates))
                  throw py::value_error("set_bridge_probe_scales needs 5 values");
              for (int i = 0; i < renderer::kBridgeStates; ++i)
                  g_bridge_probe.scales[static_cast<std::size_t>(i)] =
                      scales[static_cast<std::size_t>(i)];

          },
          py::arg("scales"),
          "Ambient multipliers the five state probes (green, yellow, red, "
          "offline, special) are captured with (x the bridge lighting's "
          "ambient). Take effect at the next capture.");

    m.def("set_bridge_probe_tints",
          [](const std::vector<std::tuple<float, float, float>>& tints) {
              if (tints.size() != static_cast<std::size_t>(renderer::kBridgeStates))
                  throw py::value_error("set_bridge_probe_tints needs 5 (r, g, b) values");
              for (int i = 0; i < renderer::kBridgeStates; ++i) {
                  const auto& t = tints[static_cast<std::size_t>(i)];
                  g_bridge_probe.tints[static_cast<std::size_t>(i)] =
                      glm::vec3(std::get<0>(t), std::get<1>(t), std::get<2>(t));
              }
          },
          py::arg("tints"),
          "Ambient colours (r, g, b) the five state probes (green, yellow, "
          "red, offline, special) are captured with, multiplied in beside "
          "their scales; white = none. Take effect at the next capture.");

    m.def("set_bridge_probe_layers",
          [](const std::vector<int>& states,
             const std::vector<std::uint64_t>& identities) -> std::size_t {
              if (identities.size() != states.size())
                  throw py::value_error(
                      "set_bridge_probe_layers needs one identity per state");
              if (!g_bridge_pass) return 0;
              // The pass counts what it drops: on the render side, main
              // blocked for the answer.
              return [&states, &identities]() -> std::size_t {
                  py::gil_scoped_release release;
                  return renderer::render_call([&states, &identities]() -> std::size_t {
                      return g_bridge_pass ? g_bridge_pass->set_probe_layers(states, identities)
                                           : 0;
                  });
              }();
          },
          py::arg("states"), py::arg("identities"),
          "The state each animation layer's probe belongs to (spec 2026-10-17 "
          "§4.4), layer k = probe 5+k, and each layer's identity (a stable "
          "uint64 of its state and wave key): a layer whose identity at its "
          "index changed reads as absent until its own capture lands. States "
          "outside 0-4 are dropped with their identity; returns how many. "
          "Raises ValueError when the lists differ in length; otherwise a "
          "no-op before init.");

    m.def("set_bridge_glow_captures",
          [](py::object instance_id, py::object rows) {
              if (!g_bridge_pass) return;
              scenegraph::Instance* inst = nullptr;
              if (!instance_id.is_none()) {
                  try {
                      inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
                  } catch (const py::cast_error&) {
                      inst = nullptr;   // not an InstanceId: treated as stale
                  }
              }
              auto clear = [] {
                  render_post([] { if (g_bridge_pass) g_bridge_pass->clear_glow_captures(); });
              };
              if (inst == nullptr) { clear(); return; }
              std::vector<renderer::BridgeGlowCapture> v;
              try {
                  for (auto item : rows) {
                      auto t = item.cast<std::tuple<int, int, std::vector<BridgeV3>,
                                                    std::vector<int>, std::vector<BridgeV3>>>();
                      const auto& caps = std::get<2>(t);
                      const auto& layers = std::get<3>(t);
                      const auto& rgbs = std::get<4>(t);
                      const std::size_t n = static_cast<std::size_t>(renderer::kBridgeStates);
                      const int src = std::get<1>(t);
                      if (caps.size() != n || layers.size() != n || rgbs.size() != n ||
                          src < 0 || src > 2)
                          continue;
                      renderer::BridgeGlowCapture gc;
                      gc.mesh = std::get<0>(t);
                      gc.src = src;
                      bool finite = true;
                      for (std::size_t i = 0; i < n; ++i) {
                          gc.base[i] = bridge_v3(caps[i]);
                          gc.layer[i] = layers[i];
                          gc.layer_rgb[i] = bridge_v3(rgbs[i]);
                          finite = finite && bridge_finite3(gc.base[i]) &&
                                   bridge_finite3(gc.layer_rgb[i]);
                      }
                      if (finite) v.push_back(gc);
                  }
              } catch (const py::cast_error&) {
                  clear();
                  return;
              }
              render_post([h = inst->model_handle, v = std::move(v)]() mutable {
                  if (g_bridge_pass) g_bridge_pass->set_glow_captures(h, std::move(v));
              });
          },
          py::arg("instance_id"), py::arg("rows"),
          "Per-mesh glow contribution to the probes (spec 2026-10-17 §4.5): "
          "[(mesh, src, caps5, layers5, layer_rgbs5)], display space (the pass "
          "decodes). None or a stale id clears; non-finite rows are dropped. "
          "Signature input only; never raises.");

    m.def("set_bridge_probe_state",
          [](int state, float dt) {
              // Spec 2026-10-17 §4.2: the base cross-fade runs in the pass.
              // No pass yet: nothing to fade, the next frame pushes again.
              if (g_bridge_pass)
                  render_post([state, dt] {
                      if (g_bridge_pass) g_bridge_pass->set_probe_state(state, dt);
                  });
          },
          py::arg("state"), py::arg("dt"),
          "Shown bridge state (0-4) and the paused-aware bridge dt; the pass "
          "cross-fades the base probe weights (dt <= 0 freezes). Never raises.");

    m.def("set_bridge_layer_values",
          [](const std::vector<float>& values) {
              std::vector<float> v;
              v.reserve(values.size());
              for (float x : values)
                  v.push_back(std::isfinite(x) ? std::clamp(x, 0.0f, 1.0f) : 0.0f);
              if (g_bridge_pass)
                  render_post([v = std::move(v)]() mutable {
                      if (g_bridge_pass) g_bridge_pass->set_layer_values(std::move(v));
                  });
          },
          py::arg("values"),
          "Live value per reflection layer (w^2.2), clamped to [0, 1]; "
          "non-finite -> 0. Never raises.");

    m.def("bridge_probe_stash",
          [] {
              py::dict d;
              const glm::vec3 o = g_bridge_probe.origin;
              d["origin"] = py::make_tuple(o.x, o.y, o.z);
              py::tuple sc(renderer::kBridgeStates);
              for (int i = 0; i < renderer::kBridgeStates; ++i)
                  sc[static_cast<std::size_t>(i)] = g_bridge_probe.scales[static_cast<std::size_t>(i)];
              d["scales"] = sc;
              d["tints"] = bridge_probe_tints_tuple();
              d["capture_pending"] = g_bridge_probe.capture_pending;
              return d;
          },
          "Read-only test snapshot of the process-wide probe stash the "
          "set_bridge_probe_* bindings write (it survives shutdown()/init() by "
          "design): origin, scales, tints, capture_pending.");

    m.def("bridge_probe_state",
          []() -> py::object {
              if (!g_bridge_pass) return py::none();
              // Render-pass state, read after the render side has drawn
              // every published packet (spec 6.6: a diagnostic readback).
              dauntless::host::wait_for_render();
              py::dict d;
              // What main set (the draw applies it each frame), then what
              // the pass's probes are doing (render state, spec 6.6).
              const glm::vec3 o = g_bridge_probe.origin;
              d["origin"] = py::make_tuple(o.x, o.y, o.z);
              py::tuple sc(renderer::kBridgeStates);
              for (int i = 0; i < renderer::kBridgeStates; ++i)
                  sc[static_cast<std::size_t>(i)] =
                      g_bridge_probe.scales[static_cast<std::size_t>(i)];
              d["scales"] = sc;
              d["tints"] = bridge_probe_tints_tuple();
              d["probe_count"] = g_bridge_pass->probe_count();
              // A capture main asked for that the next draw has not applied
              // yet already counts (it rides the next packet).
              d["capture_pending"] = !g_bridge_pass->probes_settled()
                                     || g_frame_requests.bridge_probe_capture;
              d["probes_valid"] = g_bridge_pass->probes_valid();
              d["alert_ambient_scale"] = g_bridge_ambient_scale;
              d["alert_ambient_tint"] = py::make_tuple(
                  g_bridge_ambient_tint.x, g_bridge_ambient_tint.y, g_bridge_ambient_tint.z);
              d["alert_level"] = g_bridge_alert_level;
              py::tuple bw(renderer::kBridgeStates);
              for (int i = 0; i < renderer::kBridgeStates; ++i)
                  bw[static_cast<std::size_t>(i)] = g_bridge_pass->base_weight(i);
              d["base_weights"] = bw;
              return d;
          },
          "Test/diagnostic snapshot of the bridge pass's probe state: origin, "
          "scales, probe_count (5 bases + one per layer), capture_pending "
          "(the time-sliced capture queue has work or a probe in flight), "
          "probes_valid (the shown state's base holds a capture), "
          "alert_ambient_scale, alert_ambient_tint, tints, alert_level, base_weights (each state base's "
          "cross-fade weight); None before init().");

    m.def("bridge_probe_signatures",
          []() -> py::object {
              if (!g_bridge_pass) return py::none();
              dauntless::host::wait_for_render();   // render-pass state (spec 6.6)
              py::list l;
              for (int i = 0; i < g_bridge_pass->probe_count(); ++i)
                  l.append(py::int_(g_bridge_pass->probe_signature(i)));
              return l;
          },
          "Test/diagnostic: the input signature of every probe (kBridgeStates "
          "bases, then one per layer); None before init().");

    m.def("request_bridge_probe_capture",
          [] {
              // A packet request the next draw applies; with no pass (host
              // down), the stash init() hands to the pass it builds.
              if (g_bridge_pass) g_frame_requests.bridge_probe_capture = true;
              else g_bridge_probe.capture_pending = true;
          },
          "Recapture every bridge reflection probe, time-sliced over the "
          "following main-bridge frames (bridge load); nothing is captured "
          "before the first request. Afterwards an input change (spots, "
          "overrides, scales, ...) queues the probes it touches by itself. "
          "Never per frame.");

    m.def("bridge_debug_view",
          [] { return g_bridge_debug_view; },
          "Active bridge debug view (see set_bridge_debug_view); 0 when "
          "not under --developer.");

    m.def("set_bridge_wall_time",
          [](double t) { g_settings.bridge.wall_time = t; },
          py::arg("t"),
          "Wall-clock seconds used to advance NiFlipController-driven "
          "texture animations on bridge materials (e.g. EBridge's LCARS "
          "Schematic Right panel). Host loop pushes time.monotonic() each "
          "tick.");

    m.def("set_backdrops",
          [](const std::vector<py::dict>& descriptors) {
              std::vector<renderer::Backdrop> next;
              next.reserve(descriptors.size());
              for (const auto& d : descriptors) {
                  renderer::Backdrop b;
                  b.texture_path      = d["texture_path"].cast<std::string>();
                  std::string kind    = d["kind"].cast<std::string>();
                  b.kind = (kind == "star") ? renderer::BackdropKind::Star
                                            : renderer::BackdropKind::Backdrop;
                  b.h_tile            = d["h_tile"].cast<float>();
                  b.v_tile            = d["v_tile"].cast<float>();
                  b.h_span            = d["h_span"].cast<float>();
                  b.v_span            = d["v_span"].cast<float>();
                  b.target_poly_count = d["target_poly_count"].cast<int>();
                  if (d.contains("proc_kind")) {
                      std::string pk = d["proc_kind"].cast<std::string>();
                      b.proc_kind = (pk == "stars") ? 0 : (pk == "starcloud") ? 1 : 2;
                      auto col = d["color"].cast<std::vector<float>>();
                      if (col.size() == 3) b.color = glm::vec3(col[0], col[1], col[2]);
                      b.coverage = d["coverage"].cast<float>();
                      b.seed = d["seed"].cast<float>();
                      if (d.contains("envelop"))
                          b.envelop = d["envelop"].cast<int>();
                  }
                  auto m9 = d["world_rotation"].cast<std::vector<float>>();
                  if (m9.size() == 9) {
                      b.world_rotation = glm::mat3(
                          m9[0], m9[1], m9[2],
                          m9[3], m9[4], m9[5],
                          m9[6], m9[7], m9[8]);
                  }
                  next.push_back(std::move(b));
              }
              // The draw rebakes the sky cubemap at its next frame.
              if (!renderer::backdrops_equal(next, g_backdrops)) {
                  ++g_settings.sky_rebake_serial;
              }
              g_backdrops = std::move(next);
          },
          py::arg("backdrops"),
          "Set the active set's ordered backdrop list, applied each frame().");

    m.def("set_suns",
          [](const std::vector<py::dict>& descs) {
              g_suns.clear();
              g_suns.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::SunDescriptor s;
                  auto pos = d["position"].cast<std::tuple<float,float,float>>();
                  s.position           = {std::get<0>(pos),
                                          std::get<1>(pos),
                                          std::get<2>(pos)};
                  s.radius             = d["radius"].cast<float>();
                  s.base_texture_path  = d["base_texture_path"].cast<std::string>();
                  s.corona_radius      = d["corona_radius"].cast<float>();
                  s.flare_texture_path =
                      d.contains("flare_texture_path")
                          ? d["flare_texture_path"].cast<std::string>()
                          : std::string{};
                  g_suns.push_back(std::move(s));
              }
          },
          py::arg("suns"),
          "Set the active sun list, applied each frame().");

    m.def("set_dust_planets",
          [](const std::vector<py::dict>& descs) {
              g_dust_planets.clear();
              g_dust_planets.reserve(descs.size());
              for (const auto& d : descs) {
                  auto pos = d["position"].cast<std::tuple<float,float,float>>();
                  const float radius = d["radius"].cast<float>();
                  g_dust_planets.emplace_back(std::get<0>(pos),
                                              std::get<1>(pos),
                                              std::get<2>(pos),
                                              radius);
              }
          },
          py::arg("planets"),
          "Set planet centres+radii used by the dust pass for proximity "
          "density scaling, applied each frame().");

    m.def("set_dust_profile",
          [](float dust) { g_dust_profile = dust; },
          py::arg("dust"),
          "Radial-profile dust column at the camera (0-1), applied each frame().");

    m.def("set_nebulae",
          [](const std::vector<py::dict>& descs) {
              g_nebulae.clear();
              g_nebulae.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::NebulaVolume v;
                  for (const auto& s :
                       d["spheres"].cast<std::vector<std::tuple<float,float,float,float>>>()) {
                      v.spheres.emplace_back(std::get<0>(s), std::get<1>(s),
                                             std::get<2>(s), std::get<3>(s));
                  }
                  auto rgb = d["rgb"].cast<std::tuple<float,float,float>>();
                  v.rgb = glm::vec3(std::get<0>(rgb), std::get<1>(rgb),
                                    std::get<2>(rgb));
                  v.visibility   = d["visibility"].cast<float>();
                  v.external_tex = d["external_tex"].cast<std::string>();
                  v.internal_tex = d["internal_tex"].cast<std::string>();
                  auto fb = d["fbm"].cast<std::tuple<float,float,float>>();
                  v.fbm  = glm::vec3(std::get<0>(fb), std::get<1>(fb), std::get<2>(fb));
                  auto sd2 = d["seed"].cast<std::tuple<float,float,float>>();
                  v.seed = glm::vec3(std::get<0>(sd2), std::get<1>(sd2), std::get<2>(sd2));
                  g_nebulae.push_back(std::move(v));
              }
          },
          py::arg("nebulae"),
          "Set the active set's MetaNebula volumes, applied each frame().");

    m.def("set_system_nebula_profile",
          [](py::object desc) {
              if (desc.is_none()) {
                  if (g_system_nebula_pass) g_system_nebula_pass->clear_profile();
                  return;
              }
              const auto [p, look] =
                  parse_system_nebula_profile(desc.cast<py::dict>());
              // Validated above even with the host down. No GL here: the
              // pass uploads at the next frame().
              if (!g_system_nebula_pass) return;
              g_system_nebula_pass->set_profile(p, look);
          },
          py::arg("profile"),
          "Set (dict) or clear (None) the system-scale nebula profile: keys "
          "r, nebula (lists, GU / 0-1), k_sys, star_radius, cloud_rgb, "
          "star_rgb (3-tuples), optional g, floor, scatter, far_gu. Builds "
          "(CPU, seconds; cached per session, see system_nebula_prebuild) "
          "the far-field table; the next frame() uploads it. Drawn "
          "whenever Volumetric Nebulae is on.");
    m.def("system_nebula_prebuild",
          [](py::dict d) {
              const auto [p, look] = parse_system_nebula_profile(d);
              // Validated even with the host down; the cache lives in the pass.
              if (!g_system_nebula_pass) return;
              g_system_nebula_pass->prebuild(p, look);
          },
          py::arg("profile"),
          "Start building the system nebula far-field table for `profile` "
          "(same keys as set_system_nebula_profile) on a worker thread and "
          "return at once; a later set_system_nebula_profile with the same "
          "dict then costs only the upload. No-op if already built/building.");
    m.def("system_nebula_prebuilt",
          [](py::dict d) {
              const auto [p, look] = parse_system_nebula_profile(d);
              if (!g_system_nebula_pass) return false;
              return g_system_nebula_pass->prebuilt(p, look);
          },
          py::arg("profile"),
          "True once `profile`'s far-field table is built (by a prebuild or "
          "an earlier set_system_nebula_profile). Never blocks. False with "
          "the host down.");
    m.def("set_system_nebula_star",
          [](py::object pos) {
              if (!g_system_nebula_pass) return;
              if (pos.is_none()) {
                  g_system_nebula_pass->clear_star();
                  return;
              }
              const auto t = pos.cast<std::tuple<float, float, float>>();
              g_system_nebula_pass->set_star(glm::vec3(
                  std::get<0>(t), std::get<1>(t), std::get<2>(t)));
          },
          py::arg("pos"),
          "The system nebula's star centre in RENDER space (relative to the "
          "floating origin), applied each frame(); None when the viewed set "
          "has no sun (no forward scatter, no star-centred haze).");
    m.def("system_nebula_has_star",
          []() {
              return g_system_nebula_pass ? g_system_nebula_pass->has_star()
                                          : false;
          },
          "True when the system-scale nebula pass holds a star position.");
    m.def("system_nebula_has_profile",
          []() {
              return g_system_nebula_pass ? g_system_nebula_pass->has_profile()
                                          : false;
          },
          "True when a system-scale nebula profile is uploaded.");

    m.def("set_system_nebula_flashes",
          [](const std::vector<py::dict>& descs) {
              std::vector<renderer::GodrayFlash> flashes;
              flashes.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::GodrayFlash g;
                  auto dir = d["dir"].cast<std::tuple<float,float,float>>();
                  g.dir = glm::vec3(std::get<0>(dir), std::get<1>(dir), std::get<2>(dir));
                  g.intensity = d["intensity"].cast<float>();
                  auto c = d["color"].cast<std::tuple<float,float,float>>();
                  g.color = glm::vec3(std::get<0>(c), std::get<1>(c), std::get<2>(c));
                  flashes.push_back(g);
              }
              if (!g_system_nebula_pass) return;
              g_system_nebula_pass->set_flashes(flashes);
          },
          py::arg("flashes"),
          "Lightning flashes that light the system-scale nebula (haze and "
          "clumps): the set_nebula_godrays dict shape -- dir (render-space "
          "unit vector TOWARD the flash), intensity, color. Up to 4; extras "
          "dropped. Cleared with the profile. Developer-only pass.");
    m.def("system_nebula_flash_count",
          []() {
              return g_system_nebula_pass ? g_system_nebula_pass->flash_count()
                                          : 0;
          },
          "Number of lightning flashes the system-scale nebula pass holds.");

    m.def("system_nebula_set_dials",
          [](py::dict d) {
              if (!g_system_nebula_pass) return;
              renderer::SystemNebulaPass::Dials dials;
              if (d.contains("lane_size"))
                  dials.lane_size = d["lane_size"].cast<float>();
              if (d.contains("lane_contrast"))
                  dials.lane_contrast = d["lane_contrast"].cast<float>();
              if (d.contains("g"))
                  dials.g = d["g"].cast<float>();
              if (d.contains("floor"))
                  dials.floor = d["floor"].cast<float>();
              if (d.contains("near_range"))
                  dials.near_range = d["near_range"].cast<float>();
              g_system_nebula_pass->set_dials(dials);
          },
          py::arg("dials"),
          "Set the system-scale nebula's live look dials: optional keys "
          "lane_size, lane_contrast, g, floor, near_range -- any "
          "key omitted resets that dial to the struct default. A change to "
          "g or floor rebuilds the far-field table when a profile is "
          "already uploaded (measured ~7 s for Vesuvi, 15 rows, on the Debug "
          "build; ~0.2 s for 3-row systems; cached per session and prebuilt "
          "during the warp tunnel); lane_size/lane_contrast/near_range never "
          "rebuild. Developer-only tuning: engine/dev_nebula_dials.py.");
    m.def("system_nebula_dials",
          []() -> py::dict {
              py::dict out;
              if (!g_system_nebula_pass) return out;
              const auto& d = g_system_nebula_pass->dials();
              out["lane_size"] = d.lane_size;
              out["lane_contrast"] = d.lane_contrast;
              out["g"] = d.g;
              out["floor"] = d.floor;
              out["near_range"] = d.near_range;
              return out;
          },
          "Current system-scale nebula look dials as a dict (empty before "
          "init).");

    // ── Minor rocks (minor-rocks spec; engine/renderer.py façade) ──────────
    // All safe with the host down: they touch only the CPU-side field. `now`
    // for clouds, fades and detaches is g_decal_game_time, the clock frame()
    // steps the field with.
    m.def("minors_add_cloud",
          [](py::dict desc) { g_minor_field.add_cloud(cloud_desc_of(desc), g_decal_game_time); },
          py::arg("desc"),
          "Add (or replace, same id) a minor-rock cloud from a desc dict.");
    m.def("minors_remove_cloud",
          [](std::uint32_t id) { g_minor_field.remove_cloud(id); }, py::arg("id"));
    m.def("minors_detach",
          [](std::uint32_t id, std::tuple<double, double, double> p0,
             std::tuple<float, float, float> v, double t0, py::object debris) {
              g_minor_field.detach(id,
                  {std::get<0>(p0), std::get<1>(p0), std::get<2>(p0)},
                  {std::get<0>(v), std::get<1>(v), std::get<2>(v)}, t0,
                  debris_of(debris));
          },
          py::arg("id"), py::arg("p0"), py::arg("v"), py::arg("t0"),
          py::arg("debris") = py::none(),
          "Turn an Instance cloud Free at VIEW-space p0 moving at v (GU/s) "
          "from game time t0, appending breakup debris dicts (None: none).");
    m.def("minors_fade_out",
          [](std::uint32_t id, float seconds) {
              g_minor_field.fade_out(id, seconds, g_decal_game_time);
          },
          py::arg("id"), py::arg("seconds"));
    m.def("minors_set_fragments",
          [](int family, const std::vector<py::tuple>& entries) {
              g_minor_field.set_fragments(family, fragments_of(entries));
          },
          py::arg("family"), py::arg("entries"),
          "Set a family's fragment meshes: [(lod0_handle, lod1_handle, "
          "bound_radius_mu[, (r, g, b) speck albedo]), ...], each loaded at scale 1.");
    m.def("minors_set_player",
          [](std::optional<scenegraph::InstanceId> iid) {
              // A new player (or none) must not be swept from the old pose.
              if (!iid || !g_minor_player || !(*iid == *g_minor_player))
                  g_minor_field.reset_player();
              g_minor_player = iid;
          },
          py::arg("iid"),
          "The instance whose hull box touches minors, or None for no contact.");
    m.def("minors_set_dials",
          [](py::dict d) { g_minor_field.set_dials(dials_of(d)); },
          py::arg("dials"),
          "Set the native minor dials (engine/rocks/minor_dials.py NATIVE_KEYS); "
          "an omitted key resets to its default.");
    m.def("minors_set_enabled",
          [](bool on) { g_minors_enabled = on; }, py::arg("enabled"));
    m.def("minors_enabled", []() { return g_minors_enabled; });
    m.def("minors_drain_contacts",
          []() {
              // Small near-band rocks are minors to the game: their shove
              // touches ride the same list, after MinorField's.
              auto out = g_minor_field.drain_contacts();
              auto near_small = g_near_field.drain_small_contacts();
              out.insert(out.end(), near_small.begin(), near_small.end());
              return contacts_list(std::move(out));
          },
          "Player/minor touches since the last drain (MinorField's, then the "
          "near band's small rocks): [{'point': VIEW-space "
          "(x,y,z), 'radius', 'rel_speed'}, ...].");
    m.def("minors_stats",
          []() {
              py::dict d = stats_dict(g_minor_field.stats());
              // What was DRAWN, summed over the frame's targets -- not the
              // step's own g_camera binning.
              d["drawn"] = g_minor_drawn;
              d["draw_calls"] = g_minor_draw_calls;
              return d;
          },
          "{'clouds', 'minors', 'bins'} from the last step; {'drawn', "
          "'draw_calls'} summed over the targets the last frame drew minors into.");
    m.def("minors_clear", []() { g_minor_field.clear(); },
          "Drop every cloud, fragment table and pending contact.");

    // ── Far tier (far-tier spec; engine/renderer.py façade) ────────────────
    // Safe with the host down: CPU state only. Atlas paths are kept in
    // g_far_atlas_paths and handed to the pass init() makes.
    m.def("far_set_catalogue",
          [](py::list entries, const std::vector<std::tuple<float, float, float>>& view_dirs) {
              std::vector<rf::CatalogueRock> rocks;
              std::vector<std::pair<std::string, std::string>> paths;
              renderer::rockfield::NearCatalogue near;
              std::vector<renderer::minors::Fragment> small_frags, large_frags;
              for (const auto& item : entries) {
                  const auto d = item.cast<py::dict>();
                  const int index = static_cast<int>(rocks.size());
                  // Near band: silicate fragments (small) and majors (large)
                  // that carry both LOD handles.
                  auto str = [&](const char* k) {
                      return d.contains(k) && !d[k].is_none() ? d[k].cast<std::string>()
                                                              : std::string();
                  };
                  const bool has_lods = d.contains("lod0") && !d["lod0"].is_none() &&
                                        d.contains("lod1") && !d["lod1"].is_none();
                  const std::string kind = str("kind");
                  if (has_lods && str("family") == "silicate" &&
                      (kind == "fragment" || kind == "major")) {
                      renderer::minors::Fragment fr;
                      fr.lod0 = d["lod0"].cast<std::uint64_t>();
                      fr.lod1 = d["lod1"].cast<std::uint64_t>();
                      fr.bound_radius_mu = d.contains("bound_radius_mu")
                          ? d["bound_radius_mu"].cast<float>() : 0.0f;
                      fr.albedo = vec3_of(d["avg_albedo"]);
                      const bool small = kind == "fragment";
                      (small ? near.small_rocks : near.large_rocks).push_back(index);
                      (small ? near.small_bound_mu : near.large_bound_mu)
                          .push_back(fr.bound_radius_mu);
                      (small ? small_frags : large_frags).push_back(fr);
                  }
                  auto albedo = d["albedo"].is_none() ? std::string()
                                                      : d["albedo"].cast<std::string>();
                  auto normal = d["normal"].is_none() ? std::string()
                                                      : d["normal"].cast<std::string>();
                  rf::CatalogueRock r;
                  r.avg_albedo = vec3_of(d["avg_albedo"]);
                  r.has_impostor = !albedo.empty() && !normal.empty();
                  rocks.push_back(r);
                  paths.emplace_back(std::move(albedo), std::move(normal));
              }
              std::vector<glm::vec3> dirs;
              dirs.reserve(view_dirs.size());
              for (const auto& t : view_dirs)
                  dirs.emplace_back(std::get<0>(t), std::get<1>(t), std::get<2>(t));
              near.view_dirs_gltf = dirs;
              // A view set that is not the octahedral bake layout draws no
              // billboards at all (far::make_impostor_views): say so once.
              if (!dirs.empty() && renderer::far::make_impostor_views(dirs).grid < 2)
                  std::fprintf(stderr,
                               "[far] %zu impostor view dirs are not an octahedral N x N "
                               "layout: rock billboards disabled\n",
                               dirs.size());
              g_far_field.set_catalogue(std::move(rocks), std::move(dirs));
              g_far_atlas_paths = std::move(paths);
              // The draw drops what it found unloadable until a new catalogue.
              ++g_far_catalogue_serial;
              // Recorded: frame() applies it (dropping the old decodes, which
              // joins the workers) on the GL thread, never blocking here.
              if (g_far_pass) g_far_pass->request_atlas_paths(g_far_atlas_paths);
              g_near_catalogue = std::move(near);
              g_near_small_frags = std::move(small_frags);
              g_near_large_frags = std::move(large_frags);
              g_near_field.set_catalogue(g_near_catalogue);
              std::vector<glm::vec3> albedo;
              for (const auto& c : g_far_field.catalogue()) albedo.push_back(c.avg_albedo);
              g_speck_band.set_catalogue(g_near_catalogue, std::move(albedo));
          },
          py::arg("entries"), py::arg("view_dirs"),
          "Catalogue for the far tier: [{'albedo', 'normal' (atlas paths, empty "
          "or None = no impostor), 'avg_albedo': (r, g, b)}, ...] by catalogue "
          "index, and the impostor bake's view directions (glTF axes). "
          "Optional per entry: 'kind' ('fragment' | 'major'), 'family', "
          "'lod0'/'lod1' model handles, 'bound_radius_mu' -- a silicate "
          "fragment / major with both handles streams in the near band.");
    m.def("far_set_rocks",
          [](py::list rocks) {
              std::vector<rf::FlaggedRock> out;
              std::vector<std::uint64_t> keys;
              for (const auto& item : rocks) {
                  const auto d = item.cast<py::dict>();
                  const std::uint64_t key =
                      minor_instance_key(d["instance"].cast<scenegraph::InstanceId>());
                  out.push_back(rf::FlaggedRock{key, d["index"].cast<int>(),
                                                d["radius_mu"].cast<float>()});
                  keys.push_back(key);
              }
              // Unflagged rocks go back to mesh-only now, not on some later
              // frame that may never draw them.
              std::vector<std::uint64_t> dropped;
              for (const std::uint64_t k : g_far_flagged_keys)
                  if (std::find(keys.begin(), keys.end(), k) == keys.end())
                      dropped.push_back(k);
              far_zero_fades(dropped);
              g_far_flagged_keys = std::move(keys);
              g_far_field.set_rocks(std::move(out));
          },
          py::arg("rocks"),
          "Flagged mission/breakup rocks: [{'instance': InstanceId, 'index': "
          "catalogue index (-1 = no impostor), 'radius_mu'}, ...]. Replaces the "
          "list; a rock no longer listed gets far_fade 0 at once.");
    m.def("far_set_sources",
          [](py::list sources) {
              std::vector<rf::DiscSource> out;
              for (const auto& item : sources) out.push_back(disc_source_of(item.cast<py::dict>()));
              g_far_field.set_sources(std::move(out));
              g_near_field.set_sources(g_far_field.active_sources());
              g_speck_band.set_sources(g_far_field.active_sources());
              g_puff_field.set_sources(g_far_field.active_sources());
          },
          py::arg("sources"), "Disc density sources (DiscSource.to_native() dicts).");
    m.def("far_set_frame",
          [](std::optional<std::string> system, std::tuple<double, double, double> anchor) {
              g_far_field.set_frame(std::move(system),
                                    {std::get<0>(anchor), std::get<1>(anchor),
                                     std::get<2>(anchor)});
              g_near_field.set_sources(g_far_field.active_sources());
              g_speck_band.set_sources(g_far_field.active_sources());
              g_puff_field.set_sources(g_far_field.active_sources());
          },
          py::arg("system"), py::arg("anchor"),
          "The viewed system (None: none) and the system position of view-space origin.");
    m.def("far_set_dials",
          [](py::dict d) {
              g_far_field.set_dials(far_dials_of(d));
              g_near_field.set_dials(near_dials_of(d));
              g_speck_band.set_near_dials(near_dials_of(d));
              g_speck_band.set_dials(speck_dials_of(d));
              g_puff_field.set_dials(puff_dials_of(d));
              g_minor_field.set_specks(g_far_enabled, g_far_field.dials().tiers.p_min);
          },
          py::arg("dials"),
          "Set the native far dials; an omitted key resets to its default.");
    m.def("far_set_enabled",
          [](bool on) {
              g_far_enabled = on;
              if (!on) {
                  far_zero_fades(g_far_flagged_keys);
                  g_near_field.clear();   // re-streams when back on
                  g_speck_band.clear();
              }
              g_minor_field.set_specks(on, g_far_field.dials().tiers.p_min);
          },
          py::arg("enabled"),
          "Turn the far tier on or off. Off: no build, no draws, every flagged "
          "rock back to mesh-only, minors stop emitting specks, and the near "
          "band drops its cells.");
    m.def("far_enabled", []() { return g_far_enabled; });
    m.def("rock_specks_set_enabled",
          [](bool on) { g_rock_specks_enabled = on; if (!on) g_speck_band.clear(); },
          py::arg("enabled"), "The rock-field speck band on or off.");
    m.def("rock_specks_enabled", []() { return g_rock_specks_enabled; });
    m.def("rock_puffs_set_enabled", [](bool on) { g_rock_puffs_enabled = on; },
          py::arg("enabled"), "The rock-field puffs on or off.");
    m.def("rock_puffs_enabled", []() { return g_rock_puffs_enabled; });
    m.def("hull_stats",
          []() {
              // The last frame's hull load: the opaque submit summed over
              // every camera it drew (main view + viewscreen feed), and the
              // shadow casters. Main's mirror of the last retired draw
              // (publish). Read by frame_profiler.hull_summary.
              py::dict d;
              const renderer::HullDrawStats& o = g_opaque_hull_stats;
              d["opaque_instances"] = o.instances;
              d["opaque_culled"] = o.culled;
              d["opaque_mesh_draws"] = o.mesh_draws;
              d["shadow_instances"] = g_shadow_hull_stats.instances;
              d["shadow_culled"] = g_shadow_hull_stats.culled;
              d["shadow_mesh_draws"] = g_shadow_hull_stats.mesh_draws;
              return d;
          });
    m.def("far_stats",
          []() {
              py::dict d;
              d["sources"] = g_far_field.source_count();
              d["rocks"] = g_far_field.rock_count();
              d["impostors"] = g_far_impostors;
              d["specks"] = g_far_specks;
              d["draw_calls"] = g_far_draw_calls;
              const auto ns = g_near_field.stats();
              d["near_cells"] = ns.cells;
              d["near_small"] = ns.small;
              d["near_large"] = ns.large;
              d["near_ghosted"] = ns.ghosted;
              d["near_meshes"] = g_near_meshes;
              d["near_billboards"] = g_near_billboards;
              d["near_fading"] = g_near_fading;
              d["speck_cells"] = g_speck_band.cells();
              d["band_specks"] = g_rock_specks_drawn;
              d["puffs"] = g_rock_puffs_drawn;
              return d;
          },
          "{'sources', 'rocks', 'near_cells', 'near_small', 'near_large', "
          "'near_ghosted'} now; {'near_meshes', 'near_billboards', "
          "'near_fading' (of the billboards, translucent)} built, "
          "{'speck_cells'} now, {'band_specks', 'puffs'} submitted, and "
          "{'impostors', 'specks' (far + minor), "
          "'draw_calls'} summed over the cameras the last frame drew.");
    m.def("far_prefetch_atlases",
          []() {
              if (g_far_pass) g_far_pass->request_prefetch();
          },
          "Queue every impostor atlas the far pass has not loaded, failed "
          "or queued for decoding on worker threads (at most "
          "kMaxAtlasDecodesInFlight, which take queued atlases themselves "
          "until none is left), from the next frame() (after any catalogue "
          "change before it). No GL work; a no-op with no far pass.");
    m.def("far_pump_atlas_uploads",
          [](int max_uploads) {
              return g_far_pass ? g_far_pass->request_atlas_uploads(max_uploads) : 0;
          },
          py::arg("max_uploads"),
          "Have the next frame() upload at most `max_uploads` more "
          "prefetched atlases whose decode has finished (never waits; "
          "budgets from calls in one frame add up) and return how many were "
          "pending (queued, decoding, or decoded and not uploaded) at the "
          "last frame() -- at least 1 while a prefetch is not yet started. "
          "0 with no far pass.");
    m.def("far_clear",
          []() {
              far_zero_fades(g_far_flagged_keys);
              g_far_flagged_keys.clear();
              g_far_field.clear();
              g_near_field.set_sources(g_far_field.active_sources());
              g_near_field.clear();
              g_near_field.reset_player();
              g_near_player.reset();
              g_speck_band.set_sources(g_far_field.active_sources());
              g_speck_band.clear();
              g_puff_field.clear();
          },
          "Drop sources, flagged rocks (back to mesh-only), frame, the near "
          "band's cells, contacts, sweep state and player, the speck band's "
          "cells and drawn set, and the puffs; keeps the catalogue.");
    m.def("rockfield_drain_contacts",
          []() { return near_contacts_list(g_near_field.drain_large_contacts()); },
          "Player/large near-rock touches since the last drain: [{'point', "
          "'normal' (rock -> ship), 'rock_centre': VIEW-space tuples, "
          "'rock_radius', 'rel_speed' (GU/s), 'pen', 'key' (int; "
          "rockfield_rearm)}, ...].");
    m.def("rockfield_rearm",
          [](std::uint64_t key) { g_near_field.rearm(key); },
          py::arg("key"),
          "Clear one large rock's touch cooldown (Python rejected its touch "
          "for geometry, e.g. a shield-bubble miss). Unknown key: no-op.");
    m.def("rockfield_catalogue_size",
          []() {
              return g_near_catalogue.small_rocks.size() + g_near_catalogue.large_rocks.size();
          },
          "Rocks in the near catalogue (small + large). 0 after init(): its "
          "model handles died with the old session, so far_tier re-pushes.");
    m.def("rockfield_set_player",
          [](std::optional<scenegraph::InstanceId> iid) {
              // A new player (or none) must not be swept from the old pose.
              if (!iid || !g_near_player || !(*iid == *g_near_player))
                  g_near_field.reset_player();
              g_near_player = iid;
          },
          py::arg("iid"),
          "The instance the near band streams around and whose hull box meets "
          "its rocks, or None (stream around the main camera, no contacts).");
    m.def("rockfield_set_shield_inflate",
          [](float scale) { g_near_shield_inflate = scale; },
          py::arg("scale"),
          "> 0: the player's near-band contact box half extents x this "
          "(shields up); <= 0: the bare hull box.");
    m.def("rockfield_set_promoted",
          [](py::list keys) {
              std::unordered_set<std::uint64_t> s;
              for (const auto& k : keys) s.insert(k.cast<std::uint64_t>());
              g_speck_band.set_excluded(s);   // copied: its rebuild runs on a worker
              g_near_field.set_excluded(std::move(s));
          },
          py::arg("keys"),
          "Large near-rock keys promoted to real objects or destroyed "
          "(rock-promotion): the near band draws nothing and reports no contact "
          "for them, and the speck band draws no speck. Replaces the list.");
    m.def("rockfield_query_large",
          [](std::tuple<double, double, double> c, double radius, float min_r) {
              py::list out;
              for (const auto& h : g_near_field.query_large(
                       {std::get<0>(c), std::get<1>(c), std::get<2>(c)}, radius, min_r)) {
                  py::dict d;
                  d["key"] = h.key;
                  d["pos"] = py::make_tuple(h.rock.pos_sys.x, h.rock.pos_sys.y, h.rock.pos_sys.z);
                  d["radius"] = h.rock.radius;
                  d["rock"] = h.rock.rock;
                  d["axis"] = py::make_tuple(h.rock.tumble_axis.x, h.rock.tumble_axis.y, h.rock.tumble_axis.z);
                  d["rate"] = h.rock.tumble_rate;
                  d["phase"] = h.rock.phase;
                  out.append(d);
              }
              return out;
          },
          py::arg("centre_sys"), py::arg("radius_gu"), py::arg("min_radius_gu"),
          "Large near rocks (every current source) with radius >= min_radius_gu "
          "within radius_gu of centre_sys (SYSTEM coords), nearest first: "
          "[{'key', 'pos' (system), 'radius', 'rock' (catalogue index), 'axis', "
          "'rate', 'phase'}, ...]. Includes promoted keys. Camera-independent.");
    m.def("far_debug_active_sources",
          []() {
              py::list out;
              for (const auto& src : g_far_field.active_sources()) {
                  py::dict d;
                  d["id"] = src.id;
                  d["shape"] = src.shape == rf::DiscSource::Shape::Sphere ? "sphere" : "disc";
                  d["procedural"] = src.procedural;
                  d["view_space"] = src.view_space;
                  d["centre"] = py::make_tuple(src.centre.x, src.centre.y, src.centre.z);
                  d["sphere_radius_gu"] = src.sphere_radius_gu;
                  d["sphere_edge_frac"] = src.sphere_edge_frac;
                  d["noise_scale_gu"] = src.noise_scale_gu;
                  d["noise_contrast"] = src.noise_contrast;
                  d["noise_octaves"] = src.noise_octaves;
                  out.append(d);
              }
              return out;
          },
          "TEST-ONLY: the active sources (system-coordinate centres). Never call "
          "from game code.");
    m.def("far_debug_fade",
          [](scenegraph::InstanceId id) -> float {
              const scenegraph::Instance* inst = g_world.get(id);
              if (inst == nullptr) throw py::value_error("far_debug_fade: no such instance");
              return inst->far_fade;
          },
          py::arg("iid"), "TEST-ONLY: an instance's far_fade. Never call from game code.");
    m.def("atmosphere_debug",
          [](scenegraph::InstanceId id) -> py::object {
              const auto* inst = g_world.get(id);
              if (inst == nullptr) throw py::value_error("unknown instance");
              const auto& a = inst->atmosphere;
              if (!a.enabled) return py::none();
              return py::make_tuple(py::make_tuple(a.color.r, a.color.g, a.color.b),
                                    py::make_tuple(a.sunset_color.r, a.sunset_color.g, a.sunset_color.b),
                                    a.thickness, a.density, a.limb, a.intensity, a.mie);
          },
          py::arg("id"), "Test-only read-back of an instance's atmosphere.");

    // Standalone field for headless probes: no GL, no init(), no frame().
    py::class_<mr::MinorField>(m, "MinorField")
        .def(py::init<>())
        .def("add_cloud",
             [](mr::MinorField& f, py::dict desc, double now) {
                 f.add_cloud(cloud_desc_of(desc), now);
             },
             py::arg("desc"), py::arg("now"))
        .def("remove_cloud", &mr::MinorField::remove_cloud, py::arg("id"))
        .def("detach",
             [](mr::MinorField& f, std::uint32_t id,
                std::tuple<double, double, double> p0,
                std::tuple<float, float, float> v, double t0, py::object debris) {
                 f.detach(id, {std::get<0>(p0), std::get<1>(p0), std::get<2>(p0)},
                          {std::get<0>(v), std::get<1>(v), std::get<2>(v)}, t0,
                          debris_of(debris));
             },
             py::arg("id"), py::arg("p0"), py::arg("v"), py::arg("t0"),
             py::arg("debris") = py::none())
        .def("fade_out",
             [](mr::MinorField& f, std::uint32_t id, float s, double now) {
                 f.fade_out(id, s, now);
             },
             py::arg("id"), py::arg("seconds"), py::arg("now"))
        .def("set_fragments",
             [](mr::MinorField& f, int family, const std::vector<py::tuple>& e) {
                 f.set_fragments(family, fragments_of(e));
             },
             py::arg("family"), py::arg("entries"))
        .def("set_dials",
             [](mr::MinorField& f, py::dict d) { f.set_dials(dials_of(d)); },
             py::arg("dials"))
        .def("dials", [](const mr::MinorField& f) { return dials_dict(f.dials()); })
        .def("step",
             [](mr::MinorField& f, double game_time, const std::vector<float>& view16,
                const std::vector<float>& proj16, float viewport_h, py::dict anchors,
                py::object player, std::tuple<double, double, double> render_origin) {
                 mr::StepInput in;
                 in.game_time = game_time;
                 in.view = mat4_of(view16, "MinorField.step view");
                 in.proj = mat4_of(proj16, "MinorField.step proj");
                 in.viewport_h = viewport_h;
                 in.render_origin = {std::get<0>(render_origin),
                                     std::get<1>(render_origin),
                                     std::get<2>(render_origin)};
                 std::unordered_map<std::uint64_t, glm::vec3> table;
                 for (const auto& [k, v] : anchors)
                     table[k.cast<std::uint64_t>()] = vec3_of(v);
                 in.anchor_of = [table](std::uint64_t key, glm::vec3& out) {
                     const auto it = table.find(key);
                     if (it == table.end()) return false;
                     out = it->second;
                     return true;
                 };
                 if (!player.is_none()) {
                     const auto p = player.cast<py::dict>();
                     in.player = mr::PlayerBox{
                         mat4_of(p["world"].cast<std::vector<float>>(),
                                 "MinorField.step player.world"),
                         vec3_of(p["center"]), vec3_of(p["half"])};
                 }
                 f.step(in);
             },
             py::arg("game_time"), py::arg("view16"), py::arg("proj16"),
             py::arg("viewport_h"), py::arg("anchors") = py::dict(),
             py::arg("player") = py::none(),
             py::arg("render_origin") = std::make_tuple(0.0, 0.0, 0.0),
             "One step. view16/proj16 and player['world'] are 16 floats, "
             "column-major; anchors maps (index<<32)|generation -> RENDER-space "
             "(x,y,z).")
        .def("drain_contacts",
             [](mr::MinorField& f) { return contacts_list(f.drain_contacts()); })
        .def("stats", [](const mr::MinorField& f) { return stats_dict(f.stats()); });

    m.def("set_nebula_wake",
          [](const std::vector<py::dict>& pts) {
              g_nebula_wake.clear();
              g_nebula_wake.reserve(pts.size());
              for (const auto& d : pts) {
                  auto p = d["pos"].cast<std::tuple<float,float,float>>();
                  renderer::NebulaWakePoint wp;
                  wp.pos      = glm::vec3(std::get<0>(p), std::get<1>(p), std::get<2>(p));
                  wp.strength = d["strength"].cast<float>();
                  wp.size     = d["size"].cast<float>();
                  g_nebula_wake.push_back(wp);
              }
          },
          py::arg("points"), "Set the player's nebula wake trail points (pos, strength, size).");

    m.def("set_nebula_godrays",
          [](const std::vector<py::dict>& descs) {
              g_nebula_godrays.clear();
              g_nebula_godrays.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::GodrayFlash g;
                  auto dir = d["dir"].cast<std::tuple<float,float,float>>();
                  g.dir = glm::vec3(std::get<0>(dir), std::get<1>(dir), std::get<2>(dir));
                  g.intensity = d["intensity"].cast<float>();
                  auto c = d["color"].cast<std::tuple<float,float,float>>();
                  g.color = glm::vec3(std::get<0>(c), std::get<1>(c), std::get<2>(c));
                  // Optional: the light's body distance (the star). Absent =
                  // a lightning flash, whose shafts only the sky casts.
                  if (d.contains("distance"))
                      g.distance = d["distance"].cast<float>();
                  g_nebula_godrays.push_back(g);
              }
          },
          py::arg("flashes"),
          "Set the god-ray lights: lightning flashes and the star (with its "
          "render-space \"distance\").");

    m.def("set_lens_flares",
          [](const std::vector<py::dict>& descs) {
              g_lens_flares.clear();
              g_lens_flares.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::LensFlareDescriptor f;
                  auto pos = d["source_world_pos"].cast<std::tuple<float,float,float>>();
                  f.source_world_pos = {std::get<0>(pos),
                                        std::get<1>(pos),
                                        std::get<2>(pos)};
                  auto elements      = d["elements"].cast<std::vector<py::dict>>();
                  f.elements.reserve(elements.size());
                  for (const auto& ed : elements) {
                      renderer::LensFlareElement e;
                      e.wedges       = ed["wedges"].cast<int>();
                      e.texture_path = ed["texture_path"].cast<std::string>();
                      e.position     = ed["position"].cast<float>();
                      e.size         = ed["size"].cast<float>();
                      e.freq         = ed["freq"].cast<float>();
                      e.amp          = ed["amp"].cast<float>();
                      f.elements.push_back(std::move(e));
                  }
                  if (d.contains("brightness"))
                      f.brightness = d["brightness"].cast<float>();
                  g_lens_flares.push_back(std::move(f));
              }
          },
          py::arg("flares"),
          "Set the active lens-flare list, applied each frame().");

    // Introspection for tests/host/test_lens_flare_brightness_binding.py:
    // set_lens_flares has no other way to prove the optional "brightness"
    // key was parsed and stored rather than silently ignored (pybind
    // doesn't reject unread dict keys). Read-only, touches no GL.
    m.def("lens_flares_brightness_debug",
          []() {
              std::vector<float> out;
              out.reserve(g_lens_flares.size());
              for (const auto& f : g_lens_flares) out.push_back(f.brightness);
              return out;
          },
          "Current per-flare brightness values, in set_lens_flares order.");

    m.def("set_torpedoes",
          [](const std::vector<py::dict>& descs) {
              g_torpedoes.clear();
              g_torpedoes.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::TorpedoDescriptor t;
                  auto pos = d["position"].cast<std::tuple<float, float, float>>();
                  t.world_pos = {std::get<0>(pos), std::get<1>(pos), std::get<2>(pos)};
                  t.core_texture = d["core_texture"].cast<std::string>();
                  auto cc = d["core_color"].cast<std::tuple<float, float, float, float>>();
                  t.core_color = {std::get<0>(cc), std::get<1>(cc),
                                   std::get<2>(cc), std::get<3>(cc)};
                  t.core_size_a = d["core_size_a"].cast<float>();
                  t.core_size_b = d["core_size_b"].cast<float>();
                  t.glow_texture = d["glow_texture"].cast<std::string>();
                  auto gc = d["glow_color"].cast<std::tuple<float, float, float, float>>();
                  t.glow_color = {std::get<0>(gc), std::get<1>(gc),
                                   std::get<2>(gc), std::get<3>(gc)};
                  t.glow_size_a = d["glow_size_a"].cast<float>();
                  t.glow_size_b = d["glow_size_b"].cast<float>();
                  t.glow_size_c = d["glow_size_c"].cast<float>();
                  t.flares_texture = d["flares_texture"].cast<std::string>();
                  auto fc = d["flares_color"].cast<std::tuple<float, float, float, float>>();
                  t.flares_color = {std::get<0>(fc), std::get<1>(fc),
                                     std::get<2>(fc), std::get<3>(fc)};
                  t.num_flares     = d["num_flares"].cast<int>();
                  t.flares_size_a  = d["flares_size_a"].cast<float>();
                  t.flares_size_b  = d["flares_size_b"].cast<float>();
                  t.age            = d["age"].cast<float>();
                  t.id             = d["id"].cast<int>();
                  t.is_disruptor   = d["is_disruptor"].cast<bool>();
                  auto fwd = d["forward"].cast<std::tuple<float, float, float>>();
                  t.forward = {std::get<0>(fwd), std::get<1>(fwd), std::get<2>(fwd)};
                  auto sc = d["shell_color"].cast<std::tuple<float, float, float, float>>();
                  t.shell_color = {std::get<0>(sc), std::get<1>(sc),
                                    std::get<2>(sc), std::get<3>(sc)};
                  auto bcc = d["bolt_core_color"].cast<std::tuple<float, float, float, float>>();
                  t.bolt_core_color = {std::get<0>(bcc), std::get<1>(bcc),
                                        std::get<2>(bcc), std::get<3>(bcc)};
                  t.bolt_length = d["bolt_length"].cast<float>();
                  t.bolt_width  = d["bolt_width"].cast<float>();
                  g_torpedoes.push_back(std::move(t));
              }
          },
          py::arg("torpedoes"),
          "Set the active torpedo list, applied each frame().");

    m.def("set_dynamic_lights",
          [](const std::vector<py::dict>& descs) {
              // Any Python light push supersedes a native torpedo-light list
              // still pending a blend (set_dynamic_lights_budgeted).
              g_torpedo_lights_ready = false;
              g_dynamic_lights.clear();
              // Hard clamp to the native per-frame cap (64): silently ignore
              // any excess entries rather than raising. There is no shared
              // warning mechanism in this binding file for a soft-cap
              // condition (the other full-replace bindings here either parse
              // unconditionally or degrade via .contains(), never clamp), so
              // this is a plain comment + hard clamp rather than inventing one.
              const std::size_t n =
                  std::min(descs.size(),
                           static_cast<std::size_t>(renderer::kMaxDynamicLightsPerFrame));
              g_dynamic_lights.reserve(n);
              for (std::size_t i = 0; i < n; ++i)
                  g_dynamic_lights.push_back(dynamic_light_from_dict(descs[i]));
          },
          py::arg("lights"),
          "Replace the active dynamic-light list, applied each frame(). Each "
          "dict has position (pos_a), color, radius, intensity, plus optional "
          "position_b (pos_b defaults to position for a point light), and "
          "optional cone keys direction (3-tuple, world-space axis), up "
          "(3-tuple, world-space axis orienting the ellipse; defaults to "
          "{0,1,0}), spot_tan_x and spot_tan_y (tan(half-angle) along right/up; "
          "absent/None => not a cone, point/strip behaviour unchanged), and "
          "instance_id (an InstanceId; when set, position/position_b/direction/"
          "up above are BODY-frame and frame() resolves them through the "
          "instance's world transform after the store sweep; absent/None => "
          "world-space, unchanged). "
          "Clamped to kMaxDynamicLightsPerFrame entries.");

    m.def("torpedoes_debug", []() { return torpedoes_debug_rows(g_torpedoes); },
          "Read back the pushed torpedo descriptors as 23-tuples.");
    m.def("dynamic_lights_debug",
          []() { return dynamic_lights_debug_rows(g_dynamic_lights); },
          "Read back the pushed dynamic lights, one tuple each.");

    m.def("set_shockwaves",
          [](const std::vector<py::dict>& descs) {
              g_shockwaves.clear();
              g_shockwaves.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::ShockwaveDescriptor s;
                  auto c = d["world_center"].cast<std::tuple<float, float, float>>();
                  s.world_center = {std::get<0>(c), std::get<1>(c), std::get<2>(c)};
                  s.max_radius = d["max_radius"].cast<float>();
                  s.age        = d["age"].cast<float>();
                  s.lifetime   = d["lifetime"].cast<float>();
                  if (d.contains("tint")) {
                      auto t = d["tint"].cast<std::tuple<float, float, float>>();
                      s.tint = {std::get<0>(t), std::get<1>(t), std::get<2>(t)};
                  }
                  g_shockwaves.push_back(std::move(s));
              }
          },
          py::arg("shockwaves"),
          "TEST-ONLY (the live feed is vfx_bindings.h vfx_feed, from the "
          "native table; Stage 9+10 D2): replace the active warp-core breach "
          "shockwaves: a list of dicts with "
          "keys world_center (a (cx,cy,cz) tuple), max_radius, age, lifetime.");

    m.def("set_warp_in_flashes",
          [](const std::vector<py::dict>& descs) {
              g_warp_in_flashes.clear();
              g_warp_in_flashes.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::WarpInFlashDescriptor f;
                  auto c = d["world_center"].cast<std::tuple<float, float, float>>();
                  f.world_center = {std::get<0>(c), std::get<1>(c), std::get<2>(c)};
                  auto fw = d["forward"].cast<std::tuple<float, float, float>>();
                  f.forward  = {std::get<0>(fw), std::get<1>(fw), std::get<2>(fw)};
                  f.radius   = d["radius"].cast<float>();
                  f.age      = d["age"].cast<float>();
                  f.lifetime = d["lifetime"].cast<float>();
                  g_warp_in_flashes.push_back(f);
              }
          },
          py::arg("flashes"),
          "TEST-ONLY (the live feed is vfx_bindings.h vfx_feed, from the "
          "native table; Stage 9+10 D2): replace the active warp-in flashes "
          "(warp-in spec 6.3; NOT the "
          "screen-space set_warp_flash_intensity): a list of dicts with keys "
          "world_center (render-space (x,y,z)), forward (unit (x,y,z)), "
          "radius (GU), age, lifetime.");

    m.def("set_warp_in_flash_params",
          [](const py::dict& d) {
              auto& p = g_warp_in_flash_params;
              if (d.contains("core_radii"))   p.core_radii   = d["core_radii"].cast<float>();
              if (d.contains("streak_radii")) p.streak_radii = d["streak_radii"].cast<float>();
              if (d.contains("ring_radii"))   p.ring_radii   = d["ring_radii"].cast<float>();
              if (d.contains("intensity"))    p.intensity    = d["intensity"].cast<float>();
              if (d.contains("streak_end"))   p.streak_end   = d["streak_end"].cast<float>();
              if (d.contains("ring_rise"))    p.ring_rise    = d["ring_rise"].cast<float>();
              if (d.contains("tint")) {
                  auto t = d["tint"].cast<std::tuple<float, float, float>>();
                  p.tint = {std::get<0>(t), std::get<1>(t), std::get<2>(t)};
              }
          },
          py::arg("params"),
          "TEST-ONLY (the live look is pushed by warp_in_dials through "
          "warp_in_flash_set_params; Stage 9+10 D2): warp-in flash look (the "
          "\"warp in\" dials): dict with any of "
          "core_radii, streak_radii, ring_radii, intensity, streak_end, "
          "ring_rise (fractions of the life), tint ((r,g,b)). "
          "Absent keys keep their value.");

    m.def("set_hit_vfx",
          [](const std::vector<py::dict>& descs) {
              g_hit_vfx.clear();
              g_hit_vfx.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::HitVfxDescriptor v;
                  auto pos = d["position"].cast<std::tuple<float, float, float>>();
                  v.world_pos = {std::get<0>(pos), std::get<1>(pos), std::get<2>(pos)};
                  auto n = d["normal"].cast<std::tuple<float, float, float>>();
                  v.surface_normal = {std::get<0>(n), std::get<1>(n), std::get<2>(n)};
                  v.severity = d["severity"].cast<int>();
                  v.age = d["age"].cast<float>();
                  if (d.contains("instance_id") && !d["instance_id"].is_none()) {
                      v.instance_id = d["instance_id"].cast<scenegraph::InstanceId>();
                  }
                  v.weapon_kind = d.contains("weapon_kind") ? d["weapon_kind"].cast<int>() : 1;
                  v.spark_count = d.contains("spark_count") ? d["spark_count"].cast<int>() : 0;
                  if (d.contains("body_point") && !d["body_point"].is_none()) {
                      auto bp = d["body_point"].cast<std::tuple<float, float, float>>();
                      v.body_point = {std::get<0>(bp), std::get<1>(bp), std::get<2>(bp)};
                      // Both the flash and the sparks ride this. body_point
                      // defaults to the model origin, a legitimate value, so
                      // presence is flagged rather than sniffed.
                      v.has_body_anchor = true;
                  }
                  if (d.contains("body_normal") && !d["body_normal"].is_none()) {
                      auto bn = d["body_normal"].cast<std::tuple<float, float, float>>();
                      v.body_normal = {std::get<0>(bn), std::get<1>(bn), std::get<2>(bn)};
                  }
                  g_hit_vfx.push_back(std::move(v));
              }
          },
          py::arg("vfx"),
          "TEST-ONLY (the live feed is vfx_bindings.h vfx_feed, from the "
          "native table; Stage 9+10 D2): set the active hit-VFX list, "
          "applied each frame(). Each dict has "
          "position + normal + severity + age, plus optional spark fields "
          "(instance_id, body_point, body_normal, weapon_kind, spark_count).");

    m.def("set_hull_discharges",
          [](const std::vector<py::dict>& descs) {
              g_hull_discharges.clear();
              g_hull_discharges.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::HullDischarge h;
                  auto p = d["world_pos"].cast<std::tuple<float,float,float>>();
                  h.world_pos = glm::vec3(std::get<0>(p), std::get<1>(p), std::get<2>(p));
                  h.age  = d["age"].cast<float>();
                  h.life = d["life"].cast<float>();
                  h.size = d["size"].cast<float>();
                  auto c = d["color"].cast<std::tuple<float,float,float>>();
                  h.color = glm::vec3(std::get<0>(c), std::get<1>(c), std::get<2>(c));
                  g_hull_discharges.push_back(h);
              }
          },
          py::arg("discharges"), "Set active hull electrical discharges.");

    m.def("set_particle_emitters",
          [](const std::vector<py::dict>& descs) {
              g_particle_emitters.clear();
              g_particle_emitters.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::ParticleEmitterDescriptor e;
                  if (d.contains("instance_id") && !d["instance_id"].is_none())
                      e.instance_id = d["instance_id"].cast<scenegraph::InstanceId>();
                  auto p = d["emit_pos"].cast<std::tuple<float,float,float>>();
                  e.emit_pos = {std::get<0>(p), std::get<1>(p), std::get<2>(p)};
                  auto dir = d["emit_dir"].cast<std::tuple<float,float,float>>();
                  e.emit_dir = {std::get<0>(dir), std::get<1>(dir), std::get<2>(dir)};
                  auto vel = d["emit_vel_world"].cast<std::tuple<float,float,float>>();
                  e.emit_vel_world = {std::get<0>(vel), std::get<1>(vel), std::get<2>(vel)};
                  e.inherit            = d["inherit"].cast<float>();
                  e.emit_velocity      = d["emit_velocity"].cast<float>();
                  e.angle_variance     = d["angle_variance"].cast<float>();
                  e.emit_life          = d["emit_life"].cast<float>();
                  e.emit_life_variance = d["emit_life_variance"].cast<float>();
                  e.emit_frequency     = d["emit_frequency"].cast<float>();
                  e.effect_age         = d["effect_age"].cast<float>();
                  e.stop_age           = d["stop_age"].cast<float>();
                  e.draw_old_to_new    = d["draw_old_to_new"].cast<int>();
                  e.texture_path       = d["texture_path"].cast<std::string>();
                  auto load_keys = [&](const char* key, int& count, renderer::ParticleKey* out, bool color) {
                      count = 0;
                      if (!d.contains(key)) return;
                      for (const auto& k : d[key].cast<std::vector<py::tuple>>()) {
                          if (count >= 8) break;
                          renderer::ParticleKey pk;
                          pk.t = k[0].cast<float>();
                          if (color) { pk.r = k[1].cast<float>(); pk.g = k[2].cast<float>(); pk.b = k[3].cast<float>(); }
                          else       { pk.v = k[1].cast<float>(); }
                          out[count++] = pk;
                      }
                  };
                  load_keys("color_keys", e.num_color_keys, e.color_keys, true);
                  load_keys("alpha_keys", e.num_alpha_keys, e.alpha_keys, false);
                  load_keys("size_keys",  e.num_size_keys,  e.size_keys,  false);
                  // A2 explosion extensions — default to A1 behaviour when absent.
                  e.blend_mode            = d.contains("blend_mode")            ? d["blend_mode"].cast<int>()            : 0;
                  e.emit_radius           = d.contains("emit_radius")           ? d["emit_radius"].cast<float>()           : 0.0f;
                  e.random_velocity_cone  = d.contains("random_velocity_cone")  ? d["random_velocity_cone"].cast<float>()  : 0.0f;
                  e.random_velocity_speed = d.contains("random_velocity_speed") ? d["random_velocity_speed"].cast<float>() : 0.0f;
                  e.damping     = d.contains("damping")     ? d["damping"].cast<float>()     : 0.0f;
                  e.tail_length = d.contains("tail_length") ? d["tail_length"].cast<float>() : 0.0f;
                  e.atlas_cols  = d.contains("atlas_cols")  ? d["atlas_cols"].cast<int>()    : 1;
                  e.atlas_rows  = d.contains("atlas_rows")  ? d["atlas_rows"].cast<int>()    : 1;
                  e.seed        = d.contains("seed")        ? d["seed"].cast<float>()        : 0.0f;
                  // Sprite library (spec 2026-10-16 §7.4); defaults = today.
                  e.playback  = d.contains("playback")  ? d["playback"].cast<int>()    : 0;
                  e.fps       = d.contains("fps")       ? d["fps"].cast<float>()       : 0.0f;
                  e.orient    = d.contains("orient")    ? d["orient"].cast<int>()      : 0;
                  e.roll_rate = d.contains("roll_rate") ? d["roll_rate"].cast<float>() : 0.0f;
                  if (d.contains("pivot")) {
                      auto p = d["pivot"].cast<std::tuple<float, float>>();
                      e.pivot = glm::vec2(std::get<0>(p), std::get<1>(p));
                  }
                  g_particle_emitters.push_back(std::move(e));
              }
          },
          py::arg("emitters"),
          "TEST-ONLY (the live feed is particle_records.h particles_feed, "
          "from the native registry; Stage 9+10 D3): set the active "
          "particle-emitter list, applied each frame().");

    m.def("set_phaser_beams",
          [](const std::vector<py::dict>& descs) {
              g_phaser_beams.clear();
              g_phaser_beams.reserve(descs.size());
              for (const auto& d : descs)
                  g_phaser_beams.push_back(beam_from_dict(d));
          },
          py::arg("beams"),
          "Set the active phaser-beam list, applied each frame().");

    m.def("set_tractor_beams",
          [](const std::vector<py::dict>& descs) {
              g_tractor_beams.clear();
              g_tractor_beams.reserve(descs.size());
              for (const auto& d : descs)
                  g_tractor_beams.push_back(beam_from_dict(d));
          },
          py::arg("beams"),
          "Set the active tractor-beam list (rendered by the shared beam pass), "
          "applied each frame().");

    m.def("phaser_beams_debug", []() { return beams_debug(g_phaser_beams); },
          "Read back the pushed phaser-beam descriptors as 20-tuples.");
    m.def("tractor_beams_debug", []() { return beams_debug(g_tractor_beams); },
          "Read back the pushed tractor-beam descriptors as 20-tuples.");

    m.def("set_spv_overlay_beams",
          [](const std::vector<py::dict>& descs) {
              g_spv_overlay_beams.clear();
              g_spv_overlay_beams.reserve(descs.size());
              for (const auto& d : descs)
                  g_spv_overlay_beams.push_back(beam_from_dict(d));
          },
          py::arg("beams"),
          "Set the Ship Property Viewer phaser strip/arc overlay beams "
          "(rendered depth-test-off in viewer_mode). Applied each frame().");

    m.def("clear_spv_overlay_beams",
          []() { g_spv_overlay_beams.clear(); },
          "Clear the SPV phaser overlay beams. Takes effect next frame().");

    m.def("set_debug_cylinders",
          [](const std::vector<py::dict>& descs) {
              g_debug_cylinders.clear();
              g_debug_cylinders.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::DebugCylinder c;
                  if (d.contains("center")) {
                      auto v = d["center"].cast<std::array<float, 3>>();
                      c.center = {v[0], v[1], v[2]};
                  }
                  if (d.contains("axis")) {
                      auto v = d["axis"].cast<std::array<float, 3>>();
                      c.axis = {v[0], v[1], v[2]};
                  }
                  if (d.contains("radius")) c.radius = d["radius"].cast<float>();
                  if (d.contains("length")) c.length = d["length"].cast<float>();
                  if (d.contains("color")) {
                      auto v = d["color"].cast<std::array<float, 3>>();
                      c.color = {v[0], v[1], v[2]};
                  }
                  g_debug_cylinders.push_back(c);
              }
          },
          py::arg("cylinders"),
          "Set the world-space debug wireframe cylinders (Ship Property Viewer "
          "glow-region overlay; rendered depth-test-off in viewer_mode only). "
          "Each dict: center, axis, radius, length, color. Applied each frame().");

    m.def("clear_debug_cylinders",
          []() { g_debug_cylinders.clear(); },
          "Clear the debug wireframe cylinders. Takes effect next frame().");

    m.def("set_debug_boxes",
          [](const std::vector<py::dict>& descs) {
              g_debug_boxes.clear();
              g_debug_boxes.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::DebugBox b;
                  auto v3 = [&](const char* k, glm::vec3& out) {
                      if (d.contains(k)) {
                          auto v = d[k].cast<std::array<float, 3>>();
                          out = {v[0], v[1], v[2]};
                      }
                  };
                  v3("center", b.center); v3("ex", b.ex); v3("ey", b.ey);
                  v3("ez", b.ez); v3("color", b.color);
                  g_debug_boxes.push_back(b);
              }
          },
          py::arg("boxes"),
          "Set the world-space debug wireframe boxes (SPV glow-region overlay; "
          "viewer_mode only). Each dict: center, ex, ey, ez, color.");

    m.def("clear_debug_boxes",
          []() { g_debug_boxes.clear(); },
          "Clear the debug wireframe boxes. Takes effect next frame().");

    m.def("set_debug_spheres",
          [](const std::vector<py::dict>& descs) {
              g_debug_spheres.clear();
              g_debug_spheres.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::DebugSphere s;
                  if (d.contains("center")) {
                      auto v = d["center"].cast<std::array<float, 3>>();
                      s.center = {v[0], v[1], v[2]};
                  }
                  if (d.contains("radius")) s.radius = d["radius"].cast<float>();
                  if (d.contains("color")) {
                      auto v = d["color"].cast<std::array<float, 3>>();
                      s.color = {v[0], v[1], v[2]};
                  }
                  g_debug_spheres.push_back(s);
              }
          },
          py::arg("spheres"),
          "Set the world-space debug wireframe spheres (SPV selected-subsystem "
          "volume; viewer_mode only). Each dict: center, radius, color.");

    m.def("clear_debug_spheres",
          []() { g_debug_spheres.clear(); },
          "Clear the debug wireframe spheres. Takes effect next frame().");

    m.def("set_debug_cones",
          [](const std::vector<py::dict>& descs) {
              g_debug_cones.clear();
              g_debug_cones.reserve(descs.size());
              for (const auto& d : descs) {
                  renderer::DebugCone c;
                  if (d.contains("apex")) {
                      auto v = d["apex"].cast<std::array<float, 3>>();
                      c.apex = {v[0], v[1], v[2]};
                  }
                  if (d.contains("axis")) {
                      auto v = d["axis"].cast<std::array<float, 3>>();
                      c.axis = {v[0], v[1], v[2]};
                  }
                  if (d.contains("radius")) c.radius = d["radius"].cast<float>();
                  if (d.contains("length")) c.length = d["length"].cast<float>();
                  if (d.contains("color")) {
                      auto v = d["color"].cast<std::array<float, 3>>();
                      c.color = {v[0], v[1], v[2]};
                  }
                  // radius_y defaults to radius (circular cone); up defaults
                  // to the struct default {0,1,0}.
                  c.radius_y = c.radius;
                  if (d.contains("radius_y") && !d["radius_y"].is_none()) {
                      c.radius_y = d["radius_y"].cast<float>();
                  }
                  if (d.contains("up") && !d["up"].is_none()) {
                      auto v = d["up"].cast<std::array<float, 3>>();
                      c.up = {v[0], v[1], v[2]};
                  }
                  g_debug_cones.push_back(c);
              }
          },
          py::arg("cones"),
          "Set the world-space debug wireframe cones (SPV cone light-emitter "
          "overlay; rendered depth-test-off in viewer_mode only). Each dict: "
          "apex, axis, radius, length, color, plus optional radius_y (base "
          "radius along up; defaults to radius) and up (3-tuple, orients the "
          "ellipse; defaults to {0,1,0}). Applied each frame().");

    m.def("clear_debug_cones",
          []() { g_debug_cones.clear(); },
          "Clear the debug wireframe cones. Takes effect next frame().");

    m.def("set_transform_gizmo",
          [](std::array<float, 3> o,
             std::array<float, 3> ax, std::array<float, 3> ay, std::array<float, 3> az,
             float length, int highlight, int handle_kind) {
              g_transform_gizmo.origin = {o[0], o[1], o[2]};
              g_transform_gizmo.axis[0] = {ax[0], ax[1], ax[2]};
              g_transform_gizmo.axis[1] = {ay[0], ay[1], ay[2]};
              g_transform_gizmo.axis[2] = {az[0], az[1], az[2]};
              g_transform_gizmo.length = length;
              g_transform_gizmo.highlight = highlight;
              g_transform_gizmo.handle_kind = handle_kind;
          },
          py::arg("origin"), py::arg("axis_x"), py::arg("axis_y"), py::arg("axis_z"),
          py::arg("length"), py::arg("highlight"), py::arg("handle_kind"),
          "Set the Ship Property Viewer transform gizmo (three coloured "
          "arrows; rendered depth-test-off in viewer_mode only). "
          "highlight: 0/1/2 brightens that axis, -1 for none. "
          "handle_kind: 0 = cone tip (Move), 1 = cube tip (Scale), "
          "2 = rings (Rotate). "
          "Applied each frame().");

    m.def("clear_transform_gizmo",
          []() { g_transform_gizmo.length = 0.0f; },
          "Hide the transform gizmo. Takes effect next frame().");

    m.def("set_hologram_ship",
          [](scenegraph::InstanceId iid,
             std::array<float, 3> color,
             float opacity_facing,
             float opacity_grazing) {
              g_hologram_ship.active          = true;
              g_hologram_ship.instance        = iid;
              g_hologram_ship.color           = {color[0], color[1], color[2]};
              g_hologram_ship.opacity_facing  = opacity_facing;
              g_hologram_ship.opacity_grazing = opacity_grazing;
          },
          py::arg("instance_id"), py::arg("color"),
          py::arg("opacity_facing"), py::arg("opacity_grazing"),
          "Set the ship drawn as a Fresnel hologram overlay. Pass the scenegraph "
          "InstanceId of the ship, its tint color (r,g,b), and opacity at facing "
          "and grazing angles. Takes effect next frame().");
    m.def("clear_hologram_ship",
          []() { g_hologram_ship = renderer::HologramShip{}; },
          "Clear the hologram overlay (deactivates it). Takes effect next frame().");
    m.def("set_running_lights",
          [](scenegraph::InstanceId id,
             const std::vector<std::array<float, 9>>& lights, float phase) {
              std::vector<renderer::RunningLight> out;
              out.reserve(lights.size());
              for (const auto& a : lights) {
                  renderer::RunningLight l;
                  l.body_pos = {a[0], a[1], a[2]};
                  l.rgb      = {a[3], a[4], a[5]};
                  l.size = a[6]; l.period = a[7]; l.duration = a[8];
                  out.push_back(l);
              }
              g_running_lights.set(id, std::move(out), phase);
          },
          py::arg("instance_id"), py::arg("lights"), py::arg("phase"),
          "Set a ship's running lights: each (px,py,pz, r,g,b, size, period, "
          "duration), body frame, unscaled GU. An empty list removes the ship.");
    m.def("set_running_light_levels",
          [](const std::vector<std::pair<scenegraph::InstanceId, float>>& levels) {
              g_running_lights.set_levels(levels);
          },
          py::arg("levels"),
          "Per-frame brightness (instance_id, level in [0,1]). Ships not listed "
          "draw dark this frame.");
    m.def("set_running_light_dials",
          [](float size_gu_per_radius, float min_px, float intensity) {
              g_running_light_dials = {size_gu_per_radius, min_px, intensity};
          },
          py::arg("size_gu_per_radius"), py::arg("min_px"), py::arg("intensity"));
    m.def("set_plating_params",
          [](const std::vector<float>& params) {
              const std::size_t n = std::min<std::size_t>(params.size(), renderer::plating::kParamCount);
              for (std::size_t i = 0; i < n; ++i)
                  dauntless_plating::g_params[i] = params[i];
          },
          py::arg("params"),
          "SPIKE: hull-plating layer params (engine/appc/plating_dials.py).");
    m.def("plating_param_defaults",
          []() {
              const float* d = dauntless_plating::param_defaults();
              return std::vector<float>(d, d + renderer::plating::kParamCount);
          },
          "The kParamCount shipped plating params (frame.cc's g_params "
          "initializer), unaffected by set_plating_params.");
    m.def("set_interior_near_gu",
          [](float gu) { g_interior_near_gu = gu; }, py::arg("gu"),
          "Rooms near distance (InteriorPolicy::near_gu) for the main view. "
          "Developer Options -> Hull damage only.");
    m.def("interior_near_gu", []() { return g_interior_near_gu; });
    m.def("interior_near_gu_default",
          []() { return renderer::InteriorPolicy{}.near_gu; });
    m.def("running_lights_set_enabled",
          [](bool v) { g_running_lights_enabled = v; }, py::arg("enabled"));
    m.def("running_lights_enabled", []() { return g_running_lights_enabled; });
    m.def("running_light_count",
          []() { return static_cast<int>(g_running_lights.size()); });
    m.def("set_cloak_ships",
          [](const std::vector<std::pair<scenegraph::InstanceId, float>>& ships) {
              dauntless::host::instance_ops::set_cloak_ships(ships);
          },
          py::arg("ships"),
          "Set the cloaking ships drawn as refractive shells this frame. Each "
          "entry is (instance_id, frac) where frac in [0,1] is cloak progress "
          "(0 = visible, 1 = fully cloaked). Replaces the prior list; pass an "
          "empty list to draw none. Takes effect next frame().");
    m.def("cloak_ships_current",
          []() {
              py::list out;
              for (const auto& c : g_cloak_ships)
                  out.append(py::make_tuple(c.instance, c.frac));
              return out;
          },
          "[(instance_id, frac)]: the cloak pass's list as it holds it now "
          "(frac at float precision), whoever pushed it (the cloak item, "
          "hide_mask.h, or set_cloak_ships).");
    m.def("set_cloak_dials",
          [](float strength, float dispersion, std::array<float, 3> tint,
             float opacity_floor, float opacity_ceiling, float shimmer_amp,
             float shimmer_speed, float vertex_wobble, float normal_bias) {
              // The draw hands these to the cloak pass (CloakDials).
              renderer::CloakDials& d = g_settings.cloak;
              d.strength = strength;
              d.dispersion = dispersion;
              d.tint = {tint[0], tint[1], tint[2]};
              d.opacity_floor = opacity_floor;
              d.opacity_ceiling = opacity_ceiling;
              d.shimmer_amp = shimmer_amp;
              d.shimmer_speed = shimmer_speed;
              d.vertex_wobble = vertex_wobble;
              d.normal_bias = normal_bias;
          },
          py::arg("strength"), py::arg("dispersion"),
          py::arg("tint") = std::array<float, 3>{0.20f, 0.85f, 0.55f},
          py::arg("opacity_floor") = 0.10f,
          py::arg("opacity_ceiling") = 0.50f,
          py::arg("shimmer_amp") = 0.010f,
          py::arg("shimmer_speed") = 6.0f,
          py::arg("vertex_wobble") = 0.05f,
          py::arg("normal_bias") = 1.0f,
          "Live-tune the cloak: max screen-space refraction offset (strength), "
          "prism split (dispersion), rim tint (r,g,b), glow-keyed opacity "
          "floor/ceiling, animated screen-space shimmer amp/speed, vertex-wobble "
          "amplitude (game units), and normal_bias (0 = flat, 1 = grazing).");
    m.def("set_hologram_only_mode",
          [](bool enabled, std::array<float, 3> bg) {
              g_hologram_only_mode = enabled;
              g_hologram_bg = {bg[0], bg[1], bg[2]};
          },
          py::arg("enabled"), py::arg("bg") = std::array<float, 3>{0.0f, 0.0f, 0.0f},
          "When enabled, frame() clears to bg (r,g,b) and skips the space scene "
          "and bridge pass, drawing only the hologram + subsystem pins.");
    m.def("set_spv_hull_mode",
          [](bool enabled) { g_spv_hull_mode = enabled; },
          py::arg("enabled"),
          "Ship Property Viewer render mode. When enabled, the active hologram "
          "ship is drawn with its real hull textures (full opaque lighting) "
          "instead of the Fresnel hologram. Default false = hologram.");
    m.def("get_instance_bounds",
          [](scenegraph::InstanceId iid) -> py::object {
              const scenegraph::Instance* inst = g_world.get(iid);
              if (inst == nullptr) return py::none();
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr) return py::none();
              renderer::Aabb box = renderer::compute_model_aabb(*model);
              const glm::vec4 c = inst->world * glm::vec4(box.center, 1.0f);
              // Uniform-scale factor baked into the instance world matrix
              // (the X basis column length), so the world-space bounding
              // radius matches the rendered size even if the ship is scaled.
              const float scale = glm::length(glm::vec3(inst->world[0]));
              const float radius = glm::length(box.half_extents) * scale;
              const glm::dvec3 o = view_offset_of(*inst);
              return py::make_tuple(c.x + o.x, c.y + o.y, c.z + o.z, radius);
          },
          py::arg("instance_id"),
          "Return (cx, cy, cz, radius) VIEW-space bounding sphere of the "
          "instance's model, or None if the instance/model is not resolvable.");
    m.def("get_instance_head_center",
          [](scenegraph::InstanceId iid) -> py::object {
              // World-space centre of a posed character's HEAD -- the officer
              // zoom look-at point. The skinning and the head/body partition
              // live in renderer::skinned_head_center (renderer/head_center.h);
              // this adds inst.world and the view offset. Returns None for an
              // unskinned / not-yet-posed instance (caller -> captain view).
              //
              // Unlike get_instance_bounds (static AABB * inst.world), this
              // uses the bone palette: a bridge officer sits at inst.world ==
              // identity with the station offset baked into the palette, so
              // get_instance_bounds collapses every officer to ~the model
              // origin (low + identical for all). The body AABB centre reads
              // too low (waist); the head centre gives a level look at the face.
              const scenegraph::Instance* inst = g_world.get(iid);
              if (inst == nullptr) return py::none();
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr || inst->bone_palette.empty()) return py::none();
              // Memoised on its exact inputs (renderer/head_center.h): the
              // tooltip pick, the zoom look-at and the watch all ask for the
              // same officer in one frame (perf-register SIG-183).
              const std::optional<glm::vec3> local = g_head_center_cache.get(
                  iid, inst->model_handle, *model, inst->bone_palette);
              if (!local) return py::none();
              const glm::vec3 center = *local;
              const glm::vec4 c = inst->world * glm::vec4(center, 1.0f);
              const glm::dvec3 o = view_offset_of(*inst);
              return py::make_tuple(c.x + o.x, c.y + o.y, c.z + o.z);
          },
          py::arg("instance_id"),
          "Return (cx, cy, cz) VIEW-space centre of a posed character's HEAD "
          "(vertices in the grafted head mesh range, model->head_mesh_begin, "
          "or bound to 'Bip01 Head' as a fallback for non-composed models), "
          "or the full skinned centre if there is no head, or None if "
          "unskinned / not posed. The officer zoom look-at point — "
          "get_instance_bounds ignores the bone palette.");
    m.def("set_subsystem_pins",
          [](const std::vector<std::tuple<std::array<float, 3>, int, bool>>& pins) {
              g_subsystem_pins.clear();
              g_subsystem_pins.reserve(pins.size());
              for (const auto& t : pins) {
                  renderer::SubsystemPin p;
                  const auto& pos = std::get<0>(t);
                  p.world_pos   = {pos[0], pos[1], pos[2]};
                  p.icon_id     = std::get<1>(t);
                  p.highlighted = std::get<2>(t);
                  g_subsystem_pins.push_back(p);
              }
          },
          py::arg("pins"),
          "Set the subsystem pin billboard list. Each element is "
          "(world_pos:(x,y,z), icon_id:int, highlighted:bool). Applied each frame().");
    m.def("clear_subsystem_pins",
          []() { g_subsystem_pins.clear(); },
          "Clear all subsystem pin billboards. Takes effect next frame().");

    m.def("set_target_reticle",
          [](bool visible,
             std::array<float, 3> ship_center, float ship_radius,
             py::object subtarget_pos, float bar_alignment) {
              g_target_reticle.visible     = visible;
              g_target_reticle.ship_center = {ship_center[0], ship_center[1], ship_center[2]};
              g_target_reticle.ship_radius = ship_radius;
              g_target_reticle.has_bars      = visible;
              g_target_reticle.bar_alignment = bar_alignment;
              if (subtarget_pos.is_none()) {
                  g_target_reticle.has_subtarget = false;
              } else {
                  auto s = subtarget_pos.cast<std::array<float, 3>>();
                  g_target_reticle.has_subtarget = true;
                  g_target_reticle.subtarget_pos = {s[0], s[1], s[2]};
              }
          },
          py::arg("visible"), py::arg("ship_center"), py::arg("ship_radius"),
          py::arg("subtarget_pos"), py::arg("bar_alignment"),
          "Set the target reticle: full-ship corner box, optional subtarget "
          "crosshair, and fore/aft side bars whose arrows sit at bar_alignment "
          "([-1,+1], +1 fore). Applied each frame().");
    m.def("clear_target_reticle",
          []() { g_target_reticle = renderer::TargetReticle{}; },
          "Hide the target reticle. Takes effect next frame().");

    // ── Helm -> Set Course star map ──────────────────────────────────────
    m.def("starmap_set_enabled",
          [](bool enabled) { g_starmap_scene.enabled = enabled; },
          py::arg("enabled"),
          "Show/hide the star map. Off by default; the pass is skipped "
          "entirely when off, so production frames are byte-identical.");
    m.def("starmap_set_viewport",
          [](int x, int y, int w, int h) {
              g_starmap_scene.viewport = {x, y, w, h};
          },
          py::arg("x"), py::arg("y"), py::arg("w"), py::arg("h"),
          "Set the map's sub-rect in FRAMEBUFFER pixels, GL convention "
          "(origin bottom-left). A zero-area rect makes the pass a no-op.");
    m.def("starmap_set_camera",
          [](std::tuple<float,float,float> eye,
             std::tuple<float,float,float> target,
             std::tuple<float,float,float> up,
             float fov_y_rad, float near, float far) {
              g_starmap_camera.eye    = {std::get<0>(eye), std::get<1>(eye), std::get<2>(eye)};
              g_starmap_camera.target = {std::get<0>(target), std::get<1>(target), std::get<2>(target)};
              g_starmap_camera.up     = {std::get<0>(up), std::get<1>(up), std::get<2>(up)};
              g_starmap_camera.fov_y_rad = fov_y_rad;
              g_starmap_camera.near = near;
              g_starmap_camera.far  = far;
              // No aspect argument on purpose: the pass derives it from the
              // map's own sub-rect, which is the same rect
              // engine/ui/star_map.project_points uses for picking, so the
              // drawn stars and the clickable stars agree by construction.
          },
          py::arg("eye"), py::arg("target"), py::arg("up"),
          py::arg("fov_y_rad"), py::arg("near"), py::arg("far"),
          "Set the star map's own orbit camera. Independent of set_camera() — "
          "the gameplay camera keeps rendering the live scene around the modal.");
    m.def("starmap_set_scene",
          [](const std::vector<std::tuple<std::array<float,3>, std::array<float,3>,
                                          float, float, float, float>>& discs,
             const std::vector<std::tuple<std::array<float,3>, std::array<float,3>,
                                          std::array<float,3>>>& lines,
             const std::vector<std::tuple<std::array<float,3>, std::array<float,3>,
                                          float, bool,
                                          std::array<float,3>>>& points,
             const std::vector<std::tuple<std::array<float,3>, int,
                                          std::array<float,3>, float>>& brackets,
             const std::vector<std::tuple<std::array<float,3>, std::array<float,3>,
                                          float, float>>& starclouds) {
              g_starmap_scene.discs.clear();
              g_starmap_scene.discs.reserve(discs.size());
              for (const auto& t : discs) {
                  renderer::StarMapDisc d;
                  const auto& p = std::get<0>(t);
                  const auto& c = std::get<1>(t);
                  d.position = {p[0], p[1], p[2]};
                  d.color    = {c[0], c[1], c[2]};
                  d.radius   = std::get<2>(t);
                  d.opacity  = std::get<3>(t);
                  d.border_opacity = std::get<4>(t);
                  d.hatch_opacity  = std::get<5>(t);
                  g_starmap_scene.discs.push_back(d);
              }
              g_starmap_scene.lines.clear();
              g_starmap_scene.lines.reserve(lines.size());
              for (const auto& t : lines) {
                  renderer::StarMapLine l;
                  const auto& a = std::get<0>(t);
                  const auto& b = std::get<1>(t);
                  const auto& c = std::get<2>(t);
                  l.a     = {a[0], a[1], a[2]};
                  l.b     = {b[0], b[1], b[2]};
                  l.color = {c[0], c[1], c[2]};
                  g_starmap_scene.lines.push_back(l);
              }
              g_starmap_scene.points.clear();
              g_starmap_scene.points.reserve(points.size());
              for (const auto& t : points) {
                  renderer::StarMapPoint pt;
                  const auto& p = std::get<0>(t);
                  const auto& c = std::get<1>(t);
                  pt.position = {p[0], p[1], p[2]};
                  pt.color    = {c[0], c[1], c[2]};
                  pt.size_px  = std::get<2>(t);
                  pt.selected = std::get<3>(t);
                  const auto& cc = std::get<4>(t);
                  pt.core_color = {cc[0], cc[1], cc[2]};
                  g_starmap_scene.points.push_back(pt);
              }
              g_starmap_scene.brackets.clear();
              g_starmap_scene.brackets.reserve(brackets.size());
              for (const auto& t : brackets) {
                  renderer::StarMapBracket br;
                  const auto& p = std::get<0>(t);
                  const auto& c = std::get<2>(t);
                  br.position = {p[0], p[1], p[2]};
                  br.mark     = std::get<1>(t);
                  br.color    = {c[0], c[1], c[2]};
                  br.size_px  = std::get<3>(t);
                  g_starmap_scene.brackets.push_back(br);
              }
              g_starmap_scene.starclouds.clear();
              g_starmap_scene.starclouds.reserve(starclouds.size());
              for (const auto& t : starclouds) {
                  renderer::StarMapStarCloud g;
                  const auto& p = std::get<0>(t);
                  const auto& c = std::get<1>(t);
                  g.position = {p[0], p[1], p[2]};
                  g.color    = {c[0], c[1], c[2]};
                  g.size_px  = std::get<2>(t);
                  g.opacity  = std::get<3>(t);
                  g_starmap_scene.starclouds.push_back(g);
              }
          },
          py::arg("discs"), py::arg("lines"), py::arg("points"), py::arg("brackets"),
          py::arg("starclouds"),
          "Replace the star map scene. Tuple shapes:\n"
          "  discs:      ((x,y,z), (r,g,b), radius_world, fill_alpha, border_alpha)\n"
          "  lines:      ((ax,ay,az), (bx,by,bz), (r,g,b))\n"
          "  points:     ((x,y,z), (r,g,b), size_px, selected)\n"
          "  brackets:   ((x,y,z), mark, (r,g,b), size_px)\n"
          "  starclouds: ((x,y,z), (r,g,b), size_px, opacity)\n"
          "Discs are nebula REGIONS -- a faint flat fill inside a crisp "
          "boundary, not soft clouds -- and are world-scaled. Star clouds are "
          "screen-scaled glyphs: drawn at their model `size` they became "
          "volumes that swallowed whole regions of the map.\n"
          "The five lists are drawn in THAT order with depth test off. Python "
          "owns every ordering decision (engine/ui/star_map.build_scene); the "
          "pass never sorts or reorders, which is what keeps star markers from "
          "being occluded by nebula scenery.\n"
          "`mark` (1 here, 2 course, 3 mission) and `selected` are carried for "
          "semantics only -- the pass derives NO colour or size from either. "
          "star_map.py owns those enums and the palette, so every colour and "
          "pixel size arrives as a value.");

    m.def("dust_set_enabled",
          [](bool enabled) {
              g_settings.dust_enabled = enabled;   // the draw applies it
          },
          py::arg("enabled"),
          "Toggle the space-dust pass at runtime. Default: on.");

    m.def("letterbox_set",
          [](float covered) { renderer::letterbox::set_covered(covered); },
          py::arg("covered"),
          "Set the cutscene letterbox TOTAL covered fraction (BC's "
          "fCoveredArea; 0.125 => 6.25% per bar). Clamped to [0, 1]. The bars "
          "draw over the 3D scene and under the whole CEF overlay.");

    m.def("rim_set_enabled",
          [](bool enabled) { dauntless_rim::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle the opaque-pass Fresnel rim term. Default: on.");
    m.def("normal_map_set_enabled",
          [](bool enabled) { dauntless_normal_map::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle tangent-space normal mapping on ship hulls. Default: on "
          "(inert on stock assets, which ship no _normal maps).");
    m.def("normal_map_set_strength",
          [](float strength) { dauntless_normal_map::set_strength(strength); },
          py::arg("strength"),
          "Scale the normal map's tangent-space xy. 0 = flat (identical to "
          "disabled), 1 = as authored. Default: 1.0.");
    m.def("normal_map_set_flip_green",
          [](bool flip) { dauntless_normal_map::set_flip_green(flip); },
          py::arg("flip"),
          "Flip the normal map's green channel. Default: ON -- texture row 0 "
          "(v == 0) is always the image's TOP row (stb_image normalises the "
          "TGA origin bit), so v runs downward in image space, and flipping "
          "green internally is what makes a standard OpenGL-convention "
          "(+Y up) authored map render correctly. Turn this off only for a "
          "map authored to the DirectX convention (-Y).");
    m.def("procedural_sky_set_enabled",
          [](bool enabled) { dauntless_procedural_sky::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle the procedural sky (Modern VFX). Default: on; off = stock BC.");
    m.def("procedural_sky_enabled",
          []() { return dauntless_procedural_sky::enabled(); },
          "Read the procedural-sky toggle (Modern VFX). Default: on.");
    m.def("procedural_sky_star_scale",
          []() { return dauntless_procedural_sky::star_scale(); },
          "Read the long-lens star scale (1 = unscaled; < 1 draws the sky per "
          "frame with smaller stars). Set by the cinematic director only.");
    m.def("filmic_set_enabled",
          [](bool enabled) { dauntless_filmic::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle the Filmic Filter (Modern VFX): grain + vignette + chromatic "
          "aberration on the exterior view. Default: on.");
    m.def("filmic_enabled",
          []() { return dauntless_filmic::enabled(); },
          "Read the Filmic Filter toggle (Modern VFX). Default: on.");
    m.def("motion_blur_set_enabled",
          [](bool enabled) { dauntless_motion_blur::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle camera Motion Blur (Modern VFX) on the exterior view. "
          "Default: on.");
    m.def("motion_blur_enabled",
          []() { return dauntless_motion_blur::enabled(); },
          "Read the Motion Blur toggle (Modern VFX). Default: on.");
    m.def("dof_set_enabled",
          [](bool enabled) { dauntless_dof::set_enabled(enabled); },
          "Toggle depth of field (Camera Realism High only). Default: off. "
          "Off means the pass never runs, whatever params say.");
    m.def("dof_enabled",
          []() { return dauntless_dof::enabled(); },
          "Whether depth of field is enabled.");
    m.def("dof_near_bleed",
          []() { return dauntless_dof::near_bleed(); },
          "Whether the DOF pass's near-field bleed is on (default on). Set "
          "by the cinematic director only.");
    m.def("dof_set_params",
          [](float focus_gu, float blend, float near_strength,
             float far_strength, float far_ceiling, float max_radius_frac,
             float near_sharp_gu, float near_full_gu) {
              renderer::DofParams p;
              p.focus_gu        = focus_gu;
              p.blend           = blend;
              p.near_strength   = near_strength;
              p.far_strength    = far_strength;
              p.far_ceiling     = far_ceiling;
              p.max_radius_frac = max_radius_frac;
              p.near_sharp_gu   = near_sharp_gu;
              p.near_full_gu    = near_full_gu;
              dauntless_dof::set_params(p);
          },
          // Named args, unlike the neighbours above: six consecutive floats
          // in a fixed order is exactly the signature a future edit can
          // transpose silently. With py::arg the contract is documented at
          // the binding and a mis-ordered keyword call fails loudly instead.
          py::arg("focus_gu"), py::arg("blend"), py::arg("near_strength"),
          py::arg("far_strength"), py::arg("far_ceiling"),
          py::arg("max_radius_frac"),
          py::arg("near_sharp_gu"), py::arg("near_full_gu"),
          "Push the whole DOF parameter set for this frame. blend <= 0 means "
          "no subject is focused and the pass is skipped entirely. Every "
          "value is authored in engine/cameras/dof.py -- there is no C++ "
          "default that means anything.");
    m.def("volumetric_nebulae_set_enabled",
          [](bool enabled) { dauntless_volumetric_nebulae::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle Volumetric Nebulae (Modern VFX). Default: on.");
    m.def("volumetric_nebulae_enabled",
          []() { return dauntless_volumetric_nebulae::enabled(); },
          "Read the Volumetric Nebulae toggle (Modern VFX). Default: on.");
    m.def("nebula_lightning_set_enabled",
          [](bool enabled) { dauntless_nebula_lightning::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle Nebula Lightning (Modern VFX). Default: on.");
    m.def("nebula_lightning_enabled",
          []() { return dauntless_nebula_lightning::enabled(); },
          "Read the Nebula Lightning toggle (Modern VFX). Default: on.");
    m.def("set_warp_streak_intensity",
          [](float i) { dauntless_warp_vfx::set_streak(i); },
          py::arg("intensity"),
          "Set the 0..1 star-streak intensity for the warp flythrough.");
    m.def("set_warp_flash_intensity",
          [](float i) { dauntless_warp_vfx::set_flash(i); },
          py::arg("intensity"),
          "Set the 0..1 warp-flash intensity for the warp flythrough.");
    m.def("set_warp_travel_dir",
          [](float x, float y, float z) { dauntless_warp_vfx::set_travel(glm::vec3(x, y, z)); },
          py::arg("x"), py::arg("y"), py::arg("z"),
          "Set the world-space travel direction for the warp flythrough.");
    m.def("set_dash_intensity",
          [](float i) { dauntless_dash_vfx::set_intensity(i); },
          py::arg("intensity"),
          "Set the 0..1 intensity for the player's in-system-warp dash "
          "(raises the dust pass's smear cap; separate from the warp "
          "flythrough's streak channel).");
    m.def("hdr_set_enabled",
          [](bool e) { dauntless_hdr::set_enabled(e); },
          py::arg("enabled"),
          "Toggle the HDR resolve (tonemap+bloom+grade). Default: on.");
    m.def("nonfinite_probe_set_enabled",
          [](bool enabled, const std::string& dump_dir, int max_dumps) {
              g_nfprobe_enabled   = enabled;
              g_nfprobe_dump_dir  = dump_dir;
              g_nfprobe_max_dumps = max_dumps;
              // The per-term cause probe in opaque.frag is only meaningful
              // while this is running, and it costs a pile of finiteness tests
              // per hull fragment, so it rides the same switch.
              dauntless_nan_debug::set_enabled(enabled);
              // The counters (main's mirror now, the draw's at its next
              // frame) and a pending dump.
              if (enabled) {
                  g_nfprobe_frames = 0;
                  g_nfprobe_hits   = 0;
                  g_nfprobe_dumps  = 0;
                  g_nfprobe_last_cells.clear();
                  ++g_settings.nfprobe_counter_reset_serial;
              }
              g_frame_requests.nonfinite_dump = true;
          },
          py::arg("enabled"), py::arg("dump_dir") = std::string(),
          py::arg("max_dumps") = 8,
          "Developer NaN/Inf detector on the HDR target, checked every frame "
          "BEFORE bloom. Off by default: it inspects every texel and does a "
          "synchronous readback. `dump_dir` must be ABSOLUTE (GLFW changes the "
          "process cwd on macOS); empty disables PNG dumps. Enabling resets the "
          "counters.");
    m.def("hdr_scene_color_format",
          []() -> std::string {
              if (!g_hdr_target)
                  throw std::runtime_error("hdr_scene_color_format: renderer not initialised");
              dauntless::host::wait_for_render();   // a render target (spec 6.6)
              return g_hdr_target->color_format() == renderer::HdrColorFormat::R11g11b10f
                         ? "r11g11b10f" : "rgba16f";
          },
          "Colour format frame() last picked for the main HDR scene target (and "
          "its MSAA twin): \"r11g11b10f\", or \"rgba16f\" while the nonfinite "
          "probe is on. For tests and the dev overlay.");
    m.def("nonfinite_probe_enabled",
          []() { return g_nfprobe_enabled; },
          "True when the non-finite probe is running.");
    m.def("nonfinite_probe_stats",
          []() {
              py::dict d;
              d["enabled"]        = g_nfprobe_enabled;
              d["frames_probed"]  = g_nfprobe_frames;
              d["frames_flagged"] = g_nfprobe_hits;
              d["dumps_written"]  = g_nfprobe_dumps;
              d["grid_w"]         = renderer::NonfiniteProbe::kGridW;
              d["grid_h"]         = renderer::NonfiniteProbe::kGridH;
              py::list cells;
              for (const auto& c : g_nfprobe_last_cells)
                  cells.append(py::make_tuple(c.first, c.second));
              d["last_cells"] = cells;   // bottom-left origin
              return d;
          },
          "Counters plus the grid cells flagged on the most recent hit "
          "(bottom-left origin, grid_w x grid_h).");
    m.def("hdr_lens_flare_set_enabled",
          [](bool enabled) { dauntless_hdr_lens_flare::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle the image-based Modern Lens Flares (Modern VFX). Default: on; "
          "off restores the classic per-sun billboard flares (stock BC).");
    m.def("hdr_lens_flare_enabled",
          []() { return dauntless_hdr_lens_flare::enabled(); },
          "Read the Modern Lens Flares toggle (Modern VFX). Default: on.");
    m.def("hdr_lens_flare_set_strength_scale",
          [](float s) { dauntless_hdr_lens_flare::set_strength_scale(s); },
          py::arg("scale"),
          "Scale the image-based lens flare's composite strength. Default 0.5 "
          "(Camera Realism Medium); High sets 1.0. Negative clamps to 0.");
    m.def("hdr_lens_flare_strength_scale",
          []() { return dauntless_hdr_lens_flare::strength_scale(); },
          "Read the image-based lens flare strength scale. Default 0.5.");
    m.def("shadows_set_enabled",
          [](bool enabled) { dauntless_shadows::set_enabled(enabled); },
          py::arg("enabled"),
          "Toggle sun shadow maps. Default: on.");

    // ── Frame profiler ────────────────────────────────────────────────────
    // Per-pass CPU + GPU timings, two timers (render-thread spec 6.9): "main"
    // (publish and its children; never GPU-timed) and "render" (the draw).
    // Off by default; enabling allocates GL timer queries lazily on the
    // render side's next frame. Enable, disable and reset act on both; the
    // GPU switches act on the render timer, the only one that can time it.
    // The render timer is reached only through render_timer_request /
    // render_timer_view (publish.h): applied by the render thread before its
    // next frame, read from its end-of-frame copy (see profiler_view).
    m.def("profiler_set_enabled",
          [](bool enabled) {
              renderer::frame_timer_main().set_enabled(enabled);
              dauntless::host::render_timer_request(
                  [enabled](renderer::FrameTimer& t) { t.set_enabled(enabled); });
          },
          py::arg("enabled"),
          "Enable/disable per-pass frame timing, both threads. Off by "
          "default. Toggling either way clears the accumulated averages.");
    m.def("profiler_enabled",
          []() { return renderer::frame_timer_main().enabled(); },
          "True when per-pass frame timing is recording.");
    m.def("profiler_set_gpu_enabled",
          [](bool enabled) {
              dauntless::host::render_timer_request(
                  [enabled](renderer::FrameTimer& t) { t.set_gpu_requested(enabled); });
          },
          py::arg("enabled"),
          "Opt in to GPU timer queries (the render thread's timer). Off by "
          "default: on Apple's GL they make the CPU wait for the GPU, adding "
          "about the GPU frame time, so a GPU-timed capture is not a "
          "frame-time measurement (docs/reference/engine/perf-register.md, "
          "M-6).");
    m.def("profiler_gpu_enabled",
          []() { return dauntless::host::render_timer_view().gpu_requested; },
          "True when GPU timing has been requested.");
    m.def("profiler_set_gpu_focus",
          [](std::vector<std::string> names) {
              dauntless::host::render_timer_request(
                  [names](renderer::FrameTimer& t) { t.set_gpu_focus(names); });
          },
          py::arg("names"),
          "Nested scopes to GPU-time under GL_TIME_ELAPSED, which otherwise "
          "times only the top-level passes (perf-register.md M-1). The "
          "enclosing top-level pass's query is split around each one, so its "
          "own total is unchanged. Empty = top-level only (the default).");
    m.def("profiler_reset",
          []() {
              renderer::frame_timer_main().reset();
              dauntless::host::render_timer_request(
                  [](renderer::FrameTimer& t) { t.reset(); });
          },
          "Drop all accumulated averages and the scope tables, both threads.");
    m.def("set_swap_interval",
          [](int interval) {
              if (!g_window) {
                  throw std::runtime_error(
                      "set_swap_interval: init must be called first");
              }
              // glfwSwapInterval acts on the current context, the render
              // side's: a request the next packet's draw applies before its
              // present (spec 6.8). Main records it for swap_interval().
              g_frame_requests.swap_interval = interval;
              g_swap_interval = interval;
          },
          py::arg("interval"),
          "Buffer-swap interval: 1 = vsync, 0 = uncapped. A visible window "
          "defaults to 1 and a hidden one to 0. Turn it off for a profiling "
          "capture -- a vsync-capped frame measures the monitor.");
    m.def("swap_interval",
          []() { return g_window ? g_swap_interval : -1; },
          "The interval currently set, or -1 when there is no window. The "
          "profiler reports this rather than assuming vsync.");
    m.def("profiler_scopes",
          [](const std::string& thread) {
              // One list of dicts per resolved frame, in pass order. Values are
              // EMA-smoothed milliseconds; `calls` is the raw count from the
              // last resolved frame, so a pass that ran twice (exterior +
              // viewscreen RTT) is visible as such rather than averaged away.
              py::list out;
              for (const auto& r : profiler_view(thread).results) {
                  py::dict d;
                  d["name"]   = r.name;
                  d["cpu_ms"] = r.cpu_ms;
                  d["gpu_ms"] = r.gpu_ms;
                  // False: no GPU query covered this scope (nested under
                  // GL_TIME_ELAPSED, or no timer). gpu_ms is then NOT MEASURED.
                  d["gpu_measured"] = r.gpu_measured;
                  d["calls"]  = r.calls;
                  d["depth"]  = r.depth;
                  out.append(std::move(d));
              }
              return out;
          },
          py::arg("thread") = "main",
          "Per-scope timings from the last resolved frame of one thread's "
          "timer: \"main\" (publish) or \"render\" (the draw).");
    m.def("profiler_last_frame_raw",
          [](const std::string& thread) {
              // RAW CPU ms of the frame just closed -- not smoothed, not
              // lagged. The spike log reads one long frame's own numbers.
              py::list scopes;
              const renderer::FrameTimerView t = profiler_view(thread);
              for (const auto& r : t.last_raw) {
                  py::dict d;
                  d["name"]   = r.name;
                  d["cpu_ms"] = r.cpu_ms;
                  d["calls"]  = r.calls;
                  d["depth"]  = r.depth;
                  scopes.append(std::move(d));
              }
              py::dict out;
              out["cpu_ms"] = t.last_raw_cpu_ms;
              out["scopes"] = scopes;
              return out;
          },
          py::arg("thread") = "main",
          "One thread's last frame, raw (un-smoothed) CPU times, no GPU: "
          "\"main\" or \"render\".");
    m.def("profiler_frame",
          [](const std::string& thread) {
              py::dict d;
              const renderer::FrameTimerView t = profiler_view(thread);
              d["cpu_ms"] = t.frame_cpu_ms;
              // Whole-frame GPU: first-timestamp-to-last under GL_TIMESTAMP
              // (scopes nest, so a sum would double-count); the sum of the
              // sequential top-level spans under GL_TIME_ELAPSED.
              d["gpu_ms"] = t.frame_gpu_ms;
              using GpuTimer = renderer::FrameTimer::GpuTimer;
              const GpuTimer timer = t.gpu_timer;
              d["gpu_timer"] = timer == GpuTimer::Timestamp ? "timestamp"
                             : timer == GpuTimer::Elapsed   ? "elapsed"
                                                            : "none";
              d["gpu_queries"] = t.gpu_queries_active;
              // False = CPU-only by choice (the default), not a dead driver.
              d["gpu_requested"] = t.gpu_requested;
              // Nested scopes timed by splitting their top-level pass's query.
              py::list focus;
              for (const auto& f : t.gpu_focus) focus.append(f);
              d["gpu_focus"] = focus;
              // What the driver declared (GL_QUERY_COUNTER_BITS), -1 until the
              // first enabled frame has read it.
              d["timestamp_bits"] = t.timestamp_bits;
              d["elapsed_bits"] = t.elapsed_bits;
              d["timestamp_queries"] = t.timestamp_queries;
              d["frames"] = t.frames_resolved;
              d["enabled"] = t.enabled;
              // Reported, not assumed: a hidden window already runs uncapped,
              // so a report that hard-coded "present is the vsync wait" was
              // telling every headless capture the opposite of the truth.
              d["swap_interval"] = g_window ? g_swap_interval : -1;
              if (thread == "render") {
                  // DAUNTLESS_RENDER_CHECKSUM=1 (packet_checksum.h): the
                  // packets the draw compared since init, and those whose
                  // records had changed since build_packet. 0 and 0 when off.
                  const auto c = dauntless::host::packet_checksum_counts();
                  d["checksum_checked"] = c.checked;
                  d["checksum_mismatch"] = c.mismatches;
                  d["checksum_mismatch_during_draw"] = c.mismatches_during_draw;
              }
              return d;
          },
          "Whole-frame CPU/GPU totals and the number of frames resolved.");
    m.def("smaa_set_enabled",
          [](bool enabled) { g_smaa_enabled = enabled; },
          py::arg("enabled"),
          "Enable/disable the post-process SMAA 1x pass (default on).");

    m.def("ambient_gradient_set",
          [](float v) {
              dauntless_ambient_gradient::set_strength(v);
              // Re-resolve immediately so the knob bites on the NEXT frame
              // rather than waiting for Python's next set_lighting push --
              // which, on a static scene, may not come at all.
              resolve_ambient_gradient();
          },
          py::arg("strength"),
          "Directional-ambient strength, clamped to [0, 1]. 0 is the stock "
          "flat ambient (byte-identical).");

    m.def("ambient_gradient_get",
          []() { return dauntless_ambient_gradient::strength(); },
          "Current directional-ambient strength.");

    m.def("ambient_gradient_set_enabled",
          [](bool on) {
              dauntless_ambient_gradient::set_enabled(on);
              resolve_ambient_gradient();
          },
          py::arg("enabled"),
          "Directional ambient on/off for the Cinematic Lighting master. On "
          "restores the engine's tuned strength; off is 0 (the stock path).");

    m.def("msaa_set_samples",
          [](int samples) { g_msaa_samples = samples; },
          py::arg("samples"),
          "Set MSAA sample count for the opaque space pass. 0 disables it "
          "(the stock path: no multisample buffer, no resolve blit). "
          "2/4/8 are clamped against GL_MAX_SAMPLES when applied.");

    m.def("msaa_max_samples",
          []() {
              // The value init() cached: no GL here (main may hold no
              // context). Returning 0 with no host makes the UI offer no
              // MSAA segments, the correct answer for "no context".
              return g_window ? g_gl_max_samples : 0;
          },
          "GL_MAX_SAMPLES for this context -- the ceiling the UI offers -- "
          "as init() read it. Returns 0 before init(), when there is no "
          "context to ask.");

    m.def("dust_set_density",
          [](int count) {
              if (g_dust_pass) g_dust_pass->set_density(count);
          },
          py::arg("count"),
          "TEST-ONLY (no engine caller since renderer.set_dust_density "
          "went; tests/host/test_dust_bindings.py): reseed the dust "
          "particle buffer with `count` particles (clamped to [0, 50000]) "
          "at the dust pass's next draw.");

    m.def("model_aabb",
          [](scenegraph::ModelHandle h)
              -> std::tuple<std::tuple<float, float, float>,
                            std::tuple<float, float, float>> {
              if (h == 0 || h > g_loaded_models.size()) {
                  return {{0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, 0.0f}};
              }
              const assets::Model* model = g_loaded_models[h - 1].handle.get();
              if (!model) return {{0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, 0.0f}};

              const renderer::Aabb box = renderer::compute_model_aabb(*model);
              return {{box.center.x, box.center.y, box.center.z},
                      {box.half_extents.x, box.half_extents.y, box.half_extents.z}};
          },
          py::arg("model"),
          "Returns ((center_x,y,z), (half_extents_x,y,z)) computed from the "
          "union of every CPU-side mesh vertex position in the model. (0,0,0) "
          "tuples on invalid handle or model with no retained CPU data.");

    // Model::source -- the hull-volume cache key ("<path>" or
    // "<path>#s=<scale %.6g>"). Empty for an invalid handle.
    m.def("model_source",
          [](scenegraph::ModelHandle h) -> std::string {
              if (h == 0 || h > g_loaded_models.size()) return {};
              const assets::Model* model = g_loaded_models[h - 1].handle.get();
              return model ? model->source.string() : std::string{};
          },
          py::arg("model"),
          "The loaded model's Model::source string (the .dhv/.dvox cache "
          "key): the bare path, or '<path>#s=<scale>' for a scaled glTF. "
          "Empty string for an invalid handle.");

    // The one formatter for a scaled source string (float32, %.6g). Python
    // must never format the scale itself -- the boot pre-bake's target has
    // to be byte-identical to the Model::source the runtime keys on.
    m.def("hull_source_string",
          [](const std::string& path, float scale) -> std::string {
              return assets::hull_source_string(path, scale);
          },
          py::arg("path"), py::arg("scale"),
          "assets::hull_source_string: '<path>' when scale == 1.0, else "
          "'<path>#s=<scale as float32 %.6g>'. Pure; no GL context needed.");

    m.def("model_bounds",
          [](scenegraph::ModelHandle h)
              -> std::vector<std::tuple<float, float, float, float>> {
              std::vector<std::tuple<float, float, float, float>> out;
              if (h == 0 || h > g_loaded_models.size()) return out;
              const assets::Model* model = g_loaded_models[h - 1].handle.get();
              if (!model) return out;

              for (const auto& s : renderer::compute_model_bounds(*model)) {
                  out.emplace_back(s.center.x, s.center.y, s.center.z, s.radius);
              }
              return out;
          },
          py::arg("model"),
          "Returns [(cx, cy, cz, radius), ...] — the model's authored per-shape "
          "bounding spheres, composed through the node hierarchy into model "
          "space. This is the set of pieces the hull is made of; a single "
          "model-wide bound cannot express a CONCAVE hull, which is why a ship "
          "sitting in a starbase's docking bay reads as inside the station. "
          "Empty list on an invalid handle, a model with no retained CPU data, "
          "or one whose shapes carry no authored radius.");

    m.def("shield_register",
          [](scenegraph::InstanceId id,
             int mode,
             float decay_seconds,
             std::tuple<float, float, float, float> default_color,
             std::tuple<float, float, float> aabb_center,
             std::tuple<float, float, float> aabb_half_extents) {
              if (!g_shield_pass) return;
              const glm::vec4 dc(std::get<0>(default_color),
                                  std::get<1>(default_color),
                                  std::get<2>(default_color),
                                  std::get<3>(default_color));
              const glm::vec3 ac(std::get<0>(aabb_center),
                                  std::get<1>(aabb_center),
                                  std::get<2>(aabb_center));
              const glm::vec3 ah(std::get<0>(aabb_half_extents),
                                  std::get<1>(aabb_half_extents),
                                  std::get<2>(aabb_half_extents));
              g_shield_registry.register_instance(
                  id, static_cast<renderer::ShieldMode>(mode),
                  decay_seconds, dc, ac, ah);
          },
          py::arg("instance_id"), py::arg("mode"),
          py::arg("decay_seconds"), py::arg("default_color"),
          py::arg("aabb_center"), py::arg("aabb_half_extents"),
          "Register a ship's shield state with the renderer. mode=0 ellipsoid, "
          "mode=1 skin. default_color is the ShieldGlowColor RGBA the renderer "
          "substitutes when shield_hit is called with rgba=(0,0,0,0).");

    m.def("shield_unregister",
          [](scenegraph::InstanceId id) {
              if (g_shield_pass) g_shield_registry.unregister_instance(id);
          },
          py::arg("instance_id"),
          "Remove a ship's shield state. No-op if unregistered.");

    m.def("shield_hit",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> point,
             std::tuple<float, float, float, float> rgba,
             float intensity,
             float radius) {
              const glm::vec3 p(std::get<0>(point),
                                 std::get<1>(point),
                                 std::get<2>(point));
              const glm::vec4 c(std::get<0>(rgba),
                                 std::get<1>(rgba),
                                 std::get<2>(rgba),
                                 std::get<3>(rgba));
              push_shield_hit(id, p, c, intensity, radius);
          },
          py::arg("instance_id"), py::arg("point"),
          py::arg("rgba") = std::make_tuple(0.0f, 0.0f, 0.0f, 0.0f),
          py::arg("intensity") = 1.0f,
          py::arg("radius") = 0.0f,
          "Push a shield-hit flash for the given ship at an INSTANCE-RELATIVE "
          "point (world point minus instance_translation). "
          "rgba=(0,0,0,0) substitutes the ship's default ShieldGlowColor. "
          "radius is the weapon's DamageRadiusFactor in GU, which sizes the "
          "procedural ripple; 0 clamps up to the renderer's reach floor.");

    m.def("ray_trace_mesh",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> origin,
             std::tuple<float, float, float> direction,
             float max_dist, bool rest_pose, bool drawn) -> py::object {
              // The body is trace_instance_for_python, shared with K2.
              const auto hit = trace_instance_for_python(
                  id,
                  glm::vec3(std::get<0>(origin), std::get<1>(origin),
                            std::get<2>(origin)),
                  glm::vec3(std::get<0>(direction), std::get<1>(direction),
                            std::get<2>(direction)),
                  max_dist, rest_pose, drawn);
              if (!hit) return py::none();
              return py::make_tuple(
                  py::make_tuple(hit->point.x, hit->point.y, hit->point.z),
                  py::make_tuple(hit->normal.x, hit->normal.y, hit->normal.z),
                  hit->t);
          },
          py::arg("instance_id"),
          py::arg("origin"),
          py::arg("direction"),
          py::arg("max_dist"),
          py::arg("rest_pose") = false,
          py::arg("drawn") = false,
          "Ray-cast a ray against an instance's loaded mesh, at its hit pose "
          "(the SIM pose when a sim source is set; drawn=True or no source: "
          "the drawn pose; pass the same flag to instance_translation) -- "
          "the instance's node overrides "
          "(articulation / severance) are applied, so a moved part is hit "
          "where it appears and a severed one cannot be hit at all "
          "(rest_pose=True: the rest geometry, overrides ignored). origin "
          "is INSTANCE-RELATIVE (world origin minus instance_translation); "
          "direction is a world direction, auto-normalised. Returns "
          "((point), (normal), t) on hit or None on miss; point is "
          "instance-relative too (add instance_translation back). t is the "
          "world-space distance from origin.");

    // Bridge editor pick (spec 2026-10-08-bridge-emitters §4): ray_trace_mesh
    // plus WHICH mesh and triangle were hit, with meshes to see through (the
    // "pick the surface behind" click). Same instance-relative convention.
    m.def("ray_trace_mesh_pick",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> origin,
             std::tuple<float, float, float> direction,
             float max_dist,
             std::vector<int> exclude_meshes) -> py::object {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return py::none();
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr) return py::none();
              const glm::vec3 o(std::get<0>(origin), std::get<1>(origin),
                                std::get<2>(origin));
              glm::vec3 d(std::get<0>(direction), std::get<1>(direction),
                          std::get<2>(direction));
              const float dlen = glm::length(d);
              if (dlen < 1e-9f) return py::none();
              d /= dlen;
              if (!std::isfinite(max_dist) || max_dist <= 0.0f) return py::none();
              auto hit = renderer::ray_trace_instance_linear(
                  *model, inst->world_linear, o, d, max_dist,
                  &inst->node_overrides, &exclude_meshes);
              if (!hit) return py::none();
              return py::make_tuple(
                  py::make_tuple(hit->point.x, hit->point.y, hit->point.z),
                  py::make_tuple(hit->normal.x, hit->normal.y, hit->normal.z),
                  hit->t, hit->mesh_index, hit->triangle);
          },
          py::arg("instance_id"), py::arg("origin"), py::arg("direction"),
          py::arg("max_dist"), py::arg("exclude_meshes") = std::vector<int>{},
          "ray_trace_mesh plus (mesh_index, triangle) of the hit; triangles of "
          "exclude_meshes are never hit. Instance-relative origin/point. None "
          "on a miss or a stale id (never raises: the editor polls it).");

    // One mesh's triangles for the bridge editor's light shapes (spec
    // 2026-10-08-bridge-emitters §16.2): (vertices -- three per triangle,
    // instance-relative --, the area-weighted normal sum, the total area).
    // None for a stale id or an unknown / empty mesh; never raises.
    m.def("bridge_mesh_geometry",
          [](scenegraph::InstanceId id, int mesh) -> py::object {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return py::none();
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr || mesh < 0 ||
                  mesh >= static_cast<int>(model->meshes.size()))
                  return py::none();
              const auto tris = renderer::mesh_triangles_linear(*model, inst->world_linear, mesh);
              if (tris.empty()) return py::none();
              py::list verts;
              glm::vec3 nsum(0.0f);
              float area = 0.0f;
              for (const auto& t : tris) {
                  for (const auto& p : t) verts.append(py::make_tuple(p.x, p.y, p.z));
                  const glm::vec3 c = glm::cross(t[1] - t[0], t[2] - t[0]) * 0.5f;
                  nsum += c;
                  area += glm::length(c);
              }
              return py::make_tuple(verts, py::make_tuple(nsum.x, nsum.y, nsum.z), area);
          },
          py::arg("instance_id"), py::arg("mesh"),
          "One mesh's rest-pose triangles: (vertices, normal_sum, area), "
          "instance-relative; None for a stale id or unknown mesh.");

    // Per-mesh shape identity of an instance's model (spec
    // 2026-10-08-bridge-emitters §4): NIF block, shape name, node chain
    // (root -> owning node), material index; plus the model's source path and
    // content hash (empty unless loaded as an interior).
    m.def("model_identity",
          [](scenegraph::InstanceId id) -> py::object {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return py::none();
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr) return py::none();
              std::vector<int> owner(model->meshes.size(), -1);
              for (std::size_t n = 0; n < model->nodes.size(); ++n)
                  for (int mi : model->nodes[n].meshes)
                      if (mi >= 0 && mi < static_cast<int>(owner.size()))
                          owner[mi] = static_cast<int>(n);
              py::list meshes;
              for (std::size_t i = 0; i < model->meshes.size(); ++i) {
                  const auto& mesh = model->meshes[i];
                  std::vector<std::string> chain;
                  for (int n = owner[i]; n >= 0 &&
                       n < static_cast<int>(model->nodes.size());
                       n = model->nodes[n].parent_index) {
                      chain.push_back(model->nodes[n].name);
                      if (chain.size() > model->nodes.size()) break;  // cycle guard
                  }
                  std::reverse(chain.begin(), chain.end());
                  // Names cross as BYTES: a NIF name is whatever the exporter
                  // wrote, and pybind's str conversion raises on non-UTF-8.
                  // host_io.model_identity decodes with errors="replace".
                  py::list chain_b;
                  for (const auto& c : chain) chain_b.append(py::bytes(c));
                  // The Base-stage texture as BUILT (property inheritance
                  // resolved), not nif_shapes' per-shape property walk.
                  py::list textures;
                  const int mi = mesh.material_index();
                  // safe_material_index is the SAME bounds check
                  // mesh_identity_maps uses below -- material_or_default
                  // requires a non-negative index to already be in range (it
                  // indexes with operator[], no bounds check of its own), so
                  // both lookups here must agree on what counts as safe.
                  const int safe_mi = dauntless::safe_material_index(*model, mi);
                  if (safe_mi >= 0 &&
                      !model->materials[safe_mi].base_texture_name.empty())
                      textures.append(py::bytes(model->materials[safe_mi].base_texture_name));
                  py::dict d;
                  d["mesh"] = static_cast<int>(i);
                  d["block"] = mesh.source_block();
                  d["name"] = py::bytes(mesh.shape_name());
                  d["added"] = mesh.added();
                  d["node_chain"] = std::move(chain_b);
                  d["textures"] = std::move(textures);
                  d["material"] = mi;
                  const dauntless::MeshMaps mm = dauntless::mesh_identity_maps(*model, mi);
                  py::dict maps;
                  maps["roughness"] = mm.roughness;
                  maps["metalness"] = mm.metalness;
                  maps["normal"]    = mm.normal;
                  maps["emissive"]  = mm.emissive;
                  d["maps"] = std::move(maps);
                  meshes.append(std::move(d));
              }
              py::dict out;
              out["source"] = model->source.string();
              out["content_hash"] = model->content_hash;
              out["meshes"] = std::move(meshes);
              return out;
          },
          py::arg("instance_id"),
          "{source, content_hash, meshes:[{mesh, block, name, added, node_chain, "
          "textures, material, maps}]} for an instance's model, or None for a "
          "stale id. added is True for a mesh built from a shape a mesh fix "
          "appended. name / node_chain / textures are BYTES (decode with "
          "errors='replace'; host_io.model_identity does). maps is "
          "{roughness, metalness, normal, emissive}: whether the mesh's material has "
          "that texture stage populated (spec 2026-10-09-bridge-pbr).");

    // Developer-only selection tint on the bridge (spec
    // 2026-10-08-bridge-emitters §4).
    m.def("set_bridge_highlight",
          [](py::object instance_id, int selected, int hover) {
              if (!dauntless::is_developer_mode()) return;
              scenegraph::Instance* inst = nullptr;
              if (!instance_id.is_none())
                  inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
              // None or a stale id -> handle 0, which clears.
              // State only: the draw applies it (BridgeSettings).
              dauntless::apply_bridge_highlight(
                  g_bridge_highlight, nullptr,
                  inst ? inst->model_handle : 0ull, selected, hover);
          },
          py::arg("instance_id"), py::arg("selected"), py::arg("hover"),
          "Developer-only bridge editor selection tint: mesh indices into the "
          "instance's model, -1 = none; None or a stale id clears. No-op "
          "without --developer.");

    // Read-only: lets the pytest host tests observe that set_bridge_highlight
    // is a no-op without --developer. Exposes no way to change anything.
    m.def("bridge_highlight",
          [] {
              return py::make_tuple(g_bridge_highlight.model != 0,
                                    g_bridge_highlight.selected,
                                    g_bridge_highlight.hover);
          },
          "(active, selected_mesh, hover_mesh) of the bridge editor tint "
          "(see set_bridge_highlight); (False, -1, -1) when none.");

    m.def("hull_damage_add",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> world_point,
             std::tuple<float, float, float> world_normal,
             float radius, float wear, std::uint32_t kind, bool rest_frame) {
              const float p[3] = {std::get<0>(world_point), std::get<1>(world_point),
                                  std::get<2>(world_point)};
              const float n[3] = {std::get<0>(world_normal), std::get<1>(world_normal),
                                  std::get<2>(world_normal)};
              dauntless::host::mesh_queries::hull_damage_add(id, p, n, radius, wear,
                                                             kind, rest_frame);
          },
          py::arg("instance_id"), py::arg("world_point"), py::arg("world_normal"),
          py::arg("radius"), py::arg("wear"), py::arg("kind"),
          py::arg("rest_frame") = false,
          "Add a record to the instance's HullDamageStore. Point is "
          "INSTANCE-RELATIVE; point/normal/radius are converted to the body "
          "frame exactly as damage_decal_add does. kind: 1=Surface, 3=Internal. "
          "On a posed (articulated) instance the hit is attributed by geometry "
          "to the part it lies on and stored on that node, in its REST frame, "
          "so the damage moves with the part. rest_frame=True: the point is "
          "already rest-frame (authored damage): attributed in rest space to "
          "the nearest rest triangle's node, never converted.");

    m.def("hull_damage_add_body",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> body_point,
             std::tuple<float, float, float> body_normal,
             float radius, float wear, std::uint32_t kind, bool rest_frame) {
              const float p[3] = {std::get<0>(body_point), std::get<1>(body_point),
                                  std::get<2>(body_point)};
              const float n[3] = {std::get<0>(body_normal), std::get<1>(body_normal),
                                  std::get<2>(body_normal)};
              dauntless::host::mesh_queries::hull_damage_add_body(id, p, n, radius, wear,
                                                                  kind, rest_frame);
          },
          py::arg("instance_id"), py::arg("body_point"), py::arg("body_normal"),
          py::arg("radius"), py::arg("wear"), py::arg("kind"),
          py::arg("rest_frame") = false,
          "hull_damage_add for a point/normal ALREADY in the (POSED) body frame "
          "(model units, e.g. from world_to_body). radius is still game units "
          "and is converted with the same scale as hull_damage_add. kind: "
          "1=Surface, 3=Internal. Attributed and stored like hull_damage_add; "
          "rest_frame=True as there.");

    m.def("_test_only_posed_owner",
          [](scenegraph::InstanceId id, int node) -> int {
              const auto* inst = g_world.get(id);
              if (inst == nullptr || node < 0) return -1;
              const assets::Model* m = resolve_model(inst->model_handle);
              if (m == nullptr) return -1;
              const std::vector<int> owners = renderer::posed_owners(*m, inst->node_overrides);
              return static_cast<std::size_t>(node) < owners.size()
                         ? owners[static_cast<std::size_t>(node)] : -1;
          },
          py::arg("instance_id"), py::arg("node"),
          "TEST ONLY: renderer::posed_owners for `node` under the instance's "
          "current overrides -- the frame a record on that node is drawn in "
          "(a mesh draws a record when their posed owners agree). -1: no "
          "override on its chain, or a bad id/node.");

    m.def("_test_only_breach_events",
          [](scenegraph::InstanceId id) {
              py::list out;
              auto* inst = g_world.get(id);
              if (inst == nullptr) return out;
              for (const auto& e : inst->breach_events.slots()) {
                  if (!e.active) continue;
                  py::dict d;
                  d["center"] = py::make_tuple(e.center_body.x, e.center_body.y,
                                               e.center_body.z);
                  d["normal"] = py::make_tuple(e.surface_normal.x, e.surface_normal.y,
                                               e.surface_normal.z);
                  d["radius"] = e.radius;
                  d["birth_time"] = e.birth_time;
                  d["center_rest"] = py::make_tuple(e.center_rest.x, e.center_rest.y,
                                                    e.center_rest.z);
                  d["node"] = e.node;
                  out.append(d);
              }
              return out;
          },
          py::arg("instance_id"),
          "Test hook: the instance's active BreachEvents (model units) as dicts "
          "center/normal (posed body frame), radius, birth_time, node and "
          "center_rest (the molten rim's frame: node's REST frame, -1 = body).");

    m.def("_test_only_hull_damage_records",
          [](scenegraph::InstanceId id) {
              py::list out;
              auto* inst = g_world.get(id);
              if (inst == nullptr) return out;
              for (const auto& r : inst->hull_damage.get().records()) {
                  if (!r.active) continue;
                  py::dict d;
                  d["centre"] = py::make_tuple(r.centre_body.x, r.centre_body.y,
                                               r.centre_body.z);
                  d["normal"] = py::make_tuple(r.normal_body.x, r.normal_body.y,
                                               r.normal_body.z);
                  d["reach"] = r.reach;
                  d["wear"] = r.wear;
                  d["kind"] = static_cast<int>(r.kind);
                  d["node"] = r.node;
                  out.append(d);
              }
              return out;
          },
          py::arg("instance_id"),
          "Test hook: the instance's active HullDamageStore records (each in "
          "its node's REST frame, model units) as dicts "
          "centre/normal/reach/wear/kind/node (-1 = the hull body).");

    m.def("_test_only_hull_damage_constants",
          []() {
              py::dict d;
              d["merge_factor"] = scenegraph::HullDamageStore::kMergeFactor;
              d["capacity"] = scenegraph::HullDamageStore::kCapacity;
              return d;
          },
          "Test hook: HullDamageStore::kMergeFactor / kCapacity, so the Python "
          "hull_wear twin can be pinned against the native values.");

    m.def("_test_only_damage_decals",
          [](scenegraph::InstanceId id) {
              py::list out;
              auto* inst = g_world.get(id);
              if (inst == nullptr) return out;
              for (const auto& dc : inst->decals.get().slots()) {
                  if (!dc.active) continue;
                  py::dict d;
                  d["point"] = py::make_tuple(dc.point_body.x, dc.point_body.y,
                                              dc.point_body.z);
                  d["radius"] = dc.radius;
                  d["weapon_class"] = static_cast<int>(dc.weapon_class);
                  out.append(d);
              }
              return out;
          },
          py::arg("instance_id"),
          "Test hook: the instance's active damage decals (body frame, model "
          "units) as dicts point/radius/weapon_class.");

    m.def("damage_decal_add",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> world_point,
             std::tuple<float, float, float> world_normal,
             float radius, float intensity,
             std::uint32_t weapon_class, float time,
             std::tuple<float, float, float> world_tangent, float dent) {
              const float p[3] = {std::get<0>(world_point), std::get<1>(world_point),
                                  std::get<2>(world_point)};
              const float n[3] = {std::get<0>(world_normal), std::get<1>(world_normal),
                                  std::get<2>(world_normal)};
              const float t[3] = {std::get<0>(world_tangent), std::get<1>(world_tangent),
                                  std::get<2>(world_tangent)};
              dauntless::host::mesh_queries::damage_decal_add(
                  id, p, n, radius, intensity, weapon_class, time, t, dent);
          },
          py::arg("instance_id"), py::arg("world_point"), py::arg("world_normal"),
          py::arg("radius"), py::arg("intensity"),
          py::arg("weapon_class"), py::arg("time"),
          py::arg("world_tangent") = std::make_tuple(0.0f, 0.0f, 0.0f),
          py::arg("dent") = 0.0f,
          "Record an object-space damage decal on a ship instance. The point is "
          "INSTANCE-RELATIVE (world point minus instance_translation); it and "
          "the world normal are transformed into the ship body frame. weapon_class: "
          "0=HeatGlow (phaser), 1=Scorch (torpedo/disruptor), 2=Scuff (collision; "
          "world_tangent = slip direction, zero = no preferred direction; "
          "dent 1 = impact crumple, 0 = grind scratches).");

    m.def("hull_split_parts",
          [](scenegraph::InstanceId id) -> py::object {
              py::list out;
              auto* inst = g_world.get(id);
              if (inst == nullptr) {
                  g_severance_jobs.forget(id);
                  return std::move(out);
              }
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr || model->source.empty()) return std::move(out);
              // nullptr until the background detection lands: try next check.
              std::shared_ptr<const voxel::StructureSegmentation> seg =
                  renderer::structure_segmentation_shared(model->source);
              if (seg == nullptr) return std::move(out);
              // The check itself runs on a worker (Ruling 10): the first call
              // queues it, later calls answer None until it lands, then apply it
              // here on the main thread -- or drop it and re-queue if the
              // damage or the severed mask moved meanwhile.
              const renderer::SplitPoll poll = g_severance_jobs.poll(
                  g_world, id, std::move(seg),
                  [](const scenegraph::Instance& i) {
                      return renderer::plating::build_damage_list(i.hull_damage.get(),
                                                                  dauntless_plating::g_params);
                  },
                  dauntless_plating::g_params[24],
                  /*skinned=*/!model->skeleton.bones.empty());
              if (poll.pending) return py::none();
              inst = g_world.get(id);   // the chunks may have grown the store
              if (inst == nullptr) return std::move(out);
              const float s = glm::length(glm::vec3(inst->world[0]));   // model->GU
              auto gu = [s](const glm::vec3& v) {
                  return py::make_tuple(v.x * s, v.y * s, v.z * s);
              };
              for (const renderer::SeveredSplit& sp : poll.split) {
                  py::dict d;
                  py::list parts;
                  for (int i = 0; i < 32; ++i)
                      if ((sp.piece.parts >> i) & 1u) parts.append(i);
                  d["parts"] = parts;
                  d["instance_id"] = sp.chunk;
                  d["voxels"] = sp.piece.voxels;
                  d["total_voxels"] = sp.total_voxels;
                  d["centroid"] = gu(sp.piece.centroid_body);
                  d["bounds_min"] = gu(sp.piece.min_body);
                  d["bounds_max"] = gu(sp.piece.max_body);
                  d["radius_gu"] =
                      0.5f * glm::length(sp.piece.max_body - sp.piece.min_body) * s;
                  out.append(std::move(d));
              }
              return std::move(out);
          },
          py::arg("instance_id"),
          "Break off every piece the plating wear has cut from the main body "
          "(renderer::find_severed_parts, run on a WORKER: "
          "renderer/part_severance_jobs.h): a piece's structure parts are "
          "hidden on the parent and a new instance draws only them. None = the "
          "check is running (or was just re-queued because the damage moved): "
          "call again to collect it. Rocks, articulated hulls and hulls whose "
          "parts are not detected yet never sever. Otherwise one dict per newly "
          "severed piece, body-frame GAME UNITS: parts (list of part indices), "
          "instance_id, voxels, total_voxels, centroid, bounds_min, bounds_max, "
          "radius_gu.");

    m.def("structure_part_at",
          [](scenegraph::InstanceId id, std::tuple<float, float, float> body_point_gu) {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return -1;
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr || model->source.empty()) return -1;
              const voxel::StructureSegmentation* seg =
                  renderer::structure_segmentation_for(model->source);
              if (seg == nullptr) return -1;
              const float s = glm::length(glm::vec3(inst->world[0]));
              const float inv_s = (s > 0.0f) ? 1.0f / s : 1.0f;
              const glm::vec3 pb(std::get<0>(body_point_gu) * inv_s,
                                 std::get<1>(body_point_gu) * inv_s,
                                 std::get<2>(body_point_gu) * inv_s);
              return renderer::structure_part_at(*seg, pb);
          },
          py::arg("instance_id"), py::arg("body_point_gu"),
          "The structure part (index) whose voxel holds a BODY-frame point in "
          "GAME UNITS, or -1: outside the hull's voxels, a stale id, or parts "
          "not detected yet. Read-only.");

    m.def("instance_severed_parts",
          [](scenegraph::InstanceId id) -> std::uint32_t {
              const auto* inst = g_world.get(id);
              return inst == nullptr ? 0u : inst->severed_parts;
          },
          py::arg("instance_id"),
          "The structure parts that have broken off this hull "
          "(Instance::severed_parts): bit i set = part i (structure_part_at's "
          "index) has left as a chunk. 0 for an intact hull or a stale id. "
          "Read-only.");

    m.def("breach_burst",
          [](scenegraph::InstanceId id, std::tuple<float, float, float> body_point_gu,
             float radius_gu) {
              const float p[3] = {std::get<0>(body_point_gu), std::get<1>(body_point_gu),
                                  std::get<2>(body_point_gu)};
              dauntless::host::mesh_queries::breach_burst(id, p, radius_gu);
          },
          py::arg("instance_id"), py::arg("body_point_gu"), py::arg("radius_gu"),
          "Transient breach VFX (debris, venting, rim) at a body-frame point, "
          "for a sub-floor severed component that becomes no chunk.");

    // Build a loaded model's ray-trace BVH now (renderer::prewarm_trace_accel)
    // instead of on its first trace, which otherwise pays for it in combat
    // (perf-register SIG-039/040: 7.7 ms on a station). From a MODEL handle:
    // the warp-tunnel preload warms hulls before any ship is realised.
    m.def("prewarm_trace_accel",
          [](scenegraph::ModelHandle model_handle) {
              const assets::Model* model = resolve_model(model_handle);
              if (model == nullptr) return;
              renderer::prewarm_trace_accel(*model);
          },
          pybind11::arg("model"),
          "Build this model's ray-trace BVH now, without creating an "
          "instance. No-op for an unknown handle.");

    m.def("_test_only_trace_accel_built",
          [](scenegraph::ModelHandle model_handle) {
              const assets::Model* model = resolve_model(model_handle);
              return model != nullptr && model->trace_accel != nullptr;
          },
          pybind11::arg("model"),
          "TEST ONLY: whether this model's ray-trace BVH has been built. "
          "False for an unknown handle.");

    // Start the background decode of this hull's fill volume (the left-the-ship
    // test's 3D texture) so the first cut does not hitch. Never blocks.
    m.def("prefetch_hull_fill",
          [](scenegraph::ModelHandle model_handle) {
              if (!g_fill_cache) return;
              const assets::Model* model = resolve_model(model_handle);
              if (model == nullptr || model->source.empty()) return;
              g_fill_cache->prefetch(model->source);
          },
          pybind11::arg("model"),
          "Queue this model's hull fill volume for background decode. No-op "
          "for an unknown handle or an empty source.");

    // Start this hull's structure-part detection (severance's regions) now,
    // not at its first damaged draw (layered damage phase 4 §2.2). Never blocks.
    m.def("prefetch_structure_parts",
          [](scenegraph::ModelHandle model_handle) {
              const assets::Model* model = resolve_model(model_handle);
              if (model == nullptr || model->source.empty()) return;
              renderer::prefetch_structure_parts(model->source);
          },
          pybind11::arg("model"),
          "Start this model's structure-part detection on a worker (read from "
          "the .sps disk cache when it holds it). No-op for an unknown handle, "
          "an empty source or a glTF rock.");

    m.def("structure_parts_set_cache_root",
          [](const std::string& root) {
              renderer::set_structure_parts_cache_root(std::filesystem::path(root));
          },
          pybind11::arg("root"),
          "Where structure-part segmentations are cached on disk "
          "(paths.structure_parts_cache_root()). Empty = no disk I/O.");

    m.def("compute_capsule_region",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> center,
             std::tuple<float, float, float> axis,
             float radius) -> int {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return -1;
              const assets::Model* model = resolve_model(inst->model_handle);
              if (model == nullptr) return -1;
              // hardpoint center/radius are in game units; convert to the
              // model frame the CPU verts live in (same s as damage_decal_add).
              const float s = glm::length(glm::vec3(inst->world[0]));
              const float inv = (s > 0.0f) ? 1.0f / s : 1.0f;
              const glm::vec3 c(std::get<0>(center) * inv,
                                std::get<1>(center) * inv,
                                std::get<2>(center) * inv);
              glm::vec3 a(std::get<0>(axis), std::get<1>(axis),
                          std::get<2>(axis));
              const float alen = glm::length(a);
              a = (alen > 0.0f) ? a / alen : glm::vec3(0.0f, 1.0f, 0.0f);
              const renderer::GlowRegion fit =
                  renderer::compute_capsule_region(*model, c, a, radius * inv);
              // find a free slot
              for (std::size_t i = 0; i < inst->glow_regions.size(); ++i) {
                  if (inst->glow_regions[i].active) continue;
                  auto& n = inst->glow_regions[i];
                  n.center = fit.center;
                  n.axis = fit.axis;
                  n.radius = fit.radius;
                  n.aft = fit.aft;
                  n.fore = fit.fore;
                  n.dim_target = 1.0f;
                  n.disable_time = -1.0f;
                  n.flicker = 0.0f;
                  n.active = true;
                  return static_cast<int>(i);
              }
              return -1;  // no free slot
          },
          py::arg("instance_id"), py::arg("center"), py::arg("axis"),
          py::arg("radius"),
          "Fit and store a warp-nacelle glow capsule on the instance. "
          "center/axis/radius are in game units / body frame. Returns the "
          "region index, or -1 on failure (stale id, no model, no slot).");

    m.def("clear_glow_regions",
          [](scenegraph::InstanceId id) {
              // Reset every slot to its default (inactive) state, so a
              // controller can re-register from scratch. Regions otherwise
              // register once, at spawn; the SPV's Save refresh
              // (host_loop.refresh_ship_glow) is the caller. Stale id: no-op.
              auto* inst = g_world.get(id);
              if (inst == nullptr) return;
              for (auto& n : inst->glow_regions) n = {};
          },
          py::arg("instance_id"),
          "Deactivate every glow region on the instance (stale id: no-op).");

    m.def("add_sphere_region",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> center, float radius) -> int {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return -1;
              // hardpoint center/radius are in game units; convert to model
              // frame (same s as compute_capsule_region / damage_decal_add).
              const float s = glm::length(glm::vec3(inst->world[0]));
              const float inv = (s > 0.0f) ? 1.0f / s : 1.0f;
              const glm::vec3 c(std::get<0>(center) * inv,
                                std::get<1>(center) * inv,
                                std::get<2>(center) * inv);
              const renderer::GlowRegion reg =
                  renderer::add_sphere_region(c, radius * inv);
              for (std::size_t i = 0; i < inst->glow_regions.size(); ++i) {
                  if (inst->glow_regions[i].active) continue;
                  auto& n = inst->glow_regions[i];
                  n.center = reg.center;
                  n.axis = reg.axis;
                  n.radius = reg.radius;
                  n.aft = reg.aft;
                  n.fore = reg.fore;
                  n.dim_target = 1.0f;
                  n.disable_time = -1.0f;
                  n.flicker = 0.0f;
                  n.active = true;
                  return static_cast<int>(i);
              }
              return -1;  // no free slot
          },
          py::arg("instance_id"), py::arg("center"), py::arg("radius"),
          "Store a sphere glow region at a hardpoint (game units / body frame). "
          "Returns the region index, or -1 on failure (stale id, no slot).");

    m.def("add_cylinder_region",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> center,
             std::tuple<float, float, float> axis,
             float radius, float length) -> int {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return -1;
              // center/radius/length are game units -> model frame; axis is a
              // direction (normalize, no scale).
              const float s = glm::length(glm::vec3(inst->world[0]));
              const float inv = (s > 0.0f) ? 1.0f / s : 1.0f;
              const glm::vec3 c(std::get<0>(center) * inv,
                                std::get<1>(center) * inv,
                                std::get<2>(center) * inv);
              glm::vec3 a(std::get<0>(axis), std::get<1>(axis), std::get<2>(axis));
              const float alen = glm::length(a);
              a = (alen > 1e-6f) ? (a / alen) : glm::vec3(0.0f, 1.0f, 0.0f);
              for (std::size_t i = 0; i < inst->glow_regions.size(); ++i) {
                  if (inst->glow_regions[i].active) continue;
                  auto& n = inst->glow_regions[i];
                  n.center = c;
                  n.axis = a;                 // cylinder axis (aft dir)
                  n.radius = radius * inv;
                  n.aft = 0.0f;               // from the centre...
                  n.fore = length * inv;      // ...forward along axis for length
                  n.dim_target = 1.0f;
                  n.disable_time = -1.0f;
                  n.flicker = 0.0f;
                  n.gain = 1.0f;
                  n.gain_axis = glm::vec3(0.0f);
                  n.active = true;
                  return static_cast<int>(i);
              }
              return -1;  // no free slot
          },
          py::arg("instance_id"), py::arg("center"), py::arg("axis"),
          py::arg("radius"), py::arg("length"),
          "Store a cylinder glow region: from center along axis (unit dir) for "
          "length, radius wide (all game units / body frame; aft=0, fore=length). "
          "Returns the region index, or -1 on failure.");

    m.def("add_box_region",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> center,
             std::tuple<float, float, float> half,
             std::tuple<float, float, float> forward,
             std::tuple<float, float, float> up) -> int {
              auto* inst = g_world.get(id);
              if (inst == nullptr) return -1;
              const float s = glm::length(glm::vec3(inst->world[0]));
              const float inv = (s > 0.0f) ? 1.0f / s : 1.0f;
              const glm::vec3 c(std::get<0>(center) * inv,
                                std::get<1>(center) * inv,
                                std::get<2>(center) * inv);
              const glm::vec3 he(std::get<0>(half) * inv,
                                 std::get<1>(half) * inv,
                                 std::get<2>(half) * inv);
              // Orientation is a pure direction basis (no scale). Identity
              // (forward=+Y, up=+Z) => shader R = I => byte-identical.
              const glm::vec3 fwd(std::get<0>(forward), std::get<1>(forward),
                                  std::get<2>(forward));
              const glm::vec3 upv(std::get<0>(up), std::get<1>(up),
                                  std::get<2>(up));
              for (std::size_t i = 0; i < inst->glow_regions.size(); ++i) {
                  if (inst->glow_regions[i].active) continue;
                  auto& n = inst->glow_regions[i];
                  n = scenegraph::Instance::GlowRegion{};   // reset to defaults
                  n.center = c;
                  n.shape = 1.0f;
                  n.half_extents = he;
                  n.forward = fwd;
                  n.up = upv;
                  n.dim_target = 1.0f;
                  n.disable_time = -1.0f;
                  n.active = true;
                  return static_cast<int>(i);
              }
              return -1;  // no free slot
          },
          py::arg("instance_id"), py::arg("center"), py::arg("half_extents"),
          py::arg("forward") = std::make_tuple(0.0f, 1.0f, 0.0f),
          py::arg("up") = std::make_tuple(0.0f, 0.0f, 1.0f),
          "Store a box glow region (game units / body frame), optionally tilted "
          "by a (forward, up) body-space basis (default identity = axis-aligned). "
          "Returns the region index, or -1 on failure (stale id, no slot).");

    m.def("set_glow_region_dim",
          [](scenegraph::InstanceId id, int region_index,
             float dim_target, float disable_time, float flicker) {
              apply_glow_dim(id, region_index, dim_target, disable_time,
                             flicker);
          },
          py::arg("instance_id"), py::arg("region_index"),
          py::arg("dim_target"), py::arg("disable_time"), py::arg("flicker"),
          "Update a glow region's live dim target [0,1], the game-time seconds "
          "of the last state-change edge (<0 = healthy), and the flicker flag "
          "(1 = disabled/continuous flicker, 0 = solid settle to dim_target).");

    m.def("set_glow_region_gain",
          [](scenegraph::InstanceId id, int region_index, float gain,
             std::tuple<float, float, float> gate_axis) {
              apply_glow_gain(id, region_index, gain, gate_axis);
          },
          py::arg("instance_id"), py::arg("region_index"), py::arg("gain"),
          py::arg("gate_axis") = std::make_tuple(0.0f, 0.0f, 0.0f),
          "Update a glow region's brightness gain (1.0 = untouched, >1 brightens "
          "the glow inside the region for impulse engine power/speed; feeds HDR). "
          "gate_axis (model-space dir, 0 = none) restricts the gain to faces "
          "whose normal points along it (aft impulse faces only).");

    m.def("set_glow_region_impulse",
          [](scenegraph::InstanceId id, int region_index, float start_frac,
             float target_frac, float t0, bool powered,
             std::tuple<float, float, float> gate_axis) {
              apply_glow_impulse(id, region_index, start_frac, target_frac,
                                 t0, powered, gate_axis);
          },
          py::arg("instance_id"), py::arg("region_index"), py::arg("start_frac"),
          py::arg("target_frac"), py::arg("t0"), py::arg("powered"),
          py::arg("gate_axis") = std::make_tuple(0.0f, 0.0f, 0.0f),
          "Drive a glow region's gain from the impulse throttle: the renderer "
          "eases start_frac (at game time t0) toward target_frac and adds the "
          "slow pulse at upload, from the glow flicker's game clock "
          "(renderer/glow_impulse.h). powered=False pins the gain to 1. "
          "gate_axis as set_glow_region_gain. Push on change only.");

    m.def("glow_impulse_gain_eval",
          [](float start_frac, float target_frac, float t0, float now, bool powered) {
              return renderer::glow_impulse::gain(start_frac, target_frac, t0, now,
                                                  powered);
          },
          py::arg("start_frac"), py::arg("target_frac"), py::arg("t0"),
          py::arg("now"), py::arg("powered"),
          "Test twin: the gain the renderer uploads for an impulse glow region "
          "(tests/unit/test_glow_impulse_twin.py).");

    m.def("world_to_body",
          [](scenegraph::InstanceId id,
             std::tuple<float, float, float> world_point,
             std::tuple<float, float, float> world_normal, bool drawn)
              -> py::object {
              const float p[3] = {std::get<0>(world_point), std::get<1>(world_point),
                                  std::get<2>(world_point)};
              const float n[3] = {std::get<0>(world_normal), std::get<1>(world_normal),
                                  std::get<2>(world_normal)};
              const auto out = dauntless::host::mesh_queries::world_to_body(id, p, n, drawn);
              if (!out) return py::none();  // stale id
              const auto& [pb, nb] = *out;
              return py::make_tuple(py::make_tuple(pb[0], pb[1], pb[2]),
                                    py::make_tuple(nb[0], nb[1], nb[2]));
          },
          py::arg("instance_id"), py::arg("world_point"), py::arg("world_normal"),
          py::arg("drawn") = false,
          "Convert an INSTANCE-RELATIVE hit point (world point minus "
          "instance_translation, same drawn flag) + world normal into the "
          "ship instance's body frame (model units), inverting the hit pose "
          "(sim unless drawn=True). Returns ((bx,by,bz),(nx,ny,nz)) or None "
          "if the instance id is stale.");

    m.def("damage_decals_tick",
          [](float time) {
              g_decal_game_time = time;
              g_world.for_each_alive([&](scenegraph::Instance& inst) {
                  scenegraph::tick_decals(inst.decals, time);
                  inst.breach_events.tick(time);
              });
          },
          py::arg("time"),
          "Age every instance's decal ring; reclaim cold heat-glow decals. "
          "Also ticks the breach-event ring for each instance, expiring events "
          "whose age exceeds kEventLife.");

    auto keys = m.def_submodule("keys", "GLFW key-code constants for input bindings.");
    keys.attr("KEY_W") = GLFW_KEY_W;
    keys.attr("KEY_S") = GLFW_KEY_S;
    keys.attr("KEY_A") = GLFW_KEY_A;
    keys.attr("KEY_D") = GLFW_KEY_D;
    keys.attr("KEY_Q") = GLFW_KEY_Q;
    keys.attr("KEY_E") = GLFW_KEY_E;
    keys.attr("KEY_R") = GLFW_KEY_R;
    keys.attr("KEY_F") = GLFW_KEY_F;  // primary fire (phasers)
    keys.attr("KEY_G") = GLFW_KEY_G;  // tertiary fire (disruptors/pulse)
    keys.attr("KEY_X") = GLFW_KEY_X;  // secondary fire (torpedoes)
    keys.attr("KEY_T")         = GLFW_KEY_T;          // tractor toggle (with Alt)
    keys.attr("KEY_LEFT_ALT")  = GLFW_KEY_LEFT_ALT;   // Alt modifier
    keys.attr("KEY_RIGHT_ALT") = GLFW_KEY_RIGHT_ALT;
    keys.attr("KEY_I") = GLFW_KEY_I;
    keys.attr("KEY_K") = GLFW_KEY_K;  // dev: cycle BoP wing deflection
    keys.attr("KEY_0") = GLFW_KEY_0;
    keys.attr("KEY_1") = GLFW_KEY_1;
    keys.attr("KEY_2") = GLFW_KEY_2;
    keys.attr("KEY_3") = GLFW_KEY_3;
    keys.attr("KEY_4") = GLFW_KEY_4;
    keys.attr("KEY_5") = GLFW_KEY_5;
    keys.attr("KEY_6") = GLFW_KEY_6;
    keys.attr("KEY_7") = GLFW_KEY_7;
    keys.attr("KEY_8") = GLFW_KEY_8;
    keys.attr("KEY_9") = GLFW_KEY_9;
    keys.attr("KEY_C")     = GLFW_KEY_C;
    keys.attr("KEY_V")     = GLFW_KEY_V;
    keys.attr("KEY_Z")     = GLFW_KEY_Z;
    keys.attr("KEY_EQUAL") = GLFW_KEY_EQUAL;
    keys.attr("KEY_MINUS") = GLFW_KEY_MINUS;
    keys.attr("KEY_UP")    = GLFW_KEY_UP;
    keys.attr("KEY_DOWN")  = GLFW_KEY_DOWN;
    keys.attr("KEY_LEFT")  = GLFW_KEY_LEFT;
    keys.attr("KEY_RIGHT") = GLFW_KEY_RIGHT;
    keys.attr("KEY_F1")    = GLFW_KEY_F1;
    keys.attr("KEY_F2")    = GLFW_KEY_F2;
    keys.attr("KEY_F3")    = GLFW_KEY_F3;
    keys.attr("KEY_F4")    = GLFW_KEY_F4;
    keys.attr("KEY_F5")    = GLFW_KEY_F5;
    keys.attr("KEY_F6")    = GLFW_KEY_F6;
    keys.attr("KEY_F7")    = GLFW_KEY_F7;
    keys.attr("KEY_F8")    = GLFW_KEY_F8;
    keys.attr("KEY_F9")    = GLFW_KEY_F9;
    keys.attr("KEY_F10")   = GLFW_KEY_F10;
    keys.attr("KEY_F11")   = GLFW_KEY_F11;
    keys.attr("KEY_F12")          = GLFW_KEY_F12;
    keys.attr("KEY_LEFT_BRACKET")  = GLFW_KEY_LEFT_BRACKET;
    keys.attr("KEY_RIGHT_BRACKET") = GLFW_KEY_RIGHT_BRACKET;
    keys.attr("KEY_GRAVE_ACCENT")  = GLFW_KEY_GRAVE_ACCENT;
    // Punctuation used by the dev tuning keybindings. A dev binding on an
    // UNEXPORTED constant raises AttributeError on the first developer-mode
    // tick, and the enclosing try in host_loop has no except clause -- so it
    // kills the process before any live look. That is exactly how a dead key
    // shipped once already; tests/unit/test_host_key_manifest.py and
    // test_dev_key_collisions.py now guard it from both directions.
    // All four are unbound in engine/input_map.py's ACTIONS table.
    keys.attr("KEY_COMMA")      = GLFW_KEY_COMMA;
    keys.attr("KEY_PERIOD")     = GLFW_KEY_PERIOD;
    keys.attr("KEY_SEMICOLON")  = GLFW_KEY_SEMICOLON;
    keys.attr("KEY_APOSTROPHE") = GLFW_KEY_APOSTROPHE;
    // Dev system-nebula look-dial tuning (engine/dev_nebula_dials.py). Free
    // in input_map.ACTIONS, the dev-keybinding registry, the directly-read
    // set, the SDK-routed F6/F9, AND every App.WC_* key BC's own
    // DefaultKeyboardBinding.py binds -- see test_dev_key_collisions.py's
    // "namespace 5" check. (An earlier cut used J/N/M/U/B/P here, which
    // collided with BC's own WC_J/N/M/U/B bindings; removed.)
    keys.attr("KEY_L") = GLFW_KEY_L;
    keys.attr("KEY_O") = GLFW_KEY_O;
    keys.attr("KEY_SLASH") = GLFW_KEY_SLASH;
    keys.attr("KEY_PAUSE") = GLFW_KEY_PAUSE;
    keys.attr("KEY_KP_0")        = GLFW_KEY_KP_0;
    keys.attr("KEY_KP_DECIMAL")  = GLFW_KEY_KP_DECIMAL;
    keys.attr("KEY_KP_MULTIPLY") = GLFW_KEY_KP_MULTIPLY;
    keys.attr("KEY_KP_DIVIDE")   = GLFW_KEY_KP_DIVIDE;
    keys.attr("KEY_LEFT_SUPER")   = GLFW_KEY_LEFT_SUPER;
    keys.attr("KEY_LEFT_CONTROL") = GLFW_KEY_LEFT_CONTROL;
    keys.attr("KEY_SPACE") = GLFW_KEY_SPACE;
    keys.attr("KEY_ESCAPE") = GLFW_KEY_ESCAPE;
    keys.attr("KEY_LEFT_SHIFT")  = GLFW_KEY_LEFT_SHIFT;
    keys.attr("KEY_RIGHT_SHIFT") = GLFW_KEY_RIGHT_SHIFT;
    keys.attr("MOUSE_BUTTON_LEFT")   = GLFW_MOUSE_BUTTON_LEFT;
    keys.attr("MOUSE_BUTTON_RIGHT")  = GLFW_MOUSE_BUTTON_RIGHT;
    keys.attr("MOUSE_BUTTON_MIDDLE") = GLFW_MOUSE_BUTTON_MIDDLE;

    m.def("key_state",
          [](int key) {
              if (!g_window) {
                  throw std::runtime_error("key_state: init must be called first");
              }
              return g_window->key_state(key);
          },
          py::arg("key"),
          "Returns true while the key is held.");

    m.def("set_fullscreen",
          [](bool on) {
              if (!g_window) {
                  throw std::runtime_error("set_fullscreen: init must be called first");
              }
              g_window->set_fullscreen(on);
              // glfwSetWindowMonitor may drop the swap interval with the
              // surface change; re-applying it needs the context, the render
              // side's: a request the next packet's draw applies (spec 6.8).
              if (g_swap_interval >= 0) g_frame_requests.swap_interval = g_swap_interval;
          },
          py::arg("on"),
          "Put the window full-screen on the monitor it currently occupies, "
          "or restore its previous position and size. Full screen uses that "
          "monitor's CURRENT video mode, so no resolution change. Idempotent.");

    m.def("fullscreen",
          []() {
              return g_window ? g_window->is_fullscreen() : false;
          },
          "True while the window is full-screen. False before init, so a "
          "caller polling this during boot reads 'windowed' rather than "
          "raising.");

    m.def("set_key_capture",
          [](bool on) {
              if (!g_window) {
                  throw std::runtime_error("set_key_capture: init must be called first");
              }
              g_window->set_key_capture(on);
          },
          py::arg("on"),
          "Hand the keyboard to a focused CEF text field (True) or give it back "
          "(False). While captured every key_state/key_pressed reads False.");

    m.def("key_capture_active",
          []() { return g_window ? g_window->key_capture_active() : false; },
          "True while a CEF text field holds the keyboard. Native resets it on "
          "page load and on renderer crash.");

    m.def("consume_scroll_y",
          []() {
              if (!g_window) {
                  throw std::runtime_error("consume_scroll_y: init must be called first");
              }
              return g_window->consume_scroll_y();
          },
          "Return the accumulated mouse-wheel Y delta since the last call "
          "and reset the accumulator. Positive = scroll up.");

    m.def("drain_text_events",
          []() {
              if (!g_window) {
                  throw std::runtime_error("drain_text_events: init must be called first");
              }
              py::list out;
              for (const auto& e : g_window->drain_text_events()) {
                  out.append(py::make_tuple(e.kind, e.code, e.scancode, e.action, e.mods));
              }
              return out;
          },
          "Typed characters and key events since the last call, oldest first, "
          "as (kind, code, scancode, action, mods); kind 0 = char (code = "
          "codepoint), 1 = key (code = GLFW key, every key not just editing "
          "keys), 2 = edit command.");

    m.def("request_relaunch",
          [](std::vector<std::string> extra_args) {
              dauntless::platform::set_relaunch_request(std::move(extra_args));
          },
          py::arg("extra_args"),
          "Ask host_main to re-execute the game after a clean shutdown, with the "
          "original arguments plus `extra_args` (Quit and Manage Mods). Last call "
          "wins. Only the dauntless binary honours it; the pytest .so just stores it.");

    m.def("consume_mouse_delta",
          []() {
              if (!g_window) {
                  throw std::runtime_error("consume_mouse_delta: init must be called first");
              }
              double dx = 0.0, dy = 0.0;
              g_window->consume_mouse_delta(&dx, &dy);
              return std::make_tuple(dx, dy);
          },
          "Return (dx, dy) accumulated cursor motion in pixels since the last call. "
          "Reset on each call. GLFW raw mode while cursor is locked.");

    m.def("cursor_pos",
          []() {
              if (!g_window) {
                  throw std::runtime_error("cursor_pos: init must be called first");
              }
              double x = 0.0, y = 0.0;
              g_window->cursor_pos(&x, &y);
              return std::make_tuple(x, y);
          },
          "Return (x, y) cursor position in screen pixels.  Updated by "
          "GLFW cursor callbacks; returns the most recent value.  Origin "
          "is top-left of the window.");

    m.def("set_cursor_locked",
          [](bool locked) {
              if (!g_window) {
                  throw std::runtime_error("set_cursor_locked: init must be called first");
              }
              g_window->set_cursor_locked(locked);
          },
          py::arg("locked"),
          "Lock the cursor (hidden + raw deltas) or release it.");

    m.def("set_cursor_shape",
          [](const std::string& shape) {
              if (!g_window) {
                  throw std::runtime_error("set_cursor_shape: init must be called first");
              }
              if (shape == "crosshair") {
                  g_window->set_cursor_shape(1);
              } else if (shape == "arrow") {
                  g_window->set_cursor_shape(0);
              } else {
                  throw std::invalid_argument("set_cursor_shape: unknown shape '" + shape + "'");
              }
          },
          py::arg("shape"),
          "OS pointer shape while unlocked: \"arrow\" or \"crosshair\" "
          "(Manual Aim). Soft-guarded on the Python side (host_io) so a "
          "stale module degrades to the arrow.");

    m.def("key_pressed",
          [](int key) {
              if (!g_window) {
                  throw std::runtime_error("key_pressed: init must be called first");
              }
              const bool now = g_window->key_state(key);
              auto it = g_prev_key_state.find(key);
              const bool prev = (it != g_prev_key_state.end()) && it->second;
              if (it == g_prev_key_state.end()) {
                  // First query: register the key for tracking. Initial prev
                  // is the current state, so a key already held when the
                  // caller starts polling does NOT count as a rising edge.
                  g_prev_key_state[key] = now;
              }
              return now && !prev;
          },
          py::arg("key"),
          "Returns true on the first frame the key is pressed (rising edge).");

    // Edge detection is split across mouse_button_pressed (read-only) and
    // mouse_button_released (which also writes the new prev). The host
    // loop's _poll_mouse_buttons calls pressed first, then released — so
    // both observe the same prev within a frame and prev advances exactly
    // once per frame.  Prior to this split prev was only ever initialised,
    // never updated, so mouse_button_pressed returned true every frame the
    // button stayed down — the cause of the "staccato fire" symptom.
    m.def("mouse_button_pressed",
          [](int button) {
              if (!g_window) {
                  throw std::runtime_error("mouse_button_pressed: init must be called first");
              }
              const bool now = g_window->mouse_button_state(button);
              auto it = g_prev_mouse_state.find(button);
              const bool prev = (it != g_prev_mouse_state.end()) && it->second;
              return now && !prev;
          },
          py::arg("button"),
          "Returns true on the first frame the mouse button is pressed (rising edge).");

    m.def("mouse_button_released",
          [](int button) {
              if (!g_window) {
                  throw std::runtime_error("mouse_button_released: init must be called first");
              }
              const bool now = g_window->mouse_button_state(button);
              auto it = g_prev_mouse_state.find(button);
              const bool prev = (it != g_prev_mouse_state.end()) && it->second;
              g_prev_mouse_state[button] = now;
              return prev && !now;
          },
          py::arg("button"),
          "Returns true on the first frame the mouse button is released (falling edge).");

    // Raw held-state read. Unlike mouse_button_pressed/released this does
    // NOT touch g_prev_mouse_state, so callers can poll the current
    // up/down state without stealing the edge that the pause-menu CEF
    // forwarding (mouse_button_released) relies on. Used by panels that
    // do their own drag-edge tracking (e.g. the Ship Property Viewer's
    // orbit drag) while CEF still receives clicks for its own widgets.
    m.def("mouse_button_state",
          [](int button) {
              if (!g_window) {
                  throw std::runtime_error("mouse_button_state: init must be called first");
              }
              return g_window->mouse_button_state(button);
          },
          py::arg("button"),
          "Return the raw current up/down state of a mouse button without "
          "consuming any edge state.");

    // Test/debug helper: read one RGBA8 pixel from the most recently
    // presented frame. Reads GL_FRONT (the buffer that swap_buffers
    // promoted from BACK) so a single frame() + read_pixel sequence
    // returns what was just drawn. Lets headless tests programmatically
    // assert "the last frame produced non-zero pixels" instead of needing
    // visual confirmation.
    m.def("read_pixel",
          [](int x, int y) {
              if (!g_window) {
                  throw std::runtime_error("read_pixel: init must be called first");
              }
              // The front buffer of the last packet drawn: every published
              // packet retired first (spec 6.6), then the GL readback on the
              // render thread, main blocked for it. The flush keeps the GIL:
              // the render side never takes it, so the wait cannot deadlock.
              dauntless::host::wait_for_render();
              py::gil_scoped_release release;
              return renderer::render_call([x, y] {
                  std::uint8_t rgba[4] = {0, 0, 0, 0};
                  glReadBuffer(GL_FRONT);
                  glReadPixels(x, y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
                  glReadBuffer(GL_BACK);  // restore default
                  return std::make_tuple(rgba[0], rgba[1], rgba[2], rgba[3]);
              });
          },
          py::arg("x"), py::arg("y"));

    // Test/debug helper: return the current framebuffer size.
    m.def("request_frame_png",
          [](const std::string& path) { g_frame_requests.png_path = path; },
          py::arg("path"),
          "Write the next finished frame (default framebuffer, overlay "
          "included) to `path` as a PNG, once: a request the next packet "
          "carries, written by its draw. Call wait_for_render() after that "
          "frame() before reading the file. Developer diagnostics: the "
          "unattended runs' before/after screenshots (dev_scripted_run).");
    m.def("wait_for_render",
          []() {
              // Blocks until the render side has drawn and retired every
              // published packet (no-op inline).
              py::gil_scoped_release release;
              dauntless::host::wait_for_render();
          },
          "Return once every published frame has been drawn and retired and "
          "the GPU queue is empty (render-thread spec 6.6). Call it before "
          "reading what a frame wrote: a request_frame_png file, a probe "
          "dump. A no-op while the draw runs inline.");
    m.def("framebuffer_size",
          []() {
              if (!g_window) {
                  throw std::runtime_error("framebuffer_size: init must be called first");
              }
              int fw = 0, fh = 0;
              g_window->framebuffer_size(&fw, &fh);
              return std::make_tuple(fw, fh);
          });

    // Logical window size in screen coordinates. framebuffer_size /
    // window_size gives the device-pixel ratio, used by CEF init to
    // render at native resolution on Retina.
    m.def("window_size",
          []() {
              if (!g_window) {
                  throw std::runtime_error("window_size: init must be called first");
              }
              int ww = 0, wh = 0;
              g_window->window_size(&ww, &wh);
              return std::make_tuple(ww, wh);
          });

    // The desktop's UI scale for the window's monitor, (x, y):
    // glfwGetWindowContentScale. Where GLFW reports the window in physical
    // pixels (Windows, Linux X11) framebuffer / window is 1 at every desktop
    // scale, so this is the only place the scale shows; engine/ui/ui_scale.py
    // decides how the CEF UI uses it (#46, #51, #38). GLFW requires the main
    // thread for window calls, so off it this raises and touches nothing.
    m.def("window_content_scale",
          []() {
              // The thread check first (the off-main refusal's one shape).
              dauntless::host::store_offmain::require_main("window_content_scale");
              if (!g_window) {
                  throw std::runtime_error("window_content_scale: init must be called first");
              }
              float sx = 1.0f, sy = 1.0f;
              g_window->content_scale(&sx, &sy);
              return std::make_tuple(sx, sy);
          });

#ifdef DAUNTLESS_ENABLE_CEF
    // A focused CEF text field holds the keyboard (Window::set_key_capture).
    // If its page reloads or its renderer dies, take the keyboard back
    // natively -- Python learns of it via key_capture_active().
    dauntless::ui_cef::set_capture_reset_handler([]() {
        if (g_window) g_window->set_key_capture(false);
    });

    m.def("cef_initialize",
          [](int view_width, int view_height, const std::string& html_path,
             float device_scale_factor) {
              return dauntless::ui_cef::initialize(view_width, view_height, html_path,
                                                   device_scale_factor);
          },
          py::arg("view_width"), py::arg("view_height"), py::arg("html_path"),
          py::arg("device_scale_factor") = 1.0f,
          "Initialise CEF and create the OSR overlay browser (no GL: the "
          "composite pass is made by the first composite). "
          "device_scale_factor (default 1.0) tells CEF to render at "
          "view_width*dsf × view_height*dsf so the composite pass can "
          "blit 1:1 to a high-DPI framebuffer instead of bilinear-"
          "upscaling a low-resolution bitmap. Returns true on success.");

    m.def("cef_resize",
          [](int view_width, int view_height, float device_scale_factor) {
              dauntless::ui_cef::resize(view_width, view_height,
                                        device_scale_factor);
          },
          py::arg("view_width"), py::arg("view_height"),
          py::arg("device_scale_factor") = 1.0f,
          "Re-size the OSR overlay browser to track the host window. "
          "view_width/height are logical (window-point) pixels; "
          "device_scale_factor is framebuffer/window. Forces CEF to "
          "re-layout the HTML/CSS at the new size (no stretch). Cheap when "
          "called with unchanged values; the host still guards on change.");

    m.def("cef_pump",
          []() { dauntless::ui_cef::pump(); },
          "Run one iteration of CEF's message loop. Call once per frame.");

    m.def("cef_composite",
          []() {
              // GL: on the render thread, main blocked for it. No engine
              // caller (frame() composites itself); kept for the facade.
              // Takes the newest paint like a publish; the render side
              // uploads, draws and releases it.
              const renderer::CefFrameRef frame = dauntless::ui_cef::take_frame();
              py::gil_scoped_release release;
              renderer::render_call([frame] { dauntless::ui_cef::composite(frame); });
          },
          "Blit the latest CEF bitmap over the current framebuffer.");

    m.def("cef_shutdown",
          []() {
              // No packet may still hold a paint buffer (spec 6.10). A
              // render-thread failure was raised at the frame() that met it;
              // here it is logged, so CEF still shuts down (host_loop's
              // teardown calls this, then shutdown, with no try).
              dauntless::host::drain_render_for_lifetime("cef_shutdown");
              dauntless::ui_cef::shutdown();
          },
          "Tear down CEF. Call before the GL context is destroyed: the "
          "composite pass's GL objects are freed by the GPU queue's next "
          "drain (the host's shutdown drains it).");

    m.def("cef_toggle_devtools",
          []() { dauntless::ui_cef::toggle_devtools(); },
          "Open or close the DevTools window for the overlay browser.");

    m.def("cef_devtools_open",
          []() { return dauntless::ui_cef::devtools_open(); },
          "True while the overlay browser's DevTools window is open. The host "
          "loop freezes the simulation on this.");

    m.def("cef_reload",
          []() { dauntless::ui_cef::reload(); },
          "Reload the overlay browser's current document.");

    m.def("cef_execute_javascript",
          [](const std::string& script) {
              dauntless::ui_cef::execute_javascript(script);
          },
          py::arg("script"),
          "Execute JavaScript in the main frame of the overlay browser.");

    m.def("cef_send_mouse_move",
          [](int x, int y) {
              dauntless::ui_cef::send_mouse_move(x, y);
          },
          py::arg("x"), py::arg("y"),
          "Forward a mouse-move event to the CEF overlay (drives :hover).");

    m.def("cef_send_mouse_click",
          [](int x, int y, int button, bool is_down) {
              dauntless::ui_cef::send_mouse_click(x, y, button, is_down);
          },
          py::arg("x"), py::arg("y"), py::arg("button"), py::arg("is_down"),
          "Forward a mouse button edge to the CEF overlay. "
          "button: 0=left, 1=middle, 2=right. is_down: True for press, False for release.");

    m.def("cef_send_mouse_wheel",
          [](int x, int y, int delta_y) {
              dauntless::ui_cef::send_mouse_wheel(x, y, delta_y);
          },
          py::arg("x"), py::arg("y"), py::arg("delta_y"),
          "Forward a mouse-wheel event to the CEF overlay. "
          "delta_y: positive scrolls up.");

    m.def("cef_send_text_events",
          [](const std::vector<std::tuple<int, int, int, int, int>>& events) {
              static_assert(static_cast<int>(renderer::EditCommand::Redo) == 6,
                            "ui_cef::edit_command's numbering");
              // renderer::build_text_event_steps keeps edit commands (kind
              // 2) and translated key/char runs (kind 0/1) in the SAME
              // relative order the events were queued in -- NOT a two-pass
              // "all edits, then all keys" split, which reordered a frame
              // holding both (e.g. a typed character immediately followed
              // by Cmd+Z would undo before the type it was meant to undo).
              std::vector<renderer::TextEvent> text_events;
              text_events.reserve(events.size());
              for (const auto& [kind, code, scancode, action, mods] : events) {
                  text_events.push_back({kind, code, scancode, action, mods});
              }
              for (auto& step : renderer::build_text_event_steps(text_events, g_text_translator)) {
                  if (step.is_edit_command) {
                      dauntless::ui_cef::edit_command(static_cast<int>(step.command));
                      continue;
                  }
                  for (const auto& intent : step.intents) {
                      dauntless::ui_cef::send_key_intent(
                          static_cast<int>(intent.type), intent.windows_key_code,
                          intent.native_key_code, intent.character,
                          intent.unmodified_character, intent.glfw_mods);
                  }
              }
          },
          py::arg("events"),
          "Forward one drain_text_events() batch to the CEF overlay, in "
          "order. Kind 2 (edit command) events run directly on the "
          "focused frame; every kind 0/1 run between them feeds the "
          "process's single TextEventTranslator, whose output (real "
          "KEYDOWN+CHAR / KEYUP pairs) is sent as CEF key events -- "
          "relative order against the edit commands is preserved. No-op "
          "with no browser.");

    m.def("cef_reset_text_translator",
          []() { g_text_translator.reset(); },
          "Forget every key TextEventTranslator currently believes is "
          "held. Call at a key-capture boundary (gained or released) so a "
          "key still down across it cannot emit an orphaned KEYUP into a "
          "page that never saw its KEYDOWN.");

    m.def("cef_set_event_handler",
          [](py::function callback) {
              // pybind11 manages the function's lifetime; ensure the
              // captured callable holds a strong ref so it survives
              // until the next set_event_handler call replaces it.
              dauntless::ui_cef::set_event_handler(
                  [cb = std::move(callback)](const std::string& name) {
                      py::gil_scoped_acquire gil;
                      try {
                          cb(name);
                      } catch (const py::error_already_set& e) {
                          std::fprintf(stderr,
                              "cef_set_event_handler: python callback raised: %s\n",
                              e.what());
                      }
                  });
          },
          py::arg("callback"),
          "Register a Python callback (str)->None invoked when JS "
          "navigates to dauntless://event/<name>. The handler runs on "
          "the main thread (single-threaded CEF message loop).");

    m.def("cef_set_load_end_handler",
          [](py::function callback) {
              dauntless::ui_cef::set_load_end_handler(
                  [cb = std::move(callback)]() {
                      py::gil_scoped_acquire gil;
                      try {
                          cb();
                      } catch (const py::error_already_set& e) {
                          std::fprintf(stderr,
                              "cef_set_load_end_handler: python callback raised: %s\n",
                              e.what());
                      }
                  });
          },
          py::arg("callback"),
          "Register a Python callback ()->None invoked once when the CEF "
          "main frame finishes loading (initial load and Cmd+R reload). "
          "The handler runs on the main thread (single-threaded CEF "
          "message loop).");
#else
    // Stub the bindings out so engine.host_loop can call them
    // unconditionally regardless of build config.
    m.def("cef_initialize",
          [](int, int, const std::string&, float) { return false; },
          py::arg("view_width"), py::arg("view_height"), py::arg("html_path"),
          py::arg("device_scale_factor") = 1.0f);
    m.def("cef_resize",
          [](int, int, float) {},
          py::arg("view_width"), py::arg("view_height"),
          py::arg("device_scale_factor") = 1.0f);
    m.def("cef_pump",            []() {});
    m.def("cef_composite",       []() {});
    m.def("cef_shutdown",        []() {});
    m.def("cef_toggle_devtools", []() {});
    m.def("cef_devtools_open",   []() { return false; });
    m.def("cef_reload",          []() {});
    m.def("cef_execute_javascript", [](const std::string&) {});
    m.def("cef_send_mouse_move",  [](int, int) {});
    m.def("cef_send_mouse_click", [](int, int, int, bool) {});
    m.def("cef_send_mouse_wheel", [](int, int, int) {});
    m.def("cef_send_text_events",
          [](const std::vector<std::tuple<int, int, int, int, int>>&) {});
    m.def("cef_reset_text_translator", []() {});
    m.def("cef_set_event_handler",[](py::function) {});
    m.def("cef_set_load_end_handler", [](py::function) {});
#endif

    dauntless::audio::register_python_bindings(m);

    // ── The runtime families: the transform store's doors first ──────────────
    // The store's doors and THE OFF-MAIN RULE's bindings (so::install):
    // transform_bindings.h.
    transform_bindings::install_store(m);
    // THE OFF-MAIN QUEUE (offmain_queue.h): the Set row's deferred contact
    // ids are the set index's write.
    dauntless::host::offmain_queue::set_apply(
        dauntless::host::offmain_queue::Kind::SetContacts, [](PyObject* set) -> int {
            try {
                si::write_contacts(si::host(), py::handle(set));
                return 0;
            } catch (py::error_already_set& e) {
                e.restore();
            } catch (const std::invalid_argument& e) {
                // The mirror's stale-handle refusal: combat_set_ids' ValueError.
                PyErr_SetString(PyExc_ValueError, e.what());
            } catch (const std::exception& e) {
                PyErr_SetString(PyExc_RuntimeError, e.what());
            }
            return -1;
        });
    dauntless::host::offmain_queue::install(m);
    // THE SDK COLLISION DOORS (collision_doors.h; T20 slice 20-J): their
    // off-main records are the queue's CollOn / CollWith.
    dauntless::host::collision_doors::install(m);
    // THE DRAIN and the deferred frees (combat_drain.h; T20 slice 20-F2).
    dauntless::host::combat_drain::install(m);
    // ROW REGISTRATION and THE PENDING LIST (row_register.h).
    dauntless::host::row_register::install(m);
    // THE KERNEL DRIVERS (kernel_drivers.h; T20 slice 20-I1a).
    dauntless::host::kernel_drivers::install(m);
    // THE RENDER FEEDS (render_feeds.h; T20 slice 20-I1b).
    dauntless::host::render_feeds::install(m);
    // THE LAUNCH CACHE (launch_cache.h; T20 slice 20-I2a).
    dauntless::host::launch_cache::install(m);
    // THE STEP DRIVERS (step_drivers.h; T20 slice 20-I2b).
    dauntless::host::step_drivers::install(m);
    // THE PART STATE (part_slots.h; T20 slice 20-I3a).
    dauntless::host::part_slots::install(m);
    // THE SET FRAMES AND THE PROFILE TABLE (set_frames.h; T20 slice 20-I3b).
    dauntless::host::set_frames::install(m);
    // THE MIRROR'S GLOBALS AND THE PLAYER (mirror_globals.h; T20 slice
    // 20-I3b).
    dauntless::host::mirror_globals::install(m);
    // THE CLASS FACTS (class_facts.h; T20 slice 20-G5a).
    dauntless::host::class_facts::install(m);
    dauntless::host::frames_rows::install(m);
    dauntless::host::debris_chunks::install(m);
    dauntless::host::rock_ghosts::install(m);
    dauntless::host::render_roster::install(m);
    dauntless::host::hide_mask::install(m);
    dauntless::host::render_reconcile::install(m);
    dauntless::host::collision_stops::install(m);
    dauntless::host::audio_attach::install(m);
    dauntless::host::contacts_refresh::install(m);
    dauntless::host::subsystem_match::install(m);

    // transform_get_rotation_col and transform_get_positions
    // (transform_bindings.h).
    transform_bindings::install_reads(m);

    // TGPoint3 / TGMatrix3 constructors, transform_point, IsTypeOf and the
    // benchmark-only bindings (geometry_type_bindings.h).
    geometry_type::install_constructors(m);
    // The K1 session in C (Stage 5b B4): k1_session_bindings.h.
    k1_session_bindings::install_session(m);
    // The native context stack (Stage 5b B11): native_context.h.
    pyhelp::add_method_defs(m, {&nativectx::native_context_def});
    // StartFiring's descriptors and the fire path's fallback counters (B1,
    // B13): k1_session_bindings.h.
    k1_session_bindings::install_start_firing(m);
    k1_session_bindings::install_fallbacks(m);
    // FireScript's Update as a C callable and its RNG draw count (Stage 5b
    // Task 5, spec B6): fire_script_bindings.h.
    fire_script_bindings::install_fireupd(m);
    // GetTargetRating and TestCourseOverride as C callables (C runtime phase
    // 2 Task 18): preprocessor_entry_bindings.h.
    preprocessor_entry_bindings::install(m);
    // Native subsystems_hidden and far_tier's field pushes (Stage 5b Task
    // 6, spec B9): field_strength_bindings.h.
    field_strength_bindings::install(m);
    // The FireScript target-subsystem sync in C (Stage 5b Task 7, spec B8).
    fire_script_bindings::install_firesync(m);
    // prox_near and its three TEST ONLY readers (proximity_query_bindings.h).
    proximity_query_bindings::install(m);
    // point_copy and the benchmark-only point bindings
    // (geometry_type_bindings.h).
    geometry_type::install_point_copy(m);

    // The transform store's proximity queries, torpedo flight's broadphase
    // and the store's counts (transform_bindings.h).
    transform_bindings::install_queries(m);

    // ── Incoming-torpedo table (torpedo_scan_bindings.h) ────────────────────
    torpedo_scan_bindings::install(m);

    // Native combat: Python-exact math (test bindings;
    // geometry_type_bindings.h).
    geometry_type::install_exact_math(m);

    // ── The native set index: SetClass membership by class, contact view ─
    // engine/appc/set_index.py and sets.py's three doors are the callers;
    // the doors write it with SetClass._objects (set_door_*). (No class
    // change exists in the engine: T20 slice 20-Xb deleted reclassify.)
    // (set_index_bindings.h)
    set_index_bindings::install_configure(m);
    // THE MEMBERSHIP DOORS (native App layer Stage 7d, spec
    // 2026-11-18-native-app-stage7d-set-membership section 2.2): sets.py's
    // three doors, each one call writing the read-only member dicts and the
    // index (si::door_*). The read-only type itself: set_members.h.
    if (dauntless::host::set_members::add_to_module(m.ptr()) < 0)
        throw py::error_already_set();
    // THE PROXIMITY EPOCH (native App layer Stage 8c, spec
    // 2026-11-18-native-app-stage8-timers-timeslice-proximity section 3.3):
    // `proximity_touch()` / `proximity_epoch()` (proximity_pass.h).
    if (dauntless::host::proxpass::install(m.ptr()) < 0)
        throw py::error_already_set();
    // The membership doors, the rosters' handles, the set order and the
    // index's reads (set_index_bindings.h).
    set_index_bindings::install_doors(m);
    // SelectTarget's rating, the stock verdict's memo, the surface memo and
    // the memos' version guard and switch (ai_memo_bindings.h).
    ai_memo_bindings::install_memos(m);
    // ── The AI tree engine (aitree.h): the roster and its sleep scheduling ─
    for (PyMethodDef& def : dauntless::host::aitree::method_defs()) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) throw py::error_already_set();
        m.add_object(def.ml_name, py::reinterpret_steal<py::object>(fn));
    }
    // ── C method descriptors for the App getters (method_getters.h) ──────
    if (dauntless::host::method_getters::init_names() < 0) throw py::error_already_set();
    if (dauntless::host::event_bus::init_names() < 0) throw py::error_already_set();
    // The timers (Stage 8a, timer_bindings.h): timer_record / timer_table.
    if (dauntless::host::timers::install(m.ptr()) < 0) throw py::error_already_set();
    // The property templates' native surface (properties_native.h; C runtime
    // phase 2 Task 7): property_install, the bag reader, PropertyMask.
    if (dauntless::host::properties::install(m.ptr()) < 0) throw py::error_already_set();
    // The ObjectClass family's native surface (objects_native.h; C runtime
    // phase 2 Task 8): the record's module functions and THE GROUP REGISTRY.
    if (dauntless::host::objects::install(m.ptr()) < 0) throw py::error_already_set();
    // A ship's nebula sensor scale (nebula_sensor.h; C runtime phase 2
    // Task 16): the nebula deliveries' save / restore.
    if (dauntless::host::nebula_sensor::install(m.ptr()) < 0) throw py::error_already_set();
    // The ship motion API's helpers and the helm law (ship_motion_native.h;
    // C runtime phase 2 Task 14).
    if (dauntless::host::ship_motion::install(m.ptr()) < 0) throw py::error_already_set();
    // In-system travel (travel_native.h; C runtime phase 2 Task 15): the
    // planner, the flight, the dash.
    dauntless::host::travel::install(m);
    // Articulation (articulation_native.h; C runtime phase 2 Task 16): the
    // template base, the rig store, the queries and the attribution table.
    if (dauntless::host::articulation::install(m.ptr()) < 0) throw py::error_already_set();
    // The subsystem family's native surface (subsystems_native.h; C runtime
    // phase 2 Task 9): the record's module functions.
    if (dauntless::host::subsystems::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::weapons::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::watcher::install(m.ptr()) < 0) throw py::error_already_set();
    // The setter refusal counter (refusals.h THE COUNTER; T20 slice 20-G1).
    if (dauntless::host::refusals::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::torpedoes::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::ammo::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::subsystem_deliveries::install(m.ptr()) < 0)
        throw py::error_already_set();
    // The death and damage bodies (death_native.h; C runtime phase 2 Task
    // 12 slice 3).
    if (dauntless::host::death::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::dev_log::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::ai_teardown::install(m.ptr()) < 0) throw py::error_already_set();
    // The C++ fault seam (cxx_errors.h; TEST ONLY, OVR-1 fix round 1 F2).
    if (dauntless::host::cxx_errors::install(m.ptr()) < 0) throw py::error_already_set();
    // The breakup and the severance (breakup_native.h; Task 12 slice 3d).
    if (dauntless::host::breakup::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::rocks::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::radiation_chunk::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::sensor_queries::install(m.ptr()) < 0) throw py::error_already_set();
    // The contact manager's state and small entries (sensor_contacts_native.h;
    // C runtime phase 2 T19b part B slice S3).
    if (dauntless::host::sensor_contacts::install(m.ptr()) < 0) throw py::error_already_set();
    // The perception verdicts (perception_native.h; T19b part B slice S5).
    if (dauntless::host::perception::install(m.ptr()) < 0) throw py::error_already_set();
    // Rock promotion (promotion_native.h; C runtime phase 2 T19b S6).
    if (dauntless::host::promotion_native::install(m.ptr()) < 0) throw py::error_already_set();
    // The Tau Ceti shuttle service (shuttle_native.h; C runtime phase 2 T19b S7a).
    if (dauntless::host::shuttle_native::install(m.ptr()) < 0) throw py::error_already_set();
    // The ship family's non-motion surface (ships_native.h; C runtime phase 2
    // Task 13).
    if (dauntless::host::ships::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The tick queues (tick_queues.h; Stage 8d) ─────────────────────────
    if (dauntless::host::tickq::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The native AI nodes and conditions (ai_native_objects.h; C runtime
    // phase 2 Task 17) ─────────────────────────────────────────────────────
    if (dauntless::host::ai_objects::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The focus edges' captures (focus_edges.h; Stage 9+10 B2) ─────────────
    if (dauntless::host::focus_edges::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The EvalFunc memo verdict (evalfunc_verdict.h; Stage 9+10 B3) ────────
    if (dauntless::host::evalfunc_verdict::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The AI mutators and the builder (ai_mutators.h; Stage 9+10 B5) ─────
    if (dauntless::host::ai_mutators::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The AI node and condition id lookups (ai_ids.h; Stage 9+10 B6) ────
    if (dauntless::host::ai_ids::install(m.ptr()) < 0) throw py::error_already_set();
    if (dauntless::host::object_ids::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The presentation generator P (presentation_rng.h; Stage 9+10 D1) ──
    if (dauntless::host::presrng::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The one game generator (game_rng.h; C runtime phase 2 Task 4) ─────
    if (dauntless::rng::install(m.ptr()) < 0) throw py::error_already_set();
    // ── The VFX tables and their feeds (vfx_bindings.h; Stage 9+10 D2) ─────
    dauntless::host::vfx::install(m);
    // ── The particle records, registry and feed (particle_records.h; D3) ───
    dauntless::host::particles::install(m);
    dauntless::host::death_walk::install(m);
    dauntless::host::countdown_walks::install(m);
    dauntless::host::damage_queues::install(m);
    // ── K2's resting contacts presented natively (k2_present.h; E1) ──────
    dauntless::host::k2_present::install(m);
    dauntless::host::hit_present::install(m);
    // ── The combat effect drain (effect_drain.h; Stage 9+10 D4) ───────────
    if (dauntless::host::effect_drain::install(m.ptr()) < 0) throw py::error_already_set();
    for (PyMethodDef& def : dauntless::host::method_getters::method_defs()) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) throw py::error_already_set();
        m.add_object(def.ml_name, py::reinterpret_steal<py::object>(fn));
    }
    // ── The generated method tables (method_table.h; C runtime phase 2 T6) ─
    // An inconsistent declaration fails the import (method_table_link.h).
    if (dauntless::host::method_table::check() < 0) throw py::error_already_set();
    for (PyMethodDef& def : dauntless::host::method_table::method_defs()) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) throw py::error_already_set();
        m.add_object(def.ml_name, py::reinterpret_steal<py::object>(fn));
    }
    // ── The TimeSlice records and tables (Stage 8b; time_slice_bindings.h) ─
    if (dauntless::host::timeslice::install(m.ptr()) < 0) throw py::error_already_set();
    // FireScript's Update and its acceleration read (fire_script_bindings.h).
    fire_script_bindings::install_update(m);
    // The native AI readers' `_velocity` read and AvoidObstacles' obstacle
    // scan (ai_memo_bindings.h).
    ai_memo_bindings::install_avoid(m);
    // The index's key reads, contact hiding and lifetime
    // (set_index_bindings.h).
    set_index_bindings::install_upkeep(m);

    // ── Native combat: the mirror store, then each system's installs ────────
    // Rows Python keeps in sync and the detection kernel reads (spec §7.1).
    // Handles are generation-checked int64; a stale or wrong-kind handle
    // raises ValueError (std::invalid_argument).
    // Each system's bindings live in its own <system>_bindings.cc (Task 3
    // slice 3.12, split per system); these installs keep the registration
    // order the one scope had. The alias serves the K2 trace-hook install.
    {
        namespace cb = dauntless::combat;
        // The mirror store's registration (mirror_store_bindings.h).
        mirror_store_bindings::install_register(m);
        // THE NATIVE BASE TYPE and the pending-free list (C runtime phase 2
        // Task 5; native_base.h): NativeBase, handle_of, the native_*
        // helpers and the combat_*_free(s) bindings.
        dauntless::host::native_base::install(m);
        // The mirror store's rows (mirror_store_bindings.h).
        mirror_store_bindings::install_rows(m);
        // The articulation inputs and state (articulation_bindings.h).
        articulation_bindings::install(m);
        // The mirror store's dumps and clear (mirror_store_bindings.h).
        mirror_store_bindings::install_dump(m);

        // The K3 torpedo table (k3_torpedo_bindings.h).
        k3_torpedo_bindings::install_table(m);

        // The motion step (motion_bindings.h).
        motion_bindings::install_step(m);
        // The native rosters (roster_bindings.h).
        roster_bindings::install(m);
        // The defensive-cloak controller (defensive_cloak_bindings.h).
        defensive_cloak_bindings::install(m);
        // The warp-state step (warp_state_bindings.h).
        warp_state_bindings::install(m);
        // The environment stages' event rates (environment_bindings.h).
        environment_bindings::install_event_hz(m);
        // The motion stage's published poses (motion_bindings.h).
        motion_bindings::install_publish(m);
        // The detection kernel (sensor_kernel_bindings.h).
        sensor_kernel_bindings::install(m);

        // The combat geometry's test bindings (combat_geometry_bindings.h).
        combat_geometry_bindings::install(m);

        // ── The K2 hull trace (beam_trace.h) ─────────────────────────────
        // The kernel reaches the renderer's trace only through these hooks:
        // trace_instance_for_python and instance_translation_for_python on
        // g_world, the very bodies of the ray_trace_mesh and
        // instance_translation bindings.
        cb::install_trace_hooks(combat_trace_hooks());
        // The K2 hull trace's test bindings (combat_geometry_bindings.h).
        combat_geometry_bindings::install_trace(m);

        // The K1 fire-control kernel (k1_fire_control_bindings.h).
        k1_fire_control_bindings::install(m);

        // The K0 charging kernel (k0_charging_bindings.h).
        k0_charging_bindings::install(m);
        // The subsystem stage (subsystem_stage_bindings.h).
        subsystem_stage_bindings::install(m);
        // The nebula tracker and the radiation driver
        // (environment_bindings.h).
        environment_bindings::install(m);
        // The tractor force (motion_bindings.h).
        motion_bindings::install_tractor(m);
        // The collision step (collision_bindings.h).
        collision_bindings::install(m);
        // The K0 counts' reset (k0_charging_bindings.h).
        k0_charging_bindings::install_reset_counts(m);

        // The K2 beam kernel's kinds and begin (k2_beam_bindings.h).
        k2_beam_bindings::install_begin(m);
        // The render feeds (render_feed_bindings.h).
        render_feed_bindings::install(m);
        // The K2 beam kernel's walk and drain (k2_beam_bindings.h).
        k2_beam_bindings::install_drain(m);
        // THE FAST DAMAGE ENTRIES' registrations (damage_bindings.h).
        damage_bindings::install(m);
        // The K2 counts' reset (k2_beam_bindings.h).
        k2_beam_bindings::install_reset_counts(m);

        // The combat effect queue and its resolver (effect_queue_bindings.h).
        effect_queue_bindings::install(m);

        // The K3 torpedo kernel (k3_torpedo_bindings.h).
        k3_torpedo_bindings::install(m);

        // The per-step scan (step_scan_bindings.h).
        step_scan_bindings::install(m);
        // K4 over the step scan (k4_eligibility_bindings.h).
        k4_eligibility_bindings::install_eligible(m);
        // The compute release's timers and probes
        // (compute_release_bindings.h).
        compute_release_bindings::install(m);
        // K4's counts (k4_eligibility_bindings.h).
        k4_eligibility_bindings::install_counts(m);
    }
    // The cinematic director (cinematic_bindings.h): _dauntless_host.cinematic.
    cinematic_bindings::install(m);
}
