// native/src/renderer/bridge_pass.cc
#include "renderer/bridge_pass.h"
#include "renderer/scene_settings.h"
#include "renderer/alpha_blend.h"
#include "renderer/blended_draw_scope.h"
#include "renderer/bridge_light_cull.h"
#include "renderer/bridge_lighting_tuning.h"
#include "renderer/bridge_sky_shadow.h"
#include "renderer/bridge_probe_schedule.h"
#include "renderer/frame_timer.h"
#include "renderer/pipeline.h"
#include "renderer/bone_palette.h"
#include "renderer/node_anim.h"

#include <glad/glad.h>

#include <scenegraph/world.h>
#include <scenegraph/camera.h>
#include <scenegraph/instance.h>

#include <assets/file_bytes.h>
#include <assets/flip_frame.h>
#include <assets/model.h>
#include <assets/mesh.h>
#include <assets/texture.h>
#include <assets/material.h>

#include <glm/glm.hpp>
#include <glm/gtc/matrix_transform.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <optional>
#include <utility>
#include <vector>

namespace renderer {

int bridge_emissive_texture(const assets::Material& mat, int alert) {
    using S = assets::Material::StageSlot;
    auto slot = [&](S s) { return mat.stages[static_cast<std::size_t>(s)].texture_index; };
    if (alert == kBridgeStateSpecial) {
        if (slot(S::EmissiveSpecial) >= 0) return slot(S::EmissiveSpecial);
        return slot(S::Emissive) >= 0 ? slot(S::Emissive) : -1;
    }
    // Red tries its own map, then the yellow one (spec §11.1: yellow and red
    // share the alert look, §9.4), then the default.
    if (alert == 2 && slot(S::EmissiveRed) >= 0) return slot(S::EmissiveRed);
    if ((alert == 1 || alert == 2) && slot(S::EmissiveYellow) >= 0)
        return slot(S::EmissiveYellow);
    return slot(S::Emissive) >= 0 ? slot(S::Emissive) : -1;
}

BridgePass::~BridgePass() {
    if (white_texture_ != 0) {
        GLuint t = white_texture_;
        glDeleteTextures(1, &t);
        white_texture_ = 0;
    }
    // The overhead shadow's three maps and their framebuffer. No GL call
    // unless one exists: a pass that never drew may have no GL context.
    const GLuint sky_tex[3] = {sky_floor_tex_, sky_ceil_tex_, sky_tex_};
    if (sky_tex[0] != 0 || sky_tex[1] != 0 || sky_tex[2] != 0)
        glDeleteTextures(3, sky_tex);
    sky_floor_tex_ = sky_ceil_tex_ = sky_tex_ = 0;
    if (sky_fbo_ != 0) {
        GLuint f = sky_fbo_;
        glDeleteFramebuffers(1, &f);
        sky_fbo_ = 0;
    }
}

void BridgePass::update_panels(BridgeQuality q) {
    panels_.update(wall_time_, q);
    const BridgePanels::Stats s = panels_.take_stats();
    panel_stats_.uploads += s.uploads;
    panel_stats_.upload_bytes += s.upload_bytes;
    panel_stats_.jobs += s.jobs;
    panel_stats_.raster_ms += s.raster_ms;
    // Spec §7: the worker's raster time, on the frame report's 120-frame
    // cadence (the render thread's own cost is the `bridge_lottie` scope).
    constexpr int kReportEvery = 120;
    if (++panel_updates_ < kReportEvery) return;
    if (frame_timer().enabled())
        std::fprintf(stderr,
                     "[bridge_lottie] uploads=%d jobs=%d raster=%.3f ms/frame avg "
                     "upload=%.1f KB/frame avg\n",
                     panel_stats_.uploads, panel_stats_.jobs,
                     panel_stats_.raster_ms / kReportEvery,
                     static_cast<double>(panel_stats_.upload_bytes) / 1024.0 / kReportEvery);
    panel_stats_ = BridgePanels::Stats{};
    panel_updates_ = 0;
}

std::uint32_t BridgePass::ensure_white_texture() {
    if (white_texture_ != 0) return white_texture_;
    GLuint t = 0;
    glGenTextures(1, &t);
    glBindTexture(GL_TEXTURE_2D, t);
    const std::uint8_t white[4] = {255, 255, 255, 255};
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 1, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, white);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glBindTexture(GL_TEXTURE_2D, 0);
    white_texture_ = t;
    return white_texture_;
}

void BridgePass::ensure_off_texture() {
    if (off_tex_path_ == off_tex_loaded_) return;
    off_tex_loaded_ = off_tex_path_;
    off_tex_ = {};
    if (off_tex_path_.empty()) return;
    const auto bytes = assets::read_binary_file(off_tex_path_);
    if (!bytes) {
        std::fprintf(stderr, "[bridge] viewscreen off texture: open '%s' failed\n",
                     off_tex_path_.c_str());
        return;
    }
    try {
        off_tex_ = assets::upload_image_now(assets::decode_tga(*bytes),
                                        /*generate_mipmaps=*/false);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[bridge] viewscreen off texture: decode '%s': %s\n",
                     off_tex_path_.c_str(), e.what());
    }
}

namespace {

/// Walk every visible bridge-tagged instance's meshes; for each mesh,
/// compute its world-space transform and issue a draw via `draw_one`.
template <typename DrawOne>
void walk_bridge_meshes(const scenegraph::World& world,
                        const BridgePass::ModelLookup& lookup,
                        scenegraph::Pass pass,
                        std::uint32_t comm_set_id,
                        const DrawOne& draw_one) {
    world.for_each_visible_in_pass(pass,
        [&](const scenegraph::Instance& inst) {
            // comm_set_id == 0 means "no set filter" (bridge default).
            if (comm_set_id != 0 && inst.comm_set_id != comm_set_id) return;
            const assets::Model* m = lookup(inst.model_handle);
            if (!m) return;
            // Skinned models are drawn by the skinned sub-pass only; the static
            // base shader would draw them undeformed and double-draw them.
            if (!m->skeleton.bones.empty()) return;
            std::vector<glm::mat4> world_per_node =
                renderer::compose_node_worlds(*m, inst.world, inst.node_overrides);
            for (std::size_t i = 0; i < m->nodes.size(); ++i) {
                const auto& node = m->nodes[i];
                for (int mesh_idx : node.meshes) {
                    const auto& mesh = m->meshes[mesh_idx];
                    const auto& mat =
                        assets::material_or_default(*m, mesh.material_index());
                    draw_one(*m, mesh, mat, world_per_node[i], inst.model_handle);
                }
            }
        });
}

/// An officer's lip-sync face slot (Instance::face_slot_a/_b, a
/// Model::textures index) as a GL id, resolved at draw time; 0 = neutral
/// (slot -1, out of range, or no GL name), which draw_mesh falls back to the
/// head's own base texture for.
GLuint face_texture_id(const assets::Model& model, int slot) {
    if (slot < 0 || slot >= static_cast<int>(model.textures.size())) return 0u;
    return model.textures[static_cast<std::size_t>(slot)].id();
}

void draw_mesh(const assets::Model& model,
               const assets::Mesh& mesh,
               const assets::Material& mat,
               Shader& shader,
               const glm::mat4& world,
               GLuint white_fallback,
               double wall_time,
               GLuint base_override,
               bool override_flip_v = true,
               float vs_brightness = 1.0f,
               float vs_flash = 0.0f,
               bool face_blend = false,
               GLuint face_a = 0,
               GLuint face_b = 0,
               float face_mix = 0.0f,
               int mesh_id = 0,
               int highlight = 0,
               int pbr = 0,
               float rough_override = -1.0f,
               float metal_override = -1.0f,
               int emissive_alert = 0,
               int glow_src = -1,
               glm::vec3 glow_rgb = glm::vec3(0.0f),
               float glow_level = 0.0f,
               int capture_glow_src = -1,
               glm::vec3 capture_glow_rgb = glm::vec3(0.0f),
               GLuint live_base = 0) {
    shader.set_mat4("u_model", world);
    // Debug view 5 (Mesh ID): a stable per-draw counter, reset each render().
    shader.set_int("u_mesh_id", mesh_id);
    // Developer-only bridge editor selection tint (spec
    // 2026-10-08-bridge-emitters §4): 0 none, 1 hover, 2 selected.
    shader.set_int("u_highlight", highlight);
    // Alpha test only fires when the material carries an NiAlphaProperty;
    // otherwise the shape is fully opaque regardless of the base
    // texture's alpha channel. EBridge's floorlight.tga (and similar
    // glow-mask textures) store alpha as a brightness mask, not as
    // transparency — without this we'd carve the dark fixture body out
    // of every wall-light shape. Sentinel threshold -1 disables the
    // discard in the shader.
    const float thresh = mat.alpha_test_enabled
        ? static_cast<float>(mat.alpha_test_threshold) / 255.0f
        : -1.0f;
    shader.set_float("u_alpha_test_threshold", thresh);
    // NiFlipController-driven animation (EBridge's LCARS): the current
    // frame's texture, or the static Base when the material has none.
    int base_tex = assets::animated_base_texture(model, mat, wall_time);
    // A Bridge Lottie panel's live image (spec 2026-10-28 §4-6) stands in for
    // the still, flipbook frame included, wherever neither the viewscreen feed
    // nor a lip-sync face owns unit 0. 0 = none: the still path, unchanged.
    const bool live = live_base != 0 && base_override == 0 && !face_blend;
    // Flip V only for the viewscreen RTT feed: its FBO colour attachment is
    // bottom-up, the NIF screen UVs are top-down (see bridge.frag). The other
    // override — the SDK off texture — is a .tga and must NOT be flipped. Set
    // every draw so it never sticks on for the surrounding bridge geometry.
    shader.set_int("u_flip_v",
                   (base_override != 0 && override_flip_v) ? 1 : 0);
    // Brightness multiplier: only the viewscreen override path receives the
    // per-frame fade value; all other geometry gets 1.0 (byte-identical).
    shader.set_float("u_viewscreen_brightness",
                     base_override != 0 ? vs_brightness : 1.0f);
    // Warp flash only on the viewscreen feed; 0 everywhere else.
    shader.set_float("u_viewscreen_flash",
                     base_override != 0 ? vs_flash : 0.0f);
    // Unlit only for the viewscreen override (set every draw so it never
    // sticks): the feed / off texture draws full bright, unaffected by the
    // bridge ambient or the downlight.
    shader.set_int("u_unlit", (!face_blend && base_override != 0) ? 1 : 0);
    // Officer lip-sync face blend (set every draw so it never sticks).
    shader.set_int("u_face_blend", face_blend ? 1 : 0);
    if (face_blend) shader.set_float("u_face_mix", face_mix);
    glActiveTexture(GL_TEXTURE0);
    if (face_blend) {
        // unit0 = face slot a's texture (or the head's own base texture when
        // 0 = neutral: slot -1, or a face texture with no GL name);
        // unit2 = face slot b's (or the same as unit0). The frag lerps by
        // u_face_mix.
        const GLuint a = face_a ? face_a
            : (base_tex >= 0 ? model.textures[base_tex].id() : white_fallback);
        const GLuint b = face_b ? face_b : a;
        glBindTexture(GL_TEXTURE_2D, a);
        glActiveTexture(GL_TEXTURE2);
        glBindTexture(GL_TEXTURE_2D, b);
    } else if (base_override != 0) {
        // Viewscreen RTT feed: ignore the NIF base texture and draw the
        // offscreen scene full-bright (u_unlit above -> FragColor = feed,
        // unaffected by bridge ambient).
        glBindTexture(GL_TEXTURE_2D, base_override);
    } else if (live) {
        glBindTexture(GL_TEXTURE_2D, live_base);
    } else if (base_tex >= 0) {
        glBindTexture(GL_TEXTURE_2D, model.textures[base_tex].id());
    } else {
        glBindTexture(GL_TEXTURE_2D, white_fallback);
    }
    // Bridge PBR (spec 2026-10-08-bridge-emitters §9.2): per channel the first
    // hit wins -- map, then the per-shape override (< 0 = none), then the
    // default. Units 1 (normal / Bump) and 5 (the packed `_orm` map: R
    // occlusion, G roughness, B metalness) are bound on EVERY draw, the white
    // fallback when the material has no map, so no declared sampler is ever
    // left on a stale or unbound unit; the u_has_* flag keeps the fallback
    // from ever being read as a map. Set every draw so a flag never sticks to
    // the next mesh.
    shader.set_int("u_pbr", pbr);
    shader.set_float("u_rough_override", rough_override);
    shader.set_float("u_metal_override", metal_override);
    // Emitter glow (spec §11.2): -1 = none (the texture-level emissive default).
    shader.set_int("u_glow_src", glow_src);
    shader.set_vec3("u_glow_rgb", glow_rgb);
    shader.set_float("u_glow_level", glow_level);
    // A probe face's glow (spec 2026-10-17 §4.1): read only by the capture
    // branch; -1 = none (a base then shows the texture-level default).
    shader.set_int("u_capture_glow_src", capture_glow_src);
    shader.set_vec3("u_capture_glow_rgb", capture_glow_rgb);
    auto bind_map = [&](GLenum unit, assets::Material::StageSlot slot,
                        const char* has_name) {
        const int ti = mat.stages[static_cast<std::size_t>(slot)].texture_index;
        GLuint id = 0;
        if (ti >= 0 && ti < static_cast<int>(model.textures.size()))
            id = model.textures[static_cast<std::size_t>(ti)].id();
        shader.set_int(has_name, id != 0 ? 1 : 0);
        glActiveTexture(unit);
        glBindTexture(GL_TEXTURE_2D, id != 0 ? id : white_fallback);
    };
    bind_map(GL_TEXTURE1, assets::Material::StageSlot::Bump, "u_has_normal_map");
    bind_map(GL_TEXTURE5, assets::Material::StageSlot::Orm, "u_has_orm_map");
    // Emissive sibling map (task 17), chosen per alert level; same contract
    // as the maps above (white fallback + flag, set every draw).
    {
        const int ti = bridge_emissive_texture(mat, emissive_alert);
        GLuint id = 0;
        if (ti >= 0 && ti < static_cast<int>(model.textures.size()))
            id = model.textures[static_cast<std::size_t>(ti)].id();
        // Spec §13.1: power offline darkens the texture-level default; a
        // material glow (live, or a probe face's) still samples the map.
        if (glow_src < 0 && capture_glow_src < 0 &&
            emissive_alert == kBridgeStateOffline)
            id = 0;
        // A live panel's static `_emissive` is set aside (spec §4 step 5):
        // the loader already skips it for a `.json` found at load; this
        // catches one added since, by the developer reload.
        if (live) id = 0;
        shader.set_int("u_has_emissive_map", id != 0 ? 1 : 0);
        glActiveTexture(GL_TEXTURE0 + kBridgeEmissiveUnit);
        glBindTexture(GL_TEXTURE_2D, id != 0 ? id : white_fallback);
    }
    glActiveTexture(GL_TEXTURE0);
    glBindVertexArray(mesh.vao());
    glDrawElements(GL_TRIANGLES, mesh.index_count(), GL_UNSIGNED_INT, nullptr);
}

}  // namespace

void BridgePass::render(const scenegraph::World& world,
                        const scenegraph::Camera& camera,
                        Pipeline& pipeline,
                        const ModelLookup& lookup,
                        const Lighting& lighting,
                        scenegraph::Pass pass,
                        std::uint32_t comm_set_id) {
    const bool main_bridge = pass == scenegraph::Pass::Bridge && comm_set_id == 0;
    // A probe face (spec 2026-10-17 §4.1): which state it shows and which of
    // that state's layers it holds (-1 = the state's base).
    const int cap_layer = (capture_pass_ && capture_probe_ >= kBridgeStates)
        ? capture_probe_ - kBridgeStates : -1;
    const int cap_state = !capture_pass_ ? 0
        : cap_layer >= 0 ? layer_states_[static_cast<std::size_t>(cap_layer)]
                         : capture_probe_;
    // Reflection probes: the box follows the bridge model; this frame's
    // capture steps run here, BEFORE the AO pre-pass, into the probe array
    // (each face re-enters render() with capture_pass_ set). Never inside a
    // nested pass, and never with no bridge drawn: the queue then waits.
    if (main_bridge && !normal_pass_ && !capture_pass_) {
        // The pass reads only `ambient` from Lighting (no directional), and
        // the UNSCALED one: the alert scale never reaches a capture. It is a
        // signature input, so a changed bridge lighting queues every probe.
        capture_ambient_ = lighting.ambient;
        const bool have_bridge = update_box(world, lookup);
        if (capture_requested_ && have_bridge)
            run_capture_steps(world, pipeline, lookup, lighting);
        // Only where AO runs: the shadow rides in the AO target.
        if (have_bridge && ao_enabled_) update_sky_shadow(world, lookup);
        // A base that just landed with nothing showing snaps in this frame;
        // at dt 0 nothing else moves.
        fade_.update(probe_target_, 0.0f, [this](int s) { return probe_valid(s); });
    }
    // Screen-space AO for the main bridge view only -- never the comm-set RTT
    // (a different camera into a different room), and not while this call is
    // the AO's own normal pre-pass or a probe face.
    GLint view_vp[4] = {0, 0, 0, 0};
    glGetIntegerv(GL_VIEWPORT, view_vp);
    bool ao_on = false;
    if (main_bridge && !normal_pass_ && !capture_pass_ && ao_enabled_) {
        // The overhead shadow rides in the AO texture's alpha.
        ao_.sky.tex = sky_valid_ ? sky_tex_ : 0;
        ao_.sky.vp = sky_vp_;
        ao_.sky.range = sky_range_;
        ao_.sky.scale = sky_scale_;
        ao_.sky.params = sky_params_;
        ao_.sky.reach = sky_reach_;
        ao_on = ao_.render(camera, view_vp[2], view_vp[3], ao_settings_, [&] {
            normal_pass_ = true;
            render(world, camera, pipeline, lookup, lighting,
                   scenegraph::Pass::Bridge, 0);
            normal_pass_ = false;
        });
    }
    if (ao_on) {
        glActiveTexture(GL_TEXTURE3);
        glBindTexture(GL_TEXTURE_2D, ao_.ao_texture());
        glActiveTexture(GL_TEXTURE4);   // pre-pass depth, for the depth-aware filter
        glBindTexture(GL_TEXTURE_2D, ao_.depth_texture());
        glBindSampler(4, ao_.raw_sampler());
        glActiveTexture(GL_TEXTURE0);
    }
    const glm::mat4 inv_proj = glm::inverse(camera.proj_matrix());
    // `lighting` is UNSCALED: the alert scale and tint apply to the normal
    // main-bridge draw only -- never a comm set, never a probe capture
    // (draw_probe_face hands each face its probe's ambient).
    const bool alert_ambient = main_bridge && !capture_pass_;
    const glm::vec3 ambient = lighting.ambient *
        (alert_ambient ? alert_ambient_scale_ : 1.0f) *
        (alert_ambient ? alert_ambient_tint_ : glm::vec3(1.0f));

    // PBR on the main bridge view only: a comm set (another ship's room on
    // the viewscreen) keeps the legacy shading -- the probes would hold the
    // PLAYER's bridge, the wrong room to reflect.
    const int pbr = (pbr_enabled_ && main_bridge) ? 1 : 0;
    // Emissive variant by the player's alert level on the main bridge view
    // only; a comm set shows the default. A probe face shows its own state's.
    // (The AO pre-pass returns before the shader reads any emissive.)
    const int emissive_alert = capture_pass_ ? cap_state
                             : main_bridge ? alert_level_ : 0;
    // The reflection (spec §4.2): one weighted list of valid probes -- the
    // bases by their cross-fade weight, the layers by value x their state's
    // base weight. A sampler on a unit with nothing bound must never be
    // sampled, so with no entry the unit stays empty and u_probe_entries = 0
    // keeps the shader off it. The array's texture and each slot's layer move
    // with every reallocation and completed capture: read them now, never
    // cached. Debug view 11 samples the layer entries alone.
    int probe_entries_n = 0;
    int probe_layer[kBridgeMaxProbeEntries] = {};
    float probe_weight[kBridgeMaxProbeEntries] = {};
    if (pbr != 0 && !capture_pass_ && !normal_pass_ && probes_.texture() != 0 &&
        brdf_lut_.texture() != 0) {
        for (const ProbeEntry& e : probe_entries(fade_.w, layer_states_, layer_values_,
                                                 [this](int p) { return probe_valid(p); })) {
            if (debug_view_ == BridgeDebugView::ReflectionLayers && e.probe < kBridgeStates)
                continue;
            probe_layer[probe_entries_n] = probes_.layer_of(e.probe);
            probe_weight[probe_entries_n] = e.weight;
            ++probe_entries_n;
        }
    }
    const bool has_probe = probe_entries_n > 0;
    if (has_probe) {
        glActiveTexture(GL_TEXTURE7);
        glBindTexture(GL_TEXTURE_CUBE_MAP_ARRAY, probes_.texture());
        glActiveTexture(GL_TEXTURE9);
        glBindTexture(GL_TEXTURE_2D, brdf_lut_.texture());
        glActiveTexture(GL_TEXTURE0);
    }

    // A light's radiance in this draw: live outside a capture; in a base, its
    // steady capture colour for the state (live when it has none); in a
    // layer, its at-peak colour if it is a member, else nothing.
    auto capture_light_radiance = [&](const auto& l, int state, int layer) -> glm::vec3 {
        if (!capture_pass_) return l.radiance;
        if (layer >= 0)
            return l.layer[state] == layer ? l.layer_radiance[state] : glm::vec3(0.0f);
        return l.has_capture ? l.capture_radiance[state] : l.radiance;
    };

    // Static spot lights, packed once per render() (both sub-passes share them).
    const int spot_count = main_bridge ? static_cast<int>(spots_.size()) : 0;
    glm::vec3 spot_pos[kBridgeMaxSpots];
    glm::vec3 spot_dir[kBridgeMaxSpots];
    glm::vec3 spot_rad[kBridgeMaxSpots];
    glm::vec4 spot_params[kBridgeMaxSpots];   // x cos_inner, y cos_outer, z range
    for (int i = 0; i < spot_count; ++i) {
        const BridgeSpot& sp = spots_[static_cast<std::size_t>(i)];
        spot_pos[i] = sp.position;
        spot_dir[i] = sp.direction;
        spot_rad[i] = capture_light_radiance(sp, cap_state, cap_layer);
        spot_params[i] = glm::vec4(sp.cos_inner, sp.cos_outer, sp.range, 0.0f);
    }
    // Texture projection (spec 2026-12-14-bridge-spot-texture-projection):
    // the first kBridgeMaxSpotProjections projecting spots get a slot
    // (spot_params.w = slot + 1): the mesh's Base texture (the current
    // flipbook frame, or a Lottie panel's live image), and an image frame
    // perpendicular to the axis whose right / up follow the world directions
    // of increasing U / V on the mesh, pre-divided by tan(outer half-angle)
    // so the cone's edge is the UV box's half-size. A spot whose mesh,
    // material or texture is missing, and any past the last slot, lights
    // plain. PBR path only: the legacy shading never runs the spots.
    int proj_count = 0;
    GLuint proj_tex[kBridgeMaxSpotProjections] = {};
    glm::vec3 proj_r[kBridgeMaxSpotProjections];
    glm::vec3 proj_u[kBridgeMaxSpotProjections];
    glm::vec4 proj_uv[kBridgeMaxSpotProjections];   // xy uv_min, zw uv size
    float proj_lod[kBridgeMaxSpotProjections];
    if (spot_project_model_ != 0) {
        const assets::Model* pm = lookup(spot_project_model_);
        for (int i = 0; pm != nullptr && i < spot_count &&
                        proj_count < kBridgeMaxSpotProjections; ++i) {
            const BridgeSpot& sp = spots_[static_cast<std::size_t>(i)];
            if (sp.project_mesh < 0 ||
                sp.project_mesh >= static_cast<int>(pm->meshes.size()))
                continue;
            const int mat_i =
                pm->meshes[static_cast<std::size_t>(sp.project_mesh)].material_index();
            if (mat_i < 0 || mat_i >= static_cast<int>(pm->materials.size())) continue;
            const assets::Material& pmat = pm->materials[static_cast<std::size_t>(mat_i)];
            const int ti = assets::animated_base_texture(*pm, pmat, wall_time_);
            if (ti < 0 || ti >= static_cast<int>(pm->textures.size())) continue;
            const assets::Texture& tex = pm->textures[static_cast<std::size_t>(ti)];
            // The softness picks a mip level, so it needs the size of the
            // texture actually bound: a live panel image has its own.
            GLuint id = tex.id();
            std::uint32_t tex_w = tex.width(), tex_h = tex.height();
            if (pmat.panel_index >= 0) {
                const BridgePanels::LiveImage live =
                    panels_.live_image(spot_project_model_, *pm, pmat.panel_index);
                if (live.tex != 0) {
                    id = live.tex;
                    tex_w = live.width;
                    tex_h = live.height;
                }
            }
            if (id == 0) continue;
            const glm::vec3 a = sp.direction;
            auto perp = [&](glm::vec3 x) { return x - glm::dot(x, a) * a; };
            glm::vec3 r = perp(sp.project_u);
            glm::vec3 u = perp(sp.project_v);
            const bool r_ok = glm::length(r) > 1e-3f, u_ok = glm::length(u) > 1e-3f;
            if (r_ok) {
                r = glm::normalize(r);
                if (u_ok) u = u - glm::dot(u, r) * r;
                // V parallel to the axis (or to U): any perpendicular.
                u = (u_ok && glm::length(u) > 1e-3f) ? glm::normalize(u) : glm::cross(r, a);
            } else if (u_ok) {
                u = glm::normalize(u);
                r = glm::cross(a, u);
            } else {
                // No usable UV axes: any stable frame around the axis.
                const glm::vec3 k = std::abs(a.z) < 0.9f ? glm::vec3(0, 0, 1) : glm::vec3(1, 0, 0);
                r = glm::normalize(glm::cross(k, a));
                u = glm::cross(a, r);
            }
            // The owner's roll: both axes turn about the spot's axis
            // (perpendicular to it, so v' = v cos + (a x v) sin).
            if (sp.project_roll != 0.0f) {
                const float ang = glm::radians(sp.project_roll);
                const float c = std::cos(ang), s = std::sin(ang);
                const glm::vec3 r0 = r, u0 = u;
                r = r0 * c + glm::cross(a, r0) * s;
                u = u0 * c + glm::cross(a, u0) * s;
            }
            const float co = std::clamp(sp.cos_outer, 0.05f, 0.9999f);
            const float inv_tan = co / std::sqrt(1.0f - co * co);
            const int k = proj_count++;
            proj_tex[k] = id;
            proj_r[k] = r * inv_tan;
            proj_u[k] = u * inv_tan;
            proj_uv[k] = glm::vec4(sp.project_uv_min, sp.project_uv_max - sp.project_uv_min);
            proj_lod[k] = spot_projection_lod(sp.project_soft, tex_w, tex_h);
            spot_params[i].w = static_cast<float>(k + 1);
        }
    }

    // Static area lights (spec §16.3), packed like the spots.
    const int area_count = main_bridge ? static_cast<int>(area_lights_.size()) : 0;
    glm::vec4 area_cr[kBridgeMaxAreaLights];   // xyz centre, w range
    glm::vec3 area_u[kBridgeMaxAreaLights];
    glm::vec3 area_v[kBridgeMaxAreaLights];
    glm::vec3 area_rad[kBridgeMaxAreaLights];
    int area_joins[kBridgeMaxAreaLights];
    for (int i = 0; i < area_count; ++i) {
        const BridgeAreaLight& a = area_lights_[static_cast<std::size_t>(i)];
        area_cr[i] = glm::vec4(a.center, a.range);
        area_u[i] = a.half_u;
        area_v[i] = a.half_v;
        area_rad[i] = capture_light_radiance(a, cap_state, cap_layer);
        area_joins[i] = a.joins;
    }

    // Uniforms common to both sub-passes: camera, the bridge ambient and the
    // ceiling downlight (kBridgeLighting, bridge_lighting_tuning.h).
    const float pulse_phase = highlight_phase();
    auto set_frame_uniforms = [&](Shader& s) {
        s.set_mat4("u_view", camera.view_matrix());
        s.set_mat4("u_proj", camera.proj_matrix());
        s.set_vec3("u_ambient", ambient);
        s.set_vec3("u_eye", camera.eye);
        s.set_vec3("u_up", kBridgeUp);
        s.set_float("u_down_top", kBridgeLighting.down_top);
        s.set_float("u_down_bottom", kBridgeLighting.down_bottom);
        s.set_float("u_diffuse_max", kBridgeLighting.diffuse_max);
        s.set_int("u_base_color", 0);
        s.set_int("u_face_b", 2);  // lip-sync second face texture
        s.set_float("u_alpha_test_threshold", 0.5f);
        // NiAlphaProperty blending (spec 2026-11-12 §6.4): solid output
        // unless sub-pass A's blended draws say otherwise.
        s.set_int("u_blend_output", 0);
        s.set_float("u_material_alpha", 1.0f);
        // AO: own units (an unset sampler shares unit 0). The AO may be
        // smaller than the view; the filter maps each fragment through the
        // view size.
        s.set_int("u_ao", 3);
        s.set_int("u_ao_depth", 4);
        s.set_mat4("u_ao_inv_proj", inv_proj);
        s.set_vec2("u_ao_screen", glm::vec2(static_cast<float>(view_vp[2]),
                                            static_cast<float>(view_vp[3])));
        s.set_int("u_ao_on", ao_on ? 1 : 0);
        s.set_float("u_ao_direct", ao_.tuning().detail_direct);
        s.set_float("u_ao_final", ao_.tuning().detail_final);
        s.set_float("u_ao_main_direct", ao_.tuning().main_direct);
        s.set_float("u_ao_main_final", ao_.tuning().main_final);
        // Baked occlusion (the `_orm` map's red): read by the PBR view AND
        // the probe capture, which both come through here.
        s.set_float("u_ao_map", ao_.tuning().map_occlusion);
        // Per-draw culling masks: set per mesh by sub-pass A; the officers
        // (sub-pass B) skip nothing.
        s.set_int("u_spot_skip", 0);
        s.set_int("u_area_skip", 0);
        s.set_int("u_output_normal", normal_pass_ ? 1 : 0);
        s.set_int("u_debug_view", static_cast<int>(debug_view_));
        // Selection pulse phase: a real clock, once per sub-pass.
        s.set_float("u_highlight_time", pulse_phase);
        // Bridge PBR material maps: own units (draw_mesh binds them per draw).
        s.set_int("u_normal_map", 1);
        s.set_int("u_orm_map", 5);
        s.set_int("u_emissive_map", kBridgeEmissiveUnit);
        s.set_float("u_emissive_scale", kEmissiveScale);
        // Reflection probes + BRDF LUT: units 7/9 assigned on EVERY use,
        // bound or not, so no two sampler types ever share a unit (a cube
        // sampler left on unit 0 beside u_base_color fails every draw).
        s.set_int("u_probes", 7);
        s.set_int("u_probe_entries", probe_entries_n);
        if (probe_entries_n > 0) {
            s.set_int_array("u_probe_layer", probe_layer, probe_entries_n);
            s.set_float_array("u_probe_weight", probe_weight, probe_entries_n);
        }
        s.set_int("u_brdf_lut", 9);
        s.set_vec3("u_probe_pos", probe_origin_);
        s.set_float("u_probe_max_mip", static_cast<float>(kBridgeProbeMips - 1));
        s.set_vec3("u_box_min", box_min_);
        s.set_vec3("u_box_max", box_max_);
        s.set_int("u_capture", capture_pass_ ? 1 : 0);
        s.set_int("u_capture_state", cap_state);
        s.set_int("u_capture_layer", cap_layer);
        s.set_float("u_reflectance", 1.0f);   // the room; sub-pass B sets 0
        // Static spots: main bridge view only (its probe captures included;
        // they light the capture's diffuse). Comm sets get 0. Only the count
        // in use is uploaded; the shader never reads past u_spot_count.
        s.set_int("u_spot_count", spot_count);
        if (spot_count > 0) {
            s.set_vec3_array("u_spot_pos", spot_pos, spot_count);
            s.set_vec3_array("u_spot_dir", spot_dir, spot_count);
            s.set_vec3_array("u_spot_radiance", spot_rad, spot_count);
            s.set_vec4_array("u_spot_params", spot_params, spot_count);
        }
        // The projection samplers keep their own units on every use, bound
        // or not (see u_probes above).
        s.set_int("u_spot_proj_tex0", kBridgeSpotProjUnit0 + 0);
        s.set_int("u_spot_proj_tex1", kBridgeSpotProjUnit0 + 1);
        s.set_int("u_spot_proj_tex2", kBridgeSpotProjUnit0 + 2);
        s.set_int("u_spot_proj_tex3", kBridgeSpotProjUnit0 + 3);
        if (proj_count > 0) {
            s.set_vec3_array("u_spot_proj_r", proj_r, proj_count);
            s.set_vec3_array("u_spot_proj_u", proj_u, proj_count);
            s.set_vec4_array("u_spot_proj_uv", proj_uv, proj_count);
            s.set_float_array("u_spot_proj_lod", proj_lod, proj_count);
        }
        // Overhead shadow, read from the AO texture's alpha.
        s.set_int("u_sky_on", (ao_on && sky_valid_ && sky_params_.x > 0.0f &&
            debug_view_ != BridgeDebugView::SkyShadowOff) ? 1 : 0);
        s.set_vec4("u_sky_params", sky_params_);
        s.set_int("u_area_count", area_count);
        if (area_count > 0) {
            s.set_vec4_array("u_area_center_range", area_cr, area_count);
            s.set_vec3_array("u_area_u", area_u, area_count);
            s.set_vec3_array("u_area_v", area_v, area_count);
            s.set_vec3_array("u_area_radiance", area_rad, area_count);
            s.set_int_array("u_area_joins", area_joins, area_count);
        }
    };

    // Developer Options debug view 5 (Mesh ID): a per-draw counter, reset
    // every render() call so numbering is stable within a frame.
    int mesh_id_counter = 0;

    // The main view's two sub-passes are timed apart; the AO pre-pass and the
    // probe faces re-enter here inside their own scopes.
    const bool time_main = main_bridge && !normal_pass_ && !capture_pass_;
    std::optional<ScopedFrameTimer> sub_scope;
    if (time_main) sub_scope.emplace(frame_timer(), "bridge.shell");

    // The projected textures, bound once for both sub-passes (a slot not in
    // use holds the white fallback, never read).
    {
        const GLuint white_proj = ensure_white_texture();
        for (int k = 0; k < kBridgeMaxSpotProjections; ++k) {
            glActiveTexture(static_cast<GLenum>(GL_TEXTURE0 + kBridgeSpotProjUnit0 + k));
            glBindTexture(GL_TEXTURE_2D, k < proj_count ? proj_tex[k] : white_proj);
        }
        glActiveTexture(GL_TEXTURE0);
    }

    // ── Sub-pass A: base geometry, opaque, downlit, alpha-test ─────────────
    auto& base_shader = pipeline.bridge_shader();
    base_shader.use();
    set_frame_uniforms(base_shader);
    // Generated set normals follow their triangle's winding.
    base_shader.set_int("u_face_by_winding", 1);

    glEnable(GL_DEPTH_TEST);
    glDepthFunc(GL_LESS);
    glDepthMask(GL_TRUE);
    glDisable(GL_BLEND);

    // DBridge.NIF has mixed face winding; no single glFrontFace catches
    // both. Disable back-face culling for the bridge pass — interior is
    // enclosed with ~145 small meshes, fillrate impact is negligible.
    glDisable(GL_CULL_FACE);

    // Render every bridge shape opaque with its Base texture, lit by the
    // ceiling downlight. BC's baked lightmaps (the Dark slot) are not drawn.
    const GLuint white = ensure_white_texture();
    const double t = wall_time_;
    ensure_off_texture();
    // The viewscreen override: the live RTT feed when it is on, otherwise the
    // SDK's off texture (the loading screen). Only the feed needs the V flip —
    // it is an FBO colour attachment (bottom-up); the off texture is a .tga,
    // authored top-down like every other NIF texture.
    const GLuint off_tex = off_tex_.id();
    auto viewscreen_override = [&](unsigned long long mh)
        -> std::pair<GLuint, bool> {
        if (viewscreen_model_handle_ == 0 || mh != viewscreen_model_handle_)
            return {0u, false};
        if (viewscreen_tex_ != 0) return {viewscreen_tex_, true};
        return {off_tex, false};
    };
    // A probe face's glow shapes, by mesh (a later entry for a mesh wins).
    std::unordered_map<int, const BridgeGlowCapture*> capture_glow;
    if (capture_pass_ && glow_capture_model_ != 0)
        for (const auto& g : glow_captures_) capture_glow[g.mesh] = &g;
    // Per-draw light culling (renderer::bridge_cull): each mesh's world box
    // against every light, so the shader skips lights that light none of it.
    const bool cull_lights = !normal_pass_ && (spot_count > 0 || area_count > 0);
    auto draw_shell_body = [&](const assets::Model& m, const assets::Mesh& mesh,
            const assets::Material& mat, const glm::mat4& w,
            unsigned long long mh) {
            const auto [ov, flip] = viewscreen_override(mh);
            if (cull_lights) {
                int spot_skip = 0, area_skip = 0;
                const Aabb& box = mesh_box(mh, m, static_cast<int>(&mesh - m.meshes.data()));
                if (box.valid) {
                    glm::vec3 lo, hi;
                    bridge_cull::transform_box(w, box.min, box.max, lo, hi);
                    for (int i = 0; i < spot_count; ++i)
                        if (!bridge_cull::spot_can_reach(lo, hi, spot_pos[i], spot_params[i].z))
                            spot_skip |= static_cast<int>(1u << i);
                    for (int i = 0; i < area_count; ++i)
                        if (!bridge_cull::area_can_reach(lo, hi, glm::vec3(area_cr[i]), area_u[i],
                                                         area_v[i], area_cr[i].w))
                            area_skip |= static_cast<int>(1u << i);
                }
                base_shader.set_int("u_spot_skip", spot_skip);
                base_shader.set_int("u_area_skip", area_skip);
            }
            int hl = 0;
            if (highlight_model_ != 0 && mh == highlight_model_) {
                const int mi = static_cast<int>(&mesh - m.meshes.data());
                if (mi == highlight_selected_) hl = 2;
                else if (mi == highlight_hover_) hl = 1;
            }
            // Per-shape material override, only for the overrides' model.
            float rough_ov = -1.0f, metal_ov = -1.0f;
            if (overrides_model_ != 0 && mh == overrides_model_) {
                const int mi = static_cast<int>(&mesh - m.meshes.data());
                if (auto it = overrides_.find(mi); it != overrides_.end()) {
                    rough_ov = it->second.first;
                    metal_ov = it->second.second;
                }
            }
            // Emitter glow: the main bridge view only, never a probe face.
            int glow_src = -1;
            glm::vec3 glow_rgb(0.0f);
            float glow_level = 0.0f;
            if (main_bridge && !capture_pass_ && glow_model_ != 0 && mh == glow_model_) {
                const int mi = static_cast<int>(&mesh - m.meshes.data());
                if (auto it = glow_.find(mi); it != glow_.end()) {
                    glow_src = it->second.src;
                    glow_rgb = it->second.rgb;
                    glow_level = it->second.level;
                }
            }
            // A probe face's glow (spec 2026-10-17 §4.1): a base shows a glow
            // shape at its steady value; a layer only its members, at peak.
            int cap_glow_src = -1;
            glm::vec3 cap_glow_rgb(0.0f);
            if (!capture_glow.empty() && mh == glow_capture_model_) {
                const int mi = static_cast<int>(&mesh - m.meshes.data());
                if (auto it = capture_glow.find(mi); it != capture_glow.end()) {
                    const BridgeGlowCapture& g = *it->second;
                    if (cap_layer < 0) {
                        cap_glow_src = g.src;
                        cap_glow_rgb = g.base[cap_state];
                    } else if (g.layer[cap_state] == cap_layer) {
                        cap_glow_src = g.src;
                        cap_glow_rgb = g.layer_rgb[cap_state];
                    }
                }
            }
            // Bridge Lottie panel: the live image when one is up. Only real
            // draws mark the panel (a comm set marks state 0, its emissive
            // alert); a probe face or the AO pre-pass binds the current image
            // but never asks for another.
            GLuint live = 0;
            if (mat.panel_index >= 0) {
                if (!capture_pass_ && !normal_pass_)
                    panels_.mark_drawn(mh, m, mat.panel_index, emissive_alert);
                live = panels_.live_texture(mh, m, mat.panel_index);
            }
            draw_mesh(m, mesh, mat, base_shader, w, white, t, ov, flip,
                      viewscreen_brightness_, viewscreen_flash_,
                      /*face_blend=*/false, /*face_a=*/0u, /*face_b=*/0u,
                      /*face_mix=*/0.0f, mesh_id_counter++, hl,
                      pbr, rough_ov, metal_ov, emissive_alert,
                      glow_src, glow_rgb, glow_level, cap_glow_src, cap_glow_rgb,
                      live);
        };
    // NiAlphaProperty blending (spec 2026-11-12 §6.4): a set shape whose
    // material blends is left out of the solid walk and drawn after it.
    struct BlendedShape {
        const assets::Model* m;
        const assets::Mesh* mesh;
        const assets::Material* mat;
        glm::mat4 w;
        unsigned long long mh;
    };
    std::vector<BlendedShape> blended;
    auto draw_shell = [&](const assets::Model& m, const assets::Mesh& mesh,
            const assets::Material& mat, const glm::mat4& w,
            unsigned long long mh) {
            if (mat.blend_enabled) {
                blended.push_back({&m, &mesh, &mat, w, mh});
                return;
            }
            // u_blend_output stays 0 here: set_frame_uniforms set it, and the
            // blended shapes draw after sub-pass B.
            draw_shell_body(m, mesh, mat, w, mh);
        };
    walk_bridge_meshes(world, lookup, pass, comm_set_id, draw_shell);
    base_shader.set_int("u_spot_skip", 0);
    base_shader.set_int("u_area_skip", 0);

    // ── Sub-pass B: skinned bridge characters ──────────────────────────────
    sub_scope.reset();
    if (time_main) sub_scope.emplace(frame_timer(), "bridge.crew");
    // A probe capture is sub-pass A only: officers are never in the probes.
    if (!capture_pass_) {
        // Any Pass::Bridge instance carrying a skeleton is drawn here, lit by the
        // same downlight as the geometry (bridge.frag). The
        // per-instance bone palette (SP2) poses the body.
        //
        // Culling stays DISABLED (as for the bridge shell). The officer skin
        // matrix (world_pose · inverse_bind) and the instance world compose to a
        // winding that isn't worth tracking per-frame, and characters are small —
        // double-siding is cheaper. This stayed correct across the 2026-06-18
        // right-handed un-mirror precisely because culling is off (the pass is
        // winding-insensitive); the instance world is no longer reflected.
        glDisable(GL_CULL_FACE);
        auto& skin_shader = pipeline.skinned_bridge_shader();
        skin_shader.use();
        set_frame_uniforms(skin_shader);
        // Officers carry authored normals: light the side that faces the eye.
        skin_shader.set_int("u_face_by_winding", 0);
        // Characters reflect nothing (bridge.frag u_reflectance).
        skin_shader.set_float("u_reflectance", 0.0f);

        world.for_each_visible_in_pass(pass,
            [&](const scenegraph::Instance& inst) {
                if (comm_set_id != 0 && inst.comm_set_id != comm_set_id) return;
                const assets::Model* m = lookup(inst.model_handle);
                if (!m || m->skeleton.bones.empty()) return;
                std::vector<glm::mat4> palette = inst.bone_palette.empty()
                    ? build_bone_palette(m->skeleton, nullptr)
                    : inst.bone_palette;
                skin_shader.set_mat4_array("u_bones", palette.data(),
                                           static_cast<int>(palette.size()));
                // SP2: bind-model verts + palette => u_model is the instance world.
                // The node loop now only enumerates meshes; the palette does all
                // per-bone placement, so the per-node walk is no longer composed.
                for (std::size_t i = 0; i < m->nodes.size(); ++i) {
                    const auto& node = m->nodes[i];
                    for (int mesh_idx : node.meshes) {
                        const auto& mesh = m->meshes[mesh_idx];
                        const auto& mat =
                            assets::material_or_default(*m, mesh.material_index());
                        // Lip-sync: blend the head meshes' face texture when this
                        // officer has an active face override. Body meshes and
                        // non-speaking officers take the byte-identical normal path.
                        const bool is_head = m->head_mesh_begin >= 0
                                             && mesh_idx >= m->head_mesh_begin;
                        const bool face = inst.face_active && is_head;
                        draw_mesh(*m, mesh, mat, skin_shader, inst.world, white, t, 0u,
                                  /*override_flip_v=*/true, 1.0f, 0.0f,
                                  face, face_texture_id(*m, inst.face_slot_a),
                                  face_texture_id(*m, inst.face_slot_b),
                                  inst.face_mix, mesh_id_counter++,
                                  /*highlight=*/0, pbr,  // officers: no overrides
                                  -1.0f, -1.0f, emissive_alert);
                    }
                }
            });
    }
    sub_scope.reset();

    // ── The blended set shapes, after every solid writer (the room AND the
    // officers of sub-pass B, which write depth). Never in the AO pre-pass or
    // a probe capture. "No sorter" (flag bit 13) shapes first, in walk
    // order; the rest far to near by the mesh's world box centre. Culling
    // stays off, as for the solid shapes; no depth writes.
    if (!blended.empty() && !normal_pass_ && !capture_pass_) {
        // Sub-pass B left the skinned program bound. The base program's
        // uniforms persist from sub-pass A (set_frame_uniforms, per-shape
        // ones are set again by draw_shell_body); culling is still off.
        base_shader.use();
        auto sorted_begin = std::stable_partition(blended.begin(), blended.end(),
            [](const BlendedShape& b) { return b.mat->no_sorter; });
        std::vector<float> dist(blended.size(), 0.0f);
        for (auto it = sorted_begin; it != blended.end(); ++it) {
            glm::vec3 centre = glm::vec3(it->w[3]);
            const Aabb& box = mesh_box(it->mh, *it->m,
                static_cast<int>(it->mesh - it->m->meshes.data()));
            if (box.valid) {
                glm::vec3 lo, hi;
                bridge_cull::transform_box(it->w, box.min, box.max, lo, hi);
                centre = 0.5f * (lo + hi);
            }
            dist[static_cast<std::size_t>(it - blended.begin())] =
                glm::length(centre - camera.eye);
        }
        std::vector<std::size_t> order(blended.size());
        for (std::size_t i = 0; i < order.size(); ++i) order[i] = i;
        const auto order_sorted =
            order.begin() + (sorted_begin - blended.begin());
        std::stable_sort(order_sorted, order.end(),
            [&](std::size_t a, std::size_t b) { return dist[a] > dist[b]; });
        {
            BlendedDrawScope scope;   // GL_BLEND on, no depth writes, restored after
            for (std::size_t i : order) {
                const BlendedShape& b = blended[i];
                const BlendState bs = blend_state_for(*b.mat);
                apply_blend_state(bs);
                base_shader.set_int("u_blend_output", static_cast<int>(bs.output));
                base_shader.set_float("u_material_alpha", b.mat->alpha);
                draw_shell_body(*b.m, *b.mesh, *b.mat, b.w, b.mh);
            }
        }
        // Still on the base program here (glUniform writes the bound one).
        base_shader.set_int("u_blend_output", 0);
        base_shader.set_int("u_spot_skip", 0);
        base_shader.set_int("u_area_skip", 0);
    }

    glBindVertexArray(0);
    // The PBR map units (bound per draw) never leak to the next pass.
    for (GLenum unit : {GLenum{GL_TEXTURE1}, GLenum{GL_TEXTURE5},
                        GLenum{GL_TEXTURE9},
                        static_cast<GLenum>(GL_TEXTURE0 + kBridgeEmissiveUnit)}) {
        glActiveTexture(unit);
        glBindTexture(GL_TEXTURE_2D, 0);
    }
    for (int k = 0; k < kBridgeMaxSpotProjections; ++k) {   // the projected textures
        glActiveTexture(static_cast<GLenum>(GL_TEXTURE0 + kBridgeSpotProjUnit0 + k));
        glBindTexture(GL_TEXTURE_2D, 0);
    }
    // ...nor the probe array.
    glActiveTexture(GL_TEXTURE7);
    glBindTexture(GL_TEXTURE_CUBE_MAP_ARRAY, 0);
    glActiveTexture(GL_TEXTURE0);
    if (ao_on) {
        // Don't leak the raw sampler or the AO textures to other passes: next
        // frame's nested normal pre-pass renders INTO the depth texture's FBO
        // with a program that declares u_ao_depth on unit 4 -- a rendering
        // feedback loop (GL 4.1 section 9.3.1) if that texture is still bound.
        glBindSampler(4, 0);
        glActiveTexture(GL_TEXTURE3);
        glBindTexture(GL_TEXTURE_2D, 0);
        glActiveTexture(GL_TEXTURE4);
        glBindTexture(GL_TEXTURE_2D, 0);
        glActiveTexture(GL_TEXTURE0);
    }
}

namespace {

/// A light pushed without capture colours captures, in every state, with the
/// radiance it was pushed with -- never the live colour set_*_radiance
/// writes later, which must neither reach a probe nor move a signature
/// (spec §11.4: a pulse never recaptures).
template <class L>
void freeze_capture_colour(L& l) {
    if (l.has_capture) return;
    for (auto& c : l.capture_radiance) c = l.radiance;
    l.has_capture = true;
}

/// FNV-1a, 64 bit, over raw bytes.
class Fnv1a {
public:
    template <class T>
    void add(const T& v) {
        unsigned char b[sizeof(T)];
        std::memcpy(b, &v, sizeof(T));
        for (unsigned char c : b) { h_ ^= c; h_ *= 1099511628211ull; }
    }
    void add(const glm::vec3& v) { add(v.x); add(v.y); add(v.z); }
    std::uint64_t value() const { return h_; }
private:
    std::uint64_t h_ = 14695981039346656037ull;
};

}  // namespace

std::uint64_t BridgePass::probe_signature(int probe) const {
    if (probe < 0 || probe >= probe_count()) return 0;
    const bool layer = probe >= kBridgeStates;
    const int k = probe - kBridgeStates;
    const int s = layer ? layer_states_[static_cast<std::size_t>(k)] : probe;
    Fnv1a h;
    h.add(layer ? 1 : 0);
    h.add(s);
    // Inputs every probe reads.
    h.add(overrides_model_);
    std::vector<std::pair<int, std::pair<float, float>>> ov(overrides_.begin(),
                                                            overrides_.end());
    std::sort(ov.begin(), ov.end());       // unordered_map: hash in a stable order
    for (const auto& o : ov) { h.add(o.first); h.add(o.second.first); h.add(o.second.second); }
    h.add(probe_origin_);
    h.add(box_handle_);
    h.add(capture_ambient_);
    // The capture multiplies its diffuse by the _orm map's red scaled by this
    // (bridge.frag u_ao_map). No other AO tuning field reaches a capture.
    h.add(ao_.tuning().map_occlusion);
    for (const auto& sp : spots_) {
        h.add(sp.position); h.add(sp.direction);
        h.add(sp.cos_inner); h.add(sp.cos_outer); h.add(sp.range);
        // The projected image is part of what a capture sees.
        h.add(sp.project_mesh);
        if (sp.project_mesh >= 0) {
            h.add(sp.project_soft);
            h.add(glm::vec3(sp.project_uv_min, sp.project_uv_max.x));
            h.add(sp.project_uv_max.y);
            h.add(sp.project_u); h.add(sp.project_v);
            h.add(sp.project_roll);
            h.add(spot_project_model_);
        }
    }
    for (const auto& al : area_lights_) {
        h.add(al.center); h.add(al.half_u); h.add(al.half_v); h.add(al.range);
    }
    h.add(glow_capture_model_);
    for (const auto& g : glow_captures_) { h.add(g.mesh); h.add(g.src); }
    // Inputs only this probe reads.
    if (!layer) {
        h.add(scales_[static_cast<std::size_t>(s)]);
        h.add(tints_[static_cast<std::size_t>(s)]);
        auto light = [&](const auto& l) {
            h.add(l.has_capture);
            h.add(l.has_capture ? l.capture_radiance[s] : l.radiance);
        };
        for (const auto& sp : spots_) light(sp);
        for (const auto& al : area_lights_) light(al);
        for (const auto& g : glow_captures_) h.add(g.base[s]);
    } else {
        auto member = [&](const auto& l, int idx) {
            if (l.layer[s] != k) return;
            h.add(idx);
            h.add(l.layer_radiance[s]);
        };
        int i = 0;
        for (const auto& sp : spots_) member(sp, i++);
        i = 0;
        for (const auto& al : area_lights_) member(al, i++);
        i = 0;
        for (const auto& g : glow_captures_) {
            if (g.layer[s] == k) { h.add(i); h.add(g.layer_rgb[s]); }
            ++i;
        }
    }
    return h.value();
}

std::size_t BridgePass::set_probe_layers(std::vector<int> layer_states,
                                         std::vector<std::uint64_t> identities) {
    std::vector<int> states;
    std::vector<std::uint64_t> ids;
    for (std::size_t k = 0; k < layer_states.size(); ++k) {
        const int st = layer_states[k];
        if (st < 0 || st >= kBridgeStates) continue;
        states.push_back(st);
        ids.push_back(k < identities.size() ? identities[k]
                                            : static_cast<std::uint64_t>(st));
    }
    // A slot whose layer changed holds another layer's capture (or one freed
    // with the old count): never sample it before its own lands.
    for (std::size_t k = 0; k < ids.size(); ++k) {
        if (k < layer_ids_.size() && layer_ids_[k] == ids[k]) continue;
        const int probe = kBridgeStates + static_cast<int>(k);
        probes_.invalidate(probe);
        if (static_cast<std::size_t>(probe) < captured_sigs_.size())
            captured_sigs_[static_cast<std::size_t>(probe)] = 0;
    }
    const std::size_t dropped = layer_states.size() - states.size();
    layer_states_ = std::move(states);
    layer_ids_ = std::move(ids);
    return dropped;
}

void BridgePass::set_glow_captures(unsigned long long model_handle,
                                   std::vector<BridgeGlowCapture> captures) {
    glow_captures_ = std::move(captures);
    glow_capture_model_ = glow_captures_.empty() ? 0 : model_handle;
}

void BridgePass::set_material_overrides(
        unsigned long long model_handle,
        std::vector<BridgeMaterialOverride> overrides) {
    std::unordered_map<int, std::pair<float, float>> next;
    for (const auto& o : overrides)
        next[o.mesh] = {o.roughness, o.metalness};
    // A signature input of every probe: a CHANGED set queues them, an
    // identical re-push (the editor re-pushes after every action, no-ops
    // included) does not. With no entries the model is moot, so it is not
    // kept (none over none hashes the same whatever handle came with it).
    overrides_ = std::move(next);
    overrides_model_ = overrides_.empty() ? 0 : model_handle;
}

void BridgePass::clear_material_overrides() {
    overrides_.clear();
    overrides_model_ = 0;
}

void BridgePass::set_sky_shadow(unsigned long long model_handle, float strength,
                                std::vector<int> excluded_meshes) {
    // Strength reaches bridge.frag alone, so it never rebuilds the maps.
    if (std::isfinite(strength)) sky_params_.x = std::clamp(strength, 0.0f, 2.0f);
    std::sort(excluded_meshes.begin(), excluded_meshes.end());
    excluded_meshes.erase(std::unique(excluded_meshes.begin(), excluded_meshes.end()),
                          excluded_meshes.end());
    // An input of the maps (update_sky_shadow compares it): a changed set
    // rebuilds them, the same set again does not. With nothing excluded the
    // model is moot, so it is not kept.
    sky_excluded_ = std::move(excluded_meshes);
    sky_excluded_model_ = sky_excluded_.empty() ? 0 : model_handle;
}

void BridgePass::clear_sky_shadow() {
    sky_params_.x = kBridgeLighting.sky_shadow_strength;
    sky_excluded_.clear();
    sky_excluded_model_ = 0;
}

std::size_t BridgePass::set_spots(std::vector<BridgeSpot> spots,
                                  unsigned long long project_model) {
    const std::size_t cap = static_cast<std::size_t>(kBridgeMaxSpots);
    const std::size_t dropped = spots.size() > cap ? spots.size() - cap : 0;
    if (dropped > 0) spots.resize(cap);
    bool projects = false;
    for (auto& sp : spots) {
        const float len = glm::length(sp.direction);
        sp.direction = (std::isfinite(len) && len > 1e-6f)
            ? sp.direction / len : glm::vec3(0.0f, 0.0f, -1.0f);
        sp.cos_outer = std::min(sp.cos_outer, sp.cos_inner);
        freeze_capture_colour(sp);
        // The projection: the ranges the lighting document accepts; anything
        // unusable makes the spot a plain one (never a NaN in the shader).
        const auto finite2 = [](glm::vec2 v) { return std::isfinite(v.x) && std::isfinite(v.y); };
        const auto finite3 = [](glm::vec3 v) {
            return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
        };
        if (sp.project_mesh >= 0 &&
            (project_model == 0 || !std::isfinite(sp.project_soft) ||
             !std::isfinite(sp.project_roll) || !finite2(sp.project_uv_min) ||
             !finite2(sp.project_uv_max) || !finite3(sp.project_u) ||
             !finite3(sp.project_v)))
            sp.project_mesh = -1;
        if (sp.project_mesh < 0) {
            // One stored form for "plain", whatever came with it.
            const BridgeSpot plain;
            sp.project_mesh = -1;
            sp.project_soft = plain.project_soft;
            sp.project_uv_min = plain.project_uv_min;
            sp.project_uv_max = plain.project_uv_max;
            sp.project_u = plain.project_u;
            sp.project_v = plain.project_v;
            sp.project_roll = plain.project_roll;
        } else {
            sp.project_soft = std::clamp(sp.project_soft, 0.0f, 1.0f);
            sp.project_roll = std::clamp(sp.project_roll, -90.0f, 90.0f);
            projects = true;
        }
    }
    // The probes hold the room lit by the spots' diffuse; the SANITISED list
    // is what probe_signature reads, so an alert change that re-pushes the
    // same list queues nothing.
    spots_ = std::move(spots);
    spot_project_model_ = projects ? project_model : 0;
    return dropped;
}

void BridgePass::set_spot_radiance(const std::vector<glm::vec3>& radiance) {
    const std::size_t n = std::min(radiance.size(), spots_.size());
    for (std::size_t i = 0; i < n; ++i) {
        const glm::vec3& r = radiance[i];
        spots_[i].radiance = (std::isfinite(r.x) && std::isfinite(r.y) && std::isfinite(r.z))
            ? r : glm::vec3(0.0f);
    }
}

std::size_t BridgePass::set_area_lights(std::vector<BridgeAreaLight> lights) {
    const std::size_t cap = static_cast<std::size_t>(kBridgeMaxAreaLights);
    const std::size_t dropped = lights.size() > cap ? lights.size() - cap : 0;
    if (dropped > 0) lights.resize(cap);
    for (auto& l : lights) freeze_capture_colour(l);
    area_lights_ = std::move(lights);   // a signature input (probe_signature)
    return dropped;
}

void BridgePass::set_area_radiance(const std::vector<glm::vec3>& radiance) {
    const std::size_t n = std::min(radiance.size(), area_lights_.size());
    for (std::size_t i = 0; i < n; ++i) {
        const glm::vec3& r = radiance[i];
        area_lights_[i].radiance = (std::isfinite(r.x) && std::isfinite(r.y) && std::isfinite(r.z))
            ? r : glm::vec3(0.0f);
    }
}

void BridgePass::set_glow(unsigned long long model_handle, std::vector<BridgeGlow> glow) {
    glow_.clear();
    for (const auto& g : glow) glow_[g.mesh] = g;
    glow_model_ = glow_.empty() ? 0 : model_handle;
}

void BridgePass::set_probe_state(int state, float dt) {
    probe_target_ = (state >= 0 && state < kBridgeStates) ? state : -1;
    fade_.update(probe_target_, dt, [this](int s) { return probe_valid(s); });
}

float BridgePass::base_weight(int state) const {
    return (state >= 0 && state < kBridgeStates) ? fade_.w[state] : 0.0f;
}

void BridgePass::set_layer_values(std::vector<float> values) {
    for (float& v : values)
        if (!std::isfinite(v)) v = 0.0f;
    layer_values_ = std::move(values);
}

int BridgePass::shown_state() const {
    return probe_target_ >= 0 ? probe_target_ : 0;
}

bool BridgePass::probe_valid(int probe) const {
    return probe >= 0 && probe < probe_count() && probes_.valid(probe);
}

bool BridgePass::probes_valid() const {
    return probe_valid(shown_state()) && brdf_lut_.texture() != 0;
}

int BridgePass::probe_captures_completed(int probe) const {
    return (probe >= 0 && probe < static_cast<int>(captures_completed_.size()))
        ? captures_completed_[static_cast<std::size_t>(probe)] : 0;
}

bool BridgePass::probe_needs_capture(int probe) const {
    if (!probe_valid(probe)) return true;
    const auto i = static_cast<std::size_t>(probe);
    return i >= captured_sigs_.size() || captured_sigs_[i] == 0 ||
           captured_sigs_[i] != probe_signature(probe);
}

bool BridgePass::probes_settled() const {
    if (!capture_requested_) return true;
    if (probes_.in_flight()) return false;
    return next_probe(shown_state(), layer_states_,
                      [this](int p) { return probe_needs_capture(p); }) < 0;
}

void BridgePass::request_probe_capture() {
    capture_requested_ = true;
    storage_failed_ = false;
    std::fill(captured_sigs_.begin(), captured_sigs_.end(), std::uint64_t{0});
    probes_.abandon();
}

void BridgePass::model_reloaded(unsigned long long handle) {
    model_boxes_.erase(handle);
    std::erase_if(mesh_boxes_, [handle](const auto& kv) { return kv.first.first == handle; });
    panels_.reload();
    request_probe_capture();
}

void BridgePass::reset_probes() {
    capture_requested_ = false;
    storage_failed_ = false;
    captured_sigs_.clear();
    probes_.shrink_to(0);   // frees every probe (and drops the one in flight)
    probes_.abandon();      // ...even with nothing allocated to free
    fade_ = ProbeFade{};
    model_boxes_.clear();
    box_handle_ = 0;
    box_min_ = glm::vec3(-1.0f);
    box_max_ = glm::vec3(1.0f);
}

bool BridgePass::sync_probe_storage() {
    const int n = probe_count();
    // Never with the array bound on unit 0: a reallocation restores the
    // caller's unit-0 binding, which would then name a deleted texture. The
    // capture block runs before render() binds anything.
    if (probes_.capacity() > n) probes_.shrink_to(n);
    if (!probes_.ensure(n)) return false;
    captured_sigs_.resize(static_cast<std::size_t>(n), 0);
    if (captures_completed_.size() < static_cast<std::size_t>(n))
        captures_completed_.resize(static_cast<std::size_t>(n), 0);
    return true;
}

void BridgePass::swap_inputs(ProbeInputs& in) {
    std::swap(spots_, in.spots);
    std::swap(spot_project_model_, in.spot_project_model);
    std::swap(area_lights_, in.areas);
    std::swap(glow_capture_model_, in.glow_capture_model);
    std::swap(glow_captures_, in.glow_captures);
    std::swap(overrides_model_, in.overrides_model);
    std::swap(overrides_, in.overrides);
    std::swap(scales_, in.scales);
    std::swap(tints_, in.tints);
    std::swap(layer_states_, in.layer_states);
    std::swap(probe_origin_, in.origin);
    std::swap(capture_ambient_, in.ambient);
}

void BridgePass::begin_probe(int probe) {
    snapshot_ = ProbeInputs{spots_, area_lights_, glow_capture_model_, glow_captures_,
                            overrides_model_, overrides_, scales_, layer_states_,
                            probe_origin_, capture_ambient_, spot_project_model_,
                            tints_};
    snapshot_sig_ = probe_signature(probe);
    probes_.begin(probe);
}

void BridgePass::step_probe(const scenegraph::World& world, Pipeline& pipeline,
                            const ModelLookup& lookup, const Lighting& lighting) {
    const int probe = probes_.in_flight_slot();
    if (probe < 0) return;
    // The snapshot is the live input set for the duration of the step, so
    // the re-entered render() (and probe_scale) read it; swapped back out
    // on every exit.
    struct Swapped {
        BridgePass& p;
        explicit Swapped(BridgePass& pass) : p(pass) { p.swap_inputs(p.snapshot_); }
        ~Swapped() { p.swap_inputs(p.snapshot_); }
    };
    bool done = false;
    {
        Swapped swapped(*this);
        Lighting snap = lighting;
        snap.ambient = capture_ambient_;
        done = probes_.step(probe_origin_, [&](const scenegraph::Camera& face_cam) {
            draw_probe_face(probe, face_cam, world, pipeline, lookup, snap);
        });
    }
    if (!done) return;
    const auto i = static_cast<std::size_t>(probe);
    if (i < captured_sigs_.size()) captured_sigs_[i] = snapshot_sig_;
    if (i < captures_completed_.size()) ++captures_completed_[i];
}

void BridgePass::run_capture_steps(const scenegraph::World& world, Pipeline& pipeline,
                                   const ModelLookup& lookup, const Lighting& lighting) {
    if (storage_failed_) return;
    if (!brdf_lut_.ensure() || !sync_probe_storage()) {
        // One report per request: without a context (or with an incomplete
        // target) the probes stay invalid and u_probe_entries stays 0 rather
        // than retrying every frame.
        storage_failed_ = true;
        std::fprintf(stderr, "[bridge] reflection probes: GL targets unavailable; "
                             "no capture\n");
        return;
    }
    // 0 = unlimited (test seam), bounded anyway: inside one render() the
    // inputs cannot change, so the queue drains in at most the rest of the
    // probe in flight plus one capture of every probe.
    const int budget = steps_per_frame_ > 0
        ? steps_per_frame_ : (probe_count() + 1) * probes_.steps_per_probe();
    auto needs = [this](int p) { return probe_needs_capture(p); };
    for (int i = 0; i < budget; ++i) {
        if (!probes_.in_flight()) {
            const int next = next_probe(shown_state(), layer_states_, needs);
            if (next < 0) break;
            begin_probe(next);
            if (!probes_.in_flight()) break;   // never: storage is synced
        }
        DAUNTLESS_FRAME_SCOPE("bridge.probe_capture");
        step_probe(world, pipeline, lookup, lighting);
    }
}

void BridgePass::draw_probe_face(int probe, const scenegraph::Camera& face_cam,
                                 const scenegraph::World& world, Pipeline& pipeline,
                                 const ModelLookup& lookup, const Lighting& lighting) {
    struct CaptureFlag {
        bool& f;
        explicit CaptureFlag(bool& flag) : f(flag) { f = true; }
        ~CaptureFlag() { f = false; }
    };
    // A base is lit by the state's ambient (the unscaled bridge ambient x its
    // probe scale x its probe tint); a layer by its members alone.
    Lighting scaled = lighting;
    scaled.ambient = probe >= kBridgeStates
        ? glm::vec3(0.0f)
        : lighting.ambient * probe_scale(probe) * probe_tint(probe);
    capture_probe_ = probe;
    CaptureFlag flag(capture_pass_);
    render(world, face_cam, pipeline, lookup, scaled, scenegraph::Pass::Bridge, 0);
}

void BridgePass::capture_probe_now(int probe, const scenegraph::World& world,
                                   Pipeline& pipeline, const ModelLookup& lookup,
                                   const Lighting& lighting) {
    if (probe < 0 || probe >= probe_count()) return;
    if (!sync_probe_storage()) {
        std::fprintf(stderr, "[bridge] reflection probe array: GL targets unavailable; "
                             "no capture\n");
        return;
    }
    capture_ambient_ = lighting.ambient;
    begin_probe(probe);
    for (int i = 0; i < probes_.steps_per_probe() && probes_.in_flight(); ++i)
        step_probe(world, pipeline, lookup, lighting);
}

bool BridgePass::read_probe(int probe, int mip, std::vector<glm::vec3>& rgb) const {
    rgb.clear();
    if (probe < 0 || probe >= probes_.capacity() || !probes_.valid(probe) ||
        mip < 0 || mip >= kBridgeProbeMips || probes_.texture() == 0)
        return false;
    const int n = std::max(1, kBridgeProbeFace >> mip);
    GLint prev_read = 0, prev_pack = 4;
    glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &prev_read);
    glGetIntegerv(GL_PACK_ALIGNMENT, &prev_pack);
    GLuint fbo = 0;
    glGenFramebuffers(1, &fbo);
    glBindFramebuffer(GL_READ_FRAMEBUFFER, fbo);
    glPixelStorei(GL_PACK_ALIGNMENT, 4);
    std::vector<float> px(static_cast<std::size_t>(n) * n * 4);
    rgb.reserve(static_cast<std::size_t>(6) * n * n);
    bool ok = true;
    for (int face = 0; face < 6 && ok; ++face) {
        glFramebufferTextureLayer(GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0,
                                  probes_.texture(), mip,
                                  probes_.layer_of(probe) * 6 + face);
        glReadBuffer(GL_COLOR_ATTACHMENT0);
        ok = glCheckFramebufferStatus(GL_READ_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
        if (!ok) break;
        glReadPixels(0, 0, n, n, GL_RGBA, GL_FLOAT, px.data());
        for (std::size_t i = 0; i < static_cast<std::size_t>(n) * n; ++i)
            rgb.emplace_back(px[i * 4], px[i * 4 + 1], px[i * 4 + 2]);
    }
    glBindFramebuffer(GL_READ_FRAMEBUFFER, static_cast<GLuint>(prev_read));
    glDeleteFramebuffers(1, &fbo);
    glPixelStorei(GL_PACK_ALIGNMENT, prev_pack);
    if (!ok) rgb.clear();
    return ok;
}

const BridgePass::Aabb& BridgePass::model_box(unsigned long long handle,
                                              const assets::Model& m) {
    if (auto it = model_boxes_.find(handle); it != model_boxes_.end())
        return it->second;
    Aabb box;
    box.min = glm::vec3(std::numeric_limits<float>::max());
    box.max = glm::vec3(std::numeric_limits<float>::lowest());
    // Rest pose: the node worlds with an identity instance world and no
    // animated overrides.
    const std::vector<glm::mat4> node_worlds =
        compose_node_worlds(m, glm::mat4(1.0f), {});
    for (std::size_t i = 0; i < m.nodes.size() && i < node_worlds.size(); ++i) {
        for (int mesh_idx : m.nodes[i].meshes) {
            if (mesh_idx < 0 || mesh_idx >= static_cast<int>(m.meshes.size())) continue;
            const auto& cpu = m.meshes[static_cast<std::size_t>(mesh_idx)].cpu_data();
            if (!cpu) continue;
            for (const auto& v : cpu->vertices) {
                const glm::vec3 p = glm::vec3(node_worlds[i] * glm::vec4(v.position, 1.0f));
                box.min = glm::min(box.min, p);
                box.max = glm::max(box.max, p);
                box.valid = true;
            }
        }
    }
    return model_boxes_.emplace(handle, box).first->second;
}

const BridgePass::Aabb& BridgePass::mesh_box(unsigned long long handle,
                                             const assets::Model& m, int mesh_idx) {
    const auto key = std::make_pair(handle, mesh_idx);
    if (auto it = mesh_boxes_.find(key); it != mesh_boxes_.end()) return it->second;
    Aabb box;
    box.min = glm::vec3(std::numeric_limits<float>::max());
    box.max = glm::vec3(std::numeric_limits<float>::lowest());
    if (mesh_idx >= 0 && mesh_idx < static_cast<int>(m.meshes.size())) {
        if (const auto& cpu = m.meshes[static_cast<std::size_t>(mesh_idx)].cpu_data()) {
            for (const auto& v : cpu->vertices) {
                box.min = glm::min(box.min, v.position);
                box.max = glm::max(box.max, v.position);
                box.valid = true;
            }
        }
    }
    return mesh_boxes_.emplace(key, box).first->second;
}

bool BridgePass::update_box(const scenegraph::World& world,
                            const ModelLookup& lookup) {
    // The bridge model: the static main-bridge instance with the most meshes
    // (the shell, ~145 shapes, never the one-mesh viewscreen or a prop).
    const scenegraph::Instance* best = nullptr;
    const assets::Model* best_model = nullptr;
    world.for_each_visible_in_pass(scenegraph::Pass::Bridge,
        [&](const scenegraph::Instance& inst) {
            const assets::Model* m = lookup(inst.model_handle);
            if (!m || !m->skeleton.bones.empty()) return;
            if (!best_model || m->meshes.size() > best_model->meshes.size()) {
                best = &inst;
                best_model = m;
            }
        });
    if (!best) return false;   // nothing drawn: keep the last box
    if (best->model_handle != box_handle_) {
        // A different bridge: every probe (and the one in flight) holds the
        // old room. Free them all and zero the base weights, so nothing is
        // reflected until the new room's shown base lands (then it snaps).
        // Nothing is bound yet: this runs before render() binds a unit.
        if (box_handle_ != 0) {
            probes_.shrink_to(0);
            probes_.abandon();
            fade_ = ProbeFade{};
        }
        box_handle_ = best->model_handle;
    }
    box_world_ = best->world;
    const Aabb& local = model_box(best->model_handle, *best_model);
    if (!local.valid) {
        // No CPU geometry to bound: a box far beyond the room, so the
        // projection degenerates to the plain reflection direction.
        box_min_ = probe_origin_ - glm::vec3(1.0e5f);
        box_max_ = probe_origin_ + glm::vec3(1.0e5f);
        return true;
    }
    glm::vec3 mn(std::numeric_limits<float>::max());
    glm::vec3 mx(std::numeric_limits<float>::lowest());
    for (int c = 0; c < 8; ++c) {
        const glm::vec3 corner((c & 1) ? local.max.x : local.min.x,
                               (c & 2) ? local.max.y : local.min.y,
                               (c & 4) ? local.max.z : local.min.z);
        const glm::vec3 p = glm::vec3(best->world * glm::vec4(corner, 1.0f));
        mn = glm::min(mn, p);
        mx = glm::max(mx, p);
    }
    box_min_ = mn;
    box_max_ = mx;
    return true;
}

// The static set's furniture as a height map from straight above, for
// bridge.frag's overhead shadow (spec
// docs/superpowers/specs/2026-12-16-bridge-overhead-shadow-design.md §5.1;
// the maths is renderer/bridge_sky_shadow.h). The ceiling is measured, not
// guessed, in three depth renders that share one top-down footprint:
//   1. floor:   looking up from under the room, the lowest surface;
//   2. ceiling: looking up again, skipping everything within head clearance
//               of that floor, so the first surface overhead;
//   3. shadow:  looking down, skipping everything at or above that ceiling.
// Built once, and again only when an input changes (spec §5.2): the bridge
// model, its world transform, its box, the seated eye, any static instance
// the maps draw (its model or its world), the set of meshes that cast no
// shadow, or a reload (invalidate_sky_shadow). A bridge with no real box gets
// no shadow. Every piece of GL state changed here is put back.
void BridgePass::update_sky_shadow(const scenegraph::World& world,
                                   const ModelLookup& lookup) {
    if (!sky_box_usable(box_min_, box_max_)) {
        sky_valid_ = false;   // the maps are kept, unread, for the next real box
        return;
    }
    // Every static instance the maps draw, in walk order (the same filter as
    // walk_bridge_meshes): a prop that appears, goes or moves rebuilds.
    Fnv1a statics;
    world.for_each_visible_in_pass(scenegraph::Pass::Bridge,
        [&](const scenegraph::Instance& inst) {
            const assets::Model* m = lookup(inst.model_handle);
            if (!m || !m->skeleton.bones.empty()) return;
            statics.add(inst.model_handle);
            statics.add(inst.world);
        });
    // (An empty excluded set, the usual case, copies without allocating.)
    const SkyInputs inputs{box_handle_, box_world_, box_min_, box_max_, probe_origin_,
                           statics.value(), sky_excluded_model_, sky_excluded_};
    if (sky_valid_ && !sky_dirty_ && inputs == sky_built_) return;
    GLint prev_tex0 = 0, prev_active = 0, prev_program = 0, prev_vao = 0, prev_depth_func = 0;
    GLboolean prev_depth_mask = GL_TRUE;
    GLdouble prev_clear_depth = 1.0;
    glGetIntegerv(GL_ACTIVE_TEXTURE, &prev_active);
    glActiveTexture(GL_TEXTURE0);
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &prev_tex0);
    glGetIntegerv(GL_CURRENT_PROGRAM, &prev_program);
    glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &prev_vao);
    glGetIntegerv(GL_DEPTH_FUNC, &prev_depth_func);
    glGetBooleanv(GL_DEPTH_WRITEMASK, &prev_depth_mask);
    glGetDoublev(GL_DEPTH_CLEAR_VALUE, &prev_clear_depth);
    const GLboolean prev_depth_test = glIsEnabled(GL_DEPTH_TEST);
    const GLboolean prev_blend = glIsEnabled(GL_BLEND);
    const GLboolean prev_cull = glIsEnabled(GL_CULL_FACE);
    constexpr int kSize = kBridgeLighting.sky_shadow_map_size;
    if (!sky_shader_) {
        sky_shader_ = std::make_unique<Shader>(
            "#version 410 core\n"
            "layout(location = 0) in vec3 a_position;\n"
            "uniform mat4 u_model;\n"
            "uniform mat4 u_vp;\n"
            "out float v_z;\n"
            "void main() {\n"
            "    vec4 w = u_model * vec4(a_position, 1.0);\n"
            "    v_z = w.z;\n"
            "    gl_Position = u_vp * w;\n"
            "}\n",
            "#version 410 core\n"
            "in float v_z;\n"
            "uniform int u_mode;          // 0 floor, 1 ceiling, 2 shadow\n"
            "uniform sampler2D u_ref;     // 1: the floor map; 2: the ceiling map\n"
            "uniform float u_zb;          // height of depth 0 in an upward map\n"
            "uniform float u_range;\n"
            "uniform float u_clear;       // 1: head clearance; 2: ceiling margin\n"
            "void main() {\n"
            "    if (u_mode == 0) return;\n"
            "    float d = texture(u_ref, gl_FragCoord.xy / float(textureSize(u_ref, 0).x)).r;\n"
            "    float h = u_zb + d * u_range;\n"
            "    if (u_mode == 1 && v_z < h + u_clear) discard;\n"
            "    if (u_mode == 2 && d < 1.0 && v_z > h - u_clear) discard;\n"
            "}\n");
        for (std::uint32_t* t : {&sky_floor_tex_, &sky_ceil_tex_, &sky_tex_}) {
            glGenTextures(1, t);
            glBindTexture(GL_TEXTURE_2D, *t);
            glTexImage2D(GL_TEXTURE_2D, 0, GL_DEPTH_COMPONENT32F, kSize, kSize, 0,
                         GL_DEPTH_COMPONENT, GL_FLOAT, nullptr);
            const GLint filter = t == &sky_tex_ ? GL_LINEAR : GL_NEAREST;
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, filter);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, filter);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_BORDER);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_BORDER);
            const float open[4] = {1.0f, 1.0f, 1.0f, 1.0f};
            glTexParameterfv(GL_TEXTURE_2D, GL_TEXTURE_BORDER_COLOR, open);
        }
        glBindTexture(GL_TEXTURE_2D, 0);
        glGenFramebuffers(1, &sky_fbo_);
    }
    const glm::vec3 half = glm::max(0.5f * (box_max_ - box_min_), glm::vec3(1.0f));
    const float zb = box_min_.z - 1.0f, zt = box_max_.z + 1.0f;
    const float range = zt - zb;
    // One footprint for all three maps: x, y to -1..1 over the box; depth
    // 0..1 rising with height (up) or falling with it (down).
    const glm::mat4 up_vp = sky_top_down(box_min_, box_max_, true);
    sky_vp_ = sky_top_down(box_min_, box_max_, false);
    sky_range_ = range;
    sky_scale_ = glm::vec2(0.5f / half.x, 0.5f / half.y);

    GLint prev_fbo = 0, vp[4] = {0, 0, 0, 0};
    glGetIntegerv(GL_FRAMEBUFFER_BINDING, &prev_fbo);
    glGetIntegerv(GL_VIEWPORT, vp);
    glBindFramebuffer(GL_FRAMEBUFFER, sky_fbo_);
    glDrawBuffer(GL_NONE);
    glReadBuffer(GL_NONE);
    glViewport(0, 0, kSize, kSize);
    glEnable(GL_DEPTH_TEST);
    glDepthFunc(GL_LESS);
    glDepthMask(GL_TRUE);
    glDisable(GL_BLEND);
    glDisable(GL_CULL_FACE);
    glClearDepth(1.0);
    sky_shader_->use();
    sky_shader_->set_int("u_ref", 0);
    sky_shader_->set_float("u_zb", zb);
    sky_shader_->set_float("u_range", range);
    glActiveTexture(GL_TEXTURE0);
    auto draw_pass = [&](std::uint32_t target, int mode, const glm::mat4& m,
                         std::uint32_t ref, float clear) {
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_TEXTURE_2D, target, 0);
        glClear(GL_DEPTH_BUFFER_BIT);
        glBindTexture(GL_TEXTURE_2D, ref);
        sky_shader_->set_int("u_mode", mode);
        sky_shader_->set_mat4("u_vp", m);
        sky_shader_->set_float("u_clear", clear);
        walk_bridge_meshes(world, lookup, scenegraph::Pass::Bridge, 0,
            [&](const assets::Model& m, const assets::Mesh& mesh, const assets::Material& mat,
                const glm::mat4& w, unsigned long long mh) {
                if (mat.blend_enabled) return;
                // "Casts no shadow": left out of the shadow map only. It
                // still counts when the floor and the ceiling are measured.
                // An index outside the model's meshes matches nothing.
                if (mode == 2 && sky_excluded_model_ != 0 && mh == sky_excluded_model_ &&
                    std::binary_search(sky_excluded_.begin(), sky_excluded_.end(),
                                       static_cast<int>(&mesh - m.meshes.data())))
                    return;
                sky_shader_->set_mat4("u_model", w);
                glBindVertexArray(mesh.vao());
                glDrawElements(GL_TRIANGLES, mesh.index_count(), GL_UNSIGNED_INT, nullptr);
            });
    };
    draw_pass(sky_floor_tex_, 0, up_vp, 0, 0.0f);
    // Head clearance from the seated eye's height over the floor under it
    // (read from the floor map); sky_head_clearance holds the rule.
    float floor_at_eye = box_min_.z;
    {
        const glm::vec4 q = up_vp * glm::vec4(probe_origin_, 1.0f);
        const int px = std::clamp(static_cast<int>((q.x * 0.5f + 0.5f) * kSize), 0, kSize - 1);
        const int py = std::clamp(static_cast<int>((q.y * 0.5f + 0.5f) * kSize), 0, kSize - 1);
        float d = 1.0f;
        glReadPixels(px, py, 1, 1, GL_DEPTH_COMPONENT, GL_FLOAT, &d);
        if (d < 1.0f) floor_at_eye = zb + d * range;
    }
    const float clearance = sky_head_clearance(
        probe_origin_.z, floor_at_eye, range, kBridgeLighting.sky_shadow_clearance);
    sky_reach_ = clearance;
    draw_pass(sky_ceil_tex_, 1, up_vp, sky_floor_tex_, clearance);
    draw_pass(sky_tex_, 2, sky_vp_, sky_ceil_tex_,
              kBridgeLighting.sky_shadow_ceiling_margin * range);
    glBindFramebuffer(GL_FRAMEBUFFER, static_cast<GLuint>(prev_fbo));
    glViewport(vp[0], vp[1], vp[2], vp[3]);
    auto put_back = [](GLenum cap, GLboolean on) { on ? glEnable(cap) : glDisable(cap); };
    put_back(GL_DEPTH_TEST, prev_depth_test);
    put_back(GL_BLEND, prev_blend);
    put_back(GL_CULL_FACE, prev_cull);
    glDepthFunc(static_cast<GLenum>(prev_depth_func));
    glDepthMask(prev_depth_mask);
    glClearDepth(prev_clear_depth);
    glBindVertexArray(static_cast<GLuint>(prev_vao));
    glUseProgram(static_cast<GLuint>(prev_program));
    glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(prev_tex0));   // unit 0 is active
    glActiveTexture(static_cast<GLenum>(prev_active));
    sky_built_ = inputs;
    sky_dirty_ = false;
    sky_valid_ = true;
    ++sky_builds_;
}

float BridgePass::highlight_phase() const {
    // Phase in [0, 1) of the 1 Hz selection pulse. Wrapped in double before
    // the narrowing so a long-running steady_clock never loses float
    // precision in the shader's sin().
    double t = highlight_time_override_;
    if (t < 0.0) {
        t = std::chrono::duration<double>(
                std::chrono::steady_clock::now().time_since_epoch()).count();
    }
    return static_cast<float>(t - std::floor(t));
}

void BridgePass::apply_settings(const BridgeSettings& s) {
    set_alert_ambient_scale(s.alert_ambient_scale);
    set_alert_ambient_tint(s.alert_ambient_tint);
    set_alert_level(s.alert_level);
    set_ao_settings(ao_settings_for(s.quality));
    set_ao_tuning(s.ao_tuning);
    set_debug_view(static_cast<BridgeDebugView>(s.debug_view));
    set_highlight(s.highlight_model, s.highlight_selected, s.highlight_hover);
    set_probe_origin(s.probe_origin);
    set_probe_scales(s.probe_scales);
    set_probe_tints(s.probe_tints);
    set_wall_time(s.wall_time);
    set_viewscreen_model(s.viewscreen_model);
    set_viewscreen_off_texture(s.viewscreen_off_texture);
    set_viewscreen_brightness(s.viewscreen_brightness);
    set_pbr_enabled(s.pbr_enabled);
}

}  // namespace renderer
