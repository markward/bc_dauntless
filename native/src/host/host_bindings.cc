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
#include "native_roster.h"
#include "combat_effect_queue.h"
#include "collision_stops.h"
#include "combat_write_apply.h"
#include "event_bus.h"
#include "gil_guard.h"
#include "app_rows.h"
#include "instance_dict.h"
#include "method_getters.h"
#include "method_table.h"
#include "proximity_pass.h"
#include "set_members.h"
#include "set_iteration.h"
#include "refusals.h"
#include "getters_internal.h"  // str_keys_only (cset::read)
#include "native_context.h"
#include "pyhelp.h"
#include "kernel_session.h"
#include "k1_sdk_routes.h"
#include "callout.h"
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
#include "condition_edges.h"
#include "focus_edges.h"
#include "evalfunc_verdict.h"
#include "ai_mutators.h"
#include "ai_ids.h"
#include "presentation_rng.h"
#include "game_rng.h"
#include "offmain_queue.h"
#include "collision_doors.h"
#include "combat_drain.h"
#include "row_register.h"
#include "store_offmain.h"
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
#include "is_type_of.h"
#include "geometry_type_bindings.h"
#include "damage_bindings.h"
#include "host_bindings_shared.h"
#include "ai_memo_bindings.h"
#include "fire_script_bindings.h"
#include "typefacts.h"
#include "proximity_query_bindings.h"
#include "set_index_bindings.h"
#include "firefb.h"
#include "startfire.h"
#include "owned.h"
#include "k1session.h"
#include "field_strength_bindings.h"
#include "preprocessor_entry_bindings.h"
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
#include "dauntless/torpedo_scan.h"
#include "dauntless/combat/ai_avoid.h"
#include "dauntless/combat/ai_rating.h"
#include "dauntless/combat/ai_fire.h"
#include "dauntless/combat/beam_feed.h"
#include "dauntless/combat/torpedo_feed.h"
#include "dauntless/combat/beam_geometry.h"
#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/damage.h"
#include "dauntless/combat/fire_gates.h"
#include "dauntless/combat/field_strength.h"
#include "dauntless/combat/k0_charging.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/k3_projectiles.h"
#include "dauntless/combat/k4_eligibility.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/nebula_density.h"
#include "dauntless/combat/profile_eval.h"
#include "dauntless/combat/projectile_geometry.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/sensor_detect.h"
#include "dauntless/combat/set_index.h"
#include "dauntless/combat/impulse.h"
#include "dauntless/combat/motion_step.h"
#include "dauntless/combat/published_poses.h"
#include "dauntless/combat/render_feed.h"
#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/subsystem_step.h"
#include "dauntless/combat/nebula_track.h"
#include "dauntless/combat/radiation_step.h"
#include "dauntless/combat/defensive_cloak.h"
#include "dauntless/combat/warp_in_step.h"
#include "dauntless/combat/tractor_force.h"
#include "dauntless/combat/collision_frames.h"
#include "dauntless/combat/collision_geometry.h"
#include "dauntless/combat/collision_step.h"
#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/weapon_geometry.h"
#include "dauntless/interp_buffer.h"
#include "dauntless/transform_store.h"
#include "platform/relaunch.h"

#include <glad/glad.h>
#include <GLFW/glfw3.h>
#include <renderer/window.h>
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

// Pending request_frame_png path; empty = none. Read and cleared in frame().
static std::string g_frame_png_path;

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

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
namespace dauntless_motion_blur {
    bool enabled();            // defined in frame.cc
    void set_enabled(bool v);  // defined in frame.cc
}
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
}
bool enabled() { return g_enabled; }
void set_enabled(bool e) { g_enabled = e; }
const renderer::DofParams& params() { return g_params; }
void set_params(const renderer::DofParams& p) { g_params = p; }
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

namespace {

std::unique_ptr<renderer::Window> g_window;
scenegraph::World g_world;
// The structure-severance checks running off the main thread
// (hull_split_parts; part_severance_jobs.h). Keyed by g_world's ids: cleared
// (without waiting) wherever g_world is reset, and an instance's job is
// forgotten when it is destroyed.
renderer::SeveranceJobs g_severance_jobs;
// The floating render origin (VIEW-space, double). frame() subtracts it from
// every Space-pass instance's double translation before narrowing to the
// float matrix the passes read (World::resolve_render_space). Pushed from
// Python via set_render_origin; (0,0,0) = render space IS view space.
glm::dvec3 g_render_origin{0.0};

// What to add to a point computed from `inst.world` (RENDER space) to put it
// back in VIEW space: the origin that world was last resolved against, for a
// Space-pass instance; zero for Bridge/Comm, which never move with it. The
// bindings that hand inst->world-derived points to Python (node worlds,
// surface points, bounds, head centre) return VIEW space through this.
glm::dvec3 view_offset_of(const scenegraph::Instance& inst) {
    return inst.pass == scenegraph::Pass::Space ? g_world.render_origin()
                                                : glm::dvec3(0.0);
}

scenegraph::Camera g_camera;
renderer::Lighting g_lighting;
// Separate lighting state for the bridge pass. Populated by the Python
// host loop via set_bridge_lighting() each tick, mirroring the space
// pass's set_lighting() flow. Decoupled because the bridge interior's
// ambient is authored on its own SetClass and is typically much
// brighter than the space scene's.
renderer::Lighting g_bridge_lighting;
// Ambient multiplier for the bridge INTERIOR only: the alert-level scale
// (engine/bridge_lighting.py -- green x1.5, yellow/red x1.0). Applied
// where the main bridge pass renders, never to the comm-set RTT feed — the
// viewscreen shows another ship's room, whose lighting must not follow our
// alert level.
float g_bridge_ambient_scale = 1.0f;
// Player alert level (0 green, 1 yellow, 2 red) choosing the bridge's
// emissive sibling-map variant (BridgePass::set_alert_level). Per-frame
// state like g_bridge_ambient_scale: pushed every frame by host_loop, reset
// to green by reset_frame_state() (init and shutdown).
int g_bridge_alert_level = 0;
// Bridge AO quality preset (Low/Medium/High), set via set_bridge_quality().
// Applied to g_bridge_pass's AO settings both where it is constructed and on
// every set_bridge_quality() call, so a quality change takes effect even
// mid-mission without waiting for the next init().
renderer::BridgeQuality g_bridge_quality = renderer::kDefaultBridgeQuality;
// Bridge AO kernel look, from the developer dials (engine/bridge_ao_dials.py)
// via set_bridge_ao_tuning(). Applied where g_bridge_pass is constructed and
// on every call. Session-wide like the dials themselves: init() keeps it.
renderer::BridgeAoTuning g_bridge_ao_tuning;
// Developer Options -> Lighting tab "Bridge Debug View" (see
// renderer::BridgeDebugView). set_bridge_debug_view is a no-op without
// --developer, so this stays 0 (Off) in production regardless of what
// Python sends.
int g_bridge_debug_view = 0;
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
    bool capture_pending = false;
};
BridgeProbeSettings g_bridge_probe;
std::vector<renderer::Backdrop> g_backdrops;
bool g_sky_dirty = true;            // cubemap needs (re)baking
bool g_sky_last_procedural = false; // procedural-toggle state at the last frame
std::unique_ptr<renderer::BackdropPass> g_backdrop_pass;
std::vector<renderer::SunDescriptor> g_suns;
std::vector<glm::vec4> g_dust_planets;   // xyz = world pos, w = radius
float g_dust_profile = 0.0f;   // radial-profile `dust` column at the camera, 0-1
std::unique_ptr<renderer::SunPass> g_sun_pass;
// Planet atmosphere shells (docs/superpowers/specs/2026-10-07-planet-atmosphere-design.md §5).
std::unique_ptr<renderer::AtmospherePass> g_atmosphere_pass;
// Planet surface detail (spec 2026-10-08 §5.5): one target planet's clipmap,
// baked once per frame from g_camera; sampled by every space render.
std::unique_ptr<renderer::planet_detail::PlanetDetailPass> g_planet_detail;
std::unique_ptr<renderer::DustPass> g_dust_pass;
// Minor rocks (docs/superpowers/specs/2026-10-01-minor-rocks-design.md). The
// field is pure CPU state stepped in frame()'s xform_sync block; the pass owns
// GL (VAOs, instance buffer) and lives with the context like the other passes.
renderer::minors::MinorField g_minor_field;
std::unique_ptr<renderer::MinorPass> g_minor_pass;
bool g_minors_enabled = true;
std::optional<scenegraph::InstanceId> g_minor_player;
// What the last frame actually drew, summed over every target that drew
// minors (main view, or the bridge viewscreen RTT). Zeroed each frame.
int g_minor_draw_calls = 0;
int g_minor_drawn = 0;
// Reused per-target bins: each drawn target re-bins the field against its own
// camera and height (MinorField::build_bins), never the step's g_camera bins.
std::vector<renderer::minors::Bin> g_minor_target_bins;
// Model-space hull AABB per model handle, for the player's contact box.
// compute_model_aabb walks every vertex, so it runs once per handle; cleared
// with the handles (reset_frame_state) because handles are reissued.
std::unordered_map<std::uint64_t, renderer::Aabb> g_minor_player_aabbs;
// Far tier (docs/superpowers/specs/2026-10-01-far-tier-design.md). The field
// is pure CPU state, built per DRAWN camera in render_space_geometry (main
// view or viewscreen RTT); the pass owns GL (atlases, VAOs) like g_minor_pass.
renderer::far::FarField g_far_field;
std::unique_ptr<renderer::FarPass> g_far_pass;
// Atlas paths by catalogue index (far_set_catalogue). Like the FarField's
// catalogue they outlive a session -- not mission content -- and init() hands
// them to each new FarPass, so a catalogue pushed with the host down draws.
std::vector<std::pair<std::string, std::string>> g_far_atlas_paths;
bool g_far_enabled = true;
// Rock-field puffs: soft lit billboards placed by the field density,
// drawn in the MSAA pass after every opaque writer.
bool g_rock_puffs_enabled = true;
renderer::rockfield::PuffField g_puff_field;
int g_rock_puffs_drawn = 0;
// Rock-field speck band (2026-10-04): the near
// band's large rocks past their billboard edge as GPU-faded specks.
bool g_rock_specks_enabled = true;
renderer::rockfield::SpeckBand g_speck_band;
// The SpeckBand::version() last uploaded: a swap or a clear() moves the
// band's version, so a cleared band uploads (and draws) nothing at once.
std::uint64_t g_speck_uploaded_version = 0;
int g_rock_specks_drawn = 0;        // instances submitted (GPU culls/fades them)
// The last camera's build; reused across cameras so the vectors keep their
// capacity. Its specks and g_minor_specks draw in ONE render_specks call.
renderer::far::FarOutput g_far_out;
std::vector<renderer::SpeckGpu> g_minor_specks;
std::vector<renderer::SpeckGpu> g_far_speck_staging;
// Instance keys currently flagged (far_set_rocks): an instance unflagged, or
// every one when the tier is disabled/cleared, gets far_fade written back to 0
// so a stale fade can never hide its mesh.
std::vector<std::uint64_t> g_far_flagged_keys;
// What the last frame built and drew, summed over its drawn cameras.
int g_far_impostors = 0;
int g_far_specks = 0;
int g_far_draw_calls = 0;
// The last frame's shadow-caster load (frame profiler `hulls:` line); the
// opaque half lives on g_submitter (opaque_stats), reset beside this.
renderer::HullDrawStats g_shadow_hull_stats;
// Rock fields near band (docs/superpowers/specs/2026-10-02-rock-fields-design.md).
// Pure CPU state streamed + stepped in frame()'s xform_sync block around the
// player (or the main camera), built per DRAWN camera in render_space_geometry
// and drawn through g_minor_pass (meshes) and g_far_pass (billboards). Gated
// on g_far_enabled with the rest of the far tier.
renderer::rockfield::NearField g_near_field;
renderer::rockfield::NearOutput g_near_out;
// What NearField was last handed (far_set_catalogue), and each list slot's
// fragment (lod0/lod1 handles + bound) for the near FragmentLookup. Model
// handles die with the session, so reset_frame_state empties all three.
renderer::rockfield::NearCatalogue g_near_catalogue;
std::vector<renderer::minors::Fragment> g_near_small_frags;
std::vector<renderer::minors::Fragment> g_near_large_frags;
// > 0: the player's LARGE-rock contact box half extents x this (shields up).
float g_near_shield_inflate = 0.0f;
// The near band's own contact player (rockfield_set_player, pushed every
// frame by far_tier.reconcile). Its own, not the minors' g_minor_player:
// that one is pushed only while Minor Rocks is on and has a catalogue, and
// scenery collisions must not hang off the minors toggle.
std::optional<scenegraph::InstanceId> g_near_player;
// What the last frame built, summed over its drawn cameras.
int g_near_meshes = 0;
int g_near_billboards = 0;   // solid/dithered + translucent
int g_near_fading = 0;       // translucent (rock fade): drawn in rock.fade.draw
std::vector<renderer::NebulaVolume> g_nebulae;
std::vector<renderer::NebulaWakePoint> g_nebula_wake;   // world pos, faded strength, pod size
std::unique_ptr<renderer::NebulaPass> g_nebula_pass;
std::unique_ptr<renderer::NebulaVolumetricPass> g_nebula_volumetric_pass;
// System-scale nebula (star-centred atmosphere). On in production: frame()
// runs it whenever Volumetric Nebulae is on and a profile is pushed.
std::unique_ptr<renderer::SystemNebulaPass> g_system_nebula_pass;
std::vector<renderer::GodrayFlash> g_nebula_godrays;
std::unique_ptr<renderer::NebulaGodrayPass> g_nebula_godray_pass;
std::unique_ptr<renderer::ShieldPass> g_shield_pass;
std::vector<renderer::LensFlareDescriptor> g_lens_flares;
std::unique_ptr<renderer::LensFlarePass>   g_lens_flare_pass;
std::vector<renderer::TorpedoDescriptor>   g_torpedoes;
std::unique_ptr<renderer::TorpedoPass>     g_torpedo_pass;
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
std::vector<renderer::ShockwaveDescriptor> g_shockwaves;
std::unique_ptr<renderer::ShockwavePass>   g_shockwave_pass;
// Warp-in flashes (warp-in spec 6.3): full-replace per-frame list and the
// "warp in" dial look, both pushed by host_loop every frame.
std::vector<renderer::WarpInFlashDescriptor> g_warp_in_flashes;
renderer::WarpInFlashParams                  g_warp_in_flash_params;
std::unique_ptr<renderer::WarpInFlashPass>   g_warp_in_flash_pass;
std::vector<renderer::HitVfxDescriptor>    g_hit_vfx;
std::unique_ptr<renderer::HitVfxPass>      g_hit_vfx_pass;
std::vector<renderer::HullDischarge>       g_hull_discharges;
std::unique_ptr<renderer::HullDischargePass> g_hull_discharge_pass;

// Ship running lights (running-lights spec §4.4). The store is per-instance
// and Python-fed at spawn; levels arrive every frame.
renderer::RunningLightStore                  g_running_lights;
renderer::RunningLightDials                  g_running_light_dials;
bool                                         g_running_lights_enabled = true;
std::unique_ptr<renderer::RunningLightPass>  g_running_light_pass;
std::unique_ptr<renderer::NebulaWakePass> g_nebula_wake_pass;
std::vector<renderer::ParticleEmitterDescriptor> g_particle_emitters;
std::unique_ptr<renderer::ParticlePass>          g_particle_pass;
std::vector<renderer::PhaserBeamDescriptor> g_phaser_beams;
// Tractor beams reuse the weapon-agnostic PhaserBeamDescriptor + PhaserPass —
// only the data list is separate (honest naming; rendered by g_phaser_pass).
std::vector<renderer::PhaserBeamDescriptor> g_tractor_beams;
std::vector<renderer::PhaserBeamDescriptor> g_spv_overlay_beams;
std::unique_ptr<renderer::PhaserPass>      g_phaser_pass;
renderer::HologramShip                       g_hologram_ship;
std::unique_ptr<renderer::HologramPass>      g_hologram_pass;
// Cloaking ships drawn as refractive shells this frame (set each frame from
// Python via set_cloak_ships). The pass bends + chromatically disperses the
// scene behind each hull; empty list → zero GL work.
std::vector<renderer::CloakShipDescriptor>   g_cloak_ships;
std::unique_ptr<renderer::CloakRefractionPass> g_cloak_pass;
// Shared static hull fill cache: each hull's ORIGINAL fill volume (its
// _vox.nif) as a GL_R8 3D texture, built once per hull source path. Read by
// the hull interior pass (the left-the-ship test behind a plating cut). Owns
// GL textures; lives/dies with the GL context.
std::unique_ptr<renderer::HullFillCache>     g_fill_cache;
std::vector<renderer::SubsystemPin>          g_subsystem_pins;
std::unique_ptr<renderer::SubsystemPinPass>  g_subsystem_pin_pass;
// Developer debug overlay (Ship Property Viewer "Glow Regions" toggle):
// world-space wireframe cylinders set each frame from Python. Empty list →
// zero GL work; only rendered in viewer_mode.
std::vector<renderer::DebugCylinder>         g_debug_cylinders;
std::vector<renderer::DebugBox>              g_debug_boxes;
std::vector<renderer::DebugSphere>           g_debug_spheres;
std::vector<renderer::DebugCone>             g_debug_cones;
std::unique_ptr<renderer::DebugVolumePass>   g_debug_volume_pass;
// Ship Property Viewer transform gizmo: three coloured arrows set each frame
// from Python. length == 0 -> hidden (production frames never touch it, so
// the render path stays byte-identical when unset).
renderer::GizmoPass::Gizmo                   g_transform_gizmo;
std::unique_ptr<renderer::GizmoPass>         g_gizmo_pass;
renderer::TargetReticle                      g_target_reticle;
std::unique_ptr<renderer::TargetReticlePass> g_target_reticle_pass;
// Helm -> Set Course star map. Drawn into a scissored sub-rect of FBO 0 after
// the post chain resolves and before ui_cef::composite(), so the map is not
// tonemapped and the CEF modal chrome lands on top of it. It has its OWN
// camera (an orbit rig anchored on the player's system, driven from
// engine/ui/star_map.py) -- g_camera is the gameplay camera and is still
// rendering the live scene around the modal.
renderer::StarMapScene                       g_starmap_scene;
scenegraph::Camera                           g_starmap_camera;
std::unique_ptr<renderer::StarMapPass>       g_starmap_pass;
// "Hologram-only" frame mode: when on (set by the Ship Property Viewer while
// open), frame() clears to g_hologram_bg and skips both the space scene and the
// bridge pass, drawing only the hologram + subsystem pins.
bool      g_hologram_only_mode = false;
glm::vec3 g_hologram_bg{0.0f, 0.0f, 0.0f};
// Ship Property Viewer render mode: when true, the inspected ship is drawn with
// its real hull textures (full opaque lighting) instead of the Fresnel
// hologram. Default false = hologram. Only consulted while g_hologram_ship is
// active (i.e. the viewer is open).
bool      g_spv_hull_mode = false;
std::unique_ptr<renderer::BridgePass>      g_bridge_pass;
std::unique_ptr<renderer::HdrTarget>       g_hdr_target;
// Multisample target for the opaque space pass. Constructed unconditionally
// but allocates NO GL objects until resize() is called with samples >= 2,
// which only happens when the player has actually selected an MSAA mode.
std::unique_ptr<renderer::HdrMsaaTarget>   g_msaa_target;
std::unique_ptr<renderer::HdrTarget>       g_viewscreen_hdr;
std::unique_ptr<renderer::BloomPass>       g_bloom_pass;
// Developer-only NaN/Inf detector for the HDR target. Off by default even under
// --developer: it inspects every texel and does a synchronous readback.
std::unique_ptr<renderer::NonfiniteProbe>  g_nonfinite_probe;
// opaque.frag's u_nan_debug cause codes, index == code. Keep in lockstep with
// the if/else chain at the end of that shader's main().
const char* const kNanCauseNames[] = {
    "none",
    "n (normalize(v_normal_ws) - zero/degenerate vertex normal)",     //  1
    "V (view vector - camera at the fragment)",                       //  2
    "sun_sf (sun_shadow_factor)",                                     //  3
    "lit_dir (directional diffuse)",                                  //  4
    "spec_acc (specular - normalize(L+V) with L == -V)",              //  5
    "lit_dyn (dynamic lights - cone 0/0, or att*nl*Inf)",             //  6
    "n_body (body-frame normal)",                                     //  7
    "base.rgb (base colour texture)",                                 //  8
    "decal_emissive (damage-decal ember / heat-glow)",                //  9
    "glow_flicker (decal glow flicker)",                              // 10
    "lit (combined diffuse, post-decal soot mix)",                    // 11
    "spec (specular * specular map)",                                 // 12
    "rim (Fresnel rim)",                                              // 13
    "nac/region_gain (glow_region_mult)",                             // 14
    "glow_rgb (hue_rotate of the glow map)",                          // 15
    "self_illum (self illumination)",                                 // 16
    "final_color (finite inputs, non-finite result)",                 // 17
};
bool        g_nfprobe_enabled   = false;
std::string g_nfprobe_dump_dir;              // absolute; empty = no PNG dumps
int         g_nfprobe_max_dumps = 8;         // cap so a steady source can't fill the disk
int         g_nfprobe_dumps     = 0;
long long   g_nfprobe_frames    = 0;         // frames probed
long long   g_nfprobe_hits      = 0;         // frames holding a non-finite texel
bool        g_nfprobe_dump_pending = false;  // set at probe time, serviced pre-swap
std::vector<std::pair<int, int>> g_nfprobe_last_cells;  // grid coords, bottom-left origin
std::unique_ptr<renderer::LensFlareHdrPass> g_lens_flare_hdr_pass;  // image-based screen-space flare
std::unique_ptr<renderer::ResolvePass>     g_resolve_pass;
std::unique_ptr<renderer::LdrTarget>       g_ldr_target;
std::unique_ptr<renderer::LdrTarget>       g_ldr_target2;   // SMAA→filmic intermediate
std::unique_ptr<renderer::FilmicPass>      g_filmic_pass;
std::unique_ptr<renderer::SmaaPass>        g_smaa_pass;
std::unique_ptr<renderer::MotionBlurPass>  g_motion_blur_pass;
std::unique_ptr<renderer::DofPass>    g_dof_pass;
std::unique_ptr<renderer::HdrTarget>  g_dof_target;
glm::mat4 g_prev_viewproj = glm::mat4(1.0f);   // previous exterior frame proj*view
glm::dvec3 g_prev_viewproj_origin{0.0};       // the render origin g_prev_viewproj was in
bool      g_have_prev_viewproj = false;         // false until first exterior frame
// Motion blur is normalised to this frame rate. At or above it the shutter
// scale is 1.0 and the blur is exactly as tuned; below it the blur shrinks in
// proportion, instead of growing because the frame took longer.
constexpr double kMotionBlurRefDt = 1.0 / 60.0;
// Sun shadow map: depth-only caster FBO rendered once per frame from the sun's
// POV (see frame()), shared by the main view and the viewscreen RTT. Owned here
// so its GL handles are released in shutdown() while the context is current.
std::unique_ptr<renderer::ShadowMapTarget> g_shadow_target;
bool g_smaa_enabled = true;   // post-process SMAA 1x; default on. Set by smaa_set_enabled.
// Requested MSAA sample count for the opaque space pass. 0 == off, which is
// the stock path: no multisample target is allocated and no blit occurs.
// Set by msaa_set_samples; clamped against GL_MAX_SAMPLES at apply time.
int g_msaa_samples = 0;
double g_prev_frame_time_seconds = 0.0;
float g_decal_game_time = 0.0f;  // game-time secs for decal ember; set by damage_decals_tick

// Bridge pass state. Camera is set from Python via set_bridge_camera each
// tick when bridge mode is active. The pass renders after the dust pass;
// see frame().
scenegraph::Camera g_bridge_camera;
bool g_bridge_pass_enabled = false;
bool g_viewscreen_enabled = false;

// The viewscreen render-to-texture feed (16:9) is sized each frame to the
// viewscreen mesh's on-screen pixel height (renderer/viewscreen_rtt_size.h),
// so it sharpens with the window instead of staying 640x360. The model box is
// cached for the one viewscreen handle; cleared in reset_frame_state because
// handles are reissued.
renderer::viewscreen_rtt::Sizer g_viewscreen_rtt_sizer;
std::optional<std::pair<unsigned long long, renderer::Aabb>> g_viewscreen_aabb;

// Active comm source: when set, frame() renders this comm set from the given
// camera into the viewscreen RTT instead of the forward space feed.
struct CommSource { bool active = false; std::uint32_t set_id = 0; scenegraph::Camera cam; };
CommSource g_comm_source;

// Active scene source: when set (and no comm source is active), frame() renders
// the main exterior scene from this camera into the viewscreen RTT instead of
// the fixed forward g_camera feed. Drives ViewscreenZoomTarget (host_loop
// _viewscreen_scene_feed). active == false → byte-identical forward feed.
struct SceneSource { bool active = false; scenegraph::Camera cam; };
SceneSource g_scene_source;

// The viewscreen feed's target (set_viewscreen_target_instance, pushed every
// frame by host_loop): on the viewscreen render only this hull gets decks and
// rooms behind its holes (renderer/hull_interior_policy.h). nullopt = none.
std::optional<scenegraph::InstanceId> g_viewscreen_target;

// Rooms near distance (InteriorPolicy::near_gu) for the main view: the
// policy is rebuilt per render from this. Only Developer Options -> "Hull
// damage" writes it (set_interior_near_gu); production keeps the default.
float g_interior_near_gu = renderer::InteriorPolicy{}.near_gu;

// Viewscreen static/"snow" overlay: composited over the viewscreen RTT after
// the feed (comm or forward) is rendered. on/intensity are pushed per frame by
// host_loop (intensity = SDK fMin/fMax flicker); textures come from the
// "View Screen Static" icon group paths resolved in Python.
struct ViewscreenStatic { bool on = false; float intensity = 0.0f; };
ViewscreenStatic g_viewscreen_static;
std::unique_ptr<renderer::ViewscreenStaticPass> g_viewscreen_static_pass;

// Target name / range bands drawn INTO the viewscreen RTT on the scene (target)
// feed only. Pushed per frame by host_loop; font loaded once at init.
renderer::ViewscreenBars g_viewscreen_bars;
std::unique_ptr<renderer::ViewscreenBarsPass> g_viewscreen_bars_pass;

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
};

std::unique_ptr<assets::AssetCache> g_cache;
// Hull-decal mask textures for set_instance_decals overrides, loaded once per
// path. Owns GL textures: cleared in shutdown() while the context is current
// (after every override that borrows its ids is dropped), and again in init().
assets::DecalMaskCache g_decal_mask_cache;
std::vector<LoadedModel> g_loaded_models;  // index = our public ModelHandle - 1

// Bridge-node animation store: the active non-skinned node clips (doors, chairs).
// A SET per instance, merged on sample — doors and chairs animate the same bridge
// node hierarchy and BC never arbitrates between them.
renderer::BridgeNodeAnimStore g_bridge_node_anims;

// The store is keyed by InstanceId::index (it must not depend on scenegraph, so it
// stays GL-free and unit-testable). World lookups need the full id, so keep it here.
std::unordered_map<std::uint32_t, scenegraph::InstanceId> g_bridge_node_ids;

// get_instance_head_center's memo. Keyed by model handle, which init() and
// shutdown() reissue, so both clear it beside g_loaded_models.
renderer::HeadCenterCache g_head_center_cache;

// Resolve a model handle to its loaded asset (or nullptr). File-scope so both
// frame()'s draw lookup and the get_instance_bounds binding share one path.
const assets::Model* resolve_model(scenegraph::ModelHandle h) {
    if (h == 0 || h > g_loaded_models.size()) return nullptr;
    return g_loaded_models[h - 1].handle.get();
}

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
    g_shield_pass->shield_hit(id, body, rgba, intensity, glfwGetTime(),
                              radius);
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
std::unique_ptr<renderer::Pipeline> g_pipeline;
// FrameSubmitter is a unique_ptr (not a static instance) so its destructor —
// which calls glDeleteTextures on the white-fallback texture — runs from
// shutdown() while the GL context is still alive, not from process-exit
// static destruction order which would run after the Window is gone.
std::unique_ptr<renderer::FrameSubmitter> g_submitter;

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
        throw std::runtime_error("load_model: init must be called first (asset upload needs a GL context)");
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
    g_interp.clear();
    g_interp_drawn.clear();
    g_handover.cancel();
    g_viewscreen_target.reset();
    g_viewscreen_aabb.reset();
    g_lighting = renderer::Lighting{};
    g_bridge_lighting = renderer::Lighting{};
    g_bridge_ambient_scale = 1.0f;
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
}

void init(int width, int height, const std::string& title) {
    if (g_window) {
        throw std::runtime_error("_dauntless_host: init called while host already initialized");
    }
    // Visible by default. Tests that need offscreen can set OPEN_STBC_HOST_HEADLESS=1.
    bool visible = std::getenv("OPEN_STBC_HOST_HEADLESS") == nullptr;
    g_window = std::make_unique<renderer::Window>(width, height, title, visible);
    g_pipeline = std::make_unique<renderer::Pipeline>();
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
    g_bridge_pass->set_alert_level(g_bridge_alert_level);
    g_bridge_pass->set_probe_origin(g_bridge_probe.origin);
    g_bridge_pass->set_probe_scales(g_bridge_probe.scales);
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
    g_prev_frame_time_seconds = glfwGetTime();
}

void shutdown() {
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
    g_window.reset();
    // Every descriptor list, flag and cached matrix frame() consumes. Shared
    // with init() so the two ends cannot drift -- see reset_frame_state(). It
    // is pure CPU state, so it is safe here, after the GL context is gone.
    reset_frame_state();
}

bool should_close() {
    return !g_window || g_window->should_close();
}

// Sample active bridge-node clips into each instance's node_overrides.
// Called once per frame() after update_animations so skinned characters
// and non-skinned bridge geometry are both up to date before any draw pass.
void update_bridge_node_anims(double now) {
    for (std::uint32_t index : g_bridge_node_anims.instances()) {
        auto id_it = g_bridge_node_ids.find(index);
        if (id_it == g_bridge_node_ids.end()) { g_bridge_node_anims.stop(index); continue; }
        scenegraph::Instance* inst = g_world.get(id_it->second);
        if (!inst) {                                  // instance destroyed
            g_bridge_node_anims.stop(index);
            g_bridge_node_ids.erase(id_it);
            continue;
        }
        const assets::Model* m = resolve_model(inst->model_handle);
        if (!m) continue;
        inst->node_overrides = g_bridge_node_anims.sample(index, *m, now);
    }
}

// Recompose the world matrix of every store-bound instance from the transform
// store. Run once at the top of frame(), before anything reads inst->world, so
// a bound object's position/rotation never has to cross into Python and back
// as sixteen floats.
//
// Unbound instances (xform_index < 0) are untouched: they keep whatever
// set_world_transform last pushed. A stale handle (the object was collected
// but its render instance outlived it) unbinds itself and freezes on its last
// matrix rather than reading whatever object recycled the slot.
//
// The Transform& from at() is used immediately and never retained — the
// store's backing vector reallocates on growth.
void sync_instance_transforms_from_store() {
    dauntless::TransformStore& store = dauntless::transform_store();
    g_world.for_each_alive([&store](scenegraph::Instance& inst) {
        if (inst.xform_index < 0) return;
        const auto index = static_cast<std::uint32_t>(inst.xform_index);
        if (!store.valid(index, inst.xform_generation)) {
            inst.xform_index = -1;
            return;
        }
        // The translation stays DOUBLE here; it is narrowed only after the
        // render origin is subtracted (resolve_render_space, below).
        dauntless::compose_world_linear_translation(
            store.at(index), inst.xform_scale, inst.world_linear,
            inst.world_translation_d);
    });
}

// A player's contact box for this frame, or nullopt when there is no
// player, its instance is gone, or its model is unresolved. The hull AABB
// cache is per model handle, shared by the minors' and the near band's player.
std::optional<renderer::minors::PlayerBox> player_box_of(
        const std::optional<scenegraph::InstanceId>& player) {
    if (!player) return std::nullopt;
    const scenegraph::Instance* inst = g_world.get(*player);
    if (inst == nullptr) return std::nullopt;
    auto it = g_minor_player_aabbs.find(inst->model_handle);
    if (it == g_minor_player_aabbs.end()) {
        const assets::Model* m = resolve_model(inst->model_handle);
        if (m == nullptr) return std::nullopt;
        it = g_minor_player_aabbs.emplace(inst->model_handle,
                                          renderer::compute_model_aabb(*m)).first;
    }
    return renderer::minors::PlayerBox{inst->world, it->second.center,
                                       it->second.half_extents};
}

// The viewscreen feed height wanted this frame: the viewscreen mesh's
// on-screen footprint through the bridge camera at fw x fh. nullopt when no
// viewscreen mesh is drawn or none of it is on screen, so the sizer keeps
// the size it has.
std::optional<int> viewscreen_wanted_height(int fw, int fh) {
    if (!g_bridge_pass || fw <= 0 || fh <= 0) return std::nullopt;
    const unsigned long long handle = g_bridge_pass->viewscreen_model();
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

// One MinorField step for frame(). Instance anchors are keyed
// (index<<32)|generation and resolve to the instance's RENDER-space origin.
void step_minor_field(float viewport_h) {
    renderer::minors::StepInput in;
    in.game_time = g_decal_game_time;
    in.render_origin = g_world.render_origin();
    in.view = g_camera.view_matrix();
    in.proj = g_camera.proj_matrix();
    in.viewport_h = viewport_h;
    in.anchor_of = [](std::uint64_t key, glm::vec3& out) {
        const scenegraph::InstanceId id{static_cast<std::uint32_t>(key >> 32),
                                        static_cast<std::uint32_t>(key & 0xffffffffu)};
        const scenegraph::Instance* inst = g_world.get(id);
        if (inst == nullptr) return false;
        out = glm::vec3(inst->world[3]);
        return true;
    };
    in.player = player_box_of(g_minor_player);
    // A player that vanished this frame must not be swept from its last pose
    // when it (or a successor) reappears.
    if (!in.player) g_minor_field.reset_player();
    g_minor_field.step(in);
}

// Near band: stream around its own player's contact box (else the main
// camera eye), then step its contacts against that box. System = render
// origin + render position + the far frame's anchor. A player that vanished is not swept from its last pose
// (NearField::step resets the sweep on an unset player).
void step_near_field() {
    const auto player = player_box_of(g_near_player);
    const glm::dvec3 to_sys = g_world.render_origin() + g_far_field.anchor();
    const glm::dvec3 centre_render = player
        ? glm::dvec3(player->world * glm::vec4(player->center_mu, 1.0f))
        : glm::dvec3(g_camera.eye);
    g_near_field.stream(centre_render + to_sys);
    if (g_rock_specks_enabled)
        g_speck_band.stream(centre_render + to_sys, g_near_field.dials().dash_collapse_step_gu);
    renderer::rockfield::NearStepInput in;
    in.game_time = g_decal_game_time;
    in.render_origin = g_world.render_origin();
    in.anchor_sys = g_far_field.anchor();
    in.player = player;
    in.shield_inflate = g_near_shield_inflate;
    in.minor_dials = g_minor_field.dials();
    g_near_field.step(in);
}

// The near band's bins: slot = index into the catalogue's class list.
const renderer::minors::Fragment* near_fragment(int family, int slot) {
    const auto* frags = family == renderer::rockfield::kNearSmallFamily ? &g_near_small_frags
                      : family == renderer::rockfield::kNearLargeFamily ? &g_near_large_frags
                      : nullptr;
    if (frags == nullptr || slot < 0 || slot >= static_cast<int>(frags->size())) return nullptr;
    return &(*frags)[static_cast<std::size_t>(slot)];
}

void frame() {
    if (!g_window || !g_pipeline || !g_submitter) {
        throw std::runtime_error("_dauntless_host: frame called before init");
    }
    // Whole-frame scope. Everything below nests inside it, so the report's
    // top row is the real per-frame cost and the children account for it.
    // The RAII object outlives end_frame() below (both are at function scope);
    // that is fine and intended — end_frame() force-closes any scope still
    // open, and the trailing pop() on an already-ended frame is ignored.
    renderer::frame_timer().begin_frame();
    DAUNTLESS_FRAME_SCOPE("frame");

    int fw = 0, fh = 0;
    g_window->framebuffer_size(&fw, &fh);

    // Route 3D scene into the HDR target. resize() is a no-op when unchanged.
    // Hologram-only mode (Ship Property Viewer open): clear to a solid colour
    // and skip the whole space scene + bridge pass, drawing just the hologram
    // and pins. The orbit camera is supplied via set_camera by the host loop.
    const bool viewer_mode = g_hologram_only_mode;

    auto lookup = resolve_model;

    const double now = glfwGetTime();
    const float  dt  = static_cast<float>(now - g_prev_frame_time_seconds);
    g_prev_frame_time_seconds = now;

    {
        // Store-bound instances first: everything below (animation, culling,
        // every draw pass) reads inst->world.
        DAUNTLESS_FRAME_SCOPE("xform_sync");
        sync_instance_transforms_from_store();
        // The floating render origin's one per-frame narrowing: every alive
        // instance's float `world` = [linear | float(translation_d - origin)]
        // (origin zero off the Space pass). Follows the sweep, which fills the
        // double translations; everything below reads the RENDER-space
        // inst->world it produces.
        g_world.resolve_render_space(g_render_origin);
        // Attached dynamic lights resolve through the SAME inst->world the
        // hull draws with this frame. Must follow the sweep + resolve
        // (store-bound ships) and every set_world_transform push
        // (interpolated ships, which landed before frame() was entered).
        renderer::resolve_attached_dynamic_lights(g_world, g_dynamic_lights);
        // Minor rocks step against the same RENDER-space inst->world the
        // hulls draw with: Instance anchors and the player's contact box.
        g_minor_draw_calls = 0;   // the draws below add to these, if they run
        g_minor_drawn = 0;
        g_far_impostors = 0;      // likewise the far tier's per-camera builds
        g_far_specks = 0;
        g_far_draw_calls = 0;
        g_shadow_hull_stats = renderer::HullDrawStats{};
        if (g_submitter) g_submitter->reset_opaque_stats();
        if (g_submitter) g_submitter->reset_blended_stats();
        g_near_meshes = 0;
        g_near_billboards = 0;
        g_near_fading = 0;
        g_rock_specks_drawn = 0;
        g_rock_puffs_drawn = 0;
        if (g_minors_enabled) {
            DAUNTLESS_FRAME_SCOPE("space.minors.step");
            step_minor_field(static_cast<float>(fh));
        }
        if (g_far_enabled) {
            DAUNTLESS_FRAME_SCOPE("rock.near.stream");
            step_near_field();
        }
    }

    const bool bridge_active = !viewer_mode && g_bridge_pass_enabled && g_bridge_pass;
    const bool viewscreen_on = bridge_active && g_viewscreen_enabled;

    {
        DAUNTLESS_FRAME_SCOPE("anim");
        g_world.propagate();
        // SP2: rebuild each animated instance's bone palette for this frame BEFORE
        // anything consumes it (the space skinned draw and the bridge pass). Shares
        // the `now` wall clock with draw_model / flip controllers.
        //
        // Only for instances a pass draws THIS frame: in the exterior view the
        // crew and every realized comm set's faces are not drawn, and re-posing
        // them cost a flat ~1.5 ms a frame (Debug). The draws below must stay in
        // step with these flags: the bridge pass runs iff bridge_active, a comm
        // set only through the viewscreen's comm feed.
        renderer::DrawnPasses drawn;
        drawn.bridge = bridge_active;
        drawn.comm = viewscreen_on && g_comm_source.active;
        drawn.comm_set_id = g_comm_source.set_id;
        {
            DAUNTLESS_FRAME_SCOPE("anim.skin");
            renderer::update_animations(g_world, lookup, now, drawn);
        }
        {
            DAUNTLESS_FRAME_SCOPE("anim.node_clips");
            update_bridge_node_anims(now);
        }
    }

    // ── Cubemap sky bake (static-per-system) ───────────────────────────────
    // The map-driven procedural sky is fixed per vantage; bake it once into a
    // cubemap (on first sight or when the descriptor diff flagged a change) and
    // sample it each frame instead of re-rendering 14 noise spheres. Stock-BC
    // and the unmapped-authored fallback keep the per-frame textured path.
    const bool sky_procedural = dauntless_procedural_sky::enabled();
    if (sky_procedural != g_sky_last_procedural) {
        g_sky_dirty = true;
        g_sky_last_procedural = sky_procedural;
    }
    const bool sky_bakeable =
        sky_procedural && renderer::backdrops_are_procedural(g_backdrops);
    bool sky_use_cubemap = false;
    if (sky_bakeable && g_backdrop_pass) {
        if (g_sky_dirty || !g_backdrop_pass->has_cubemap()) {
            DAUNTLESS_FRAME_SCOPE("sky.bake");
            g_backdrop_pass->bake(g_backdrops, *g_pipeline,
                                  static_cast<float>(now));
            g_sky_dirty = false;
        }
        sky_use_cubemap = g_backdrop_pass->has_cubemap();  // false if alloc failed
    }
    // The space scene renders in two phases.
    //
    // PHASE 1 (here) — depth-writing geometry: backdrop, suns, hulls, breach,
    // shields. It reads no scene textures, which is precisely why it can be
    // multisampled: nothing in it samples the surface it is drawing into.
    // Renders into EITHER the plain HDR target (msaa == nullptr, the stock
    // path) or a multisample target the caller then resolves into the HDR
    // target. Exactly one of hdr/msaa is non-null.
    //
    // PHASE 2 is render_space_vfx below; see its comment for why it can never
    // be multisampled.
    // `dyn_lights` is an explicit parameter rather than a captured global so
    // every call site has to state what it wants. The viewscreen passes
    // nullptr: emitter, torpedo and explosion lights are all suppressed on
    // that feed, leaving only the sun (a separate pass plus the directionals
    // in g_lighting, neither of which is a dynamic light).
    //
    // This is a CPU saving, not a fill saving. The RTT is small (footprint-sized), but
    // select_instance_dynamic_lights runs PER INSTANCE and scores EVERY light
    // in the list, which costs the same at any resolution — and with the
    // bridge up that whole selection currently runs twice per frame.
    auto render_space_geometry = [&](const scenegraph::Camera& cam,
                                     renderer::HdrTarget* hdr,
                                     renderer::HdrMsaaTarget* msaa,
                                     float ambient_scale,
                                     const std::vector<renderer::DynamicLightDescriptor>*
                                         dyn_lights) {
        if (msaa != nullptr) msaa->bind(); else hdr->bind();
        // The drawn target's framebuffer size: the viewscreen RTT is
        // sized this frame (g_viewscreen_rtt_sizer); the main view (plain or
        // MSAA) is fw x fh.
        const bool to_viewscreen = hdr != nullptr && hdr == g_viewscreen_hdr.get();
        // Which hulls get rooms behind their holes in THIS render: on the
        // viewscreen only its target; the main view by distance (the default).
        if (g_submitter) {
            renderer::InteriorPolicy interior_policy;
            interior_policy.near_gu = g_interior_near_gu;
            if (to_viewscreen) {
                interior_policy.viewscreen = true;
                interior_policy.viewscreen_target = g_viewscreen_target;
            }
            g_submitter->set_interior_policy(interior_policy);
        }
        const float target_h = to_viewscreen ? static_cast<float>(hdr->height())
                                             : static_cast<float>(fh);
        const int target_w = to_viewscreen ? hdr->width() : fw;
        // Instance::rim_strength's 0.1 default, gated + scaled as
        // FrameSubmitter does for every opaque instance (minors + impostors).
        const float rim = dauntless_rim::enabled()
            ? 0.1f * dauntless_rim::strength_scale() : 0.0f;
        if (g_far_pass) g_far_pass->reset_counts();
        // The translucent lists are drawn by render_space_vfx (rock.fade.draw)
        // for THIS camera: never replay a list a skipped build left behind.
        g_near_out.billboards_fading.clear();
        // Far tier build for THIS camera, before the hull draw: it writes each
        // flagged rock's far_fade, which space.opaque reads (dither / skip).
        if (g_far_enabled) {
            DAUNTLESS_FRAME_SCOPE("space.far.build");
            renderer::far::BuildInput in;
            in.view = cam.view_matrix();
            in.proj = cam.proj_matrix();
            in.viewport_h = target_h;
            in.render_origin = g_world.render_origin();
            in.game_time = g_decal_game_time;
            in.world_of = [](std::uint64_t key, glm::mat4& world) {
                const scenegraph::Instance* inst = far_instance_of(key);
                // A hidden rock is unplaceable: fade 0, no impostor or speck.
                if (inst == nullptr || !inst->visible) return false;
                world = inst->world;
                return true;
            };
            g_far_field.build(in, g_far_out);
            // Impostor availability is one truth: a bin whose atlas cannot
            // load (loaded here, GL current, before space.opaque reads the
            // fades) drops that rock's impostor in FarField, and THIS camera
            // rebuilds, so the rock keeps its mesh instead of vanishing.
            if (g_far_pass) {
                bool dropped = false;
                for (const auto& bin : g_far_out.impostors)
                    if (!bin.items.empty() && !g_far_pass->has_atlas(bin.rock)) {
                        g_far_field.drop_impostor(bin.rock);
                        dropped = true;
                    }
                if (dropped) g_far_field.build(in, g_far_out);
            }
            for (const auto& [key, fade] : g_far_out.fades)
                if (scenegraph::Instance* inst = far_instance_of(key)) inst->far_fade = fade;
            for (const auto& bin : g_far_out.impostors)
                g_far_impostors += static_cast<int>(bin.items.size());
        }
        {
            DAUNTLESS_FRAME_SCOPE("space.backdrop");
            if (sky_use_cubemap)
                g_backdrop_pass->render_cubemap(cam, *g_pipeline);
            else
                g_backdrop_pass->render(g_backdrops, cam, *g_pipeline,
                                        dauntless_procedural_sky::enabled(),
                                        static_cast<float>(now));
        }
        {
            DAUNTLESS_FRAME_SCOPE("space.suns");
            g_sun_pass->render(g_suns, cam, *g_pipeline, now);
        }
        {
            // The hull draw. Hulls wholly outside THIS camera's frustum are
            // skipped (phase 5a, renderer/hull_cull.h; DAUNTLESS_HULL_CULL=0
            // submits every one); no distance cull. The profiler's `hulls:`
            // line shows drawn vs culled against this scope's cost.
            DAUNTLESS_FRAME_SCOPE("space.opaque");
            g_submitter->submit_opaque_in_pass(
                g_world, cam, *g_pipeline, lookup, g_lighting,
                scenegraph::Pass::Space, g_decal_game_time,
                ambient_scale, dyn_lights, &g_suns, g_planet_detail.get());
        }
        // Minor rocks. The step culled against g_camera; this target may be
        // the bridge viewscreen RTT (its own camera and size) --
        // in bridge view, the ONLY space render -- so re-bin the stepped poses
        // against the camera and height actually drawn with.
        g_minor_specks.clear();
        if (g_minors_enabled && g_minor_pass) {
            DAUNTLESS_FRAME_SCOPE("space.minors.draw");
            int drawn = 0;
            // With the far tier on, the sub-min_pixel_radius band becomes
            // specks (drawn below with the far specks) instead of vanishing.
            g_minor_field.build_bins(cam.view_matrix(), cam.proj_matrix(), target_h,
                                     g_minor_target_bins, &drawn,
                                     g_far_enabled ? &g_minor_specks : nullptr);
            g_minor_pass->render(g_minor_field, g_minor_target_bins, cam, *g_pipeline,
                                 [](std::uint64_t h) { return resolve_model(h); },
                                 g_lighting, ambient_scale, rim);
            g_minor_draw_calls += g_minor_pass->last_draw_calls();
            g_minor_drawn += drawn;
        }
        // Near band for THIS camera: meshes through the minors' instanced
        // draw, billboards through the far impostor draw (catalogue atlases
        // FarPass already loads).
        if (g_far_enabled && g_far_pass && g_minor_pass) {
            DAUNTLESS_FRAME_SCOPE("rock.near.draw");
            renderer::rockfield::NearBuildInput in;
            in.view = cam.view_matrix();
            in.proj = cam.proj_matrix();
            in.viewport_h = target_h;
            in.render_origin = g_world.render_origin();
            in.anchor_sys = g_far_field.anchor();
            in.game_time = g_decal_game_time;
            in.lod0_pixel_radius = g_minor_field.dials().lod0_pixel_radius;
            {
                DAUNTLESS_FRAME_SCOPE("rock.near.build");
                g_near_field.build(in, g_near_out);
            }
            {
                DAUNTLESS_FRAME_SCOPE("rock.near.mesh_draw");
                g_minor_pass->render(near_fragment, g_near_out.meshes, cam, *g_pipeline,
                                     [](std::uint64_t h) { return resolve_model(h); },
                                     g_lighting, ambient_scale, rim);
            }
            g_far_draw_calls += g_minor_pass->last_draw_calls();
            {
                DAUNTLESS_FRAME_SCOPE("rock.impostor.draw");
                g_far_pass->render_impostors(g_near_out.billboards, cam, *g_pipeline, g_lighting,
                                             ambient_scale, rim);
            }
            // billboards_fading draw translucent in render_space_vfx (rock.fade.draw).
            // A billboard bin whose atlas cannot load is skipped by
            // render_impostors (its rock still draws in the mesh tier); the
            // field is never mutated from the draw. Count what DREW.
            g_near_meshes += g_near_out.mesh_count;
            for (const auto& bin : g_near_out.billboards)
                if (!bin.items.empty() && g_far_pass->has_atlas(bin.rock))
                    g_near_billboards += static_cast<int>(bin.items.size());
            for (const auto& bin : g_near_out.billboards_fading)
                if (!bin.items.empty() && g_far_pass->has_atlas(bin.rock)) {
                    g_near_billboards += static_cast<int>(bin.items.size());
                    g_near_fading += static_cast<int>(bin.items.size());
                }
        }
        if (g_far_enabled && g_far_pass) {
            DAUNTLESS_FRAME_SCOPE("space.far.impostors");
            g_far_pass->render_impostors(g_far_out.impostors, cam, *g_pipeline, g_lighting,
                                         ambient_scale, rim);
        }
        // Hull interior under the plating tear: stencil-marks where the hull is
        // cut through and draws the deck-and-room interior there. One marking
        // draw plus one interior draw per hull that can tear; nothing
        // otherwise. Both are issued inside this scope, so the marking draw's
        // cost is part of space.hull_interior, not space.opaque.
        if (g_submitter && g_fill_cache) {
            DAUNTLESS_FRAME_SCOPE("space.hull_interior");
            g_submitter->submit_plating_interior(g_world, cam, *g_pipeline, lookup,
                                                 g_fill_cache.get(), g_lighting,
                                                 ambient_scale, g_decal_game_time);
        }
        // Far + minor specks in ONE instanced draw, after every opaque writer
        // (hull, minors, impostors, hull interior) so they depth-test against all of
        // it. render_specks leaves depth test/writes on, cull on, blend off --
        // the state space.shield's submit sets up from anyway.
        if (g_far_enabled && g_far_pass) {
            DAUNTLESS_FRAME_SCOPE("space.far.specks");
            g_far_speck_staging.clear();
            g_far_speck_staging.insert(g_far_speck_staging.end(),
                                       g_far_out.specks.begin(), g_far_out.specks.end());
            g_far_speck_staging.insert(g_far_speck_staging.end(),
                                       g_minor_specks.begin(), g_minor_specks.end());
            g_far_pass->render_specks(g_far_speck_staging, cam, *g_pipeline, g_lighting,
                                      ambient_scale, g_far_field.dials().speck_gain,
                                      target_w, static_cast<int>(target_h));
            g_far_specks += static_cast<int>(g_far_speck_staging.size());
        }
        // Puffs: soft lit billboards, depth-tested in the MSAA pass so
        // a hull in front antialiases against them like any geometry.
        if (g_far_enabled && g_far_pass && g_rock_puffs_enabled) {
            DAUNTLESS_FRAME_SCOPE("rock.puffs.draw");
            if (g_puff_field.take_dirty()) g_far_pass->upload_rock_puffs(g_puff_field.instances());
            const glm::vec3 offset = glm::vec3(g_puff_field.origin_sys() -
                                               (g_world.render_origin() + g_far_field.anchor()));
            g_far_pass->render_rock_puffs(offset, g_puff_field.dials(), cam, *g_pipeline,
                                          g_lighting, ambient_scale);
            g_rock_puffs_drawn += g_far_pass->rock_puff_count();
        }
        // Speck band: one instanced draw, radius + alpha on the GPU.
        // Phase 1, after every opaque writer AND the puffs: a speck writes no
        // depth, so drawn first every puff blended over it, nearer or not.
        if (g_far_enabled && g_far_pass && g_rock_specks_enabled && !g_speck_band.hidden()) {
            DAUNTLESS_FRAME_SCOPE("rock.specks.draw");
            if (g_speck_band.version() != g_speck_uploaded_version) {
                g_far_pass->upload_rock_specks(g_speck_band.instances());
                g_speck_uploaded_version = g_speck_band.version();
            }
            renderer::FarPass::RockSpeckDraw d;
            d.offset = glm::vec3(g_speck_band.origin_sys() -
                                 (g_world.render_origin() + g_far_field.anchor()));
            d.in_gu = g_near_field.effective_dials().large.billboard_gu;
            d.in_fade_gu = g_near_field.effective_dials().fade_gu;
            const auto& sd = g_speck_band.dials();
            d.out_gu = sd.out_gu;
            d.out_fade_gu = sd.out_fade_gu;
            d.keep_d0_gu = renderer::rockfield::speck_keep_d0(sd, d.in_gu, d.in_fade_gu);
            d.keep_band = sd.keep_band;
            d.keep_power = sd.keep_power;
            d.gain = sd.gain;
            g_far_pass->render_rock_specks(d, cam, *g_pipeline, g_lighting, ambient_scale,
                                           g_far_field.dials().speck_gain,
                                           target_w, static_cast<int>(target_h));
            g_rock_specks_drawn += g_far_pass->rock_speck_count();
        }
        if (g_far_pass) g_far_draw_calls += g_far_pass->last_draw_calls();
        {
            // Blended (NiAlphaProperty) shapes, after every solid writer.
            DAUNTLESS_FRAME_SCOPE("space.blended");
            g_submitter->submit_blended_in_pass(
                g_world, cam, *g_pipeline, lookup, g_lighting,
                scenegraph::Pass::Space, g_decal_game_time,
                ambient_scale, dyn_lights, &g_suns, g_planet_detail.get());
        }
        if (g_shield_pass) {
            DAUNTLESS_FRAME_SCOPE("space.shield");
            g_shield_pass->submit(g_world, cam, *g_pipeline, now, lookup);
        }
    };

    // PHASE 2 — everything transparent, additive, or reading the scene back,
    // rendered into `target` whose color/depth textures and viewport dims
    // (vw, vh) drive the framebuffer-coupled passes.
    //
    // ALWAYS single-sample, and that is a hard constraint rather than a
    // preference: nebula_volumetric samples target.depth_texture() to
    // terminate its raymarch, and both nebula_godray and cloak_pass sample
    // target.color_texture() as u_scene while drawing into that same target.
    // Those reads need a resolved, sampleable surface — a multisample
    // renderbuffer cannot be sampled by an ordinary sampler2D at all.
    //
    // The viewscreen RTT renders every pass the main view does — dust
    // (camera-anchored smear, keyed off for_viewscreen so the cockpit isn't
    // smeared except during warp streaking), nebulae, godrays, lens flares,
    // hull discharges, shockwaves, particles, and cloak refraction — so the
    // bridge viewscreen matches the exterior view.
    auto render_space_vfx = [&](const scenegraph::Camera& cam,
                                bool for_viewscreen,
                                renderer::HdrTarget& target,
                                int vw, int vh, float ambient_scale) {
        target.bind();
        // Planet atmosphere shells: first in phase 2, additive, depth test
        // off, the march ended by this target's resolved depth (plan
        // deviation D1). Draws nothing -- and touches no GL state -- unless
        // an instance has an enabled atmosphere on a sphere-mapped model.
        if (g_atmosphere_pass) {
            DAUNTLESS_FRAME_SCOPE("space.atmosphere");
            g_atmosphere_pass->render(g_world, cam, *g_pipeline, lookup, g_lighting,
                                      g_suns, target.depth_texture(),
                                      target.width(), target.height());   // gl_FragCoord space
        }
        // Dust is normally skipped on the viewscreen RTT (a camera-anchored
        // cockpit smear), but the WARP STREAK lives in this pass — so during
        // warp (streak > 0) we DO render it onto the viewscreen so the bridge
        // crew see the streaks too. Safe re: the dust pass's cross-frame state
        // (prev_eye_/warp_drift_phase_): the main and viewscreen render_space
        // calls are mutually exclusive per frame (main only when !bridge_active,
        // viewscreen only when bridge_active), so the state advances exactly
        // once per frame either way, and the viewscreen reuses g_camera's eye.
        const bool warp_streaking =
            dauntless_warp_vfx::streak_intensity() > 0.0f;
        if (g_dust_pass && (!for_viewscreen || warp_streaking)) {
            DAUNTLESS_FRAME_SCOPE("space.dust");
            g_dust_pass->render(cam, dt, *g_pipeline, g_suns, g_dust_planets,
                                dauntless_warp_vfx::streak_intensity(),
                                dauntless_warp_vfx::travel_dir(),
                                g_world.render_origin(),
                                dauntless_dash_vfx::intensity(),
                                g_dust_profile);
        }
        // Rock fade (2026-10-03): the near impostors fading in from
        // (or out to) nothing, TRANSLUCENT, built for THIS camera by
        // render_space_geometry. Here in phase 2, into the resolved
        // single-sample target against its depth (depth test on, no depth
        // writes, premultiplied). Every phase-1 writer (hull, rocks, impostors, breach, specks,
        // shields) is underneath; dust (drawn above) is attenuated where a
        // fading rock lies behind it (accepted). No MSAA (accepted). The list
        // is already sorted far to near by its build. Leaves blending off,
        // depth test/writes on.
        if (g_far_enabled && g_far_pass) {
            DAUNTLESS_FRAME_SCOPE("rock.fade.draw");
            g_far_pass->reset_counts();
            const float rim = dauntless_rim::enabled()
                ? 0.1f * dauntless_rim::strength_scale() : 0.0f;   // as render_space_geometry
            g_far_pass->render_impostors_blended(g_near_out.billboards_fading, cam, *g_pipeline,
                                                 g_lighting, ambient_scale, rim);
            g_far_draw_calls += g_far_pass->last_draw_calls();
        }
        // System-scale nebula: follows the Volumetric Nebulae setting. With it
        // off (or no profile pushed) the legacy branch runs.
        const renderer::NebulaDrawPlan neb_plan = renderer::plan_nebula_draws(
            dauntless_volumetric_nebulae::enabled(),
            g_system_nebula_pass && g_system_nebula_pass->has_profile(),
            !g_nebulae.empty(), !g_nebula_wake.empty());
        if (neb_plan.system && g_system_nebula_pass) {
            DAUNTLESS_FRAME_SCOPE("space.system_nebula");
            const glm::mat4 inv_vp =
                glm::inverse(cam.proj_matrix() * cam.view_matrix());
            g_system_nebula_pass->render(
                cam, *g_pipeline, g_nebulae, g_lighting,
                target.color_texture(), target.depth_texture(),
                inv_vp, cam.eye, static_cast<float>(now),
                g_world.render_origin());
        } else if (neb_plan.legacy) {
            DAUNTLESS_FRAME_SCOPE("space.nebula");
            if (dauntless_volumetric_nebulae::enabled() && g_nebula_volumetric_pass) {
                // VOLUMETRIC (Modern VFX): raymarch the fbm field, blended
                // into the HDR target, occluded by the scene depth texture.
                const glm::mat4 inv_vp =
                    glm::inverse(cam.proj_matrix() * cam.view_matrix());
                g_nebula_volumetric_pass->render(
                    cam, *g_pipeline, g_nebulae, g_lighting,
                    target.color_texture(), target.depth_texture(),
                    inv_vp, cam.eye, static_cast<float>(now),
                    g_world.render_origin());
            } else if (g_nebula_pass) {
                g_nebula_pass->render(cam, *g_pipeline, g_nebulae,  // V1 faithful
                                      g_world.render_origin());
            }
        }
        // Decoupled additive wake trail (Plan B #1) -- drawn over whichever
        // cloud branch ran, so it survives under the system nebula pass too.
        if (neb_plan.wake && g_nebula_wake_pass)
            g_nebula_wake_pass->render(cam, *g_pipeline, g_nebula_wake,
                                       static_cast<float>(now));
        if (dauntless_nebula_lightning::enabled()
                && g_nebula_godray_pass && !g_nebula_godrays.empty())
            g_nebula_godray_pass->render(cam, *g_pipeline, g_nebula_godrays,
                                         target.color_texture(),
                                         target.depth_texture());
        if (g_lens_flare_pass) {
            DAUNTLESS_FRAME_SCOPE("space.lens_flare");
            g_lens_flare_pass->render(g_lens_flares, cam, *g_pipeline, vw, vh, now);
        }
        {
            DAUNTLESS_FRAME_SCOPE("space.weapons");
            if (g_torpedo_pass) g_torpedo_pass->render(g_torpedoes,    cam, *g_pipeline);
            if (g_phaser_pass)  g_phaser_pass ->render(g_phaser_beams, cam, *g_pipeline);
            if (g_phaser_pass)  g_phaser_pass ->render(g_tractor_beams, cam, *g_pipeline);
            if (g_hit_vfx_pass) g_hit_vfx_pass->render(g_hit_vfx, g_world, cam, *g_pipeline);
        }
        if (g_running_lights_enabled && g_running_light_pass && g_running_lights.size() > 0) {
            DAUNTLESS_FRAME_SCOPE("space.running_lights");
            const auto sprites = g_running_lights.build_sprites(
                g_world, g_decal_game_time, g_running_light_dials,
                cam.eye, cam.proj_matrix()[1][1], vh);
            g_running_light_pass->render(cam, *g_pipeline, sprites);
        }
        if (dauntless_nebula_lightning::enabled()
                && g_hull_discharge_pass && !g_hull_discharges.empty())
            g_hull_discharge_pass->render(cam, *g_pipeline, g_hull_discharges);
        if (g_shockwave_pass)
            g_shockwave_pass->render(cam, g_shockwaves, *g_pipeline);
        if (g_warp_in_flash_pass)
            g_warp_in_flash_pass->render(cam, g_warp_in_flashes,
                                         g_warp_in_flash_params, *g_pipeline);
        // Venting jets: build per-frame descriptors from active breach events
        // and append to a combined emitter list for the particle pass.
        // Never mutate g_particle_emitters in place (Python-owned).
        if (g_particle_pass) {
            DAUNTLESS_FRAME_SCOPE("space.particles");
            std::vector<renderer::ParticleEmitterDescriptor> all_emitters = g_particle_emitters;
            // Venting jets and debris for every instance with live breach
            // events; an instance with none builds nothing.
            g_world.for_each_visible_in_pass(
                scenegraph::Pass::Space,
                [&](const scenegraph::Instance& inst) {
                    if (inst.breach_events.count() == 0) return;
                    auto vent = renderer::build_venting_descriptors(
                        inst.breach_events, inst.id, g_decal_game_time,
                        inst.surface_is_rock);
                    all_emitters.insert(all_emitters.end(),
                                        vent.begin(), vent.end());
                    auto debris = renderer::build_debris_descriptors(
                        inst.breach_events, inst.id, g_decal_game_time,
                        inst.surface_is_rock);
                    all_emitters.insert(all_emitters.end(),
                                        debris.begin(), debris.end());
                });
            g_particle_pass->render(all_emitters, g_world, cam, *g_pipeline);
        }
        // Cloak refraction: bend + chromatically disperse the scene behind each
        // cloaking hull. Runs last (the target holds the fully lit scene and is
        // still bound). Now shared by both the main view and the viewscreen RTT.
        if (g_cloak_pass && !g_cloak_ships.empty()) {
            DAUNTLESS_FRAME_SCOPE("space.cloak");
            g_cloak_pass->render(g_cloak_ships, g_world, cam, *g_pipeline, lookup,
                                 static_cast<float>(now), g_lighting, ambient_scale,
                                 g_decal_game_time, g_world.render_origin());
        }
    };

    // ── Sun shadow map (depth-only pre-pass) ───────────────────────────────
    // Computed once per frame from the sun's POV, BEFORE any render_space call
    // (both the main view and the viewscreen RTT sample the same map). The box
    // is player-centered: there is no C++ "player ship" handle, so we use the
    // rim_eligible Space instance nearest the exterior camera's look-at point
    // (g_camera.target) — the same point the camera orbits the player ship —
    // as the player, and its model AABB radius (× instance scale, matching
    // get_instance_bounds) as the bound radius. compute_light_matrix clamps the
    // radius into [R_min, R_max] and pads the depth slab, so this is robust.
    //
    // OFF path: when dauntless_shadows::enabled() is false we touch no GL state
    // and only call set_active_shadow(..., false), which makes the opaque pass
    // (Task 6) a no-op — the production render path stays byte-identical.
    if (dauntless_shadows::enabled() && g_shadow_target) {
        // The focus: the hull nearest the camera target, its radius from the
        // per-model cache (an uncached compute_model_aabb here walked every
        // vertex of each nearer hull, every frame: ~3 ms at 17 ships, Debug).
        renderer::frame_timer().push("shadow.fit");
        const renderer::ShadowFocus sf =
            renderer::pick_shadow_focus(g_world, g_camera.target, lookup);
        renderer::frame_timer().pop();
        const scenegraph::Instance* player = sf.instance;
        const float player_radius_gu = sf.radius_gu;

        if (player != nullptr) {
            renderer::ShadowFitParams fp;  // defaults
            glm::vec3 light_dir = g_lighting.directional_dir_ws[0];
            renderer::ShadowLight sl = renderer::compute_light_matrix(
                glm::vec3(player->world[3]), player_radius_gu, light_dir, fp);

            DAUNTLESS_FRAME_SCOPE("shadow");
            GLint prev_fbo = 0;
            glGetIntegerv(GL_FRAMEBUFFER_BINDING, &prev_fbo);
            g_shadow_target->bind();   // sets the 2048² viewport
            glClear(GL_DEPTH_BUFFER_BIT);
            renderer::submit_shadow_depth(g_world, sl, *g_pipeline, lookup,
                                          &g_shadow_hull_stats);
            glBindFramebuffer(GL_FRAMEBUFFER, static_cast<GLuint>(prev_fbo));

            renderer::set_active_shadow(sl, g_shadow_target->depth_texture(), true);
        } else {
            renderer::set_active_shadow({}, 0, false);
        }
    } else {
        renderer::set_active_shadow({}, 0, false);
    }

    // ── Planet surface detail (spec 2026-10-08 §5.5) ───────────────────────
    // Top-level (GPU-timed), main camera only: pick the target planet and bake
    // this frame's budgeted strips BEFORE any space render samples them. Every
    // space render (main view, viewscreen RTT) samples the same clipmap; none
    // of them bakes. Skipped when no space scene is drawn at all.
    if (g_planet_detail && !viewer_mode && (!bridge_active || viewscreen_on)) {
        DAUNTLESS_FRAME_SCOPE("planet_detail");
        g_planet_detail->update(g_world, g_camera, fh, lookup);
    }

    // ── Bridge Lottie panels (spec 2026-10-28-bridge-lottie-panels §6-7) ────
    // Once per frame, before ANY bridge render (the viewscreen's comm set
    // below, the main bridge later): upload the frames the worker finished
    // and queue the next ones for the panels last frame drew. Never waits on
    // a raster; a bridge with no panel files does nothing here.
    if (g_bridge_pass) {
        DAUNTLESS_FRAME_SCOPE("bridge_lottie");
        g_bridge_pass->update_panels(g_bridge_quality);
    }

    // ── Viewscreen render-to-texture (bridge view, screen on) ──────────────
    // The forward space view (g_camera is already forward-from-ship in bridge
    // mode — see host_loop._compute_camera) renders into an offscreen HDR
    // target, which the bridge pass samples onto the viewscreen instance.
    if (viewscreen_on) {
        // The bridge viewscreen re-renders the whole space scene into an
        // offscreen target. Its children appear in the report with calls=2
        // whenever the exterior view is also drawing them.
        DAUNTLESS_FRAME_SCOPE("viewscreen.rtt");
        // Sized to the viewscreen's on-screen footprint (see
        // viewscreen_wanted_height); held while it is off screen.
        const int vs_h = g_viewscreen_rtt_sizer.update(
            viewscreen_wanted_height(fw, fh), now);
        const int vs_w = renderer::viewscreen_rtt::width_for_height(vs_h);
        g_viewscreen_hdr->resize(vs_w, vs_h);
        g_viewscreen_hdr->bind();
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
        if (g_comm_source.active && g_bridge_pass) {
            scenegraph::Camera ccam = g_comm_source.cam;
            ccam.aspect = static_cast<float>(vs_w)
                        / static_cast<float>(vs_h);
            g_bridge_pass->render(g_world, ccam, *g_pipeline, lookup,
                                  g_bridge_lighting, scenegraph::Pass::Comm,
                                  g_comm_source.set_id);
        } else if (g_scene_source.active) {
            scenegraph::Camera scam = g_scene_source.cam;
            scam.aspect = static_cast<float>(vs_w)
                        / static_cast<float>(vs_h);
            // The viewscreen RTT is deliberately never multisampled: it is a
            // small in-world surface where edge quality barely reads.
            const float vs_ambient = dauntless_filmic::ambient_scale();
            render_space_geometry(scam, g_viewscreen_hdr.get(), nullptr,
                                  vs_ambient, /*dyn_lights=*/nullptr);
            render_space_vfx(scam, /*for_viewscreen=*/true, *g_viewscreen_hdr,
                        vs_w, vs_h, vs_ambient);
        } else {
            scenegraph::Camera vcam = g_camera;
            vcam.aspect = static_cast<float>(vs_w)
                        / static_cast<float>(vs_h);
            const float vs_ambient = dauntless_filmic::ambient_scale();
            render_space_geometry(vcam, g_viewscreen_hdr.get(), nullptr,
                                  vs_ambient, /*dyn_lights=*/nullptr);
            render_space_vfx(vcam, /*for_viewscreen=*/true, *g_viewscreen_hdr,
                        vs_w, vs_h, vs_ambient);
        }
        // Static/"snow" overlay over the feed (degraded-signal hail look).
        if (g_viewscreen_static.on && g_viewscreen_static_pass
                && g_viewscreen_static_pass->has_textures()) {
            g_viewscreen_static_pass->render(
                g_pipeline->viewscreen_static_shader(),
                g_viewscreen_static.intensity, now);
        }
        // Target readout (dot + name, detail line): scene (target) feed only,
        // over the static.
        // The space passes above may have changed the viewport; restore the RTT's.
        if (!g_comm_source.active && g_scene_source.active
                && g_viewscreen_bars.visible && g_viewscreen_bars_pass) {
            g_viewscreen_hdr->bind();
            glViewport(0, 0, vs_w, vs_h);
            g_viewscreen_bars_pass->ensure_font(renderer::project_asset_root());
            g_viewscreen_bars_pass->render(
                g_pipeline->viewscreen_bars_shader(), g_viewscreen_bars,
                vs_w, vs_h);
        }
        g_bridge_pass->set_viewscreen_texture(g_viewscreen_hdr->color_texture());
    } else if (g_bridge_pass) {
        // Off -> the bridge pass falls back to the SDK's SetOffTexture image
        // (the mission loading screen), or to the NIF material if none is set.
        g_bridge_pass->set_viewscreen_texture(0);
    }

    // ── Main HDR target ────────────────────────────────────────────────────
    {
        DAUNTLESS_FRAME_SCOPE("hdr.clear");
        // R11F_G11F_B10F (half the bandwidth) unless the dev nonfinite probe
        // runs: it reads opaque.frag's cause code from alpha and needs
        // negatives / -Inf, which R11F drops. The MSAA twin always matches,
        // because its resolve into g_hdr_target is a same-format blit; a toggle
        // reallocates both at the next resize.
        const renderer::HdrColorFormat scene_fmt =
            g_nfprobe_enabled ? renderer::HdrColorFormat::Rgba16f
                              : renderer::HdrColorFormat::R11g11b10f;
        g_hdr_target->set_color_format(scene_fmt);
        g_msaa_target->set_color_format(scene_fmt);
        g_hdr_target->resize(fw, fh);
        g_hdr_target->bind();   // sets viewport to fw x fh
        if (viewer_mode) {
            glClearColor(g_hologram_bg.r, g_hologram_bg.g, g_hologram_bg.b, 1.0f);
        } else {
            glClearColor(0.05f, 0.07f, 0.10f, 1.0f);
        }
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
    }
    if (fh > 0) g_camera.aspect = static_cast<float>(fw) / static_cast<float>(fh);

    // Space scene goes to the main view only outside bridge view (in bridge
    // view it went to the RTT above, or nowhere when the screen is off — the
    // bridge pass fills the screen either way). This also retires the old
    // "wasted space render in bridge mode".
    if (!viewer_mode && !bridge_active) {
        DAUNTLESS_FRAME_SCOPE("space");
        const float ex_ambient = dauntless_filmic::ambient_scale();

        // MSAA path: the depth-writing geometry renders multisampled, then
        // resolves colour+depth into g_hdr_target so every VFX pass and the
        // whole post chain receive exactly the single-sample textures they
        // already expect. Nothing downstream of the resolve is aware of MSAA.
        //
        // Falls through to the stock path whenever the requested count clamps
        // to 0, or the driver refused the allocation (!valid()) — we never
        // trust RGBA16F / R11F_G11F_B10F multisample on the strength of the
        // spec alone.
        const int msaa = renderer::clamp_msaa_samples(
            g_msaa_samples, renderer::query_gl_caps());
        if (msaa >= 2) g_msaa_target->resize(fw, fh, msaa);
        if (msaa >= 2 && g_msaa_target->valid()) {
            // The multisample target is a DIFFERENT buffer from g_hdr_target
            // and does not inherit the clear applied to it above; without this
            // it would carry the previous frame's colour and a stale depth
            // buffer. glClearColor is still set from that block and nothing
            // between here and there touches it, so the two match by
            // construction rather than by a duplicated literal.
            g_msaa_target->bind();
            glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
            render_space_geometry(g_camera, nullptr, g_msaa_target.get(),
                                  ex_ambient, &g_dynamic_lights);
            g_msaa_target->resolve_to(*g_hdr_target);
            // resolve_to leaves the READ/DRAW bindings split; the VFX phase
            // re-binds g_hdr_target as GL_FRAMEBUFFER before it draws.
        } else {
            render_space_geometry(g_camera, g_hdr_target.get(), nullptr,
                                  ex_ambient, &g_dynamic_lights);
        }
        render_space_vfx(g_camera, /*for_viewscreen=*/false, *g_hdr_target,
                         fw, fh, ex_ambient);
    }

    if (g_hologram_ship.active) {
        DAUNTLESS_FRAME_SCOPE("hologram");
        if (g_spv_hull_mode && g_submitter) {
            // Hull-texture mode: draw just the inspected ship through the full
            // opaque path (real textures + system lighting) on the isolated
            // solid background. The space scene is skipped in viewer_mode, so
            // this single-instance draw is the only hull render.
            g_submitter->submit_opaque_instance(
                g_world, g_hologram_ship.instance, g_camera, *g_pipeline, lookup,
                g_lighting, g_decal_game_time, &g_dynamic_lights);
        } else if (g_hologram_pass) {
            g_hologram_pass->render(g_hologram_ship, g_world, g_camera,
                                    *g_pipeline, lookup);
        }
    }
    if (viewer_mode && g_hologram_ship.active && g_running_lights_enabled
            && g_running_light_pass) {
        // The viewer freezes the sim, so blink on wall-clock time. Lights are
        // forced fully on (no power-plant state in the viewer). The hologram
        // pass writes no depth: in hull mode the opaque hull did, so keep the
        // pass's depth test; otherwise test nothing (like the pins).
        static const auto t0 = std::chrono::steady_clock::now();
        const float t = std::chrono::duration<float>(
            std::chrono::steady_clock::now() - t0).count();
        const auto sprites = g_running_lights.build_sprites_for(
            g_hologram_ship.instance, g_world, t, g_running_light_dials,
            g_camera.eye, g_camera.proj_matrix()[1][1], fh, 1.0f);
        g_running_light_pass->render(g_camera, *g_pipeline, sprites,
                                     /*depth_test=*/g_spv_hull_mode);
    }
    if (viewer_mode && g_phaser_pass && !g_spv_overlay_beams.empty())
        g_phaser_pass->render(g_spv_overlay_beams, g_camera, *g_pipeline,
                              /*depth_test=*/false);
    if (viewer_mode && g_debug_volume_pass && !g_debug_cylinders.empty())
        g_debug_volume_pass->render(g_debug_cylinders, g_camera);
    if (viewer_mode && g_debug_volume_pass && !g_debug_boxes.empty())
        g_debug_volume_pass->render(g_debug_boxes, g_camera);
    if (viewer_mode && g_debug_volume_pass && !g_debug_spheres.empty())
        g_debug_volume_pass->render(g_debug_spheres, g_camera);
    if (viewer_mode && g_debug_volume_pass && !g_debug_cones.empty())
        g_debug_volume_pass->render(g_debug_cones, g_camera);
    if (viewer_mode && g_gizmo_pass && g_transform_gizmo.length > 0.0f)
        g_gizmo_pass->render(g_transform_gizmo, g_camera);
    if (g_subsystem_pin_pass && !g_subsystem_pins.empty()) {
        DAUNTLESS_FRAME_SCOPE("pins");
        // Device-pixel ratio = framebuffer / logical window height, so pins
        // keep a constant apparent size on HiDPI/Retina displays.
        int fb_w = 0, fb_h = 0, win_w = 0, win_h = 0;
        g_window->framebuffer_size(&fb_w, &fb_h);
        g_window->window_size(&win_w, &win_h);
        const float dsf = (win_h > 0) ? static_cast<float>(fb_h) / static_cast<float>(win_h) : 1.0f;
        g_subsystem_pin_pass->render(g_subsystem_pins, g_camera, *g_pipeline, dsf);
    }
    if (g_target_reticle_pass && g_target_reticle.visible) {
        DAUNTLESS_FRAME_SCOPE("reticle");
        // Same device-pixel ratio the subsystem pins use, so the reticule
        // keeps a constant apparent size on HiDPI/Retina displays.
        int fb_w = 0, fb_h = 0, win_w = 0, win_h = 0;
        g_window->framebuffer_size(&fb_w, &fb_h);
        g_window->window_size(&win_w, &win_h);
        const float dsf = (win_h > 0) ? static_cast<float>(fb_h) / static_cast<float>(win_h) : 1.0f;
        g_target_reticle_pass->render(g_target_reticle, g_camera, *g_pipeline, dsf);
    }

    // ── Bridge pass ──────────────────────────────────────────────────────
    // Renders bridge-tagged instances with the bridge camera, after a
    // color + depth clear so the bridge geometry overlays the space
    // scene cleanly (without the space pass's color leaking through any
    // gaps in the bridge interior). In bridge mode the main-target space
    // render is now skipped entirely (see the `!bridge_active` guard
    // above); the forward space view instead renders into the viewscreen
    // RTT and the bridge pass samples it onto the viewscreen instance.
    if (bridge_active) {
        DAUNTLESS_FRAME_SCOPE("bridge");
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
        if (fh > 0) g_bridge_camera.aspect = static_cast<float>(fw) / static_cast<float>(fh);
        // Warp boom flash on the bridge is confined to the viewscreen feed (the
        // surrounding interior must not flash); the main resolve-pass flash is
        // suppressed below when bridge_active. 0 when not warping.
        g_bridge_pass->set_viewscreen_flash(dauntless_warp_vfx::flash_intensity());
        // The alert-level ambient scale applies to the interior render only;
        // the comm-set RTT above uses the unscaled g_bridge_lighting so the viewscreen
        // feed's brightness stays constant across alert levels.
        // UNSCALED: the pass applies the alert scale to the main view itself
        // (set_alert_ambient_scale), so its probe captures stay unscaled.
        g_bridge_pass->render(g_world, g_bridge_camera, *g_pipeline,
                              lookup, g_bridge_lighting);
    }

    // ── Non-finite probe (developer diagnostic) ────────────────────────────
    // Runs BEFORE the bloom chain, and that ordering is the whole point.
    // bloom_prefilter.frag now sanitises its input, so a NaN/Inf in the HDR
    // target leaves no trace downstream — the black rectangles it used to
    // produce are exactly what we fixed. Watching the HDR target keeps the
    // SOURCE observable after its symptom is gone. See nonfinite_probe.h.
    if (g_nfprobe_enabled && g_nonfinite_probe) {
        DAUNTLESS_FRAME_SCOPE("nfprobe");
        const auto& probe = g_nonfinite_probe->run(g_hdr_target->color_texture(),
                                                    fw, fh);
        ++g_nfprobe_frames;
        if (probe.any) {
            ++g_nfprobe_hits;
            g_nfprobe_last_cells.clear();
            constexpr int GW = renderer::NonfiniteProbe::kGridW;
            constexpr int GH = renderer::NonfiniteProbe::kGridH;
            for (int y = 0; y < GH; ++y) {
                for (int x = 0; x < GW; ++x) {
                    if (probe.grid[static_cast<std::size_t>(y) * GW + x])
                        g_nfprobe_last_cells.emplace_back(x, y);
                }
            }
            // Cell coords are bottom-left origin; report the first hit in
            // pixels too, so it can be matched against what was on screen.
            const int cx = g_nfprobe_last_cells.front().first;
            const int cy = g_nfprobe_last_cells.front().second;
            const int code = probe.max_code;
            const int n_names = static_cast<int>(
                sizeof(kNanCauseNames) / sizeof(kNanCauseNames[0]));
            // Code 1 also means "flagged, cause not recorded" -- alpha's normal
            // value. Only claim a cause when the shader-side debug was on AND
            // the writer emitted a real code.
            const char* cause =
                (!dauntless_nan_debug::enabled() || code <= 0)
                    ? "unknown (shader cause-probe off)"
                : (code < n_names) ? kNanCauseNames[code]
                                   : "unrecognised code (non-opaque pass?)";
            std::fprintf(stderr,
                "[nonfinite] frame %lld: %d/%d cells; first cell (%d,%d) "
                "~= pixels x[%d..%d] y[%d..%d] (bottom-left origin); "
                "cause=%d %s\n",
                g_nfprobe_frames, probe.flagged_cells, GW * GH, cx, cy,
                cx * fw / GW, (cx + 1) * fw / GW,
                cy * fh / GH, (cy + 1) * fh / GH,
                code, cause);
            g_nfprobe_dump_pending =
                !g_nfprobe_dump_dir.empty() && g_nfprobe_dumps < g_nfprobe_max_dumps;
        }
    }

    const bool exterior = !viewer_mode && !bridge_active;

    // Depth of field. Runs in HDR BEFORE bloom, which is the whole point: a
    // defocused nav light has to still be bright when it spreads, or it reads
    // as a grey smudge rather than bokeh. Physically it is also the right
    // order -- lens defocus happens before the sensor.
    //
    // Skipped entirely unless a subject is actually focused (blend > 0), so
    // the default deep-focus frame is byte-identical to the pre-DOF renderer:
    // bloom and resolve read g_hdr_target exactly as they always did.
    std::uint32_t scene_tex = g_hdr_target->color_texture();
    const bool dof_on = dauntless_dof::enabled()
                        && dauntless_dof::params().blend > 0.0f
                        && exterior
                        && g_dof_pass && g_dof_target;
    if (dof_on) {
        DAUNTLESS_FRAME_SCOPE("dof");
        g_dof_target->resize(fw, fh);
        g_dof_pass->draw(g_hdr_target->color_texture(),
                         g_hdr_target->depth_texture(),
                         g_dof_target->fbo(), fw, fh,
                         g_camera.near, g_camera.far,
                         dauntless_dof::params());
        scene_tex = g_dof_target->color_texture();
    }

    // Compute bloom from the HDR target while the HDR FBO is still in use.
    // bloom_tex is set to the HDR color texture as a harmless dummy when HDR is
    // off — the resolve's OFF branch never samples u_bloom.
    std::uint32_t bloom_tex = scene_tex;
    if (dauntless_hdr::enabled()) {
        DAUNTLESS_FRAME_SCOPE("bloom");
        bloom_tex = g_bloom_pass->render(scene_tex, fw, fh);
    }

    // Resolve the HDR target, then run any active optional LDR post passes
    // (SMAA -> motion blur -> filmic) as a 2-target ping-pong, the last writing
    // the backbuffer. With none active, resolve writes straight to the
    // backbuffer (unchanged, zero-added-cost path). CEF composite + swap run
    // after this so the overlay composites on top of the resolved 3D scene.
    const bool aa_on    = g_smaa_enabled;
    const bool filmic_on = dauntless_filmic::enabled() && exterior;
    bool mblur_on  = dauntless_motion_blur::enabled() && exterior
                     && g_have_prev_viewproj;
    // Current-camera matrices for the blur, shared by the skip test and the
    // pass lambda below. Last frame's matrix was in last frame's render
    // space; the origin followed the camera since (render_origin.h).
    glm::mat4 mb_inv_proj{1.0f}, mb_prev{1.0f};
    glm::mat3 mb_cam_rot{1.0f};
    glm::vec3 mb_cam_pos{0.0f};
    float mb_shutter = 1.0f;
    if (mblur_on) {
        mb_inv_proj = glm::inverse(g_camera.proj_matrix());
        mb_cam_rot  = glm::mat3(glm::inverse(g_camera.view_matrix()));
        mb_cam_pos  = g_camera.eye;
        mb_prev     = renderer::render_origin::rebase_prev_viewproj(
            g_prev_viewproj, g_prev_viewproj_origin, g_world.render_origin());
        // Shutter: frame-rate normalised and faded out by the dash intensity
        // (renderer/motion_blur_shutter.h documents both). `dt` is the
        // wall-clock frame time already computed at the top of frame().
        mb_shutter = renderer::motion_blur_shutter(
            dt, kMotionBlurRefDt, dauntless_dash_vfx::intensity());
        // Skip the pass when the reprojection moves under half a pixel.
        // g_prev_viewproj still updates every frame below.
        mblur_on = renderer::motion_blur_max_px(
                       mb_inv_proj, mb_cam_rot, mb_cam_pos, mb_prev,
                       mb_shutter, fw, fh) >= renderer::kMotionBlurSkipPx;
    }

    // Optional LDR post passes run, in order, after the HDR resolve:
    //   SMAA -> motion blur -> filmic.
    // Ping-pong between two LDR targets; the LAST active pass writes the
    // backbuffer. With none active, resolve writes straight to the backbuffer
    // (the original zero-cost path, byte-identical).
    const bool any_post = aa_on || mblur_on || filmic_on;

    // Image-based ("modern") lens flare: generate a half-res flare texture from
    // the bloom bright-buffer and composite it in the resolve. Exterior-only
    // (no flares on the bridge interior), and only when HDR + the toggle are on
    // (the toggle also suppresses the classic billboard flares in host_loop).
    std::uint32_t lens_flare_tex = scene_tex;  // dummy when off
    float lens_flare_strength = 0.0f;
    if (dauntless_hdr::enabled() && dauntless_hdr_lens_flare::enabled()
            && exterior && g_lens_flare_hdr_pass) {
        DAUNTLESS_FRAME_SCOPE("lens_flare");
        lens_flare_tex = g_lens_flare_hdr_pass->render(
            bloom_tex, g_bloom_pass ? g_bloom_pass->coarsest_texture() : 0u,
            fw, fh);
        // additive flare intensity (0.15 -20% -10%), times the Camera
        // Realism level's scale (Medium 0.5, High 1.0).
        lens_flare_strength = 0.108f * dauntless_hdr_lens_flare::strength_scale();
    }

    if (any_post) { g_ldr_target->resize(fw, fh); g_ldr_target->bind(); }
    else { glBindFramebuffer(GL_FRAMEBUFFER, 0); glViewport(0, 0, fw, fh); }
    g_resolve_pass->set_hdr_enabled(dauntless_hdr::enabled());
    g_resolve_pass->set_lens_flare_strength(lens_flare_strength);
    // On the bridge the warp flash is confined to the viewscreen feed (applied
    // in the bridge pass); suppress it on the main resolve so the interior
    // doesn't white out. Exterior view keeps the full-screen flash.
    g_resolve_pass->set_warp_flash(
        bridge_active ? 0.0f : dauntless_warp_vfx::flash_intensity());
    {
        DAUNTLESS_FRAME_SCOPE("resolve");
        g_resolve_pass->draw(scene_tex, bloom_tex, lens_flare_tex);
    }

    if (any_post) {
        DAUNTLESS_FRAME_SCOPE("post");
        g_ldr_target2->resize(fw, fh);

        // Active optional passes as uniform (src_tex, dst_fbo) callables.
        std::vector<std::function<void(std::uint32_t, std::uint32_t)>> passes;
        if (aa_on)
            passes.emplace_back([&](std::uint32_t s, std::uint32_t d) {
                g_smaa_pass->draw(s, d, fw, fh);
            });
        if (mblur_on) {
            const glm::mat4 inv_proj = mb_inv_proj;
            const glm::mat3 cam_rot  = mb_cam_rot;
            const glm::vec3 cam_pos  = mb_cam_pos;
            const glm::mat4 prev     = mb_prev;
            const float shutter      = mb_shutter;
            passes.emplace_back([inv_proj, cam_rot, cam_pos, prev, fw, fh, shutter]
                                (std::uint32_t s, std::uint32_t d) {
                g_motion_blur_pass->draw(s, d, fw, fh, inv_proj, cam_rot,
                                         cam_pos, prev, shutter);
            });
        }
        if (filmic_on)
            passes.emplace_back([&](std::uint32_t s, std::uint32_t d) {
                g_filmic_pass->draw(s, d, fw, fh, static_cast<float>(now));
            });

        // resolve wrote into target[0]; ping-pong to target[1], alternating.
        renderer::LdrTarget* targets[2] = { g_ldr_target.get(), g_ldr_target2.get() };
        std::uint32_t cur_tex = targets[0]->color_texture();
        int dst_idx = 1;
        for (std::size_t i = 0; i < passes.size(); ++i) {
            const bool last = (i + 1 == passes.size());
            const std::uint32_t dst_fbo = last ? 0u : targets[dst_idx]->fbo();
            passes[i](cur_tex, dst_fbo);
            if (!last) { cur_tex = targets[dst_idx]->color_texture(); dst_idx ^= 1; }
        }
    }

    // Cutscene letterbox — the final image is now in FBO 0 whether or not the
    // post chain ran. Draw the bars over the scene but BEFORE the CEF
    // composite below, so every UI element (subtitles, crew menus, info boxes,
    // pause menu) lands on top of them. No-op outside a cutscene.
    //
    // Skipped in viewer_mode: the Ship Property Viewer owns the whole frame
    // (it already skips the space scene AND the bridge pass above), and the
    // bars are scene framing, not a UI overlay -- the SPV can be opened from
    // the pause menu mid-cutscene (ESC freezes _player_dt at 0, which holds
    // the animator's last value), and without this gate the frozen bars sit
    // over the hologram and its subsystem pins. This is NOT the same as the
    // "unconditional, not view-gated" rule from the design spec, which is
    // about bridge-vs-exterior view (BC letterboxes bridge cutscenes too,
    // and that must keep working) -- viewer_mode isn't a view, it's a
    // separate full-frame override that pre-empts the space scene entirely.
    if (!viewer_mode) {
        DAUNTLESS_FRAME_SCOPE("letterbox");
        renderer::letterbox::draw(fw, fh);
    }

    // ── Helm -> Set Course star map ──────────────────────────────────────
    // Slot matters: AFTER the post chain has resolved into FBO 0 (so the map
    // is not tonemapped along with the scene) and BEFORE ui_cef::composite()
    // (so the modal's chrome, labels and buttons land on top of it). It draws
    // into a scissored sub-rect, leaving the live scene visible around the
    // modal, and saves/restores viewport + scissor itself.
    if (g_starmap_pass && g_starmap_scene.enabled) {
        DAUNTLESS_FRAME_SCOPE("starmap");
        // Bind FBO 0 explicitly, as letterbox::draw does for itself: the post
        // chain does land here, but viewer_mode skips the letterbox draw, so
        // this slot must not inherit its framebuffer from a neighbour.
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        int fb_w = 0, fb_h = 0, win_w = 0, win_h = 0;
        g_window->framebuffer_size(&fb_w, &fb_h);
        g_window->window_size(&win_w, &win_h);
        const float dsf = (win_h > 0) ? static_cast<float>(fb_h) / static_cast<float>(win_h) : 1.0f;
        g_starmap_pass->render(g_starmap_scene, g_starmap_camera, *g_pipeline, dsf);
    }

    // Cache this exterior frame's view-projection for next frame's motion blur.
    // Non-exterior frames invalidate it so re-entering the exterior view skips
    // one frame of blur instead of smearing across the transition.
    if (exterior) {
        g_prev_viewproj = g_camera.proj_matrix() * g_camera.view_matrix();
        g_prev_viewproj_origin = g_world.render_origin();
        g_have_prev_viewproj = true;
    } else {
        g_have_prev_viewproj = false;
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
        g_window->poll_events();
    }

#ifdef DAUNTLESS_ENABLE_CEF
    // Pump CEF's message loop (may deliver OnPaint synchronously into
    // g_client), then composite the latest bitmap over the 3D scene with
    // premultiplied-alpha blend. Runs AFTER poll_events to avoid stealing
    // keyboard events from GLFW (see comment above poll_events).
    {
        DAUNTLESS_FRAME_SCOPE("cef.pump");
        dauntless::ui_cef::pump();
    }
    {
        // By default (`on_paint`) the composite uploads only on frames CEF
        // repainted, and then only CEF's dirty rects (cef_dirty_rects.h; a
        // size change or a mostly-dirty surface uploads whole). No PBO.
        // DAUNTLESS_CEF_UPLOAD=always restores the old whole-surface upload
        // every frame (~14.7 MB of glTexSubImage2D at 2560x1440 BGRA). Upload
        // and draw are timed separately (docs/reference/engine/
        // perf-register.md, A-1 and P-10).
        DAUNTLESS_FRAME_SCOPE("cef.composite");
        {
            DAUNTLESS_FRAME_SCOPE("cef.upload");
            dauntless::ui_cef::composite_upload();
        }
        {
            DAUNTLESS_FRAME_SCOPE("cef.draw");
            dauntless::ui_cef::composite_draw();
        }
    }
#endif

    // Serviced here, not at probe time: the artefact only exists once the
    // resolve + post chain + UI have composited into the back buffer, and this
    // is the last moment before it is presented and lost.
    if (g_nfprobe_dump_pending) {
        g_nfprobe_dump_pending = false;
        char name[128];
        std::snprintf(name, sizeof(name), "/nonfinite_%04d_frame%lld.png",
                      g_nfprobe_dumps, g_nfprobe_frames);
        const std::string path = g_nfprobe_dump_dir + name;
        if (dauntless::dump_default_framebuffer_png(path, fw, fh)) {
            ++g_nfprobe_dumps;
            std::fprintf(stderr, "[nonfinite] wrote %s\n", path.c_str());
            if (g_nfprobe_dumps >= g_nfprobe_max_dumps) {
                std::fprintf(stderr,
                    "[nonfinite] dump cap (%d) reached; still counting hits\n",
                    g_nfprobe_max_dumps);
            }
        } else {
            std::fprintf(stderr, "[nonfinite] FAILED to write %s\n", path.c_str());
        }
    }

    // A requested frame PNG (request_frame_png): the finished frame, overlay
    // included, read from the back buffer before the swap makes it undefined.
    if (!g_frame_png_path.empty()) {
        if (dauntless::dump_default_framebuffer_png(g_frame_png_path, fw, fh))
            std::fprintf(stderr, "[frame-png] wrote %s (%dx%d)\n",
                         g_frame_png_path.c_str(), fw, fh);
        else
            std::fprintf(stderr, "[frame-png] FAILED to write %s\n",
                         g_frame_png_path.c_str());
        g_frame_png_path.clear();
    }

    {
        // Under vsync (glfwSwapInterval(1)) this scope IS the wait for the
        // next refresh. A large `present` with small siblings means the frame
        // finished early and blocked — not that presenting is slow.
        DAUNTLESS_FRAME_SCOPE("present");
        g_window->swap_buffers();
    }

    renderer::frame_timer().end_frame();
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
    const auto& rec = inst.hull_damage.records()[static_cast<std::size_t>(r.index)];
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
static void apply_glow_ops(const std::vector<dauntless::combat::GlowOp>& ops,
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
namespace rr = dauntless::host::render_roster;
namespace hm = dauntless::host::hide_mask;

// The render feed's Python reads (render_roster.h feeds): truthiness,
// `v in container`, and `mapping.get(key)` (null for absent or None; a dict
// read directly), each raising what Python would.
static bool feed_truthy(PyObject* o) {
    const int r = PyObject_IsTrue(o);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

static bool feed_contains(const py::handle& container, const py::handle& v) {
    const int r = PySequence_Contains(container.ptr(), v.ptr());
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

static py::object feed_get(const py::handle& mapping, const py::handle& key) {
    if (PyDict_Check(mapping.ptr())) {
        PyObject* v = PyDict_GetItemWithError(mapping.ptr(), key.ptr());
        if (v == nullptr) {
            if (PyErr_Occurred()) throw py::error_already_set();
            return py::object();
        }
        if (v == Py_None) return py::object();
        return py::reinterpret_borrow<py::object>(v);
    }
    py::object v = mapping.attr("get")(key);
    return v.is_none() ? py::object() : v;
}

// native_render_feed._feed_record (None in production): one kernel run's
// inputs and outputs, as the deleted row-taking bindings took and returned
// them (R1's observer).
static void feed_record(const py::object& record, const char* name,
                        const py::object& rows, const py::tuple& args,
                        const py::object& out) {
    record(py::str(name), rows, args, out);
}

static void apply_ship_ops(const std::vector<dauntless::combat::ShipOp>& ops,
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
static renderer::DynamicLightDescriptor dynamic_light_from_dict(const py::dict& d) {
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

// An articulation pose as Python's part_pose stores one: ((R row 0), (row
// 1), (row 2)), (tx, ty, tz)) -- what combat_art_poses / _transitions hand
// back for the owned pose state (Stage 3c Task 13).
static py::tuple art_pose_value(const dauntless::combat::RigPose& p) {
    return py::make_tuple(
        py::make_tuple(py::make_tuple(p.r[0], p.r[1], p.r[2]),
                       py::make_tuple(p.r[3], p.r[4], p.r[5]),
                       py::make_tuple(p.r[6], p.r[7], p.r[8])),
        py::make_tuple(p.t[0], p.t[1], p.t[2]));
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
py::object parse_set_camera_impl(const std::string& nif_abs_path) {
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

py::object set_smoothing_report_impl(const std::string& nif_abs_path,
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
py::object nif_shapes_impl(const std::string& nif_abs_path,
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

namespace {

// ── combat_k2_scan_rows ──────────────────────────────────────────────────────
// The K2 driver's per-ship read before begin (native_combat._k2_ship_handles),
// a C loop: it runs every tick over every ship. It reads each ship's row
// handle from its native base (native_base.h; C runtime phase 2 Task 5: it
// was the instance dict's "_nslot"). Returns each ship's handle when that
// is an Object handle (`(h >> kind_shift) == obj_kind`), else -1 (no row:
// the kernel refuses that ship, k2_beams.h). Nothing else is read: what the
// mirror cannot represent is the kernel's refusal, and a class override is
// not honoured (the Appc contract; Stage 3b deleted the "unclean" list and
// the k2_stock class flag, which nothing acted on).

// The object's instance dict, borrowed, or nullptr (no error set) when it
// has none: instance_dict.h (shared with the C method getters).
using dauntless::host::k2_dict_of;

PyObject* k2_scan_rows(PyObject* ships, PyObject* obj_kind,
                       PyObject* kind_shift) {
    PyObject* seq = PySequence_Fast(ships, "ships must be iterable");
    if (seq == nullptr) return nullptr;
    const long shift = PyLong_AsLong(kind_shift);
    if (shift == -1 && PyErr_Occurred()) {
        Py_DECREF(seq);
        return nullptr;
    }
    if (shift < 0 || shift > 63) {
        PyErr_SetString(PyExc_ValueError,
                        "combat_k2_scan_rows: kind_shift must be 0..63");
        Py_DECREF(seq);
        return nullptr;
    }
    const long long want = PyLong_AsLongLong(obj_kind);
    if (want == -1 && PyErr_Occurred()) {
        Py_DECREF(seq);
        return nullptr;
    }
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    PyObject* const* items = PySequence_Fast_ITEMS(seq);
    PyObject* handles = PyList_New(n);
    PyObject* none_ref = PyLong_FromLong(-1);
    bool failed = handles == nullptr || none_ref == nullptr;
    for (Py_ssize_t i = 0; i < n && !failed; ++i) {
        const std::int64_t h = dauntless::host::native_base::handle_of(items[i]);
        PyObject* v = nullptr;
        if (h >= 0 && (h >> shift) == want) {
            v = PyLong_FromLongLong(h);
            if (v == nullptr) {
                failed = true;
                break;
            }
        } else {
            v = Py_NewRef(none_ref);
        }
        PyList_SET_ITEM(handles, i, v);
    }
    Py_XDECREF(none_ref);
    Py_DECREF(seq);
    if (failed) {
        Py_XDECREF(handles);
        return nullptr;
    }
    return handles;
}

// The sets the collision step's frames table left out for an unresolved
// row frame, summed over its begins (combat_coll_frame_skips; Track A+B fix
// round 1, ruling AB-3). Main thread, GIL held.
std::uint64_t g_coll_frame_skips = 0;

// THE COLLISION STEP'S INPUTS (native App layer Stage 11+12 Task C1; spec
// 2026-11-20 §6.2 C1; our design): what combat_coll_begin reads besides its
// four scalars. Main thread, GIL held.
//  - the constants: the module constants native_collisions.constants()
//    names, pushed by coll_push_constants (native_collisions.push_constants
//    at import and after every setter), never per frame; begin before any
//    push raises;
//  - the roster: the (kind, key) list combat_coll_roster read (the
//    Collidables members with GetRadius() > 0.0, then the debris chunks in
//    their live order), held for the next begin, which consumes it (a begin
//    with no roster read raises: never a stale roster).
dauntless::combat::CollConstants g_coll_consts;
bool g_coll_consts_pushed = false;
std::vector<dauntless::combat::RosterEntry> g_coll_roster;
bool g_coll_roster_held = false;

// ── combat_step_scan ─────────────────────────────────────────────────────────
// The per-step scan K4 and K3 share (step_scan.h; spec 2026-11-01 §4.1),
// over the tick's Ships roster read (native App layer Stage 11+12 Task B2):
// no Python list. cb::gather_roster fills cb::step_scan().ships / .index
// from the held roster's handles, in roster order, each member's roster
// index (a member with no Object handle is left out: no_row, counted);
// cb::check_rows then checks the rows (and leaves out what it cannot
// represent). Returns ([set handle, ...], [ScanWhy name counted for the
// first time, ...]). RuntimeError when no roster is held (the driver,
// native_combat.step_scan, reads one first).
PyObject* step_scan_ships(long long obj_kind, int kind_shift) {
    namespace cb = dauntless::combat;
    cb::StepScan& s = cb::step_scan();
    if (!s.roster_held) {
        PyErr_SetString(PyExc_RuntimeError,
                        "combat_step_scan: no tick roster held "
                        "(native_combat.tick_ships reads it)");
        return nullptr;
    }
    s.begin();
    cb::gather_roster(s, obj_kind, kind_shift);
    cb::check_rows(cb::mirror(), s);
    PyObject* sets = PyList_New(static_cast<Py_ssize_t>(s.sets.size()));
    if (sets == nullptr) return nullptr;
    for (size_t i = 0; i < s.sets.size(); ++i) {
        PyObject* v = PyLong_FromLongLong(s.sets[i]);
        if (v == nullptr) {
            Py_DECREF(sets);
            return nullptr;
        }
        PyList_SET_ITEM(sets, static_cast<Py_ssize_t>(i), v);
    }
    PyObject* fresh = PyList_New(0);
    if (fresh == nullptr) {
        Py_DECREF(sets);
        return nullptr;
    }
    for (size_t i = 0; i < static_cast<size_t>(cb::ScanWhy::kCount); ++i) {
        if (!(s.fresh & (std::uint32_t{1} << i))) continue;
        PyObject* name =
            PyUnicode_FromString(cb::scan_why_name(static_cast<cb::ScanWhy>(i)));
        if (name == nullptr || PyList_Append(fresh, name) < 0) {
            Py_XDECREF(name);
            Py_DECREF(fresh);
            Py_DECREF(sets);
            return nullptr;
        }
        Py_DECREF(name);
    }
    s.fresh = 0;
    PyObject* result = PyTuple_Pack(2, sets, fresh);
    Py_DECREF(sets);
    Py_DECREF(fresh);
    return result;
}

// ── K2's post-walk delivery ──────────────────────────────────────────────
// True while combat_k2_next appends a record's queue entries: resolving
// their operands (combat_write_apply.h, WriteApplier::live) may run Python
// (a registry that is not an exact WeakValueDictionary is asked through
// `.get`), which must not reach combat_k2_next / _end / _abandon / _drain,
// which would step, free or drain the session under the append -- each
// throws instead (K0's delivery guard, k0_charging.h THE DELIVERY). Until
// Stage 3d this covered the damage pulses' write apply; the rows own those
// values now (spec 2026-11-14 §4.1), and the entry append is the delivery
// left.
bool& k2_delivering() {
    static bool delivering = false;
    return delivering;
}

// The (bank, target, bubble entry, trace tier) of each damage pulse the last
// combat_k2_next record carried (k2_beams.h THE DAMAGE PULSE;
// combat_k2_last_hits).
using K2LastHit = std::tuple<std::int64_t, std::int64_t, bool, int>;
std::vector<K2LastHit>& k2_last_hits() {
    static std::vector<K2LastHit> hits;
    return hits;
}

void k2_not_delivering(const char* call) {
    if (k2_delivering())
        throw std::runtime_error(
            std::string("combat K2: ") + call +
            " while a record's entries are being delivered (re-entered from "
            "the Python their resolution runs)");
}

// A drained rest's contact fields, from `bank` to `flush_dwell`
// (combat_k2_drain's layout); `vec` makes an xyz tuple. shields_block is
// None only when the kernel could not answer it (K2Rest).
template <class Vec>
void k2_contact_fields(py::list& items, const dauntless::combat::K2Contact& c,
                       const Vec& vec) {
    static constexpr const char* kTiers[] = {"mesh", "sphere", "fallback",
                                             "origin"};
    auto opt = [&vec](const std::optional<dauntless::combat::Vec3>& v) {
        return v ? py::object(vec(*v)) : py::object(py::none());
    };
    py::object shields = py::none();
    if (c.shields_block) shields = py::bool_(*c.shields_block);
    items.append(c.bank);
    items.append(c.target);
    items.append(c.ship);
    items.append(c.system);
    items.append(vec(c.emitter));
    items.append(vec(c.target_pos));
    items.append(c.dist);
    items.append(opt(c.aim_unit));
    items.append(vec(c.hit.point));
    items.append(opt(c.hit.normal));
    // THE BLOCKER: the impact point IS the bubble entry.
    items.append(c.point_is_bubble ? "bubble"
                                   : kTiers[static_cast<int>(c.hit.tier)]);
    items.append(opt(c.bubble));
    items.append(shields);
    items.append(c.flush_dwell);
}

// ── K2's presentation at the drain: k2_present.h (Stage 9+10 Task E1) ────
// Every drained rest is presented natively there (the shield splash, or the
// hull flash and sparks); combat_k2_counts reads its counts.

// Marks the delivery for its scope (cleared on a throw too).
struct K2Delivering {
    K2Delivering() { k2_delivering() = true; }
    ~K2Delivering() { k2_delivering() = false; }
    K2Delivering(const K2Delivering&) = delete;
    K2Delivering& operator=(const K2Delivering&) = delete;
};

}  // namespace

// Kernel `kernel`'s compute since the last take, then zeroed: the one
// read-and-reset, for combat_compute_take and the C kernel sessions'
// compute rows (Stage 5b; kernel_session.h). `kernel` 0 <= k <
// kComputeKernels (the caller checks).
namespace dauntless::host::kernel_session {
ComputeTaken compute_take(int kernel) {
    ComputeTimer& t = compute_timers()[static_cast<size_t>(kernel)];
    const ComputeTimer taken = t;
    t = ComputeTimer{};
    return {static_cast<double>(taken.ns) / 1e6, taken.calls};
}
}  // namespace dauntless::host::kernel_session

namespace {

using dauntless::host::kernel_session::ComputeTaken;
using dauntless::host::kernel_session::compute_take;

}  // namespace

// THE COLLISION WALK'S SEGMENT (Stage 11+12 Task C4, collision_stops.h): one
// segment of the pair walk up to the next stop, released (ComputeSite::
// Collisions, timer 12; C1's one release per segment, ruling 5). Its two
// callers: the C stop loop (collisions_run) and the combat_coll_next
// binding. (Declared in collision_stops.h, so defined outside this file's
// anonymous namespace, which is closed and reopened around it.)
namespace dauntless::host::collision_stops {
// THE "coll.snapshot" FAULT POINT (TEST ONLY; T20 slice 20-J): the collision
// step's snapshot probe (collision_step.h set_snapshot_probe), reached inside
// the snapshot's try before each body is taken, with the GIL RELEASED (begin
// runs at ComputeSite::Collisions). Unarmed it is one pointer read; armed
// (cxx_set_fault("coll.snapshot", what, kind, after)) the GIL is taken for
// the seam's bookkeeping and its exception thrown there (a
// std::invalid_argument is the twins' refusal: the body is left out of the
// frame; any other propagates out of begin).
void coll_snapshot_probe() {
    if (cxx_errors::g_fault == nullptr) return;
    const py::gil_scoped_acquire gil;
    cxx_errors::fault_point("coll.snapshot");
}

std::optional<dauntless::combat::CollRecord> coll_next_step() {
    namespace cb = dauntless::combat;
    return released_compute(ComputeSite::Collisions,
                            [] { return cb::collision_step().next(); });
}
}  // namespace dauntless::host::collision_stops

namespace {

// The module each row's launch resolved to (launch deferral, M1): an OWNED
// reference per row handle -- an Ammo row's (native_combat.push_ammo_launch,
// beside its cached state) or a pulse cannon's (push_pulse_params, beside
// its P6 params, Task 3) -- set by kernel_drivers.h set_launch_module (the
// launch cache's pushes), so a kernel
// SPAWN carries the module resolved at fire time, as Python's own SPAWN
// does. Released when its row is unregistered (combat_unregister), by
// combat_clear and by a None set.
std::unordered_map<std::int64_t, PyObject*>& k1_launch_modules() {
    DAUNTLESS_REQUIRE_GIL("k1_launch_modules");
    static auto* m = new std::unordered_map<std::int64_t, PyObject*>();
    return *m;  // never destroyed: it may own references at exit
}

void k1_launch_modules_clear(bool keep_properties = false) {
    std::unordered_map<std::int64_t, PyObject*> old;
    old.swap(k1_launch_modules());
    std::vector<PyObject*> drop;
    for (auto& [h, o] : old) {
        if (keep_properties &&
            dauntless::combat::handle_is_kind(
                h, static_cast<std::int64_t>(dauntless::combat::Kind::Property))) {
            k1_launch_modules()[h] = o;  // the template's, kept with its record
            continue;
        }
        drop.push_back(o);
    }
    for (PyObject* o : drop) Py_DECREF(o);  // the map consistent first
}

// Drop row `h`'s module, if it has one (the map is consistent before the
// reference goes: a module's finaliser may re-enter).
void k1_launch_module_release(std::int64_t h) {
    auto& t = k1_launch_modules();
    const auto it = t.find(h);
    if (it == t.end()) return;
    PyObject* const old = it->second;
    t.erase(it);
    Py_DECREF(old);
}

// The objects a launch's queue entries hold from fire time (final review
// 1): each operand the object its handle names now, when the session's
// applier can name it (WriteApplier::live), owned here until the queue
// takes it (release()), else dropped with this. So a row freed between the
// fire and the boundary loses neither the spawn nor its events, whose
// launcher writes already applied: the launcher, ship and set as the
// target and the shot's target always were (Review Focus 5).
class K1Held {
public:
    K1Held() { DAUNTLESS_REQUIRE_GIL("K1Held"); }
    K1Held(const K1Held&) = delete;
    K1Held& operator=(const K1Held&) = delete;
    ~K1Held() {
        if (owned_.empty()) return;
        DAUNTLESS_REQUIRE_GIL("~K1Held");
        for (PyObject* o : owned_) Py_DECREF(o);
    }

    // `h` (-1 kept). A handle naming no live object: -1 (None) for a
    // target (`none_ok`: the torpedo's target is None, not a skipped
    // spawn), else the handle (skipped at delivery if gone).
    dauntless::host::NativeOperand operator()(std::int64_t h, bool none_ok) {
        namespace hq = dauntless::host;
        hq::WriteApplier& applier = hq::write_applier();
        if (h == -1 || !applier.has_context()) return h;
        PyObject* o = applier.live(h);
        if (o == nullptr) throw py::error_already_set();
        if (o == Py_None) {
            Py_DECREF(o);
            return none_ok ? std::int64_t{-1} : h;
        }
        owned_.push_back(o);
        return hq::OwnedObject{o};
    }

    // The queue took every reference handed out.
    void release() { owned_.clear(); }

private:
    std::vector<PyObject*> owned_;
};

// A SPAWN's operands (combat_effect_queue.h; effect_queue._spawn): the
// record in order, flags and the kind as numbers (a handle is an int), the
// launcher, ship, set, target and the shot's target held (K1Held).
void k1_append_spawn(const dauntless::combat::K1Entry& e) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    const cb::K1Spawn& s = *e.spawn;
    // The module the launch resolved to (k1_launch_modules): an ammo
    // type's, or a cannon's own (K1Spawn::ammo names the row), set with the
    // cached state the kernel launched on, so always present.
    const auto mi = k1_launch_modules().find(s.ammo);
    if (mi == k1_launch_modules().end())
        throw std::logic_error(
            "combat K1: a SPAWN's row has no module (push_ammo_launch, "
            "push_pulse_params)");
    PyObject* const module = mi->second;
    K1Held held;
    const hq::NativeOperand launcher = held(e.a, false);
    const hq::NativeOperand ship = held(s.ship, false);
    const hq::NativeOperand set = held(s.set, false);
    // The shot's target (a pulse's ET_WEAPON_FIRED pointer) too.
    const hq::NativeOperand target = held(s.target, true);
    const hq::NativeOperand fired_at = held(s.fired_at, true);
    const hq::NativeOperand ops[] = {
        launcher,
        static_cast<double>(static_cast<int32_t>(s.kind)),
        ship,
        set,
        hq::OwnedObject{Py_NewRef(module)},
        target,
        s.position[0], s.position[1], s.position[2],
        s.has_velocity ? 1.0 : 0.0,
        s.velocity[0], s.velocity[1], s.velocity[2],
        s.has_offset ? 1.0 : 0.0,
        s.offset[0], s.offset[1], s.offset[2],
        s.drf_override,
        s.damage_scale,
        fired_at,
    };
    static_assert(std::size(ops) <= hq::EffectEntry::kMaxOperands);
    hq::effect_queue().append_native_span(hq::EffectKind::SPAWN, ops);
    held.release();  // the queue owns the module and every held reference
}

// A K1 record's queue entries (k1_fire_control.h, THE EFFECT QUEUE) into
// the combat effect queue, in walk order: K1Effect names the kinds of the
// same names (the combat library does not link the host layer).
void k1_append_entries(std::span<const dauntless::combat::K1Entry> entries) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    for (const cb::K1Entry& e : entries) {
        switch (e.kind) {
            case cb::K1Effect::SPAWN:
                if (!e.spawn) throw std::logic_error("combat K1: SPAWN, no record");
                k1_append_spawn(e);
                break;
            case cb::K1Effect::AMMO_CONSUMED: {
                // A launch's event: held like its SPAWN (K1Held).
                K1Held held;
                hq::effect_queue().append_native(hq::EffectKind::AMMO_CONSUMED,
                                                 held(e.a, false));
                held.release();
                break;
            }
            case cb::K1Effect::FIRE_SOUND:
                hq::effect_queue().append_native(hq::EffectKind::FIRE_SOUND, e.a);
                break;
            case cb::K1Effect::LOOP_STOP:
                hq::effect_queue().append_native(hq::EffectKind::LOOP_STOP, e.a);
                break;
            case cb::K1Effect::WEAPON_FIRED: {
                // A launch's (or an edge's) event: held like a SPAWN.
                K1Held held;
                const hq::NativeOperand weapon = held(e.a, false);
                const hq::NativeOperand target = held(e.b, true);
                hq::effect_queue().append_native(hq::EffectKind::WEAPON_FIRED,
                                                 weapon, target);
                held.release();
                break;
            }
            case cb::K1Effect::WEAPON_FIRE_FAILED:
                hq::effect_queue().append_native(
                    hq::EffectKind::WEAPON_FIRE_FAILED, e.a);
                break;
            case cb::K1Effect::TRACTOR_STARTED:
                hq::effect_queue().append_native(
                    hq::EffectKind::TRACTOR_STARTED, e.a, e.b);
                break;
            case cb::K1Effect::TRACTOR_STOPPED:
                hq::effect_queue().append_native(
                    hq::EffectKind::TRACTOR_STOPPED, e.a, e.b);
                break;
            case cb::K1Effect::kCount:
                throw std::logic_error("combat K1: unknown queue entry");
        }
    }
}

// A K0 record's queue entries (k0_charging.h, THE EFFECT QUEUE) into the
// combat effect queue, in walk order: K0Effect names the kinds of the same
// names. A WATCH names the WEAPON (delivery fires its charge watcher).
void k0_append_entries(std::span<const dauntless::combat::K0Entry> entries) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    for (const cb::K0Entry& e : entries) {
        switch (e.kind) {
            case cb::K0Effect::LOOP_STOP:
                hq::effect_queue().append_native(hq::EffectKind::LOOP_STOP, e.a);
                break;
            case cb::K0Effect::TORPEDO_RELOAD:
                hq::effect_queue().append_native(
                    hq::EffectKind::TORPEDO_RELOAD, e.a);
                break;
            case cb::K0Effect::WATCH:
                hq::effect_queue().append_native(hq::EffectKind::WATCH, e.a,
                                                 e.old_value, e.new_value);
                break;
            case cb::K0Effect::kCount:
                throw std::logic_error("combat K0: unknown queue entry");
        }
    }
}

// The subsystem stage's entries (subsystem_step.h THE ENTRIES), in walk
// order, as the effect queue's kinds of the same names (their layouts:
// effect_kind_operands).
void subsys_append_entries(
    std::span<const dauntless::combat::SubsystemEntry> entries) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    hq::EffectQueue& q = hq::effect_queue();
    for (const cb::SubsystemEntry& e : entries) {
        switch (e.kind) {
            case cb::SubsystemEffect::SHIELD_CROSS:
                q.append_native(hq::EffectKind::SHIELD_CROSS, e.sub,
                                hq::EffectInt{e.code}, e.old_value,
                                e.new_value);
                break;
            case cb::SubsystemEffect::BATTERY_CROSS:
                q.append_native(hq::EffectKind::BATTERY_CROSS, e.sub,
                                hq::EffectInt{e.code}, e.old_value,
                                e.new_value);
                break;
            case cb::SubsystemEffect::BREACH:
                q.append_native(hq::EffectKind::BREACH, e.sub);
                break;
            case cb::SubsystemEffect::DECLOAK:
                q.append_native(hq::EffectKind::DECLOAK, e.sub,
                                hq::EffectBool{e.code != 0});
                break;
            case cb::SubsystemEffect::CLOAK_DONE:
                q.append_native(hq::EffectKind::CLOAK_DONE, e.sub,
                                hq::EffectBool{e.code != 0});
                break;
            case cb::SubsystemEffect::REPAIR_CANNOT:
                q.append_native(hq::EffectKind::REPAIR_CANNOT, e.sub, e.code);
                break;
            case cb::SubsystemEffect::REPAIR_DONE:
                q.append_native(hq::EffectKind::REPAIR_DONE, e.sub, e.code);
                break;
            case cb::SubsystemEffect::kCount:
                throw std::logic_error("subsystem stage: unknown queue entry");
        }
    }
}

// ── Instance-dict reads (K0's and K2's scans) ─────────────────────────────
// These scans run no Python bytecode and allocate nothing GC-tracked (a
// GC-tracked allocation can run cyclic GC, whose finalizers free mirror
// rows through THE DRAIN's defer_free): they never BUILD an
// instance dict (k1_built_dict).

// `o`'s instance dict, borrowed, if it already exists as a dict; nullptr
// (no error set) otherwise -- WITHOUT building one (the managed-dict slot
// read per CPython version): instance_dict.h, shared with the C method
// getters.
using dauntless::host::k1_built_dict;

// ── The K0 session's begin (combat_k0_begin; k0_charging.h) ───────────────
// One pass over the Python ship list, made before the kernel's begin: each
// ship's Object handle (native_base.h; -1 without one). There is no override
// guard (phase 6 A2; spec 2026-11-05-phase6-engine-stages-native-design.md
// §3, Part A: a stage never falls back to Python because an App method was
// patched), so nothing else is read. No Python code runs and nothing
// GC-tracked is allocated.
//
// What follows is also K1's, K2's and native damage's: the instance-dict
// read (k0_dict_of). A type's version tag (k0_type_tag) is the AI memos'
// (ai_memo_bindings.cc), its only readers.

// The per-object helpers are forced inline: the scans run every tick over
// every object, and a Debug (-O0) build otherwise pays a call for each
// helper and each CPython accessor (Py_TYPE, PyType_HasFeature are calls
// there too, so fields are read directly).
#ifndef K0_INLINE   // pyhelp.h's, the same
#if defined(__clang__) || defined(__GNUC__)
#define K0_INLINE inline __attribute__((always_inline))
#else
#define K0_INLINE inline
#endif
#endif

// k1_built_dict, the managed-dict case read in place: instance_dict.h.
using dauntless::host::k0_dict_of;

// The begin's ship handles: each ship's Object handle (native_base.h), -1
// for a ship with no row (the kernel's no_row). `ships` a list or tuple;
// false: a Python error is set.
bool k0_ship_handles(PyObject* ships, std::vector<std::int64_t>& out) {
    namespace cb = dauntless::combat;
    if (!PyList_CheckExact(ships) && !PyTuple_CheckExact(ships)) {
        PyErr_SetString(PyExc_TypeError, "combat_k0_begin: ships: a list");
        return false;
    }
    PyObject* const* items =
        ships->ob_type == &PyList_Type
            ? reinterpret_cast<PyListObject*>(ships)->ob_item
            : reinterpret_cast<PyTupleObject*>(ships)->ob_item;
    const Py_ssize_t count = reinterpret_cast<PyVarObject*>(ships)->ob_size;
    out.assign(static_cast<size_t>(count), -1);
    for (Py_ssize_t i = 0; i < count; ++i)
        out[static_cast<size_t>(i)] =
            dauntless::host::native_base::handle_of(items[i], cb::Kind::Object);
    return true;
}

// combat_motion_step's modes (native_motion._START, _NEXT, _RESUME_AT, _END).
// (Task 15 flies the motion walk's warp rows natively: no resume modes; the
// subsystem stage keeps Next.)
constexpr int kMotionWalkStart = 0, kMotionWalkNext = 1, kMotionWalkEnd = 3;
}  // namespace

namespace {

// The raw-reference helpers (pyhelp): pyhelp.h.

// ── K1's step: one session whole (combat_k1_next and the C K1 session) ─────
// The kernel's compute runs with the GIL released, and only it (THE GIL
// RELEASE): it makes no CPython call. The appends after it (their operands
// resolved through the session's applier context, K1Held) keep the lock.
// No write goes to Python (native App layer Stage 3b: the rows own every
// field K1 writes, k1_fire_control.h THE TRACE).
// tests/unit/test_native_k1_holds_gil.py guards it.
struct K1Step {
    int kind;
    std::uint64_t no_fire_new;   // K1NoFire bits counted for the first time
};

K1Step k1_step() {
    namespace cb = dauntless::combat;
    const cb::K1Record r = released_compute(ComputeSite::K1, [] {
        return cb::k1_kernel().next();
    });
    k1_append_entries(r.entries);
    return {static_cast<int>(r.kind), r.no_fire_new};
}

// The K1NoFire names of `bits`, in order, as a tuple (owned).
pyhelp::Ref k1_no_fire_names(std::uint64_t bits) {
    namespace cb = dauntless::combat;
    pyhelp::Ref names = pyhelp::own(PyList_New(0));
    for (std::size_t i = 0; i < static_cast<std::size_t>(cb::K1NoFire::kCount); ++i) {
        if (((bits >> i) & 1u) == 0) continue;
        pyhelp::Ref s =
            pyhelp::own(PyUnicode_FromString(cb::k1_no_fire_name(static_cast<cb::K1NoFire>(i))));
        if (PyList_Append(names.p, s.p) < 0) throw py::error_already_set();
    }
    return pyhelp::own(PyList_AsTuple(names.p));
}

}  // namespace

// ── The fire path's fallbacks, counted (Stage 5b, spec B13) ─────────────────
// Every time a native fire body hands a call to the Python it stands for --
// StartFiring's prescan (B2), the K1 session's target-list read (Task 2's
// carry) and subsystems_hidden's inputs (Task 6) -- one named counter goes
// up (TargetVisible's gate hands nothing back since T20 slice 20k-c). Python reads them all, zeros
// included, as native_combat.counts()["fire_fallbacks"]
// (_dauntless_host.fire_fallback_counts()); native_combat.reset() zeroes
// them. A fallback taken in stock play is a bug to fix (B13). Our design.
// The keys (Key, Native) and count() on each: firefb.h.
namespace firefb {

constexpr const char* kNames[] = {
    "prescan_pending", "prescan_system_row",
    "prescan_ship_row", "prescan_target_row",
    "prescan_sets", "prescan_kind", "prescan_gate_row",
    "hidden_target_row", "hidden_frame_row",
    "hidden_view", "hidden_belt_miss", "hidden_source_stale",
    "session_target_list"};
static_assert(sizeof(kNames) / sizeof(kNames[0]) == static_cast<std::size_t>(Key::kCount));

std::uint64_t* counts() {
    static std::uint64_t c[static_cast<std::size_t>(Key::kCount)] = {};
    return c;
}

constexpr const char* kNativeNames[] = {"target_visible_native", "hidden_native",
                                        "start_firing", "system_session"};
static_assert(sizeof(kNativeNames) / sizeof(kNativeNames[0]) ==
              static_cast<std::size_t>(Native::kCount));

std::uint64_t* native_counts() {
    static std::uint64_t c[static_cast<std::size_t>(Native::kCount)] = {};
    return c;
}

PyObject* dict_of_counts(const std::uint64_t* c, const char* const* names, std::size_t n) {
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (std::size_t i = 0; i < n; ++i) {
        PyObject* v = PyLong_FromUnsignedLongLong(c[i]);
        if (v == nullptr || PyDict_SetItemString(d, names[i], v) < 0) {
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(v);
    }
    return d;
}

PyObject* counts_fn(PyObject*, PyObject*) {
    return dict_of_counts(counts(), kNames, static_cast<std::size_t>(Key::kCount));
}

PyObject* native_counts_fn(PyObject*, PyObject*) {
    return dict_of_counts(native_counts(), kNativeNames,
                          static_cast<std::size_t>(Native::kCount));
}

PyObject* reset_fn(PyObject*, PyObject*) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the counts are
    // the fire bodies', so off the main thread nothing is zeroed.
    dauntless::host::store_offmain::require_main("fire_fallback_reset");
    for (std::size_t i = 0; i < static_cast<std::size_t>(Key::kCount); ++i) counts()[i] = 0;
    for (std::size_t i = 0; i < static_cast<std::size_t>(Native::kCount); ++i)
        native_counts()[i] = 0;
    Py_RETURN_NONE;
}

PyMethodDef counts_def = {
    "fire_fallback_counts", cxx_errors::meth<&counts_fn>(), METH_NOARGS,
    "fire_fallback_counts() -> {name: n}: every native fire body's hand-backs to "
    "Python since the last reset, by name, zeros included (spec B13)."};
PyMethodDef native_counts_def = {
    "fire_native_counts", cxx_errors::meth<&native_counts_fn>(), METH_NOARGS,
    "fire_native_counts() -> {target_visible_native, hidden_native, start_firing, "
    "system_session: n}: TargetVisible gates and subsystems_hidden calls a native fire "
    "body answered itself, entries to the start-firing body and K1 system sessions "
    "begun, since the last fire_fallback_reset."};
PyMethodDef reset_def = {
    "fire_fallback_reset", cxx_errors::meth<&reset_fn>(), METH_NOARGS,
    "fire_fallback_reset(): zero fire_fallback_counts() and fire_native_counts()."};

}  // namespace firefb

// ── WeaponSystem's StartFiring writes ───────────────────────────────────────
// (Stage 5b, spec B5.) StartFiring's writes -- `_target_list` (through
// _add_target), `_held_target`, `_held_offset`, `_fire_held`,
// `_force_update` -- are the weapon system's record members since C runtime
// phase 2 Task 11, written by the weapon family's C functions
// (weapons_native.h shared). An object that is no ShipSubsystem has no
// record and is REFUSED, TypeError, before anything is written (T20 slice
// 20-B2: the attribute-write fallback for a test double is gone, Ruling T15
// "no fallbacks"; no caller reached it). read_list reads the target list as
// WeaponSystem's C function does.
namespace owned {

using pyhelp::borrow;
using pyhelp::own;
using pyhelp::Ref;

enum F : int { kFireHeld, kForceUpdate };

// `obj.__dict__` for a type whose `__dict__` is CPython's own: the
// instance dict (built if it was not yet). Null when the type's is not.
Ref instance_dict(PyObject* o) {
    if (PyObject* d = k0_dict_of(o)) return borrow(d);
    if (!typefacts::plain_dict(Py_TYPE(o))) return Ref();
    Ref d = own(PyObject_GenericGetDict(o, nullptr));
    if (!PyDict_CheckExact(d.p)) return Ref();
    return d;
}

void check(int rc) {
    if (rc < 0) throw py::error_already_set();
}

// The writes' one type rule: `sys` is a ShipSubsystem (it has a native
// record; its weapon part is made by its constructor or, for an object no
// constructor ran on, by the first write: subsystem_members.h), else
// TypeError.
void require_subsystem(PyObject* sys) {
    if (dauntless::host::subsystems::is_subsystem(sys)) return;
    PyErr_Format(PyExc_TypeError,
                 "%.200s is not a ShipSubsystem: StartFiring's writes are a weapon "
                 "system's record members",
                 Py_TYPE(sys)->tp_name);
    throw py::error_already_set();
}

// `sys.<f> = True` (the held trigger, the force update).
void set_true(PyObject* sys, int f) {
    require_subsystem(sys);
    check(dauntless::host::weapons::shared::set_flag(sys, f == kFireHeld ? 0 : 1));
}

// `sys._held_target = value`.
void set_held_target(PyObject* sys, PyObject* value) {
    require_subsystem(sys);
    check(dauntless::host::weapons::shared::set_held_target(sys, value));
}

// `sys._held_offset = value`.
void set_held_offset(PyObject* sys, PyObject* value) {
    require_subsystem(sys);
    check(dauntless::host::weapons::shared::set_held_offset(sys, value));
}

// The target list's members (a list), read as WeaponSystem's C function
// reads them (its tidy made). `sys` a ShipSubsystem (require_subsystem
// first: the caller's).
struct ListRead {
    Ref members;
};

ListRead read_list(PyObject* sys) {
    ListRead r;
    PyObject* out = nullptr;
    check(dauntless::host::weapons::shared::target_members(sys, &out));
    r.members = Ref(out);
    return r;
}

// WeaponSystem._add_target(target), its C function.
void add_target(PyObject* sys, PyObject* target) {
    require_subsystem(sys);
    if (target == Py_None) return;
    check(dauntless::host::weapons::shared::add_target(sys, target));
}

}  // namespace owned

// ── The pending-free list and the native base type: native_base.{h,cc}
// (C runtime phase 2 Task 5; it replaced the RowToken of Stage 7e Task 2).

// combat_row_object(h) -> object or None: THE ROW OBJECT TABLE's lookup
// (combat_write_apply.h; Stage 7e Task 3), as a METH_O C function: the
// readers it serves (an owned ref's read, every member of an owned ref
// list) are per field read, so no pybind11 dispatch.
namespace {
PyObject* combat_row_object(PyObject*, PyObject* arg) {
    return dauntless::host::rowobj::object_or_none(arg);
}

PyMethodDef g_row_object_def = {
    "combat_row_object", cxx_errors::meth<&combat_row_object>(), METH_O,
    "combat_row_object(handle): the live object of mirror row `handle`, or "
    "None (no such row: never registered, freed, forgotten or a stale "
    "generation; or its object is gone). One native table for every row "
    "kind (Stage 7e Task 3)."};
}  // namespace

// ── The K1 session, natively (engine/appc/native_combat.py; Stage 5b B4) ────
// native_combat's deleted k1_system and k1_tractor_start (their bindings
// below are called directly), _k1_entry and run_k1 with
// effect_queue.session / session_ended around the run, statement for
// statement (the deleted Python's effects are recorded in tests/fixtures/
// fire_glue_vectors.json.gz, k1/*; _k1_entry and run_k1 stay one-statement
// forwarders to the bindings below). Python is
// called only when there is work:
//   * the entry: RuntimeError unless `_enabled` is exactly True (configured,
//     Stage 7a: nothing makes the mirror live lazily any more);
//     drain() only with a recorded row free (native_base.h) or a
//     non-empty off-main queue (offmain_queue.h);
//     _refresh_stale_launches() only when `_pulse_stale` is not exactly
//     False or a `ws._pulse_modules[script]` is not `sys.modules`'s;
//     resolve_stale_part_slots(ships) only when `_part_swept != _part_gen`
//     or `_part_pending` is non-empty;
//   * the ship list: its `system._target_list` read is made where Python
//     made it (before the entry, every system session), because that read
//     tidies a kernel-cleared list (THE TARGET-LIST READ, below); the list
//     itself (GetParentShip, the members' `__dict__` test) is built only
//     when the part slots need it (those reads have no side effects);
//   * the clocks are replicas of _k1_clocks (the Utopia game time,
//     step_memo.active(), native_combat.now()); a read that raises is
//     answered by the Python clock (which logs, or swallows);
//   * _k1_compute_enter / _exit (spec B12): the take on enter only with an
//     open session, open_scope() unless frame_profiler is exactly off, the
//     row recorded (native_combat._compute_record) only when it has calls
//     and the profiler is not exactly off;
//   * the session's own deferral: the C drain's (effect_drain.h, Stage
//     9+10 D4: its state is C, no effect_queue global is read); a body
//     error gets the delivery error as a note, effect_queue.session's
//     text;
//   * _k1_no_fire / _k1_log_kernel_no_fires only on a no-fire.
// The module state is read and written in place (B4): an exact bool / int /
// container is read here, any other value calls the Python predicate it
// stands for. No App method is checked for an override (the Appc contract).
// Every body pushes nativectx::kEngine. Python errors travel as
// py::error_already_set; a C++ exception from the kernel becomes the
// Python exception the old binding raised (pybind's translators) at the
// point the Python body would have seen it.
// References are raw (Ref), not py::object: a Debug build's py::object
// checks the GIL on every inc/dec. Our design throughout.
namespace k1session {

namespace cb = dauntless::combat;

// The owned-reference helpers (pyhelp, shared).
using pyhelp::borrow;
using pyhelp::boundary;
using pyhelp::call;
using pyhelp::global;
using pyhelp::lookup_attr;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;

// THE KERNEL SESSION's shared pieces (kernel_session.h; T20 slice 20-I1a:
// moved out of here unchanged).
namespace ks = dauntless::host::kernel_session;
using ks::as_double;
using ks::as_handle;
using ks::call_global;
using ks::caught;
using ks::chain;
using ks::Clocks;
using ks::compute_enter;
using ks::compute_exit;
using ks::Host;
using ks::host;
using ks::import_app;
using ks::kernel;
using ks::other_kind;
using ks::require_configured;
using ks::rethrow_as_python;
using ks::session;
using ks::set_applier;
using ks::slot_of;
using ks::entry;

// The row handle `system` carries naming a Subsystem row: true with `*out`.
bool subsystem_row(Host& h, PyObject* sys, std::int64_t* out) {
    Ref s = slot_of(h, sys);
    if (s.p == nullptr || other_kind(h, s.p, cb::Kind::Subsystem)) return false;
    *out = as_handle(s.p);
    return true;
}

// THE TARGET-LIST READ (spec §7.2, "§2 Task 2 premise corrected"). Python's k1_system and
// k1_tractor_start evaluated _k1_system_ships(system) BEFORE _k1_entry,
// every session, and its `system._target_list` read (the deleted
// OwnedRefList.__get__) had a side effect: a list a kernel cleared is tidied (_tidy pops
// `<name>_unnamed` when the row holds no -2 entry and `<name>_keep` when it
// is empty). The read is made here, at that point: owned::read_list,
// WeaponSystem's C read of the record (its tidy made). Returns the members
// (owned), the read's side effects made. Only a ShipSubsystem record carries
// a Subsystem row (row_register.cc refuses the kind for anything else: T20
// slice 20-Z2 B3's census, Ruling T20-41b), so a system that is no
// ShipSubsystem is require_subsystem's TypeError: the Python read it once
// made (counted session_target_list, B13) is gone, its counter kept at 0
// (CC-6: the fire-fallback key set is unchanged).
Ref target_members(Host&, PyObject* sys) {
    owned::require_subsystem(sys);
    owned::ListRead r = owned::read_list(sys);
    return std::move(r.members);
}

// The ships a system session's walk may read part slots of: the parent
// ship and every entry of the system's target list (_k1_system_ships;
// `members` the list as read at the session's start).
Ref system_ships(Host& h, PyObject* sys, PyObject* members) {
    Ref ship = own(PyObject_CallMethodNoArgs(sys, h.s_GetParentShip));
    Ref ships = own(PyList_New(0));
    if (ship.p != Py_None && PyList_Append(ships.p, ship.p) < 0) throw py::error_already_set();
    Ref it = own(PyObject_GetIter(members));
    while (PyObject* t = PyIter_Next(it.p)) {
        Ref item(t);
        if (t == Py_None) continue;
        PyObject* d = nullptr;
        const int found = lookup_attr(t, h.s_dict, &d);
        if (found < 0) throw py::error_already_set();
        Py_XDECREF(d);
        if (found == 1 && PyList_Append(ships.p, t) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return ships;
}

// The session run's body for `system`: the walk's pins, the applier, the
// session whole.
Ref body(Host& h, PyObject* sys) {
    Ref pins = own(PyDict_New());
    if (sys != nullptr) {   // walk.pin(system)
        Ref s = slot_of(h, sys);
        if (s.p != nullptr && PyDict_SetItem(pins.p, s.p, sys) < 0) throw py::error_already_set();
    }
    Ref prev;
    bool have_prev = false;
    std::uint64_t fresh = 0;
    std::int64_t result = 0;
    try {
        // _applier_context(walk): (pins, None -- the row object table),
        // built inside the try.
        Ref ctx = own(PyTuple_Pack(2, pins.p, Py_None));
        prev = set_applier(ctx.p);
        have_prev = true;
        fresh = kernel([] { return k1_step().no_fire_new; });   // combat_k1_next
        result = kernel([] { return cb::k1_kernel().result(); });
        kernel([] { cb::k1_kernel().end(); });
    } catch (...) {
        // except BaseException: combat_k1_abandon(); raise
        // finally: the previous applier back
        py::error_already_set err = caught();
        try {
            kernel([] {
                cb::k1_kernel().abandon();
                // combat_k1_abandon's binding: trust no offset source.
                cb::mirror().forget_offset_sources();
            });
        } catch (py::error_already_set& x) {
            chain(x, err);
            err = x;
        }
        if (have_prev) {
            try {
                set_applier(prev.p);
            } catch (py::error_already_set& y) {
                chain(y, err);
                err = y;
            }
        }
        throw err;
    }
    set_applier(prev.p);
    if (fresh != 0) {
        Ref names = k1_no_fire_names(fresh);
        dauntless::host::kernel_session::k1_log_kernel_no_fires(names.p);
    }
    return own(PyLong_FromLongLong(result));
}

// run_k1's body: the compute stack, the deferral, the run.
Ref run_session(PyObject* sys) {
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    compute_enter(h);
    Ref r;
    try {
        r = session(h, [&] { return body(h, sys); });
    } catch (...) {
        py::error_already_set err = caught();
        try {
            compute_exit(h);   // finally
        } catch (py::error_already_set& x) {
            chain(x, err);
            throw;
        }
        throw err;
    }
    compute_exit(h);
    return r;
}

// ── The bodies ────────────────────────────────────────────────────────────

// combat_k1_session_system(system, dt).
void system(PyObject* sys, double dt) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the system
    // session count, a row-less system's no-fire count and once line, and
    // the session are C state, so off the main thread nothing is counted.
    kernel([] { dauntless::host::store_offmain::require_main("combat_k1_session_system"); });
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    firefb::count(firefb::Native::system_session);
    require_configured(h);
    std::int64_t row = -1;
    if (!subsystem_row(h, sys, &row)) {
        dauntless::host::kernel_session::k1_no_fire(h.why_no_row, h.msg_no_row);
        return;
    }
    // _k1_entry(_k1_system_ships(system)): the target list read first.
    Ref members = target_members(h, sys);
    const Clocks c = entry(h, [&] { return system_ships(h, sys, members.p); });
    members = Ref();   // the argument list's lifetime: the entry's call
    kernel([&] { cb::k1_kernel().begin_system(row, dt, c.now, c.use_memo, c.drift); });
    run_session(sys);
}

// combat_k1_session_tractor(system, target, offset).
void tractor_start(PyObject* sys, PyObject* target, PyObject* offset) {
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    // The engage intent, the weapon record's writes (owned, B5):
    // _add_target, `_fire_held = True`, `_held_target`, `_held_offset`.
    owned::add_target(sys, target);
    owned::set_true(sys, owned::kFireHeld);
    owned::set_held_target(sys, target);
    owned::set_held_offset(sys, offset);
    require_configured(h);    // a loud failure before configure()
    std::int64_t row = -1;
    if (!subsystem_row(h, sys, &row)) {
        dauntless::host::kernel_session::k1_no_fire(h.why_tractor_row, h.msg_tractor_row);
        return;
    }
    // _k1_entry(_k1_system_ships(system)): the target list read first.
    Ref members = target_members(h, sys);
    const Clocks c = entry(h, [&] { return system_ships(h, sys, members.p); });
    members = Ref();   // the argument list's lifetime: the entry's call
    // th = REF_NONE if target is None else _handle_of(target, "Object")
    std::int64_t th = -1;
    if (target != Py_None) {
        Ref s = slot_of(h, target);
        th = (s.p == nullptr || other_kind(h, s.p, cb::Kind::Object))
                 ? cb::kRefUnrepresentable
                 : as_handle(s.p);
    }
    std::optional<std::array<double, 3>> xyz;
    Ref point_cls = own(PyObject_GetAttr(own(PyImport_ImportModule("engine.appc.math")).p,
                                         h.s_TGPoint3));
    const int is_point = PyObject_IsInstance(offset, point_cls.p);
    if (is_point < 0) throw py::error_already_set();
    if (is_point == 1) {
        Ref x = own(PyObject_GetAttr(offset, h.s_x));
        Ref y = own(PyObject_GetAttr(offset, h.s_y));
        Ref z = own(PyObject_GetAttr(offset, h.s_z));
        xyz = std::array<double, 3>{as_double(x.p), as_double(y.p), as_double(z.p)};
    }
    kernel([&] {
        cb::k1_kernel().begin_tractor(row, th, xyz, c.now, c.use_memo, c.drift);
    });
    run_session(sys);
}

// run_k1(dt, system): the begun session run whole; its result (a new
// reference). `dt` is not read (run_k1 never read it).
PyObject* run(double /*dt*/, PyObject* system_or_null) {
    return run_session(system_or_null).release();
}

// _k1_entry(ships): (now, use_memo, drift), a new reference.
PyObject* entry(PyObject* ships) {
    const nativectx::Scope scope(nativectx::kEngine);
    const Clocks c = entry(host(), [&] { return borrow(ships); });
    return own(Py_BuildValue("(dOd)", c.now, c.use_memo ? Py_True : Py_False, c.drift)).release();
}

// ── THE SDK ROUTES (k1_sdk_routes.h; T20 slice 20-Z2 A4, decision Z-4) ────
// The deleted native_combat.k1_dumb_fire / k1_fire / k1_can_fire and their
// glue (_sdk_leaf, _handle_of, _weapon_ship), statement for statement
// (CC-5; its traces are recorded test vectors,
// tests/fixtures/sdk_route_vectors.json.gz). The Python called
// its bindings; each step here is that binding's body: combat_require_live
// (require_configured), combat_k1_no_fire (its main-thread check, then THE
// DRIVER'S NO-FIRES), combat_k1_session_entry (the entry under its native
// context), combat_k1_begin_* / combat_k1_weapon_target /
// combat_k1_can_fire (the kernel, its C++ errors as the binding raised
// them), combat_k1_session_run (run_session) and combat_k1_clear_depleted
// (clear_depleted). Option A: the App methods the glue reached by attribute
// (a subsystem's `_climb_to_ship`, a ship's GetTarget, a non-tube's Fire)
// are the method table's C functions (resolve_native; the attribute only
// for an object no App class declares the name on); the engine Python it
// called (weapon_subsystems._dewarp_blocks_fire, _game_time) is called by
// name at the call (CC-4).

// `obj.<name>(*args)` as the glue's attribute call, under Option A: the C
// function resolve_native finds (unobserved, as the attribute call was),
// else the attribute. Owned.
Ref fixed_call(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    if (const dauntless::host::method_table::Entry* e = dauntless::host::method_table::resolve_native(obj, name))
        return own(dauntless::host::method_table::call_fixed(*e, obj, args.begin(),
                                            static_cast<Py_ssize_t>(args.size())));
    // A new reference released after the call (pyhelp::intern's is held for
    // good: per call it would leak one; 20-Z2 review X m-1).
    std::vector<PyObject*> v;
    v.reserve(args.size() + 1);
    v.push_back(obj);
    v.insert(v.end(), args.begin(), args.end());
    PyObject* const n = PyUnicode_InternFromString(name);
    if (n == nullptr) throw py::error_already_set();
    PyObject* r = PyObject_VectorcallMethod(n, v.data(),
                                            v.size() | PY_VECTORCALL_ARGUMENTS_OFFSET, nullptr);
    Py_DECREF(n);
    return own(r);
}

// hasattr(obj, name), under Option A: an App class declaring `name` on
// obj's MRO, else the attribute lookup.
bool has_attr(PyObject* obj, const char* name) {
    if (dauntless::host::method_table::resolve_native(obj, name) != nullptr) return true;
    PyObject* const n = PyUnicode_InternFromString(name);   // released (X m-1)
    if (n == nullptr) throw py::error_already_set();
    PyObject* v = nullptr;
    const int found = lookup_attr(obj, n, &v);
    Py_DECREF(n);
    if (found < 0) throw py::error_already_set();
    Py_XDECREF(v);
    return found == 1;
}

// _k1_no_fire(why, message): combat_k1_no_fire's body.
void sdk_no_fire(const char* why, const char* message) {
    kernel([] { dauntless::host::store_offmain::require_main("combat_k1_no_fire"); });
    Ref w(PyUnicode_InternFromString(why));     // released (review X m-1)
    Ref m(PyUnicode_FromString(message));
    if (w.p == nullptr || m.p == nullptr) throw py::error_already_set();
    dauntless::host::kernel_session::k1_no_fire(w.p, m.p);
}

// _h.weapon_kind_of_class(type(obj)).
int weapon_kind_of_class(PyObject* obj) {
    const int k = dauntless::host::class_facts::weapon_kind(
        reinterpret_cast<PyObject*>(Py_TYPE(obj)));
    if (k < 0) throw py::error_already_set();
    return k;
}

// _handle_of(value, target): value's row handle when it is a row of
// `kind`, else REF_UNREPRESENTABLE.
std::int64_t handle_of_kind(Host& h, PyObject* value, cb::Kind kind) {
    Ref s = slot_of(h, value);
    if (s.p == nullptr || other_kind(h, s.p, kind)) return cb::kRefUnrepresentable;
    return as_handle(s.p);
}

// _sdk_leaf(weapon, kinds): the Subsystem handle of a leaf kind in
// `kinds`, else nullopt after the counted no-fire "no_row".
std::optional<std::int64_t> sdk_leaf(Host& h, PyObject* weapon,
                                     std::initializer_list<int> kinds) {
    require_configured(h);    // _require_live()
    Ref s = slot_of(h, weapon);
    bool refused = s.p == nullptr || other_kind(h, s.p, cb::Kind::Subsystem);
    if (!refused) {
        const int k = weapon_kind_of_class(weapon);
        refused = std::find(kinds.begin(), kinds.end(), k) == kinds.end();
    }
    if (refused) {
        sdk_no_fire("no_row", "a weapon with no mirror row");
        return std::nullopt;
    }
    return as_handle(s.p);
}

// _weapon_ship(weapon): [ship], or [] when it climbs to none.
Ref weapon_ship(PyObject* weapon) {
    Ref ship = has_attr(weapon, "_climb_to_ship") ? fixed_call(weapon, "_climb_to_ship", {})
                                                  : borrow(Py_None);
    Ref ships = own(PyList_New(0));
    if (ship.p != Py_None && PyList_Append(ships.p, ship.p) < 0) throw py::error_already_set();
    return ships;
}

// combat_k1_session_entry(ships)'s clocks (the binding's native context).
Clocks sdk_entry(Host& h, PyObject* ships) {
    const nativectx::Scope scope(nativectx::kEngine);
    return entry(h, [&] { return borrow(ships); });
}

// combat_k1_weapon_target(h): the weapon row's stamped `_target`.
std::int64_t weapon_target(std::int64_t weapon) {
    return kernel([&] { return cb::mirror().get_ref(weapon, cb::Field::_target); });
}

// combat_k1_clear_depleted(h): THE MAIN-THREAD RULE first, then a released
// compute's refusal, then the weapon row's `_depleted` := 0.
void clear_depleted(std::int64_t weapon) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0)
        throw std::runtime_error(
            "combat_k1_clear_depleted: off the main thread (the main "
            "thread only); nothing was written");
    cb::refuse_during_compute("combat_k1_clear_depleted");
    cb::mirror().set_i(weapon, cb::Field::_depleted, 0);
}

// THE MAIN-THREAD RULE (CPA-53; Ruling T20-41, over CC-5 parity with the
// frozen Python, which had none): a route writes C state (the kernel's
// session and counts, the no-fires, the latch), so off the main thread it
// refuses first, naming its binding, before anything is read or written.
void sdk_main_only(const char* door) {
    kernel([door] { dauntless::host::store_offmain::require_main(door); });
}

// k1_dumb_fire(tube): None.
void sdk_dumb_fire(PyObject* tube) {
    sdk_main_only("combat_k1_sdk_dumb_fire");
    Host& h = host();
    if (weapon_kind_of_class(tube) != 8) {
        Ref blocks = own(dauntless::host::callout::call_mod(
            "engine.appc.weapon_subsystems", "_dewarp_blocks_fire", {tube}));
        if (!truth(blocks.p))       // the warp-in hold, as a tube's
            fixed_call(tube, "Fire", {Py_None, Py_None});   // Fire(target=None, offset=None)
        return;
    }
    const std::optional<std::int64_t> w = sdk_leaf(h, tube, {8});
    if (!w) return;
    Ref ships = weapon_ship(tube);
    const Clocks c = sdk_entry(h, ships.p);
    kernel([&] { cb::k1_kernel().begin_dumb(*w, c.now, c.use_memo, c.drift); });
    run_session(nullptr);
}

// k1_fire(weapon, target, offset): Fire's bool.
bool sdk_fire(PyObject* weapon, PyObject* target, PyObject* offset) {
    sdk_main_only("combat_k1_sdk_fire");
    Host& h = host();
    const std::optional<std::int64_t> w = sdk_leaf(h, weapon, {5, 6, 7, 8});
    if (!w) return false;
    const std::int64_t th =
        target == Py_None ? -1 : handle_of_kind(h, target, cb::Kind::Object);
    if (th == cb::kRefUnrepresentable) {
        sdk_no_fire("unnamed_target", "a Fire whose target the mirror cannot name");
        return false;
    }
    Ref ships = weapon_ship(weapon);
    if (target != Py_None && PyList_Append(ships.p, target) < 0) throw py::error_already_set();
    // The cannon decision's `ship.GetTarget()` fallback (target None, no
    // stamped _target): SDK state the mirror does not hold, read here.
    std::optional<std::int64_t> ship_target;
    if (target == Py_None && weapon_target(*w) == -1 && PyList_GET_SIZE(ships.p) > 0 &&
        has_attr(PyList_GET_ITEM(ships.p, 0), "GetTarget")) {
        Ref first = borrow(PyList_GET_ITEM(ships.p, 0));
        Ref st = fixed_call(first.p, "GetTarget", {});
        ship_target = st.p == Py_None ? -1 : handle_of_kind(h, st.p, cb::Kind::Object);
    }
    const Clocks c = sdk_entry(h, ships.p);
    std::optional<std::array<double, 3>> xyz;
    Ref point_cls = own(dauntless::host::callout::mod_attr("engine.appc.math", "TGPoint3"));
    const int is_point = PyObject_IsInstance(offset, point_cls.p);
    if (is_point < 0) throw py::error_already_set();
    if (is_point == 1) {
        Ref x = own(PyObject_GetAttr(offset, h.s_x));
        Ref y = own(PyObject_GetAttr(offset, h.s_y));
        Ref z = own(PyObject_GetAttr(offset, h.s_z));
        xyz = std::array<double, 3>{as_double(x.p), as_double(y.p), as_double(z.p)};
    }
    kernel([&] {
        cb::k1_kernel().begin_fire(*w, th, xyz, ship_target, c.now, c.use_memo, c.drift);
    });
    const bool fired = truth(run_session(nullptr).p);
    if (target != Py_None && th >= 0) {
        // The kernel wrote `_target = target` in the row only: keep the
        // referent alive as a Python write would (OwnedRef's `_keep`; spec
        // §3.3, the Task 7 ruling). Liveness only, never read.
        try {
            if (weapon_target(*w) == th) {
                // Held names (review X m-1): Host's "__dict__", a static
                // for the keep's key.
                static PyObject* const s_keep = pyhelp::intern("_target_keep");
                Ref d = own(PyObject_GetAttr(weapon, h.s_dict));
                if (s_keep == nullptr || PyObject_SetItem(d.p, s_keep, target) < 0)
                    throw py::error_already_set();
            }
        } catch (py::error_already_set& e) {
            if (!e.matches(PyExc_ValueError)) throw;   // except ValueError: pass
        }
    }
    return fired;
}

// k1_can_fire(weapon): CanFire's int.
long sdk_can_fire(PyObject* weapon) {
    sdk_main_only("combat_k1_sdk_can_fire");
    Host& h = host();
    const std::optional<std::int64_t> w = sdk_leaf(h, weapon, {5, 6, 7, 8});
    if (!w) return 0;
    double now = 0.0;
    if (weapon_kind_of_class(weapon) == 8) {
        Ref t = own(dauntless::host::callout::call_mod("engine.appc.weapon_subsystems",
                                                       "_game_time", {}));
        now = as_double(t.p);
    }
    cb::CanFireResult r;
    try {
        r = kernel([&] { return cb::k1_kernel().sdk_can_fire(*w, now); });
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_ValueError)) throw;
        PyErr_Clear();
        sdk_no_fire("sdk_can_fire", "a CanFire the mirror cannot answer");
        return 0;
    }
    if (r.clear_depleted)
        kernel([&] { clear_depleted(*w); });   // the latch clear, in the record
    return r.ok ? 1 : 0;
}

// The routes' bindings (tests: a non-leaf object reaches no SDK method).
PyObject* sdk_dumb_fire_fn(PyObject*, PyObject* tube) {
    return boundary([&]() -> PyObject* {
        sdk_dumb_fire(tube);
        Py_RETURN_NONE;
    });
}

PyObject* sdk_fire_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "combat_k1_sdk_fire(weapon, target, offset)");
        return nullptr;
    }
    return boundary([&]() -> PyObject* {
        return Py_NewRef(sdk_fire(args[0], args[1], args[2]) ? Py_True : Py_False);
    });
}

PyObject* sdk_can_fire_fn(PyObject*, PyObject* weapon) {
    return boundary([&]() -> PyObject* { return PyLong_FromLong(sdk_can_fire(weapon)); });
}

// ── The bindings ──────────────────────────────────────────────────────────

bool arity(const char* name, Py_ssize_t nargs, Py_ssize_t want) {
    if (nargs == want) return true;
    PyErr_Format(PyExc_TypeError, "%s() takes %zd arguments (%zd given)", name, want, nargs);
    return false;
}

PyObject* system_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!main_first("combat_k1_session_system")) return nullptr;
    if (!arity("combat_k1_session_system", nargs, 2)) return nullptr;
    return boundary([&]() -> PyObject* {
        system(args[0], as_double(args[1]));
        Py_RETURN_NONE;
    });
}

PyObject* tractor_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase's slice 1.1):
    // before the arity check and the engage intent's writes.
    if (!main_first("combat_k1_session_tractor")) return nullptr;
    if (!arity("combat_k1_session_tractor", nargs, 3)) return nullptr;
    return boundary([&]() -> PyObject* {
        tractor_start(args[0], args[1], args[2]);
        Py_RETURN_NONE;
    });
}

PyObject* run_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    // THE MAIN-THREAD RULE first (Ruling T20-48): the session it runs is a
    // released compute and its applier, compute stack and offsets are C state.
    if (!main_first("combat_k1_session_run")) return nullptr;
    // run_k1(dt, system=None): `dt` is not read (run_k1 never read it).
    PyObject* sys = Py_None;
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    if (nargs < 1 || nargs > 2 || nargs + nkw > 2) {
        PyErr_SetString(PyExc_TypeError, "combat_k1_session_run(dt, system=None)");
        return nullptr;
    }
    if (nargs == 2) sys = args[1];
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* k = PyTuple_GET_ITEM(kwnames, i);
        if (nargs == 2 || PyUnicode_CompareWithASCIIString(k, "system") != 0) {
            PyErr_Format(PyExc_TypeError, "combat_k1_session_run() got an unexpected keyword %R", k);
            return nullptr;
        }
        sys = args[nargs + i];
    }
    // `dt` (args[0]) is not read, as run_k1 never read it.
    return boundary([&]() -> PyObject* { return run(0.0, sys == Py_None ? nullptr : sys); });
}

PyObject* entry_fn(PyObject*, PyObject* ships) {
    return boundary([&]() -> PyObject* { return entry(ships); });
}

PyMethodDef system_def = {
    "combat_k1_session_system",
    cxx_errors::meth<&system_fn>(), METH_FASTCALL,
    "combat_k1_session_system(system, dt): WeaponSystem.StartFiring's immediate update "
    "(dt 0) as one session (the deleted Python's effects: tests/fixtures/"
    "fire_glue_vectors.json.gz). A system with no Subsystem row does not fire (k1_no_fire "
    "no_row, logged once); the ships whose part slots the walk reads are resolved at the "
    "entry when stale."};
PyMethodDef tractor_def = {
    "combat_k1_session_tractor",
    cxx_errors::meth<&tractor_fn>(), METH_FASTCALL,
    "combat_k1_session_tractor(system, target, offset): TractorBeamSystem.StartFiring "
    "after its gates: the engage intent written (refusing a non-subsystem), then the "
    "engage as one system session (the range check, the engage at `offset`, the firing "
    "edge's event). A system with no row engages nothing (k1_no_fire tractor_row, logged "
    "once)."};
PyMethodDef run_def = {
    "combat_k1_session_run",
    cxx_errors::meth<&run_fn>(),
    METH_FASTCALL | METH_KEYWORDS,
    "combat_k1_session_run(dt, system=None) -> int: native_combat.run_k1's body: the "
    "begun session run whole inside its own deferral; its result."};
PyMethodDef entry_def = {
    "combat_k1_session_entry", cxx_errors::meth<&entry_fn>(), METH_O,
    "combat_k1_session_entry(ships) -> (now, use_memo, drift): native_combat._k1_entry's "
    "body: the drain point, stale launches and part slots, then the clocks."};
PyMethodDef sdk_dumb_fire_def = {
    "combat_k1_sdk_dumb_fire", cxx_errors::meth<&sdk_dumb_fire_fn>(), METH_O,
    "combat_k1_sdk_dumb_fire(tube): Weapon.FireDumb's route (k1_sdk_routes.h): a tube's "
    "one-tube dumb-fire session, a non-tube's own Fire past the warp-in hold."};
PyMethodDef sdk_fire_def = {
    "combat_k1_sdk_fire", cxx_errors::meth<&sdk_fire_fn>(), METH_FASTCALL,
    "combat_k1_sdk_fire(weapon, target, offset) -> bool: Fire's route (k1_sdk_routes.h): a "
    "one-weapon native session."};
PyMethodDef sdk_can_fire_def = {
    "combat_k1_sdk_can_fire", cxx_errors::meth<&sdk_can_fire_fn>(), METH_O,
    "combat_k1_sdk_can_fire(weapon) -> int: CanFire's route (k1_sdk_routes.h): the native "
    "rule, its depleted latch cleared in the row."};

}  // namespace k1session

// THE SDK ROUTES' C API (k1_sdk_routes.h): weapons_native.cc's Weapon
// methods call these directly.
namespace dauntless::host::k1_sdk_routes {
PyObject* dumb_fire(PyObject* tube) { return k1session::sdk_dumb_fire_fn(nullptr, tube); }
PyObject* fire(PyObject* weapon, PyObject* target, PyObject* offset) {
    PyObject* a[3] = {weapon, target, offset};
    return k1session::sdk_fire_fn(nullptr, a, 3);
}
PyObject* can_fire(PyObject* weapon) { return k1session::sdk_can_fire_fn(nullptr, weapon); }
}  // namespace dauntless::host::k1_sdk_routes

// ── StartFiring, natively: one body, four kinds (Stage 5b B1, B2, B5, B10) ──
// install_start_firing(cls, kind) sets `cls.StartFiring` to a C method
// descriptor, `StartFiring(self, target=None, offset=None)`, its kind fixed
// at install (engine/appc/weapon_subsystems.py installs WeaponSystem "base",
// _HeldFireWeaponSystem "held", TorpedoSystem "torpedo", TractorBeamSystem
// "tractor"). Python callers reach it through the MRO as before -- an
// unbound `WeaponSystem.StartFiring(phasers, t)` runs the base kind -- and
// see a class or instance patch of StartFiring as Python does. All four run
// ONE body, start_firing(sys, target, offset, kind) (the deleted Python
// bodies' effects: tests/fixtures/fire_effect_vectors.json.gz), which pushes
// nativectx::kEngine:
//   * the held kind's `target is None` bail; the tractor's `not self.IsOn()
//     or target is None` bail, in that order (IsOn as `_is_on`);
//   * THE PRESCAN (B2), before any gate (can_detect writes its latch and
//     memo): native_combat._enabled exactly True; no push queued
//     (the off-main queue empty; a pending row free is no reason: B2 as
//     amended, 5b spec §7); the
//     system's live Subsystem row of a weapon-
//     system kind, its class reading attributes generically; its climbed
//     ship's live, damageable, placed Object row; a non-None target's live,
//     placed Object row; for a phaser system both
//     containing sets answerable; and the gates without side effects
//     answered from the rows -- offline (weapon_system_offline), cloak
//     (cloak_blocks_fire), dewarp (the ship row's `arriving`) and the
//     torpedo kind's ammo (current_ammo_type) -- none throwing. Any of these
//     failing counts its key (firefb, B13) and runs THE FALLBACK;
//   * with rows: the ammo gate (a finite empty type calls the engine's
//     TorpedoSystem._post_cant_fire, captured at install, and returns: B10),
//     IsOn as `_is_on`, offline / cloak / dewarp, then the tractor engages
//     (k1session::tractor_start) or, for a target, detect -- the C
//     can_detect (sensor_queries::can_detect_rows, counted there; a kernel
//     refusal reads NOT detectable), any error read as detectable (the
//     gate's `except Exception`) -- and engage (a phaser system's
//     PHASER_MAX_RANGE_GU; pulse and tractor True; torpedo none); then the
//     writes (owned, B5) in the old order and k1session::system(sys, 0.0);
//   * THE FALLBACK (B2): the deleted Python preambles as the Python calls
//     they made (GetCurrentAmmoType, `getattr(ammo, "_unlimited", True)`,
//     GetAvailable), then the old body: every gate called
//     back at its module-global name in the reference's order, `self.
//     _can_engage(self.GetParentShip(), target)` when the object has one;
//     the same writes and sessions.
// No App method is checked for a Python override or patch (native App layer
// Stage 4b §2.5, Stage 5b B3; the Appc contract, our design): with rows a
// patched gate, IsDisabled, GetParentShip, _can_engage or _post_cant_fire
// is not called; nor is a patched IsOn (the tractor's bail reads `_is_on`,
// as the base body does). kind_of(type) (fire::update's dispatch) is isinstance
// against the four installed classes, tractor first, memoised on the type's
// version tag. References are raw (Ref), not py::object: a Debug build's
// py::object checks the GIL on every inc/dec.
namespace startfire {

namespace cb = dauntless::combat;

using pyhelp::borrow;
using pyhelp::call;
using pyhelp::global;
using pyhelp::lookup_attr;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;

constexpr int kKinds = 4;
constexpr const char* kKindNames[kKinds] = {"base", "held", "torpedo", "tractor"};

// Subsystem weapon_kind codes (mirror.h).
constexpr std::int64_t kPhaserSystem = 1, kTorpedoSystem = 4;

// What install_start_firing set: each kind's class and the qualified name
// its errors name, TorpedoSystem._post_cant_fire as it was at install.
struct Installed {
    PyObject* cls[kKinds] = {};
    std::string qual[kKinds];
    PyObject* post_cant_fire = nullptr;
    unsigned int gen = 1;
};

Installed& installed() {
    static Installed* i = new Installed();
    return *i;
}

PyObject* need(PyObject* o) {
    if (o == nullptr) throw py::error_already_set();
    return o;
}

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        auto intern = [](const char* s) { return need(PyUnicode_InternFromString(s)); };
        auto globals_of = [](const char* name) {
            PyObject* m = need(PyImport_ImportModule(name));  // held
            return PyModule_GetDict(m);
        };
        p->ws_d = globals_of("engine.appc.weapon_subsystems");
        p->s_is_on = intern("_is_on");
        p->s_is_offline = intern("_is_offline");
        p->s_cloak_blocks = intern("_cloak_blocks_fire");
        p->s_dewarp_blocks = intern("_dewarp_blocks_fire");
        p->s_target_undetectable = intern("_target_undetectable");
        p->s_can_engage = intern("_can_engage");
        p->s_GetParentShip = intern("GetParentShip");
        p->s_GetCurrentAmmoType = intern("GetCurrentAmmoType");
        p->s_GetAvailable = intern("GetAvailable");
        p->s_getattribute = intern("__getattribute__");
        p->object_getattribute = _PyType_Lookup(&PyBaseObject_Type, p->s_getattribute);
        if (p->object_getattribute == nullptr) throw std::logic_error("object has no __getattribute__");
        p->zero = need(PyLong_FromLong(0));
        p->one = need(PyLong_FromLong(1));
        p->float_zero = need(PyFloat_FromDouble(0.0));
        return p;
    }();
    return *h;
}

// o.<name>: the instance dict's value for a plain type whose own attribute
// has no __get__, else the generic read.
K0_INLINE Ref attr(PyObject* o, PyObject* name) {
    PyTypeObject* t = o->ob_type;
    if (reads_of(t).plain) {
        PyObject* descr = _PyType_Lookup(t, name);  // borrowed
        if (descr == nullptr || descr->ob_type->tp_descr_get == nullptr) {
            if (PyObject* d = k0_dict_of(o)) {
                PyObject* v = PyDict_GetItemWithError(d, name);  // borrowed
                if (v != nullptr) return borrow(v);
                if (PyErr_Occurred()) throw py::error_already_set();
            }
        }
    }
    return own(PyObject_GetAttr(o, name));
}

// hasattr(o, name). A plain type's own plain function is found (its __get__
// cannot fail).
K0_INLINE bool has(PyObject* o, PyObject* name) {
    PyTypeObject* t = o->ob_type;
    if (reads_of(t).plain) {
        PyObject* descr = _PyType_Lookup(t, name);
        if (descr != nullptr && PyFunction_Check(descr)) return true;
    }
    PyObject* r = nullptr;
    const int found = lookup_attr(o, name, &r);
    if (found < 0) throw py::error_already_set();
    Py_XDECREF(r);
    return found == 1;
}

// o.<name>(*args): `o` and up to kMethodArgs arguments copied into a fixed
// array, the bound checked first (a longer list is a programming error,
// refused in every build, never a write past the array).
constexpr std::size_t kMethodArgs = 4;
K0_INLINE Ref method(PyObject* o, PyObject* name, std::initializer_list<PyObject*> args) {
    if (args.size() > kMethodArgs) throw std::logic_error("startfire::method: too many arguments");
    PyObject* a[kMethodArgs + 1];
    std::size_t n = 0;
    a[n++] = o;
    for (PyObject* x : args) a[n++] = x;
    return own(PyObject_VectorcallMethod(name, a, n, nullptr));
}

// `if <gate>(*args): return` -- the reference body's global, called.
K0_INLINE bool gate(PyObject* name, std::initializer_list<PyObject*> args) {
    Ref fn = global(host().ws_d, name);
    return truth(call(fn.p, args).p);
}

// TorpedoSystem._post_cant_fire as captured at install (B10), called.
void post_cant_fire(PyObject* sys) {
    PyObject* fn = installed().post_cant_fire;
    if (fn == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "StartFiring: TorpedoSystem was not installed (install_start_firing)");
        throw py::error_already_set();
    }
    call(fn, {sys});
}

// ── kind_of ─────────────────────────────────────────────────────────────────

struct KindSlot {
    PyTypeObject* type = nullptr;
    unsigned int tag = 0, gen = 0;
    int kind = -1;
};
constexpr std::size_t kKindSlots = 64;

// The kind fire::update runs for a system of type `t`: isinstance against
// the installed classes, TractorBeamSystem, TorpedoSystem,
// _HeldFireWeaponSystem, WeaponSystem in that order; nullopt for none.
// Memoised on the type's version tag (and the install generation).
std::optional<Kind> kind_of(PyTypeObject* t) {
    static auto* table = new KindSlot[kKindSlots];
    KindSlot& e = table[(reinterpret_cast<std::uintptr_t>(t) >> 4) % kKindSlots];
    const unsigned int tag = typefacts::tag_for(t);
    const Installed& in = installed();
    if (e.type != t || e.tag != tag || tag == 0 || e.gen != in.gen) {
        e.type = t;
        e.tag = tag;
        e.gen = in.gen;
        e.kind = -1;
        for (Kind k : {Kind::Tractor, Kind::Torpedo, Kind::Held, Kind::Base}) {
            PyObject* c = in.cls[static_cast<int>(k)];
            if (c != nullptr && PyType_IsSubtype(t, reinterpret_cast<PyTypeObject*>(c))) {
                e.kind = static_cast<int>(k);
                break;
            }
        }
    }
    if (e.kind < 0) return std::nullopt;
    return static_cast<Kind>(e.kind);
}

// ── The prescan (B2) ────────────────────────────────────────────────────────

using firefb::Key;

// What the rows answered.
struct Rows {
    std::int64_t sys = -1, ship = -1, target = -1, weapon_kind = 0;
    bool offline = false, cloak = false, dewarp = false, ammo_empty = false;
};

bool xform_ok(const cb::Mirror& m, const cb::ObjectRow& o) {
    if (o.xform_index < 0 || o.xform_gen < 0 ||
        o.xform_index > std::numeric_limits<std::uint32_t>::max() ||
        o.xform_gen > std::numeric_limits<std::uint32_t>::max())
        return false;
    return m.store().valid(static_cast<std::uint32_t>(o.xform_index),
                           static_cast<std::uint32_t>(o.xform_gen));
}

// The row handle `obj` carries (native_base.h) naming a row of `kind`: its
// handle, else -1.
std::int64_t row_of(Host&, PyObject* obj, cb::Kind kind) {
    return dauntless::host::native_base::handle_of(obj, kind);
}

// The rows answer every gate of `kind` (nullopt, `r` filled), or the key
// of the first thing they cannot answer. Reads only; runs no Python.
std::optional<Key> prescan(Host& h, PyObject* sys, PyObject* target, Kind kind, Rows& r) {
    {
        // A queued push (a write made off the main thread, waiting for the
        // drain) leaves its row behind its Python copy. The gates read rows
        // well past the system, ship and target (children, the parent
        // system, the cloak, the ammo, and through can_detect the set's
        // sensors, nebulae and rocks), so any queued push counts as one
        // they may read. Pending row FREES do not: a freed row is a
        // collected object's, never one held alive here, and the Python
        // gates' own native can_detect never drained them either (spec
        // §7.2, "B2 amended"; stock play queues no push: every write is the main
        // thread's).
        if (dauntless::host::offmain_queue::nonempty()) return Key::prescan_pending;
    }
    const cb::Mirror& m = cb::mirror();
    r.sys = row_of(h, sys, cb::Kind::Subsystem);
    const cb::SubsystemRow* s = r.sys < 0 ? nullptr : m.subsystem(r.sys);
    if (s == nullptr) return Key::prescan_system_row;
    r.weapon_kind = s->weapon_kind;
    if (r.weapon_kind < kPhaserSystem || r.weapon_kind > kTorpedoSystem || !reads_of(Py_TYPE(sys)).plain)
        return Key::prescan_kind;
    try {
        r.ship = cb::climb_to_ship_of(m, r.sys);
    } catch (const std::invalid_argument&) {
        return Key::prescan_ship_row;
    }
    const cb::ObjectRow* so = r.ship < 0 ? nullptr : m.object(r.ship);
    if (so == nullptr || !so->is_damageable || !xform_ok(m, *so)) return Key::prescan_ship_row;
    const cb::ObjectRow* to = nullptr;
    if (target != Py_None) {
        r.target = row_of(h, target, cb::Kind::Object);
        to = r.target < 0 ? nullptr : m.object(r.target);
        if (to == nullptr || !xform_ok(m, *to)) return Key::prescan_target_row;
    }
    // The range gate runs after can_detect (which writes its latch and
    // memo): everything it reads must answer now. _same_set reads both
    // containing sets.
    if (to != nullptr && r.weapon_kind == kPhaserSystem) {
        auto set_ok = [&](std::int64_t sh) { return sh == -1 || (sh >= 0 && m.set(sh) != nullptr); };
        if (!set_ok(so->_containing_set) || !set_ok(to->_containing_set)) return Key::prescan_sets;
    }
    try {
        r.offline = cb::weapon_system_offline(m, r.sys);
        r.cloak = cb::cloak_blocks_fire(m, r.ship);
        r.dewarp = so->arriving != 0;   // warp_state.is_arriving (pushed)
        if (kind == Kind::Torpedo) {
            // `finite and ammo.GetAvailable() <= 0`; finite: `ammo is not
            // None and not getattr(ammo, "_unlimited", True)`.
            const cb::AmmoRow* ammo = cb::current_ammo_type(m, *s);
            r.ammo_empty = ammo != nullptr && !ammo->_unlimited && ammo->_available <= 0;
        }
    } catch (const std::invalid_argument&) {
        return Key::prescan_gate_row;
    }
    return std::nullopt;
}

// ── The body ────────────────────────────────────────────────────────────────

// `not _target_undetectable(self, target)` with rows: the C can_detect for
// the pair (sensor_queries::can_detect_rows: step_memo, the two clocks, the
// kernel; counted there; a kernel refusal reads NOT detectable, Ruling
// T20k-1 K-5), inside the gate's `except Exception: return False`: only an
// Exception reads "detectable"; a BaseException that is not one
// (KeyboardInterrupt, SystemExit, from a clock's Python) propagates.
bool detectable(const Rows& r) {
    const int got = dauntless::host::sensor_queries::can_detect_rows(r.ship, r.target);
    if (got >= 0) return got == 1;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
    PyErr_Clear();
    return true;   // raised past can_detect, caught by the gate
}

// StartFiring's writes, in the old body's order (B5).
void writes(PyObject* sys, PyObject* target, PyObject* offset) {
    owned::add_target(sys, target);
    owned::set_held_target(sys, target);
    owned::set_held_offset(sys, offset);
    owned::set_true(sys, owned::kFireHeld);
    owned::set_true(sys, owned::kForceUpdate);   // SetForceUpdate(1): bool(1)
}

// PoweredSubsystem.IsOn's `_is_on`: a ShipSubsystem's is its record's (C
// runtime phase 2 Task 9, subsystems_native.h); a stand-in's, its attribute.
bool sys_is_on(Host& h, PyObject* sys) {
    if (const auto* rec = dauntless::host::subsystems::record_of(sys)) return rec->powered()._is_on != 0;
    return truth(attr(sys, h.s_is_on).p);
}

// The rows answered every gate.
void native(Host& h, PyObject* sys, PyObject* target, PyObject* offset, Kind kind, const Rows& r) {
    if (kind == Kind::Torpedo && r.ammo_empty) {
        post_cant_fire(sys);
        return;
    }
    // if not self.IsOn(): return -- PoweredSubsystem.IsOn's `_is_on` (the
    // tractor's was read first, by start_firing)
    if (kind != Kind::Tractor && !sys_is_on(h, sys)) return;
    if (r.offline || r.cloak || r.dewarp) return;
    if (kind == Kind::Tractor) {
        k1session::tractor_start(sys, target, offset);
        return;
    }
    if (target != Py_None) {
        if (!detectable(r)) return;
        // _can_engage: PhaserSystem's PHASER_MAX_RANGE_GU; _HeldFire's True
        // (pulse, tractor); TorpedoSystem has none.
        const cb::Mirror& m = cb::mirror();
        if (r.weapon_kind == kPhaserSystem &&
            !cb::_target_within_range_gu(m, r.ship, r.target, m.globals().PHASER_MAX_RANGE_GU))
            return;
    }
    writes(sys, target, offset);
    k1session::system(sys, 0.0);
}

// The old body (WeaponSystem.StartFiring's, frozen as start_firing_py),
// its gates called back by name.
void base_python(Host& h, PyObject* sys, PyObject* target, PyObject* offset) {
    // if not self.IsOn(): return -- PoweredSubsystem.IsOn's `_is_on`
    if (!sys_is_on(h, sys)) return;
    if (gate(h.s_is_offline, {sys})) return;
    if (gate(h.s_cloak_blocks, {sys})) return;
    if (gate(h.s_dewarp_blocks, {sys})) return;
    if (gate(h.s_target_undetectable, {sys, target})) return;
    // if (target is not None and hasattr(self, "_can_engage")
    //         and not self._can_engage(self.GetParentShip(), target)): return
    if (target != Py_None) {
        // `self._can_engage` as native code calls it (C runtime phase 2
        // Task 11, THE RULE): the weapon family's C function, called by
        // its row's flags (call_fixed: nothing ties a row's flags to its
        // function's signature); only an object no App class declares it
        // on is asked by attribute.
        if (const dauntless::host::method_table::Entry* e =
                dauntless::host::method_table::resolve_fixed(sys, "_can_engage")) {
            Ref ship = method(sys, h.s_GetParentShip, {});
            PyObject* a[2] = {ship.p, target};
            if (!truth(own(dauntless::host::method_table::call_fixed(*e, sys, a, 2)).p)) return;
        } else if (has(sys, h.s_can_engage)) {
            Ref engage = attr(sys, h.s_can_engage);
            Ref ship = method(sys, h.s_GetParentShip, {});
            if (!truth(call(engage.p, {ship.p, target}).p)) return;
        }
    }
    writes(sys, target, offset);
    k1session::system(sys, 0.0);
}

// THE FALLBACK (spec B2): each kind's deleted preamble as the Python calls it
// made, then the old body.
void fallback(Host& h, PyObject* sys, PyObject* target, PyObject* offset, Kind kind) {
    if (kind == Kind::Torpedo) {
        // ammo = self.GetCurrentAmmoType()
        // finite = ammo is not None and not getattr(ammo, "_unlimited", True)
        // if finite and ammo.GetAvailable() <= 0: self._post_cant_fire(); return
        Ref ammo = method(sys, h.s_GetCurrentAmmoType, {});
        bool finite = false;
        if (ammo.p != Py_None) {
            // The ammo type's record (C runtime phase 2 Task 11c,
            // ammo_native.h); a test double's attribute.
            int unlimited = 1;
            if (dauntless::host::ammo::unlimited(ammo.p, true, &unlimited) < 0)
                throw py::error_already_set();
            finite = unlimited == 0;
        }
        if (finite) {
            Ref available = method(ammo.p, h.s_GetAvailable, {});
            const int le = PyObject_RichCompareBool(available.p, h.zero, Py_LE);
            if (le < 0) throw py::error_already_set();
            if (le == 1) {
                post_cant_fire(sys);
                return;
            }
        }
    } else if (kind == Kind::Tractor) {
        // (`not self.IsOn() or target is None` was read by start_firing)
        if (gate(h.s_is_offline, {sys})) return;
        if (gate(h.s_cloak_blocks, {sys})) return;
        if (gate(h.s_dewarp_blocks, {sys})) return;
        k1session::tractor_start(sys, target, offset);
        return;
    }
    base_python(h, sys, target, offset);
}

void start_firing(PyObject* sys, PyObject* target, PyObject* offset, Kind kind) {
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    firefb::count(firefb::Native::start_firing);
    if (kind == Kind::Tractor) {
        // TractorBeamSystem's `if not self.IsOn() or target is None: return`,
        // in that order: IsOn as PoweredSubsystem.IsOn reads it (`_is_on`,
        // as the base body reads it), then the None bail.
        if (!sys_is_on(h, sys) || target == Py_None) return;
    } else if (kind == Kind::Held && target == Py_None) {
        return;   // _HeldFireWeaponSystem's `target is None` bail
    }
    Rows r;
    if (const std::optional<Key> why = prescan(h, sys, target, kind, r)) {
        firefb::count(*why);
        fallback(h, sys, target, offset, kind);
        return;
    }
    native(h, sys, target, offset, kind, r);
}

// ── The descriptor ──────────────────────────────────────────────────────────

// `StartFiring(self, target=None, offset=None)`'s arguments, bound as
// CPython binds a Python function's (keywords first, then the positional
// count), its TypeErrors with the function's qualified name.
bool bind(Kind kind, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
          PyObject** target, PyObject** offset) {
    const char* qual = installed().qual[static_cast<int>(kind)].c_str();
    PyObject** slots[2] = {target, offset};
    bool set[2] = {false, false};
    for (Py_ssize_t i = 0; i < nargs && i < 2; ++i) {
        *slots[i] = args[i];
        set[i] = true;
    }
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* k = PyTuple_GET_ITEM(kwnames, i);
        int which = -1;
        if (PyUnicode_CompareWithASCIIString(k, "target") == 0) which = 0;
        else if (PyUnicode_CompareWithASCIIString(k, "offset") == 0) which = 1;
        else if (PyUnicode_CompareWithASCIIString(k, "self") == 0) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument 'self'", qual);
            return false;
        }
        if (which < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%S'", qual, k);
            return false;
        }
        if (set[which]) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%S'", qual, k);
            return false;
        }
        *slots[which] = args[nargs + i];
        set[which] = true;
    }
    if (nargs > 2) {
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from 1 to 3 positional arguments but %zd were given", qual,
                     nargs + 1);
        return false;
    }
    return true;
}

template <Kind K>
PyObject* descriptor_fn(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* target = Py_None;
    PyObject* offset = Py_None;
    if (!bind(K, args, PyVectorcall_NARGS(nargs), kwnames, &target, &offset)) return nullptr;
    // The arguments are the caller's, held for the call.
    return pyhelp::boundary([&]() -> PyObject* {
        start_firing(self, target, offset, K);
        Py_RETURN_NONE;
    });
}

#define DAUNTLESS_STARTFIRING_DOC(what)                                              \
    "StartFiring($self, /, target=None, offset=None)\n--\n\n" what                     \
    " (one C body: host_bindings.cc, namespace startfire; the deleted Python "         \
    "bodies' effects: tests/fixtures/fire_effect_vectors.json.gz)."

PyMethodDef descriptor_defs[kKinds] = {
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Base>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("Arm the BC tick: the gates, the writes, one immediate K1 "
                               "update (dt 0)")},
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Held>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("No target, nothing to fire at; else the base kind")},
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Torpedo>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("The ammo reserve gate (ET_CANT_FIRE on a finite empty type), "
                               "then the base kind")},
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Tractor>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("The gates, then the native engage (the intent recorded "
                               "before the range check)")},
};

#undef DAUNTLESS_STARTFIRING_DOC

// install_start_firing(cls, kind).
PyObject* install_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_Format(PyExc_TypeError, "install_start_firing() takes 2 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "install_start_firing: cls must be a class");
        return nullptr;
    }
    int k = -1;
    for (int i = 0; i < kKinds; ++i)
        if (PyUnicode_Check(args[1]) && PyUnicode_CompareWithASCIIString(args[1], kKindNames[i]) == 0)
            k = i;
    if (k < 0) {
        PyErr_Format(PyExc_ValueError,
                     "install_start_firing: kind must be base, held, torpedo or tractor, not %R",
                     args[1]);
        return nullptr;
    }
    return pyhelp::boundary([&]() -> PyObject* {
        Installed& in = installed();
        Ref qual = own(PyObject_GetAttrString(cls, "__qualname__"));
        const char* q = PyUnicode_AsUTF8(qual.p);
        if (q == nullptr) throw py::error_already_set();
        Ref post;   // held across the setattr below (which may run Python)
        if (static_cast<Kind>(k) == Kind::Torpedo) {
            Ref name = own(PyUnicode_InternFromString("_post_cant_fire"));
            PyObject* p =
                PyDict_GetItemWithError(reinterpret_cast<PyTypeObject*>(cls)->tp_dict, name.p);
            if (p == nullptr) {
                if (!PyErr_Occurred())
                    PyErr_SetString(PyExc_AttributeError,
                                    "install_start_firing: the torpedo class has no _post_cant_fire");
                throw py::error_already_set();
            }
            post = borrow(p);
        }
        Ref descr = own(PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &descriptor_defs[k]));
        if (PyObject_SetAttrString(cls, "StartFiring", descr.p) < 0) throw py::error_already_set();
        Py_XSETREF(in.cls[k], Py_NewRef(cls));
        in.qual[k] = std::string(q) + ".StartFiring";
        if (post.p != nullptr) Py_XSETREF(in.post_cant_fire, post.release());
        ++in.gen;
        Py_RETURN_NONE;
    });
}

// _test_start_firing_kind_of(cls) -> "base" | "held" | "torpedo" | "tractor" | None.
PyObject* test_kind_of_fn(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "_test_start_firing_kind_of: a class");
        return nullptr;
    }
    const std::optional<Kind> k = kind_of(reinterpret_cast<PyTypeObject*>(cls));
    if (!k) Py_RETURN_NONE;
    return PyUnicode_InternFromString(kKindNames[static_cast<int>(*k)]);
}

PyMethodDef install_def = {
    "install_start_firing",
    cxx_errors::meth<&install_fn>(), METH_FASTCALL,
    "install_start_firing(cls, kind): set cls.StartFiring to the C method descriptor of "
    "`kind` (base, held, torpedo, tractor); the torpedo kind captures cls._post_cant_fire."};
PyMethodDef test_kind_of_def = {
    "_test_start_firing_kind_of", cxx_errors::meth<&test_kind_of_fn>(), METH_O,
    "_test_start_firing_kind_of(cls): the StartFiring kind fire::update runs for a "
    "system of class `cls` (kind_of), or None. Tests only."};

}  // namespace startfire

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
    const auto r = inst->hull_damage.add(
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
    const auto r = inst->hull_damage.add(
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
    inst->decals.add(pb, nb, radius_model, intensity,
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

// ── THE KERNEL BINDINGS' BODIES (kernel_drivers.h) ─────────────────────
// Each was its binding's lambda; moved out unchanged (T20 slice 20-I1a)
// so the native drivers (kernel_drivers.cc) call the C body directly,
// never the binding by its Python name. The binding is this function.
namespace dauntless::host::kbind {

namespace cb = dauntless::combat;

// _k2_ship_handles(ships): combat_k2_scan_rows(ships, _kind("Object"),
// _KIND_SHIFT), a new reference (nullptr with the Python error set).
PyObject* k2_ship_handles(PyObject* ships) {
    PyObject* kind = PyLong_FromLong(static_cast<long>(cb::Kind::Object));
    if (kind == nullptr) return nullptr;
    PyObject* shift = PyLong_FromLong(cb::kHandleKindShift);
    if (shift == nullptr) {
        Py_DECREF(kind);
        return nullptr;
    }
    PyObject* r = k2_scan_rows(ships, kind, shift);
    Py_DECREF(shift);
    Py_DECREF(kind);
    return r;
}

// K2's per-step context dict, parsed into the kernel's K2Context
// (combat_k2_begin, combat_beam_feed and combat_k3_begin share it).
void k2_apply_ctx(cb::K2Context& c, const py::dict& d) {
    if (d.contains("npc_shields_off"))
        c.npc_shields_off = d["npc_shields_off"].cast<bool>();
    if (d.contains("player"))
        c.player = d["player"].cast<std::int64_t>();
    if (d.contains("view_offsets")) {
        c.view_offsets.clear();
        for (auto kv : d["view_offsets"].cast<py::dict>()) {
            std::optional<cb::Vec3> off;
            if (!kv.second.is_none())
                off = kv.second.cast<std::array<double, 3>>();
            c.view_offsets[kv.first.cast<std::int64_t>()] = off;
        }
    }
    if (d.contains("iids")) {
        c.iids.clear();
        for (auto kv : d["iids"].cast<py::dict>()) {
            if (kv.second.is_none()) continue;  // dict.get -> None
            cb::K2Context::Iid e;
            if (py::isinstance<scenegraph::InstanceId>(kv.second)) {
                const auto id = kv.second.cast<scenegraph::InstanceId>();
                e.id = cb::InstanceId{id.index, id.generation};
            } else {
                e.bad = true;
            }
            c.iids[kv.first.cast<std::int64_t>()] = e;
        }
    }
    if (d.contains("trace"))
        c.hooks = d["trace"].cast<bool>() ? cb::installed_trace_hooks()
                                          : cb::TraceHooks{};
    // THE DAMAGE PULSE (k2_beams.h; k2_pulse_ctx's keys).
    if (d.contains("pulse"))
        c.pulse = k2_pulse_ctx(d["pulse"].cast<py::dict>());
    // THE BLOCKER (k2_beams.h; combat_k2_planets' rows).
    if (d.contains("planets")) {
        std::vector<cb::BeamPlanet> planets;
        for (auto row : d["planets"]) {
            const auto t = row.cast<py::tuple>();
            if (t.size() != 8)
                throw py::value_error(
                    "combat K2: a planet row is (set, handle, cx, "
                    "cy, cz, radius, iid, hidden)");
            cb::BeamPlanet p;
            p.set = t[0].cast<std::int64_t>();
            p.handle = t[1].cast<std::int64_t>();
            p.centre = {t[2].cast<double>(), t[3].cast<double>(),
                        t[4].cast<double>()};
            p.radius = t[5].cast<double>();
            const py::handle iid = t[6];
            if (!iid.is_none()) {
                if (py::isinstance<scenegraph::InstanceId>(iid)) {
                    const auto id = iid.cast<scenegraph::InstanceId>();
                    p.iid = cb::InstanceId{id.index, id.generation};
                } else {
                    p.iid_bad = true;
                }
            }
            p.hidden = t[7].cast<bool>();
            planets.push_back(p);
        }
        c.planets = std::move(planets);
    }
}

// THE BLOCKER's planets: (sets, rows) (the binding combat_k2_planets).
py::tuple k2_planets(py::handle ships, py::handle planet_instances) {
    namespace mg = dauntless::host::method_getters;
    const long long set_kind = static_cast<long long>(cb::Kind::Set);
    const long long obj_kind = static_cast<long long>(cb::Kind::Object);
    // `_slot_of(o)` kept when it names a row of `kind`: the
    // handle `o` carries (native_base.h) as an int, or None
    // (a null object: no such row).
    auto kind_handle = [](PyObject* o, long long kind) -> py::object {
        const std::int64_t v = dauntless::host::native_base::handle_of(
            o, static_cast<cb::Kind>(kind));
        if (v < 0) return py::object();
        return py::int_(v);
    };
    // The step's sets.
    py::list sets;
    std::vector<std::pair<py::object, py::object>> step;
    std::vector<py::object> seen;  // owned: identities stay unique
    py::object seq = py::reinterpret_steal<py::object>(
        PySequence_Fast(ships.ptr(), "ships must be iterable"));
    if (!seq) throw py::error_already_set();
    static PyObject* s_cset = PyUnicode_InternFromString("_containing_set");
    if (s_cset == nullptr) throw py::error_already_set();
    // The size is read per step: the descriptor read below may
    // run Python, and a list is walked live, as the walk did.
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq.ptr()); ++i) {
        py::object ship = py::reinterpret_borrow<py::object>(
            PySequence_Fast_GET_ITEM(seq.ptr(), i));
        PyObject* ps = nullptr;
        std::int64_t prow = -1;
        py::object read;  // the descriptor read's value, owned
        if (cset::read(ship.ptr(), &ps, &prow) != 1) {
            // Not answered from the row (a row-less object, a
            // dict cset::read cannot read in place, an owned
            // write pending off the main thread, a row whose
            // object entry is gone): the attribute itself, so
            // the OwnedRef descriptor (or a plain attribute)
            // answers. AttributeError reads None, as the
            // walk's dict .get did.
            PyObject* v = dauntless::host::objects::containing_set_of(ship.ptr());
            if (v == nullptr) {
                if (!PyErr_ExceptionMatches(PyExc_AttributeError))
                    throw py::error_already_set();
                PyErr_Clear();
                continue;
            }
            read = py::reinterpret_steal<py::object>(v);
            ps = v;
        }
        if (ps == Py_None) continue;
        bool dup = false;
        for (const py::object& o : seen)
            if (o.ptr() == ps) dup = true;
        if (dup) continue;
        seen.push_back(py::reinterpret_borrow<py::object>(ps));
        py::object h = kind_handle(ps, set_kind);
        if (!h) continue;
        step.emplace_back(std::move(h),
                          py::reinterpret_borrow<py::object>(ps));
    }
    for (auto& [h, ps] : step) sets.append(py::make_tuple(h, ps));
    // `pi = planet_instances or {}`.
    int pi_truth = 0;
    if (!planet_instances.is_none()) {
        pi_truth = PyObject_IsTrue(planet_instances.ptr());
        if (pi_truth < 0) throw py::error_already_set();
    }
    py::list rows;
    py::object none_handle = py::int_(-1);
    for (auto& [h, ps] : step) {
        // The set's members, owned as read (no Python runs
        // between the index read and these INCREFs).
        std::vector<py::object> planets;
        {
            auto& sh = si::host();
            const std::vector<si::Key> keys = sh.ix.members(si::key_of(ps));
            planets.reserve(keys.size());
            for (si::Key k : keys) {
                const auto r = sh.ix.record(k);
                if (r && r->is_planet)
                    planets.push_back(py::reinterpret_borrow<py::object>(
                        si::member(k)));
            }
        }
        for (const py::object& obj : planets) {
            const int in = mg::k2_planet_contained(obj.ptr(), ps.ptr());
            if (in < 0) throw py::error_already_set();
            if (in == 0) continue;
            py::object ph = kind_handle(obj.ptr(), obj_kind);
            py::object handle = ph ? ph : none_handle;
            PyObject* xyz[3];
            if (mg::k2_planet_location(obj.ptr(), xyz) < 0)
                throw py::error_already_set();
            py::object cx = py::reinterpret_steal<py::object>(xyz[0]);
            py::object cy = py::reinterpret_steal<py::object>(xyz[1]);
            py::object cz = py::reinterpret_steal<py::object>(xyz[2]);
            py::object radius = py::reinterpret_steal<py::object>(
                mg::k2_planet_world_radius(obj.ptr()));
            if (!radius) throw py::error_already_set();
            py::object iid = py::none();
            if (pi_truth) {
                PyObject* v;
                if (PyDict_CheckExact(planet_instances.ptr())) {
                    v = PyDict_GetItemWithError(planet_instances.ptr(),
                                                obj.ptr());
                    if (v == nullptr && PyErr_Occurred())
                        throw py::error_already_set();
                    v = v ? Py_NewRef(v) : Py_NewRef(Py_None);
                } else {
                    static PyObject* s_get = PyUnicode_InternFromString("get");
                    if (s_get == nullptr) throw py::error_already_set();
                    v = PyObject_CallMethodOneArg(planet_instances.ptr(),
                                                  s_get, obj.ptr());
                    if (v == nullptr) throw py::error_already_set();
                }
                iid = py::reinterpret_steal<py::object>(v);
            }
            const int hidden = mg::k2_planet_hidden(obj.ptr());
            if (hidden < 0) throw py::error_already_set();
            rows.append(py::make_tuple(h, handle, cx, cy, cz, radius, iid,
                                       py::bool_(hidden != 0)));
        }
    }
    return py::make_tuple(sets, rows);
}

// Begin the cb.phasers walk over Object handles (the binding combat_k2_begin).
void k2_begin(std::vector<std::int64_t> ships, double dt, double now, bool use_memo, double drift_now, const py::dict& ctx) {
    cb::K2Context c;
    c.hooks = cb::installed_trace_hooks();
    k2_apply_ctx(c, ctx);
    // No "iids": the last session's table stands (the driver
    // sends it only when its key changed).
    cb::k2_kernel().begin(std::move(ships), dt, now, use_memo,
                          drift_now, std::move(c),
                          !ctx.contains("iids"));
    dauntless::host::k2_present::begin(dt);
}

// The session's walk: (DONE, refused_new) (the binding combat_k2_next).
py::tuple k2_next() {
    // Compute with the GIL released (THE GIL RELEASE), as
    // combat_k1_next: the kernel and the trace hooks touch no Python
    // object.
    k2_not_delivering("next()");
    cb::K2Record r = released_compute(ComputeSite::K2, [] {
        return cb::k2_kernel().next();
    });
    // No write goes to Python (native App layer Stage 3b: the rows
    // own every field K2 writes, k2_beams.h THE TRACE; Stage 3d:
    // and every value a damage pulse writes, spec 2026-11-14 §4.1).
    // The queue entries resolve their operands through the
    // session's applier context.
    if (!r.hits.empty() &&
        !dauntless::host::write_applier().has_context())
        throw std::logic_error(
            "combat K2: a damage pulse needs the applier context");
    k2_last_hits().clear();
    for (const cb::K2Hit& h : r.hits) {
        // HIT_PRESENT's has_shield_point (op 20): a bubble entry.
        bool bubble = false;
        for (const cb::DamageEntry& e : h.out.entries)
            if (e.kind == cb::DamageKind::HIT_PRESENT)
                bubble = e.ops[20].boolean;
        k2_last_hits().push_back(
            {h.bank, h.target, bubble, static_cast<int>(h.tier)});
    }
    // The queue entries in walk order (a firing bank's LOOP_STOP:
    // k2_beams.h, THE EFFECT QUEUE), each damage pulse's after the
    // entries made before it. Their resolution may run Python (a
    // test's registry): THE DELIVERY guard is up meanwhile.
    {
        const K2Delivering delivering;
        const std::span<const cb::K1Entry> all(r.entries);
        size_t done = 0;
        for (const cb::K2Hit& h : r.hits) {
            k1_append_entries(all.subspan(done, h.at_entry - done));
            damage_append_held(h.out.entries, h.source);
            done = h.at_entry;
        }
        k1_append_entries(all.subspan(done));
    }
    py::list fresh;
    for (size_t i = 0; i < static_cast<size_t>(cb::K2Refusal::kCount);
         ++i)
        if (r.refused_new & (std::uint32_t{1} << i))
            fresh.append(
                cb::k2_refusal_name(static_cast<cb::K2Refusal>(i)));
    return py::make_tuple(static_cast<int>(r.kind), fresh);
}

// Present the queued resting contacts; the presentation refusals new (the
// binding combat_k2_drain).
py::list k2_drain() {
    k2_not_delivering("drain()");
    // Every queued rest is presented here, in queue order
    // (k2_present.h: the shield splash, or the hull flash and
    // sparks; a rest naming a freed object skipped and
    // counted gone). What comes back: the presentation
    // refusals counted for the first time (E1 review M2).
    const std::vector<cb::K2Rest> rests =
        cb::k2_kernel().take_rests();
    dauntless::host::k2_present::present_all(rests);
    py::list fresh;
    for (const char* name :
         dauntless::host::k2_present::take_fresh())
        fresh.append(name);
    return fresh;
}

// End the session (it returned DONE) (the binding combat_k2_end).
void k2_end() {
    k2_not_delivering("end()");
    cb::k2_kernel().end();
}

// End the session whatever its state (the binding combat_k2_abandon).
void k2_abandon() {
    k2_not_delivering("abandon()");
    cb::k2_kernel().abandon();
}

// Whether a K2 session is open (the binding combat_k2_open).
bool k2_open() { return cb::k2_kernel().open(); }

// The K2 counts (the binding combat_k2_counts).
py::dict k2_counts() {
    const auto& c = cb::k2_kernel().counts();
    py::dict d;
    d["k2_records"] = c.records;
    // REFUSALS (k2_beams.h), every reason, zeros included.
    py::dict refusals;
    for (size_t i = 0; i < c.refusals.size(); ++i)
        refusals[cb::k2_refusal_name(static_cast<cb::K2Refusal>(i))] =
            c.refusals[i];
    d["k2_refusals"] = refusals;
    py::dict posed;
    posed["banks"] = c.posed_banks;
    posed["lock_aims"] = c.posed_lock_aims;
    d["k2_posed"] = posed;
    // What used to be records of their own (round trips): resting
    // contacts queued for the drain, offline stops logged as writes.
    d["k2_batched_contacts"] = c.batched_contacts;
    d["k2_logged_system_stop"] = c.logged_system_stop;
    // ... and (combat fire events §4.3) the logged system stops that
    // stopped a firing bank, firing banks' stops logged, and the
    // queue entries they produced.
    d["k2_logged_firing_system_stop"] = c.logged_firing_system_stop;
    d["k2_logged_bank_stop"] = c.logged_bank_stop;
    py::dict entries;
    for (size_t i = 0; i < c.entries.size(); ++i)
        entries[cb::k1_effect_name(static_cast<cb::K1Effect>(i))] =
            c.entries[i];
    d["k2_entries"] = entries;
    // Drained rests the drain presented, skipped as gone, and could
    // not present (k2_present.h).
    const auto& pc = dauntless::host::k2_present::counts();
    d["k2_present_native"] = pc.presented;
    d["k2_present_gone"] = pc.gone;
    d["k2_present_unpresentable"] = pc.unpresentable;
    // THE DAMAGE PULSE: pulses applied in the walk.
    d["k2_native_pulses"] = c.native_pulses;
    // THE BLOCKER: contacts a ship in the way took, banks a planet
    // stopped.
    py::dict blocked;
    blocked["ship"] = c.blocked_ship;
    blocked["planet"] = c.blocked_planet;
    d["k2_blocked"] = blocked;
    return d;
}

// The damage pulses returned since the last take (the binding combat_k2_take_hits).
std::int64_t k2_take_hits() { return cb::k2_kernel().take_hits(); }

// Begin _advance_weapons(ships, dt) for one tick (the binding combat_k0_begin).
void k0_begin(py::handle ships, double dt, double now) {
    // No override guard (phase 6 A2, Part A): each ship's
    // Object handle, then the kernel's plan.
    std::vector<std::int64_t> handles;
    if (!k0_ship_handles(ships.ptr(), handles))
        throw py::error_already_set();
    cb::K0Session& k = cb::k0_session();
    if (k.open())
        throw std::logic_error(
            "combat K0: a session is already open");
    k.begin(std::move(handles), dt, now);
}

// The K0 session's record, the whole walk: (DONE, refused_new) (the binding combat_k0_next).
py::tuple k0_next() {
    // Compute with the GIL released (THE GIL RELEASE), as
    // combat_k1_next: no CPython call inside the walk.
    cb::K0Record r = released_compute(ComputeSite::K0, [] {
        return cb::k0_session().next();
    });
    // No write goes to Python (native App layer Stage 3b: the rows
    // own every field K0 writes, k0_charging.h THE WRITES). Its
    // queue entries: THE EFFECT QUEUE, k0_charging.h.
    k0_append_entries(r.entries);
    py::list fresh;
    for (size_t i = 0; i < static_cast<size_t>(cb::K0Reason::kCount);
         ++i)
        if ((r.refused_new >> i) & 1u)
            fresh.append(
                cb::k0_reason_name(static_cast<cb::K0Reason>(i)));
    return py::make_tuple(static_cast<int>(r.kind), py::tuple(fresh));
}

// Close the K0 session (it returned DONE) (the binding combat_k0_end).
void k0_end() { cb::k0_session().end(); }

// Close the K0 session whatever its state (the binding combat_k0_abandon).
void k0_abandon() { cb::k0_session().abandon(); }

// Whether a K0 session is open (the binding combat_k0_open).
bool k0_open() { return cb::k0_session().open(); }

// The K0 counts (the binding combat_k0_counts).
py::dict k0_counts() {
    const auto& c = cb::k0_session().counts();
    py::dict d;
    d["k0_steps"] = c.steps;
    py::dict rec, why;
    for (size_t i = 0; i < c.records.size(); ++i)
        rec[cb::k0_kind_name(static_cast<cb::K0Kind>(i))] =
            c.records[i];
    for (size_t i = 0; i < c.refusals.size(); ++i)
        why[cb::k0_reason_name(static_cast<cb::K0Reason>(i))] =
            c.refusals[i];
    d["k0_records"] = rec;
    // What K0 refused (k0_charging.h REFUSALS): not charged or
    // reloaded that tick.
    d["k0_refusals"] = why;
    d["k0_logged_writes"] = c.logged_writes;
    // Watcher lines the mirror already held (phase 6 A2).
    d["k0_identical_writes"] = c.identical_writes;
    // Records K0 no longer returns (combat fire events §4.3): a firing
    // bank drained dry, a reload, a watcher line with checks -- and
    // the queue entries they produced, by kind.
    py::dict logged, entries;
    logged["deplete_stop"] = c.logged_deplete_stop;
    logged["reload"] = c.logged_reload;
    logged["watch"] = c.logged_watch;
    // ... and a holding tractor's stop (fire control native only).
    logged["hold_stop"] = c.logged_hold_stop;
    d["k0_logged"] = logged;
    for (size_t i = 0; i < c.entries.size(); ++i)
        entries[cb::k0_effect_name(static_cast<cb::K0Effect>(i))] =
            c.entries[i];
    d["k0_entries"] = entries;
    return d;
}

// One tractor force step over these Object handles, or the roster's (the
// binding combat_tractor_force_step).
py::tuple tractor_force_step(const std::optional<std::vector<std::int64_t>>& handles,
                             double dt) {
    roster::Handles ships;
    if (handles)
        ships.rows = *handles;
    else
        ships = roster::handles_of(roster::Kind::Ships, true);
    const cb::TractorForceResult r =
        released_compute(ComputeSite::Tractors, [&] {
            return cb::tractor_force_step(
                cb::mirror(), dauntless::transform_store(),
                ships.rows, dt);
        });
    py::list captures;
    for (const cb::TractorEngageCapture& c : r.captures)
        captures.append(py::make_tuple(
            c.system, c.kind,
            py::make_tuple(c.point[0], c.point[1], c.point[2])));
    return py::make_tuple(r.zero_velocity, captures, r.applied,
                          r.skipped, ships.row_less);
}

// The native per-frame beam feed (the binding combat_beam_feed; its ctx
// at the binding).
py::tuple beam_feed(py::handle ships, const py::dict& ctx) {
    // CPA-53: the main-thread check FIRST, before any argument is read or
    // anything written (T20 slice 20-Xa P4).
    dauntless::host::store_offmain::require_main("combat_beam_feed");
    static std::unordered_map<std::int64_t,
                              cb::K2Context::Iid> iids;
    std::vector<std::int64_t> handles;
    if (!k0_ship_handles(ships.ptr(), handles))
        throw py::error_already_set();
    dauntless::host::frames_rows::sync_manager();
    cb::K2Context k2;
    k2.hooks = cb::installed_trace_hooks();
    k2_apply_ctx(k2, ctx);
    if (ctx.contains("iids")) iids = std::move(k2.iids);
    cb::BeamFeedCtx c;
    c.view = ctx["view"].cast<std::int64_t>();
    c.origin = ctx["origin"].cast<std::array<double, 3>>();
    c.hooks = k2.hooks;
    c.npc_shields_off = k2.npc_shields_off;
    c.player = k2.player;
    c.use_memo = ctx["use_memo"].cast<bool>();
    c.width_mutator = ctx["width_mutator"].cast<double>();
    c.phaser_brightness = ctx["phaser_brightness"].cast<double>();
    c.tractor_brightness =
        ctx["tractor_brightness"].cast<double>();
    c.tractor_end_width_scale =
        ctx["tractor_end_width_scale"].cast<double>();
    // THE BLOCKER (beam_feed.h): K2's "planets", per call
    // (k2_apply_ctx's parse).
    c.planets = std::move(k2.planets);
    // The table is lent to the call and handed back, thrown
    // or not.
    std::vector<cb::BeamOut> phasers, tractors;
    cb::BeamSkips skips{};
    c.iids.swap(iids);
    try {
        cb::build_beam_feed(cb::mirror(), handles, c, phasers,
                            tractors, skips);
    } catch (...) {
        c.iids.swap(iids);
        throw;
    }
    c.iids.swap(iids);
    // beam_from_dict's conversions: every double through
    // float (pybind's float caster), num_sides an int.
    auto convert = [](const std::vector<cb::BeamOut>& in) {
        std::vector<renderer::PhaserBeamDescriptor> out;
        out.reserve(in.size());
        for (const cb::BeamOut& o : in) {
            renderer::PhaserBeamDescriptor b;
            auto f = [](double x) {
                return static_cast<float>(x);
            };
            b.emitter_world = {f(o.emitter[0]), f(o.emitter[1]),
                               f(o.emitter[2])};
            b.target_world = {f(o.target[0]), f(o.target[1]),
                              f(o.target[2])};
            b.color = {f(o.color[0]), f(o.color[1]),
                       f(o.color[2]), f(o.color[3])};
            b.width = f(o.width);
            b.u_tiles = f(o.u_tiles);
            b.num_sides = static_cast<int>(o.num_sides);
            b.taper_radius = f(o.taper_radius);
            b.taper_ratio = f(o.taper_ratio);
            b.taper_min_length = f(o.taper_min_length);
            b.taper_max_length = f(o.taper_max_length);
            b.perimeter_tile = f(o.perimeter_tile);
            b.texture_speed = f(o.texture_speed);
            b.end_width_scale = f(o.end_width_scale);
            out.push_back(b);
        }
        return out;
    };
    auto p = convert(phasers);
    auto t = convert(tractors);
    g_phaser_beams = std::move(p);
    g_tractor_beams = std::move(t);
    py::dict skipped;
    for (std::size_t i = 0; i < skips.size(); ++i)
        if (skips[i] != 0)
            skipped[cb::beam_skip_name(
                static_cast<cb::BeamSkip>(i))] = skips[i];
    return py::make_tuple(g_phaser_beams.size(),
                          g_tractor_beams.size(), skipped);
}

// The native per-frame torpedo feed (the binding combat_torpedo_feed; its
// ctx at the binding).
py::tuple torpedo_feed(const py::dict& ctx) {
    // CPA-53: the main-thread check FIRST (T20 slice 20-Xa P4).
    dauntless::host::store_offmain::require_main("combat_torpedo_feed");
    g_torpedo_lights_ready = false;
    dauntless::host::frames_rows::sync_manager();
    cb::TorpedoFeedCtx c;
    c.view = ctx["view"].cast<std::int64_t>();
    c.origin = ctx["origin"].cast<std::array<double, 3>>();
    c.brightness = ctx["brightness"].cast<double>();
    c.light_radius_scale =
        ctx["light_radius_scale"].cast<double>();
    c.light_intensity = ctx["light_intensity"].cast<double>();
    c.fade_start = ctx["fade_start"].cast<double>();
    c.cull = ctx["cull"].cast<double>();
    const py::object eye = ctx["eye"];
    if (!eye.is_none())
        c.eye = eye.cast<std::array<double, 3>>();
    c.expected_rows = ctx["expected_rows"].cast<std::int64_t>();
    std::vector<cb::TorpedoOut> torps;
    std::vector<cb::TorpedoLightOut> lights;
    cb::TorpedoSkips skips{};
    cb::build_torpedo_feed(cb::mirror(), c, torps, lights,
                           skips);
    // set_torpedoes' / set_dynamic_lights' conversions: every
    // double through float (pybind's float caster), the ints
    // (range-checked by the feed) and bool as they are.
    auto f = [](double x) { return static_cast<float>(x); };
    auto v3 = [&](const cb::Vec3& a) {
        return glm::vec3(f(a[0]), f(a[1]), f(a[2]));
    };
    auto v4 = [&](const std::array<double, 4>& a) {
        return glm::vec4(f(a[0]), f(a[1]), f(a[2]), f(a[3]));
    };
    std::vector<renderer::TorpedoDescriptor> out;
    out.reserve(torps.size());
    for (const cb::TorpedoOut& o : torps) {
        const cb::TorpedoVisual& v = *o.visual;
        renderer::TorpedoDescriptor t;
        t.world_pos = v3(o.position);
        t.core_texture = v.core_texture;
        t.core_color = v4(o.core_color);
        t.core_size_a = f(v.core_size_a);
        t.core_size_b = f(v.core_size_b);
        t.glow_texture = v.glow_texture;
        t.glow_color = v4(o.glow_color);
        t.glow_size_a = f(v.glow_size_a);
        t.glow_size_b = f(v.glow_size_b);
        t.glow_size_c = f(v.glow_size_c);
        t.flares_texture = v.flares_texture;
        t.flares_color = v4(o.flares_color);
        t.num_flares = static_cast<int>(v.num_flares);
        t.flares_size_a = f(v.flares_size_a);
        t.flares_size_b = f(v.flares_size_b);
        t.age = f(o.age);
        t.id = static_cast<int>(v.id);
        t.is_disruptor = v.is_disruptor;
        t.forward = v3(o.forward);
        t.shell_color = v4(v.shell_color);
        t.bolt_core_color = v4(v.bolt_core_color);
        t.bolt_length = f(v.bolt_length);
        t.bolt_width = f(v.bolt_width);
        out.push_back(std::move(t));
    }
    std::vector<renderer::DynamicLightDescriptor> lout;
    lout.reserve(lights.size());
    for (const cb::TorpedoLightOut& o : lights) {
        renderer::DynamicLightDescriptor l;
        l.pos_a = v3(o.position);
        l.pos_b = l.pos_a;  // a point light
        l.color = glm::vec3(f(o.color[0]), f(o.color[1]),
                            f(o.color[2]));
        l.radius = f(o.radius);
        l.intensity = f(o.intensity);
        lout.push_back(l);
    }
    // The explosion lights, from the native table in the
    // same frame space (vfx_bindings.h), for the blend.
    dauntless::host::vfx::explosion_light_descriptors(
        c.view, c.origin, g_explosion_lights_pending);
    g_torpedoes = std::move(out);
    g_torpedo_lights_pending = std::move(lout);
    g_torpedo_lights_ready = true;
    py::dict skipped;
    for (std::size_t i = 0; i < skips.size(); ++i)
        if (skips[i] != 0)
            skipped[cb::torpedo_skip_name(
                static_cast<cb::TorpedoSkip>(i))] = skips[i];
    return py::make_tuple(g_torpedoes.size(),
                          g_torpedo_lights_pending.size(),
                          skipped);
}

// The per-category light budget + set_dynamic_lights (the binding
// set_dynamic_lights_budgeted; its contract at the binding).
std::size_t set_dynamic_lights_budgeted(const py::list& emitters, const py::tuple& caps) {
    // CPA-53: the main-thread check FIRST (T20 slice 20-Xa P4).
    dauntless::host::store_offmain::require_main("set_dynamic_lights_budgeted");
    if (!g_torpedo_lights_ready)
        throw py::value_error(
            "set_dynamic_lights_budgeted: no torpedo feed "
            "pending (combat_torpedo_feed first)");
    g_torpedo_lights_ready = false;
    const auto c = caps.cast<std::tuple<std::int64_t,
        std::int64_t, std::int64_t, std::int64_t>>();
    const cb::LightBudget b{std::get<0>(c), std::get<1>(c),
                            std::get<2>(c), std::get<3>(c)};
    const std::vector<cb::LightPick> picks = cb::budget_lights(
        g_explosion_lights_pending.size(),
        g_torpedo_lights_pending.size(), emitters.size(), b);
    const std::size_t n = std::min(
        picks.size(), static_cast<std::size_t>(
                          renderer::kMaxDynamicLightsPerFrame));
    auto parse = [](const py::list& l, std::size_t i) {
        py::handle h = l[i];
        if (!py::isinstance<py::dict>(h))
            throw py::type_error(
                "set_dynamic_lights_budgeted: a light is not a "
                "dict");
        return dynamic_light_from_dict(
            py::reinterpret_borrow<py::dict>(h));
    };
    std::vector<renderer::DynamicLightDescriptor> out;
    out.reserve(n);
    for (std::size_t k = 0; k < n; ++k) {
        const cb::LightPick& p = picks[k];
        if (p.group == 0)
            out.push_back(g_explosion_lights_pending[p.index]);
        else if (p.group == 1)
            out.push_back(g_torpedo_lights_pending[p.index]);
        else
            out.push_back(parse(emitters, p.index));
    }
    g_dynamic_lights = std::move(out);
    return g_dynamic_lights.size();
}

// set_launch_module(row, module) (kernel_drivers.h; its Python binding
// combat_set_launch_module is deleted, T20 slice 20-G5b): the module a
// row's launch resolved to (k1_launch_modules), None dropping it; a handle no longer live is
// ignored (nothing would ever release its entry: combat_unregister has
// run). The launch cache (launch_cache.h) calls this body directly (T20
// slice 20-I2a).
void set_launch_module(std::int64_t row, PyObject* module) {
    if (!cb::mirror().valid(row)) return;
    auto& t = k1_launch_modules();
    PyObject* old = nullptr;
    if (auto it = t.find(row); it != t.end()) {
        old = it->second;
        t.erase(it);
    }
    if (module != Py_None) t[row] = Py_NewRef(module);
    Py_XDECREF(old);
}

// The hit tiers' names, by K2/K3 HitTier (K2's and K3's records).
constexpr const char* kK2Tiers[] = {"mesh", "sphere", "fallback", "origin"};

// ── The step scan's bindings (step_scan.h; T20 slice 20-I2b) ──────────────
// Each was its binding's lambda; moved out unchanged so the native step
// drivers (step_drivers.cc) call the C body, never the binding by name.

// A native roster, whole, for a walk that runs no Python between its
// members (Stage 4c, spec 2026-11-15-native-app-stage4c-rosters section
// 2.1): [(object, handle or -1)], kind by roster::parse_kind. The keys are
// owned as each set is read: no Python runs between a set's snapshot and
// those INCREFs, so every key is a live member. (The module's local
// roster_rows, moved here unchanged.)
std::vector<std::pair<py::object, std::int64_t>> roster_rows(roster::Kind kind) {
    roster::Cursor c;
    c.begin(kind);
    std::vector<std::pair<py::object, std::int64_t>> rows;
    while (c.next_set())
        for (std::size_t i = 0; i < c.pos.size(); ++i)
            rows.emplace_back(py::reinterpret_borrow<py::object>(si::member(c.members[c.pos[i]].key)),
                              c.handles[i]);
    c.clear();
    return rows;
}

// combat_step_roster(): the tick's Ships roster read, its handles held for
// the step scan.
py::list step_roster() {
    // Main thread only (ruling AB-2): released K3/K4 read the step state
    // this writes.
    dauntless::host::store_offmain::require_main("combat_step_roster");
    auto rows = roster_rows(roster::Kind::Ships);
    std::vector<std::int64_t> handles;
    handles.reserve(rows.size());
    py::list out;
    for (auto& [o, h] : rows) {
        out.append(std::move(o));
        handles.push_back(h);
    }
    cb::step_scan().hold_roster(std::move(handles));
    return out;
}

// combat_step_scan(obj_kind, kind_shift).
py::tuple step_scan(long long obj_kind, int kind_shift) {
    // Main thread only (ruling AB-2), as combat_step_roster.
    dauntless::host::store_offmain::require_main("combat_step_scan");
    PyObject* r = step_scan_ships(obj_kind, kind_shift);
    if (r == nullptr) throw py::error_already_set();
    return py::reinterpret_steal<py::tuple>(r);
}

bool step_roster_held() { return cb::step_scan().roster_held; }

std::uint64_t step_serial() { return cb::step_scan().serial; }

// combat_step_reset().
void step_reset() {
    // Main thread only (ruling AB-2), as combat_step_roster.
    dauntless::host::store_offmain::require_main("combat_step_reset");
    cb::step_scan().begin();
    cb::step_scan().drop_roster();
}

// ── The K3 kernel's bindings (k3_projectiles.h; T20 slice 20-I2b) ─────────
// Each was its binding's lambda; moved out unchanged so the native K3
// driver (step_drivers.cc) calls the C body, never the binding by name.

// combat_k3_begin(dt, clocks, use_memo, ctx).
void k3_begin(double dt, const std::array<double, 2>& clocks, bool use_memo,
              const py::dict& ctx) {
    if (!ctx.contains("n_active"))
        throw py::value_error("combat K3: ctx needs \"n_active\"");
    cb::K2Context c;
    c.hooks = cb::installed_trace_hooks();
    k2_apply_ctx(c, ctx);
    std::optional<std::uint64_t> serial;
    if (ctx.contains("scan_serial")) serial = ctx["scan_serial"].cast<std::uint64_t>();
    cb::k3_kernel().begin(dt, cb::GuideClocks{clocks[1], clocks[0]}, use_memo, std::move(c),
                          ctx["n_active"].cast<std::int64_t>(), !ctx.contains("iids"), serial);
}

// combat_k3_next(trace=False): (DONE, writes, expired, hits, refused_new).
py::tuple k3_next(bool trace) {
    // Compute with the GIL released (THE GIL RELEASE), as
    // combat_k2_next.
    cb::K3Record r = released_compute(ComputeSite::K3, [] {
        return cb::k3_kernel().next();
    });
    auto vec = [](const cb::Vec3& v) { return py::make_tuple(v[0], v[1], v[2]); };
    auto opt = [&vec](const std::optional<cb::Vec3>& v) -> py::object {
        return v ? py::object(vec(*v)) : py::object(py::none());
    };
    py::list expired, hits, fresh;
    // The write log, as Python objects, only when traced (the tests' seam,
    // as kernel M's `trace`): the kernel committed every write at DONE and
    // production reads none of it (the K3 driver, step_drivers.cc).
    // Untraced it is None.
    py::object writes_out = py::none();
    if (trace) {
        py::list writes;
        for (const cb::K3TorpWrite& w : r.writes)
            writes.append(py::make_tuple(
                w.torp, w.age, opt(w.last_seen), opt(w.last_tvel), opt(w.vel),
                w.mount ? py::object(py::make_tuple(w.mount->target, vec(w.mount->offset),
                                                    w.mount->sub))
                        : py::object(py::none())));
        writes_out = std::move(writes);
    }
    for (const std::int64_t t : r.expired) expired.append(t);
    for (const cb::K3Hit& h : r.hits)
        hits.append(py::make_tuple(h.torp, h.ship, vec(h.hit.point),
                                   kK2Tiers[static_cast<int>(h.hit.tier)], opt(h.hit.normal),
                                   opt(h.bubble), h.hit_is_bubble));
    for (size_t i = 0; i < static_cast<size_t>(cb::K3Refusal::kCount); ++i)
        if (r.refused_new & (std::uint32_t{1} << i))
            fresh.append(cb::k3_refusal_name(static_cast<cb::K3Refusal>(i)));
    return py::make_tuple(static_cast<int>(r.kind), writes_out, expired, hits, fresh);
}

void k3_end() { cb::k3_kernel().end(); }

// combat_k3_apply_hits(pulse): (hits applied, [refusal new, ...]).
py::tuple k3_apply_hits(const py::dict& pulse) {
    // THE HITS (k3_projectiles.h): every hit of the last DONE, computed
    // natively (a hit the chain cannot apply is refused); the rows own
    // every value a hit writes (Stage 3d, spec 2026-11-14 §4.1), so what
    // follows is the hits' entries, in order, their operands resolved
    // through the session's applier context. Returns the K3Refusal names
    // counted for the first time.
    cb::K2PulseCtx p = k2_pulse_ctx(pulse);
    std::vector<cb::K3Applied> out;
    // Its compute released and timed as K3's (k3.compute).
    const std::uint32_t fresh_bits = released_compute(ComputeSite::K3Hits, [&] {
        return cb::k3_kernel().apply_hits(p, out);
    });
    if (!out.empty() && !dauntless::host::write_applier().has_context())
        throw std::logic_error("combat K3: applying hits needs the applier context");
    for (const cb::K3Applied& a : out) damage_append_held(a.out.entries, a.source);
    py::list fresh;
    for (size_t i = 0; i < static_cast<size_t>(cb::K3Refusal::kCount); ++i)
        if (fresh_bits & (std::uint32_t{1} << i))
            fresh.append(cb::k3_refusal_name(static_cast<cb::K3Refusal>(i)));
    return py::make_tuple(out.size(), fresh);
}

void k3_abandon() { cb::k3_kernel().abandon(); }

bool k3_open() { return cb::k3_kernel().open(); }

py::dict k3_counts() {
    const auto& c = cb::k3_kernel().counts();
    py::dict d, refusals, guide, steer;
    d["k3_runs"] = c.runs;
    d["k3_records"] = c.records;
    // REFUSALS (k3_projectiles.h), every reason, zeros included.
    for (size_t i = 0; i < c.refusals.size(); ++i)
        refusals[cb::k3_refusal_name(static_cast<cb::K3Refusal>(i))] = c.refusals[i];
    d["k3_refusals"] = refusals;
    // The guide and steer_point refusals by detail (steer: every SteerWhy,
    // zeros included).
    for (const auto& [k, n] : c.guide_why) guide[py::str(k)] = n;
    for (size_t i = 0; i < c.steer_why.size(); ++i)
        steer[cb::steer_why_name(static_cast<cb::SteerWhy>(i))] = c.steer_why[i];
    d["k3_guide_reasons"] = guide;
    d["k3_steer_reasons"] = steer;
    d["k3_posed_steers"] = c.posed_steers;
    d["k3_native_attributions"] = c.native_attributions;
    // THE HITS: hits applied natively.
    d["k3_native_hits"] = c.native_hits;
    return d;
}

// combat_k4_eligible(player, max_count, prox_w, size_w) (k4_eligibility.h;
// moved out of its lambda unchanged, T20 slice 20-I2b): (indices or None,
// the refusal's name the first time it is counted or None).
py::object k4_eligible(std::int64_t player, std::int64_t max_count, double prox_w,
                       double size_w) {
    const cb::K4Result r = released_compute(ComputeSite::K4, [&] {
        return cb::k4_eligible(cb::mirror(), cb::step_scan(), player, max_count, prox_w, size_w);
    });
    auto& c = cb::k4_counts();
    ++c.runs;
    if (!r.ok) {
        // A refusal: nothing eligible (hull only), indices None. The reason
        // as a str the first time it is counted, else None.
        const auto i = static_cast<size_t>(r.why);
        ++c.refusals[i];
        const std::uint32_t bit = std::uint32_t{1} << i;
        const bool first = !(c.reported & bit);
        c.reported |= bit;
        return py::make_tuple(py::none(), first ? py::object(py::str(cb::k4_refusal_name(r.why)))
                                                : py::object(py::none()));
    }
    PyObject* l = PyList_New(static_cast<Py_ssize_t>(r.indices.size()));
    if (l == nullptr) throw py::error_already_set();
    for (size_t i = 0; i < r.indices.size(); ++i) {
        PyObject* v = PyLong_FromLongLong(r.indices[i]);
        if (v == nullptr) {
            Py_DECREF(l);
            throw py::error_already_set();
        }
        PyList_SET_ITEM(l, static_cast<Py_ssize_t>(i), v);
    }
    return py::make_tuple(py::reinterpret_steal<py::object>(l), py::none());
}

}  // namespace dauntless::host::kbind

// combat_unregister's body (combat_drain.h; T20 slice 20-F2: the drain's
// free calls it directly). Throws as the binding raised: std::logic_error
// inside a released compute, the mirror's refusal for a freed or stale
// handle.
namespace dauntless::host::combat_drain {
void unregister_row(std::int64_t h) {
    namespace cb = dauntless::combat;
    // THE COMPUTE TRIPWIRE first (mirror.h): nothing below may change while
    // a released compute runs.
    cb::refuse_during_compute("combat_unregister");
    // Its launch module first, so a throwing unregister (a freed or stale
    // handle) cannot keep the reference.
    k1_launch_module_release(h);
    cb::collision_store().forget(cb::kCollObject, h);
    // The render feed's per-handle state (render_feed.h): the ship cache's
    // iids of this row, the glow states and the emitter registrations
    // naming it (as the ship or a region's / an emitter's subsystem) and its
    // dark flag.
    cb::ship_feed_cache().forget_handle(h);
    cb::glow_cache().forget_handle(h);
    cb::emitter_store().forget_handle(h);
    cb::dark_state().forget(h);
    // Its row object entry (combat_write_apply.h): from here the handle
    // finds nothing, the object alive or not.
    dauntless::host::rowobj::forget(h);
    cb::mirror().unregister_row(h);
}
}  // namespace dauntless::host::combat_drain

PYBIND11_MODULE(_dauntless_host, m) {
    m.doc() = "dauntless renderer + sim host bindings";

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
          [](const std::string& root) { renderer::set_game_root(root); },
          py::arg("root"),
          "Absolute path to the BC game install. Every relative asset path "
          "the renderer resolves is joined onto this. Default is the literal "
          "\"game\" (cwd-relative). Callable more than once.");

    m.def("set_project_asset_root",
          [](const std::string& root) { renderer::set_project_asset_root(root); },
          py::arg("root"),
          "Absolute path to the checkout's native/assets: project-authored "
          "renderer textures (the collision-scuff normal map) resolve against "
          "this, never the BC install. Pushed at boot beside set_game_root.");

    m.def("prewarm_scuff_normal_texture",
          []() { renderer::ensure_scuff_normal_texture(); },
          "Load the collision-scuff normal map now rather than on the first "
          "scuff drawn: 12.6 MB, ~0.6 s in that frame in Debug "
          "(perf-register P-11). Call after set_project_asset_root, with the "
          "GL context current.");

    m.def("set_asset_overrides",
          [](const std::map<std::string, std::string>& overrides) {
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
              py::dict d;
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
              d["have_prev_viewproj"]     = g_have_prev_viewproj;
              d["render_origin"] = py::make_tuple(
                  g_render_origin.x, g_render_origin.y, g_render_origin.z);
              d["dust_motion_history"] =
                  g_dust_pass ? g_dust_pass->has_motion_history() : false;
              // The legacy volumetric pass only; the system pass (which draws
              // the volumes with Volumetric Nebulae on) keeps no history
              // since 2026-10-19.
              d["nebula_history"] =
                  g_nebula_volumetric_pass
                  && g_nebula_volumetric_pass->has_history();
              d["letterbox_covered"]      = renderer::letterbox::covered();
              d["sky_dirty"]              = g_sky_dirty;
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
    m.def("frame", &frame);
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
          "loader does; a parse failure or refusal raises RuntimeError.");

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
              if (g_dust_pass) g_dust_pass->reset_motion_history();
              if (g_nebula_volumetric_pass)
                  g_nebula_volumetric_pass->reset_history();
              g_have_prev_viewproj = false;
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
              sync_instance_transforms_from_store();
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
              // Resolve a slot name to a GL texture id. "neutral" (or any
              // unknown slot) -> 0, which the renderer falls back to the head's
              // own base texture for.
              auto gid = [&](const std::string& slot) -> std::uint32_t {
                  if (slot == "neutral") return 0u;
                  auto it = m->face_textures.find(slot);
                  return it != m->face_textures.end()
                      ? m->textures[static_cast<std::size_t>(it->second)].id()
                      : 0u;
              };
              g_world.set_officer_face(id, gid(slot_a), gid(slot_b), mix);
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
    // Bind a clip onto an instance's channel table. Returns bones bound
    // (0 = dead clip on this skeleton — BC's silent no-op).
    auto bind_instance_clip = [](scenegraph::InstanceId id, int clip_index,
                                 const renderer::BindOptions& opts) -> int {
        scenegraph::Instance* in = g_world.get(id);
        if (!in) return 0;
        const assets::Model* m = resolve_model(in->model_handle);
        if (!m) return 0;
        return renderer::bind_clip(*in, *m, clip_index, opts, glfwGetTime());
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
                                       glfwGetTime(), loop, reverse);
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
                                       glfwGetTime(), loop, reverse);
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
              if (!g_window) return;  // mask upload needs the GL context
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
              if (!g_planet_detail) return 0;
              auto target = g_planet_detail->target();
              if (!target) return 0;
              const scenegraph::Instance* inst = g_world.get(*target);
              return inst ? inst->surface.type : 0;
          },
          "The planet surface-detail clipmap's current target's Surface.type, "
          "or 0 (none) with no target.");
    m.def("get_surface_type_params",
          [](int type) {
              if (type < 0 || type > 5)
                  throw py::value_error("get_surface_type_params: type out of range");
              return type_params_to_dict(renderer::planet_detail::live_params(
                  static_cast<renderer::planet_detail::SurfaceType>(type)));
          },
          py::arg("type"),
          "The live (dev-tunable) TypeParams for one surface type, as a dict.");
    m.def("set_surface_type_params",
          [](int type, py::dict params) {
              if (type < 0 || type > 5)
                  throw py::value_error("set_surface_type_params: type out of range");
              apply_type_params_from_dict(renderer::planet_detail::live_params(
                  static_cast<renderer::planet_detail::SurfaceType>(type)), params);
          },
          py::arg("type"), py::arg("params"),
          "Write named fields into live_params(type); unknown keys raise. Shape "
          "fields (base_wavelength_gu, max_octaves, gain, ridged, amplitude, "
          "crack_width, stretch, warp) change the baked field's shape_hash, "
          "which PlanetDetailPass detects and cold-refills; the other fields "
          "apply at the next bake with no extra wiring.");
    m.def("set_planet_detail_budget",
          [](long long cost) { if (g_planet_detail) g_planet_detail->set_budget(cost); },
          py::arg("cost"),
          "Per-frame bake cost budget for the planet surface-detail clipmap "
          "(spec default 65536*8).");
    m.def("set_planet_detail_debug",
          [](bool on) { if (g_planet_detail) g_planet_detail->set_debug(on); },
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
                      "(asset upload needs a GL context)");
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
          [](unsigned long long h) { if (g_bridge_pass) g_bridge_pass->set_viewscreen_model(h); });
    m.def("set_viewscreen_off_texture",
          [](const std::string& path) {
              if (g_bridge_pass) g_bridge_pass->set_viewscreen_off_texture(path);
          }, py::arg("path"));
    m.def("set_viewscreen_enabled",
          [](bool on) { g_viewscreen_enabled = on; });
    m.def("set_viewscreen_brightness",
          [](float b) { if (g_bridge_pass) g_bridge_pass->set_viewscreen_brightness(b); },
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

    m.def("set_bridge_ambient_scale",
          [](float s) {
              g_bridge_ambient_scale = s;
              if (g_bridge_pass) g_bridge_pass->set_alert_ambient_scale(s);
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
              if (g_bridge_pass) g_bridge_pass->set_alert_level(level);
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
              if (g_bridge_pass)
                  g_bridge_pass->set_ao_settings(renderer::ao_settings_for(g_bridge_quality));
          },
          py::arg("level"),
          "Bridge rendering quality: 0 Low, 1 Medium (default), 2 High. "
          "Out-of-range clamps. Drives the bridge AO's sample count and "
          "target resolution scale.");

    m.def("reload_bridge_panels",
          [] {
              if (g_bridge_pass) g_bridge_pass->reload_panels();
          },
          "Developer reload: re-probe every Lottie bridge panel's files and "
          "clear the warning set. No-op before the bridge pass exists.");

    m.def("set_bridge_ao_tuning",
          [](float radius, float strength, float bias, float bias_dist,
             float bias_facing, float min_len, float main_direct,
             float main_final, int detail_samples,
             float detail_radius, float detail_strength, float detail_bias,
             float detail_direct, float detail_final) {
              g_bridge_ao_tuning = {radius, strength, bias, bias_dist,
                                    bias_facing, min_len, main_direct,
                                    main_final, detail_samples,
                                    detail_radius, detail_strength, detail_bias,
                                    detail_direct, detail_final};
              if (g_bridge_pass) g_bridge_pass->set_ao_tuning(g_bridge_ao_tuning);
          },
          py::arg("radius"), py::arg("strength"), py::arg("bias"),
          py::arg("bias_dist"), py::arg("bias_facing"), py::arg("min_len"),
          py::arg("main_direct"), py::arg("main_final"),
          py::arg("detail_samples"), py::arg("detail_radius"),
          py::arg("detail_strength"), py::arg("detail_bias"),
          py::arg("detail_direct"), py::arg("detail_final"),
          "Bridge AO kernel look (renderer::BridgeAoTuning): the main kernel's "
          "radius/strength/bias, its distance bias and how far that is scaled "
          "by grazing (0..1), its shortest sample as a fraction of the radius, "
          "how much of it darkens spot/area diffuse or applies after the "
          "diffuse ceiling (0..1), the small detail kernel (0 samples = off) and how much of it also "
          "darkens spot/area diffuse or applies after the diffuse ceiling (0..1). "
          "Developer dials.");

    m.def("bridge_quality",
          [] { return static_cast<int>(g_bridge_quality); },
          "Current bridge rendering quality level (see set_bridge_quality).");

    m.def("set_bridge_debug_view",
          [](int v) {
              if (!dauntless::is_developer_mode()) return;
              v = std::clamp(v, 0, 11);
              g_bridge_debug_view = v;
              if (g_bridge_pass)
                  g_bridge_pass->set_debug_view(
                      static_cast<renderer::BridgeDebugView>(v));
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
              if (instance_id.is_none()) { g_bridge_pass->clear_material_overrides(); return; }
              scenegraph::Instance* inst = nullptr;
              try {
                  inst = g_world.get(instance_id.cast<scenegraph::InstanceId>());
              } catch (const py::cast_error&) {
                  inst = nullptr;   // not an InstanceId: treated as stale
              }
              if (inst == nullptr) { g_bridge_pass->clear_material_overrides(); return; }
              std::vector<renderer::BridgeMaterialOverride> v;
              v.reserve(overrides.size());
              for (const auto& [mesh, r, mt] : overrides) v.push_back({mesh, r, mt});
              g_bridge_pass->set_material_overrides(inst->model_handle, std::move(v));
          },
          py::arg("instance_id"), py::arg("overrides"),
          "Per-mesh roughness/metalness overrides for the bridge (mesh, rough, metal; "
          "< 0 = none). None or a stale id clears. Never raises.");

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
    m.def("set_bridge_spots",
          [](const std::vector<std::tuple<std::tuple<float, float, float>,
                                          std::tuple<float, float, float>,
                                          float, float, float,
                                          std::tuple<float, float, float>,
                                          float>>& spots,
             py::object captures) -> std::size_t {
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
                  v.push_back(sp);
              }
              const std::size_t cap = static_cast<std::size_t>(renderer::kBridgeMaxSpots);
              if (!g_bridge_pass) return invalid + (v.size() > cap ? v.size() - cap : 0);
              return invalid + g_bridge_pass->set_spots(std::move(v));
          },
          py::arg("spots"), py::arg("captures") = py::none(),
          "Static bridge spot lights: [(pos3, dir3, inner_deg, outer_deg, range, "
          "(r, g, b), intensity)]; inner_deg/outer_deg are HALF-angles from the "
          "axis. Spots with any non-finite value are dropped; the rest keep the "
          "first 32. Returns the dropped count (invalid + over the cap). Marks "
          "the reflection probes dirty when the list differs from the current "
          "one (never for an identical list). Never raises for a stale state. "
          "captures (optional): [((r,g,b) green, (r,g,b) yellow/red)] per spot, x "
          "its intensity: what each probe capture sees; the live colour "
          "(set_bridge_spot_colours) then never recaptures (spec "
          "2026-10-08-bridge-emitters §11.4). A length mismatch ignores them.");

    m.def("set_bridge_spot_colours",
          [](const std::vector<std::tuple<float, float, float>>& radiance) {
              if (!g_bridge_pass) return;
              std::vector<glm::vec3> v;
              v.reserve(radiance.size());
              for (const auto& [r, g, b] : radiance) v.emplace_back(r, g, b);
              g_bridge_pass->set_spot_radiance(v);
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
              if (!g_bridge_pass) return invalid + (v.size() > cap ? v.size() - cap : 0);
              return invalid + g_bridge_pass->set_area_lights(std::move(v));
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
              g_bridge_pass->set_area_radiance(v);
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
              if (inst == nullptr) { g_bridge_pass->clear_glow(); return; }
              std::vector<renderer::BridgeGlow> v;
              v.reserve(glow.size());
              for (const auto& [mesh, src, rgb, level] : glow) {
                  const glm::vec3 c(std::get<0>(rgb), std::get<1>(rgb), std::get<2>(rgb));
                  if (src < 0 || src > 2 || !std::isfinite(c.x) || !std::isfinite(c.y) ||
                      !std::isfinite(c.z) || !std::isfinite(level))
                      continue;
                  v.push_back({mesh, src, c, level});
              }
              g_bridge_pass->set_glow(inst->model_handle, std::move(v));
          },
          py::arg("instance_id"), py::arg("glow"),
          "Per-mesh emitter glow for the bridge (spec 2026-10-08-bridge-emitters "
          "§11.2): [(mesh, src 0 emissive map / 1 albedo / 2 flat, (r,g,b) display "
          "space, level)]. None or a stale id clears; invalid entries are dropped. "
          "Never dirties the probes; never raises.");

    m.def("set_bridge_pbr_enabled",
          [](bool on) {
              if (!dauntless::is_developer_mode() || !g_bridge_pass) return;
              g_bridge_pass->set_pbr_enabled(on);
          },
          py::arg("on"), "Developer-only A/B: bridge PBR on/off (default on).");

    // Bridge reflection probes (spec 2026-10-08-bridge-emitters §9.3, plan
    // 2026-10-09-bridge-pbr Task 6). Production: NOT developer-gated. Before
    // init() they only stash their values, which init() applies.
    m.def("set_bridge_probe_origin",
          [](std::tuple<float, float, float> p) {
              g_bridge_probe.origin = glm::vec3(std::get<0>(p), std::get<1>(p),
                                                std::get<2>(p));
              if (g_bridge_pass) g_bridge_pass->set_probe_origin(g_bridge_probe.origin);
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
              if (g_bridge_pass) g_bridge_pass->set_probe_scales(g_bridge_probe.scales);
          },
          py::arg("scales"),
          "Ambient multipliers the five state probes (green, yellow, red, "
          "offline, special) are captured with (x the bridge lighting's "
          "ambient). Take effect at the next capture.");

    m.def("set_bridge_probe_layers",
          [](const std::vector<int>& states,
             const std::vector<std::uint64_t>& identities) -> std::size_t {
              if (identities.size() != states.size())
                  throw py::value_error(
                      "set_bridge_probe_layers needs one identity per state");
              if (!g_bridge_pass) return 0;
              return g_bridge_pass->set_probe_layers(states, identities);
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
              if (inst == nullptr) { g_bridge_pass->clear_glow_captures(); return; }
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
                  g_bridge_pass->clear_glow_captures();
                  return;
              }
              g_bridge_pass->set_glow_captures(inst->model_handle, std::move(v));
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
              if (g_bridge_pass) g_bridge_pass->set_probe_state(state, dt);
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
              if (g_bridge_pass) g_bridge_pass->set_layer_values(std::move(v));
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
              d["capture_pending"] = g_bridge_probe.capture_pending;
              return d;
          },
          "Read-only test snapshot of the process-wide probe stash the "
          "set_bridge_probe_* bindings write (it survives shutdown()/init() by "
          "design): origin, scales, capture_pending.");

    m.def("bridge_probe_state",
          []() -> py::object {
              if (!g_bridge_pass) return py::none();
              py::dict d;
              const glm::vec3 o = g_bridge_pass->probe_origin();
              d["origin"] = py::make_tuple(o.x, o.y, o.z);
              py::tuple sc(renderer::kBridgeStates);
              for (int i = 0; i < renderer::kBridgeStates; ++i)
                  sc[static_cast<std::size_t>(i)] = g_bridge_pass->probe_scale(i);
              d["scales"] = sc;
              d["probe_count"] = g_bridge_pass->probe_count();
              d["capture_pending"] = !g_bridge_pass->probes_settled();
              d["probes_valid"] = g_bridge_pass->probes_valid();
              d["alert_ambient_scale"] = g_bridge_pass->alert_ambient_scale();
              d["alert_level"] = g_bridge_pass->alert_level();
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
          "alert_ambient_scale, alert_level, base_weights (each state base's "
          "cross-fade weight); None before init().");

    m.def("bridge_probe_signatures",
          []() -> py::object {
              if (!g_bridge_pass) return py::none();
              py::list l;
              for (int i = 0; i < g_bridge_pass->probe_count(); ++i)
                  l.append(py::int_(g_bridge_pass->probe_signature(i)));
              return l;
          },
          "Test/diagnostic: the input signature of every probe (kBridgeStates "
          "bases, then one per layer); None before init().");

    m.def("request_bridge_probe_capture",
          [] {
              if (g_bridge_pass) g_bridge_pass->request_probe_capture();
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
          [](double t) { if (g_bridge_pass) g_bridge_pass->set_wall_time(t); },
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
              if (!renderer::backdrops_equal(next, g_backdrops)) {
                  g_sky_dirty = true;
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
              // Validated above even with the host down; the upload needs GL.
              if (!g_system_nebula_pass) return;
              g_system_nebula_pass->set_profile(p, look);
          },
          py::arg("profile"),
          "Set (dict) or clear (None) the system-scale nebula profile: keys "
          "r, nebula (lists, GU / 0-1), k_sys, star_radius, cloud_rgb, "
          "star_rgb (3-tuples), optional g, floor, scatter, far_gu. Builds "
          "(CPU, seconds; cached per session, see system_nebula_prebuild) "
          "and uploads the far-field table. Drawn "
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
              if (g_far_pass) g_far_pass->set_atlas_paths(g_far_atlas_paths);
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
              // shadow casters. Read by frame_profiler.hull_summary.
              py::dict d;
              const renderer::HullDrawStats none;
              const renderer::HullDrawStats& o = g_submitter ? g_submitter->opaque_stats() : none;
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
              if (g_far_pass) g_far_pass->prefetch_atlases();
          },
          "Queue every impostor atlas the far pass has not loaded, failed "
          "or queued for decoding on worker threads (at most "
          "kMaxAtlasDecodesInFlight, which take queued atlases themselves "
          "until none is left). No GL work; a no-op with no far pass.");
    m.def("far_pump_atlas_uploads",
          [](int max_uploads) {
              return g_far_pass ? g_far_pass->pump_atlas_uploads(max_uploads) : 0;
          },
          py::arg("max_uploads"),
          "Upload at most `max_uploads` prefetched atlases whose decode has "
          "finished (never waits) and return how many are still pending "
          "(queued, decoding, or decoded and not uploaded); 0 with no far "
          "pass.");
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
              if (g_cloak_pass) {
                  g_cloak_pass->set_strength(strength);
                  g_cloak_pass->set_dispersion(dispersion);
                  g_cloak_pass->set_tint({tint[0], tint[1], tint[2]});
                  g_cloak_pass->set_opacity_floor(opacity_floor);
                  g_cloak_pass->set_opacity_ceiling(opacity_ceiling);
                  g_cloak_pass->set_shimmer_amp(shimmer_amp);
                  g_cloak_pass->set_shimmer_speed(shimmer_speed);
                  g_cloak_pass->set_vertex_wobble(vertex_wobble);
                  g_cloak_pass->set_normal_bias(normal_bias);
              }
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
              if (g_dust_pass) g_dust_pass->set_enabled(enabled);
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
              if (enabled) {
                  g_nfprobe_frames = 0;
                  g_nfprobe_hits   = 0;
                  g_nfprobe_dumps  = 0;
                  g_nfprobe_last_cells.clear();
              }
              g_nfprobe_dump_pending = false;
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
    // Per-pass CPU + GPU timings for the render half of the frame. Off by
    // default; enabling allocates GL timer queries lazily on the next frame.
    m.def("profiler_set_enabled",
          [](bool enabled) { renderer::frame_timer().set_enabled(enabled); },
          py::arg("enabled"),
          "Enable/disable per-pass frame timing. Off by default. Toggling "
          "either way clears the accumulated averages.");
    m.def("profiler_enabled",
          []() { return renderer::frame_timer().enabled(); },
          "True when per-pass frame timing is recording.");
    m.def("profiler_set_gpu_enabled",
          [](bool enabled) {
              renderer::frame_timer().set_gpu_requested(enabled);
          },
          py::arg("enabled"),
          "Opt in to GPU timer queries. Off by default: on Apple's GL they "
          "make the CPU wait for the GPU, adding about the GPU frame time, "
          "so a GPU-timed capture is not a frame-time measurement "
          "(docs/reference/engine/perf-register.md, M-6).");
    m.def("profiler_gpu_enabled",
          []() { return renderer::frame_timer().gpu_requested(); },
          "True when GPU timing has been requested.");
    m.def("profiler_set_gpu_focus",
          [](std::vector<std::string> names) {
              renderer::frame_timer().set_gpu_focus(std::move(names));
          },
          py::arg("names"),
          "Nested scopes to GPU-time under GL_TIME_ELAPSED, which otherwise "
          "times only the top-level passes (perf-register.md M-1). The "
          "enclosing top-level pass's query is split around each one, so its "
          "own total is unchanged. Empty = top-level only (the default).");
    m.def("profiler_reset",
          []() { renderer::frame_timer().reset(); },
          "Drop all accumulated averages and the scope table.");
    m.def("set_swap_interval",
          [](int interval) {
              if (!g_window) {
                  throw std::runtime_error(
                      "set_swap_interval: init must be called first");
              }
              g_window->set_swap_interval(interval);
          },
          py::arg("interval"),
          "Buffer-swap interval: 1 = vsync, 0 = uncapped. A visible window "
          "defaults to 1 and a hidden one to 0. Turn it off for a profiling "
          "capture -- a vsync-capped frame measures the monitor.");
    m.def("swap_interval",
          []() { return g_window ? g_window->swap_interval() : -1; },
          "The interval currently set, or -1 when there is no window. The "
          "profiler reports this rather than assuming vsync.");
    m.def("profiler_scopes",
          []() {
              // One list of dicts per resolved frame, in pass order. Values are
              // EMA-smoothed milliseconds; `calls` is the raw count from the
              // last resolved frame, so a pass that ran twice (exterior +
              // viewscreen RTT) is visible as such rather than averaged away.
              py::list out;
              for (const auto& r : renderer::frame_timer().results()) {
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
          "Per-pass render timings from the last resolved frame.");
    m.def("profiler_last_frame_raw",
          []() {
              // RAW CPU ms of the frame just closed -- not smoothed, not
              // lagged. The spike log reads one long frame's own numbers.
              py::list scopes;
              const auto& t = renderer::frame_timer();
              for (const auto& r : t.last_frame_raw()) {
                  py::dict d;
                  d["name"]   = r.name;
                  d["cpu_ms"] = r.cpu_ms;
                  d["calls"]  = r.calls;
                  d["depth"]  = r.depth;
                  scopes.append(std::move(d));
              }
              py::dict out;
              out["cpu_ms"] = t.last_frame_raw_cpu_ms();
              out["scopes"] = scopes;
              return out;
          },
          "The last frame's raw (un-smoothed) render CPU times, no GPU.");
    m.def("profiler_frame",
          []() {
              py::dict d;
              const auto& t = renderer::frame_timer();
              d["cpu_ms"] = t.frame_cpu_ms();
              // Whole-frame GPU: first-timestamp-to-last under GL_TIMESTAMP
              // (scopes nest, so a sum would double-count); the sum of the
              // sequential top-level spans under GL_TIME_ELAPSED.
              d["gpu_ms"] = t.frame_gpu_ms();
              using GpuTimer = renderer::FrameTimer::GpuTimer;
              const GpuTimer timer = t.gpu_timer();
              d["gpu_timer"] = timer == GpuTimer::Timestamp ? "timestamp"
                             : timer == GpuTimer::Elapsed   ? "elapsed"
                                                            : "none";
              d["gpu_queries"] = t.gpu_queries_active();
              // False = CPU-only by choice (the default), not a dead driver.
              d["gpu_requested"] = t.gpu_requested();
              // Nested scopes timed by splitting their top-level pass's query.
              py::list focus;
              for (const auto& f : t.gpu_focus()) focus.append(f);
              d["gpu_focus"] = focus;
              // What the driver declared (GL_QUERY_COUNTER_BITS), -1 until the
              // first enabled frame has read it.
              d["timestamp_bits"] = t.timestamp_bits();
              d["elapsed_bits"] = t.elapsed_bits();
              d["timestamp_queries"] = t.timestamp_queries_issued();
              d["frames"] = t.frames_resolved();
              d["enabled"] = t.enabled();
              // Reported, not assumed: a hidden window already runs uncapped,
              // so a report that hard-coded "present is the vsync wait" was
              // telling every headless capture the opposite of the truth.
              d["swap_interval"] = g_window ? g_window->swap_interval() : -1;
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
              // MUST be guarded on g_window. query_gl_caps calls glGetIntegerv,
              // and with no context glad's function pointer is null -- calling
              // this before init() SEGFAULTS the interpreter rather than
              // raising. Returning 0 makes the UI offer no MSAA segments,
              // which is the correct answer for "no context".
              if (!g_window) return 0;
              return renderer::query_gl_caps().max_samples;
          },
          "GL_MAX_SAMPLES for this context -- the ceiling the UI offers. "
          "Returns 0 before init(), when there is no context to ask.");

    m.def("dust_set_density",
          [](int count) {
              if (g_dust_pass) g_dust_pass->set_density(count);
          },
          py::arg("count"),
          "TEST-ONLY (no engine caller since renderer.set_dust_density "
          "went; tests/host/test_dust_bindings.py): reseed the dust "
          "particle buffer with `count` particles (clamped to [0, 50000]).");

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
              g_shield_pass->register_ship(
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
              if (g_shield_pass) g_shield_pass->unregister_ship(id);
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
          "{source, content_hash, meshes:[{mesh, block, name, node_chain, "
          "textures, material, maps}]} for an instance's model, or None for a "
          "stale id. name / node_chain / textures are BYTES (decode with "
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
              dauntless::apply_bridge_highlight(
                  g_bridge_highlight, g_bridge_pass.get(),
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
              for (const auto& r : inst->hull_damage.records()) {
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
              for (const auto& dc : inst->decals.slots()) {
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
                      return renderer::plating::build_damage_list(i.hull_damage,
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
                  inst.decals.tick(time);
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
              std::uint8_t rgba[4] = {0, 0, 0, 0};
              glReadBuffer(GL_FRONT);
              glReadPixels(x, y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
              glReadBuffer(GL_BACK);  // restore default
              return std::make_tuple(rgba[0], rgba[1], rgba[2], rgba[3]);
          },
          py::arg("x"), py::arg("y"));

    // Test/debug helper: return the current framebuffer size.
    m.def("request_frame_png",
          [](const std::string& path) { g_frame_png_path = path; },
          py::arg("path"),
          "Write the next finished frame (default framebuffer, overlay "
          "included) to `path` as a PNG, once. Developer diagnostics: the "
          "unattended runs' before/after screenshots (dev_scripted_run).");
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
          "Initialise CEF and create the OSR overlay browser. "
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
          []() { dauntless::ui_cef::composite(); },
          "Blit the latest CEF bitmap over the current framebuffer.");

    m.def("cef_shutdown",
          []() { dauntless::ui_cef::shutdown(); },
          "Tear down CEF. Call before the GL context is destroyed.");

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

    // ── Transform store ──────────────────────────────────────────────────────
    // Authoritative position/rotation for every ObjectClass. See
    // docs/superpowers/specs/2026-09-05-native-transform-ownership-design.md.
    // THE COMPUTE TRIPWIRE (mirror.h compute_depth; Stage 11+12 Task A1):
    // the alloc, free and set doors throw std::logic_error (RuntimeError)
    // while a compute is released, as register_row does: a released kernel
    // (kernel M) reads and writes the store.
    // THE OFF-MAIN RULE (store_offmain.h; Stage 11+12 Task A2, ruling 6):
    // off the main thread the set doors queue a record
    // and the free is deferred, all applied in order by native_combat.drain()
    // -- the store is never touched there, so a released compute never sees
    // another thread's write -- and the alloc raises. The tripwire guards
    // the main-thread halves (the alloc's first: a refusal names the
    // compute, as before).
    namespace so = dauntless::host::store_offmain;
    const auto main_thread = []() {
        const int main = so::on_main_thread();
        if (main < 0) throw py::error_already_set();
        return main == 1;
    };
    m.def("transform_alloc", [main_thread]() {
              dauntless::combat::refuse_during_compute("transform_alloc");
              if (!main_thread())
                  throw std::runtime_error(
                      "transform_alloc: off the main thread "
                      "(the main thread)");
              return dauntless::transform_store().alloc();
          },
          "Allocate a transform slot. Returns (index, generation). Main thread "
          "only (RuntimeError off it).");

    m.def("transform_free",
          [main_thread](std::uint32_t i, std::uint32_t g) {
              if (!main_thread()) return so::queue_free(i, g);
              dauntless::combat::refuse_during_compute("transform_free");
              dauntless::transform_store().free(i, g);
          },
          py::arg("index"), py::arg("generation"),
          "Release a transform slot. Raises RuntimeError if the handle is stale. "
          "Off the main thread: deferred to native_combat.drain().");

    m.def("transform_get_position",
          [](std::uint32_t i, std::uint32_t g) {
              return dauntless::transform_store().position(i, g);
          },
          py::arg("index"), py::arg("generation"));

    m.def("transform_set_position",
          [main_thread](std::uint32_t i, std::uint32_t g, double x, double y, double z) {
              if (!main_thread()) return so::queue_position(i, g, x, y, z);
              dauntless::combat::refuse_during_compute(
                  "transform_set_position");
              dauntless::transform_store().set_position(i, g, x, y, z);
              so::note_main_position(i);   // supersedes a queued write (W-3)
          },
          py::arg("index"), py::arg("generation"),
          py::arg("x"), py::arg("y"), py::arg("z"),
          "Off the main thread: queued for native_combat.drain().");

    m.def("transform_get_rotation",
          [](std::uint32_t i, std::uint32_t g) {
              return dauntless::transform_store().rotation(i, g);
          },
          py::arg("index"), py::arg("generation"),
          "Row-major nine doubles.");

    m.def("transform_set_rotation",
          [main_thread](std::uint32_t i, std::uint32_t g, const std::array<double, 9>& r) {
              if (!main_thread()) return so::queue_rotation(i, g, r);
              dauntless::combat::refuse_during_compute(
                  "transform_set_rotation");
              dauntless::transform_store().set_rotation(i, g, r);
              so::note_main_rotation(i);   // supersedes a queued write (W-3)
          },
          py::arg("index"), py::arg("generation"), py::arg("rot9"),
          "Off the main thread: queued for native_combat.drain().");
    so::install(m);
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

    m.def("transform_get_rotation_col",
          [](std::uint32_t i, std::uint32_t g, int col) {
              return dauntless::transform_store().rotation_col(i, g, col);
          },
          py::arg("index"), py::arg("generation"), py::arg("col"));

    m.def("transform_get_positions",
          [](const std::vector<std::pair<std::uint32_t, std::uint32_t>>& h) {
              return dauntless::transform_store().positions(h);
          },
          py::arg("handles"),
          "Bulk position read: one crossing instead of N.");

    // TGPoint3 / TGMatrix3 constructors, transform_point, IsTypeOf and the
    // benchmark-only bindings (geometry_type_bindings.h).
    geometry_type::install_constructors(m);
    // The K1 session in C and the native context stack (Stage 5b B4, B11);
    // StartFiring's descriptors and the fire path's fallback counters (B1,
    // B13).
    for (PyMethodDef* def : {&k1session::system_def, &k1session::tractor_def,
                             &k1session::run_def, &k1session::entry_def,
                             &k1session::sdk_dumb_fire_def, &k1session::sdk_fire_def,
                             &k1session::sdk_can_fire_def,
                             &nativectx::native_context_def, &startfire::install_def,
                             &startfire::test_kind_of_def, &firefb::counts_def,
                             &firefb::reset_def, &firefb::native_counts_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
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

    // ProximityManager.GetNearObjects: `handles` is a buffer of uint32
    // (index, generation) pairs; returns one byte per handle, 1 inside or on
    // the sphere. Taking a buffer and returning bytes keeps the crossing to
    // two conversions, where a list of tuples cost ~0.4 us per handle.
    m.def("transform_within_radius",
          [](py::buffer handles, double x, double y, double z, double r2) {
              const py::buffer_info info = handles.request();
              if (info.itemsize != sizeof(std::uint32_t) || info.ndim != 1 ||
                  info.shape[0] % 2 != 0)
                  throw py::value_error("handles: flat uint32 (index, generation) pairs");
              const std::size_t n = static_cast<std::size_t>(info.shape[0]) / 2;
              std::string out(n, '\0');
              const double p[3] = {x, y, z};
              dauntless::transform_store().within_radius(
                  static_cast<const std::uint32_t*>(info.ptr), n, p, r2,
                  reinterpret_cast<std::uint8_t*>(out.data()));
              return py::bytes(out);
          },
          py::arg("handles"), py::arg("x"), py::arg("y"), py::arg("z"),
          py::arg("r2"));

    // Hit positions (ascending) of the packed (index, generation) handles
    // within or on the sphere. Holds the GIL, as transform_within_radius does
    // (controller ruling R3: a ~65-handle loop is cheaper than a release).
    m.def("transform_near_indices",
          [](py::buffer handles, double x, double y, double z, double r2) {
              const py::buffer_info info = handles.request();
              if (info.itemsize != sizeof(std::uint32_t) || info.ndim != 1 ||
                  info.shape[0] % 2 != 0)
                  throw py::value_error("handles: flat uint32 (index, generation) pairs");
              const std::size_t n = static_cast<std::size_t>(info.shape[0]) / 2;
              std::vector<std::uint32_t> hits;
              const double p[3] = {x, y, z};
              dauntless::transform_store().near_indices(
                  static_cast<const std::uint32_t*>(info.ptr), n, p, r2, hits);
              py::list out;
              for (std::uint32_t k : hits) out.append(k);
              return out;
          },
          py::arg("handles"), py::arg("x"), py::arg("y"), py::arg("z"),
          py::arg("r2"));

    // BC's size rule (ruling 4): hit positions (ascending) of the packed
    // handles whose surface is within or on the sphere, reach = r +
    // max(radii[k], 0). `radii` is a float64 buffer, one per handle pair.
    // Holds the GIL, as transform_near_indices does (ruling R3).
    m.def("transform_near_indices_sized",
          [](py::buffer handles, py::buffer radii, double x, double y,
             double z, double r) {
              const py::buffer_info info = handles.request();
              if (info.itemsize != sizeof(std::uint32_t) || info.ndim != 1 ||
                  info.shape[0] % 2 != 0)
                  throw py::value_error("handles: flat uint32 (index, generation) pairs");
              const std::size_t n = static_cast<std::size_t>(info.shape[0]) / 2;
              const py::buffer_info rinfo = radii.request();
              if (rinfo.itemsize != sizeof(double) || rinfo.ndim != 1 ||
                  rinfo.format != py::format_descriptor<double>::format())
                  throw py::value_error("radii: flat float64 buffer");
              if (static_cast<std::size_t>(rinfo.shape[0]) != n)
                  throw py::value_error("radii: one per handle pair");
              std::vector<std::uint32_t> hits;
              const double p[3] = {x, y, z};
              dauntless::transform_store().near_indices_sized(
                  static_cast<const std::uint32_t*>(info.ptr), n,
                  static_cast<const double*>(rinfo.ptr), p, r, hits);
              py::list out;
              for (std::uint32_t k : hits) out.append(k);
              return out;
          },
          py::arg("handles"), py::arg("radii"), py::arg("x"), py::arg("y"),
          py::arg("z"), py::arg("r"));

    // TransformStore::proximity_report over four Python buffers (engine/
    // appc/transform_store.py's NativeTransformStore.proximity_report; its
    // compare's tests, tests/unit/test_transform_proximity_report.py). The
    // proximity pass itself calls the store from C over its own table
    // (proximity_pass.cc, released: report_released below; Stage 11+12
    // Task B3). Holds the GIL. Returns a list because it is nearly always
    // empty.
    m.def("transform_proximity_report",
          [](py::buffer anchors, py::buffer objects, py::buffer r2,
             py::buffer want, std::size_t start) {
              const py::buffer_info a = anchors.request();
              const py::buffer_info o = objects.request();
              const py::buffer_info r = r2.request();
              const py::buffer_info w = want.request();
              const std::size_t n = static_cast<std::size_t>(w.size);
              if (w.itemsize != 1 || r.itemsize != sizeof(double) ||
                  a.itemsize != sizeof(std::uint32_t) ||
                  o.itemsize != sizeof(std::uint32_t) ||
                  static_cast<std::size_t>(r.size) != n ||
                  static_cast<std::size_t>(a.size) != 2 * n ||
                  static_cast<std::size_t>(o.size) != 2 * n)
                  throw py::value_error(
                      "proximity pairs: uint32 anchor and object handle "
                      "pairs, one double r2 and one want byte per pair");
              std::vector<std::uint32_t> out;
              dauntless::transform_store().proximity_report(
                  static_cast<const std::uint32_t*>(a.ptr),
                  static_cast<const std::uint32_t*>(o.ptr),
                  static_cast<const double*>(r.ptr),
                  static_cast<const std::uint8_t*>(w.ptr), n, start, out);
              py::list res(out.size());
              for (std::size_t k = 0; k < out.size(); ++k)
                  res[k] = py::int_(out[k]);
              return res;
          },
          py::arg("anchors"), py::arg("objects"), py::arg("r2"),
          py::arg("want"), py::arg("start"));

    // Torpedo flight's broadphase (engine/appc/projectiles.py update_all):
    // every torpedo against every ship in one call, so Python only meets the
    // few pairs close enough for its narrow hit tests. Flat [t, s, ...].
    m.def("transform_sweep_candidates",
          [](py::buffer starts, py::buffer seg_lens, py::buffer skips,
             py::buffer centres, py::buffer bounds) {
              const py::buffer_info p = starts.request();
              const py::buffer_info l = seg_lens.request();
              const py::buffer_info k = skips.request();
              const py::buffer_info c = centres.request();
              const py::buffer_info b = bounds.request();
              const std::size_t nt = static_cast<std::size_t>(l.size);
              const std::size_t ns = static_cast<std::size_t>(b.size);
              if (p.itemsize != sizeof(double) || l.itemsize != sizeof(double) ||
                  c.itemsize != sizeof(double) || b.itemsize != sizeof(double) ||
                  k.itemsize != sizeof(std::int32_t) ||
                  static_cast<std::size_t>(p.size) != 3 * nt ||
                  static_cast<std::size_t>(k.size) != nt ||
                  static_cast<std::size_t>(c.size) != 3 * ns)
                  throw py::value_error(
                      "sweep: three double start coordinates, one double "
                      "length and one int32 skip per torpedo; three double "
                      "centre coordinates and one double bound per ship");
              std::vector<std::uint32_t> out;
              dauntless::sweep_candidates(
                  static_cast<const double*>(p.ptr),
                  static_cast<const double*>(l.ptr),
                  static_cast<const std::int32_t*>(k.ptr), nt,
                  static_cast<const double*>(c.ptr),
                  static_cast<const double*>(b.ptr), ns, out);
              py::list res(out.size());
              for (std::size_t i = 0; i < out.size(); ++i)
                  res[i] = py::int_(out[i]);
              return res;
          },
          py::arg("starts"), py::arg("seg_lens"), py::arg("skips"),
          py::arg("centres"), py::arg("bounds"));

    m.def("transform_live_count", []() {
              return dauntless::transform_store().live_count();
          });

    m.def("transform_capacity", []() {
              return dauntless::transform_store().capacity();
          });

    // ── Incoming-torpedo table ───────────────────────────────────────────────
    // Backs App.AIScriptAssist_GetIncomingTorpIDsInSet. Kept in step with
    // projectiles._active by engine/appc/torpedo_scan.py; see torpedo_scan.h.
    // THE MAIN-THREAD RULE first in every writer (CPA-53; Ruling T20-48):
    // the released K3 walk writes this table (k3_projectiles.cc
    // set_velocity), so off the main thread each refuses before it writes.
    m.def("torpedo_scan_add",
          [](std::int64_t id, std::uint32_t xi, std::uint32_t xg, double vx,
             double vy, double vz, bool has_source, std::int64_t source,
             std::int64_t group) {
              dauntless::host::store_offmain::require_main("torpedo_scan_add");
              dauntless::torpedo_scan().add(id, xi, xg, vx, vy, vz,
                                            has_source, source, group);
          });
    m.def("torpedo_scan_remove", [](std::int64_t id) {
              dauntless::host::store_offmain::require_main("torpedo_scan_remove");
              return dauntless::torpedo_scan().remove(id);
          });
    m.def("torpedo_scan_set_velocity",
          [](std::int64_t id, double vx, double vy, double vz) {
              dauntless::host::store_offmain::require_main("torpedo_scan_set_velocity");
              dauntless::torpedo_scan().set_velocity(id, vx, vy, vz);
          });
    m.def("torpedo_scan_set_source",
          [](std::int64_t id, bool has_source, std::int64_t source) {
              dauntless::host::store_offmain::require_main("torpedo_scan_set_source");
              dauntless::torpedo_scan().set_source(id, has_source, source);
          });
    m.def("torpedo_scan_set_group", [](std::int64_t id, std::int64_t group) {
              dauntless::host::store_offmain::require_main("torpedo_scan_set_group");
              dauntless::torpedo_scan().set_group(id, group);
          });
    m.def("torpedo_scan_velocity", [](std::int64_t id) -> py::object {
              auto v = dauntless::torpedo_scan().velocity(id);
              if (!v) return py::none();
              return py::make_tuple((*v)[0], (*v)[1], (*v)[2]);
          });
    m.def("torpedo_scan_clear", []() {
              dauntless::host::store_offmain::require_main("torpedo_scan_clear");
              dauntless::torpedo_scan().clear();
          });
    m.def("torpedo_scan_size", []() { return dauntless::torpedo_scan().size(); });
    m.def("torpedo_scan_incoming",
          [](const std::array<double, 3>& obs,
             const std::array<double, 3>& obs_vel, double threshold,
             bool match_source, std::int64_t firing_id,
             const std::vector<std::tuple<std::int64_t, double, double, double>>&
                 offsets) {
              std::vector<dauntless::TorpedoScan::GroupOffset> offs;
              offs.reserve(offsets.size());
              for (const auto& [g, x, y, z] : offsets) offs.push_back({g, {x, y, z}});
              return dauntless::torpedo_scan().incoming(
                  obs.data(), obs_vel.data(), threshold, match_source,
                  firing_id, offs);
          },
          py::arg("obs"), py::arg("obs_vel"), py::arg("threshold"),
          py::arg("match_source"), py::arg("firing_id"), py::arg("offsets"),
          "Ids of the torpedoes incoming on the observer, in table order. "
          "offsets: (group, dx, dy, dz) per set visible from the observer's.");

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

    // ── Native combat: the mirror store ─────────────────────────────────────
    // Rows Python keeps in sync and the detection kernel reads (spec §7.1).
    // Handles are generation-checked int64; a stale or wrong-kind handle
    // raises ValueError (std::invalid_argument).
    {
        namespace cb = dauntless::combat;
        m.def("combat_register",
              [](int kind, std::int64_t xi, std::int64_t xg, std::int64_t id,
                 std::uint64_t py_id) {
                  dauntless::host::store_offmain::require_main("combat_register");
                  if (kind < 0 || kind >= static_cast<int>(cb::Kind::kCount))
                      throw std::invalid_argument("combat mirror: bad kind");
                  return cb::mirror().register_row(static_cast<cb::Kind>(kind),
                                                   xi, xg, id, py_id);
              },
              py::arg("kind"), py::arg("xform_index") = -1,
              py::arg("xform_gen") = -1, py::arg("obj_id") = -1,
              py::arg("py_id") = 0,
              "py_id: the Python object's id() (Object rows; read back as "
              "combat_dump's 'py_id').");
        // THE NATIVE BASE TYPE and the pending-free list (C runtime phase 2
        // Task 5; native_base.h): NativeBase, handle_of, the native_*
        // helpers and the combat_*_free(s) bindings.
        dauntless::host::native_base::install(m);
        m.def("combat_row_bind",
              [](std::int64_t h, py::object obj) {
                  dauntless::host::store_offmain::require_main("combat_row_bind");
                  if (dauntless::host::rowobj::bind(h, obj.ptr()) < 0)
                      throw py::error_already_set();
              },
              py::arg("handle"), py::arg("obj"),
              "Row `handle` is `obj`'s (registration): `obj`'s handle field "
              "and the row object table's back-pointer, together "
              "(native_base.h). ValueError unless `handle` is a live mirror "
              "row or when `obj` carries another; TypeError for an object "
              "that is no NativeBase.");
        m.add_object("combat_row_object",
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         &g_row_object_def, nullptr,
                         m.attr("__name__").ptr())));
        m.def("combat_row_objects",
              [] {
                  PyObject* l = dauntless::host::rowobj::live_list();
                  if (l == nullptr) throw py::error_already_set();
                  return py::reinterpret_steal<py::list>(l);
              },
              "[(handle, object)] for every row whose object is alive, in "
              "registration order.");
        // THE MAIN-THREAD RULE first (CPA-53; final review I1): each of
        // these writes the row object table or the mirror a released
        // compute reads, so off the main thread it refuses before anything
        // is read or written.
        m.def("combat_row_forget",
              [](std::int64_t h) {
                  dauntless::host::store_offmain::require_main("combat_row_forget");
                  dauntless::host::rowobj::forget(h, /*drop=*/true);
              },
              py::arg("handle"),
              "Empty row `handle`'s entry in the row object table and set its "
              "live object's handle back to -1 (a row taken back before its "
              "free: native_combat._take_back_rows).");
        m.def("combat_rows_clear",
              [] {
                  dauntless::host::store_offmain::require_main("combat_rows_clear");
                  dauntless::host::rowobj::clear();
              },
              "Empty the row object table and set every live object's handle "
              "back to -1, row-less from here (native_combat.forget_rows).");
        m.def("combat_unregister",
              [](std::int64_t h) {
                  dauntless::host::store_offmain::require_main("combat_unregister");
                  dauntless::host::combat_drain::unregister_row(h);
              },
              py::arg("handle"),
              "Free row `handle` now, with its launch module, collision, "
              "render-feed and row object entries (the drain's free calls the "
              "same C body: combat_drain.h).");
        m.def("combat_push_part_gen",
              [](std::uint64_t gen) {
                  dauntless::host::store_offmain::require_main("combat_push_part_gen");
                  cb::mirror().set_part_gen(gen);
              },
              py::arg("gen"));
        m.def("combat_part_gen", [] { return cb::mirror().part_gen(); });
        // ── Articulation inputs (native App layer Stage 3c, Task 11; spec
        // 2026-11-14-native-app-stage3c-motion-design.md §6.2) ───────────
        // Pushed by the C pushes (mirror_globals.h push_player,
        // part_slots.h push_art_detached) and, since C runtime phase 2 Task
        // 16, by articulation_native.cc (the rig store, the dev override, a
        // ship's leaf). TEST ONLY: the rig the store pushed for a leaf
        // (named off the generic combat_get_ prefix by T20 slice 20-G5b; it
        // reads a leaf's rig, not a row field, so it is no combat_dump
        // read). The rig is COPIED before any Python object is built
        // (CPA-66: a collection's callback may run Python that sets or
        // resets a rig; fix round 1, review X m-1).
        m.def("art_rig_pushed",
              [](const std::string& leaf) -> py::object {
                  std::optional<cb::Rig> held;
                  if (const cb::Rig* r = cb::mirror().rig(leaf)) held = *r;
                  if (!held) return py::none();
                  const cb::Rig& rig = *held;
                  py::list out;
                  for (const auto& p : rig) {
                      py::dict poses;
                      for (int s = 0; s < cb::kArtStates; ++s) {
                          const cb::RigPose& q = p.poses[s];
                          poses[py::str(cb::art_state_name(s))] =
                              py::make_tuple(
                                  py::make_tuple(q.r[0], q.r[1], q.r[2],
                                                 q.r[3], q.r[4], q.r[5],
                                                 q.r[6], q.r[7], q.r[8]),
                                  py::make_tuple(q.t[0], q.t[1], q.t[2]));
                      }
                      py::object anchor = py::none();
                      if (p.has_anchor)
                          anchor = py::make_tuple(p.anchor[0], p.anchor[1],
                                                  p.anchor[2]);
                      out.append(py::make_tuple(
                          p.name, anchor, p.transition_seconds, poses,
                          py::make_tuple(p.rot_spread, p.trans_spread)));
                  }
                  return out;
              },
              py::arg("leaf"),
              "TEST ONLY: the rig the store pushed for `leaf`: per part, in "
              "rig order, (name, anchor xyz or None, transition_seconds, "
              "{state: (r9 row-major, t3)}, (rotation spread, anchor-travel "
              "spread)), every state present; None for none.");
        // ── The articulation step's state (Stage 3c Task 12; mirror.h
        // ArtShipState, articulation_step.h) ─────────────────────────────
        // The audit's read: a lookup that never interns a leaf it has not
        // seen (leaf_id would add one, and a slot in the rig store).
        m.def("combat_rig_unrepresentable",
              [](const std::string& leaf) {
                  const cb::Mirror& mi = cb::mirror();
                  return mi.rig_unrepresentable(leaf);
              },
              py::arg("leaf"));
        m.def("combat_rig_leaves", [] { return cb::mirror().rig_leaves(); },
              "Every leaf the mirror holds a rig (or an unrepresentable "
              "mark) for.");
        m.def("combat_art_refusal_names", [] {
                  py::list out;
                  using cb::articulation::ArtRefusal;
                  for (int i = 0; i < static_cast<int>(ArtRefusal::kCount);
                       ++i)
                      out.append(cb::articulation::art_refusal_name(
                          static_cast<ArtRefusal>(i)));
                  return out;
              },
              "The articulation piece's refusal reasons, in code order.");
        // Stage 3c Task 13: the two dicts OWNED by the row (the record's
        // members since C runtime phase 2 Task 16: articulation_native.h is
        // their engine reader / writer). A whole-value write of one dict,
        // parsed before anything is stored; None: the attribute is absent.
        // The reads: a fresh dict in dict order, values built here as
        // Python's tick_ship stored them -- a pose ((R rows), (t)), a
        // transition (pose0, state, u, duration) -- or None for an absent
        // dict.
        m.def("combat_art_poses",
              [](std::int64_t h) -> py::object {
                  const cb::ArtShipState& st = cb::mirror().art_state(h);
                  if (!st.poses_set) return py::none();
                  py::dict out;
                  for (const cb::ArtPoseEntry& e : st.poses)
                      out[py::str(e.name)] = art_pose_value(e.pose);
                  return out;
              },
              py::arg("handle"),
              "A ship's articulation poses: None (absent) or a fresh "
              "{name: (R rows, t)}.");
        m.def("combat_art_transitions",
              [](std::int64_t h) -> py::object {
                  const cb::ArtShipState& st = cb::mirror().art_state(h);
                  if (!st.transitions_set) return py::none();
                  py::dict out;
                  for (const cb::ArtTransition& e : st.transitions)
                      out[py::str(e.name)] = py::make_tuple(
                          art_pose_value(e.pose0),
                          cb::art_state_name(e.state), e.u, e.duration);
                  return out;
              },
              py::arg("handle"),
              "A ship's articulation transitions: None (absent) or a fresh "
              "{name: (pose0, state, u, duration)}.");
        m.def("combat_art_state",
              [](std::int64_t h) {
                  const cb::ArtShipState& st = cb::mirror().art_state(h);
                  auto r9 = [](const cb::RigPose& p) {
                      return py::make_tuple(p.r[0], p.r[1], p.r[2], p.r[3],
                                            p.r[4], p.r[5], p.r[6], p.r[7],
                                            p.r[8]);
                  };
                  auto t3 = [](const cb::RigPose& p) {
                      return py::make_tuple(p.t[0], p.t[1], p.t[2]);
                  };
                  py::list poses, trs;
                  for (const cb::ArtPoseEntry& e : st.poses)
                      poses.append(py::make_tuple(e.name, r9(e.pose),
                                                  t3(e.pose)));
                  for (const cb::ArtTransition& e : st.transitions)
                      trs.append(py::make_tuple(
                          e.name, r9(e.pose0), t3(e.pose0),
                          cb::art_state_name(e.state), e.u, e.duration));
                  return py::make_tuple(st.poses_set, st.transitions_set,
                                        st.unrepresentable, poses, trs);
              },
              py::arg("handle"),
              "A ship's articulation state: (poses_set, transitions_set, "
              "unrepresentable, [(name, r9, t3)], [(name, r9, t3, state, u, "
              "duration)]), dict order.");
        // (THE GLOBALS TABLE's store is mirror_globals.h's, since T20 slice
        // 20-I3b; its Python binding combat_set_globals is deleted, 20-G5b.)
        m.def("combat_dump_globals", [] {
            auto& mi = cb::mirror();
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::Global::kCount); ++i) {
                auto g = static_cast<cb::Global>(i);
                py::str n(cb::global_name(g));
                if (cb::global_is_int(g)) d[n] = mi.get_global_i(g);
                else d[n] = mi.get_global_f(g);
            }
            return d;
        });
        m.def("combat_clear",
              [] {
                  // THE MAIN-THREAD RULE first (CPA-53; final review I1).
                  dauntless::host::store_offmain::require_main("combat_clear");
                  cb::k1_kernel().clear();
                  cb::k2_kernel().clear();
                  cb::k3_kernel().clear();
                  cb::mirror().clear();
                  // The tick's held roster names rows the clear frees.
                  cb::step_scan().drop_roster();
                  cb::collision_store().clear();
                  cb::ship_feed_cache().clear();
                  cb::glow_cache().clear();
                  cb::emitter_store().clear();
                  cb::dark_state().clear_objects();
                  // A property template's record outlives the clear
                  // (Mirror::clear): its slot-0 launch module stays with it.
                  k1_launch_modules_clear(/*keep_properties=*/true);
              },
              "Drop every row (tests only; rows normally live as long as their "
              "Python object). A property template's record is not a row: it "
              "stays (mirror.h THE NATIVE PROPERTY OBJECT).");
        m.def("combat_epoch", [] { return cb::mirror().epoch(); });
        m.def("combat_find_by_obj_id",
              [](std::int64_t id) { return cb::mirror().find_by_obj_id(id); },
              "The live Object handle for a Python object id, or -1.");
        m.def("combat_kinds", [] {
            // Row kind name -> the int combat_register takes.
            static constexpr const char* kNames[] = {
                "Object", "Subsystem", "Property", "Set", "Profile", "Ammo",
                "AiNode", "Condition", "Torpedo", "Chunk"};
            static_assert(std::size(kNames) ==
                          static_cast<size_t>(cb::Kind::kCount));
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::Kind::kCount); ++i)
                d[py::str(kNames[i])] = i;
            return d;
        });
        m.def("combat_dump", [](std::int64_t h) {
            auto& mi = cb::mirror();
            cb::Kind kind = cb::Mirror::kind_of(h);
            if (!mi.valid(h))
                throw std::invalid_argument("combat mirror: stale handle");
            py::dict d;
            if (kind == cb::Kind::Object) {
                const cb::ObjectRow& row = *mi.object(h);
                d["py_id"] = row.py_id;
                py::list poses;
                for (const auto& p : row.part_poses)
                    poses.append(py::make_tuple(
                        py::make_tuple(p.r[0], p.r[1], p.r[2], p.r[3], p.r[4],
                                       p.r[5], p.r[6], p.r[7], p.r[8]),
                        py::make_tuple(p.t[0], p.t[1], p.t[2]), p.identity,
                        p.detached));
                d["part_poses"] = poses;
                // A since-freed entry reads -2: the ship holds its
                // subsystems strongly, so a dead handle means the row was
                // dropped, never that the subsystem is gone.
                py::list order;
                for (std::int64_t x : row.mount_order)
                    order.append(x == cb::kRefUnrepresentable ||
                                         mi.subsystem(x) != nullptr
                                     ? x
                                     : cb::kRefUnrepresentable);
                d["mount_order"] = order;
                // Articulation inputs (Stage 3c Task 11).
                const std::string* leaf = mi.leaf_name(row.art_leaf);
                d["art_leaf"] = leaf ? py::object(py::str(*leaf))
                                     : py::object(py::none());
                py::list detached;
                for (const auto& n : row.art_detached) detached.append(n);
                d["art_detached"] = detached;
            } else if (kind == cb::Kind::Subsystem) {
                const cb::SubsystemRow& row = *mi.subsystem(h);
                d["part_slot"] = row.part_slot;
                d["part_gen"] = row.part_gen;
            } else if (kind == cb::Kind::AiNode ||
                       kind == cb::Kind::Condition) {
                // Stage 5c (spec R1): every AiNode / Condition field is a
                // Field, dumped by its key (`ain_*`, `cond_*`) by the loop
                // below. Row state no Field carries (Tasks 4 and 8) is added
                // here.
            }
            for (int i = 0; i < static_cast<int>(cb::Field::kCount); ++i) {
                auto f = static_cast<cb::Field>(i);
                if (cb::field_kind(f) != kind) continue;
                py::str n(cb::field_name(f));
                switch (cb::field_type(f)) {
                    case cb::FieldType::F: d[n] = mi.get_f(h, f); break;
                    case cb::FieldType::I: d[n] = mi.get_i(h, f); break;
                    case cb::FieldType::Ref: d[n] = mi.get_ref(h, f); break;
                    case cb::FieldType::Ids: d[n] = mi.get_ids(h, f); break;
                    case cb::FieldType::IdLists:
                        d[n] = mi.get_id_lists(h, f);
                        break;
                    case cb::FieldType::FloatList:
                        d[n] = mi.get_floats(h, f);
                        break;
                    case cb::FieldType::Vec3: {
                        auto v = mi.get_fv(h, f);
                        if (v.empty()) d[n] = py::none();
                        else if (v.size() == 4)  // point-or-none, state 2
                            d[n] = py::make_tuple(v[0], v[1], v[2], v[3]);
                        else d[n] = py::make_tuple(v[0], v[1], v[2]);
                        break;
                    }
                    case cb::FieldType::Vec4: {
                        auto v = mi.get_fv(h, f);
                        if (v.empty()) d[n] = py::none();
                        else d[n] = py::make_tuple(v[0], v[1], v[2], v[3]);
                        break;
                    }
                    case cb::FieldType::Spheres: {
                        py::list l;
                        for (const auto& s : mi.object(h)->spheres)
                            l.append(py::make_tuple(s.x, s.y, s.z, s.r));
                        d[n] = l;
                        break;
                    }
                    case cb::FieldType::Rows: {
                        py::list l;
                        for (const auto& r : mi.profile(h)->rows)
                            l.append(py::make_tuple(r.distance_gu, r.sensors,
                                                    r.radiation));
                        d[n] = l;
                        break;
                    }
                }
            }
            return d;
        });

        // ── The K3 torpedo table (torpedo_table.h) ───────────────────────
        // One row per in-flight torpedo in projectiles._active order, synced
        // by engine/appc/native_combat.py (torpedo_row_add /
        // torpedo_row_drop / torpedo_table_rebuild); read back by the
        // test-only combat_torp_dump. A stale handle raises ValueError.
        {
            m.def("combat_torp_add",
                  [](std::int64_t xi, std::int64_t xg,
                     std::optional<std::int64_t> scan_id) {
                      dauntless::host::store_offmain::require_main("combat_torp_add");
                      return cb::mirror().torpedoes().add(xi, xg, scan_id);
                  },
                  py::arg("xform_index"), py::arg("xform_gen"),
                  py::arg("scan_id") = py::none(),
                  "Append a row (the torpedo's transform handle and its "
                  "incoming-torpedo scan id, GetObjID, or None); returns "
                  "its handle.");
            m.def("combat_torp_drop", [](std::int64_t h) {
                dauntless::host::store_offmain::require_main("combat_torp_drop");
                return cb::mirror().torpedoes().drop(h);
            });
            m.def("combat_torp_clear",
                  [] {
                      dauntless::host::store_offmain::require_main("combat_torp_clear");
                      cb::mirror().torpedoes().clear();
                  });
            m.def("combat_torp_size",
                  [] { return cb::mirror().torpedoes().size(); });
            m.def("combat_torp_handles",
                  [] { return cb::mirror().torpedoes().handles(); },
                  "Live row handles, in table (= _active) order.");
            // `_mount_key` (owned, Stage 3c): set False for None; target
            // an Object handle, sub a Subsystem handle (each -1 None or
            // -2). The row decides the attributed flag.
            // None, or (attributed, target, x, y, z, sub): the handles
            // re-checked (a since-freed row reads -2). ValueError: a stale
            // torpedo handle.
            // The owned fields' getters (native App layer Stage 3c): the
            // row is the only copy of `_age`, `_velocity` and the guide
            // points while the torpedo has one. ValueError: a stale handle
            // or a field of another type.
            // A ref field (`_target_ship`, owned since Stage 7b Task 5;
            // `_source_ship`, `_containing_set`): its handle re-checked as
            // combat_torp_dump's (a since-freed referent row reads -2),
            // -1 for None. ValueError: a stale torpedo handle or a field
            // that is no ref (`_mount_key` is read by combat_torp_get_mount).
            // A reshape of `_active`: the table becomes exactly `handles`
            // in that order, every kept row with its data; rows not named
            // are dropped. New torpedoes are added (combat_torp_add)
            // first. ValueError, nothing changed: a stale or repeated
            // handle.
            m.def("combat_torp_reorder",
                  [](const std::vector<std::int64_t>& handles) {
                      dauntless::host::store_offmain::require_main("combat_torp_reorder");
                      cb::mirror().torpedoes().reorder(handles);
                  },
                  py::arg("handles"));
            // The visual record (torpedo_table.h TorpedoVisual) as one
            // 21-tuple: core/glow/flares texture, core/glow/flares/shell/
            // bolt-core colour (4 floats each), core a/b, glow a/b/c, num
            // flares, flares a/b, id, is_disruptor, bolt length/width,
            // light base. All-or-nothing: a malformed tuple throws and the
            // row keeps no record.
            // `t` None: the row keeps no record (clear_visual).
            m.def("combat_torp_set_visual",
                  [](std::int64_t h, py::object o) {
                      dauntless::host::store_offmain::require_main("combat_torp_set_visual");
                      if (dauntless::host::torpedoes::set_visual(h, o.ptr()) < 0)
                          throw py::error_already_set();
                  });
            m.def("combat_torp_dump", [](std::int64_t h) {
                auto& mi = cb::mirror();
                const cb::TorpedoRow& r = mi.torpedoes().checked(h);
                auto vec = [](const cb::TorpedoRow::Vec3& v) {
                    return py::make_tuple(v[0], v[1], v[2]);
                };
                auto opt = [&](bool set, const cb::TorpedoRow::Vec3& v)
                    -> py::object {
                    if (!set) return py::none();
                    return vec(v);
                };
                py::dict d;
                d["xform"] = py::make_tuple(r.xform_index, r.xform_gen);
                d["age"] = r.age;
                d["ttl"] = r.ttl;
                d["guidance_lifetime"] = r.guidance_lifetime;
                d["guidance_initial"] = r.guidance_initial;
                d["max_angular_accel"] = r.max_angular_accel;
                d["damage"] = r.damage;
                d["damage_radius_factor"] = r.damage_radius_factor;
                d["vel"] = vec(r.vel);
                d["target"] = mi.torpedo_ref(r, cb::TorpField::_target_ship);
                d["target_offset"] = opt(r.target_offset_set, r.target_offset);
                d["source"] = mi.torpedo_ref(r, cb::TorpField::_source_ship);
                d["cset"] = mi.torpedo_ref(r, cb::TorpField::_containing_set);
                d["last_seen"] = opt(r.last_seen_set, r.last_seen);
                d["last_tvel"] = opt(r.last_tvel_set, r.last_tvel);
                d["mount_set"] = r.mount_set ? 1 : 0;
                d["mount_target"] = mi.torpedo_mount_target(r);
                d["mount_sub"] = mi.torpedo_ref(r, cb::TorpField::_mount_key);
                d["mount_attributed"] = r.mount_attributed ? 1 : 0;
                d["mount_offset"] = vec(r.mount_offset);
                d["scan_id"] = r.scan_id ? py::object(py::int_(*r.scan_id))
                                         : py::object(py::none());
                py::list bad;
                for (int i = 0; i < static_cast<int>(cb::TorpField::kCount);
                     ++i)
                    if (r.unrepresentable & (1u << i))
                        bad.append(py::str(cb::torp_field_name(
                            static_cast<cb::TorpField>(i))));
                d["unrepresentable"] = bad;
                if (r.visual_set) {
                    const cb::TorpedoVisual& v = r.visual;
                    auto col = [](const cb::TorpedoVisual::Color& c) {
                        return py::make_tuple(c[0], c[1], c[2], c[3]);
                    };
                    py::dict vd;
                    vd["core_texture"] = v.core_texture;
                    vd["glow_texture"] = v.glow_texture;
                    vd["flares_texture"] = v.flares_texture;
                    vd["core_color"] = col(v.core_color);
                    vd["glow_color"] = col(v.glow_color);
                    vd["flares_color"] = col(v.flares_color);
                    vd["shell_color"] = col(v.shell_color);
                    vd["bolt_core_color"] = col(v.bolt_core_color);
                    vd["core_size_a"] = v.core_size_a;
                    vd["core_size_b"] = v.core_size_b;
                    vd["glow_size_a"] = v.glow_size_a;
                    vd["glow_size_b"] = v.glow_size_b;
                    vd["glow_size_c"] = v.glow_size_c;
                    vd["num_flares"] = v.num_flares;
                    vd["flares_size_a"] = v.flares_size_a;
                    vd["flares_size_b"] = v.flares_size_b;
                    vd["id"] = v.id;
                    vd["is_disruptor"] = v.is_disruptor;
                    vd["bolt_length"] = v.bolt_length;
                    vd["bolt_width"] = v.bolt_width;
                    vd["light_base"] = v.light_base;
                    d["visual"] = vd;
                } else {
                    d["visual"] = py::none();
                }
                return d;
            });
        }

        // impulse.cc's walk (impulse.h; the Python walk's answers are
        // tests/fixtures/impulse_vectors.json.gz). Used by tests and by nothing
        // in play (kernel M, the motion API and the live limits call the
        // C++ directly). ValueError: the mirror cannot answer.
        m.def("combat_impulse_fractions",
              [](std::int64_t ies) {
                  const cb::ImpulseFractions f =
                      cb::impulse_fractions(cb::mirror(), ies);
                  return py::make_tuple(f.online, f.output);
              },
              py::arg("ies_handle"),
              "(online, output) of impulse.cc's walk; -1 is no IES.");

        // Kernel M, the ship-motion step (motion_step.h): one
        // released_compute around motion_step alone. The kernel commits the
        // fields it writes to the mirror rows, which own them (native App
        // layer Stage 3c, spec 2026-11-14 section 4.1): nothing is written
        // back into a Python object. A row it cannot answer is a refusal
        // (section 4.3), returned with its reason for the count; a
        // row-less ship is one too (NoRow; native App layer Stage 3e Task
        // 6). ValueError: `begin` out of range.
        m.def("combat_motion_constants",
              [] {
                  return py::make_tuple(cb::kFallbackMaxAccel,
                                        cb::kBcImpulseTau);
              },
              "(kFallbackMaxAccel, kBcImpulseTau): motion_step.h's twins of "
              "the Python law's FALLBACK_MAX_ACCEL and BC_IMPULSE_TAU "
              "(pinned equal to their recorded values by "
              "tests/unit/test_native_motion_kernel.py).");
        // THE MOTION WALK (native App layer Stage 3c, Task 7; spec
        // 2026-11-14 section 4.5): the stage's rows from the native roster
        // (roster::Cursor: the non-rock ships of every set, iter_non_rock_
        // ships' order, each set snapshotted when reached), one kernel call
        // per segment, to the end of the last set. A WARP_ROW stop (a ship
        // with an in-system warp flight) is flown HERE, in C, outside the
        // released compute (C runtime phase 2 Task 15: travel_native.h
        // flight_step; no Python body): the flight may post ET_IN_SYSTEM_
        // WARP, whose SDK handlers run at once -- THE STOP-AND-CALLOUT (spec
        // section 10): the walk is stopped there, so the post keeps its
        // place in the motion. The flight owned the tick: no thrust
        // (motion_no_thrust), the walk resumes after the row; an AI flight
        // holding for its parts: AT the row, past its warp check. Either
        // re-scans the rest of the set from its snapshot first (classes and
        // handles read again: a handler may delete, retarget, create or
        // reclassify a ship), and the player's handle is asked again
        // (`player_of()`: a handler may change the player). A row whose
        // object was collected since its set was reached is stepped
        // natively past its warp check, its flight skipped (counted). A
        // raise drops the walk and propagates. Returns ([(handle, reason)
        // refused], kernel calls, warp rows flown, collected skips).
        // TEST ONLY: a trace of the walk in the records the deleted Python
        // driver's calls made (tests/unit/test_stage3e_roster_handles.py's
        // digest, recorded on HEAD 39094f406): ("seg", mode, stop, handle,
        // calls, refusals) where the Python driver's binding call returned
        // (mode 0 START, 1 after a flown row, 2 at a held one; stop 1 at a
        // warp row, 0 at the end), and ("stop", handle) where it ran
        // warp_flight.step (a resolved ship). None: off (the default).
        static py::object* motion_trace = new py::object();
        m.def("combat_motion_trace",
              [](py::object fn) { *motion_trace = std::move(fn); },
              py::arg("fn"),
              "TEST ONLY: call fn(record) at each of the motion walk's "
              "segment ends and warp stops (combat_motion_step), or None.");
        m.def("combat_motion_step",
              [](py::object player_of, double dt) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_motion_step");
                  roster::Cursor& w = roster::motion_walk();
                  std::vector<std::pair<std::int64_t, int>> refusals;
                  std::int64_t calls = 0, warp_rows = 0, collected = 0;
                  // The trace's segment (combat_motion_trace).
                  const bool tracing =
                      motion_trace->ptr() != nullptr && !motion_trace->is_none();
                  int seg_mode = 0;
                  std::int64_t seg_calls = 0, seg_refused = 0;
                  auto seg = [&](int stop, std::int64_t h) {
                      if (tracing)
                          (*motion_trace)(py::make_tuple("seg", seg_mode, stop, h,
                                                         seg_calls, seg_refused));
                      seg_calls = 0;
                      seg_refused = 0;
                  };
                  auto result = [&] {
                      py::list refused;
                      for (auto& [h, why] : refusals)
                          refused.append(py::make_tuple(h, why));
                      return py::make_tuple(refused, calls, warp_rows,
                                            collected);
                  };
                  auto player_handle = [&] {
                      return player_of().cast<std::int64_t>();
                  };
                  std::int64_t player = player_handle();
                  w.begin(roster::Kind::NonRockShips);
                  if (!w.next_set()) {
                      w.clear();
                      seg(0, -1);
                      return result();
                  }
                  std::int64_t begin = 0;
                  bool resume = false;
                  try {
                      for (;;) {
                          const std::vector<std::int64_t>& rows = w.handles;
                          w.at = -1;
                          cb::MotionResult r = released_compute(
                              ComputeSite::Motion, [&] {
                                  return cb::motion_step(
                                      cb::mirror(),
                                      dauntless::transform_store(), rows,
                                      player, dt, begin, resume);
                              });
                          ++calls;
                          ++seg_calls;
                          seg_refused += static_cast<std::int64_t>(r.refused.size());
                          for (const cb::MotionRefusal& f : r.refused)
                              refusals.emplace_back(
                                  w.handles[static_cast<std::size_t>(f.at)],
                                  static_cast<int>(f.reason));
                          if (r.stop != cb::MotionStop::Done) {
                              w.at = r.at;
                              const std::int64_t stopped =
                                  w.handles[static_cast<std::size_t>(r.at)];
                              seg(1, stopped);
                              PyObject* raw = roster::registered(stopped);
                              if (raw == nullptr) {
                                  ++collected;
                                  resume = true;
                              } else {
                                  py::object ship =
                                      py::reinterpret_steal<py::object>(raw);
                                  if (tracing)
                                      (*motion_trace)(py::make_tuple("stop", stopped));
                                  ++warp_rows;
                                  const bool flew =
                                      dauntless::host::travel::flight_step(
                                          ship.ptr(), dt);
                                  if (flew &&
                                      dauntless::host::ship_motion::no_thrust(
                                          ship.ptr(), false) < 0)
                                      throw py::error_already_set();
                                  resume = !flew;
                                  player = player_handle();
                              }
                              // The flight's callout may have run a motion
                              // stage of its own (a handler ticking the
                              // stage), which shares this cursor: its end
                              // cleared it. Nothing is left to resume.
                              if (w.at < 0 ||
                                  w.at >= static_cast<std::int64_t>(w.pos.size()))
                                  throw std::logic_error(
                                      "combat_motion_step: no stop to resume (a "
                                      "motion stage ran inside a warp row's "
                                      "callout)");
                              w.rescan_after(static_cast<std::size_t>(w.at),
                                             resume);
                              begin = resume ? w.at : w.at + 1;
                              seg_mode = resume ? 2 : 1;
                              continue;
                          }
                          if (!w.next_set()) break;
                          begin = 0;
                          resume = false;
                      }
                  } catch (...) {
                      w.clear();
                      throw;
                  }
                  w.clear();
                  seg(0, -1);
                  return result();
              },
              py::arg("player_of"), py::arg("dt"),
              "One motion stage by kernel M over the native roster, "
              "committed to the mirror rows, its in-system warp rows flown "
              "natively (travel_native.h): (refused, calls, warp_rows, "
              "collected_skips); refused: [(handle, reason)] rows passed "
              "over, nothing of them written, reason by "
              "native_motion.REASONS. `player_of()` gives the player's "
              "handle (-1 none), asked at the start and after each warp "
              "row.");
        // THE ROCK DRIFT STAGE (Stage 3c, Task 8; spec 2026-11-14 section
        // 4.5): gl.rock_motion's drift.step over every rock, in iter_rocks'
        // order (the native Rocks roster, one kernel call per set segment),
        // to the end: nothing stops it (a row-less rock is a refusal, NoRow,
        // since native App layer Stage 3e Task 6). START walks the stage;
        // END drops a walk a raise left behind. Returns ([(handle, reason)]
        // refused, kernel calls made) (Stage 3e Task 7: handles).
        m.def("combat_rock_drift_step",
              [](double dt, int mode) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_rock_drift_step");
                  roster::Cursor& w = roster::drift_walk();
                  std::vector<std::pair<std::int64_t, int>> refusals;
                  std::int64_t calls = 0;
                  auto result = [&] {
                      py::list refused;
                      for (auto& [h, why] : refusals)
                          refused.append(py::make_tuple(h, why));
                      return py::make_tuple(refused, calls);
                  };
                  if (mode == kMotionWalkEnd) {
                      w.clear();
                      return result();
                  }
                  if (mode != kMotionWalkStart)
                      throw std::invalid_argument(
                          "combat_rock_drift_step: mode " +
                          std::to_string(mode));
                  w.begin(roster::Kind::Rocks);
                  try {
                      while (w.next_set()) {
                          const std::vector<std::int64_t>& rows = w.handles;
                          const std::int64_t begin = 0;
                          cb::MotionResult r = released_compute(
                              ComputeSite::Motion, [&] {
                                  return cb::drift_rows(
                                      cb::mirror(),
                                      dauntless::transform_store(), rows, dt,
                                      begin);
                              });
                          ++calls;
                          for (const cb::MotionRefusal& f : r.refused)
                              refusals.emplace_back(
                                  w.handles[static_cast<std::size_t>(f.at)],
                                  static_cast<int>(f.reason));
                          if (r.stop != cb::MotionStop::Done)
                              throw std::logic_error(
                                  "combat_rock_drift_step: the drift walk "
                                  "stopped");
                      }
                  } catch (...) {
                      w.clear();
                      throw;
                  }
                  w.clear();
                  return result();
              },
              py::arg("dt"), py::arg("mode"),
              "The rock drift stage by kernel M over the native rock roster: "
              "(refused [(handle, reason)], calls); mode native_motion._START "
              "/ _END.");
        // Kernel M over explicit rows (tests: the kernel differentials):
        // one released_compute around motion_step alone, from rows[begin].
        // ValueError: `begin` out of range.
        m.def("combat_motion_step_rows",
              [](const std::vector<std::int64_t>& rows, std::int64_t player,
                 double dt, std::int64_t begin, bool resume) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_motion_step_rows");
                  cb::MotionResult r =
                      released_compute(ComputeSite::Motion, [&] {
                          return cb::motion_step(
                              cb::mirror(), dauntless::transform_store(),
                              rows, player, dt, begin, resume);
                      });
                  py::list refused;
                  for (const cb::MotionRefusal& f : r.refused)
                      refused.append(py::make_tuple(
                          f.at, static_cast<int>(f.reason)));
                  return py::make_tuple(static_cast<int>(r.stop), r.at,
                                        refused);
              },
              py::arg("handles"), py::arg("player"), py::arg("dt"),
              py::arg("begin"), py::arg("resume_past_warp"),
              "Kernel M from rows[begin], committed to the mirror rows "
              "(tests): (stop, at, refused) (native_motion.DONE / WARP_ROW; "
              "refused: [(row, reason)] rows passed over, nothing of them "
              "written, reason by native_motion.REASONS).");
        // A native roster, whole, for a walk that runs no Python between
        // its members (Stage 4c, spec 2026-11-15-native-app-stage4c-rosters
        // section 2.1): [(object, handle or -1)], kind by roster::
        // parse_kind ("ships": iter_ships, rocks included; "non_rock_ships";
        // "rocks"; "planets", a Sun included; "planets_no_sun";
        // "collidables", a ship or a planet; "delete_me"). The keys are
        // owned as each set is read: no Python runs between a set's
        // snapshot and those INCREFs, so every key is a live member.
        // `combat_roster` is the same read under its Stage 3c name (tests).
        // (Its body is kbind::roster_rows since T20 slice 20-I2b.)
        static constexpr auto roster_rows = &dauntless::host::kbind::roster_rows;
        auto roster_objects = [](const std::string& kind) {
            auto rows = roster_rows(roster::parse_kind(kind));
            py::list out;
            for (auto& [o, h] : rows) out.append(py::make_tuple(o, h));
            return out;
        };
        m.def("combat_roster_objects", roster_objects, py::arg("kind"),
              "A native roster, whole: [(object, handle or -1)] in set "
              "order (a snapshot: for a walk with no Python between its "
              "members).");
        m.def("combat_roster", roster_objects, py::arg("kind"),
              "combat_roster_objects under its Stage 3c name (tests).");
        // The same read, the objects alone, for a caller that never reads
        // the handles (host_loop._all_ships_for_tick, sim.ship_list; native
        // App layer Stage 4d Task 8): the same order and multiplicity, with
        // no (object, handle) pair for Python to unpack per member.
        m.def("combat_roster_object_list",
              [](const std::string& kind) {
                  auto rows = roster_rows(roster::parse_kind(kind));
                  py::list out;
                  for (auto& row : rows) out.append(std::move(row.first));
                  return out;
              },
              py::arg("kind"),
              "A native roster, whole, as combat_roster_objects reads it: "
              "[object] in set order (a new list; a snapshot).");
        // The tick's ship list AND the step scan's roster (native App
        // layer Stage 11+12 Task B2, spec 2026-11-20 §5.2 B2): the Ships
        // roster read once, as combat_roster_object_list("ships") reads it
        // (the same walk, so the tick's list is unchanged), its members'
        // handles (-1 row-less) held in the step state for the step's scan
        // (combat_step_scan), the objects returned for the tick's Python
        // readers. Called where the host takes the tick's list
        // (native_combat.tick_ships), so the scan sees the roster as the
        // tick's list does: a ship leaving or joining a set later in the
        // tick changes neither.
        m.def("combat_step_roster", &dauntless::host::kbind::step_roster,
              "The tick's Ships roster read: [object] in iter_ships' order "
              "(as combat_roster_object_list(\"ships\")), its handles held "
              "for the step scan.");
        // The collision stage's members (Stage 4c Task 3, spec 2026-11-15-
        // native-app-stage4c-rosters-design.md section 2.3; the frozen walk
        // is tests/helpers/collision_diff.iter_collidables): the
        // Collidables roster, read whole as combat_roster_objects reads it
        // (the walk ran no Python between members but the filter below),
        // then, in roster order, each member kept when `obj.GetRadius() >
        // 0.0` (method_getters::radius_positive: the call's own answer, read
        // NOW, so a radius that dropped to 0 leaves this very frame). A kept
        // member with no handle (R3) is returned apart, for the driver to
        // refuse and count as before; a GetRadius that raises leaves here
        // as the walk's exception did. (objects, handles, refused).
        // radius_positive assumes a GetRadius override is side-effect-free
        // (our design): the call runs once per member per tick, as the old
        // walk's did, but a side effect would now be ordered before the
        // chunk tail and not between members' pair work.
        // The members' read, shared with combat_coll_roster: each kept member
        // with a handle to objects + handles, a row-less one to refused.
        static const auto collidable_members =
            [](py::list& objects, std::vector<std::int64_t>& handles,
               py::list& refused) {
                auto rows = roster_rows(roster::Kind::Collidables);
                for (auto& [o, h] : rows) {
                    const int keep =
                        dauntless::host::method_getters::radius_positive(o.ptr());
                    if (keep < 0) throw py::error_already_set();
                    if (keep == 0) continue;
                    if (h < 0) {
                        refused.append(o);
                    } else {
                        objects.append(o);
                        handles.push_back(h);
                    }
                }
            };
        m.def("combat_collidables",
              []() {
                  py::list objects, refused;
                  std::vector<std::int64_t> handles;
                  collidable_members(objects, handles, refused);
                  return py::make_tuple(objects, py::cast(handles), refused);
              },
              "The collision stage's members: (objects, handles, refused) "
              "-- the Collidables roster with GetRadius() > 0.0, in "
              "iter_collidables' order; `refused` the row-less ones.");
        // THE COLLISION STEP'S ROSTER (Stage 11+12 Task C1, spec 2026-11-20
        // §6.2 C1): the members above, then the debris chunks in their live
        // order (debris_chunks.h live_entries: the deleted Python tail,
        // `for o in chunks_live(): ... chunk_key(o)`), held as (kind,
        // key) for the next combat_coll_begin, which reads no roster from
        // Python. Returns (objects, refused): the driver holds `objects` for
        // the whole step (a stop's record names its roster indices) and
        // refuses and counts `refused`. A raise (a GetRadius that raises)
        // holds nothing.
        m.def("combat_coll_roster",
              []() {
                  dauntless::host::store_offmain::require_main("combat_coll_roster");
                  py::list objects, refused;
                  std::vector<std::int64_t> handles;
                  collidable_members(objects, handles, refused);
                  std::vector<cb::RosterEntry> held;
                  held.reserve(handles.size());
                  for (const std::int64_t h : handles) {
                      cb::RosterEntry e;
                      e.kind = cb::kCollObject;
                      e.key = h;
                      held.push_back(e);
                  }
                  for (const auto& [key, chunk] :
                       dauntless::host::debris_chunks::live_entries()) {
                      objects.append(py::handle(chunk));
                      cb::RosterEntry e;
                      e.kind = cb::kCollChunk;
                      e.key = key;
                      held.push_back(e);
                  }
                  g_coll_roster = std::move(held);
                  g_coll_roster_held = true;
                  return py::make_tuple(objects, refused);
              },
              "The collision step's roster: (objects, refused) -- the "
              "Collidables members with GetRadius() > 0.0 then the live "
              "debris chunks oldest first; their (kind, key) held for the "
              "next combat_coll_begin.");
        m.def("combat_coll_roster_held",
              []() -> py::object {
                  if (!g_coll_roster_held) return py::none();
                  py::list out;
                  for (const cb::RosterEntry& e : g_coll_roster)
                      out.append(py::make_tuple(e.kind, e.key));
                  return std::move(out);
              },
              "The roster combat_coll_roster holds for the next begin, as "
              "[(kind, key)], or None when none is held (tests).");
        // THE BLOCKER's planets (Stage 4c Task 4, spec 2026-11-15-native-
        // app-stage4c-rosters-design.md section 2.4; the walk it replaced,
        // _k2_step_sets / _k2_planet_rows, is recorded as vectors in
        // tests/fixtures/k2_planets_vectors.json, Stage 7d Task 5):
        // (sets, rows), the walk's exactly, for K2's per-step context and
        // the beam feed (native_combat._K2PhaserContext, beam_feed):
        //  - sets: [(Set handle, set)] -- each ship's containing set (not
        //    None), once, in first-seen order, kept when it carries a Set
        //    handle (native_base.h). The ship's set is
        //    read from its Object row, which owns it since Stage 7d Task 5
        //    (cset::read: the row's live set, or at -2 the keep, as the
        //    descriptor reads it); a ship cset::read leaves (no Object row,
        //    a dict it cannot read in place, a pending off-main write, a row
        //    whose object entry is gone) is read by PyObject_GetAttr, the
        //    descriptor itself (AttributeError: None). Exact in every case;
        //  - rows: for each of those sets, its members from the set index
        //    (`_objects`' slot order, with multiplicity; snapshotted and
        //    owned when the walk reaches the set) whose Planet flag (a Sun
        //    included; isinstance Planet, pushed at the door and on
        //    reclassification) is set, each kept when frames.containing_
        //    set(obj) is that set, as (set handle, Object handle or -1,
        //    cx, cy, cz, world radius, planet_instances.get(obj), hidden)
        //    -- method_getters' k2_planet_* reads, in the walk's order (the
        //    call's own answer wherever an override would be reached).
        // `planet_instances` is read as `planet_instances or {}`: its truth
        // once, then `.get(obj)` per row (an exact dict's lookup inline; any
        // other mapping's own get). No table of it is built or held (our
        // design): a planet's entry is looked up by the planet itself, so
        // a row-less planet's entry is found too, and the map can never
        // keep a scene alive. A read that raises leaves here as the walk's
        // exception did. Two differences, unreachable with engine classes
        // [our design]: a set's members are its snapshot when reached (the
        // walk's live `_objects.values()` would raise if an override
        // changed the set mid-walk), and a member's Planet flag is read
        // then (an override reclassifying a member mid-walk).
        m.def("combat_k2_planets",
              &dauntless::host::kbind::k2_planets,
              py::arg("ships"), py::arg("planet_instances"),
              "THE BLOCKER's planets: (sets, rows) -- the step's [(Set "
              "handle, set)] and [(set handle, Object handle or -1, cx, cy, "
              "cz, radius, planet_instances.get(planet), hidden)], "
              "native_combat's old _k2_step_sets / _k2_planet_rows.");
        // A native roster, lazily, for a walk that runs Python between its
        // members (Stage 4c; roster::Lazy, the AI roster's rules): it
        // begins at the first next(), as a generator's body does, and
        // yields (object, handle or -1), the object owned. A member that
        // left every set since its set was reached and was collected is
        // passed over (R2); a row-less one too, counted (passed_row_less).
        // SHIP KINDS ONLY (ships, non_rock_ships, rocks; Stage 4c Task 1
        // fix round 1 ruling, our design): a member that left every set
        // is admitted on its snapshot's flags, exact for the ship and rock
        // flags (no stock path reclassifies an object no set holds) but not
        // for delete-me (SetDeleteMe works on any object) nor for row-less
        // non-ship members (a live torpedo would be passed over). Stage 4c
        // Task 5 adds warp_active (tick_warp_states' candidates): a ship
        // kind whose extra test (warp_pending) reads the mirror row when
        // the member is reached, so it is exact for a member that left
        // every set too. Every other kind raises ValueError: use
        // combat_roster_objects.
        struct RosterIter {
            roster::Kind kind = roster::Kind::Ships;
            bool started = false;
            roster::Lazy lazy;
        };
        py::class_<RosterIter>(m, "combat_RosterIter")
            .def("__iter__", [](py::object self) { return self; })
            .def("__next__",
                 [](RosterIter& it) {
                     if (!it.started) {
                         if (it.lazy.begin(it.kind) < 0)
                             throw py::error_already_set();
                         it.started = true;
                     }
                     std::int64_t handle = -1;
                     PyObject* o = it.lazy.next(&handle);
                     if (o == nullptr) {
                         if (PyErr_Occurred()) throw py::error_already_set();
                         throw py::stop_iteration();
                     }
                     return py::make_tuple(py::reinterpret_steal<py::object>(o),
                                           handle);
                 })
            .def("passed_row_less",
                 [](const RosterIter& it) { return it.lazy.row_less_passed; },
                 "Members passed over as row-less since the walk began.");
        m.def("combat_roster_iter",
              [](const std::string& kind) {
                  RosterIter it;
                  it.kind = roster::parse_kind(kind);
                  if (it.kind != roster::Kind::Ships &&
                      it.kind != roster::Kind::NonRockShips &&
                      it.kind != roster::Kind::Rocks &&
                      it.kind != roster::Kind::WarpActive)
                      throw std::invalid_argument(
                          "combat_roster_iter: kind must be 'ships', "
                          "'non_rock_ships', 'rocks' or 'warp_active', not '" +
                          kind + "' (use combat_roster_objects)");
                  return it;
              },
              py::arg("kind"),
              "A native ship roster (ships, non_rock_ships, rocks, "
              "warp_active) as a lazy "
              "iterator of (object, handle or -1), for a walk that runs "
              "Python between its members.");
        // ── The defensive-cloak controller (defensive_cloak.h; native App
        // layer Stage 4d Task 3) ──────────────────────────────────────────
        // tick_defensive_cloak: the Ships roster read whole at the call (as
        // `list(iter_ships())`: every set in order, each set's members in
        // `_objects` order, multiplicity kept; -1 for a member with no
        // row), the whole step natively, then its entries appended to the
        // effect queue in emission order as CLOAK_BEGIN / DECLOAK_BEGIN /
        // DEF_LOG (their delivery is Python's: effect_queue). No Python
        // runs in between. The step runs with the GIL released (Stage
        // 11+12 Task B1): the roster gathered before, the appends after.
        m.def("combat_defensive_cloak_step",
              [](double dt, bool dev) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_defensive_cloak_step");
                  namespace dc = cb::defensive_cloak;
                  namespace hq = dauntless::host;
                  const roster::Handles ships =
                      roster::handles_of(roster::Kind::Ships, false);
                  const dc::DefensiveSession s =
                      released_compute(ComputeSite::Cloak, [&] {
                          return cb::defensive_cloak::step(
                              cb::mirror(), ships.rows, dt, dev);
                      });
                  hq::EffectQueue& q = hq::effect_queue();
                  for (const dc::DefensiveEntry& e : s.entries) {
                      switch (e.kind) {
                          case dc::DefensiveEffect::CLOAK_BEGIN:
                              q.append_native(hq::EffectKind::CLOAK_BEGIN,
                                              e.subject);
                              break;
                          case dc::DefensiveEffect::DECLOAK_BEGIN:
                              q.append_native(hq::EffectKind::DECLOAK_BEGIN,
                                              e.subject);
                              break;
                          case dc::DefensiveEffect::LOG:
                              q.append_native(
                                  hq::EffectKind::DEF_LOG, e.subject,
                                  hq::EffectInt{static_cast<std::int64_t>(
                                      e.code)},
                                  e.pct);
                              break;
                      }
                  }
                  py::dict refusals;
                  for (size_t i = 0; i < s.refusals.size(); ++i)
                      refusals[dc::defensive_refusal_name(
                          static_cast<dc::DefensiveRefusal>(i))] =
                          s.refusals[i];
                  return py::make_tuple(refusals, s.not_stock);
              },
              py::arg("dt"), py::arg("dev"),
              "One native defensive-cloak step over the Ships roster for a "
              "tick of `dt` (defensive_cloak.h), the dev trace queued only "
              "with `dev`: its entries appended to the effect queue as "
              "CLOAK_BEGIN / DECLOAK_BEGIN / DEF_LOG; returns this call's "
              "refusals ({reason: count}, [the handle of each NOT_STOCK "
              "ship, cloak, hull or plant]).");
        m.def("combat_defensive_cloak_state",
              [](std::int64_t ship) -> py::object {
                  const cb::ObjectRow* o =
                      ship < 0 ? nullptr : cb::mirror().object(ship);
                  if (o == nullptr) return py::none();
                  return py::make_tuple(
                      o->def_hiding != 0, o->def_elapsed,
                      o->def_cooldown_set
                          ? py::object(py::float_(o->def_cooldown))
                          : py::object(py::none()));
              },
              py::arg("ship"),
              "Object handle `ship`'s controller state, (hiding, elapsed, "
              "cooldown or None); None for a handle that names no live "
              "Object row.");
        m.def("combat_defensive_cloak_set",
              [](std::int64_t ship, std::int64_t hiding, double elapsed,
                 std::optional<double> cooldown) {
                  dauntless::host::store_offmain::require_main(
                      "combat_defensive_cloak_set");
                  cb::mirror().set_defensive(ship, hiding, elapsed,
                                             cooldown ? 1 : 0,
                                             cooldown ? *cooldown : 0.0);
              },
              py::arg("ship"), py::arg("hiding"), py::arg("elapsed"),
              py::arg("cooldown"),
              "Write Object handle `ship`'s controller state (tests; the "
              "step is the engine's only writer).");
        m.def("combat_defensive_cloak_reset",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_defensive_cloak_reset");
                  cb::mirror().clear_defensive();
              },
              "reset_defensive_cloak_state: every row's controller state "
              "cleared.");
        // ── The warp-state step (warp_in_step.h; native App layer Stage 4d
        // Task 5) ─────────────────────────────────────────────────────────
        // warp_state.tick_warp_states at gl.warp_states: the warp_active
        // roster read whole at the call (every set in order, each set's
        // members in `_objects` order, multiplicity kept; a member is
        // admitted on the row's slide or transition, -1 for one with no
        // row), then warp_in_step per handle in that order
        // (warp_in_step_all: the loop is the library's, so one release
        // covers it; Stage 11+12 Task B1). No Python runs in between and
        // no event is emitted. Admission read at the
        // snapshot is exact: a step only ever clears a slide or a
        // transition, so it never makes a later member admissible, and a
        // later member an earlier step cleared reads nothing to do.
        m.def("combat_warp_states_step",
              [](double dt) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_warp_states_step");
                  namespace wi = cb::warp_in;
                  const roster::Handles ships =
                      roster::handles_of(roster::Kind::WarpActive, false);
                  const std::vector<wi::WarpStepRefused> r =
                      released_compute(ComputeSite::WarpStates, [&] {
                          return cb::warp_in::warp_in_step_all(
                              cb::mirror(), dauntless::transform_store(),
                              ships.rows, dt);
                      });
                  // The keep follows the handle: a slide this step ended
                  // wrote `_placement` -1 with no Python, and the deleted
                  // _end_dewarp_drive's `self._placement = None` dropped
                  // `_placement_keep` too (T20 slice 20-Xa fix round 1;
                  // 20-Xa review Y I-2). Back under the GIL, per roster
                  // ship, in roster order: its warp engine's keep goes when
                  // the record's placement is -1 (a -2 referent keeps it).
                  for (const std::int64_t h : ships.rows) {
                      const cb::ObjectRow* o = h < 0 ? nullptr : cb::mirror().object(h);
                      if (o == nullptr || o->_warp_engine_subsystem < 0) continue;
                      const std::int64_t sub = o->_warp_engine_subsystem;
                      const cb::SubsystemRow* srow = cb::mirror().subsystem(sub);
                      if (srow == nullptr || srow->warp()._placement != -1) continue;
                      PyObject* sobj = dauntless::host::rowobj::get(sub);
                      if (sobj == nullptr) continue;
                      const int rc = dauntless::host::subsystems::we_drop_placement_keep(sobj);
                      Py_DECREF(sobj);
                      if (rc < 0) throw py::error_already_set();
                  }
                  py::list refused;
                  for (const wi::WarpStepRefused& x : r)
                      refused.append(py::make_tuple(
                          x.handle, wi::warp_refusal_name(x.why),
                          x.not_stock));
                  return refused;
              },
              py::arg("dt"),
              "One native warp-state step (warp_in_step.h) over the "
              "warp_active roster for a tick of `dt`: [(ship handle, "
              "reason, the not-stock handle or -1)] for each ship refused "
              "(nothing of it written).");
        m.def("combat_warp_sub_step",
              [](std::int64_t sub, double dt, int part) {
                  namespace wi = cb::warp_in;
                  dauntless::host::store_offmain::require_main(
                      "combat_warp_sub_step");
                  wi::WarpStepResult r;
                  if (part == 0)
                      r = wi::dewarp_drive_step(
                          cb::mirror(), dauntless::transform_store(), sub,
                          dt);
                  else if (part == 1)
                      r = wi::transition_step(cb::mirror(), sub, dt);
                  else
                      throw std::invalid_argument(
                          "combat_warp_sub_step: part must be 0 (the "
                          "slide) or 1 (the transition)");
                  return py::make_tuple(wi::warp_refusal_name(r.refusal),
                                        r.not_stock);
              },
              py::arg("sub"), py::arg("dt"), py::arg("part"),
              "One warp engine's step_dewarp_drive (part 0) or "
              "tick_transition (part 1) natively: (reason, the not-stock "
              "handle or -1); reason 'none' when it ran.");
        m.def("combat_warp_in_constants",
              [] {
                  namespace wi = cb::warp_in;
                  return py::make_tuple(wi::kDriveSeconds, wi::kLandEpsilon,
                                        wi::kNotWarping, wi::kWorldSpace,
                                        wi::kDyingThreshold);
              },
              "(DEWARP_DRIVE_SECONDS, _LAND_EPSILON, WES_NOT_WARPING, "
              "DIRECTION_WORLD_SPACE, DYING_THRESHOLD): warp_in_step.h's "
              "twins of the Python constants (pinned equal by a test).");
        m.def("combat_env_event_hz",
              [] {
                  return py::make_tuple(cb::radiation::kEventHz,
                                        cb::nebula::kEnvDamageEventHz);
              },
              "(radiation EVENT_HZ, nebula ENV_DAMAGE_EVENT_HZ): "
              "radiation_step.h's and nebula_track.h's twins of the "
              "Python 16 Hz event rates (pinned equal by tests).");
        // The published-pose buffer (published_poses.h): the motion stage's
        // last act copies each ship row's pose and velocity here, tagged
        // with the tick. GIL held: one short copy, mirror unwritten. With
        // `handles` None the rows are the native non-rock roster's (the
        // stage's; roster::handles_of), -1 for a ship with no row.
        // Held by policy, not released (spec 2026-11-20 ruling 5: few
        // coarse release points; this is a µs copy).
        m.def("combat_motion_publish",
              [](const std::optional<std::vector<std::int64_t>>& handles,
                 std::int64_t tick) {
                  dauntless::host::store_offmain::require_main("combat_motion_publish");
                  const std::vector<std::int64_t> rows =
                      handles ? *handles
                              : roster::handles_of(
                                    roster::Kind::NonRockShips, false)
                                    .rows;
                  cb::published_poses().publish(
                      cb::mirror(), dauntless::transform_store(), rows,
                      tick);
              },
              py::arg("handles"), py::arg("tick"),
              "Replace the published-pose buffer with these Object handles' "
              "poses (None: the native non-rock roster's), tagged `tick` "
              "(-1 and stale handles skipped).");
        m.def("combat_motion_published",
              [] {
                  const cb::PublishedPoses& pp = cb::published_poses();
                  py::list out;
                  for (const cb::PublishedPose& p : pp.all())
                      out.append(py::make_tuple(
                          p.object,
                          py::make_tuple(p.pos[0], p.pos[1], p.pos[2]),
                          py::make_tuple(p.rot[0], p.rot[1], p.rot[2],
                                         p.rot[3], p.rot[4], p.rot[5],
                                         p.rot[6], p.rot[7], p.rot[8]),
                          py::make_tuple(p.vel[0], p.vel[1], p.vel[2])));
                  return py::make_tuple(pp.tick(), out);
              },
              "(tick, [(handle, pos3, rot9, vel3), ...]): the published "
              "buffer (tests).");
        m.def("combat_motion_published_clear",
              [] {
                  dauntless::host::store_offmain::require_main("combat_motion_published_clear");
                  cb::published_poses().clear();
              });
        // The read window (published_poses.h): publish opens it, this
        // closes it (native_motion.close_published).
        m.def("combat_motion_published_close",
              [] {
                  dauntless::host::store_offmain::require_main("combat_motion_published_close");
                  cb::published_poses().close();
              });
        m.def("combat_motion_published_open",
              [] { return cb::published_poses().is_open(); });
        m.def("combat_pose_read",
              [](std::int64_t h) {
                  const auto& t = cb::combat_pose(cb::mirror(), h);
                  return py::make_tuple(
                      py::make_tuple(t.pos[0], t.pos[1], t.pos[2]),
                      py::make_tuple(t.rot[0], t.rot[1], t.rot[2], t.rot[3],
                                     t.rot[4], t.rot[5], t.rot[6], t.rot[7],
                                     t.rot[8]));
              },
              py::arg("h"),
              "(pos3, rot9): the pose the combat kernels read for Object "
              "handle h right now -- published inside the read window, "
              "else live (tests).");
        // ── The detection kernel (sensor_detect.h) ───────────────────────
        // The HANDLE-LEVEL bindings (tests, recorders, the audit): each is
        // the kernel function of the same name, for Object row handles and
        // the clocks given. ValueError is the kernel's refusal: a ref the
        // query reached is unrepresentable (-2) or gone, a transform is
        // invalid, the nebula noise met a non-finite value, or the mirror
        // cannot prove the rule's answer. The engine's public names
        // (sensor_detection.can_detect, ...) are the object-level entries
        // of sensor_queries.cc ("sensor_<query>"), not these. Named
        // sensor_kernel_* since T20 slice 20k-c (Ruling CPA-48 N-1).
        // sensor_detect.h SensorSkips: set-list members can_detect skipped
        // because the mirror cannot name them, by list.
        m.def("combat_sensor_skip_counts", [] {
            const auto& s = cb::sensor_skips();
            py::dict d;
            d["rock_members"] = s.rock_members;
            d["concealment_nebulae"] = s.concealment_nebulae;
            d["jammed_nebulae"] = s.jammed_nebulae;
            return d;
        });
        m.def("combat_sensor_reset_skip_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_sensor_reset_skip_counts");
                  cb::sensor_skips() = cb::SensorSkips{};
              });
        m.def("sensor_kernel_can_detect",
              [](std::int64_t obs, std::int64_t tgt, double now, bool use_memo,
                 std::optional<double> dist_sq, bool apply_concealment,
                 std::optional<double> concealment,
                 std::optional<double> occ_now) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_can_detect");
                  return cb::can_detect(cb::mirror(), obs, tgt, now, use_memo,
                                        dist_sq, apply_concealment,
                                        concealment, occ_now);
              },
              py::arg("obs"), py::arg("tgt"), py::arg("now"),
              py::arg("use_memo"), py::arg("dist_sq") = py::none(),
              py::arg("apply_concealment") = true,
              py::arg("concealment") = py::none(),
              py::arg("occ_now") = py::none(),
              "The kernel's can_detect for two Object row handles; use_memo "
              "is step_memo.active(). `now` is the nebula drift clock, "
              "`occ_now` the occlusion cache's (sensor_clocks()); absent, "
              "occ_now is now.");
        m.def("sensor_kernel_concealment_at",
              [](std::int64_t obj, double now) {
                  return cb::concealment_at(cb::mirror(), obj, now);
              },
              py::arg("obj"), py::arg("now"),
              "sensor_detection.concealment_at.");
        m.def("sensor_kernel_effective_sensor_range",
              [](std::int64_t obj) {
                  return cb::effective_sensor_range(cb::mirror(), obj);
              },
              py::arg("obj"), "sensor_detection.effective_sensor_range.");
        m.def("sensor_kernel_in_reach",
              [](std::int64_t obs, std::int64_t tgt) {
                  return cb::in_reach(cb::mirror(), obs, tgt);
              },
              py::arg("obs"), py::arg("tgt"), "sensor_detection.in_reach.");
        m.def("sensor_kernel_is_hidden_by_cloak",
              [](std::int64_t tgt) {
                  return cb::is_hidden_by_cloak(cb::mirror(), tgt);
              },
              py::arg("tgt"), "sensor_detection.is_hidden_by_cloak.");
        m.def("sensor_kernel_jammed",
              [](std::int64_t obs, std::int64_t tgt) {
                  return cb::jammed(cb::mirror(), obs, tgt);
              },
              py::arg("obs"), py::arg("tgt"), "sensor_detection.jammed.");
        m.def("sensor_kernel_occ_blocked",
              [](std::int64_t obs, std::int64_t tgt, double now) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_occ_blocked");
                  return cb::occ_blocked(cb::mirror(), obs, tgt, now);
              },
              py::arg("obs"), py::arg("tgt"), py::arg("now"),
              "sensor_occlusion.blocked, with its per-set caches.");
        // THE MAIN-THREAD RULE first (CPA-53; final review I1): the
        // occlusion caches, the tick time and the latch are the sensor
        // kernel's, so off the main thread each refuses before it writes.
        m.def("sensor_kernel_occ_begin_tick",
              [](double t) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_occ_begin_tick");
                  cb::occ_begin_tick(cb::mirror(), t);
              },
              py::arg("t"), "sensor_occlusion.begin_tick.");
        m.def("sensor_kernel_occ_reset",
              [] {
                  dauntless::host::store_offmain::require_main("sensor_kernel_occ_reset");
                  cb::occ_reset(cb::mirror());
              },
              "sensor_occlusion.reset (the caches and the tick time).");
        m.def("sensor_kernel_latch_reset",
              [] {
                  dauntless::host::store_offmain::require_main("sensor_kernel_latch_reset");
                  cb::latch_reset(cb::mirror());
              },
              "sensor_detection.reset_concealment_state.");
        m.def("sensor_kernel_latched",
              [](std::int64_t obs, std::int64_t tgt) {
                  return cb::latched(cb::mirror(), obs, tgt);
              },
              py::arg("obs"), py::arg("tgt"),
              "The latch for two Object row handles (ValueError on a stale one).");
        m.def("sensor_kernel_set_latched",
              [](std::int64_t obs, std::int64_t tgt, bool broken) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_set_latched");
                  cb::set_latched(cb::mirror(), obs, tgt, broken);
              },
              py::arg("obs"), py::arg("tgt"), py::arg("broken"),
              "Write the latch for two Object row handles. ValueError, "
              "writing nothing, on a stale handle.");
        m.def("sensor_kernel_latch_snapshot",
              [](std::int64_t tgt) {
                  return cb::latch_snapshot(cb::mirror(), tgt);
              },
              py::arg("tgt"),
              "Observers latched against tgt, sorted (the audit's snapshot).");
        m.def("sensor_kernel_latch_restore",
              [](std::int64_t tgt, const std::vector<std::int64_t>& obs) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_latch_restore");
                  cb::latch_restore(cb::mirror(), tgt, obs);
              },
              py::arg("tgt"), py::arg("observers"),
              "Replace tgt's latch pairs with sensor_kernel_latch_snapshot's list.");
        m.def("sensor_kernel_latch_pairs",
              [](std::int64_t h) {
                  return cb::latch_pairs_of(cb::mirror(), h);
              },
              py::arg("h"),
              "Every latched (observer, target) pair h is in, sorted.");
        m.def("combat_memo_clear",
              [] {
                  // The thread first (the hygiene phase's slice 1.3, Ruling
                  // H-4): K1 and K2 read and write both maps with the GIL
                  // released; combat.apply_hit forgets on the main thread
                  // only (an off-main hit forgets at the drain's replay).
                  dauntless::host::store_offmain::require_main("combat_memo_clear");
                  cb::memo_clear(cb::mirror());
              },
              "step_memo.forget() for can_detect's answers and the mount memo. "
              "Main thread only, checked first.");
        // ── The sensor kernel's TEST-ONLY seams (C runtime phase 2 Task
        // 20, slice 20k-a; Ruling T20k-1 K-1). Listed in tests/helpers/
        // in_flight.py TEST_SEAMS (sensor_test_clear).
        m.def("sensor_test_set_local_concealment",
              [](py::object obj, py::object value) {
                  // The thread FIRST: nothing converted, nothing written.
                  dauntless::host::store_offmain::require_main(
                      "sensor_test_set_local_concealment");
                  // The value BEFORE the row: its __float__ can run Python
                  // (which can take the row away); the handle is read after.
                  double v = 0.0;
                  if (!value.is_none()) {
                      v = PyFloat_AsDouble(value.ptr());
                      if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
                  }
                  const std::int64_t h = dauntless::host::native_base::handle_of(
                      obj.ptr(), cb::Kind::Object);
                  if (h < 0 || cb::mirror().object(h) == nullptr)
                      throw py::value_error(
                          "sensor_test_set_local_concealment: the object has "
                          "no Object row");
                  auto& values = cb::mirror().sensor_state().test_local_concealment;
                  if (value.is_none()) {
                      values.erase(h);
                      return;
                  }
                  values[h] = v;
              },
              py::arg("obj"), py::arg("value"),
              "TEST ONLY: the local MetaNebula density the sensor kernel "
              "reads at `obj` (a real object with an Object row) is `value`; "
              "None removes it. concealment_at still takes max(local, "
              "min(profile term, cap)) and every rule after the sample runs. "
              "Keyed by the row HANDLE: set it after any forget_row; it goes "
              "with the row, with combat_clear and with sensor_test_clear. "
              "Main thread only.");
        m.def("sensor_test_clear",
              [] {
                  dauntless::host::store_offmain::require_main("sensor_test_clear");
                  cb::mirror().sensor_state().test_local_concealment.clear();
                  cb::sensor_query_counts() = cb::SensorQueryCounts{};
              },
              "TEST ONLY: every sensor_test_set_local_concealment value "
              "removed and sensor_query_counts zeroed. Main thread only.");
        m.def("sensor_query_counts",
              [] {
                  const auto& c = cb::sensor_query_counts();
                  py::dict d;
                  d["can_detect"] = c.can_detect;
                  d["concealment_at"] = c.concealment_at;
                  d["in_reach"] = c.in_reach;
                  d["jammed"] = c.jammed;
                  d["effective_sensor_range"] = c.effective_sensor_range;
                  d["is_hidden_by_cloak"] = c.is_hidden_by_cloak;
                  d["blocked"] = c.blocked;
                  return d;
              },
              "TEST readback: per sensor query, the kernel's answers since "
              "sensor_test_clear (a throw is not one; a query asked from "
              "inside another is counted too).");
        m.def("sensor_occ_state",
              [] {
                  const auto& st = cb::mirror().sensor_state();
                  py::dict d;
                  d["pair_sets"] = st.pair_cache.size();
                  d["rock_sets"] = st.rock_cache.size();
                  if (st.tick_time_set)
                      d["tick_time"] = st.tick_time;
                  else
                      d["tick_time"] = py::none();
                  return d;
              },
              "TEST readback: how many sets hold an occlusion pair cache / "
              "a major-rock list, and begin_tick's time (None until it runs).");

        // ── The weapon geometry (weapon_geometry.h) ──────────────────────
        // Each answers as the Python function of the same name would;
        // ValueError means "ask the Python" (a posed ship, a stale handle, an
        // unresolved pulse module, ...). Handles: Object rows for ships and
        // targets, Subsystem rows for banks, tubes and cannons; -1 is None.
        // Vectors are 3-tuples of doubles.
        auto vec = [](const cb::Vec3& v) {
            return py::make_tuple(v[0], v[1], v[2]);
        };
        auto opt_vec = [vec](const std::optional<cb::Vec3>& v) -> py::object {
            return v ? py::object(vec(*v)) : py::none();
        };
        m.def("combat_test_subsystem_world_position",
              [vec](std::int64_t sub, std::int64_t ship, bool use_memo) {
                  return vec(cb::subsystem_world_position(cb::mirror(), sub,
                                                          ship, use_memo));
              },
              py::arg("sub"), py::arg("ship"), py::arg("use_memo"));
        // THE FACE RULE (damage.h shield_face, the authority comment in
        // damage.cc): the face index a world point belongs to on the ship
        // row `ship`, as THE DAMAGE ENTRY chooses it. ValueError for a stale
        // handle or a degenerate scaled box.
        m.def("combat_test_shield_face",
              [](std::int64_t ship, const std::array<double, 3>& point) {
                  return cb::shield_face(cb::mirror(), ship,
                                         cb::Vec3{point[0], point[1], point[2]});
              },
              py::arg("ship"), py::arg("point"));
        m.def("combat_test_mount_memo_size", [] {
            return cb::mirror().sensor_state().mounts.size();
        });
        m.def("combat_test_resolve_aim_world",
              [vec](std::int64_t ship, std::int64_t target) {
                  return vec(cb::_resolve_aim_world(cb::mirror(), ship, target));
              },
              py::arg("ship"), py::arg("target"));
        m.def("combat_test_resolve_bank_aim_world",
              [vec](std::int64_t bank, std::int64_t target, bool use_memo) {
                  return vec(cb::_resolve_bank_aim_world(cb::mirror(), bank,
                                                         target, use_memo));
              },
              py::arg("bank"), py::arg("target"), py::arg("use_memo"));
        m.def("combat_test_emitter_in_arc",
              [](std::int64_t emitter, std::int64_t ship,
                 const std::array<double, 3>& aim) {
                  return cb::_emitter_in_arc(cb::mirror(), emitter, ship, aim);
              },
              py::arg("emitter"), py::arg("ship"), py::arg("aim"));
        m.def("combat_test_emitter_forward_world",
              [vec](std::int64_t emitter, std::int64_t ship) {
                  return vec(cb::_emitter_forward_world(cb::mirror(), emitter,
                                                        ship));
              },
              py::arg("emitter"), py::arg("ship"));
        m.def("combat_test_target_offset_world",
              [vec](std::int64_t target, const std::array<double, 3>& offset,
                    std::optional<std::int64_t> mount) {
                  return vec(cb::target_offset_world(
                      cb::mirror(), target, offset,
                      mount ? *mount : cb::kNoMount));
              },
              py::arg("target"), py::arg("offset"),
              py::arg("mount") = py::none(),
              "weapon_geometry.cc target_offset_world with an explicit "
              "mount_sub (None = no mount: a plain body point).");
        m.def("combat_test_authored_mount",
              [](std::int64_t target, const std::array<double, 3>& offset) {
                  const cb::ObjectRow* row = cb::mirror().object(target);
                  if (row == nullptr)
                      throw std::invalid_argument(
                          "combat_test_authored_mount: not a live Object");
                  return cb::authored_mount_subsystem(cb::mirror(), *row,
                                                      offset);
              },
              py::arg("target"), py::arg("offset"),
              "part_severance.authored_mount_subsystem: the subsystem "
              "handle, -1 (None) or -2 (the mirror cannot tell).");
        m.def("combat_test_mount_position",
              [vec](std::int64_t sub, std::int64_t ship) {
                  return vec(cb::subsystem_world_position(cb::mirror(), sub,
                                                          ship, false));
              },
              py::arg("sub"), py::arg("ship"),
              "subsystems._subsystem_world_position, unmemoised (ship -1 = "
              "None). ValueError 'part_stale' when a posed ship's part slot "
              "is not current.");
        m.def("combat_test_resolve_torpedo_aim_point",
              [opt_vec](std::int64_t tube, std::int64_t target) {
                  return opt_vec(cb::_resolve_torpedo_aim_point(cb::mirror(),
                                                                tube, target));
              },
              py::arg("tube"), py::arg("target"));
        m.def("combat_test_in_torpedo_cone",
              [](std::int64_t tube, std::int64_t ship,
                 const std::array<double, 3>& aim, bool use_memo) {
                  return cb::_in_torpedo_cone(cb::mirror(), tube, ship, aim,
                                              use_memo);
              },
              py::arg("tube"), py::arg("ship"), py::arg("aim"),
              py::arg("use_memo"));
        m.def("combat_test_solve_pulse_launch_direction",
              [opt_vec](std::int64_t cannon, std::int64_t ship,
                        std::int64_t target, bool use_memo) {
                  return opt_vec(cb::_solve_pulse_launch_direction(
                      cb::mirror(), cannon, ship, target, use_memo));
              },
              py::arg("cannon"), py::arg("ship"), py::arg("target"),
              py::arg("use_memo"));
        m.def("combat_test_target_within_range_gu",
              [](std::int64_t ship, std::int64_t target, double max_range_gu) {
                  return cb::_target_within_range_gu(cb::mirror(), ship, target,
                                                     max_range_gu);
              },
              py::arg("ship"), py::arg("target"), py::arg("max_range_gu"));
        m.def("combat_test_can_fire",
              [](std::int64_t bank, double now) {
                  const cb::CanFireResult r =
                      cb::can_fire(cb::mirror(), bank, now);
                  return py::make_tuple(r.ok, r.clear_depleted);
              },
              py::arg("bank"), py::arg("now"),
              "(ok, clear_depleted) of a leaf weapon's CanFire; writes nothing.");
        m.def("combat_test_weapon_system_offline",
              [](std::int64_t sys) {
                  return cb::weapon_system_offline(cb::mirror(), sys);
              },
              py::arg("sys"));

        // ── The K2 beam geometry (beam_geometry.h) ───────────────────────
        // Same convention as above: ValueError means "ask the Python".
        m.def("combat_test_resolve_bank_aim_world_at",
              [vec](std::int64_t bank, const std::array<double, 3>& point,
                    bool use_memo) {
                  return vec(cb::_resolve_bank_aim_world_at(cb::mirror(), bank,
                                                            point, use_memo));
              },
              py::arg("bank"), py::arg("point"), py::arg("use_memo"));
        m.def("combat_test_phaser_aim_point",
              [vec](std::int64_t ship, std::int64_t target, bool use_memo) {
                  const cb::AimPoint a =
                      cb::phaser_aim_point(cb::mirror(), ship, target, use_memo);
                  return py::make_tuple(vec(a.point), a.target_sub);
              },
              py::arg("ship"), py::arg("target"), py::arg("use_memo"),
              "((x, y, z), locked Subsystem handle or -1).");
        m.def("combat_test_strip_emit_position",
              [vec](std::int64_t bank, const std::array<double, 3>& target_world,
                    bool use_memo) {
                  return vec(cb::strip_emit_position(cb::mirror(), bank,
                                                     target_world, use_memo));
              },
              py::arg("bank"), py::arg("target_world"), py::arg("use_memo"));
        m.def("combat_test_accumulate_dwell",
              [](std::int64_t bank, double dt) {
                  const cb::DwellResult r =
                      cb::accumulate_dwell(cb::mirror(), bank, dt);
                  return py::make_tuple(r.flushed, r.new_dwell);
              },
              py::arg("bank"), py::arg("dt"),
              "(flushed, new _dwell); writes nothing.");
        m.def("combat_test_take_dwell",
              [](std::int64_t bank) {
                  const cb::DwellResult r = cb::take_dwell(cb::mirror(), bank);
                  return py::make_tuple(r.flushed, r.new_dwell);
              },
              py::arg("bank"), "(flushed, 0.0); writes nothing.");
        m.def("combat_test_ray_sphere_entry",
              [vec](const std::array<double, 3>& origin,
                    const std::array<double, 3>& dir, double max_dist,
                    const std::array<double, 3>& center,
                    double radius) -> py::object {
                  const cb::SphereEntry e = cb::ray_sphere_entry(
                      origin, dir, max_dist, center, radius);
                  switch (e.kind) {
                      case cb::SphereEntry::Kind::Point:
                          return vec(e.point);
                      case cb::SphereEntry::Kind::Origin:
                          return py::str("origin");  // Python's origin object
                      default:
                          return py::none();
                  }
              },
              py::arg("origin"), py::arg("dir"), py::arg("max_dist"),
              py::arg("center"), py::arg("radius"),
              "None, an (x, y, z) entry, or the string 'origin' (Python "
              "returned the origin object itself).");
        m.def("combat_test_world_radius",
              [](std::int64_t object) {
                  return cb::world_radius(cb::mirror(), object);
              },
              py::arg("object"));
        m.def("combat_test_shields_block",
              [](std::int64_t target, bool npc_shields_off,
                 std::int64_t player) {
                  return cb::shields_block(cb::mirror(), target,
                                           npc_shields_off, player);
              },
              py::arg("target"), py::arg("npc_shields_off"),
              py::arg("player"));
        m.def("combat_test_shield_bubble_entry",
              [opt_vec](std::int64_t target, const std::array<double, 3>& origin,
                        const std::array<double, 3>& dir, double max_dist) {
                  return opt_vec(cb::shield_bubble_entry(cb::mirror(), target,
                                                         origin, dir, max_dist));
              },
              py::arg("target"), py::arg("origin"), py::arg("dir"),
              py::arg("max_dist"));

        // ── The K3 projectile geometry (projectile_geometry.h) ───────────
        // Each answers as the Python function it ports; ValueError (from
        // bubble_bound_radius / steer_point_native) means "ask the Python".
        // guide_torpedo returns its status instead of raising.
        m.def("combat_test_bubble_bound_radius",
              [](std::int64_t ship) {
                  return cb::bubble_bound_radius(cb::mirror(), ship);
              },
              py::arg("ship"));
        m.def("combat_test_sphere_hit",
              [](const std::array<double, 3>& p, const std::array<double, 3>& c,
                 double r) { return cb::sphere_hit(p, c, r); },
              py::arg("p"), py::arg("c"), py::arg("r"));
        m.def("combat_test_advance_torpedo",
              [vec, opt_vec](const std::array<double, 3>& prev,
                             const std::array<double, 3>& vel, double dt,
                             double age, double ttl) {
                  const cb::Advance a =
                      cb::advance_torpedo(prev, vel, dt, age, ttl);
                  return py::make_tuple(vec(a.cur), a.age, a.expired,
                                        vec(a.seg), a.seg_len,
                                        opt_vec(a.aim_unit));
              },
              py::arg("prev"), py::arg("vel"), py::arg("dt"), py::arg("age"),
              py::arg("ttl"),
              "(cur, age, expired, seg, seg_len, aim_unit or None); seg, "
              "seg_len and aim_unit are meaningful only when not expired.");
        m.def("combat_test_steer_point",
              [vec](std::int64_t target, py::object offset,
                    std::int64_t mount_sub, const std::array<double, 3>& off) {
                  std::optional<cb::Vec3> o;
                  if (!offset.is_none())
                      o = offset.cast<std::array<double, 3>>();
                  return vec(cb::steer_point_native(cb::mirror(), target, o,
                                                    mount_sub, off));
              },
              py::arg("target"), py::arg("offset"), py::arg("mount_sub"),
              py::arg("off"),
              "offset: a 3-tuple or None (no target offset).");
        auto guide_result = [vec](const cb::GuideResult& r) -> py::tuple {
            using St = cb::GuideResult::Status;
            static const char* const kField[] = {
                "_last_seen_target_pos", "_last_target_vel", "_velocity"};
            switch (r.status) {
                case St::done: {
                    py::list w;
                    for (int i = 0; i < r.n_writes; ++i)
                        w.append(py::make_tuple(
                            kField[static_cast<int>(r.writes[i].field)],
                            vec(r.writes[i].value)));
                    // The mount attributed natively (-1 None), or None
                    // when the shot's `_mount_key` already matched.
                    return py::make_tuple(
                        "done", w,
                        r.attributed ? py::object(py::int_(r.mount))
                                     : py::object(py::none()));
                }
                case St::need_frame:
                    return py::make_tuple("frame", r.frame_set);
                case St::need_steer_point:
                    return py::make_tuple(
                        "steer_point",
                        py::make_tuple(r.resume.target, r.resume.speed,
                                       vec(r.resume.torp_pos)));
                default:
                    return py::make_tuple("guide",
                                          r.why ? r.why : "unknown");
            }
        };
        m.def("combat_test_guide_torpedo",
              [guide_result](std::int64_t torp, double dt, bool use_memo,
                             double drift_now, double occ_now) {
                  auto& mi = cb::mirror();
                  const cb::TorpedoRow row = mi.torpedoes().checked(torp);
                  return guide_result(cb::guide_torpedo(
                      mi, row, dt, cb::step_scan(), use_memo,
                      {drift_now, occ_now}));
              },
              py::arg("torp"), py::arg("dt"), py::arg("use_memo"),
              py::arg("drift_now"), py::arg("occ_now"),
              "('done', [(field, (x, y, z)), ...], mount) in _guide's write "
              "order, mount the subsystem handle attributed natively (-1 "
              "None) or None when nothing was attributed; "
              "('frame', set_handle); ('steer_point', (target, speed, "
              "torp_pos)) for combat_test_guide_torpedo_resume; or "
              "('guide', reason).");
        m.def("combat_test_guide_torpedo_resume",
              [guide_result](std::int64_t torp, double dt, std::int64_t target,
                             double speed,
                             const std::array<double, 3>& torp_pos,
                             const std::array<double, 3>& steer_point) {
                  auto& mi = cb::mirror();
                  const cb::TorpedoRow row = mi.torpedoes().checked(torp);
                  return guide_result(cb::guide_torpedo_resume(
                      mi, row, dt, {target, speed, torp_pos}, steer_point));
              },
              py::arg("torp"), py::arg("dt"), py::arg("target"),
              py::arg("speed"), py::arg("torp_pos"), py::arg("steer_point"),
              "The rest of _guide after a 'steer_point' answer.");

        // ── The K2 hull trace (beam_trace.h) ─────────────────────────────
        // The kernel reaches the renderer's trace only through these hooks:
        // trace_instance_for_python and instance_translation_for_python on
        // g_world, the very bodies of the ray_trace_mesh and
        // instance_translation bindings.
        cb::install_trace_hooks(combat_trace_hooks());
        m.def("combat_test_resolve_hit_point",
              [vec](std::int64_t target, py::object iid,
                    const std::array<double, 3>& origin, py::object dir,
                    double max_dist, const std::array<double, 3>& fallback,
                    py::object view_offset) {
                  std::optional<cb::InstanceId> id;
                  if (!iid.is_none()) {
                      const auto s = iid.cast<scenegraph::InstanceId>();
                      id = cb::InstanceId{s.index, s.generation};
                  }
                  std::optional<cb::Vec3> d, off;
                  if (!dir.is_none()) d = dir.cast<std::array<double, 3>>();
                  if (!view_offset.is_none())
                      off = view_offset.cast<std::array<double, 3>>();
                  const cb::ResolvedHit r = cb::resolve_hit_point(
                      cb::mirror(), cb::installed_trace_hooks(), target, id,
                      origin, d, max_dist, fallback, off);
                  static const char* const kTier[] = {"mesh", "sphere",
                                                      "fallback", "origin"};
                  return py::make_tuple(
                      vec(r.point),
                      r.normal ? py::object(vec(*r.normal)) : py::none(),
                      kTier[static_cast<int>(r.tier)]);
              },
              py::arg("target"), py::arg("iid"), py::arg("origin"),
              py::arg("dir"), py::arg("max_dist"), py::arg("fallback_point"),
              py::arg("view_offset"),
              "((x, y, z), normal (x, y, z) or None, tier): tier 'mesh', "
              "'sphere', 'fallback' (the point IS fallback_point) or 'origin' "
              "(the point IS origin). iid: an InstanceId or None (absent); "
              "dir / view_offset: a 3-tuple or None.");
        m.def("combat_test_narrow",
              [](double x) { return cb::narrow_like_pybind(x); },
              py::arg("x"), "The kernel's double -> float narrowing.");
        m.def("combat_test_pybind_narrow", [](float x) { return x; },
              py::arg("x"),
              "pybind's own narrowing of a float argument, for comparison.");

        // ── The K1 fire-control kernel (k1_fire_control.h) ───────────────
        // A stack of sessions over the mirror, each run whole by ONE
        // combat_k1_next (ONE CALL PER SESSION): its record is
        //   (DONE, no_fire_new)
        // No write goes to Python: the rows own every field K1 writes
        // (Stage 3b). `no_fire_new`: the K1NoFire names counted for the
        // first time since the counts were reset (the driver logs each
        // once). The record's queue entries go into the combat effect queue
        // (k1_append_entries) before it is returned.
        m.def("combat_k1_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K1Kind::kCount); ++i)
                d[cb::k1_kind_name(static_cast<cb::K1Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first in every session door (CPA-53; the
        // hygiene phase's slice 1.1): each begin pushes a session a
        // released compute runs, an end or abandon pops one.
        m.def("combat_k1_begin_pump",
              [](std::vector<std::int64_t> ships, double dt, double now,
                 bool use_memo, double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_pump");
                  cb::k1_kernel().begin_pump(std::move(ships), dt, now,
                                             use_memo, drift_now);
              },
              py::arg("ship_handles"), py::arg("dt"), py::arg("now"),
              py::arg("use_memo"), py::arg("drift_now"),
              "_pump_held_weapons over Object handles (-1: no row). `now` is "
              "weapon_subsystems._game_time(), `drift_now` native_combat.now() "
              "(can_detect's nebula drift clock), use_memo step_memo.active().");
        m.def("combat_k1_begin_system",
              [](std::int64_t system, double dt, double now, bool use_memo,
                 double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_system");
                  cb::k1_kernel().begin_system(system, dt, now, use_memo,
                                               drift_now);
              },
              py::arg("system"), py::arg("dt"), py::arg("now"),
              py::arg("use_memo"), py::arg("drift_now"),
              "StartFiring's immediate update (dt 0) on one system.");
        m.def("combat_k1_begin_tractor",
              [](std::int64_t system, std::int64_t target,
                 std::optional<std::array<double, 3>> offset, double now,
                 bool use_memo, double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_tractor");
                  cb::k1_kernel().begin_tractor(system, target, offset, now,
                                                use_memo, drift_now);
              },
              py::arg("system"), py::arg("target"), py::arg("offset"),
              py::arg("now"), py::arg("use_memo"), py::arg("drift_now"),
              "TractorBeamSystem.StartFiring's engage (k1_fire_control.h, THE "
              "TRACTOR WALK), its intent already written: `target` an Object "
              "handle (-1 None, -2 unnamed), `offset` the StartFiring "
              "offset's xyz when it is a TGPoint3, else None (the session's "
              "walk 1).");
        // THE SDK ROUTES' kernel steps (k1_fire_control.h): the SDK's own
        // weapon calls as one-weapon sessions and CanFire's native answer.
        // The routes themselves (k1_sdk_routes.h, k1session) call the
        // kernel directly since T20 slice 20-Z2 A4; these bindings serve
        // tests (the frozen oracle that also called them,
        // tests/helpers/oracle_sdk_routes.py, was deleted by hygiene slice
        // 2.11).
        m.def("combat_k1_begin_dumb",
              [](std::int64_t tube, double now, bool use_memo,
                 double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_dumb");
                  cb::k1_kernel().begin_dumb(tube, now, use_memo, drift_now);
              },
              py::arg("tube"), py::arg("now"), py::arg("use_memo"),
              py::arg("drift_now"),
              "Weapon.FireDumb(0, 1) on `tube` (its Subsystem handle).");
        m.def("combat_k1_begin_fire",
              [](std::int64_t weapon, std::int64_t target,
                 std::optional<std::array<double, 3>> offset,
                 std::optional<std::int64_t> ship_target, double now,
                 bool use_memo, double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_fire");
                  cb::k1_kernel().begin_fire(weapon, target, offset,
                                             ship_target, now, use_memo,
                                             drift_now);
              },
              py::arg("weapon"), py::arg("target"), py::arg("offset"),
              py::arg("ship_target"), py::arg("now"), py::arg("use_memo"),
              py::arg("drift_now"),
              "weapon.Fire(target, offset): `target` an Object handle (-1 "
              "None, -2 unnamed), `offset` Fire's offset xyz when it is a "
              "TGPoint3 (else None), `ship_target` the weapon's ship's "
              "GetTarget() handle, None when not read. combat_k1_result() "
              "after DONE: 1 fired, 0 not (a no-fire included).");
        m.def("combat_k1_result", [] { return cb::k1_kernel().result(); },
              "The top session's result (combat_k1_begin_fire), read after "
              "its DONE and before combat_k1_end.");
        m.def("combat_k1_can_fire",
              [](std::int64_t weapon, double now) {
                  const cb::CanFireResult r =
                      cb::k1_kernel().sdk_can_fire(weapon, now);
                  return py::make_tuple(r.ok, r.clear_depleted);
              },
              py::arg("weapon"), py::arg("now"),
              "weapon.CanFire() from the mirror: (ok, clear_depleted). "
              "ValueError when the mirror cannot answer.");
        // CanFire's latch clear (THE SDK ROUTES' CanFire, k1_sdk_routes.h,
        // calls k1session::clear_depleted itself): the weapon row's
        // `_depleted` := 0, the deleted generic combat_set_i(h,
        // _fid("_depleted"), 0)'s write (T20 slice 20-G5b). THE MAIN-THREAD
        // RULE first (RuntimeError, nothing written), then a released
        // compute's refusal; a stale or non-Subsystem handle, or a row of
        // no energy weapon, is the mirror's ValueError.
        m.def("combat_k1_clear_depleted",
              [](std::int64_t weapon) { k1session::clear_depleted(weapon); },
              py::arg("weapon"),
              "CanFire's latch clear: the weapon row's `_depleted` 0. The main "
              "thread only.");
        // weapon.Fire's read of the weapon row's stamped target (THE SDK
        // ROUTES' Fire, k1_sdk_routes.h, reads it in C; this binding serves
        // tests): its `_target` as an int, the deleted
        // generic combat_get_ref(h, _fid("_target"))'s read (T20 slice
        // 20-G5b): a handle, -1 none (or a referent whose row is gone), -2
        // a referent the mirror cannot name. A stale or non-Subsystem
        // handle is the mirror's ValueError. A read: writes nothing.
        m.def("combat_k1_weapon_target",
              [](std::int64_t weapon) {
                  return cb::mirror().get_ref(weapon, cb::Field::_target);
              },
              py::arg("weapon"),
              "The weapon row's stamped `_target` handle (-1 none, -2 "
              "unnamed).");
        m.def("combat_k1_next", [] {
            // THE MAIN-THREAD RULE first (CPA-53; final review m2).
            dauntless::host::store_offmain::require_main("combat_k1_next");
            // k1_step: the released compute and the entry appends (THE GIL
            // RELEASE; shared with the C K1 session, Stage 5b).
            const K1Step r = k1_step();
            return py::make_tuple(
                r.kind, py::reinterpret_steal<py::tuple>(
                            k1_no_fire_names(r.no_fire_new).release()));
        }, "The top session's record, the whole session: (DONE, "
           "no_fire_new) (see combat_k1_kinds).");
        m.def("combat_k1_walk_manual_offset",
              [](std::int64_t walk) -> py::object {
                  const std::optional<cb::Vec3> o =
                      cb::k1_kernel().walk_manual_offset(walk);
                  if (!o) return py::none();
                  return py::make_tuple((*o)[0], (*o)[1], (*o)[2]);
              },
              py::arg("walk"),
              "THE WALK OFFSET: the Manual Aim pick the top session's walk "
              "`walk` took its offset from, (x, y, z), or None when it was "
              "the system's _held_offset.");
        m.def("combat_k1_walk_offset",
              [](std::int64_t system) -> py::object {
                  const cb::Mirror& mm = cb::mirror();
                  const std::optional<cb::Vec3> o = cb::k1_live_held_offset(
                      mm, system, cb::climb_to_ship_of(mm, system));
                  if (!o) return py::none();
                  return py::make_tuple((*o)[0], (*o)[1], (*o)[2]);
              },
              py::arg("system"),
              "The walk offset K1 computes for `system` (its "
              "_live_held_offset() from the mirror): (x, y, z) or None.");
        m.def("combat_k1_end", [] {
                  dauntless::host::store_offmain::require_main("combat_k1_end");
                  cb::k1_kernel().end();
              },
              "Pop the top session (it must have returned DONE).");
        m.def("combat_k1_abandon", [] {
                  dauntless::host::store_offmain::require_main("combat_k1_abandon");
                  cb::k1_kernel().abandon();
                  // The exception path: whatever Python made of the
                  // session's record, trust no offset source.
                  cb::mirror().forget_offset_sources();
              },
              "Pop the top session whatever its state (exception path).");
        m.def("combat_k1_depth",
              [] { return cb::k1_kernel().depth(); });
        m.def("combat_k1_counts", [] {
            const auto& c = cb::k1_kernel().counts();
            py::dict d;
            d["k1_records"] = c.records;
            py::dict posed;
            posed["walks"] = c.posed_walks;
            posed["target_aims"] = c.posed_target_aims;
            d["k1_posed"] = posed;
            // The walk starts, and the effects logged as writes (round
            // trips): Fires on a beam already firing and stops of a bank not
            // firing.
            py::dict logged;
            logged["walk_start"] = c.logged_walk_start;
            logged["beam_sustain"] = c.logged_beam_sustain;
            // ... and the sustain stamps it skipped as changing nothing
            // (phase 6 A3).
            logged["beam_sustain_skips"] = c.logged_beam_sustain_skips;
            logged["idle_bank_stop"] = c.logged_idle_bank_stop;
            // ... and, as writes plus queue entries (spec 2026-11-02-combat-
            // fire-events §4.3): beam edges, failed aims, firing banks'
            // stops and the pump's system stops.
            logged["beam_edge"] = c.logged_beam_edge;
            logged["fire_failed"] = c.logged_fire_failed;
            logged["firing_bank_stop"] = c.logged_firing_bank_stop;
            logged["system_stop"] = c.logged_system_stop;
            // ... and launches at the boundary (spec 2026-11-02-combat-
            // launch-deferral §4.1): tube and dumb launches made as writes
            // plus a SPAWN, dumb fires refused.
            logged["tube_launch"] = c.logged_tube_launch;
            logged["dumb_launch"] = c.logged_dumb_launch;
            logged["dumb_refused"] = c.logged_dumb_refused;
            // ... and a cannon's: its drain, cooldown and SPAWN.
            logged["pulse_launch"] = c.logged_pulse_launch;
            // ... and the tractor walks (fire control native only, M4): the
            // pump's, and StartFiring's sessions.
            logged["tractor_walk"] = c.logged_tractor_walk;
            logged["tractor_start"] = c.logged_tractor_start;
            // ... and the SDK's own weapon calls (THE SDK ROUTES).
            logged["sdk_dumb_fire"] = c.logged_sdk_dumb_fire;
            logged["sdk_fire"] = c.logged_sdk_fire;
            logged["sdk_can_fire"] = c.logged_sdk_can_fire;
            d["k1_logged"] = logged;
            // Walks that did not fire that tick, by why (NO FIRE: R2, R3),
            // the driver's own summed in (kernel_session.h THE DRIVER'S
            // NO-FIRES; T20 slice 20-Z: no longer native_combat.counts').
            py::dict no_fire;
            for (size_t i = 0; i < c.no_fire.size(); ++i)
                no_fire[cb::k1_no_fire_name(static_cast<cb::K1NoFire>(i))] =
                    c.no_fire[i];
            dauntless::host::kernel_session::k1_py_no_fire_into(no_fire.ptr());
            d["k1_no_fire"] = no_fire;
            // The launches the kernel could not make, by why.
            py::dict launch;
            for (size_t i = 0; i < c.launch_why.size(); ++i)
                launch[cb::k1_launch_why_name(static_cast<cb::K1LaunchWhy>(i))] =
                    c.launch_why[i];
            d["k1_launch_reasons"] = launch;
            // The queue entries K1 produced, by kind.
            py::dict entries;
            for (size_t i = 0; i < c.entries.size(); ++i)
                entries[cb::k1_effect_name(static_cast<cb::K1Effect>(i))] =
                    c.entries[i];
            d["k1_entries"] = entries;
            return d;
        });
        m.def("combat_k1_reset_counts", [] {
            dauntless::host::store_offmain::require_main("combat_k1_reset_counts");
            cb::k1_kernel().reset_counts();
            dauntless::host::kernel_session::k1_py_no_fire_reset();
        });
        m.def("combat_k1_no_fire",
              [](py::handle why, py::handle message) {
                  dauntless::host::store_offmain::require_main("combat_k1_no_fire");
                  dauntless::host::kernel_session::k1_no_fire(why.ptr(), message.ptr());
              },
              py::arg("why"), py::arg("message"),
              "Fire control's driver-side no-fire (kernel_session.h THE DRIVER'S "
              "NO-FIRES): counted under `why` and logged once per why.");

        // ── The K0 charging kernel (k0_charging.h) ───────────────────────
        // One session over the mirror: host_loop._advance_weapons in the
        // per-tick model. next() runs the whole walk and returns one record
        //   (kind, refused_new)
        // of kind DONE (Stage 3b: no Python mid-kernel; what the mirror
        // cannot represent is a refusal, k0_charging.h REFUSALS). The rows
        // own every field K0 writes, so no write goes to Python. Its
        // entries go into the combat effect queue as it is returned
        // (k0_append_entries). refused_new: the K0Reason names refused for the first time since
        // the counts' reset (the driver logs each once).
        m.def("combat_k0_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K0Kind::kCount); ++i)
                d[cb::k0_kind_name(static_cast<cb::K0Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase's slice
        // 1.1): the session doors below check, then call the body alone.
        m.def("combat_k0_begin",
              [](py::handle ships, double dt, double now) {
                  dauntless::host::store_offmain::require_main("combat_k0_begin");
                  dauntless::host::kbind::k0_begin(ships, dt, now);
              },
              py::arg("ships"), py::arg("dt"), py::arg("now"),
              "Begin _advance_weapons(ships, dt) for one tick: `ships` the "
              "Python ship list (each one's Object handle read from its "
              "native base), `now` weapon_subsystems._game_time(). Every ship and "
              "weapon is native; what the mirror cannot represent is a "
              "counted refusal (no override guard, no hand-back).");
        // THE MAIN-THREAD RULE first (CPA-53; final review m2): each
        // binding below that runs a released compute (or opens the session
        // one runs) refuses off the main thread before anything is read or
        // written. The C drivers call the bodies, after their own check.
        m.def("combat_k0_next",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_next");
                  return dauntless::host::kbind::k0_next();
              },
              "The session's record, the whole walk: (DONE, refused_new) (see "
           "combat_k0_kinds).");
        m.def("combat_k0_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_end");
                  dauntless::host::kbind::k0_end();
              },
              "Close the session (it must have returned DONE).");
        m.def("combat_k0_abandon",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_abandon");
                  dauntless::host::kbind::k0_abandon();
              },
              "Close the session whatever its state (exception path).");
        m.def("combat_k0_open", &dauntless::host::kbind::k0_open);
        m.def("combat_k0_counts", &dauntless::host::kbind::k0_counts);
        // ── The subsystem stage (subsystem_step.h) ──────────────────────
        // One call per set runs the whole walk with no Python call (native
        // App layer Stage 3a): combat_subsys_run returns the session, whose
        // entries are already in the effect queue and whose repair
        // condition writes are already applied.
        m.def("combat_subsys_kinds", [] {
            py::dict pieces, effects, skips;
            for (int i = 0; i < static_cast<int>(cb::SubsystemPiece::kCount);
                 ++i)
                pieces[cb::subsystem_piece_name(
                    static_cast<cb::SubsystemPiece>(i))] = i;
            for (int i = 0; i < static_cast<int>(cb::SubsystemEffect::kCount);
                 ++i)
                effects[cb::subsystem_effect_name(
                    static_cast<cb::SubsystemEffect>(i))] = i;
            for (int i = 0; i < static_cast<int>(cb::SubsystemSkip::kCount);
                 ++i)
                skips[cb::subsystem_skip_name(
                    static_cast<cb::SubsystemSkip>(i))] = i;
            return py::make_tuple(pieces, effects, skips);
        }, "(pieces, entry kinds, skip reasons): name -> int.");
        py::class_<cb::SubsystemSession>(m, "combat_SubsystemSession")
            // The Object handles the walk ran, roster order (-1: no row).
            .def_readonly("ships", &cb::SubsystemSession::ships)
            .def_readonly("dt", &cb::SubsystemSession::dt)
            // THE ARTICULATION PIECE (subsystem_step.h): row handles in
            // roster order.
            .def_readonly("pose_changed", &cb::SubsystemSession::pose_changed)
            .def_readonly("flag_flipped", &cb::SubsystemSession::flag_flipped)
            .def_readonly("art_stepped", &cb::SubsystemSession::art_stepped)
            .def_property_readonly(
                "art_refusals",
                [](const cb::SubsystemSession& s) {
                    py::list out;
                    for (const auto& [pos, why] : s.art_refusals)
                        out.append(py::make_tuple(
                            pos, cb::articulation::art_refusal_name(
                                     static_cast<cb::articulation::ArtRefusal>(
                                         why))));
                    return out;
                },
                "The articulation piece's refusals: (ship position, reason "
                "name), walk order.")
            .def_property_readonly(
                "entry_counts",
                [](const cb::SubsystemSession& s) {
                    std::vector<std::int64_t> n(
                        static_cast<size_t>(cb::SubsystemEffect::kCount), 0);
                    for (const cb::SubsystemEntry& e : s.entries)
                        ++n[static_cast<size_t>(e.kind)];
                    return n;
                },
                "The entries the walk queued, by kind (combat_subsys_"
                "kinds()'s entry kinds index it).");
        // THE STAGE'S ROSTER (Stage 3e Task 8; roster::subsys_walk): the
        // native NonRockShips roster, a set at a time. mode START begins the
        // stage's walk (the set order as it begins) and reaches the first
        // set with ships; NEXT reaches the next one (snapshotted now, so
        // what the Python between two sets did to a later set is seen);
        // both return the reached set's handles (roster order, -1 for a
        // ship with no row), or None when no set is left (the walk is
        // over, nothing held). END drops a walk a raise left behind.
        m.def("combat_subsys_roster",
              [](int mode) -> py::object {
                  dauntless::host::store_offmain::require_main("combat_subsys_roster");
                  roster::Cursor& w = roster::subsys_walk();
                  if (mode == kMotionWalkEnd) {
                      w.clear();
                      return py::none();
                  }
                  if (mode == kMotionWalkStart)
                      w.begin(roster::Kind::NonRockShips);
                  else if (mode != kMotionWalkNext)
                      throw std::invalid_argument(
                          "combat_subsys_roster: mode " +
                          std::to_string(mode));
                  else if (w.sets.empty())
                      throw std::logic_error(
                          "combat_subsys_roster: no walk to go on with");
                  try {
                      if (!w.next_set()) {
                          w.clear();
                          return py::none();
                      }
                  } catch (...) {
                      w.clear();
                      throw;
                  }
                  return py::cast(w.handles);
              },
              py::arg("mode"),
              "The subsystem stage's roster (the native non-rock roster), "
              "a set at a time: mode native_subsystems._START / _NEXT -> "
              "the reached set's Object handles (-1: no row) or None (no "
              "set left); _END drops the walk.");
        m.def("combat_subsys_run",
              [](const std::optional<std::vector<std::int64_t>>& given,
                 double dt, py::object dmg_ctx) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_subsys_run");
                  // None: the set the stage's roster reached
                  // (combat_subsys_roster), copied: the walk runs with the
                  // GIL released, and the cursor is Python-reachable.
                  const roster::Cursor& w = roster::subsys_walk();
                  if (!given && w.pos.empty())
                      throw std::logic_error(
                          "combat_subsys_run: no set reached "
                          "(combat_subsys_roster first)");
                  const std::vector<std::int64_t> ships =
                      given ? *given : w.handles;
                  // The walk alone runs released (THE GIL RELEASE): it
                  // reads and writes the mirror only, and logs no write
                  // into Python; the entry appends and the repair batch
                  // below are CPython and keep the GIL.
                  cb::SubsystemSession s = released_compute(
                      ComputeSite::Subsystems, [&] {
                          return cb::subsystems::run(cb::mirror(), ships, dt);
                      });
                  // THE ENTRIES, in walk order: their state is already in
                  // the mirror (the rows own it), so they are queued now,
                  // whatever happens to the repair piece's entry batch
                  // below (rule F5).
                  subsys_append_entries(s.entries);
                  // The repair piece's condition writes (damage.h
                  // set_condition, killer None), every ship's: the rows
                  // own their values (Stage 3d), so only their entries are
                  // queued, in one batch, as combat_dmg_set_condition
                  // queues its own, under native_combat's damage applier
                  // context (its resolver).
                  if (!s.dmg.entries.empty()) {
                      PyObject* ctx = dmg_ctx.ptr();
                      if (!dmg_fast_ctx_ok(ctx)) {
                          s.dmg.clear();
                          throw std::runtime_error(
                              "subsystem stage: the damage applier context "
                              "is not usable (in use, or malformed)");
                      }
                      PyObject* done = dmg_fast_run(ctx, [&] {
                          damage_append_entries(s.dmg.entries, nullptr);
                          return DmgRun::Done;
                      });
                      s.dmg.clear();
                      if (done == nullptr) throw py::error_already_set();
                      Py_DECREF(done);
                  }
                  return s;
              },
              py::arg("ships"), py::arg("dt"), py::arg("dmg_ctx"),
              "One subsystem stage over `ships` (Object handles in roster "
              "order, -1 for a ship with no row; None: the set the stage's "
              "native roster reached, combat_subsys_roster) for a tick of "
              "`dt`: the whole walk (each ship's articulation piece last), "
              "its entries appended to the effect queue in walk "
              "order, then the repair piece's condition entries queued "
              "under `dmg_ctx` (native_combat._dmg_context()); the rows "
              "already own the condition values (Stage 3d).");
        m.def("combat_subsys_skips",
              [](const cb::SubsystemSession& s) {
                  py::list out;
                  for (const cb::SubsystemSkipRecord& k : s.skips)
                      out.append(py::make_tuple(
                          k.ship_pos, static_cast<int>(k.piece),
                          static_cast<int>(k.why), k.sub));
                  return out;
              },
              py::arg("session"),
              "The session's skips (subsystem_step.h THE SKIPS), in walk "
              "order: (ship_pos, piece, reason, subsystem handle or -1).");
        m.def("combat_subsys_skip_counts", [] {
            py::dict out;
            for (int p = 0; p < static_cast<int>(cb::SubsystemPiece::kCount);
                 ++p)
                for (int k = 0;
                     k < static_cast<int>(cb::SubsystemSkip::kCount); ++k) {
                    const auto n = cb::subsystems::skip_count(
                        static_cast<cb::SubsystemPiece>(p),
                        static_cast<cb::SubsystemSkip>(k));
                    if (n != 0)
                        out[py::make_tuple(
                            cb::subsystem_piece_name(
                                static_cast<cb::SubsystemPiece>(p)),
                            cb::subsystem_skip_name(
                                static_cast<cb::SubsystemSkip>(k)))] = n;
                }
            return out;
        }, "THE SKIPS, process-wide: {(piece, reason): count}, the non-zero "
           "ones, since the last combat_subsys_skip_counts_reset().");
        m.def("combat_subsys_skip_counts_reset",
              [] {
                  dauntless::host::store_offmain::require_main("combat_subsys_skip_counts_reset");
                  cb::subsystems::reset_skip_counts();
              },
              "Zero THE SKIPS' process-wide counts.");
        // ── The nebula tracker (nebula_track.h; native App layer Stage 4d
        // Task 1) ──────────────────────────────────────────────────────────
        // One NebulaTracker.update over a set: its members read from the
        // set index (the `_objects` order, multiplicity kept; the record's
        // ShipClass flag and row handle), the whole step natively, then its
        // entries appended to the effect queue in emission order as the
        // NEB_* kinds (their delivery is Python's: nebula_runtime). No
        // Python runs in between: the member keys are borrowed only until
        // the snapshot is copied into handles. The step runs with the GIL
        // released (Stage 11+12 Task B1).
        m.def("combat_nebula_step",
              [](py::handle pset, double dt) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_nebula_step");
                  namespace nb = cb::nebula;
                  namespace hq = dauntless::host;
                  auto& ix = si::host().ix;
                  std::vector<nb::NebulaMember> members;
                  for (const si::Key k : ix.members(si::key_of(pset))) {
                      nb::NebulaMember mb;
                      if (const auto r = ix.record(k)) {
                          mb.handle = r->handle;
                          mb.ship = r->is_ship;
                      }
                      members.push_back(mb);
                  }
                  const nb::NebulaSession s =
                      released_compute(ComputeSite::Nebula, [&] {
                          return cb::nebula::step(cb::mirror(), members, dt);
                      });
                  hq::EffectQueue& q = hq::effect_queue();
                  for (const nb::NebulaEntry& e : s.entries) {
                      switch (e.kind) {
                          case nb::NebulaEffect::ENTER:
                              q.append_native(hq::EffectKind::NEB_ENTER,
                                              e.nebula, e.ship,
                                              hq::EffectBool{e.first},
                                              e.hull, e.shield);
                              break;
                          case nb::NebulaEffect::ENV:
                              q.append_native(hq::EffectKind::NEB_ENV,
                                              e.nebula, e.ship);
                              break;
                          case nb::NebulaEffect::EXIT:
                              q.append_native(hq::EffectKind::NEB_EXIT,
                                              e.nebula, e.ship);
                              break;
                          case nb::NebulaEffect::RESTORE:
                              q.append_native(hq::EffectKind::NEB_RESTORE,
                                              e.ship);
                              break;
                          case nb::NebulaEffect::kCount:
                              throw std::logic_error(
                                  "nebula step: unknown queue entry");
                      }
                  }
                  py::dict refusals;
                  for (size_t i = 0; i < s.refusals.size(); ++i)
                      refusals[nb::nebula_refusal_name(
                          static_cast<nb::NebulaRefusal>(i))] =
                          s.refusals[i];
                  return refusals;
              },
              py::arg("pset"), py::arg("dt"),
              "One native nebula tracker step over set `pset` for a tick of "
              "`dt` (nebula_track.h): its entries appended to the effect "
              "queue as NEB_ENTER / NEB_ENV / NEB_EXIT / NEB_RESTORE; "
              "returns this call's refusals ({reason: count}).");
        m.def("combat_nebula_ships_in_armed",
              [] { return cb::nebula::ships_in_armed(cb::mirror()); },
              "The Object handles of the ships inside a nebula whose last "
              "visit armed it (ships_in_armed_nebula), each once.");
        m.def("combat_nebula_inside_any",
              [](std::int64_t ship) {
                  return cb::nebula::inside_any(cb::mirror(), ship);
              },
              py::arg("ship"),
              "Whether Object handle `ship` is inside any tracked nebula.");
        m.def("combat_nebula_reset",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_nebula_reset");
                  cb::nebula::reset(cb::mirror());
              },
              "NebulaTracker.reset: the tracker's state gone, every row's "
              "nebula_sensor_saved cleared.");
        // ── The radiation driver (radiation_step.h; Stage 4d Task 2) ─────
        // The set's members from the set index, as combat_nebula_step reads
        // them, the whole step natively, then its entries appended to the
        // effect queue in emission order as RAD_ENV (delivery: radiation.
        // deliver_env). The step runs with the GIL released (Stage 11+12
        // Task B1).
        m.def("combat_radiation_step",
              [](py::handle pset, double dt, double mult) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_radiation_step");
                  namespace rd = cb::radiation;
                  namespace hq = dauntless::host;
                  auto& ix = si::host().ix;
                  std::vector<rd::RadiationMember> members;
                  for (const si::Key k : ix.members(si::key_of(pset))) {
                      rd::RadiationMember mb;
                      if (const auto r = ix.record(k)) {
                          mb.handle = r->handle;
                          mb.ship = r->is_ship;
                      }
                      members.push_back(mb);
                  }
                  const rd::RadiationSession s =
                      released_compute(ComputeSite::Radiation, [&] {
                          return cb::radiation::step(cb::mirror(), members,
                                                     dt, mult);
                      });
                  hq::EffectQueue& q = hq::effect_queue();
                  for (const rd::RadiationEntry& e : s.entries)
                      q.append_native(hq::EffectKind::RAD_ENV, e.ship, e.r,
                                      e.m);
                  py::dict refusals;
                  for (size_t i = 0; i < s.refusals.size(); ++i)
                      refusals[rd::radiation_refusal_name(
                          static_cast<rd::RadiationRefusal>(i))] =
                          s.refusals[i];
                  return refusals;
              },
              py::arg("pset"), py::arg("dt"), py::arg("mult"),
              "One native radiation driver step over set `pset` for a tick "
              "of `dt` at difficulty multiplier `mult` (radiation_step.h): "
              "its entries appended to the effect queue as RAD_ENV; returns "
              "this call's refusals ({reason: count}).");
        m.def("combat_radiation_outage_start",
              [](std::int64_t sub, std::int64_t ship, double seconds) {
                  dauntless::host::store_offmain::require_main(
                      "combat_radiation_outage_start");
                  return cb::radiation::outage_start(cb::mirror(), sub, ship,
                                                     seconds);
              },
              py::arg("sub"), py::arg("ship"), py::arg("seconds"),
              "Subsystem `sub` out for `seconds` (its _radiation_out 1), "
              "ship `ship` (-1 none); False when `sub` names no live row.");
        m.def("combat_radiation_outage_listed",
              [](std::int64_t sub) {
                  return cb::radiation::outage_listed(cb::mirror(), sub);
              },
              py::arg("sub"), "Whether subsystem `sub` is out (listed).");
        m.def("combat_radiation_outages",
              [] { return cb::radiation::outages(cb::mirror()); },
              "[(subsystem handle, seconds left)] in start order.");
        m.def("combat_radiation_accumulators",
              [] { return cb::radiation::accumulators(cb::mirror()); },
              "[(ship handle, seconds banked)] for every accumulator.");
        m.def("combat_radiation_reset",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_radiation_reset");
                  cb::radiation::reset(cb::mirror());
              },
              "RadiationDriver.reset: every outage ended (written 0), every "
              "accumulator dropped.");
        m.def("combat_radiation_forget",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_radiation_forget");
                  cb::radiation::forget(cb::mirror());
              },
              "A new RadiationDriver: the outage list and the accumulators "
              "forgotten, nothing written.");
        // ── The tractor force (tractor_force.h) ──────────────────────────
        // One step over Object handles (host order, -1 for a ship with no
        // row; None: the native roster, roster::handles_of), writing the
        // transform store and, for each target HOLD damps, its row's
        // `_velocity` (native App layer Stage 3c, Task 7). Returns
        // (zero_velocity, captures, applied, skipped, row_less): the
        // targets HOLD damped, the engage geometry captured -- (system,
        // kind 1 hold_point / 2 tow_offset, (x, y, z)), already in the
        // mirror -- the firing projectors applied, the tractors the mirror
        // could not name, and the roster's ships with no Object row (left
        // out; 0 for explicit handles). The step runs with the GIL released
        // (Stage 11+12 Task B1): the roster before, the result after.
        // THE MAIN-THREAD RULE first (CPA-53; final review m2).
        m.def("combat_tractor_force_step",
              [](const std::optional<std::vector<std::int64_t>>& handles, double dt) {
                  dauntless::host::store_offmain::require_main("combat_tractor_force_step");
                  return dauntless::host::kbind::tractor_force_step(handles, dt);
              },
              py::arg("ship_handles"), py::arg("dt"),
              "One tractor force step (motion.tractors) over these Object "
              "handles, or with None the native roster's (every ship of "
              "every set, rocks included: iter_ships' order).");
        // ── Collision inputs (collision_frames.h); tests only ────────────
        m.def("combat_test_coll_is_warping",
              [](std::int64_t h) {
                  return cb::coll_is_warping(cb::mirror(), h);
              },
              py::arg("handle"),
              "The native twin of warp_state.is_ship_warping.");
        m.def("combat_test_coll_offset",
              [](std::int64_t a, std::int64_t b) -> py::object {
                  dauntless::host::frames_rows::sync_manager();
                  const auto off = cb::coll_offset_between(
                      a, b, cb::coll_frames_from_rows(cb::mirror()));
                  if (!off) return py::none();
                  return py::make_tuple((*off)[0], (*off)[1], (*off)[2]);
              },
              py::arg("set_a"), py::arg("set_b"),
              "The native twin of frames.offset_between over the table "
              "combat_coll_begin hands the step (coll_frames_from_rows; None "
              "for none).");
        // ── Collision-owned state (collision_store.h) ────────────────────
        m.def("combat_coll_get",
              [](int kind, std::int64_t key) {
                  const cb::CollisionState* s =
                      cb::collision_store().find(kind, key);
                  static const cb::CollisionState kDefault;
                  if (!s) s = &kDefault;
                  py::tuple ids(s->disabled.size());
                  for (size_t i = 0; i < s->disabled.size(); ++i)
                      ids[i] = py::int_(s->disabled[i]);
                  return py::make_tuple(s->overlay_set, s->overlay[0],
                                        s->overlay[1], s->overlay[2], s->on,
                                        ids);
              },
              py::arg("kind"), py::arg("key"),
              "(overlay_set, ox, oy, oz, on, disabled ids) -- the default "
              "when nothing is stored.");
        // Every writer below checks the main thread first (CPA-53; the
        // hygiene phase's slice 1.2), then refuses while a compute is
        // released (THE COMPUTE TRIPWIRE, mirror.h; Stage 11+12 Task C1,
        // ruling AB-2): the released collision walk reads the store. The
        // engine writes it on the main thread, never inside a compute; the
        // SDK doors (SetCollisionsOn, EnableCollisionsWith) queue an
        // off-main call for the drain (collision_state.py) instead.
        m.def("combat_coll_set_overlay",
              [](int kind, std::int64_t key, bool set, double x, double y,
                 double z) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_overlay");
                  cb::refuse_during_compute("combat_coll_set_overlay");
                  cb::CollisionState& s = cb::collision_store().state(kind, key);
                  s.overlay_set = set;
                  s.overlay = set ? std::array<double, 3>{x, y, z}
                                  : std::array<double, 3>{0.0, 0.0, 0.0};
              });
        m.def("combat_coll_add_overlay",
              [](int kind, std::int64_t key, double dx, double dy, double dz) {
                  dauntless::host::store_offmain::require_main("combat_coll_add_overlay");
                  cb::refuse_during_compute("combat_coll_add_overlay");
                  cb::CollisionState& s = cb::collision_store().state(kind, key);
                  if (!s.overlay_set) {
                      s.overlay_set = true;
                      s.overlay = {0.0, 0.0, 0.0};
                  }
                  s.overlay[0] = s.overlay[0] + dx;
                  s.overlay[1] = s.overlay[1] + dy;
                  s.overlay[2] = s.overlay[2] + dz;
              });
        m.def("combat_coll_set_on",
              [](int kind, std::int64_t key, bool on) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_on");
                  cb::refuse_during_compute("combat_coll_set_on");
                  cb::collision_store().state(kind, key).on = on;
              });
        m.def("combat_coll_set_disabled",
              [](int kind, std::int64_t key, std::vector<std::int64_t> ids) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_disabled");
                  cb::refuse_during_compute("combat_coll_set_disabled");
                  std::sort(ids.begin(), ids.end());
                  ids.erase(std::unique(ids.begin(), ids.end()), ids.end());
                  cb::collision_store().state(kind, key).disabled =
                      std::move(ids);
              });
        m.def("combat_coll_forget",
              [](int kind, std::int64_t key) {
                  dauntless::host::store_offmain::require_main("combat_coll_forget");
                  cb::refuse_during_compute("combat_coll_forget");
                  cb::collision_store().forget(kind, key);
              });
        m.def("combat_coll_clear", [] {
            dauntless::host::store_offmain::require_main("combat_coll_clear");
            cb::refuse_during_compute("combat_coll_clear");
            cb::collision_store().clear();
        });
        m.def("combat_coll_frame_skips", [] { return g_coll_frame_skips; },
              "Sets the collision step's frames table left out for an "
              "UNRESOLVED row frame (frames.frame_of raised at the set's "
              "door), summed over every combat_coll_begin since the last "
              "reset (Track A+B fix round 1, ruling AB-3).");
        m.def("combat_coll_reset_frame_skips",
              [] {
                  dauntless::host::store_offmain::require_main("combat_coll_reset_frame_skips");
                  g_coll_frame_skips = 0;
              },
              "Zero combat_coll_frame_skips (native_collisions.reset_counts).");
        m.def("combat_coll_set_pieces",
              [](std::int64_t h, const std::vector<std::tuple<double, double,
                     double, double, std::int64_t>>& in, bool has_bounds) {
                  dauntless::host::store_offmain::require_main("combat_coll_set_pieces");
                  cb::refuse_during_compute("combat_coll_set_pieces");
                  std::vector<cb::HullPiece> out;
                  out.reserve(in.size());
                  for (const auto& t : in) {
                      cb::HullPiece p;
                      p.centre = {std::get<0>(t), std::get<1>(t),
                                  std::get<2>(t)};
                      p.radius = std::get<3>(t);
                      p.part_slot = std::get<4>(t);
                      out.push_back(p);
                  }
                  cb::collision_store().set_pieces(h, std::move(out),
                                                   has_bounds);
              },
              py::arg("handle"), py::arg("pieces"), py::arg("has_bounds"),
              "Hull pieces [(cx, cy, cz, r, part_slot)]. has_bounds False "
              "clears; True keeps the entry, empty when every piece is "
              "severed.");
        m.def("combat_test_coll_pieces",
              [](std::int64_t h) -> py::object {
                  const auto* v = cb::collision_store().pieces(h);
                  if (!v) return py::none();
                  py::list out;
                  for (const auto& p : *v)
                      out.append(py::make_tuple(p.centre[0], p.centre[1],
                                                p.centre[2], p.radius,
                                                p.part_slot));
                  return std::move(out);
              },
              py::arg("handle"), "The stored pieces, or None; tests only.");
        m.def("combat_test_coll_state_counts",
              [] {
                  const auto& st = cb::collision_store();
                  return py::make_tuple(st.state_count(cb::kCollObject),
                                        st.state_count(cb::kCollChunk));
              },
              "(object states, chunk states) the collision store holds; "
              "tests only (the released walk never inserts, W-1).");
        // ── Debris chunk records (collision_store.h ChunkRow; the chunk table
        // and its tick are debris_chunks.cc since Stage 11+12 Task C2) ──
        m.def("combat_test_coll_chunk",
              [](std::int64_t key) -> py::object {
                  const cb::ChunkRow* r = cb::collision_store().chunk(key);
                  if (!r) return py::none();
                  py::tuple rot(9);
                  for (int i = 0; i < 9; ++i) rot[i] = py::float_(r->rot[i]);
                  py::object ang = py::none();
                  if (r->ang_set)
                      ang = py::make_tuple(r->ang[0], r->ang[1], r->ang[2]);
                  return py::make_tuple(
                      py::make_tuple(r->loc[0], r->loc[1], r->loc[2]), rot,
                      py::make_tuple(r->vel[0], r->vel[1], r->vel[2]), ang,
                      r->mass, r->radius, r->scale, r->obj_id, r->set);
              },
              py::arg("key"), "A chunk's record's pose, or None; tests only.");
        // ── The contact geometry twins (collision_geometry.h); tests only.
        // Roster entries are (kind, key); `consts` is
        // native_collisions.constants(). A pair binding snapshots both
        // bodies and shifts B's centre by `off` into A's frame, as
        // the collision step does, then asks the twin.
        static const auto coll_consts = [](const py::dict& d) {
            cb::CollConstants k;
            k.restitution = d["COLLISION_RESTITUTION"].cast<double>();
            k.damage_coeff = d["COLLISION_DAMAGE_COEFF"].cast<double>();
            k.decay_tau = d["COLLISION_DECAY_TAU"].cast<double>();
            k.fallback_mass = d["COLLISION_FALLBACK_MASS"].cast<double>();
            k.grind_coeff = d["COLLISION_GRIND_COEFF"].cast<double>();
            k.grind_min_damage_rate = d["kGrindMinDamageRate"].cast<double>();
            k.radius_scale = d["COLLISION_RADIUS_SCALE"].cast<double>();
            k.scuff_min = d["SCUFF_RADIUS_MIN_GU"].cast<double>();
            k.scuff_max = d["SCUFF_RADIUS_MAX_GU"].cast<double>();
            k.shield_axis_scale =
                d["SHIELD_ELLIPSOID_AXIS_SCALE"].cast<double>();
            k.shield_splash_reach =
                d["SHIELD_SPLASH_REACH_PER_RADIUS"].cast<double>();
            return k;
        };
        static const auto coll_v3 = [](const cb::Vec3& v) {
            return py::make_tuple(v[0], v[1], v[2]);
        };
        // THE CONSTANTS TABLE (Stage 11+12 Task C1): pushed, not handed to
        // each begin. Host-only (native_collisions.push_constants: at its
        // import and after a setter, both on the main thread; no engine
        // thread pushes it), and the released walk reads it, so off the
        // main thread it RAISES (store_offmain::require_main; ruling AB-2).
        m.def("coll_push_constants",
              [](const py::dict& consts) {
                  dauntless::host::store_offmain::require_main(
                      "coll_push_constants");
                  const cb::CollConstants k = coll_consts(consts);
                  g_coll_consts = k;
                  g_coll_consts_pushed = true;
              },
              py::arg("consts"),
              "Push the collision constants (native_collisions.constants()'s "
              "dict) the step reads; main thread only.");
        m.def("coll_constants",
              []() -> py::object {
                  if (!g_coll_consts_pushed) return py::none();
                  const cb::CollConstants& k = g_coll_consts;
                  py::dict d;
                  d["COLLISION_RESTITUTION"] = k.restitution;
                  d["COLLISION_DAMAGE_COEFF"] = k.damage_coeff;
                  d["COLLISION_DECAY_TAU"] = k.decay_tau;
                  d["COLLISION_FALLBACK_MASS"] = k.fallback_mass;
                  d["COLLISION_GRIND_COEFF"] = k.grind_coeff;
                  d["kGrindMinDamageRate"] = k.grind_min_damage_rate;
                  d["COLLISION_RADIUS_SCALE"] = k.radius_scale;
                  d["SCUFF_RADIUS_MIN_GU"] = k.scuff_min;
                  d["SCUFF_RADIUS_MAX_GU"] = k.scuff_max;
                  d["SHIELD_ELLIPSOID_AXIS_SCALE"] = k.shield_axis_scale;
                  d["SHIELD_SPLASH_REACH_PER_RADIUS"] = k.shield_splash_reach;
                  return std::move(d);
              },
              "The pushed collision constants as native_collisions."
              "constants() names them, or None before any push (tests).");
        static const auto coll_pair =
            [](const cb::CollCtx& c, int ka, std::int64_t kya, int kb,
               std::int64_t kyb, const cb::Vec3& off) {
                cb::CollBody a = cb::coll_snapshot(c, ka, kya);
                cb::CollBody b = cb::coll_snapshot(c, kb, kyb);
                if (!(off[0] == 0.0 && off[1] == 0.0 && off[2] == 0.0))
                    b.center = {b.center[0] + 1.0 * off[0],
                                b.center[1] + 1.0 * off[1],
                                b.center[2] + 1.0 * off[2]};
                return std::make_pair(a, b);
            };
        m.def("combat_test_coll_snapshot",
              [](int kind, std::int64_t key, const py::dict& consts) {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const cb::CollBody b = cb::coll_snapshot(c, kind, key);
                  return py::make_tuple(coll_v3(b.center), b.radius,
                                        b.inv_mass, b.movable,
                                        coll_v3(b.velocity),
                                        coll_v3(b.angular), b.shrink);
              },
              py::arg("kind"), py::arg("key"), py::arg("consts"),
              "The twin of collisions._resolve_body: (center, radius, "
              "inv_mass, movable, velocity, angular, shrink).");
        m.def("combat_test_coll_world_radius",
              [](int kind, std::int64_t key) {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(), {}};
                  return cb::coll_world_radius(c, kind, key);
              },
              py::arg("kind"), py::arg("key"),
              "The twin of collisions.world_radius.");
        m.def("combat_test_coll_closest_on_ellipsoid",
              [](const cb::Vec3& e, const cb::Vec3& y) {
                  return coll_v3(cb::coll_closest_on_ellipsoid(e, y));
              },
              py::arg("e"), py::arg("y"),
              "The twin of collisions._closest_on_ellipsoid.");
        m.def("combat_test_coll_piece_overlap",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const cb::PieceOverlap r =
                      cb::coll_deepest_piece_overlap(c, ka, kya, kb, kyb, off);
                  if (r.kind == cb::PieceOverlap::Kind::None)
                      return py::none();
                  if (r.kind == cb::PieceOverlap::Kind::Miss)
                      return py::tuple();
                  return py::make_tuple(coll_v3(r.ca), r.ra, coll_v3(r.cb),
                                        r.rb);
              },
              py::arg("kind_a"), py::arg("key_a"), py::arg("kind_b"),
              py::arg("key_b"), py::arg("b_offset"), py::arg("consts"),
              "The twin of the deleted collisions._deepest_piece_overlap: "
              "None, () or "
              "(ca, ra, cb, rb).");
        m.def("combat_test_coll_bubble_contact",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const auto ab = coll_pair(c, ka, kya, kb, kyb, off);
                  const cb::BubbleResult r =
                      cb::coll_bubble_contact(c, ab.first, ab.second);
                  if (r.kind == cb::BubbleResult::Kind::UseHull)
                      return py::none();
                  if (r.kind == cb::BubbleResult::Kind::Miss)
                      return py::str("miss");
                  return py::make_tuple(coll_v3(r.point), coll_v3(r.normal),
                                        r.pen);
              },
              py::arg("ship_kind"), py::arg("ship_key"), py::arg("rock_kind"),
              py::arg("rock_key"), py::arg("rock_offset"), py::arg("consts"),
              "The twin of collisions._bubble_contact: None, 'miss' or "
              "(point, normal, pen).");
        m.def("combat_test_coll_hull_contact",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts)};
                  const auto ab = coll_pair(c, ka, kya, kb, kyb, off);
                  const auto h =
                      cb::coll_hull_contact(c, ab.first, ab.second, off);
                  if (!h) return py::none();
                  return py::make_tuple(coll_v3(h->normal), h->pen,
                                        h->r_small, coll_v3(h->boundary_a),
                                        coll_v3(h->boundary_b), h->reach);
              },
              py::arg("kind_a"), py::arg("key_a"), py::arg("kind_b"),
              py::arg("key_b"), py::arg("b_offset"), py::arg("consts"),
              "The twin of the deleted collisions._hull_contact.");
        m.def("combat_test_coll_shield_contact",
              [](int ka, std::int64_t kya, int kb, std::int64_t kyb,
                 const cb::Vec3& off, const py::dict& consts,
                 bool npc_shields_off, std::int64_t player) -> py::object {
                  const cb::CollCtx c{cb::mirror(), cb::collision_store(),
                                      coll_consts(consts), npc_shields_off,
                                      player};
                  const auto ab = coll_pair(c, ka, kya, kb, kyb, off);
                  const cb::ShieldContact r =
                      cb::coll_shield_contact(c, ab.first, ab.second);
                  switch (r.kind) {
                  case cb::ShieldContact::Kind::None:
                      return py::none();
                  case cb::ShieldContact::Kind::Miss:
                      return py::str("miss");
                  case cb::ShieldContact::Kind::Flag:
                      return py::bool_(r.ship_is_a);
                  case cb::ShieldContact::Kind::Hit:
                      break;
                  }
                  const cb::HullContact& h = r.hull;
                  return py::make_tuple(coll_v3(h.normal), h.pen, h.r_small,
                                        coll_v3(h.boundary_a),
                                        coll_v3(h.boundary_b), h.reach,
                                        coll_v3(r.point), r.ship_is_a);
              },
              py::arg("kind_a"), py::arg("key_a"), py::arg("kind_b"),
              py::arg("key_b"), py::arg("b_offset"), py::arg("consts"),
              py::arg("npc_shields_off"), py::arg("player"),
              "The twin of the deleted collisions._shield_contact: "
              "None, 'miss', a bool "
              "or the bubble contact tuple.");
        m.def("combat_test_coll_scuff_radius",
              [](double r_small, double pen, const py::dict& consts) {
                  return cb::coll_scuff_radius(coll_consts(consts), r_small,
                                               pen);
              },
              py::arg("r_small"), py::arg("pen"), py::arg("consts"),
              "The twin of collisions.scuff_radius_gu.");
        // ── The native collision step (collision_step.h) ────────────────
        // One resumable session per frame, driven by
        // engine/appc/native_collisions.tick. begin applies and decays
        // every overlay and snapshots the enabled bodies, returning
        // [(roster index, why)] for the bodies it could not take (the
        // session is then over); next returns each stop as a dict, None
        // when the walk is done. A roster entry's set is read here from its
        // row: the object's _containing_set (an OwnedRef since Stage 7d, what
        // GetContainingSet returns), the chunk's pushed set.
        // Since Stage 11+12 Task C1 begin takes no Python inputs but its
        // four scalars (THE COLLISION STEP'S INPUTS: the held roster, the
        // pushed constants, the rows' frames), and begin's library call and
        // each next()'s run with the GIL released at ComputeSite::Collisions
        // (timer 12, collisions.compute): one release per segment between
        // stops, never across one (ruling 5), so a stop's synchronous SDK
        // events run held and every later pair reads what they changed.
        m.def("combat_coll_begin",
              [](double dt, bool resolve_pairs, bool npc_shields_off,
                 std::int64_t player) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_coll_begin");
                  if (!g_coll_consts_pushed)
                      throw std::runtime_error(
                          "combat_coll_begin: no collision constants pushed "
                          "(native_collisions.push_constants)");
                  if (!g_coll_roster_held)
                      throw std::runtime_error(
                          "combat_coll_begin: no roster held "
                          "(combat_coll_roster first)");
                  std::vector<cb::RosterEntry> roster = std::move(g_coll_roster);
                  g_coll_roster.clear();
                  g_coll_roster_held = false;
                  for (cb::RosterEntry& e : roster) {
                      if (e.kind == cb::kCollChunk) {
                          const cb::ChunkRow* r =
                              cb::collision_store().chunk(e.key);
                          e.set = r ? r->set : -1;
                      } else {
                          const cb::ObjectRow* o =
                              e.key >= 0 ? cb::mirror().object(e.key)
                                         : nullptr;
                          e.set = o ? o->_containing_set : -1;
                      }
                  }
                  // The mapped sets' frames from their rows (frames_table.h;
                  // Stage 11+12 Task A3): the manager's sets and the chunks'
                  // sets, as the deleted set_frames had.
                  dauntless::host::frames_rows::sync_manager();
                  std::vector<std::int64_t> chunk_sets;
                  for (const cb::RosterEntry& e : roster)
                      if (e.kind == cb::kCollChunk && e.set >= 0)
                          chunk_sets.push_back(e.set);
                  // A set left out for an unresolved frame is counted
                  // (ruling AB-3: combat_coll_frame_skips).
                  std::size_t unresolved = 0;
                  auto frames = cb::coll_frames_from_rows(
                      cb::mirror(), chunk_sets, &unresolved);
                  g_coll_frame_skips += unresolved;
                  // Every roster entry's state exists before the release
                  // (final review W-1; our design): the walk's knockback
                  // (CollisionStep::add_overlay) then never inserts into
                  // the store's hash maps while a find may run on another
                  // thread (CanCollide -> combat_coll_get, ruling AB-2).
                  // A default state reads exactly like an absent one
                  // (combat_coll_get's kDefault; begin skips !overlay_set,
                  // the walk's disabled() finds no ids), and an entry is
                  // forgotten with its row or chunk, as any state is.
                  // CollisionStore::state throws on an insert while a
                  // compute is released.
                  for (const cb::RosterEntry& e : roster)
                      cb::collision_store().state(e.kind, e.key);
                  // The overlays and the snapshot, released (Stage 11+12
                  // Task C1; ComputeSite::Collisions, timer 12).
                  const cb::CollConstants k = g_coll_consts;
                  const auto failed =
                      released_compute(ComputeSite::Collisions, [&] {
                          return cb::collision_step().begin(
                              std::move(roster), std::move(frames), k, dt,
                              resolve_pairs, npc_shields_off, player);
                      });
                  // THE WALK COUNTS (collision_stops.h): a frame whose
                  // snapshot took every body (the deleted Python's `if not
                  // failed: _counts["native_frames"] += 1`).
                  if (failed.empty())
                      dauntless::host::collision_stops::count_native_frame();
                  py::list out;
                  for (const cb::SnapshotFailure& f : failed)
                      out.append(py::make_tuple(f.index, f.why));
                  return out;
              },
              py::arg("dt"), py::arg("resolve_pairs"),
              py::arg("npc_shields_off"), py::arg("player"),
              "Begin a collision step over the roster combat_coll_roster "
              "held, the frames from the Set rows and the pushed constants: "
              "overlays applied, bodies snapshotted (GIL released). "
              "[(roster index, why)] for bodies the snapshot could not take.");
        m.def("combat_coll_next",
              []() -> py::object {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_coll_next");
                  // One segment of the pair walk, up to the next stop (or the
                  // end), released (Stage 11+12 Task C1, ruling 5) through
                  // the shared step the C stop loop uses (Task C4,
                  // collision_stops.h): a stop's events run between
                  // segments, GIL held.
                  namespace cs = dauntless::host::collision_stops;
                  const auto r = cs::coll_next_step();
                  if (!r) return py::none();
                  return cs::record_dict(*r);
              },
              "The next stop of the collision step (a dict), or None "
              "(tests; the stage's loop is collisions_run).");
        m.def("combat_coll_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_coll_end");
                  cb::collision_step().end();
              },
              "Abandon the collision step's session.");
        cb::set_snapshot_probe(
            &dauntless::host::collision_stops::coll_snapshot_probe);
        // THE REFUSALS (T20 slice 20-J, spec §10 ruling 23; collision_step.h
        // CollRefusals): native_collisions.counts() merges them under its
        // recorded keys (decision J-4 (a)). The read copies the counters
        // before it builds anything (CPA-66).
        m.def("combat_coll_refusals",
              [] {
                  const cb::CollRefusals got = cb::collision_step().refusals();
                  py::dict pairs;
                  for (const auto& [why, n] : got.pairs) pairs[py::str(why)] = n;
                  return py::make_tuple(got.snapshot_frames, pairs);
              },
              "(frames that left a body out of their snapshot, {reason: pairs "
              "refused}) since the last combat_coll_reset_refusals.");
        m.def("combat_coll_reset_refusals",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_coll_reset_refusals");
                  cb::refuse_during_compute("combat_coll_reset_refusals");
                  cb::collision_step().reset_refusals();
              },
              "Zero combat_coll_refusals (native_collisions.reset_counts); "
              "main thread first, never inside a released compute.");
        m.def("combat_k0_reset_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_reset_counts");
                  cb::k0_session().reset_counts();
              });

        // ── The K2 beam kernel (k2_beams.h) ──────────────────────────────
        // One session over the mirror: the `cb.phasers` loop. next() runs
        // the whole walk and returns one record
        //   (DONE, refused_new)
        // (Stage 3b: no Python mid-kernel; what the mirror cannot answer
        // is a refusal, k2_beams.h REFUSALS). No write goes to Python (the
        // rows own the weapon fields and, since Stage 3d, every value a
        // damage pulse writes: k2_beams.h THE DAMAGE PULSE). Its queue
        // entries (a firing bank's LOOP_STOP, each pulse's damage entries,
        // in walk order) go into the combat effect queue after the walk,
        // their operands resolved through the applier context.
        // refused_new: the K2Refusal names counted for the first time since
        // the counts' reset (the driver logs each once). After DONE,
        // combat_k2_drain presents the resting
        // contacts queued for the drain that it can (the shield splash,
        // k2_present_rest) and hands over the rest (k2_beams.h, RESTING
        // CONTACTS). A drained rest's layout (handles -1 = None, xyz = a
        // 3-tuple):
        //   (bank, target, ship, system, emitter_xyz, target_pos_xyz, dist,
        //    aim_unit_xyz | None, impact_xyz, normal_xyz | None, tier,
        //    bubble_xyz | None, shields_block True / False / None,
        //    flush_dwell, level, iid | None, view_offset_xyz | None)
        //       tier: "mesh", "sphere", "fallback", "origin", "bubble"
        //       (a blocker's: the impact point IS the bubble entry)
        // The context dict (combat_k2_begin: every key optional, defaults
        // below, except that a begin without "iids" keeps the previous
        // session's table):
        //   "npc_shields_off": bool (False)
        //   "player": Object handle or -1 (-1)
        //   "view_offsets": {Set handle: (x, y, z) or None} ({})
        //   "iids": {Object handle: ship_instances value} ({}): None is
        //       absent, an InstanceId traces, anything else is "not an
        //       InstanceId" (the sphere tier)
        //   "trace": bool (True): the installed hooks; False when
        //       host_io._h is None (every trace a miss)
        //   "pulse": THE DAMAGE PULSE's context (k2_pulse_ctx's dict; absent:
        //       every damage pulse is refused, pulse_context)
        //   "planets": THE BLOCKER's planets, a list of (set handle, Object
        //       handle or -1, cx, cy, cz, radius, planet_instances value,
        //       hidden) -- the value as "iids"', hidden planet.IsHidden() as
        //       a bool ([])
        // (kbind::kK2Tiers since T20 slice 20-I2b: K3's next() reads it.)
        static constexpr const auto& kK2Tiers = dauntless::host::kbind::kK2Tiers;
        auto k2_apply_ctx = &dauntless::host::kbind::k2_apply_ctx;
        m.def("combat_k2_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K2Kind::kCount); ++i)
                d[cb::k2_kind_name(static_cast<cb::K2Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase's slice
        // 1.1): the session doors check, then call the body alone.
        m.def("combat_k2_begin",
              [](std::vector<std::int64_t> ships, double dt, double now,
                 bool use_memo, double drift_now, const py::dict& ctx) {
                  dauntless::host::store_offmain::require_main("combat_k2_begin");
                  dauntless::host::kbind::k2_begin(std::move(ships), dt, now,
                                                   use_memo, drift_now, ctx);
              },
              py::arg("ship_handles"), py::arg("dt"), py::arg("now"),
              py::arg("use_memo"), py::arg("drift_now"), py::arg("ctx"),
              "The cb.phasers loop over Object handles (-1: no row). `now` "
              "and `drift_now` are K1's can_detect clocks "
              "(weapon_subsystems._game_time(), native_combat.now()); "
              "use_memo step_memo.active(); ctx as above.");
        // The native per-frame beam feed (beam_feed.h; native_combat.
        // beam_feed). ctx: "view" (Set handle, -1 none), "origin" (x, y, z),
        // "use_memo", the
        // four host_loop constants ("width_mutator", "phaser_brightness",
        // "tractor_brightness", "tractor_end_width_scale"), and K2's
        // "npc_shields_off" / "player" / "iids" / "trace" / "planets"
        // (k2_apply_ctx; the last, THE BLOCKER's, is this call's only,
        // absent = none). The
        // iid table persists here across calls, replaced only when ctx
        // carries "iids", as K2's does. Both beam vectors are assigned once
        // the whole feed is built. The mirror never makes it raise: an item
        // it cannot answer is skipped and counted (beam_feed.h, BeamSkip).
        // Returns (n_phasers, n_tractors, {skip reason: count}), the dict
        // holding only the reasons counted this frame.
        m.def("combat_beam_feed", &dauntless::host::kbind::beam_feed,
              py::arg("ships"), py::arg("ctx"),
              "Build this frame's phaser and tractor beam descriptors from "
              "the mirror into the render feeds (each ship's Object handle "
              "read from its native base); returns (phasers, tractors, {skip "
              "reason: count}). An item the mirror cannot answer is skipped "
              "and counted, never raised.");
        // The feeds' skip reasons, in their enum order: {"beam": [...],
        // "torpedo": [...]}. Its name is native_combat._REQUIRED_BINDINGS'
        // stale-build marker for the feeds' (n, n, skips) returns.
        m.def("combat_feed_skip_reasons", [] {
            py::list beam, torp;
            for (int i = 0; i < static_cast<int>(cb::BeamSkip::kCount); ++i)
                beam.append(cb::beam_skip_name(static_cast<cb::BeamSkip>(i)));
            for (int i = 0; i < static_cast<int>(cb::TorpedoSkip::kCount); ++i)
                torp.append(
                    cb::torpedo_skip_name(static_cast<cb::TorpedoSkip>(i)));
            py::dict d;
            d["beam"] = beam;
            d["torpedo"] = torp;
            return d;
        });
        // The native per-frame torpedo feed (torpedo_feed.h; native_combat.
        // torpedo_feed). ctx: "view" (Set handle, -1 none), "origin"
        // (x, y, z) (the frames are the Set rows', frames_table.h), the
        // host_loop knobs "brightness", "light_radius_scale",
        // "light_intensity", "fade_start", "cull", "eye" (None or x, y, z)
        // and "expected_rows" (len(projectiles._active)). Writes g_torpedoes
        // and holds the torpedo lights for set_dynamic_lights_budgeted; both
        // are assigned once the whole feed is built. The table never makes
        // it raise: a torpedo it cannot answer is skipped and counted
        // (torpedo_feed.h, TorpedoSkip).
        m.def("combat_torpedo_feed", &dauntless::host::kbind::torpedo_feed,
              py::arg("ctx"),
              "Build this frame's torpedo descriptors (into the render feed) "
              "and torpedo lights from the torpedo table, and the explosion "
              "lights from the explosion-light table (both held for "
              "set_dynamic_lights_budgeted); returns (n_torpedoes, "
              "n_torpedo_lights, {skip reason: count}). An item the tables "
              "cannot answer is skipped and counted, never raised.");
        // The native render feed (native App layer Stage 2, render_feed.h):
        // glow_maps.is_dark's state, pushed by glow_maps on every change.
        m.def("render_feed_set_dark",
              [](std::int64_t handle, bool dark) {
                  cb::dark_state().set(handle, dark);
              },
              py::arg("handle"), py::arg("dark"));
        m.def("render_feed_set_dark_global",
              [](bool dark) { cb::dark_state().set_global(dark); },
              py::arg("dark"));
        m.def("render_feed_clear_dark",
              [] { cb::dark_state().clear_objects(); },
              "Forget every per-object disable (glow_maps' epoch bump).");
        // The render feed items C, D, A, B and E iterate THE RENDER ROSTER
        // (render_roster.h, native App layer Stage 11+12 Task D1), in its
        // order, with no pair list from Python: native_render_feed's
        // _split_rowed / _glow_split / _emit_split, ported. A row-less entry
        // is refused (no_row, counted and logged once per item and reason);
        // note_path and the per-item counts are the roster's. `record`
        // (native_render_feed._feed_record; None in production) is called
        // once per kernel run with the deleted row-taking bindings' inputs
        // and outputs, (name, rows, args, out), exactly as they were (R1's
        // observer, tests/helpers/render_half_scenes.observe_feeds).
        //
        // Item C: the entries the render scope does not hide (the hide
        // mask's scope bit, hide_mask.h). The kernel's rows are keyed by row
        // position, never by iid (render_feed.h CloakRow). `decide(ship,
        // player)` (host_loop._cloak_decision_python) is called for each
        // entry the kernel hands back, in roster order, after every path is
        // noted: None, or (frac, pushed). Then, in roster order, every
        // engaged entry (frac > 0) takes the cloak bit and keeps its
        // fraction for item D, and the pushed ones go to the cloak pass
        // (hide_mask::push_cloak, Stage 11+12 Task D2: the list, the hide
        // and the fractions held natively, where Python built them).
        m.def("render_feed_cloak",
              [](const py::object& player, const py::object& decide,
                 const py::object& record) {
                  // A writer door of the hide mask (hide_mask.h THREADS).
                  so::require_main("render_feed_cloak");
                  cb::refuse_during_compute("render_feed_cloak");
                  std::vector<rr::EntryRef> rowed;
                  std::vector<cb::CloakRow> in;
                  for (const rr::EntryRef& e : rr::snapshot()) {
                      if ((e->hide & hm::kScope) != 0) continue;
                      const std::int64_t h = rr::live_handle(*e);
                      if (h < 0) {
                          rr::refuse(*e, rr::kCloak, rr::kNoRow);
                          continue;
                      }
                      in.push_back(
                          {h, static_cast<std::int64_t>(rowed.size())});
                      rowed.push_back(e);
                  }
                  const std::int64_t ph =
                      player.is_none() ? -1 : rr::slot_of(player.ptr());
                  cb::CloakOut out;
                  cb::render_feed_cloak(cb::mirror(), in, ph, out);
                  if (!record.is_none()) {
                      py::list rows;
                      for (const cb::CloakRow& r : in)
                          rows.append(py::make_tuple(r.ship, r.key));
                      feed_record(record, "render_feed_cloak", rows,
                                  py::make_tuple(ph),
                                  py::make_tuple(out.push, out.hide,
                                                 out.fallback));
                  }
                  // 0 undecided, 1 pushed, 2 hidden only, 3 the Python body.
                  std::vector<int> state(rowed.size(), 0);
                  std::vector<double> frac(rowed.size(), 0.0);
                  for (const auto& [k, f] : out.push) {
                      state[k] = 1;
                      frac[k] = f;
                  }
                  for (const std::int64_t k : out.hide) {
                      if (state[k] == 0) {
                          // Hidden and not pushed: a fully cloaked
                          // non-player, GetTransitionFraction exactly 1.0.
                          state[k] = 2;
                          frac[k] = 1.0;
                      }
                  }
                  for (const std::int64_t k : out.fallback) state[k] = 3;
                  for (std::size_t k = 0; k < rowed.size(); ++k)
                      rr::note_path(*rowed[k], rr::kCloak, state[k] != 3);
                  for (std::size_t k = 0; k < rowed.size(); ++k) {
                      if (state[k] != 3) continue;
                      const py::object d = decide(rowed[k]->key, player);
                      if (d.is_none()) {
                          state[k] = 0;    // no cloak, or fully decloaked
                          continue;
                      }
                      const py::tuple t(d);  // `frac, pushed = d`
                      if (t.size() != 2)
                          throw py::value_error(
                              "cloak decision: expected (frac, pushed)");
                      frac[k] = py::float_(t[0]).cast<double>();
                      state[k] = feed_truthy(t[1].ptr()) ? 1 : 2;
                  }
                  std::vector<std::pair<rr::EntryRef, double>> shells;
                  for (std::size_t k = 0; k < rowed.size(); ++k) {
                      if (state[k] == 0) continue;
                      // The hull leaves the opaque pass while the shell
                      // owns it (the cloak bit; the flush decides).
                      hm::engage_cloak(*rowed[k], frac[k]);
                      if (state[k] == 1) shells.emplace_back(rowed[k], frac[k]);
                  }
                  hm::push_cloak(shells);
              },
              py::arg("player"), py::arg("decide"),
              py::arg("record") = py::none());
        // Item D: running-light levels, `lit` ({iid: phase},
        // session.ship_running_lights) in ITS order: an iid no roster entry
        // holds, or whose entry the hide mask darkens (hide_mask.h
        // kDarkens: every reason but cloak and spv), reads 0.0; for each
        // other one not in `preview` (the SPV's previewed instances)
        // `resend(ship, iid, phase)` is called first (host_loop's articulated
        // re-send), in that order. Then, with `native`, the kernel over those
        // entries in ROSTER order (those with the spv bit or in `preview`
        // run Python; a row-less one is refused: 0.0), the cloak item's
        // fractions this frame from the entries; without it (the cloak item
        // did not run, or the dev forced glow preview) every one runs
        // Python. Returns (levels, python): `levels` [(iid, level)] in lit's
        // order, (iid, None) holding the place of each entry in `python`,
        // [(slot, ship, iid, phase)] the caller runs the Python body for
        // and puts at levels[slot]. No entry to light: no kernel run.
        m.def("render_feed_running_levels",
              [](const py::object& lit, const py::object& preview,
                 bool native, const py::object& now,
                 const py::object& resend, const py::object& record) {
                  // The entries stay alive across the re-send callouts.
                  const std::vector<rr::EntryRef> snap = rr::snapshot();
                  std::vector<std::pair<py::object, py::object>> items;
                  {
                      PyObject *k = nullptr, *v = nullptr;
                      Py_ssize_t pos = 0;
                      if (PyDict_Check(lit.ptr())) {
                          while (PyDict_Next(lit.ptr(), &pos, &k, &v))
                              items.emplace_back(
                                  py::reinterpret_borrow<py::object>(k),
                                  py::reinterpret_borrow<py::object>(v));
                      } else {
                          for (const py::handle kv : lit.attr("items")()) {
                              const py::tuple t(
                                  py::reinterpret_borrow<py::object>(kv));
                              items.emplace_back(t[0], t[1]);
                          }
                      }
                  }
                  struct Pending {
                      std::size_t slot;  // into `levels`
                      rr::Entry* e;
                      py::object iid, phase;
                  };
                  std::vector<Pending> pending;  // lit's order
                  py::list levels;
                  py::list python;
                  const bool any_preview = feed_truthy(preview.ptr());
                  std::vector<rr::Entry*> hit;
                  for (const auto& [iid, phase] : items) {
                      rr::find_by_value(iid.ptr(), hit);
                      rr::Entry* e = hit.empty() ? nullptr : hit.front();
                      if (e == nullptr || (e->hide & hm::kDarkens) != 0) {
                          levels.append(py::make_tuple(iid, 0.0));
                          continue;
                      }
                      if (!resend.is_none() &&
                          !(any_preview && feed_contains(preview, iid)))
                          resend(e->key, iid, phase);
                      pending.push_back(
                          {py::len(levels), e, iid, phase});
                      levels.append(py::make_tuple(iid, py::none()));
                  }
                  if (pending.empty()) return py::make_tuple(levels, python);
                  if (!native) {
                      for (const Pending& p : pending) {
                          rr::note_path(*p.e, rr::kRunning, false);
                          python.append(py::make_tuple(p.slot, p.e->key,
                                                       p.iid, p.phase));
                      }
                      return py::make_tuple(levels, python);
                  }
                  // The pending entries in roster order (the kernel's).
                  std::unordered_map<const rr::Entry*, std::size_t> at;
                  for (std::size_t i = 0; i < pending.size(); ++i)
                      at.emplace(pending[i].e, i);
                  std::vector<std::size_t> order;
                  for (const rr::EntryRef& e : snap) {
                      const auto it = at.find(e.get());
                      if (it != at.end()) order.push_back(it->second);
                  }
                  std::vector<std::size_t> rowed;  // into `order`
                  std::vector<char> refused(order.size(), 0);
                  std::vector<cb::RunningRow> in;
                  for (std::size_t j = 0; j < order.size(); ++j) {
                      const Pending& p = pending[order[j]];
                      const rr::Entry& e = *p.e;
                      if ((e.hide & hm::kSpv) != 0 ||
                          (any_preview && feed_contains(preview, e.value))) {
                          python.append(py::make_tuple(p.slot, e.key, e.value,
                                                       p.phase));
                          continue;
                      }
                      const std::int64_t h = rr::live_handle(e);
                      if (h < 0) {
                          rr::refuse(e, rr::kRunning, rr::kNoRow);
                          refused[j] = 1;
                          continue;
                      }
                      in.push_back({h, static_cast<std::int64_t>(rowed.size()),
                                    p.phase.cast<double>()});
                      rowed.push_back(j);
                  }
                  std::unordered_map<std::int64_t, double> fracs;
                  py::dict fracs_py;
                  for (std::size_t k = 0; k < rowed.size(); ++k) {
                      const rr::Entry& e = *pending[order[rowed[k]]].e;
                      if (!e.cloak_engaged) continue;
                      fracs[static_cast<std::int64_t>(k)] = e.cloak_frac;
                      fracs_py[py::int_(k)] = py::float_(e.cloak_frac);
                  }
                  std::vector<std::pair<std::int64_t, double>> lv;
                  std::vector<std::int64_t> fallback;
                  lv.reserve(in.size());
                  cb::render_feed_running_levels(cb::mirror(), cb::dark_state(),
                                                 in, fracs, now.cast<double>(),
                                                 lv, fallback);
                  if (!record.is_none()) {
                      py::list rows;
                      for (std::size_t k = 0; k < in.size(); ++k)
                          rows.append(py::make_tuple(
                              in[k].ship, in[k].key,
                              pending[order[rowed[k]]].phase));
                      feed_record(record, "render_feed_running_levels", rows,
                                  py::make_tuple(fracs_py, now),
                                  py::make_tuple(lv, fallback));
                  }
                  std::vector<char> answered(order.size(), 0);
                  for (const auto& [k, level] : lv) {
                      const std::size_t j = rowed[k];
                      const Pending& p = pending[order[j]];
                      answered[j] = 1;
                      levels[p.slot] = py::make_tuple(p.iid, level);
                  }
                  for (const std::int64_t k : fallback) {
                      const Pending& p = pending[order[rowed[k]]];
                      python.append(py::make_tuple(p.slot, p.e->key,
                                                   p.e->value, p.phase));
                  }
                  for (std::size_t j = 0; j < order.size(); ++j) {
                      const Pending& p = pending[order[j]];
                      if (refused[j])
                          levels[p.slot] = py::make_tuple(p.iid, 0.0);
                      else
                          rr::note_path(*p.e, rr::kRunning, answered[j] != 0);
                  }
                  return py::make_tuple(levels, python);
              },
              py::arg("lit"), py::arg("preview"), py::arg("native"),
              py::arg("now"), py::arg("resend"),
              py::arg("record") = py::none());
        // Item A (render_feed.h render_feed_ships): every entry; the frame's
        // force-python set (render_roster_force_python) and, with `forced`
        // (the dev forced glow preview), every entry run Python; `view_ok`
        // false (a viewed set with no Set row) sends the rowed ones to
        // Python too. Each applied op goes to the renderer here, through the
        // same bodies as set_emissive_scale / set_instance_sim_source /
        // interp_snap / interp_track / interp_set_live, and to `log` (a list,
        // or None: the ops' record). `reset(ship, iid)` is called for each
        // entry whose path changed, before its new path runs. Returns
        // (covered, python): the [iid] the mirror served, and [(ship, iid)]
        // the caller runs the Python body for.
        m.def("render_feed_ships",
              [](const py::object& player_iid, bool player_interpolated,
                 const py::object& hd_boost, const py::object& model_scale,
                 bool forced, bool view_ok, std::int64_t view,
                 const py::object& reset, const py::object& log,
                 const py::object& record) {
                  const std::vector<rr::EntryRef> snap = rr::snapshot();
                  std::vector<rr::EntryRef> python, rowed;
                  std::vector<std::int64_t> handles;
                  if (forced) {
                      python = snap;
                  } else {
                      for (const rr::EntryRef& e : snap) {
                          if (rr::forced(*e)) {
                              python.push_back(e);
                              continue;
                          }
                          const std::int64_t h = rr::live_handle(*e);
                          if (h < 0) {
                              rr::refuse(*e, rr::kShips, rr::kNoRow);
                              continue;
                          }
                          rowed.push_back(e);
                          handles.push_back(h);
                      }
                      if (!rowed.empty() && !view_ok) {
                          python.insert(python.end(), rowed.begin(),
                                        rowed.end());
                          rowed.clear();
                          handles.clear();
                      }
                  }
                  py::list covered;
                  if (!rowed.empty()) {
                      // Python -> native: the reset runs before the kernel
                      // pushes, once and counted. A row the kernel then
                      // rejects stays AWAITING, so a row it rejects every
                      // frame is not reset every frame.
                      for (const rr::EntryRef& e : rowed) {
                          if (e->path[rr::kShips] == rr::kPython) {
                              reset(e->key, e->value);
                              rr::mark_awaiting(*e, rr::kShips);
                          }
                      }
                      dauntless::host::frames_rows::sync_manager();
                      std::vector<cb::ShipRow> in;
                      std::vector<std::size_t> pos;  // in[k] is rowed[pos[k]]
                      std::vector<std::size_t> fallback;
                      in.reserve(rowed.size());
                      pos.reserve(rowed.size());
                      for (std::size_t i = 0; i < rowed.size(); ++i) {
                          const py::handle iid = rowed[i]->value;
                          if (!py::isinstance<scenegraph::InstanceId>(iid)) {
                              fallback.push_back(i);
                              continue;
                          }
                          const auto id = iid.cast<scenegraph::InstanceId>();
                          in.push_back({handles[i],
                                        cb::InstanceId{id.index, id.generation}});
                          pos.push_back(i);
                      }
                      cb::ShipFeedInputs args;
                      if (py::isinstance<scenegraph::InstanceId>(player_iid)) {
                          const auto p = player_iid.cast<scenegraph::InstanceId>();
                          args.player = cb::InstanceId{p.index, p.generation};
                      }
                      args.player_interpolated = player_interpolated;
                      args.hd_boost = hd_boost.cast<double>();
                      args.model_scale = model_scale.cast<double>();
                      args.view = view;
                      std::vector<cb::ShipOp> ops;
                      std::vector<std::size_t> fb;
                      ops.reserve(in.size());
                      cb::render_feed_ships(cb::mirror(), cb::dark_state(), in,
                                            args, cb::ship_feed_cache(), ops, fb);
                      for (std::size_t k : fb) fallback.push_back(pos[k]);
                      std::vector<scenegraph::InstanceId> ids;
                      std::vector<py::handle> objs;
                      ids.reserve(in.size());
                      objs.reserve(in.size());
                      for (std::size_t k = 0; k < in.size(); ++k) {
                          ids.push_back({in[k].iid.index, in[k].iid.generation});
                          objs.push_back(rowed[pos[k]]->value);
                      }
                      apply_ship_ops(ops, ids, objs, log);
                      std::sort(fallback.begin(), fallback.end());
                      if (!record.is_none()) {
                          py::list rows;
                          for (std::size_t i = 0; i < rowed.size(); ++i)
                              rows.append(py::make_tuple(handles[i],
                                                         rowed[i]->value));
                          feed_record(record, "render_feed_ships", rows,
                                      py::make_tuple(player_iid,
                                                     player_interpolated,
                                                     hd_boost, model_scale,
                                                     view),
                                      py::cast(fallback));
                      }
                      std::vector<char> back(rowed.size(), 0);
                      for (const std::size_t k : fallback) back[k] = 1;
                      for (std::size_t k = 0; k < rowed.size(); ++k) {
                          if (back[k]) {
                              python.push_back(rowed[k]);
                          } else {
                              covered.append(rowed[k]->value);
                              rr::note_path(*rowed[k], rr::kShips, true);
                          }
                      }
                  }
                  // Native -> Python (a fallback included): reset before the
                  // Python body.
                  py::list out;
                  for (const rr::EntryRef& e : python) {
                      if (rr::note_path(*e, rr::kShips, false))
                          reset(e->key, e->value);
                      out.append(py::make_tuple(e->key, e->value));
                  }
                  return py::make_tuple(covered, out);
              },
              py::arg("player_iid"), py::arg("player_interpolated"),
              py::arg("hd_boost"), py::arg("model_scale"), py::arg("forced"),
              py::arg("view_ok"), py::arg("view"), py::arg("reset"),
              py::arg("log") = py::none(), py::arg("record") = py::none());
        // The frame's pre-sync player mode, while the player's item runs
        // natively (render_feed.h render_feed_interp_mode): the same cache
        // the sync reads. A non-InstanceId is a no-op.
        m.def("render_feed_interp_mode",
              [](std::int64_t handle, const py::object& iid, bool live,
                 const py::object& log) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  std::vector<cb::ShipOp> ops;
                  cb::render_feed_interp_mode(
                      cb::ship_feed_cache(), handle,
                      cb::InstanceId{id.index, id.generation}, live, ops);
                  apply_ship_ops(ops, {id}, {iid}, log);
              },
              py::arg("handle"), py::arg("iid"), py::arg("live"),
              py::arg("log") = py::none());
        // Forget the ship cache's "last pushed" for one render instance
        // (instance removal, a path change); a non-InstanceId is a no-op.
        m.def("render_feed_forget",
              [](const py::object& iid) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  cb::ship_feed_cache().forget(
                      cb::InstanceId{id.index, id.generation});
              },
              py::arg("iid"));
        // The same for the glow controller's state (item B): instance
        // removal only (item A's path change must not reset it).
        m.def("render_feed_glow_forget",
              [](const py::object& iid) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  cb::glow_cache().forget(
                      cb::InstanceId{id.index, id.generation});
              },
              py::arg("iid"));
        m.def("render_feed_ships_cached",
              [] { return cb::ship_feed_cache().size(); },
              "How many render instances the ship cache holds (tests).");
        // Item B (render_feed.h GlowCache): the ship (Object handle) of one
        // instance and its glow regions as ShipGlowController registered them, [(region index, Subsystem
        // handle, boost, warp)], replacing any state it had with a fresh
        // one; `warp_unknown` after a path change (each warp region sends
        // its gain once). A non-InstanceId is a TypeError.
        m.def("render_feed_glow_register",
              [](std::int64_t handle, scenegraph::InstanceId id,
                 const std::vector<std::tuple<int, std::int64_t, bool, bool>>&
                     regions,
                 bool warp_unknown) {
                  std::vector<cb::GlowRegionSpec> specs;
                  specs.reserve(regions.size());
                  for (const auto& r : regions)
                      specs.push_back({std::get<0>(r), std::get<1>(r),
                                       std::get<2>(r), std::get<3>(r)});
                  cb::glow_cache().register_ship(
                      cb::InstanceId{id.index, id.generation}, handle, specs,
                      warp_unknown);
              },
              py::arg("handle"), py::arg("iid"), py::arg("regions"),
              py::arg("warp_unknown"));
        // Item B (render_feed.h render_feed_glow_update) over the roster:
        // the entries with a controller in `controllers` ({iid:
        // ShipGlowController}). Python: every one with `forced` (the dev
        // forced glow preview), the frame's force-python set, an instance
        // that is not an InstanceId, and a controller whose regions the
        // mirror cannot step (`_native_reg` False). Refused (no_row): a
        // row-less entry (its `_native_reg` back to None). A controller is
        // registered (render_feed.h GlowCache) on first sight, a new
        // controller, or Python -> native (a fresh state, counted once);
        // its regions are checked again (`check(ctrl, cgen)`, native_
        // render_feed._glow_check: 0 ok, 1 Python, 2 a region with no row:
        // refused dropped_ref) then and whenever the children generation
        // (subsystems_native.cc, children_gen()) moved (`cgen`). `player_throttle` / `player_warp`
        // as before (spec §6 call 5). Each op goes to the renderer here and
        // to `log`. Returns [(ship, iid, ctrl)]: the controllers whose
        // ShipGlowController.update the caller must run (after a
        // native -> Python change, `_reset_state()` was called here).
        m.def("render_feed_glow_update",
              [](const py::object& controllers, const py::object& player,
                 const py::object& now, const py::object& player_throttle,
                 const py::object& player_warp, bool forced,
                 const py::object& cgen, const py::object& check,
                 const py::object& log, const py::object& record) {
                  struct Todo {
                      rr::EntryRef e;
                      py::object ctrl;
                  };
                  struct Rowed {
                      Todo t;
                      std::int64_t h;
                      bool reg;
                  };
                  std::vector<Todo> todo;
                  for (const rr::EntryRef& e : rr::snapshot()) {
                      py::object c = feed_get(controllers, e->value);
                      if (c) todo.push_back({e, std::move(c)});
                  }
                  py::list out;
                  if (todo.empty()) return out;
                  std::vector<Todo> python;
                  std::vector<Rowed> rowed;
                  if (forced) {
                      python = todo;
                  } else {
                      for (const Todo& t : todo) {
                          // The binding steps real render instances only (a
                          // test's int iid takes the Python path).
                          if (rr::forced(*t.e) ||
                              !py::isinstance<scenegraph::InstanceId>(t.e->value)) {
                              python.push_back(t);
                              continue;
                          }
                          const std::int64_t h = rr::live_handle(*t.e);
                          if (h < 0) {
                              rr::refuse(*t.e, rr::kGlow, rr::kNoRow);
                              // Registers afresh with a row again.
                              py::setattr(t.ctrl, "_native_reg", py::none());
                              continue;
                          }
                          const py::object reg = t.ctrl.attr("_native_reg");
                          if (reg.ptr() == Py_False) {
                              python.push_back(t);
                              continue;
                          }
                          const bool registering =
                              reg.is_none() || t.e->path[rr::kGlow] == rr::kPython;
                          bool recheck = registering;
                          if (!recheck) {
                              const py::object have = t.ctrl.attr("_native_cgen");
                              const int ne = PyObject_RichCompareBool(
                                  have.ptr(), cgen.ptr(), Py_NE);
                              if (ne < 0) throw py::error_already_set();
                              recheck = ne == 1;
                          }
                          if (recheck) {
                              const int v = check(t.ctrl, cgen).cast<int>();
                              if (v == 2) {
                                  rr::refuse(*t.e, rr::kGlow, rr::kDroppedRef);
                                  continue;
                              }
                              if (v == 1) {
                                  python.push_back(t);
                                  continue;
                              }
                          }
                          rowed.push_back({t, h, registering});
                      }
                  }
                  if (!rowed.empty()) {
                      std::vector<cb::GlowRow> in;
                      in.reserve(rowed.size());
                      cb::GlowInputs args;
                      args.now = now.cast<double>();
                      args.player_throttle =
                          player_throttle.cast<std::optional<double>>();
                      args.player_warp = player_warp.cast<
                          std::optional<std::pair<double, double>>>();
                      std::int64_t player_row = -1;
                      for (std::size_t k = 0; k < rowed.size(); ++k) {
                          Rowed& r = rowed[k];
                          rr::Entry& e = *r.t.e;
                          const auto id = e.value.cast<scenegraph::InstanceId>();
                          if (r.reg) {
                              // First sight, a new controller or Python ->
                              // native: a fresh native state (the renderer
                              // may hold a warp gain the Python path pushed:
                              // warp_unknown).
                              const bool from_python =
                                  e.path[rr::kGlow] == rr::kPython;
                              std::vector<cb::GlowRegionSpec> specs;
                              for (const py::handle& g :
                                   r.t.ctrl.attr("_native_regs")) {
                                  const auto t4 = g.cast<std::tuple<
                                      int, std::int64_t, bool, bool>>();
                                  specs.push_back({std::get<0>(t4),
                                                   std::get<1>(t4),
                                                   std::get<2>(t4),
                                                   std::get<3>(t4)});
                              }
                              cb::glow_cache().register_ship(
                                  cb::InstanceId{id.index, id.generation}, r.h,
                                  specs, from_python);
                              py::setattr(r.t.ctrl, "_native_reg", py::bool_(true));
                              // This was the transition's reset, counted
                              // once; a row the kernel then rejects stays
                              // AWAITING, so it is not registered every frame.
                              if (from_python) rr::mark_awaiting(e, rr::kGlow);
                          }
                          if (e.key.ptr() == player.ptr())
                              player_row = static_cast<std::int64_t>(k);
                          in.push_back({r.h, cb::InstanceId{id.index, id.generation}});
                      }
                      args.player_row = player_row;
                      std::vector<cb::GlowOp> ops;
                      std::vector<std::size_t> fb, rf;
                      cb::render_feed_glow_update(cb::mirror(), in, args,
                                                  cb::glow_cache(), ops, fb, &rf);
                      std::vector<scenegraph::InstanceId> ids;
                      std::vector<py::handle> objs;
                      ids.reserve(in.size());
                      objs.reserve(in.size());
                      for (std::size_t k = 0; k < in.size(); ++k) {
                          ids.push_back({in[k].iid.index, in[k].iid.generation});
                          objs.push_back(rowed[k].t.e->value);
                      }
                      apply_glow_ops(ops, ids, objs, log);
                      std::sort(fb.begin(), fb.end());
                      std::sort(rf.begin(), rf.end());
                      if (!record.is_none()) {
                          py::list rows;
                          for (std::size_t k = 0; k < rowed.size(); ++k)
                              rows.append(py::make_tuple(rowed[k].h,
                                                         rowed[k].t.e->value));
                          feed_record(record, "render_feed_glow_update", rows,
                                      py::make_tuple(now, player_row,
                                                     player_throttle,
                                                     player_warp),
                                      py::make_tuple(fb, rf));
                      }
                      std::vector<char> state(rowed.size(), 0);
                      for (const std::size_t k : rf) state[k] = 2;
                      for (const std::size_t k : fb) state[k] = 1;  // first
                      for (std::size_t k = 0; k < rowed.size(); ++k) {
                          if (state[k] == 1)
                              python.push_back(rowed[k].t);
                          else if (state[k] == 2)
                              rr::refuse(*rowed[k].t.e, rr::kGlow,
                                         rr::kDroppedRef);
                          else
                              rr::note_path(*rowed[k].t.e, rr::kGlow, true);
                      }
                  }
                  for (const Todo& t : python) {
                      // Native -> Python: a fresh state.
                      if (rr::note_path(*t.e, rr::kGlow, false))
                          t.ctrl.attr("_reset_state")();
                      out.append(py::make_tuple(t.e->key, t.e->value, t.ctrl));
                  }
                  return out;
              },
              py::arg("controllers"), py::arg("player"), py::arg("now"),
              py::arg("player_throttle"), py::arg("player_warp"),
              py::arg("forced"), py::arg("cgen"), py::arg("check"),
              py::arg("log") = py::none(), py::arg("record") = py::none());
        m.def("render_feed_glow_cached",
              [] { return cb::glow_cache().size(); },
              "How many render instances the glow cache holds (tests).");
        // The glow tunables render_feed.cc holds, by subsystem_glow's names
        // (the twin test compares them with the Python module's).
        m.def("render_feed_glow_constants", [] {
            const cb::GlowTwins t = cb::glow_twins();
            py::dict d;
            d["DAMAGE_FLICKER_SECS_PER_PERCENT"] =
                t.damage_flicker_secs_per_percent;
            d["IMPULSE_EASE_TAU"] = t.impulse_ease_tau;
            d["IMPULSE_SETTLE_EPS"] = t.impulse_settle_eps;
            d["WARP_GAIN_MAX"] = t.warp_gain_max;
            d["WARP_BURST_GAIN"] = t.warp_burst_gain;
            d["WARP_PULSE_FREQ_HZ"] = t.warp_pulse_freq_hz;
            d["WARP_PULSE_AMP"] = t.warp_pulse_amp;
            d["AI_GLOW_POLL_S"] = t.ai_glow_poll_s;
            d["IMPULSE_AFT_AXIS"] = py::make_tuple(
                t.impulse_aft_axis[0], t.impulse_aft_axis[1],
                t.impulse_aft_axis[2]);
            d["WARP_WHOLE_AXIS"] = py::make_tuple(
                t.warp_whole_axis[0], t.warp_whole_axis[1],
                t.warp_whole_axis[2]);
            d["GAIN_IDLE"] = t.gain_idle;
            d["GAIN_MAX"] = t.gain_max;
            d["PULSE_FREQ_HZ"] = t.pulse_freq_hz;
            d["PULSE_AMP"] = t.pulse_amp;
            return d;
        });
        // Item E (render_feed.h EmitterStore): one instance's emitter lights
        // as host_loop._build_ship_emitter_cache made them, replacing any it
        // had: the ship (Object handle), whether its part slots were
        // resolved against posed part names (`rigged`) and at which part
        // generation, and per emitter (Subsystem handle, is_impulse,
        // is_warp, phase, base intensity, part slot, kind 0 point / 1
        // strip / 2 cone, position, position_b, color, direction, up,
        // radius, intensity, spot_tan_x, spot_tan_y), the struct's values.
        m.def("render_feed_emitters_set",
              [](std::int64_t handle, scenegraph::InstanceId id, bool rigged,
                 std::uint64_t part_gen, const py::list& emitters) {
                  using V = std::tuple<double, double, double>;
                  auto vec = [](const py::handle& h) {
                      const V v = h.cast<V>();
                      return cb::Vec3{std::get<0>(v), std::get<1>(v),
                                      std::get<2>(v)};
                  };
                  cb::EmitterShip reg;
                  reg.ship = handle;
                  reg.rigged = rigged;
                  reg.part_gen = part_gen;
                  reg.emitters.reserve(emitters.size());
                  for (const py::handle& h : emitters) {
                      const py::tuple t = h.cast<py::tuple>();
                      if (t.size() != 16)
                          throw py::value_error(
                              "render_feed_emitters_set: an emitter is a "
                              "16-tuple");
                      cb::EmitterSpec e;
                      e.sub = t[0].cast<std::int64_t>();
                      e.is_impulse = t[1].cast<bool>();
                      e.is_warp = t[2].cast<bool>();
                      e.phase = t[3].cast<double>();
                      e.base = t[4].cast<double>();
                      e.slot = t[5].cast<std::int32_t>();
                      const int kind = t[6].cast<int>();
                      if (kind < 0 || kind > 2)
                          throw py::value_error(
                              "render_feed_emitters_set: kind is 0, 1 or 2");
                      e.kind = static_cast<cb::EmitterSpec::Kind>(kind);
                      e.position = vec(t[7]);
                      e.position_b = vec(t[8]);
                      e.color = vec(t[9]);
                      e.direction = vec(t[10]);
                      e.up = vec(t[11]);
                      e.radius = t[12].cast<double>();
                      e.intensity = t[13].cast<double>();
                      e.spot_tan_x = t[14].cast<double>();
                      e.spot_tan_y = t[15].cast<double>();
                      reg.emitters.push_back(e);
                  }
                  cb::emitter_store().set(
                      cb::InstanceId{id.index, id.generation}, std::move(reg));
              },
              py::arg("handle"), py::arg("iid"), py::arg("rigged"),
              py::arg("part_gen"), py::arg("emitters"));
        m.def("render_feed_emitters_forget",
              [](const py::object& iid) {
                  if (!py::isinstance<scenegraph::InstanceId>(iid)) return;
                  const auto id = iid.cast<scenegraph::InstanceId>();
                  cb::emitter_store().forget(
                      cb::InstanceId{id.index, id.generation});
              },
              py::arg("iid"));
        m.def("render_feed_emitters_clear",
              [] { cb::emitter_store().clear(); });
        m.def("render_feed_emitters_cached",
              [] { return cb::emitter_store().size(); },
              "How many render instances the emitter store holds (tests).");
        // Item E (render_feed.h render_feed_emitter_lights) over the roster:
        // the entries whose `ship_emitters.get(iid)` is non-empty, in roster
        // order. With `native_ok` (no forced glow preview, the viewed set
        // has a Set row) each is split as native_render_feed._emit_split
        // did: an instance that is not an InstanceId, or a list that could
        // not register (its `_emit_reg` record not ok), runs Python; a
        // row-less entry is refused (no_row); its registration (`emit_reg`
        // {iid: _EmitReg}) is redone (`refresh(ship, iid, handle,
        // entries)`, None: a subsystem with no row, refused dropped_ref)
        // when the list, the row or the part generation (part_slots.h THE
        // GENERATION, read once as the call begins: the old argument's
        // evaluation) moved; a rig whose pose table (part_slots.h THE SLOT
        // NAMES, read at each row: T20 slice 20-I3a, no longer the
        // `part_gen` / `slot_names` arguments) is not in its
        // registration's order yet runs Python, quietly; `detached(ship,
        // rec)` (native_render_feed._detached_unseen) is asked only for a
        // ship with a part detached. The severed structure-part mask is read
        // per row from the instance. `python_body({ship: iid})` builds the
        // Python path's lights (host_loop._build_emitter_light_render_data);
        // with no row served natively it is called ONCE for every entry not
        // refused. Returns the frame's light dicts, every ship's, in roster
        // order -- exactly the Python body's.
        m.def("render_feed_emitter_lights",
              [](const py::object& ship_emitters, const py::object& player,
                 bool native_ok, std::int64_t view, const py::object& now,
                 const py::object& eye, const py::object& fade_start,
                 const py::object& cull, const py::object& emit_reg,
                 const py::object& refresh, const py::object& detached,
                 const py::object& python_body, const py::object& warp_of,
                 const py::object& record) {
                  const py::object part_gen = py::int_(dauntless::host::part_slots::gen());
                  std::vector<rr::EntryRef> pairs;
                  for (const rr::EntryRef& e : rr::snapshot()) {
                      const py::object got = feed_get(ship_emitters, e->value);
                      if (got && feed_truthy(got.ptr())) pairs.push_back(e);
                  }
                  py::list out;
                  if (pairs.empty()) return out;
                  struct Rowed {
                      std::size_t k;  // into `pairs`
                      std::int64_t h;
                      bool detached;
                  };
                  std::vector<Rowed> rowed;
                  std::vector<char> refused(pairs.size(), 0);
                  std::vector<char> transient(pairs.size(), 0);
                  if (native_ok) {
                      for (std::size_t k = 0; k < pairs.size(); ++k) {
                          const rr::Entry& e = *pairs[k];
                          if (!py::isinstance<scenegraph::InstanceId>(e.value))
                              continue;
                          const std::int64_t h = rr::live_handle(e);
                          if (h < 0) {
                              rr::refuse(e, rr::kEmitters, rr::kNoRow);
                              refused[k] = 1;
                              continue;
                          }
                          PyObject* raw =
                              PyObject_GetItem(ship_emitters.ptr(), e.value.ptr());
                          if (raw == nullptr) throw py::error_already_set();
                          const py::object entries =
                              py::reinterpret_steal<py::object>(raw);
                          py::object rec = feed_get(emit_reg, e.value);
                          bool stale = !rec;
                          if (!stale) {
                              stale = rec.attr("entries").ptr() != entries.ptr() ||
                                      rec.attr("h").cast<std::int64_t>() != h;
                              if (!stale) {
                                  const int ne = PyObject_RichCompareBool(
                                      rec.attr("gen").ptr(), part_gen.ptr(),
                                      Py_NE);
                                  if (ne < 0) throw py::error_already_set();
                                  stale = ne == 1;
                              }
                          }
                          if (stale) {
                              rec = refresh(e.key, e.value, h, entries);
                              if (rec.is_none()) {
                                  rr::refuse(e, rr::kEmitters, rr::kDroppedRef);
                                  refused[k] = 1;
                                  continue;
                              }
                          }
                          if (!feed_truthy(rec.attr("ok").ptr())) continue;
                          // A rig's slots index posed_part_names; the
                          // mirror's pose table is in the order
                          // THE SLOT NAMES record (part_slots.h): the Python
                          // path, routine and quiet, until they agree.
                          if (feed_truthy(rec.attr("rigged").ptr())) {
                              PyObject* held = dauntless::host::part_slots::slot_names_of(h);
                              const py::object names =
                                  held != nullptr && held != Py_None
                                      ? py::reinterpret_steal<py::object>(held)
                                      : (Py_XDECREF(held), py::object());
                              bool differ = !names;
                              if (!differ) {
                                  const int ne = PyObject_RichCompareBool(
                                      names.ptr(), rec.attr("names").ptr(),
                                      Py_NE);
                                  if (ne < 0) throw py::error_already_set();
                                  differ = ne == 1;
                              }
                              if (differ) {
                                  transient[k] = 1;
                                  continue;
                              }
                          }
                          // _detached_unseen costs a dict read for a ship
                          // with no part shot off.
                          bool det = false;
                          if (PyObject* d = k2_dict_of(e.key.ptr())) {
                              PyObject* parts =
                                  PyDict_GetItemString(d, "_parts_detached");
                              if (parts != nullptr && feed_truthy(parts))
                                  det = feed_truthy(
                                      detached(e.key, rec).ptr());
                          }
                          rowed.push_back({k, h, det});
                      }
                  }
                  if (rowed.empty()) {
                      py::dict served;
                      for (std::size_t k = 0; k < pairs.size(); ++k) {
                          if (refused[k]) continue;
                          rr::note_path(*pairs[k], rr::kEmitters, false,
                                        transient[k] != 0);
                          served[pairs[k]->key] = pairs[k]->value;
                      }
                      if (served.empty()) return out;
                      return py::list(python_body(served));
                  }
                  dauntless::host::frames_rows::sync_manager();
                  std::int64_t player_row = -1;
                  std::vector<cb::EmitterRow> in;
                  in.reserve(rowed.size());
                  py::list rows_rec;
                  for (std::size_t n = 0; n < rowed.size(); ++n) {
                      const rr::Entry& e = *pairs[rowed[n].k];
                      if (e.key.ptr() == player.ptr())
                          player_row = static_cast<std::int64_t>(n);
                      const auto id = e.value.cast<scenegraph::InstanceId>();
                      const auto* inst = g_world.get(id);
                      in.push_back({rowed[n].h,
                                    cb::InstanceId{id.index, id.generation},
                                    rowed[n].detached,
                                    inst == nullptr ? 0u : inst->severed_parts});
                      if (!record.is_none())
                          rows_rec.append(py::make_tuple(rowed[n].h, e.value,
                                                         rowed[n].detached));
                  }
                  // The player's warp envelope (spec §6 call 5): read as the
                  // Python body reads it; falsy is "not warping" there too.
                  py::object warp = py::none();
                  if (player_row != -1) {
                      const py::object w = warp_of(player);
                      if (feed_truthy(w.ptr()))
                          warp = py::make_tuple(py::float_(w[py::int_(0)]),
                                                py::float_(w[py::int_(1)]));
                  }
                  cb::EmitterInputs args;
                  args.now = now.cast<double>();
                  args.player_row = player_row;
                  args.player_warp =
                      warp.cast<std::optional<std::pair<double, double>>>();
                  args.view = view;
                  if (!eye.is_none()) {
                      const auto t = eye.cast<std::tuple<double, double, double>>();
                      args.eye = cb::Vec3{std::get<0>(t), std::get<1>(t),
                                          std::get<2>(t)};
                  }
                  args.fade_start = fade_start.cast<double>();
                  args.cull = cull.cast<double>();
                  std::vector<cb::EmitterLight> lights;
                  std::vector<std::pair<std::size_t, cb::EmitterFallback>> fb;
                  std::vector<std::pair<std::size_t, std::string>> why_text;
                  cb::render_feed_emitter_lights(cb::mirror(), cb::dark_state(),
                                                 cb::emitter_store(), in, args,
                                                 lights, fb, &why_text);
                  py::list per_row(in.size());
                  for (std::size_t i = 0; i < in.size(); ++i)
                      per_row[i] = py::list();
                  py::list unregistered;
                  for (const auto& [row, why] : fb) {
                      per_row[row] = py::none();
                      if (why == cb::EmitterFallback::Unregistered)
                          unregistered.append(row);
                  }
                  auto tup = [](const cb::Vec3& v) {
                      return py::make_tuple(v[0], v[1], v[2]);
                  };
                  for (const cb::EmitterLight& l : lights) {
                      // emitter_spec_to_struct's keys, in its order, then
                      // the producer's intensity and instance_id.
                      py::dict d;
                      d["position"] = tup(l.position);
                      d["color"] = tup(l.color);
                      d["radius"] = l.radius;
                      d["intensity"] = l.intensity;
                      if (l.kind == cb::EmitterSpec::Strip)
                          d["position_b"] = tup(l.position_b);
                      if (l.kind == cb::EmitterSpec::Cone) {
                          d["direction"] = tup(l.direction);
                          d["up"] = tup(l.up);
                          d["spot_tan_x"] = l.spot_tan_x;
                          d["spot_tan_y"] = l.spot_tan_y;
                      }
                      d["instance_id"] = pairs[rowed[l.row].k]->value;
                      per_row[l.row].cast<py::list>().append(std::move(d));
                  }
                  // The non-routine fallbacks' reasons, {row: text}.
                  py::dict reasons;
                  for (const auto& [row, text] : why_text)
                      reasons[py::int_(row)] = text;
                  if (!record.is_none())
                      feed_record(record, "render_feed_emitter_lights", rows_rec,
                                  py::make_tuple(now, player_row, warp, view,
                                                 eye, fade_start, cull),
                                  py::make_tuple(per_row, unregistered,
                                                 reasons));
                  for (const py::handle& n : unregistered) {
                      // The native store dropped it (a row unregistered, a
                      // clear): it registers again next frame.
                      const py::object iid =
                          pairs[rowed[n.cast<std::size_t>()].k]->value;
                      if (PyDict_Check(emit_reg.ptr())) {
                          if (PyDict_DelItem(emit_reg.ptr(), iid.ptr()) < 0)
                              PyErr_Clear();
                      } else {
                          emit_reg.attr("pop")(iid, py::none());
                      }
                  }
                  std::vector<std::int64_t> row_of(pairs.size(), -1);
                  for (std::size_t n = 0; n < rowed.size(); ++n)
                      row_of[rowed[n].k] = static_cast<std::int64_t>(n);
                  for (std::size_t k = 0; k < pairs.size(); ++k) {
                      if (refused[k]) continue;  // nothing drawn for it
                      rr::Entry& e = *pairs[k];
                      const std::int64_t n = row_of[k];
                      if (n != -1 && !per_row[n].is_none()) {
                          rr::note_path(e, rr::kEmitters, true);
                          for (const py::handle& d : per_row[n]) out.append(d);
                          continue;
                      }
                      // Our design. Quiet: a rig whose table is not in its
                      // order yet, an unregistered row (re-registers next
                      // frame) and the kernel's routine transients
                      // (severed or detached part, stale slots). Any other
                      // reason is loud, with its text.
                      std::string why;
                      bool has_why = false;
                      if (n != -1) {
                          const py::object w = feed_get(reasons, py::int_(n));
                          if (w) {
                              why = w.cast<std::string>();
                              has_why = true;
                          }
                      }
                      rr::note_path(e, rr::kEmitters, false,
                                    transient[k] != 0 || (n != -1 && !has_why),
                                    why);
                      py::dict one;
                      one[e.key] = e.value;
                      for (const py::handle& d : python_body(one)) out.append(d);
                  }
                  return out;
              },
              py::arg("ship_emitters"), py::arg("player"), py::arg("native_ok"),
              py::arg("view"), py::arg("now"), py::arg("eye"),
              py::arg("fade_start"), py::arg("cull"),
              py::arg("emit_reg"), py::arg("refresh"),
              py::arg("detached"), py::arg("python_body"), py::arg("warp_of"),
              py::arg("record") = py::none());
        // The per-category light budget (torpedo_feed.h budget_lights) +
        // set_dynamic_lights, with the explosion and torpedo groups the
        // lights the combat_torpedo_feed just before this call built (the
        // explosion-light table's, Stage 9+10 D2). `emitters` is the
        // emitter feed's list of set_dynamic_lights dicts; caps (_LIGHT_CAP,
        // _LIGHT_BUDGET_EXPLOSIONS, _LIGHT_BUDGET_TORPEDOES,
        // _LIGHT_BUDGET_EMITTERS). Only the dicts the blend keeps are parsed,
        // in blend order (as set_dynamic_lights parses the blended list),
        // clamped to kMaxDynamicLightsPerFrame; g_dynamic_lights is assigned
        // only once all are. ValueError when no feed is pending.
        m.def("set_dynamic_lights_budgeted", &dauntless::host::kbind::set_dynamic_lights_budgeted,
              py::arg("emitters"), py::arg("caps"),
              "Blend the emitter light dicts with the pending native "
              "explosion and torpedo lights under the per-category budget, "
              "into the dynamic-light feed; returns its length.");
        // The driver's per-ship check (k2_scan_rows), answered from the
        // mirror. Its name is native_combat._REQUIRED_BINDINGS' stale-build
        // marker for the mirror scan (phase 6 follow-up 3b).
        m.def("combat_k2_scan_rows",
              [](py::handle ships, py::handle obj_kind,
                 py::handle kind_shift) {
                  PyObject* r = k2_scan_rows(ships.ptr(), obj_kind.ptr(),
                                             kind_shift.ptr());
                  if (r == nullptr) throw py::error_already_set();
                  return py::reinterpret_steal<py::list>(r);
              },
              py::arg("ships"), py::arg("obj_kind"), py::arg("kind_shift"),
              "[handle, ...]: each ship's Object handle, -1 none (see "
              "k2_scan_rows).");
        // THE MAIN-THREAD RULE first (CPA-53; final review m2).
        m.def("combat_k2_next",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_next");
                  return dauntless::host::kbind::k2_next();
              },
              "The session's walk: (DONE, refused_new) (see above).");
        m.def("combat_k2_drain",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_drain");
                  return dauntless::host::kbind::k2_drain();
              },
              "Present the resting contacts queued for the drain, taken "
              "(the queue is left empty): after DONE, before combat_k2_end "
              "(k2_beams.h, RESTING CONTACTS; k2_present.h). Needs the "
              "session's applier context and the constants "
              "(combat_k2_present_constants) when there is one to present. "
              "Returns the presentation refusals counted for the first time "
              "since the counts' reset (\"k2_present_unpresentable\"), for "
              "native_combat._k2_log_refusals.");
        m.def("combat_k2_rests",
              [vec] {
                  // TEST-ONLY readback: the queue as it stands (not taken).
                  py::list out;
                  for (const cb::K2Rest& e : cb::k2_kernel().rests()) {
                      py::list items;
                      k2_contact_fields(items, e.contact, vec);
                      items.append(e.level);
                      items.append(
                          e.iid ? py::cast(scenegraph::InstanceId{
                                      e.iid->index, e.iid->generation})
                                : py::object(py::none()));
                      out.append(py::tuple(items));
                  }
                  return out;
              },
              "TEST-ONLY: the resting contacts queued for the drain, in walk "
              "order, not taken: CONTACT's fields from `bank` to "
              "`flush_dwell`, then what the kernel took at contact time "
              "(k2_beams.h, K2Rest): level, iid (an InstanceId) or None.");
        m.def("combat_k2_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_end");
                  dauntless::host::kbind::k2_end();
              },
              "End the session (it must have returned DONE).");
        m.def("combat_k2_abandon",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_abandon");
                  dauntless::host::kbind::k2_abandon();
              },
              "End the session whatever its state (exception path).");
        m.def("combat_k2_open", &dauntless::host::kbind::k2_open);
        m.def("combat_k2_counts", &dauntless::host::kbind::k2_counts);
        m.def("combat_k2_last_hits",
              [] {
                  py::list out;
                  for (const auto& [b, t, bubble, tier] : k2_last_hits())
                      out.append(py::make_tuple(b, t, bubble, kK2Tiers[tier]));
                  return out;
              },
              "[(bank, target, bubble, tier), ...]: the damage pulses the "
              "last DONE record carried (THE DAMAGE PULSE; for the "
              "differentials' tallies).");
        m.def("combat_k2_take_hits",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_take_hits");
                  return dauntless::host::kbind::k2_take_hits();
              },
              "The damage pulses the records returned since the last call "
              "carried (THE DAMAGE PULSE).");
        // THE FAST DAMAGE ENTRIES' registrations (damage_bindings.h).
        damage_bindings::install(m);
        m.def("combat_k2_reset_counts", [] {
            dauntless::host::store_offmain::require_main("combat_k2_reset_counts");
            cb::k2_kernel().reset_counts();
            dauntless::host::k2_present::counts() = {};
        });

        // ── The queue entries' resolver (combat_write_apply.h) ───────────
        m.def("combat_applier_install",
              [](py::handle ctx) {
                  PyObject* prev =
                      dauntless::host::write_applier().set_context(ctx.ptr());
                  if (prev == nullptr) throw py::error_already_set();
                  return py::reinterpret_steal<py::object>(prev);
              },
              py::arg("ctx"),
              "Install the resolver context (pins, registry), or None; "
              "returns the previous one (the driver restores it when its "
              "session ends).");

        // ── The combat effect queue (combat_effect_queue.h) ──────────────
        // Entries come out as (kind, native, operands): a kernel's operands
        // are handles (int) and numbers (float), Python's the objects it
        // posted. engine/appc/effect_queue.py delivers them.
        {
            namespace hq = dauntless::host;
            hq::effect_queue().set_release([](void* p) {
                DAUNTLESS_REQUIRE_GIL("EffectQueue release");
                Py_DECREF(static_cast<PyObject*>(p));
            });
            auto kind_of = [](long k) {
                if (k < 0 || k >= static_cast<long>(hq::EffectKind::kCount))
                    throw py::value_error("combat effect: unknown kind");
                return static_cast<hq::EffectKind>(k);
            };
            m.def("combat_effect_kinds", [] {
                py::dict d;
                for (int i = 0;
                     i < static_cast<int>(hq::EffectKind::kCount); ++i)
                    d[hq::effect_kind_name(static_cast<hq::EffectKind>(i))] =
                        i;
                return d;
            });
            m.def("combat_effect_post",
                  [kind_of](long kind, py::args objs) {
                      dauntless::host::store_offmain::require_main("combat_effect_post");
                      const hq::EffectKind k = kind_of(kind);
                      if (objs.size() > hq::EffectEntry::kMaxOperands)
                          throw py::value_error(
                              "combat effect: too many operands");
                      // A damage kind's frozen layout (effect_kind_operands):
                      // its operand count.
                      if (const char* layout = hq::effect_kind_operands(k);
                          layout != nullptr &&
                          std::strlen(layout) != objs.size())
                          throw py::value_error(
                              std::string("combat effect: ") +
                              hq::effect_kind_name(k) + " takes " +
                              std::to_string(std::strlen(layout)) +
                              " operands");
                      void* ptrs[hq::EffectEntry::kMaxOperands];
                      size_t n = 0;
                      for (py::handle o : objs)
                          ptrs[n++] = Py_NewRef(o.ptr());
                      hq::effect_queue().append_objects(
                          k, std::span<void* const>(ptrs, n));
                  },
                  py::arg("kind"),
                  "Append Python's entry: `kind` and its operand objects "
                  "(the queue holds a reference to each until delivery).");
            m.def("combat_effect_post_native",
                  [kind_of](long kind, py::args ops) {
                      dauntless::host::store_offmain::require_main("combat_effect_post_native");
                      const hq::EffectKind k = kind_of(kind);
                      if (ops.size() > hq::EffectEntry::kMaxOperands)
                          throw py::value_error(
                              "combat effect: too many operands");
                      hq::NativeOperand v[hq::EffectEntry::kMaxOperands];
                      size_t n = 0;
                      for (py::handle o : ops) {
                          if (PyFloat_Check(o.ptr()))
                              v[n++] = o.cast<double>();
                          else if (PyLong_Check(o.ptr()))
                              v[n++] = o.cast<std::int64_t>();
                          else  // an object the entry owns (a SPAWN's)
                              v[n++] = hq::OwnedObject{Py_NewRef(o.ptr())};
                      }
                      hq::effect_queue().append_native_span(
                          k, std::span<const hq::NativeOperand>(v, n));
                  },
                  py::arg("kind"),
                  "Test entry: append a KERNEL's entry -- ints are mirror "
                  "handles (-1 None), floats numbers -- as append_native "
                  "does.");
            m.def(
                "combat_apply_hit",
                [](py::object ship, py::object source, std::int64_t source_h,
                   double damage, std::array<double, 3> point,
                   py::object normal, double r_hit, bool damage_hull,
                   bool bypass_shields, py::object shield_point,
                   bool shield_point_is_point, py::object tangent,
                   py::object decal_radius, double decal_dent,
                   bool single_impact, py::object shield_radius,
                   std::int64_t hit_weapon, std::int64_t weapon_hit_type,
                   bool has_instances, std::int64_t player, bool god_mode,
                   bool double_damage, bool npc_shields_off) {
                    namespace cb = dauntless::combat;
                    cb::HitInput in;
                    in.source = source_h;
                    in.damage = damage;
                    in.point = {point[0], point[1], point[2]};
                    damage_point(normal, in.has_normal, in.normal);
                    in.r_hit = r_hit;
                    in.damage_hull = damage_hull;
                    in.bypass_shields = bypass_shields;
                    damage_point(shield_point, in.has_shield_point,
                                 in.shield_point);
                    in.shield_point_is_point = shield_point_is_point;
                    damage_point(tangent, in.has_tangent, in.tangent);
                    in.has_decal_radius = !decal_radius.is_none();
                    if (in.has_decal_radius)
                        in.decal_radius = decal_radius.cast<double>();
                    in.decal_dent = decal_dent;
                    in.single_impact = single_impact;
                    in.has_shield_radius = !shield_radius.is_none();
                    if (in.has_shield_radius)
                        in.shield_radius = shield_radius.cast<double>();
                    in.hit_weapon = hit_weapon;
                    in.weapon_hit_type = weapon_hit_type;
                    in.has_instances = has_instances;
                    cb::DamageContext ctx;
                    ctx.player = player;
                    ctx.god_mode = god_mode;
                    ctx.double_damage = double_damage;
                    ctx.npc_shields_off = npc_shields_off;
                    return py::reinterpret_steal<py::object>(dmg_answer(
                        hit_entry(in, ctx, ship.ptr(), source.ptr())));
                },
                "THE DAMAGE ENTRY: combat.apply_hit's hit on `ship` (the "
                "target object: a debris chunk or a torpedo first, else its "
                "Object row; damage.h), `source` the hit's source object "
                "(its handle `source_h`, -1 None, -2 unnamed), the points as "
                "hit_present_operands spells them, the weapon type as its "
                "two codes, the cheats and the player handle. Under an "
                "applier context (combat_applier_install). True: done; 'no_row': "
                "a target with no row, nothing ran. Raises what the deleted "
                "Python body raised for None, and a RuntimeError when the "
                "native hit cannot answer.");
            m.def(
                "combat_damage_system",
                [](std::int64_t ship, std::int64_t sub, double amount,
                   std::int64_t killer_h, py::object killer) {
                    namespace cb = dauntless::combat;
                    return damage_run(
                        [&](cb::DamageOut& out) {
                            cb::damage_system(cb::mirror(), ship, sub, amount,
                                              killer_h, out);
                        },
                        killer.ptr());
                },
                "Native damage: DamageableObject.DamageSystem(sub, amount, "
                "killer) natively. False: fell back.");
            m.def("combat_effect_codes", [] {
                py::dict d;
                for (const hq::EffectCode& c : hq::effect_codes())
                    d[c.name] = c.value;
                return d;
            }, "The damage kinds' code operands by name "
               "(combat_effect_queue.h; effect_queue.py's constants).");
            m.def("combat_effect_operands", [] {
                py::dict d;
                for (int i = 0;
                     i < static_cast<int>(hq::EffectKind::kCount); ++i) {
                    const auto k = static_cast<hq::EffectKind>(i);
                    if (const char* layout = hq::effect_kind_operands(k))
                        d[hq::effect_kind_name(k)] = layout;
                }
                return d;
            }, "The damage kinds' frozen operand layouts by kind name "
               "(effect_kind_operands; effect_queue.OPERANDS).");
            m.def("combat_effect_post_typed",
                  [kind_of](long kind, const std::string& types,
                            py::args ops) {
                      dauntless::host::store_offmain::require_main("combat_effect_post_typed");
                      const hq::EffectKind k = kind_of(kind);
                      if (ops.size() > hq::EffectEntry::kMaxOperands ||
                          ops.size() != types.size())
                          throw py::value_error(
                              "combat effect: operands do not fit the types");
                      std::vector<hq::NativeOperand> v;
                      v.reserve(ops.size());
                      for (size_t i = 0; i < ops.size(); ++i) {
                          py::handle o = ops[i];
                          switch (types[i]) {
                          case 'R': v.push_back(o.cast<std::int64_t>()); break;
                          case 'H':
                              if (PyLong_Check(o.ptr()))
                                  v.push_back(o.cast<std::int64_t>());
                              else
                                  v.push_back(hq::OwnedObject{
                                      Py_NewRef(o.ptr())});
                              break;
                          case 'D': v.push_back(o.cast<double>()); break;
                          case 'I':
                              v.push_back(hq::EffectInt{o.cast<std::int64_t>()});
                              break;
                          case 'B':
                              v.push_back(hq::EffectBool{o.cast<bool>()});
                              break;
                          default:
                              throw py::value_error(
                                  "combat effect: unknown operand type");
                          }
                      }
                      std::vector<hq::EffectOperand> check(v.size());
                      for (size_t i = 0; i < v.size(); ++i) {
                          if (std::holds_alternative<std::int64_t>(v[i])) {
                              check[i].handle = std::get<std::int64_t>(v[i]);
                          } else if (std::holds_alternative<double>(v[i])) {
                              check[i].type = hq::EffectOperand::Type::Number;
                          } else if (std::holds_alternative<hq::EffectInt>(v[i])) {
                              check[i].type = hq::EffectOperand::Type::Int;
                          } else if (std::holds_alternative<hq::EffectBool>(v[i])) {
                              check[i].type = hq::EffectOperand::Type::Bool;
                          } else {
                              check[i].type = hq::EffectOperand::Type::Object;
                          }
                      }
                      if (!hq::effect_operands_match(k, check)) {
                          for (const hq::NativeOperand& op : v)
                              if (const auto* h = std::get_if<hq::OwnedObject>(&op))
                                  Py_DECREF(static_cast<PyObject*>(h->object));
                          throw py::value_error(
                              "combat effect: operands do not fit the "
                              "kind's layout");
                      }
                      hq::effect_queue().append_native_span(k, v);
                  },
                  py::arg("kind"), py::arg("types"),
                  "Test entry: append a KERNEL's entry typed by `types`, one "
                  "letter per operand as effect_kind_operands spells them "
                  "(R handle, H object or -1, D double, I int, B bool).");
            m.def("combat_effect_take", [] {
                dauntless::host::store_offmain::require_main("combat_effect_take");
                std::vector<hq::EffectEntry> taken = hq::effect_queue().take();
                // Every object reference moves into the result, even if
                // building it fails part-way (steal each exactly once).
                std::vector<py::object> owned;
                for (const hq::EffectEntry& e : taken)
                    for (int i = 0; i < e.count; ++i)
                        if (e.ops[i].type == hq::EffectOperand::Type::Object)
                            owned.push_back(py::reinterpret_steal<py::object>(
                                static_cast<PyObject*>(e.ops[i].object)));
                py::list out;
                size_t next = 0;
                for (const hq::EffectEntry& e : taken) {
                    py::tuple ops(e.count);
                    for (int i = 0; i < e.count; ++i) {
                        const hq::EffectOperand& o = e.ops[i];
                        switch (o.type) {
                        case hq::EffectOperand::Type::Handle:
                            ops[i] = py::int_(o.handle);
                            break;
                        case hq::EffectOperand::Type::Number:
                            ops[i] = py::float_(o.number);
                            break;
                        case hq::EffectOperand::Type::Object:
                            ops[i] = owned[next++];
                            break;
                        case hq::EffectOperand::Type::Int:
                            ops[i] = py::int_(o.integer);
                            break;
                        case hq::EffectOperand::Type::Bool:
                            ops[i] = py::bool_(o.boolean);
                            break;
                        }
                    }
                    out.append(py::make_tuple(static_cast<int>(e.kind),
                                              e.native, ops));
                }
                return out;
            }, "Every queued entry, in emission order, as (kind, native, "
               "operands); the queue is empty after.");
            m.def("combat_effect_clear",
                  [] {
                      dauntless::host::store_offmain::require_main("combat_effect_clear");
                      hq::effect_queue().clear();
                  },
                  "Drop every entry (native_combat.reset).");
            m.def("combat_effect_size",
                  [] { return hq::effect_queue().size(); });
        }

        // ── The K3 torpedo kernel (k3_projectiles.h) ─────────────────────
        // One session over the torpedo table and the step scan: update_all's
        // decision steps, in ONE combat_k3_next call. Its record (handles
        // -1 = None, xyz a 3-tuple; torp = a torpedo table handle,
        // `_k3_row`):
        //   (DONE, writes, expired, hits, refused_new)
        //     writes  None unless combat_k3_next(trace=True) (the tests'
        //             seam; production reads none of it), else
        //             [(torp, age, last_seen_xyz | None, last_tvel_xyz |
        //               None, vel_xyz | None, mount | None), ...] in
        //               `_active` order (stepped torpedoes); mount =
        //               (target, (x, y, z), sub) when the kernel attributed
        //               `_mount_key` (sub -1 None)
        //     expired [torp, ...]: TTL expiries, then hits (expire order)
        //     hits    [(torp, ship, hit_xyz, tier, normal_xyz | None,
        //               bubble_xyz | None, hit_is_bubble), ...]
        //     refused_new  [K3Refusal name counted for the first time, ...]
        // combat_k3_begin's ctx: combat_k2_begin's keys (a begin without
        // "iids" keeps the previous K3 session's table) plus "n_active":
        // len(projectiles._active) (required) and "scan_serial":
        // combat_step_serial() when the driver took its scan (optional).
        m.def("combat_k3_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K3Kind::kCount); ++i)
                d[cb::k3_kind_name(static_cast<cb::K3Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first (CPA-53; final review m2): the
        // session, its walk and its hits.
        m.def("combat_k3_begin",
              [](double dt, const std::array<double, 2>& clocks, bool use_memo,
                 const py::dict& ctx) {
                  dauntless::host::store_offmain::require_main("combat_k3_begin");
                  dauntless::host::kbind::k3_begin(dt, clocks, use_memo, ctx);
              },
              py::arg("dt"), py::arg("clocks"), py::arg("use_memo"),
              py::arg("ctx"),
              "Open update_all's walk. clocks = (now, drift_now): the "
              "weapons' game time (can_detect's occlusion clock) and "
              "native_combat.now() (the nebula drift clock), as K1/K2 pass "
              "them; use_memo step_memo.active(); ctx as above. Raises "
              "RuntimeError on a protocol error (k3_projectiles.h begin).");
        m.def("combat_k3_next",
              [](bool trace) {
                  dauntless::host::store_offmain::require_main("combat_k3_next");
                  return dauntless::host::kbind::k3_next(trace);
              },
              py::arg("trace") = false,
              "The session's walk: (DONE, writes, expired, hits, refused_new); "
              "writes is None unless `trace` (the tests' seam).");
        m.def("combat_k3_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k3_end");
                  dauntless::host::kbind::k3_end();
              },
              "End the session (it must have returned DONE).");
        m.def("combat_k3_apply_hits",
              [](const py::dict& pulse) {
                  dauntless::host::store_offmain::require_main("combat_k3_apply_hits");
                  return dauntless::host::kbind::k3_apply_hits(pulse);
              },
              py::arg("pulse"),
              "Apply the last DONE's hits (THE HITS): (hits applied, "
              "[refusal name counted for the first time, ...]).");
        m.def("combat_k3_abandon",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k3_abandon");
                  dauntless::host::kbind::k3_abandon();
              },
              "End the session whatever its state (exception path).");
        m.def("combat_k3_open", &dauntless::host::kbind::k3_open);
        m.def("combat_k3_counts", &dauntless::host::kbind::k3_counts);
        m.def("combat_k3_reset_counts", [] {
            dauntless::host::store_offmain::require_main("combat_k3_reset_counts");
            cb::k3_kernel().reset_counts();
        });

        // ── The per-step scan (K3/K4, step_scan.h) ──────────────────────
        m.def("combat_step_scan", &dauntless::host::kbind::step_scan,
              py::arg("obj_kind"), py::arg("kind_shift"),
              "([set handle, ...], [exclusion name counted for the first "
              "time, ...]): scan the tick's held Ships roster read "
              "(combat_step_roster) into the native step state "
              "(step_scan.h); a ship it cannot represent is left out.");
        m.def("combat_step_roster_held", &dauntless::host::kbind::step_roster_held,
              "Whether the tick's Ships roster read is held (taken by "
              "combat_step_roster; dropped by combat_step_reset and "
              "combat_clear).");
        m.def("combat_step_serial", &dauntless::host::kbind::step_serial,
              "The current step scan's serial (bumped by every scan and "
              "reset): K3's begin compares it with ctx[\"scan_serial\"].");
        m.def("combat_step_reset", &dauntless::host::kbind::step_reset,
              "Empty the step state: no scan taken this step, no tick "
              "roster held.");
        m.def("combat_step_counts", [] {
            const auto& s = cb::step_scan();
            py::dict why;
            for (size_t i = 0; i < s.counts.size(); ++i)
                why[cb::scan_why_name(static_cast<cb::ScanWhy>(i))] =
                    s.counts[i];
            py::dict d;
            d["scan_excluded"] = why;
            return d;
        });
        m.def("combat_step_reset_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_step_reset_counts");
                  cb::step_scan().reset_counts();
              });
        m.def("combat_step_dump", [] {
            const auto& s = cb::step_scan();
            // The scan's sets' frames, from their rows (frames_table.h;
            // Stage 11+12 Task A3 deleted the per-step table): (set, key,
            // ax, ay, az), key the interned system id, or for a set's own
            // frame the set's own handle (unique, and never a system id:
            // a Set handle carries its kind in bits 60-62). A set whose
            // frame is unresolved has no entry, as the table had none.
            py::list frames;
            for (const std::int64_t h : s.sets) {
                const cb::SetRow* r = cb::mirror().set(h);
                if (r == nullptr || r->set_frame_sys == cb::kFrameUnresolved)
                    continue;
                const std::int64_t key =
                    r->set_frame_sys == cb::kFrameOwn ? h : r->set_frame_sys;
                const cb::Vec3& a = r->set_frame_anchor;
                frames.append(py::make_tuple(h, key, a[0], a[1], a[2]));
            }
            py::dict d;
            d["serial"] = s.serial;
            d["taken"] = s.taken;
            d["ships"] = s.ships;
            d["index"] = s.index;
            d["excluded"] = s.excluded;
            d["sets"] = s.sets;
            d["frames"] = frames;
            return d;
        });
        // K4 (damage eligibility) over the step's scan: the kernel reads
        // only the mirror rows and the native step state, so it runs with
        // the GIL released (native App layer Stage 11+12 Task B2, spec
        // 2026-11-20 §5.2 B2); its counts and the result list are made
        // after, under the GIL.
        // THE MAIN-THREAD RULE first (CPA-53; final review m2).
        m.def("combat_k4_eligible",
              [](std::int64_t player, std::int64_t max_count, double prox_w,
                 double size_w) {
                  dauntless::host::store_offmain::require_main("combat_k4_eligible");
                  return dauntless::host::kbind::k4_eligible(player, max_count, prox_w, size_w);
              },
              py::arg("player_handle"), py::arg("max_count"),
              py::arg("prox_w"), py::arg("size_w"),
              "select_eligible over the step scan: (indices into ships_list "
              "after the player, or None when refused: nothing eligible, "
              "hull only; the K4Refusal name when counted for the first "
              "time, else None).");
        m.def("combat_compute_take",
              [](int kernel) {
                  dauntless::host::store_offmain::require_main("combat_compute_take");
                  if (kernel < 0 || kernel >= kComputeKernels)
                      throw py::value_error(
                          "combat_compute_take: kernel 0-13 (K0-K4, M, "
                          "the subsystem walk, the Stage 11+12 sites: "
                          "compute_kernel)");
                  const ComputeTaken taken = compute_take(kernel);
                  return py::make_tuple(taken.ms, taken.calls);
              },
              py::arg("kernel"),
              "(ms, calls): kernel K<kernel>'s compute-only time since the "
              "last take, and its compute calls, then zeroed (the compute "
              "timers, kernels off the lock Task 1).");
        // THE GIL PROBE (test only; see GilProbe).
        m.def("combat_gil_probe_arm",
              [](bool armed, int holds, double hold_ms, int throw_site) {
                  if (throw_site < -1 || throw_site >= kComputeSites)
                      throw py::value_error(
                          "combat_gil_probe_arm: throw_site -1 or 0-14 "
                          "(a ComputeSite)");
                  GilProbe& p = gil_probe();
                  p.holds = holds;
                  p.hold_ns = static_cast<std::int64_t>(hold_ms * 1e6);
                  p.throw_site = throw_site;
                  p.armed.store(armed);
              },
              py::arg("armed"), py::arg("holds") = 0,
              py::arg("hold_ms") = 0.0, py::arg("throw_site") = -1,
              "Test only. Arm (or disarm) the GIL probe: count each released "
              "compute call per site (a ComputeSite: K0, K1, K2, K3 next(), "
              "K3 apply_hits, the motion step, the subsystem walk, then the "
              "Stage 11+12 sites K4 to ProxReport) "
              "and whether the GIL was released in it; hold the next "
              "`holds` calls until another thread steps (up to hold_ms); "
              "throw from inside the next call at `throw_site`.");
        m.def("combat_gil_probe_hold",
              [](int holds, double hold_ms) {
                  GilProbe& p = gil_probe();
                  p.holds = holds;
                  p.hold_ns = static_cast<std::int64_t>(hold_ms * 1e6);
              },
              py::arg("holds"), py::arg("hold_ms"),
              "Test only. Hold the next `holds` released compute calls until "
              "another thread steps (combat_gil_probe_step), up to hold_ms.");
        m.def("combat_gil_probe_step",
              [] { gil_probe().steps.fetch_add(1); },
              "Test only. A churning thread's progress mark (it holds the "
              "GIL as it calls this).");
        m.def("combat_compute_depth",
              [] { return cb::compute_depth().load(); },
              "Test only. How many released computes are running now (THE "
              "COMPUTE TRIPWIRE, mirror.h): register_row and unregister_row "
              "throw while it is > 0.");
        m.def("gil_guard_compiled",
              [] {
#ifdef NDEBUG
                  return false;
#else
                  return true;
#endif
              },
              "Whether THE DEBUG GIL GUARD (gil_guard.h "
              "DAUNTLESS_REQUIRE_GIL) is compiled in: false under NDEBUG, "
              "where a walk 'under the guard' proves nothing (tests).");
        m.def("combat_gil_probe_check", [] { return PyGILState_Check(); },
              "Test only. PyGILState_Check() here: 1 (a binding holds the "
              "GIL), the probe's negative control.");
        m.def("combat_gil_probe_take",
              [] {
                  GilProbe& p = gil_probe();
                  auto list = [](const auto& a) {
                      return std::vector<std::int64_t>(a.begin(), a.end());
                  };
                  py::dict d;
                  d["calls"] = list(p.calls);
                  d["released"] = list(p.released);
                  d["ran"] = list(p.ran);
                  d["during"] = list(p.during);
                  d["thrown"] = p.thrown;
                  p.calls = {};
                  p.released = {};
                  p.ran = {};
                  p.during = {};
                  p.thrown = 0;
                  return d;
              },
              "Test only. The probe's counters per site (calls, released, "
              "ran, during) and throws, then zeroed.");
        m.def("combat_k4_counts", [] {
            const auto& c = cb::k4_counts();
            py::dict why;
            for (size_t i = 0; i < c.refusals.size(); ++i)
                why[cb::k4_refusal_name(static_cast<cb::K4Refusal>(i))] =
                    c.refusals[i];
            py::dict d;
            d["k4_runs"] = c.runs;
            d["k4_refusals"] = why;
            return d;
        });
        m.def("combat_k4_reset_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k4_reset_counts");
                  cb::k4_counts() = cb::K4Counts{};
              });
    }
}
