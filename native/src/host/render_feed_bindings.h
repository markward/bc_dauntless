// native/src/host/render_feed_bindings.h
//
// THE RENDER FEEDS' BINDINGS (render_feed_bindings.cc; C runtime phase
// 2 hygiene, Task 3 slice 3.12): render_feed.h, beam_feed.h,
// torpedo_feed.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace render_feed_bindings {
// combat_beam_feed, combat_feed_skip_reasons, combat_torpedo_feed,
// render_feed_set_dark, render_feed_set_dark_global,
// render_feed_clear_dark, render_feed_cloak, render_feed_running_levels,
// render_feed_ships, render_feed_interp_mode, render_feed_forget,
// render_feed_glow_forget, render_feed_ships_cached,
// render_feed_glow_register, render_feed_glow_update,
// render_feed_glow_cached, render_feed_glow_constants,
// render_feed_emitters_set, render_feed_emitters_forget,
// render_feed_emitters_clear, render_feed_emitters_cached,
// render_feed_emitter_lights, set_dynamic_lights_budgeted.
void install(pybind11::module_& m);
}  // namespace render_feed_bindings
