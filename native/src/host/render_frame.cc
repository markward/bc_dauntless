// native/src/host/render_frame.cc -- render_packet: see render_frame.h.
//
// The draw body of frame() (render-thread spec 6.3), with its passes, order
// and profiler scopes as frame() had them. It runs inside hand_over
// (publish.cc) on the render timer, and the present is hand_over's.
// It reads the frame packet and RenderContext only: no host header but its
// own, no host global (CTest RenderFrameIsolation.*). Settings come from
// pkt.settings; the dauntless_* toggles answer from it too while the draw
// runs (renderer::ScopedDrawSettings).
#include "render_frame.h"

#include <cassert>
#include <chrono>
#include <cstdio>
#include <exception>
#include <functional>
#include <limits>
#include <optional>
#include <string>
#include <vector>

#include <glad/glad.h>
#include <glm/glm.hpp>

#include <renderer/asset_path.h>
#include <renderer/backdrop_pass.h>
#include <renderer/breach_debris.h>
#include <renderer/breach_venting.h>
#include <renderer/far_pass.h>
#include <renderer/frame_timer.h>
#include <renderer/gl_caps.h>
#include <renderer/hull_interior_policy.h>
#include <renderer/letterbox_pass.h>
#include <renderer/motion_blur_shutter.h>
#include <renderer/motion_blur_skip.h>
#include <renderer/nebula_atmosphere.h>
#include <renderer/render_origin.h>
#include <renderer/rock_speck.h>
#include <renderer/scene_settings.h>
#include <renderer/shadow_light.h>
#include <renderer/system_nebula_pass.h>
#include <renderer/thread_role.h>
#include <renderer/viewscreen_rtt_size.h>

#ifdef DAUNTLESS_ENABLE_CEF
#include <ui_cef/cef_lifecycle.h>
#endif

// The frame.cc toggles the draw reads here (renderer/scene_settings.h): they
// answer from pkt.settings.toggles while ScopedDrawSettings is installed.
namespace dauntless_hdr { bool enabled(); }
namespace dauntless_hdr_lens_flare { bool enabled(); float strength_scale(); }
namespace dauntless_procedural_sky { bool enabled(); float star_scale(); }
namespace dauntless_nan_debug { bool enabled(); }
namespace dauntless_shadows { bool enabled(); }
namespace dauntless_filmic { bool enabled(); float ambient_scale(); }
namespace dauntless_motion_blur { bool enabled(); }
namespace dauntless_warp_vfx {
    float streak_intensity(); float flash_intensity(); glm::vec3 travel_dir();
}
namespace dauntless_dash_vfx { float intensity(); }
namespace dauntless_volumetric_nebulae { bool enabled(); }
namespace dauntless_nebula_lightning { bool enabled(); }
namespace dauntless_rim { bool enabled(); float strength_scale(); }

namespace dauntless::host {
namespace {

// Motion blur is normalised to this frame rate. At or above it the shutter
// scale is 1.0 and the blur is exactly as tuned; below it the blur shrinks in
// proportion, instead of growing because the frame took longer.
constexpr double kMotionBlurRefDt = 1.0 / 60.0;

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

// A far-tier / instance key (index << 32 | generation) as an InstanceId.
scenegraph::InstanceId id_of_key(std::uint64_t key) {
    return scenegraph::InstanceId{static_cast<std::uint32_t>(key >> 32),
                                  static_cast<std::uint32_t>(key & 0xffffffffu)};
}

// The requests main made through the settings since the last draw: a sky
// rebake (backdrops changed), a motion-history reset (reset_render_origin)
// and the non-finite probe's counter reset.
void apply_setting_requests(RenderContext& ctx, const renderer::SceneSettings& s) {
    if (s.sky_rebake_serial != ctx.applied_sky_serial) {
        ctx.applied_sky_serial = s.sky_rebake_serial;
        ctx.sky_dirty = true;
    }
    if (s.history_reset_serial != ctx.applied_history_serial) {
        ctx.applied_history_serial = s.history_reset_serial;
        if (ctx.dust_pass) ctx.dust_pass->reset_motion_history();
        if (ctx.nebula_volumetric_pass) ctx.nebula_volumetric_pass->reset_history();
        ctx.have_prev_viewproj = false;
    }
    if (s.nfprobe_counter_reset_serial != ctx.nfprobe.applied_reset_serial) {
        ctx.nfprobe.applied_reset_serial = s.nfprobe_counter_reset_serial;
        ctx.nfprobe.frames = 0;
        ctx.nfprobe.hits = 0;
        ctx.nfprobe.dumps = 0;
        ctx.nfprobe.last_cells.clear();
    }
}

// The packet's one-shot requests (FrameRequests), before anything draws. The
// PNG is written at the end of the draw, from the finished back buffer.
void apply_frame_requests(RenderContext& ctx, const renderer::FramePacket& pkt) {
    const renderer::FrameRequests& rq = pkt.requests;
    if (rq.nonfinite_dump) ctx.nfprobe.dump_pending = false;
    if (rq.swap_interval && ctx.window) ctx.window->set_swap_interval(*rq.swap_interval);
    if (rq.bridge_probe_capture && ctx.bridge_pass) ctx.bridge_pass->request_probe_capture();
    // A new far catalogue has new atlas paths: what failed to load before
    // may load now.
    if (pkt.rocks.far_catalogue_serial != ctx.applied_far_catalogue_serial) {
        ctx.applied_far_catalogue_serial = pkt.rocks.far_catalogue_serial;
        ctx.far_dropped.clear();
    }
}

}  // namespace

void render_packet(RenderContext& ctx, const renderer::FramePacket& pkt) {
    DAUNTLESS_ASSERT_RENDER();
    // Every dauntless_* toggle, the plating dials and the decal overrides
    // answer from the packet while this draw runs on this thread.
    renderer::ScopedDrawSettings draw_settings(&pkt.settings);
    const renderer::SceneSettings& S = pkt.settings;
    const scenegraph::World& world = pkt.world;
    // DAUNTLESS_RENDER_CHECKSUM=1 (packet_checksum.h): the records main
    // hashed at build, recomputed over the world this draw reads before it
    // draws and again on every way out of it (main runs its next tick
    // meanwhile). A difference is a write main made to something the packet
    // still shares with it. Not counted when the draw throws.
    struct ChecksumGuard {
        std::optional<dauntless::host::PacketChecksumCheck> check;
        ~ChecksumGuard() {
            if (check && std::uncaught_exceptions() == 0)
                dauntless::host::note_packet_checksum(check->finish());
        }
    } checksum_guard;
    if (pkt.checksum) checksum_guard.check.emplace(pkt, world);
    const int fw = pkt.fb_w, fh = pkt.fb_h;
    const double now = pkt.now;
    const float dt = pkt.dt;
    renderer::Pipeline& pipeline = *ctx.pipeline;

    ctx.stats = RenderStats{};
    ctx.submitter->reset_opaque_stats();
    ctx.submitter->reset_blended_stats();
    apply_setting_requests(ctx, S);
    apply_frame_requests(ctx, pkt);
    if (ctx.dust_pass) ctx.dust_pass->set_enabled(S.dust_enabled);
    if (ctx.cloak_pass) ctx.cloak_pass->set_dials(S.cloak);
    if (ctx.bridge_pass) ctx.bridge_pass->apply_settings(S.bridge);

    // Models through the packet: every one the draw touches is held there.
    const std::function<const assets::Model*(unsigned long long)> lookup =
        [&pkt](unsigned long long h) -> const assets::Model* {
            auto it = pkt.models.find(h);
            return it == pkt.models.end() ? nullptr : it->second.get();
        };

    // The cameras as drawn: the main camera takes the framebuffer's aspect
    // where the draw always set it (after the viewscreen RTT), the bridge
    // camera in the bridge pass. publish sets main's to the same aspects.
    scenegraph::Camera cam_main = pkt.camera;
    scenegraph::Camera bridge_cam = pkt.bridge_camera;

    // Route 3D scene into the HDR target. resize() is a no-op when unchanged.
    // Hologram-only mode (Ship Property Viewer open): clear to a solid colour
    // and skip the whole space scene + bridge pass, drawing just the hologram
    // and pins. The orbit camera is supplied via set_camera by the host loop.
    const bool viewer_mode = S.hologram_only_mode;

    // The same two flags prepare_frame() computed on main for its animation
    // pass and its space view (frame_prepare.cc), from the same settings:
    // the space render they imply must be the one main decided
    // (pkt.space_view), whose camera the near band was built for.
    const bool bridge_active = !viewer_mode && S.bridge_pass_enabled && ctx.bridge_pass;
    const bool viewscreen_on = bridge_active && S.viewscreen_enabled;
    {
        const renderer::SpaceView implied =
            bridge_active ? (viewscreen_on && !S.comm_source.active
                                 ? renderer::SpaceView::Viewscreen
                                 : renderer::SpaceView::None)
                          : (viewer_mode ? renderer::SpaceView::None
                                         : renderer::SpaceView::Main);
        assert(implied == pkt.space_view && "render_packet: main's space view disagrees");
        (void)implied;
    }

    // The far tier's state for this frame's builds: the packet's copy with
    // every impostor this context found unloadable dropped.
    ctx.far_state = pkt.rocks.far;
    for (const int rock : ctx.far_dropped) ctx.far_state.drop_impostor(rock);
    ctx.far_fades.clear();
    ctx.submitter->set_far_fades(&ctx.far_fades);
    struct ClearFarFades {
        renderer::FrameSubmitter* s;
        ~ClearFarFades() { s->set_far_fades(nullptr); }
    } clear_far_fades{ctx.submitter.get()};

    // Fragment lookups for the instanced rock draws: the packet's tables.
    const renderer::FragmentLookup minor_fragment =
        [&pkt](int family, int slot) -> const renderer::minors::Fragment* {
            const auto& frags = pkt.rocks.minors.fragments_of(family);
            if (slot < 0 || static_cast<std::size_t>(slot) >= frags.size()) return nullptr;
            return &frags[static_cast<std::size_t>(slot)];
        };
    const renderer::FragmentLookup near_fragment =
        [&pkt](int family, int slot) -> const renderer::minors::Fragment* {
            const auto* frags = family == renderer::rockfield::kNearSmallFamily
                                    ? &pkt.rocks.near_small_frags
                              : family == renderer::rockfield::kNearLargeFamily
                                    ? &pkt.rocks.near_large_frags
                                    : nullptr;
            if (frags == nullptr || slot < 0 || slot >= static_cast<int>(frags->size()))
                return nullptr;
            return &(*frags)[static_cast<std::size_t>(slot)];
        };

    // ── Cubemap sky bake (static-per-system) ───────────────────────────────
    // The map-driven procedural sky is fixed per vantage; bake it once into a
    // cubemap (on first sight or when the descriptor diff flagged a change) and
    // sample it each frame instead of re-rendering 14 noise spheres. Stock-BC
    // and the unmapped-authored fallback keep the per-frame textured path.
    const bool sky_procedural = dauntless_procedural_sky::enabled();
    if (sky_procedural != ctx.sky_last_procedural) {
        ctx.sky_dirty = true;
        ctx.sky_last_procedural = sky_procedural;
    }
    const bool sky_bakeable =
        sky_procedural && renderer::backdrops_are_procedural(pkt.backdrops);
    bool sky_use_cubemap = false;
    // The one bake decision: a long lens draws the sky per frame instead.
    const bool sky_cubemap = renderer::sky_uses_cubemap(
        sky_bakeable, dauntless_procedural_sky::star_scale());
    if (sky_cubemap && ctx.backdrop_pass) {
        if (ctx.sky_dirty || !ctx.backdrop_pass->has_cubemap()) {
            DAUNTLESS_FRAME_SCOPE("sky.bake");
            ctx.backdrop_pass->bake(pkt.backdrops, pipeline, static_cast<float>(now));
            ctx.sky_bake_time = static_cast<float>(now);
            ctx.sky_dirty = false;
        }
        sky_use_cubemap = ctx.backdrop_pass->has_cubemap();  // false if alloc failed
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
    // `dyn_lights` is an explicit parameter rather than a captured feed so
    // every call site has to state what it wants. The viewscreen passes
    // nullptr: emitter, torpedo and explosion lights are all suppressed on
    // that feed, leaving only the sun (a separate pass plus the directionals
    // in the lighting, neither of which is a dynamic light).
    //
    // This is a CPU saving, not a fill saving. The RTT is small (footprint-sized), but
    // select_instance_dynamic_lights runs PER INSTANCE and scores EVERY light
    // in the list, which costs the same at any resolution — and with the
    // bridge up that whole selection currently runs twice per frame.
    //
    // The near band was built on main for this camera (pkt.space_camera,
    // prepare_frame): a frame makes at most one space render.
    auto render_space_geometry = [&](const scenegraph::Camera& cam,
                                     renderer::HdrTarget* hdr,
                                     renderer::HdrMsaaTarget* msaa,
                                     float ambient_scale,
                                     const std::vector<renderer::DynamicLightDescriptor>*
                                         dyn_lights) {
        if (msaa != nullptr) msaa->bind(); else hdr->bind();
        // The drawn target's framebuffer size: the viewscreen RTT is sized
        // by main this frame (pkt.viewscreen_w/h); the main view (plain or
        // MSAA) is fw x fh.
        const bool to_viewscreen = hdr != nullptr && hdr == ctx.viewscreen_hdr.get();
        // Which hulls get rooms behind their holes in THIS render: on the
        // viewscreen only its target; the main view by distance (the default).
        {
            renderer::InteriorPolicy interior_policy;
            interior_policy.near_gu = S.interior_near_gu;
            if (to_viewscreen) {
                interior_policy.viewscreen = true;
                interior_policy.viewscreen_target = S.viewscreen_target;
            }
            ctx.submitter->set_interior_policy(interior_policy);
        }
        const float target_h = to_viewscreen ? static_cast<float>(hdr->height())
                                             : static_cast<float>(fh);
        const int target_w = to_viewscreen ? hdr->width() : fw;
        // Instance::rim_strength's 0.1 default, gated + scaled as
        // FrameSubmitter does for every opaque instance (minors + impostors).
        const float rim = dauntless_rim::enabled()
            ? 0.1f * dauntless_rim::strength_scale() : 0.0f;
        if (ctx.far_pass) ctx.far_pass->reset_counts();
        // Far tier build for THIS camera, before the hull draw: it gives each
        // flagged rock's far_fade, which space.opaque reads (dither / skip)
        // through ctx.far_fades (never written into the packet's world).
        if (S.far_enabled) {
            DAUNTLESS_FRAME_SCOPE("space.far.build");
            renderer::far::BuildInput in;
            in.view = cam.view_matrix();
            in.proj = cam.proj_matrix();
            in.viewport_h = target_h;
            in.render_origin = world.render_origin();
            in.game_time = S.decal_game_time;
            in.world_of = [&world](std::uint64_t key, glm::mat4& w) {
                const scenegraph::Instance* inst = world.get(id_of_key(key));
                // A hidden rock is unplaceable: fade 0, no impostor or speck.
                if (inst == nullptr || !inst->visible) return false;
                w = inst->world;
                return true;
            };
            renderer::far::FarField::build(ctx.far_state, in, ctx.far_out);
            // Impostor availability is one truth: a bin whose atlas cannot
            // load (loaded here, GL current, before space.opaque reads the
            // fades) drops that rock's impostor, and THIS camera rebuilds, so
            // the rock keeps its mesh instead of vanishing. The drop is
            // render-side and lasts (ctx.far_dropped), as it did on the field.
            if (ctx.far_pass) {
                bool dropped = false;
                for (const auto& bin : ctx.far_out.impostors)
                    if (!bin.items.empty() && !ctx.far_pass->has_atlas(bin.rock)) {
                        ctx.far_state.drop_impostor(bin.rock);
                        ctx.far_dropped.insert(bin.rock);
                        dropped = true;
                    }
                if (dropped) renderer::far::FarField::build(ctx.far_state, in, ctx.far_out);
            }
            for (const auto& [key, fade] : ctx.far_out.fades)
                if (world.get(id_of_key(key)) != nullptr) ctx.far_fades[key] = fade;
            for (const auto& bin : ctx.far_out.impostors)
                ctx.stats.far_impostors += static_cast<int>(bin.items.size());
        }
        {
            DAUNTLESS_FRAME_SCOPE("space.backdrop");
            if (sky_use_cubemap)
                ctx.backdrop_pass->render_cubemap(cam, pipeline);
            else
                ctx.backdrop_pass->render(pkt.backdrops, cam, pipeline,
                                          dauntless_procedural_sky::enabled(),
                                          // telephoto direct draw: freeze the sky
                                          // at its baked time so nebula drift does
                                          // not jump on a cut.
                                          (sky_bakeable && !sky_cubemap)
                                              ? ctx.sky_bake_time
                                              : static_cast<float>(now));
        }
        {
            DAUNTLESS_FRAME_SCOPE("space.suns");
            ctx.sun_pass->render(pkt.suns, cam, pipeline, now);
        }
        {
            // The hull draw. Hulls wholly outside THIS camera's frustum are
            // skipped (phase 5a, renderer/hull_cull.h; DAUNTLESS_HULL_CULL=0
            // submits every one); no distance cull. The profiler's `hulls:`
            // line shows drawn vs culled against this scope's cost.
            DAUNTLESS_FRAME_SCOPE("space.opaque");
            ctx.submitter->submit_opaque_in_pass(
                world, cam, pipeline, lookup, S.lighting,
                scenegraph::Pass::Space, S.decal_game_time,
                ambient_scale, dyn_lights, &pkt.suns, ctx.planet_detail.get());
        }
        // Minor rocks. The step culled against main's camera; this target may
        // be the bridge viewscreen RTT (its own camera and size) -- in bridge
        // view, the ONLY space render -- so re-bin the stepped poses (the
        // packet's draw state) against the camera and height drawn with.
        ctx.minor_specks.clear();
        if (S.minors_enabled && ctx.minor_pass) {
            DAUNTLESS_FRAME_SCOPE("space.minors.draw");
            int drawn = 0;
            // With the far tier on, the sub-min_pixel_radius band becomes
            // specks (drawn below with the far specks) instead of vanishing.
            renderer::minors::MinorField::build_bins(
                pkt.rocks.minors, cam.view_matrix(), cam.proj_matrix(), target_h,
                ctx.minor_target_bins, &drawn, S.far_enabled ? &ctx.minor_specks : nullptr);
            ctx.minor_pass->render(minor_fragment, ctx.minor_target_bins, cam, pipeline,
                                   lookup, S.lighting, ambient_scale, rim);
            ctx.stats.minor_draw_calls += ctx.minor_pass->last_draw_calls();
            ctx.stats.minor_drawn += drawn;
        }
        // Near band for THIS camera: meshes through the minors' instanced
        // draw, billboards through the far impostor draw (catalogue atlases
        // FarPass already loads). Built on main (rock.near.build).
        const renderer::rockfield::NearOutput& near = pkt.rocks.near;
        if (S.far_enabled && ctx.far_pass && ctx.minor_pass && pkt.rocks.near_built) {
            DAUNTLESS_FRAME_SCOPE("rock.near.draw");
            {
                DAUNTLESS_FRAME_SCOPE("rock.near.mesh_draw");
                ctx.minor_pass->render(near_fragment, near.meshes, cam, pipeline, lookup,
                                       S.lighting, ambient_scale, rim);
            }
            ctx.stats.far_draw_calls += ctx.minor_pass->last_draw_calls();
            {
                DAUNTLESS_FRAME_SCOPE("rock.impostor.draw");
                ctx.far_pass->render_impostors(near.billboards, cam, pipeline, S.lighting,
                                               ambient_scale, rim);
            }
            // billboards_fading draw translucent in render_space_vfx (rock.fade.draw).
            // A billboard bin whose atlas cannot load is skipped by
            // render_impostors (its rock still draws in the mesh tier); the
            // field is never mutated from the draw. Count what DREW.
            ctx.stats.near_meshes += near.mesh_count;
            for (const auto& bin : near.billboards)
                if (!bin.items.empty() && ctx.far_pass->has_atlas(bin.rock))
                    ctx.stats.near_billboards += static_cast<int>(bin.items.size());
            for (const auto& bin : near.billboards_fading)
                if (!bin.items.empty() && ctx.far_pass->has_atlas(bin.rock)) {
                    ctx.stats.near_billboards += static_cast<int>(bin.items.size());
                    ctx.stats.near_fading += static_cast<int>(bin.items.size());
                }
        }
        if (S.far_enabled && ctx.far_pass) {
            DAUNTLESS_FRAME_SCOPE("space.far.impostors");
            ctx.far_pass->render_impostors(ctx.far_out.impostors, cam, pipeline, S.lighting,
                                           ambient_scale, rim);
        }
        // Hull interior under the plating tear: stencil-marks where the hull is
        // cut through and draws the deck-and-room interior there. One marking
        // draw plus one interior draw per hull that can tear; nothing
        // otherwise. Both are issued inside this scope, so the marking draw's
        // cost is part of space.hull_interior, not space.opaque.
        if (ctx.fill_cache) {
            DAUNTLESS_FRAME_SCOPE("space.hull_interior");
            ctx.submitter->submit_plating_interior(world, cam, pipeline, lookup,
                                                   ctx.fill_cache.get(), S.lighting,
                                                   ambient_scale, S.decal_game_time);
        }
        // Far + minor specks in ONE instanced draw, after every opaque writer
        // (hull, minors, impostors, hull interior) so they depth-test against all of
        // it. render_specks leaves depth test/writes on, cull on, blend off --
        // the state space.shield's submit sets up from anyway.
        if (S.far_enabled && ctx.far_pass) {
            DAUNTLESS_FRAME_SCOPE("space.far.specks");
            ctx.far_speck_staging.clear();
            ctx.far_speck_staging.insert(ctx.far_speck_staging.end(),
                                         ctx.far_out.specks.begin(), ctx.far_out.specks.end());
            ctx.far_speck_staging.insert(ctx.far_speck_staging.end(),
                                         ctx.minor_specks.begin(), ctx.minor_specks.end());
            ctx.far_pass->render_specks(ctx.far_speck_staging, cam, pipeline, S.lighting,
                                        ambient_scale, ctx.far_state.dials.speck_gain,
                                        target_w, static_cast<int>(target_h));
            ctx.stats.far_specks += static_cast<int>(ctx.far_speck_staging.size());
        }
        // Puffs: soft lit billboards, depth-tested in the MSAA pass so
        // a hull in front antialiases against them like any geometry.
        if (S.far_enabled && ctx.far_pass && S.rock_puffs_enabled) {
            DAUNTLESS_FRAME_SCOPE("rock.puffs.draw");
            const auto& puffs = pkt.rocks.puffs;
            if (puffs.version != ctx.puff_uploaded_version && puffs.instances) {
                ctx.far_pass->upload_rock_puffs(*puffs.instances);
                ctx.puff_uploaded_version = puffs.version;
            }
            const glm::vec3 offset = glm::vec3(puffs.origin_sys -
                                               (world.render_origin() + ctx.far_state.anchor));
            ctx.far_pass->render_rock_puffs(offset, puffs.dials, cam, pipeline,
                                            S.lighting, ambient_scale);
            ctx.stats.rock_puffs_drawn += ctx.far_pass->rock_puff_count();
        }
        // Speck band: one instanced draw, radius + alpha on the GPU.
        // Phase 1, after every opaque writer AND the puffs: a speck writes no
        // depth, so drawn first every puff blended over it, nearer or not.
        const auto& specks = pkt.rocks.specks;
        if (S.far_enabled && ctx.far_pass && S.rock_specks_enabled && !specks.hidden) {
            DAUNTLESS_FRAME_SCOPE("rock.specks.draw");
            if (specks.version != ctx.speck_uploaded_version && specks.instances) {
                ctx.far_pass->upload_rock_specks(*specks.instances);
                ctx.speck_uploaded_version = specks.version;
            }
            renderer::FarPass::RockSpeckDraw d;
            d.offset = glm::vec3(specks.origin_sys -
                                 (world.render_origin() + ctx.far_state.anchor));
            d.in_gu = pkt.rocks.speck_in_gu;
            d.in_fade_gu = pkt.rocks.speck_in_fade_gu;
            const auto& sd = specks.dials;
            d.out_gu = sd.out_gu;
            d.out_fade_gu = sd.out_fade_gu;
            d.keep_d0_gu = renderer::rockfield::speck_keep_d0(sd, d.in_gu, d.in_fade_gu);
            d.keep_band = sd.keep_band;
            d.keep_power = sd.keep_power;
            d.gain = sd.gain;
            ctx.far_pass->render_rock_specks(d, cam, pipeline, S.lighting, ambient_scale,
                                             ctx.far_state.dials.speck_gain,
                                             target_w, static_cast<int>(target_h));
            ctx.stats.rock_specks_drawn += ctx.far_pass->rock_speck_count();
        }
        if (ctx.far_pass) ctx.stats.far_draw_calls += ctx.far_pass->last_draw_calls();
        {
            // Blended (NiAlphaProperty) shapes, after every solid writer.
            DAUNTLESS_FRAME_SCOPE("space.blended");
            ctx.submitter->submit_blended_in_pass(
                world, cam, pipeline, lookup, S.lighting,
                scenegraph::Pass::Space, S.decal_game_time,
                ambient_scale, dyn_lights, &pkt.suns, ctx.planet_detail.get());
        }
        if (ctx.shield_pass) {
            DAUNTLESS_FRAME_SCOPE("space.shield");
            ctx.shield_pass->submit(pkt.shields, world, cam, pipeline, now, lookup);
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
        if (ctx.atmosphere_pass) {
            DAUNTLESS_FRAME_SCOPE("space.atmosphere");
            ctx.atmosphere_pass->render(world, cam, pipeline, lookup, S.lighting,
                                        pkt.suns, target.depth_texture(),
                                        target.width(), target.height());   // gl_FragCoord space
        }
        // Dust is normally skipped on the viewscreen RTT (a camera-anchored
        // cockpit smear), but the WARP STREAK lives in this pass — so during
        // warp (streak > 0) we DO render it onto the viewscreen so the bridge
        // crew see the streaks too. Safe re: the dust pass's cross-frame state
        // (prev_eye_/warp_drift_phase_): the main and viewscreen render_space
        // calls are mutually exclusive per frame (main only when !bridge_active,
        // viewscreen only when bridge_active), so the state advances exactly
        // once per frame either way, and the viewscreen reuses the main eye.
        const bool warp_streaking =
            dauntless_warp_vfx::streak_intensity() > 0.0f;
        if (ctx.dust_pass && (!for_viewscreen || warp_streaking)) {
            DAUNTLESS_FRAME_SCOPE("space.dust");
            ctx.dust_pass->render(cam, dt, pipeline, pkt.suns, pkt.dust_planets,
                                  dauntless_warp_vfx::streak_intensity(),
                                  dauntless_warp_vfx::travel_dir(),
                                  world.render_origin(),
                                  dauntless_dash_vfx::intensity(),
                                  S.dust_profile);
        }
        // Rock fade (2026-10-03): the near impostors fading in from
        // (or out to) nothing, TRANSLUCENT, built for THIS camera with the
        // near band. Here in phase 2, into the resolved
        // single-sample target against its depth (depth test on, no depth
        // writes, premultiplied). Every phase-1 writer (hull, rocks, impostors, breach, specks,
        // shields) is underneath; dust (drawn above) is attenuated where a
        // fading rock lies behind it (accepted). No MSAA (accepted). The list
        // is already sorted far to near by its build. Leaves blending off,
        // depth test/writes on.
        if (S.far_enabled && ctx.far_pass) {
            DAUNTLESS_FRAME_SCOPE("rock.fade.draw");
            ctx.far_pass->reset_counts();
            const float rim = dauntless_rim::enabled()
                ? 0.1f * dauntless_rim::strength_scale() : 0.0f;   // as render_space_geometry
            static const std::vector<renderer::far::ImpostorBin> kNoBins;
            ctx.far_pass->render_impostors_blended(
                pkt.rocks.near_built ? pkt.rocks.near.billboards_fading : kNoBins, cam,
                pipeline, S.lighting, ambient_scale, rim);
            ctx.stats.far_draw_calls += ctx.far_pass->last_draw_calls();
        }
        // System-scale nebula: follows the Volumetric Nebulae setting. With it
        // off (or no profile pushed) the legacy branch runs.
        const renderer::NebulaDrawPlan neb_plan = renderer::plan_nebula_draws(
            dauntless_volumetric_nebulae::enabled(),
            ctx.system_nebula_pass && S.system_nebula.has_profile,
            !pkt.nebulae.empty(), !pkt.nebula_wake.empty());
        if (neb_plan.system && ctx.system_nebula_pass) {
            DAUNTLESS_FRAME_SCOPE("space.system_nebula");
            const glm::mat4 inv_vp =
                glm::inverse(cam.proj_matrix() * cam.view_matrix());
            ctx.system_nebula_pass->render(
                S.system_nebula, cam, pipeline, pkt.nebulae, S.lighting,
                target.color_texture(), target.depth_texture(),
                inv_vp, cam.eye, static_cast<float>(now),
                world.render_origin());
        } else if (neb_plan.legacy) {
            DAUNTLESS_FRAME_SCOPE("space.nebula");
            if (dauntless_volumetric_nebulae::enabled() && ctx.nebula_volumetric_pass) {
                // VOLUMETRIC (Modern VFX): raymarch the fbm field, blended
                // into the HDR target, occluded by the scene depth texture.
                const glm::mat4 inv_vp =
                    glm::inverse(cam.proj_matrix() * cam.view_matrix());
                ctx.nebula_volumetric_pass->render(
                    cam, pipeline, pkt.nebulae, S.lighting,
                    target.color_texture(), target.depth_texture(),
                    inv_vp, cam.eye, static_cast<float>(now),
                    world.render_origin());
            } else if (ctx.nebula_pass) {
                ctx.nebula_pass->render(cam, pipeline, pkt.nebulae,  // V1 faithful
                                        world.render_origin());
            }
        }
        // Decoupled additive wake trail (Plan B #1) -- drawn over whichever
        // cloud branch ran, so it survives under the system nebula pass too.
        if (neb_plan.wake && ctx.nebula_wake_pass)
            ctx.nebula_wake_pass->render(cam, pipeline, pkt.nebula_wake,
                                         static_cast<float>(now));
        if (dauntless_nebula_lightning::enabled()
                && ctx.nebula_godray_pass && !pkt.nebula_godrays.empty())
            ctx.nebula_godray_pass->render(cam, pipeline, pkt.nebula_godrays,
                                           target.color_texture(),
                                           target.depth_texture());
        if (ctx.lens_flare_pass) {
            DAUNTLESS_FRAME_SCOPE("space.lens_flare");
            ctx.lens_flare_pass->render(pkt.lens_flares, cam, pipeline, vw, vh, now);
        }
        {
            DAUNTLESS_FRAME_SCOPE("space.weapons");
            if (ctx.torpedo_pass) ctx.torpedo_pass->render(pkt.torpedoes,    cam, pipeline);
            if (ctx.phaser_pass)  ctx.phaser_pass ->render(pkt.phaser_beams, cam, pipeline, pkt.draw_now);
            if (ctx.phaser_pass)  ctx.phaser_pass ->render(pkt.tractor_beams, cam, pipeline, pkt.draw_now);
            if (ctx.hit_vfx_pass) ctx.hit_vfx_pass->render(pkt.hit_vfx, world, cam, pipeline);
        }
        if (S.running_lights_enabled && ctx.running_light_pass && pkt.running_lights.size() > 0) {
            DAUNTLESS_FRAME_SCOPE("space.running_lights");
            const auto sprites = pkt.running_lights.build_sprites(
                world, S.decal_game_time, S.running_light_dials,
                cam.eye, cam.proj_matrix()[1][1], vh);
            ctx.running_light_pass->render(cam, pipeline, sprites);
        }
        if (dauntless_nebula_lightning::enabled()
                && ctx.hull_discharge_pass && !pkt.hull_discharges.empty())
            ctx.hull_discharge_pass->render(cam, pipeline, pkt.hull_discharges);
        if (ctx.shockwave_pass)
            ctx.shockwave_pass->render(cam, pkt.shockwaves, pipeline);
        if (ctx.warp_in_flash_pass)
            ctx.warp_in_flash_pass->render(cam, pkt.warp_in_flashes,
                                           S.warp_in_flash_params, pipeline);
        // Venting jets: build per-frame descriptors from active breach events
        // and append to a combined emitter list for the particle pass.
        // Never mutate the packet's emitter list in place.
        if (ctx.particle_pass) {
            DAUNTLESS_FRAME_SCOPE("space.particles");
            std::vector<renderer::ParticleEmitterDescriptor> all_emitters = pkt.particle_emitters;
            // Venting jets and debris for every instance with live breach
            // events; an instance with none builds nothing.
            world.for_each_visible_in_pass(
                scenegraph::Pass::Space,
                [&](const scenegraph::Instance& inst) {
                    if (inst.breach_events.count() == 0) return;
                    auto vent = renderer::build_venting_descriptors(
                        inst.breach_events, inst.id, S.decal_game_time,
                        inst.surface_is_rock);
                    all_emitters.insert(all_emitters.end(),
                                        vent.begin(), vent.end());
                    auto debris = renderer::build_debris_descriptors(
                        inst.breach_events, inst.id, S.decal_game_time,
                        inst.surface_is_rock);
                    all_emitters.insert(all_emitters.end(),
                                        debris.begin(), debris.end());
                });
            ctx.particle_pass->render(all_emitters, world, cam, pipeline);
        }
        // Cloak refraction: bend + chromatically disperse the scene behind each
        // cloaking hull. Runs last (the target holds the fully lit scene and is
        // still bound). Now shared by both the main view and the viewscreen RTT.
        if (ctx.cloak_pass && !pkt.cloak_ships.empty()) {
            DAUNTLESS_FRAME_SCOPE("space.cloak");
            ctx.cloak_pass->render(pkt.cloak_ships, world, cam, pipeline, lookup,
                                   static_cast<float>(now), S.lighting, ambient_scale,
                                   S.decal_game_time, world.render_origin());
        }
    };

    // ── Sun shadow map (depth-only pre-pass) ───────────────────────────────
    // Computed once per frame from the sun's POV, BEFORE any render_space call
    // (both the main view and the viewscreen RTT sample the same map). The box
    // is player-centered: there is no C++ "player ship" handle, so we use the
    // rim_eligible Space instance nearest the exterior camera's look-at point
    // (the camera target) — the same point the camera orbits the player ship —
    // as the player, and its model AABB radius (× instance scale, matching
    // get_instance_bounds) as the bound radius. compute_light_matrix clamps the
    // radius into [R_min, R_max] and pads the depth slab, so this is robust.
    //
    // OFF path: when dauntless_shadows::enabled() is false we touch no GL state
    // and only call set_active_shadow(..., false), which makes the opaque
    // pass's shadow sampling a no-op — the production render path stays
    // byte-identical.
    if (dauntless_shadows::enabled() && ctx.shadow_target) {
        // The focus: the hull nearest the camera target, its radius from the
        // per-model cache (an uncached compute_model_aabb here walked every
        // vertex of each nearer hull, every frame: ~3 ms at 17 ships, Debug).
        renderer::frame_timer().push("shadow.fit");
        const renderer::ShadowFocus sf =
            renderer::pick_shadow_focus(world, cam_main.target, lookup);
        renderer::frame_timer().pop();
        const scenegraph::Instance* player = sf.instance;
        const float player_radius_gu = sf.radius_gu;

        if (player != nullptr) {
            renderer::ShadowFitParams fp;  // defaults
            glm::vec3 light_dir = S.lighting.directional_dir_ws[0];
            renderer::ShadowLight sl = renderer::compute_light_matrix(
                glm::vec3(player->world[3]), player_radius_gu, light_dir, fp);

            DAUNTLESS_FRAME_SCOPE("shadow");
            GLint prev_fbo = 0;
            glGetIntegerv(GL_FRAMEBUFFER_BINDING, &prev_fbo);
            ctx.shadow_target->bind();   // sets the 2048² viewport
            glClear(GL_DEPTH_BUFFER_BIT);
            renderer::submit_shadow_depth(world, sl, pipeline, lookup,
                                          &ctx.stats.shadow_hull);
            glBindFramebuffer(GL_FRAMEBUFFER, static_cast<GLuint>(prev_fbo));

            renderer::set_active_shadow(sl, ctx.shadow_target->depth_texture(), true);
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
    if (ctx.planet_detail && !viewer_mode && (!bridge_active || viewscreen_on)) {
        DAUNTLESS_FRAME_SCOPE("planet_detail");
        ctx.planet_detail->update(world, cam_main, fh, lookup);
    }

    // ── Bridge Lottie panels (spec 2026-10-28-bridge-lottie-panels §6-7) ────
    // Once per frame, before ANY bridge render (the viewscreen's comm set
    // below, the main bridge later): upload the frames the worker finished
    // and queue the next ones for the panels last frame drew. Never waits on
    // a raster; a bridge with no panel files does nothing here.
    if (ctx.bridge_pass) {
        DAUNTLESS_FRAME_SCOPE("bridge_lottie");
        ctx.bridge_pass->update_panels(S.bridge.quality);
    }

    // ── Viewscreen render-to-texture (bridge view, screen on) ──────────────
    // The forward space view (the main camera is already forward-from-ship in
    // bridge mode — see host_loop._compute_camera) renders into an offscreen
    // HDR target, which the bridge pass samples onto the viewscreen instance.
    if (viewscreen_on) {
        // The bridge viewscreen re-renders the whole space scene into an
        // offscreen target. Its children appear in the report with calls=2
        // whenever the exterior view is also drawing them.
        DAUNTLESS_FRAME_SCOPE("viewscreen.rtt");
        // Sized to the viewscreen's on-screen footprint by main's sizer
        // (prepare_frame; held while it is off screen).
        const int vs_w = pkt.viewscreen_w;
        const int vs_h = pkt.viewscreen_h;
        ctx.viewscreen_hdr->resize(vs_w, vs_h);
        ctx.viewscreen_hdr->bind();
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
        if (S.comm_source.active && ctx.bridge_pass) {
            scenegraph::Camera ccam = S.comm_source.cam;
            ccam.aspect = static_cast<float>(vs_w)
                        / static_cast<float>(vs_h);
            ctx.bridge_pass->render(world, ccam, pipeline, lookup,
                                    S.bridge_lighting, scenegraph::Pass::Comm,
                                    S.comm_source.set_id);
        } else {
            // The scene feed (a chosen camera) or the forward view: main
            // picked the camera and its aspect (pkt.space_camera). The
            // viewscreen RTT is deliberately never multisampled: it is a
            // small in-world surface where edge quality barely reads.
            const scenegraph::Camera& scam = pkt.space_camera;
            const float vs_ambient = dauntless_filmic::ambient_scale();
            render_space_geometry(scam, ctx.viewscreen_hdr.get(), nullptr,
                                  vs_ambient, /*dyn_lights=*/nullptr);
            render_space_vfx(scam, /*for_viewscreen=*/true, *ctx.viewscreen_hdr,
                             vs_w, vs_h, vs_ambient);
        }
        // Static/"snow" overlay over the feed (degraded-signal hail look).
        if (S.viewscreen_static.on && ctx.viewscreen_static_pass
                && ctx.viewscreen_static_pass->has_textures()) {
            ctx.viewscreen_static_pass->render(
                pipeline.viewscreen_static_shader(),
                S.viewscreen_static.intensity, now);
        }
        // Target readout (dot + name, detail line): scene (target) feed only,
        // over the static.
        // The space passes above may have changed the viewport; restore the RTT's.
        if (!S.comm_source.active && S.scene_source.active
                && S.viewscreen_bars.visible && ctx.viewscreen_bars_pass) {
            ctx.viewscreen_hdr->bind();
            glViewport(0, 0, vs_w, vs_h);
            ctx.viewscreen_bars_pass->ensure_font(renderer::project_asset_root());
            ctx.viewscreen_bars_pass->render(
                pipeline.viewscreen_bars_shader(), S.viewscreen_bars,
                vs_w, vs_h);
        }
        ctx.bridge_pass->set_viewscreen_texture(ctx.viewscreen_hdr->color_texture());
    } else if (ctx.bridge_pass) {
        // Off -> the bridge pass falls back to the SDK's SetOffTexture image
        // (the mission loading screen), or to the NIF material if none is set.
        ctx.bridge_pass->set_viewscreen_texture(0);
    }

    // ── Main HDR target ────────────────────────────────────────────────────
    {
        DAUNTLESS_FRAME_SCOPE("hdr.clear");
        // R11F_G11F_B10F (half the bandwidth) unless the dev nonfinite probe
        // runs: it reads opaque.frag's cause code from alpha and needs
        // negatives / -Inf, which R11F drops. The MSAA twin always matches,
        // because its resolve into the HDR target is a same-format blit; a
        // toggle reallocates both at the next resize.
        const renderer::HdrColorFormat scene_fmt =
            S.nfprobe_enabled ? renderer::HdrColorFormat::Rgba16f
                              : renderer::HdrColorFormat::R11g11b10f;
        ctx.hdr_target->set_color_format(scene_fmt);
        ctx.msaa_target->set_color_format(scene_fmt);
        ctx.hdr_target->resize(fw, fh);
        ctx.hdr_target->bind();   // sets viewport to fw x fh
        if (viewer_mode) {
            glClearColor(S.hologram_bg.r, S.hologram_bg.g, S.hologram_bg.b, 1.0f);
        } else {
            glClearColor(0.05f, 0.07f, 0.10f, 1.0f);
        }
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
    }
    if (fh > 0) cam_main.aspect = static_cast<float>(fw) / static_cast<float>(fh);

    // Space scene goes to the main view only outside bridge view (in bridge
    // view it went to the RTT above, or nowhere when the screen is off — the
    // bridge pass fills the screen either way). This also retires the old
    // "wasted space render in bridge mode".
    if (!viewer_mode && !bridge_active) {
        DAUNTLESS_FRAME_SCOPE("space");
        const float ex_ambient = dauntless_filmic::ambient_scale();

        // MSAA path: the depth-writing geometry renders multisampled, then
        // resolves colour+depth into the HDR target so every VFX pass and the
        // whole post chain receive exactly the single-sample textures they
        // already expect. Nothing downstream of the resolve is aware of MSAA.
        //
        // Falls through to the stock path whenever the requested count clamps
        // to 0, or the driver refused the allocation (!valid()) — we never
        // trust RGBA16F / R11F_G11F_B10F multisample on the strength of the
        // spec alone.
        const int msaa = renderer::clamp_msaa_samples(
            S.msaa_samples, renderer::query_gl_caps());
        if (msaa >= 2) ctx.msaa_target->resize(fw, fh, msaa);
        if (msaa >= 2 && ctx.msaa_target->valid()) {
            // The multisample target is a DIFFERENT buffer from the HDR target
            // and does not inherit the clear applied to it above; without this
            // it would carry the previous frame's colour and a stale depth
            // buffer. glClearColor is still set from that block and nothing
            // between here and there touches it, so the two match by
            // construction rather than by a duplicated literal.
            ctx.msaa_target->bind();
            glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
            render_space_geometry(cam_main, nullptr, ctx.msaa_target.get(),
                                  ex_ambient, &pkt.dynamic_lights);
            ctx.msaa_target->resolve_to(*ctx.hdr_target);
            // resolve_to leaves the READ/DRAW bindings split; the VFX phase
            // re-binds the HDR target as GL_FRAMEBUFFER before it draws.
        } else {
            render_space_geometry(cam_main, ctx.hdr_target.get(), nullptr,
                                  ex_ambient, &pkt.dynamic_lights);
        }
        render_space_vfx(cam_main, /*for_viewscreen=*/false, *ctx.hdr_target,
                         fw, fh, ex_ambient);
    }

    if (S.hologram_ship.active) {
        DAUNTLESS_FRAME_SCOPE("hologram");
        if (S.spv_hull_mode) {
            // Hull-texture mode: draw just the inspected ship through the full
            // opaque path (real textures + system lighting) on the isolated
            // solid background. The space scene is skipped in viewer_mode, so
            // this single-instance draw is the only hull render.
            ctx.submitter->submit_opaque_instance(
                world, S.hologram_ship.instance, cam_main, pipeline, lookup,
                S.lighting, S.decal_game_time, &pkt.dynamic_lights);
        } else if (ctx.hologram_pass) {
            ctx.hologram_pass->render(S.hologram_ship, world, cam_main, pipeline, lookup);
        }
    }
    if (viewer_mode && S.hologram_ship.active && S.running_lights_enabled
            && ctx.running_light_pass) {
        // The viewer freezes the sim, so blink on wall-clock time. Lights are
        // forced fully on (no power-plant state in the viewer). The hologram
        // pass writes no depth: in hull mode the opaque hull did, so keep the
        // pass's depth test; otherwise test nothing (like the pins).
        static const auto t0 = std::chrono::steady_clock::now();
        const float t = std::chrono::duration<float>(
            std::chrono::steady_clock::now() - t0).count();
        const auto sprites = pkt.running_lights.build_sprites_for(
            S.hologram_ship.instance, world, t, S.running_light_dials,
            cam_main.eye, cam_main.proj_matrix()[1][1], fh, 1.0f);
        ctx.running_light_pass->render(cam_main, pipeline, sprites,
                                       /*depth_test=*/S.spv_hull_mode);
    }
    if (viewer_mode && ctx.phaser_pass && !pkt.spv_overlay_beams.empty())
        ctx.phaser_pass->render(pkt.spv_overlay_beams, cam_main, pipeline, pkt.draw_now,
                                /*depth_test=*/false);
    if (viewer_mode && ctx.debug_volume_pass && !pkt.debug_cylinders.empty())
        ctx.debug_volume_pass->render(pkt.debug_cylinders, cam_main);
    if (viewer_mode && ctx.debug_volume_pass && !pkt.debug_boxes.empty())
        ctx.debug_volume_pass->render(pkt.debug_boxes, cam_main);
    if (viewer_mode && ctx.debug_volume_pass && !pkt.debug_spheres.empty())
        ctx.debug_volume_pass->render(pkt.debug_spheres, cam_main);
    if (viewer_mode && ctx.debug_volume_pass && !pkt.debug_cones.empty())
        ctx.debug_volume_pass->render(pkt.debug_cones, cam_main);
    if (viewer_mode && ctx.gizmo_pass && S.transform_gizmo.length > 0.0f)
        ctx.gizmo_pass->render(S.transform_gizmo, cam_main);
    if (ctx.subsystem_pin_pass && !pkt.subsystem_pins.empty()) {
        DAUNTLESS_FRAME_SCOPE("pins");
        // Device-pixel ratio (framebuffer / logical window height, read by
        // main), so pins keep a constant apparent size on HiDPI/Retina.
        ctx.subsystem_pin_pass->render(pkt.subsystem_pins, cam_main, pipeline,
                                       pkt.device_scale);
    }
    if (ctx.target_reticle_pass && S.target_reticle.visible) {
        DAUNTLESS_FRAME_SCOPE("reticle");
        // Same device-pixel ratio the subsystem pins use, so the reticule
        // keeps a constant apparent size on HiDPI/Retina displays.
        ctx.target_reticle_pass->render(S.target_reticle, cam_main, pipeline,
                                        pkt.device_scale);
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
        if (fh > 0) bridge_cam.aspect = static_cast<float>(fw) / static_cast<float>(fh);
        // Warp boom flash on the bridge is confined to the viewscreen feed (the
        // surrounding interior must not flash); the main resolve-pass flash is
        // suppressed below when bridge_active. 0 when not warping.
        ctx.bridge_pass->set_viewscreen_flash(dauntless_warp_vfx::flash_intensity());
        // The alert-level ambient scale applies to the interior render only;
        // the comm-set RTT above uses the unscaled bridge lighting so the
        // viewscreen feed's brightness stays constant across alert levels.
        // UNSCALED: the pass applies the alert scale to the main view itself
        // (set_alert_ambient_scale), so its probe captures stay unscaled.
        ctx.bridge_pass->render(world, bridge_cam, pipeline, lookup, S.bridge_lighting);
    }

    // ── Non-finite probe (developer diagnostic) ────────────────────────────
    // Runs BEFORE the bloom chain, and that ordering is the whole point.
    // bloom_prefilter.frag now sanitises its input, so a NaN/Inf in the HDR
    // target leaves no trace downstream — the black rectangles it used to
    // produce are exactly what we fixed. Watching the HDR target keeps the
    // SOURCE observable after its symptom is gone. See nonfinite_probe.h.
    NonfiniteProbeState& nf = ctx.nfprobe;
    if (S.nfprobe_enabled && ctx.nonfinite_probe) {
        DAUNTLESS_FRAME_SCOPE("nfprobe");
        const auto& probe = ctx.nonfinite_probe->run(ctx.hdr_target->color_texture(), fw, fh);
        ++nf.frames;
        if (probe.any) {
            ++nf.hits;
            nf.last_cells.clear();
            constexpr int GW = renderer::NonfiniteProbe::kGridW;
            constexpr int GH = renderer::NonfiniteProbe::kGridH;
            for (int y = 0; y < GH; ++y) {
                for (int x = 0; x < GW; ++x) {
                    if (probe.grid[static_cast<std::size_t>(y) * GW + x])
                        nf.last_cells.emplace_back(x, y);
                }
            }
            // Cell coords are bottom-left origin; report the first hit in
            // pixels too, so it can be matched against what was on screen.
            const int cx = nf.last_cells.front().first;
            const int cy = nf.last_cells.front().second;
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
                nf.frames, probe.flagged_cells, GW * GH, cx, cy,
                cx * fw / GW, (cx + 1) * fw / GW,
                cy * fh / GH, (cy + 1) * fh / GH,
                code, cause);
            nf.dump_pending = !S.nfprobe_dump_dir.empty() && nf.dumps < S.nfprobe_max_dumps;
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
    // bloom and resolve read the HDR target exactly as they always did.
    std::uint32_t scene_tex = ctx.hdr_target->color_texture();
    const bool dof_on = S.dof_enabled
                        && pkt.dof.blend > 0.0f
                        && exterior
                        && ctx.dof_pass && ctx.dof_target;
    if (dof_on) {
        DAUNTLESS_FRAME_SCOPE("dof");
        ctx.dof_target->resize(fw, fh);
        ctx.dof_pass->draw(ctx.hdr_target->color_texture(),
                           ctx.hdr_target->depth_texture(),
                           ctx.dof_target->fbo(), fw, fh,
                           cam_main.near, cam_main.far,
                           pkt.dof);
        scene_tex = ctx.dof_target->color_texture();
    }

    // Compute bloom from the HDR target while the HDR FBO is still in use.
    // bloom_tex is set to the HDR color texture as a harmless dummy when HDR is
    // off — the resolve's OFF branch never samples u_bloom.
    std::uint32_t bloom_tex = scene_tex;
    if (dauntless_hdr::enabled()) {
        DAUNTLESS_FRAME_SCOPE("bloom");
        bloom_tex = ctx.bloom_pass->render(scene_tex, fw, fh);
    }

    // Resolve the HDR target, then run any active optional LDR post passes
    // (SMAA -> motion blur -> filmic) as a 2-target ping-pong, the last writing
    // the backbuffer. With none active, resolve writes straight to the
    // backbuffer (unchanged, zero-added-cost path). CEF composite + swap run
    // after this so the overlay composites on top of the resolved 3D scene.
    const bool aa_on    = S.smaa_enabled;
    const bool filmic_on = dauntless_filmic::enabled() && exterior;
    bool mblur_on  = dauntless_motion_blur::enabled() && exterior
                     && ctx.have_prev_viewproj;
    // Current-camera matrices for the blur, shared by the skip test and the
    // pass lambda below. Last frame's matrix was in last frame's render
    // space; the origin followed the camera since (render_origin.h).
    glm::mat4 mb_inv_proj{1.0f}, mb_prev{1.0f};
    glm::mat3 mb_cam_rot{1.0f};
    glm::vec3 mb_cam_pos{0.0f};
    float mb_shutter = 1.0f;
    if (mblur_on) {
        mb_inv_proj = glm::inverse(cam_main.proj_matrix());
        mb_cam_rot  = glm::mat3(glm::inverse(cam_main.view_matrix()));
        mb_cam_pos  = cam_main.eye;
        mb_prev     = renderer::render_origin::rebase_prev_viewproj(
            ctx.prev_viewproj, ctx.prev_viewproj_origin, world.render_origin());
        // Shutter: frame-rate normalised and faded out by the dash intensity
        // (renderer/motion_blur_shutter.h documents both). `dt` is the
        // wall-clock frame time prepare_frame computed.
        mb_shutter = renderer::motion_blur_shutter(
            dt, kMotionBlurRefDt, dauntless_dash_vfx::intensity());
        // Skip the pass when the reprojection moves under half a pixel.
        // prev_viewproj still updates every frame below.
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
            && exterior && ctx.lens_flare_hdr_pass) {
        DAUNTLESS_FRAME_SCOPE("lens_flare");
        lens_flare_tex = ctx.lens_flare_hdr_pass->render(
            bloom_tex, ctx.bloom_pass ? ctx.bloom_pass->coarsest_texture() : 0u,
            fw, fh);
        // additive flare intensity (0.15 -20% -10%), times the Camera
        // Realism level's scale (Medium 0.5, High 1.0).
        lens_flare_strength = 0.108f * dauntless_hdr_lens_flare::strength_scale();
    }

    if (any_post) { ctx.ldr_target->resize(fw, fh); ctx.ldr_target->bind(); }
    else { glBindFramebuffer(GL_FRAMEBUFFER, 0); glViewport(0, 0, fw, fh); }
    ctx.resolve_pass->set_hdr_enabled(dauntless_hdr::enabled());
    ctx.resolve_pass->set_lens_flare_strength(lens_flare_strength);
    // On the bridge the warp flash is confined to the viewscreen feed (applied
    // in the bridge pass); suppress it on the main resolve so the interior
    // doesn't white out. Exterior view keeps the full-screen flash.
    ctx.resolve_pass->set_warp_flash(
        bridge_active ? 0.0f : dauntless_warp_vfx::flash_intensity());
    {
        DAUNTLESS_FRAME_SCOPE("resolve");
        ctx.resolve_pass->draw(scene_tex, bloom_tex, lens_flare_tex);
    }

    if (any_post) {
        DAUNTLESS_FRAME_SCOPE("post");
        ctx.ldr_target2->resize(fw, fh);

        // Active optional passes as uniform (src_tex, dst_fbo) callables.
        std::vector<std::function<void(std::uint32_t, std::uint32_t)>> passes;
        if (aa_on)
            passes.emplace_back([&](std::uint32_t s, std::uint32_t d) {
                ctx.smaa_pass->draw(s, d, fw, fh);
            });
        if (mblur_on) {
            const glm::mat4 inv_proj = mb_inv_proj;
            const glm::mat3 cam_rot  = mb_cam_rot;
            const glm::vec3 cam_pos  = mb_cam_pos;
            const glm::mat4 prev     = mb_prev;
            const float shutter      = mb_shutter;
            renderer::MotionBlurPass* blur = ctx.motion_blur_pass.get();
            passes.emplace_back([blur, inv_proj, cam_rot, cam_pos, prev, fw, fh, shutter]
                                (std::uint32_t s, std::uint32_t d) {
                blur->draw(s, d, fw, fh, inv_proj, cam_rot, cam_pos, prev, shutter);
            });
        }
        if (filmic_on)
            passes.emplace_back([&](std::uint32_t s, std::uint32_t d) {
                ctx.filmic_pass->draw(s, d, fw, fh, static_cast<float>(now));
            });

        // resolve wrote into target[0]; ping-pong to target[1], alternating.
        renderer::LdrTarget* targets[2] = { ctx.ldr_target.get(), ctx.ldr_target2.get() };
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
        renderer::letterbox::draw(fw, fh, S.letterbox_covered);
    }

    // ── Helm -> Set Course star map ──────────────────────────────────────
    // Slot matters: AFTER the post chain has resolved into FBO 0 (so the map
    // is not tonemapped along with the scene) and BEFORE ui_cef::composite()
    // (so the modal's chrome, labels and buttons land on top of it). It draws
    // into a scissored sub-rect, leaving the live scene visible around the
    // modal, and saves/restores viewport + scissor itself.
    if (ctx.starmap_pass && S.starmap_scene.enabled) {
        DAUNTLESS_FRAME_SCOPE("starmap");
        // Bind FBO 0 explicitly, as letterbox::draw does for itself: the post
        // chain does land here, but viewer_mode skips the letterbox draw, so
        // this slot must not inherit its framebuffer from a neighbour.
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        ctx.starmap_pass->render(S.starmap_scene, S.starmap_camera, pipeline,
                                 pkt.device_scale);
    }

    // Cache this exterior frame's view-projection for next frame's motion blur.
    // Non-exterior frames invalidate it so re-entering the exterior view skips
    // one frame of blur instead of smearing across the transition.
    if (exterior) {
        ctx.prev_viewproj = cam_main.proj_matrix() * cam_main.view_matrix();
        ctx.prev_viewproj_origin = world.render_origin();
        ctx.have_prev_viewproj = true;
    } else {
        ctx.have_prev_viewproj = false;
    }

#ifdef DAUNTLESS_ENABLE_CEF
    {
        // The packet's CEF frame: the bitmap main took after its pump, held
        // until hand_over releases it. By default (`on_paint`) the composite
        // uploads only a frame CEF repainted, and then only the rects painted
        // since the previous packet (cef_dirty_rects.h; a size change or a
        // mostly-dirty surface uploads whole). No PBO.
        // DAUNTLESS_CEF_UPLOAD=always restores the old whole-surface upload
        // every frame (~14.7 MB of glTexSubImage2D at 2560x1440 BGRA). Upload
        // and draw are timed separately (docs/reference/engine/
        // perf-register.md, A-1 and P-10).
        DAUNTLESS_FRAME_SCOPE("cef.composite");
        {
            DAUNTLESS_FRAME_SCOPE("cef.upload");
            dauntless::ui_cef::composite_upload(pkt.cef);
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
    if (nf.dump_pending) {
        nf.dump_pending = false;
        char name[128];
        std::snprintf(name, sizeof(name), "/nonfinite_%04d_frame%lld.png",
                      nf.dumps, nf.frames);
        const std::string path = S.nfprobe_dump_dir + name;
        if (dauntless::dump_default_framebuffer_png(path, fw, fh)) {
            ++nf.dumps;
            std::fprintf(stderr, "[nonfinite] wrote %s\n", path.c_str());
            if (nf.dumps >= S.nfprobe_max_dumps) {
                std::fprintf(stderr,
                    "[nonfinite] dump cap (%d) reached; still counting hits\n",
                    S.nfprobe_max_dumps);
            }
        } else {
            std::fprintf(stderr, "[nonfinite] FAILED to write %s\n", path.c_str());
        }
    }

    // A requested frame PNG (request_frame_png): the finished frame, overlay
    // included, read from the back buffer before the swap makes it undefined.
    if (pkt.requests.png_path) {
        const std::string& path = *pkt.requests.png_path;
        if (dauntless::dump_default_framebuffer_png(path, fw, fh))
            std::fprintf(stderr, "[frame-png] wrote %s (%dx%d)\n", path.c_str(), fw, fh);
        else
            std::fprintf(stderr, "[frame-png] FAILED to write %s\n", path.c_str());
    }

    // What main mirrors once this packet retires (RenderStats).
    ctx.stats.opaque_hull = ctx.submitter->opaque_stats();
    ctx.stats.planet_detail_target =
        ctx.planet_detail ? ctx.planet_detail->target() : std::nullopt;
}

}  // namespace dauntless::host
