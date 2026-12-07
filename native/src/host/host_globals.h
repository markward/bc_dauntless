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
#include <utility>
#include <vector>

#include <glm/glm.hpp>

#include <renderer/aabb.h>
#include <renderer/bridge_node_anim_store.h>
#include <renderer/bridge_pass.h>
#include <renderer/far_field.h>
#include <renderer/frame.h>
#include <renderer/minor_field.h>
#include <renderer/rock_near.h>
#include <renderer/rock_speck.h>
#include <renderer/scene_settings.h>
#include <renderer/shield_state.h>
#include <renderer/window.h>
#include <scenegraph/camera.h>
#include <scenegraph/world.h>

#include "render_frame.h"

namespace assets { struct Model; }
namespace dauntless::host { struct PacketSources; }

namespace dauntless::host::globals {

using dauntless::host::RenderContext;

// Active comm source: when set, frame() renders this comm set from the given
// camera into the viewscreen RTT instead of the forward space feed.
using CommSource = renderer::ViewscreenComm;

extern std::unique_ptr<renderer::Window> g_window;

// The render-owned objects (render_frame.h): every pass, target and render-
// side cache. Main builds it in init() and tears it down in shutdown(); the
// pass globals of host_bindings.cc are references into it.
extern RenderContext g_render_ctx;
extern std::unique_ptr<renderer::FrameSubmitter>& g_submitter;   // g_render_ctx.submitter
extern std::unique_ptr<renderer::BridgePass>& g_bridge_pass;     // g_render_ctx.bridge_pass

// Main's scene settings (renderer/scene_settings.h): every setter writes it,
// build_packet copies it into the packet. The setting globals here and in
// host_bindings.cc are references into it.
extern renderer::SceneSettings g_settings;
// Main's shield hits and registered ships; the packet carries a copy.
extern renderer::ShieldRegistry g_shield_registry;

extern glm::dvec3 g_render_origin;
extern scenegraph::Camera g_camera;
extern double g_prev_frame_time_seconds;
extern float& g_decal_game_time;

extern bool& g_hologram_only_mode;
extern bool& g_bridge_pass_enabled;
extern bool& g_viewscreen_enabled;
extern CommSource& g_comm_source;

extern renderer::minors::MinorField g_minor_field;
extern bool& g_minors_enabled;
extern std::optional<scenegraph::InstanceId> g_minor_player;
extern std::unordered_map<std::uint64_t, renderer::Aabb> g_minor_player_aabbs;

extern renderer::far::FarField g_far_field;
extern bool& g_far_enabled;
extern bool& g_rock_specks_enabled;
extern renderer::rockfield::SpeckBand g_speck_band;
extern renderer::rockfield::NearField g_near_field;
// The near band built by prepare_frame for the frame's space camera; the
// packet moves it out (PreparedFrame::near_built).
extern renderer::rockfield::NearOutput g_near_out_main;
extern float g_near_shield_inflate;
extern std::optional<scenegraph::InstanceId> g_near_player;

// What the last draw counted (RenderStats): main's mirror, which frame()
// copies from g_render_ctx.stats after each draw. Python reads these.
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

// The near band's fragments by list slot (far_set_catalogue), for the packet.
const std::vector<renderer::minors::Fragment>& near_small_frags();
const std::vector<renderer::minors::Fragment>& near_large_frags();

// The viewscreen RTT size for this frame (fw x fh framebuffer, render clock
// `now`): main's sizer, fed by the viewscreen mesh's on-screen footprint.
// Call only on a frame the viewscreen draws (its hysteresis counts calls).
std::pair<int, int> viewscreen_rtt_size(int fw, int fh, double now);

// Fill the settings a packet carries that are not stored in g_settings: the
// renderer-side toggles and decal overrides (snapshot_renderer_settings),
// the DOF switch, the letterbox, the bridge editor highlight and probe
// stash, the system nebula pass's main side.
void finish_settings(renderer::SceneSettings& out);

// The main-side state a frame packet is built from (publish_core.h), as
// references to the host's globals (host_bindings.cc, which owns most).
PacketSources packet_sources();

}  // namespace dauntless::host::globals
