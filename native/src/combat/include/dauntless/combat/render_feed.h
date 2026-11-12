#pragma once

#include <cstdint>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "dauntless/combat/mirror.h"

// The native render feed (native App layer, Stage 2; spec
// docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md
// §3). Per-ship render decisions answered from the combat Mirror, with no
// Python crossing. Each item is a line-for-line port of the Python body it
// replaces in engine/host_loop.py, which stays as the per-ship fallback;
// the frozen oracle is tests/helpers/render_feed_oracle.py, compared
// bitwise by tests/integration/test_native_render_feed_differential.py.
//
// Item C (cloak) and item D (running-light levels). A row the mirror cannot
// answer is returned in `fallback` (its iid) and the caller runs the Python
// body for that ship (our design: per ship, never the whole frame, spec §6
// call 6): a stale handle, a ship that is not a ShipClass row, an
// unrepresentable or gone subsystem ref, a subsystem of an unexpected class.
namespace dauntless::combat {

// glow_maps.is_dark, pushed from Python on every change (glow_maps.py owns
// the rule, including "re-enabling glow clears every per-object disable":
// it calls clear_objects() then). Keyed by Object row handle; a handle's
// generation makes a stale entry never match a reused row.
class DarkState {
public:
    void set(int64_t object, bool dark);
    void set_global(bool dark) { global_ = dark; }
    void clear_objects() { objects_.clear(); }
    bool is_dark(int64_t object) const {
        return global_ || objects_.count(object) != 0;
    }

private:
    bool global_ = false;
    std::unordered_set<int64_t> objects_;
};

DarkState& dark_state();

// light_emitters.emitter_flicker(now, phase), bit for bit.
double emitter_flicker(double now, double phase);

// CloakingSubsystem.GetTransitionFraction on a cloak row.
double cloak_transition_fraction(const SubsystemRow& cloak);

// ── Item C: cloak visibility ─────────────────────────────────────────────
struct CloakRow {
    int64_t ship;  // Object row handle
    int64_t iid;
};

struct CloakOut {
    // (iid, frac) for set_cloak_ships, in row order.
    std::vector<std::pair<int64_t, double>> push;
    // iids whose hull the cloak hides this frame (hull_visibility "cloak").
    std::vector<int64_t> hide;
    std::vector<int64_t> fallback;
};

// host_loop._push_cloak_refraction's per-ship decision. `player` is the
// player's Object handle or -1. Appends to `out`.
void render_feed_cloak(const Mirror& m, const std::vector<CloakRow>& rows,
                       int64_t player, CloakOut& out);

// ── Item D: running-light levels ─────────────────────────────────────────
struct RunningRow {
    int64_t ship;  // Object row handle
    int64_t iid;
    double phase;
};

// running_lights.level_for per row, with the cloak fraction taken from
// `cloak_fracs` (iid -> this frame's GetTransitionFraction, as the cloak
// item computed it; absent = 0.0). Appends (iid, level) to `levels`.
void render_feed_running_levels(
    const Mirror& m, const DarkState& dark, const std::vector<RunningRow>& rows,
    const std::unordered_map<int64_t, double>& cloak_fracs, double now,
    std::vector<std::pair<int64_t, double>>& levels,
    std::vector<int64_t>& fallback);

}  // namespace dauntless::combat
