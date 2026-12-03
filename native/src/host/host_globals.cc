// native/src/host/host_globals.cc -- definitions for host_globals.h.
#include "host_globals.h"

namespace dauntless::host::globals {

std::unique_ptr<renderer::Window> g_window;
std::unique_ptr<renderer::FrameSubmitter> g_submitter;
std::unique_ptr<renderer::BridgePass> g_bridge_pass;

// The floating render origin (VIEW-space, double). frame() subtracts it from
// every Space-pass instance's double translation before narrowing to the
// float matrix the passes read (World::resolve_render_space). Pushed from
// Python via set_render_origin; (0,0,0) = render space IS view space.
glm::dvec3 g_render_origin{0.0};
scenegraph::Camera g_camera;
double g_prev_frame_time_seconds = 0.0;
float g_decal_game_time = 0.0f;  // game-time secs for decal ember; set by damage_decals_tick

bool g_hologram_only_mode = false;
bool g_bridge_pass_enabled = false;
bool g_viewscreen_enabled = false;
CommSource g_comm_source;

renderer::minors::MinorField g_minor_field;
bool g_minors_enabled = true;
std::optional<scenegraph::InstanceId> g_minor_player;
// Model-space hull AABB per model handle, for the player's contact box.
// compute_model_aabb walks every vertex, so it runs once per handle; cleared
// with the handles (reset_frame_state) because handles are reissued.
std::unordered_map<std::uint64_t, renderer::Aabb> g_minor_player_aabbs;

renderer::far::FarField g_far_field;
bool g_far_enabled = true;
bool g_rock_specks_enabled = true;
renderer::rockfield::SpeckBand g_speck_band;
renderer::rockfield::NearField g_near_field;
// > 0: the player's LARGE-rock contact box half extents x this (shields up).
float g_near_shield_inflate = 0.0f;
// The near band's own contact player (rockfield_set_player).
std::optional<scenegraph::InstanceId> g_near_player;

int g_minor_draw_calls = 0;
int g_minor_drawn = 0;
int g_far_impostors = 0;
int g_far_specks = 0;
int g_far_draw_calls = 0;
renderer::HullDrawStats g_shadow_hull_stats;
int g_near_meshes = 0;
int g_near_billboards = 0;   // solid/dithered + translucent
int g_near_fading = 0;       // translucent (rock fade): drawn in rock.fade.draw
int g_rock_specks_drawn = 0;
int g_rock_puffs_drawn = 0;

renderer::BridgeNodeAnimStore g_bridge_node_anims;
// The store is keyed by InstanceId::index; World lookups need the full id.
std::unordered_map<std::uint32_t, scenegraph::InstanceId> g_bridge_node_ids;

}  // namespace dauntless::host::globals
