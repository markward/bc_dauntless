// native/src/host/render_feeds.h
//
// THE RENDER FEEDS, natively (C runtime phase 2, T20 slice 20-I1b; Ruling
// T20-6 I1-2: the sibling of kernel_drivers.h): native_combat's per-frame
// render feed drivers as ONE native call each, statement for statement
// with the Python they replaced (CC-5), on the shared session pieces of
// kernel_session.h and THE IIDS CACHE of kernel_drivers.h. native_combat
// keeps the public names bound to the bindings (CC-1: `beam_feed =
// _h.combat_beam_feed_frame`, ...), so host_loop calls them as
// `_native_combat.beam_feed(...)` and a test patches them there.
//
// THE FEED CONTEXT (native_combat's _feed_ready / _view_handle /
// _count_skips):
//   * ready: off the main thread RuntimeError (store_offmain.h; CPA-53)
//     FIRST, then require_configured (native_combat._require_live's
//     RuntimeError), engine.host_loop imported when it is not, and
//     engine.host_io._h None: the feed returns False (nothing to draw
//     into);
//   * the view: engine.systems.frames.viewing_set(), by name; None: -1; a
//     viewed set with no Set row: -1, counted "view_row";
//   * a skip: added into the feed's tally (THE TALLIES), and each reason's
//     line logged once through native_combat._log_once((feed, reason),
//     text), by name until 20-Z moves the once-table (Ruling T20-6 I1-3).
//
// THE BEAM FEED, combat_beam_feed_frame(ships, ship_instances,
// planet_instances=None) -> bool, in this order: ready (False: return
// False); `ships` as a list; native_combat.resolve_stale_part_slots(ships)
// by name (a step boundary, BEFORE the view read); engine.core.step_memo
// imported when it is not; the view; the context (k2_beams.h K2Context, on
// the beam's own sent key of THE IIDS CACHE, the view pre-set as the one
// sent, so no "view_offsets" key while the viewing set reads the same
// object again) -- "iids" when the key differs (a TrackedInstances' table,
// or {} once for None) -> "npc_shields_off" (engine.dev_combat_cheats.
// disable_npc_shields_active()) and "player" (the player's Object handle
// while that flag is on, else -1) -> a second viewing_set() read while the
// table is truthy; a plain mapping: "iids" built now, the key UNSENT after;
// "view"; "origin" = frames.render_origin(); "use_memo" = step_memo.
// active(); host_loop's PHASER_BEAM_WIDTH_MUTATOR, PHASER_BEAM_BRIGHTNESS,
// TRACTOR_BEAM_BRIGHTNESS, TRACTOR_BEAM_END_WIDTH_SCALE, each read by name
// now; "planets" (combat_k2_planets' rows); combat_beam_feed(ships, ctx)
// (or the hook "beam.feed"), on a raise the beam's key UNSENT and the
// exception re-raised; then the key committed (UNSENT for a plain
// mapping); the skips counted; one frame counted native.
//
// THE TALLIES: per feed, the frames built natively and the items skipped
// by reason since the last reset (every reason, zeros included, in the
// binding's order then the feed's own: beam_feed.h BeamSkip, then
// "view_row"); a reason the list lacks is appended (the Python dict's
// `table.get(why, 0) + n`).
//
// Bindings (install): combat_beam_feed_frame, combat_beam_feed_counts()
// ({"native": n, "skips": {reason: n}}), combat_beam_feed_reset_counts(),
// combat_beam_skip_names() (the reasons, in order). Main thread, GIL held;
// every writer checks the main thread first.
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::render_feeds {

void install(pybind11::module_& m);

}  // namespace dauntless::host::render_feeds
