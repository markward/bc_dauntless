#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/frames_table.h"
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
// answer is returned in `fallback` (its key) and the caller runs the Python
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
    // The row was unregistered: its handle never names an object again.
    void forget(int64_t object) { objects_.erase(object); }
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
// Items C and D never see an instance id. Each row carries the caller's
// `key` (native_render_feed passes the row's position) and every answer
// names the row by it, so Python maps it back to its ORIGINAL InstanceId
// object: hull_visibility, set_cloak_ships' callers and the session dicts
// key on that object's identity (InstanceId binds no __eq__/__hash__, and
// default-constructed ids share index and generation). Our design.
struct CloakRow {
    int64_t ship;  // Object row handle
    int64_t key;
};

struct CloakOut {
    // (key, frac) for set_cloak_ships, in row order.
    std::vector<std::pair<int64_t, double>> push;
    // keys whose hull the cloak hides this frame (hull_visibility "cloak").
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
    int64_t key;   // the caller's row key (see CloakRow)
    double phase;
};

// running_lights.level_for per row, with the cloak fraction taken from
// `cloak_fracs` (key -> this frame's GetTransitionFraction, as the cloak
// item computed it; absent = 0.0). Appends (key, level) to `levels`.
void render_feed_running_levels(
    const Mirror& m, const DarkState& dark, const std::vector<RunningRow>& rows,
    const std::unordered_map<int64_t, double>& cloak_fracs, double now,
    std::vector<std::pair<int64_t, double>>& levels,
    std::vector<int64_t>& fallback);

// ── Item A: the ship render feed ─────────────────────────────────────────
// host_loop._sync_instance_transforms' per-ship body (post Task 1): the
// emissive scale (_emissive_scale_for), the sim source (_push_sim_source,
// scale = model_scale x GetScale(), the view offset) and the interpolation
// mode (_set_interp_mode), each sent only on a change against `cache`, in
// the Python body's order. The glow controller, the player's throttle notch
// and warp-glow envelope and the warp hide stay Python (spec §6 call 5).
struct ShipRow {
    int64_t ship;  // Object row handle
    InstanceId iid;
};

struct ShipFeedInputs {
    std::optional<InstanceId> player;  // the player's iid; none: no ship is
    // bool(player_is_interpolated): the player is drawn live when false.
    bool player_interpolated = false;
    double hd_boost = 1.0;             // the player's emissive boost
    double model_scale = 1.0;          // BC_MODEL_SCALE
    int64_t view = -1;                 // frames.viewing_set(); -1 None
    const FrameTable* frames = nullptr;
};

enum class ShipOpKind : uint8_t {
    Emissive,   // set_emissive_scale(iid, value)
    SimSource,  // set_instance_sim_source(iid, index, generation, value, off)
    Snap,       // interp_snap(iid)
    Track,      // interp_track(iid, True, compose=True)
    Live,       // interp_set_live(iid, live)
};

struct ShipOp {
    ShipOpKind kind;
    size_t row;  // index into the rows
    double value = 0.0;
    int64_t index = -1, generation = -1;
    Vec3 off{0.0, 0.0, 0.0};
    bool live = false;
};

// The "last pushed" per render instance (session.emissive_scales,
// sim_sources and interp_modes in Python). Keyed by the instance's index and
// generation, so a reused instance slot is a new key; forget() on instance
// removal, forget_handle() on a mirror-row unregister (and on a path change
// the caller forgets, spec §6 call 8) so nothing stale is ever compared.
// Each render_feed_ships call also keeps only the entries it served (our
// design: the sync's prune of the session caches, with no Python-side list
// of what C++ holds); an entry made by render_feed_interp_mode since the
// last call survives until the next call has had its chance to serve it.
class ShipFeedCache {
public:
    struct Entry {
        uint64_t seen = 0;  // the call that last served it
        int64_t ship = -1;
        bool es_set = false;
        double es = 0.0;
        bool src_set = false;
        int64_t index = -1, generation = -1;
        double scale = 0.0;
        Vec3 off{0.0, 0.0, 0.0};
        int8_t mode = -1;  // -1 untracked, 0 interpolated, 1 live
    };
    // An entry, stamped as served by the current call (or, between calls,
    // by the next one).
    Entry& at(InstanceId id) {
        Entry& e = entries_[key(id)];
        e.seen = call_ + 1;
        return e;
    }
    // The end of a render_feed_ships call: erase every entry not touched
    // since the previous call ended.
    void end_call();
    void forget(InstanceId id) { entries_.erase(key(id)); }
    void forget_handle(int64_t ship);
    void clear() { entries_.clear(); }
    size_t size() const { return entries_.size(); }

private:
    static uint64_t key(InstanceId id) {
        return (static_cast<uint64_t>(id.index) << 32) | id.generation;
    }
    std::unordered_map<uint64_t, Entry> entries_;
    uint64_t call_ = 0;
};

ShipFeedCache& ship_feed_cache();

// Appends each row's ops to `ops` and the rows the mirror cannot answer to
// `fallback` (their indices; no op and no cache change for them): a stale
// handle, an object that is not a ShipClass row or lacks the real IsDead,
// no transform slot, a containing set the frames table cannot place.
void render_feed_ships(const Mirror& m, const DarkState& dark,
                       const std::vector<ShipRow>& rows,
                       const ShipFeedInputs& in, ShipFeedCache& cache,
                       std::vector<ShipOp>& ops, std::vector<size_t>& fallback);

// host_loop._set_interp_mode alone, for the frame's pre-sync player mode
// while the player's item runs here (our design: one cache owns a ship's
// "last pushed", so the sync that follows sends nothing twice). Ops carry
// row 0.
void render_feed_interp_mode(ShipFeedCache& cache, int64_t ship,
                             InstanceId iid, bool live,
                             std::vector<ShipOp>& ops);

}  // namespace dauntless::combat
