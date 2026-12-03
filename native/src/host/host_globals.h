// native/src/host/host_globals.h
//
// The renderer host's globals that prepare_frame (frame_prepare.cc) needs,
// moved out of host_bindings.cc's anonymous namespace with their names kept.
// Defined in host_globals.cc; host_bindings.cc sees them through
// `using namespace dauntless::host::globals`. Internal to native/src/host.
// (g_world, g_dynamic_lights: render_host_state.h.)
#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <unordered_map>

#include <glm/glm.hpp>

#include <renderer/aabb.h>
#include <renderer/bridge_node_anim_store.h>
#include <renderer/bridge_pass.h>
#include <renderer/far_field.h>
#include <renderer/frame.h>
#include <renderer/minor_field.h>
#include <renderer/rock_near.h>
#include <renderer/rock_speck.h>
#include <renderer/window.h>
#include <scenegraph/camera.h>
#include <scenegraph/world.h>

namespace assets { struct Model; }
namespace dauntless::host { struct PacketSources; }

namespace dauntless::host::globals {

// Active comm source: when set, frame() renders this comm set from the given
// camera into the viewscreen RTT instead of the forward space feed.
struct CommSource { bool active = false; std::uint32_t set_id = 0; scenegraph::Camera cam; };

extern std::unique_ptr<renderer::Window> g_window;
extern std::unique_ptr<renderer::FrameSubmitter> g_submitter;
extern std::unique_ptr<renderer::BridgePass> g_bridge_pass;

extern glm::dvec3 g_render_origin;
extern scenegraph::Camera g_camera;
extern double g_prev_frame_time_seconds;
extern float g_decal_game_time;

extern bool g_hologram_only_mode;
extern bool g_bridge_pass_enabled;
extern bool g_viewscreen_enabled;
extern CommSource g_comm_source;

extern renderer::minors::MinorField g_minor_field;
extern bool g_minors_enabled;
extern std::optional<scenegraph::InstanceId> g_minor_player;
extern std::unordered_map<std::uint64_t, renderer::Aabb> g_minor_player_aabbs;

extern renderer::far::FarField g_far_field;
extern bool g_far_enabled;
extern bool g_rock_specks_enabled;
extern renderer::rockfield::SpeckBand g_speck_band;
extern renderer::rockfield::NearField g_near_field;
extern float g_near_shield_inflate;
extern std::optional<scenegraph::InstanceId> g_near_player;

// Per-frame stat counters (zeroed in prepare_frame, summed by the draw).
extern int g_minor_draw_calls;
extern int g_minor_drawn;
extern int g_far_impostors;
extern int g_far_specks;
extern int g_far_draw_calls;
extern renderer::HullDrawStats g_shadow_hull_stats;
extern int g_near_meshes;
extern int g_near_billboards;
extern int g_near_fading;
extern int g_rock_specks_drawn;
extern int g_rock_puffs_drawn;

extern renderer::BridgeNodeAnimStore g_bridge_node_anims;
extern std::unordered_map<std::uint32_t, scenegraph::InstanceId> g_bridge_node_ids;

// A model handle's loaded asset, or nullptr (host_bindings.cc).
const assets::Model* resolve_model(scenegraph::ModelHandle h);

// The main-side state a frame packet is built from (publish_core.h), as
// references to the host's globals (host_bindings.cc, which owns most).
PacketSources packet_sources();

}  // namespace dauntless::host::globals
