// native/src/host/vfx_bindings.h
//
// The VFX tables' Python surface and their render feeds (native App layer
// Stage 9+10 Task D2; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §7.2 D2). The tables are vfx_tables.h's; this file
// owns the ONE process-wide instance of each and binds it into
// _dauntless_host, where engine/appc/{hit_vfx,shockwaves,warp_in_flash,
// explosion_lights,camera_shake}.py take their functions (names kept).
//
//   hit_vfx_spawn / _update_ages / _reset / _configure / _rows
//   shockwaves_spawn / _advance / _reset / _rows
//   warp_in_flash_spawn / _advance / _reset / _rows / _spawned_count /
//     _set_params / _params
//   explosion_lights_register / _register_at / _advance / _reset / _rows /
//     _render_rows / _configure / _set_tuning / _test_set_age (TEST-ONLY)
//   camera_shake_apply_kick / _update / _perturb / _reset / _energy /
//     _state / _enabled / _set_enabled / _configure
//   vfx_feed(ctx)          the hit-VFX, shockwave and warp-in flash feeds
//                          (and the dial look) pushed into the renderer's
//                          lists: host_loop's deleted _build_* builders.
//                          ctx {"view": Set handle or -1, "origin": (x, y,
//                          z)}; the frames are the Set rows'.
//                          Returns {skip reason: n} for this call.
//   vfx_take_explosion_skips()  {skip reason: n} the explosion-light builds
//                          (combat_torpedo_feed's) counted since the last
//                          take, zeroed
//   vfx_feeds_debug(ctx=None) TEST-ONLY: the four feeds as the deleted
//                          builders' dicts, in doubles (the R10 observer);
//                          no ctx: this frame's view (render_feeds.h
//                          debug_ctx)
//   hit_vfx_debug / shockwaves_debug / warp_in_flashes_debug: the lists the
//                          renderer holds, as pushed (floats widened)
//
// The explosion lights are built by combat_torpedo_feed (kernel_bindings.cc)
// through explosion_light_descriptors below and blended by
// set_dynamic_lights_budgeted. Main thread only, the GIL held.
#pragma once

#include <array>
#include <cstdint>
#include <vector>

#include <pybind11/pybind11.h>

#include "dauntless/combat/frames_table.h"
#include "renderer/frame.h"
#include "renderer/warp_in_flash_shape.h"
#include "vfx_tables.h"

namespace dauntless::host::vfx {

// Add the bindings to `m`. Throws (pybind) on failure.
void install(pybind11::module_& m);

// The explosion lights in render space as point-light descriptors (into
// `out`, cleared), as host_loop's deleted _build_explosion_light_render_data
// + set_dynamic_lights parsed them; `view` -1: none. Items the Set rows'
// frames cannot answer are counted until vfx_take_explosion_skips() takes
// them.
void explosion_light_descriptors(
    std::int64_t view, const std::array<double, 3>& origin,
    std::vector<renderer::DynamicLightDescriptor>& out);

// A feed's ctx dict ({"view", "origin"}: render_feeds.h THE FEED CONTEXT)
// as the C context; shared with the particle feed (particle_records.h).
FeedCtx feed_ctx(const pybind11::dict& ctx);

// The bindings' bodies a native caller calls directly (the VFX and torpedo
// feeds, render_feeds.h): vfx_feed(ctx) -> {skip reason: n};
// vfx_take_explosion_skips() -> {skip reason: n}, then zeroed.
pybind11::dict push_feeds(const pybind11::dict& ctx);
pybind11::dict take_explosion_skips();

// The renderer's per-frame lists the feeds fill (host_bindings.cc owns
// them; frame() reads them).
// shockwaves.spawn's table append for a C caller (Stage 9+10 Task C3):
// `set` the Set row handle (-1 None, -2 no row), the tint white.
void shockwave_spawn(const std::array<double, 3>& center, double max_radius,
                     double lifetime, std::int64_t set);

// hit_vfx.spawn's table append for a C caller (Stage 9+10 Task E1: the K2
// drain's hull flash, k2_present.h): `e` already converted as the binding
// converts (severity never SHIELD, `set` the Set row handle, -1 None, -2 no
// row). Reported to the presentation observer once appended ("hit_vfx",
// presentation_observer.h); the binding's Python calls are not.
void hit_append(const HitVfx& e);

// hit_vfx.spawn's BODY for a C caller holding Python values (OVR-1 fix
// round 2 F4d: internal_blast's exit flash, damage_queues.h): exactly the
// hit_vfx_spawn binding's body (SHIELD a no-op, the arguments converted as
// the binding converts them; throws as it raises). NOT reported to the
// presentation observer (the binding's Python calls are not either), which
// hit_append is.
void hit_spawn_body(pybind11::handle position, pybind11::handle normal,
                    pybind11::handle severity, pybind11::handle instance_id,
                    pybind11::handle body_point, pybind11::handle body_normal,
                    pybind11::handle weapon_kind, pybind11::handle spark_count,
                    pybind11::handle pset);

// camera_shake_apply_kick(damage) for a C caller (Stage 9+10 Task D5:
// HIT_PRESENT's player kick).
void camera_kick(double damage);

std::vector<renderer::HitVfxDescriptor>& sink_hit_vfx();
std::vector<renderer::ShockwaveDescriptor>& sink_shockwaves();
std::vector<renderer::WarpInFlashDescriptor>& sink_warp_in_flashes();
renderer::WarpInFlashParams& sink_warp_in_flash_params();

}  // namespace dauntless::host::vfx
