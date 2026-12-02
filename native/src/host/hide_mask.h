// native/src/host/hide_mask.h
//
// THE HIDE MASK (native App layer Stage 11+12 Task D2; spec
// docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2
// D2, ruling 11; the combined rule is OUR design, Mark's ruling 2026-11-12,
// Stage 2 spec §7).
//
// A ship hull is visible only when NO hide reason holds. The reasons are
// bits on the render roster's entries (render_roster.h Entry::hide), one per
// engine/hull_visibility.py REASONS name, in that order:
//
//   scope   the render scope (out of the viewed frame or past the draw
//           distance): PERSISTENT, written by the scene reconcile on a
//           change (_h.render_reconcile, render_reconcile.h, Stage
//           11+12 Task D3); begin_frame keeps it.
//   warp    the warp transit (every hull but the player in the viewed
//           frame while the streak runs): decided once per LIVE frame by
//           the sync (hide_warp), which also holds the decision
//           (Entry::warp_held); a FROZEN frame has no sync, and its
//           begin_frame(frozen=True) puts the held decision back, so a
//           paused transit keeps the scene hidden (ruling 11).
//   bridge  the player in bridge view; spv  the Ship Property Viewer's
//           hologram; cloak  the cloak shell owns the hull (item C sets it
//           for every engaged cloak, natively): per frame.
//
// begin_frame(frozen=False) clears every per-frame bit (warp included);
// begin_frame(frozen=True) clears nothing: it only ORs warp back from warp_held. The
// host frame calls the first at its top and the second in its frozen
// branch (host_loop._run_frame_sim), where the deleted Python re-recorded
// the warp reason from session.warp_hidden_iids.
//
// FLUSH: once a frame each entry's visibility (no bit set) is pushed to the
// renderer (instance_ops::set_visible) only when it differs from what was
// last pushed for that entry (Entry::shown): an entry that leaves the roster
// is forgotten with it. A value that is not an InstanceId (a test's int) is
// decided and recorded, never pushed (there is no instance to push to).
//
// THE CLOAK LIST (item C, render_feed_bindings.cc render_feed_cloak) is
// pushed to the cloak pass from here (push_cloak), and item D reads the
// fractions it left on the entries (Entry::cloak_engaged / cloak_frac) and
// the mask with the constant exclusion kDarkens: the running-light pass
// ignores the instance's visible flag, so every reason except cloak (the
// lights fade as 1 - frac) and spv (the hologram previews them, OUR design)
// darkens the lights. A new reason is a new bit: darkened by construction.
//
// READBACKS (R1's observer, tests/helpers/render_half_scenes.
// observe_renderer, and the unit tests): what the last flush pushed
// (hide_last_flush) and the last cloak-pass push with a serial
// (cloak_last_push), each value as pushed (the fraction the double item C
// decided). The renderer's own state: host_bindings.cc instance_visible /
// cloak_ships_current.
//
// THREADS (ruling AB-2): every writer door (begin_frame, set, warp, flush,
// clear) runs on the main thread only (store_offmain::require_main) and
// never during a released compute. No real off-main caller exists: the
// writers are the host loop's frame, the bridge and SPV hides, the cloak
// item and the scene reconcile, all main-thread.
//
// OWNS PYTHON OBJECTS: the readbacks hold the values they record. Emptied
// by reset_records (render_roster_reset: engine.host_loop.
// reset_mission_state and tests/helpers/in_flight.py IN_FLIGHT_RESETS);
// the per-entry state goes with the entries.
//
// Bindings (install):
//   hide_reasons() -> tuple[str]          the bit names, REASONS' order
//   hide_begin_frame(frozen=False)        a frame's begin (above)
//   hide_set(iid, reason, on)             one reason on every entry holding
//                                         iid (ValueError: unknown reason)
//   hide_warp(active, exempt=None)        the sync's warp decision: on for
//                                         every entry but `exempt`'s
//   hide_flush()                          the push (above)
//   hide_last_flush() -> [(iid, bool)]    the last flush's pushes, in order
//   hide_hidden_iids(exclude=()) -> frozenset  values with a bit outside
//                                         `exclude` (names)
//   hide_hidden_for(reason) -> frozenset  values with `reason`'s bit
//   hide_clear()                          the per-frame bits and the pushed
//                                         state (hull_visibility.clear)
//   cloak_last_push() -> (serial, [(iid, frac)])  the last cloak push
#pragma once

#include <cstdint>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "render_roster.h"

namespace dauntless::host::hide_mask {

// engine/hull_visibility.py REASONS, in order.
enum Bit : std::uint8_t {
    kScope = 1u << 0,
    kWarp = 1u << 1,
    kBridge = 1u << 2,
    kSpv = 1u << 3,
    kCloak = 1u << 4,
};
constexpr std::uint8_t kPerFrame = kWarp | kBridge | kSpv | kCloak;
// The reasons that darken a ship's running lights (all but cloak and spv).
constexpr std::uint8_t kDarkens =
    static_cast<std::uint8_t>(~(kCloak | kSpv) & 0x1F);

// Item C's frame: the entries the cloak shell owns (the cloak bit, their
// fraction), then `ships` (entry, frac) pushed to the cloak pass in order
// and recorded for cloak_last_push. Main thread, the GIL held.
void engage_cloak(render_roster::Entry& e, double frac);
void push_cloak(const std::vector<std::pair<render_roster::EntryRef, double>>&
                    ships);

// An entry's value changed (render_roster_set's overwrite): its state
// starts afresh.
void forget(render_roster::Entry& e);

// The readbacks (and their serial), for the resets.
void reset_records();

void install(pybind11::module_& m);

}  // namespace dauntless::host::hide_mask
