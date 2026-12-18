// native/src/host/frame_prepare.cc -- prepare_frame(): see frame_prepare.h.
//
// Moved out of frame() (host_bindings.cc) with identical behaviour and order.
// No GL calls here: this is the main-side CPU half of a frame.
#include "frame_prepare.h"

#include <optional>
#include <stdexcept>

#include <renderer/animation_update.h>
#include <renderer/dynamic_lights.h>
#include <renderer/frame_timer.h>
#include <renderer/render_clock.h>

#include "dauntless/transform_store.h"

#include "host_globals.h"
#include "render_host_state.h"

using namespace dauntless::host::globals;

namespace dauntless::host {
namespace {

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

}  // namespace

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

PreparedFrame prepare_frame() {
    if (!g_window) {
        throw std::runtime_error("_dauntless_host: frame called before init");
    }
    PreparedFrame out;
    g_window->framebuffer_size(&out.fb_w, &out.fb_h);
    const int fh = out.fb_h;
    {
        // Device-pixel ratio = framebuffer / logical window height, so pins,
        // the reticle and the star map keep a constant apparent size on
        // HiDPI/Retina displays. Window queries are main's (spec 6.8).
        int win_w = 0, win_h = 0;
        g_window->window_size(&win_w, &win_h);
        out.device_scale = (win_h > 0) ? static_cast<float>(fh) / static_cast<float>(win_h)
                                       : 1.0f;
    }

    out.now = renderer::render_now();
    out.dt  = static_cast<float>(out.now - g_prev_frame_time_seconds);
    g_prev_frame_time_seconds = out.now;
    const double now = out.now;

    auto lookup = resolve_model;
    const bool viewer_mode = g_hologram_only_mode;
    // Same two flags render_packet computes for its draws (render_frame.cc):
    // keep the two sites in step.
    const bool bridge_active = !viewer_mode && g_bridge_pass_enabled && g_bridge_pass;
    const bool viewscreen_on = bridge_active && g_viewscreen_enabled;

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
        // (The draw's stat counters are render-side now: RenderStats, which
        // render_packet zeroes and frame() mirrors.)
        if (g_minors_enabled) {
            DAUNTLESS_FRAME_SCOPE("space.minors.step");
            step_minor_field(static_cast<float>(fh));
        }
        if (g_far_enabled) {
            DAUNTLESS_FRAME_SCOPE("rock.near.stream");
            step_near_field();
        }
    }

    {
        DAUNTLESS_FRAME_SCOPE("anim");
        g_world.propagate();
        // SP2: rebuild each animated instance's bone palette for this frame BEFORE
        // anything consumes it (the space skinned draw and the bridge pass). Shares
        // the `now` wall clock with draw_model / flip controllers.
        //
        // Only for instances a pass draws THIS frame: in the exterior view the
        // crew and every realized comm set's faces are not drawn, and re-posing
        // them cost a flat ~1.5 ms a frame (Debug). The draws must stay in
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
    // The frame's one space render (render_frame.cc draws exactly this): the
    // main view outside bridge view, the viewscreen's scene feed in bridge
    // view with the screen on and no comm feed, else none. Its camera takes
    // the aspect the draw renders it at. The viewscreen sizer is main's: the
    // footprint it follows is main data. After the animation pass, as in the
    // draw: the viewscreen's footprint reads its propagated world.
    if (bridge_active ? viewscreen_on : !viewer_mode) {
        if (viewscreen_on) {
            const auto [vs_w, vs_h] = viewscreen_rtt_size(out.fb_w, fh, now);
            out.viewscreen_w = vs_w;
            out.viewscreen_h = vs_h;
            if (!g_comm_source.active) {
                out.space_view = renderer::SpaceView::Viewscreen;
                out.space_camera = g_settings.scene_source.active
                                       ? g_settings.scene_source.cam : g_camera;
                out.space_camera.aspect = static_cast<float>(vs_w) / static_cast<float>(vs_h);
                out.space_target_h = static_cast<float>(vs_h);
            }
        } else {
            out.space_view = renderer::SpaceView::Main;
            out.space_camera = g_camera;
            if (fh > 0)
                out.space_camera.aspect = static_cast<float>(out.fb_w) / static_cast<float>(fh);
            out.space_target_h = static_cast<float>(fh);
        }
    }
    // The near band for that camera (it was built per drawn camera in the
    // draw; built here, its output rides the packet).
    g_near_out_main = {};
    if (out.space_view != renderer::SpaceView::None && g_far_enabled &&
        g_render_ctx.far_pass && g_render_ctx.minor_pass) {
        DAUNTLESS_FRAME_SCOPE("rock.near.build");
        renderer::rockfield::NearBuildInput in;
        in.view = out.space_camera.view_matrix();
        in.proj = out.space_camera.proj_matrix();
        in.viewport_h = out.space_target_h;
        in.render_origin = g_world.render_origin();
        in.anchor_sys = g_far_field.anchor();
        in.game_time = g_decal_game_time;
        in.lod0_pixel_radius = g_minor_field.dials().lod0_pixel_radius;
        g_near_field.build(in, g_near_out_main);
        out.near_built = true;
    }

    return out;
}

}  // namespace dauntless::host
