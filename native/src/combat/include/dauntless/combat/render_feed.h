#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <string>
#include <vector>

#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/frames_table.h"
#include "dauntless/combat/mirror.h"

// The native render feed (native App layer, Stage 2; spec
// docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md
// §3). Per-ship render decisions answered from the combat Mirror, with no
// Python crossing. Each item is a line-for-line port of the Python body it
// replaces in engine/host_loop.py, which stays as the per-ship fallback.
// Its frozen oracle and the bitwise differential were recorded into R1
// (tests/unit/test_render_half_vectors.py) and retired at native App layer
// Stage 11+12 Task D1 (ruling 24); since D1 the items iterate the render
// roster (native/src/host/render_roster.h).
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
// names the row by it, so Python maps it back to the caller's own
// InstanceId object, whatever value it holds: the kernel needs no iid
// (hull_visibility, set_cloak_ships' callers and the session dicts key on
// the InstanceId's value, native/src/host/instance_id_type.h). Our design.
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
// no transform slot, a containing set the Set rows' frames cannot place
// (frames_table.h).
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

// ── Item B: the subsystem glow controller ────────────────────────────────
// engine/appc/subsystem_glow.py ShipGlowController.update and its helpers,
// stepped from the mirror. Region REGISTRATION stays Python (it walks the
// SDK's hardpoint properties, SDK-forced input) and hands this the result:
// per render instance, its regions as (region index, subsystem handle,
// boost, warp). The per-region state (edge tracking, damage-flicker
// windows, last pushed), the impulse ease and the 20 Hz staggered AI poll
// live here (spec §6 call 4). The player's throttle notch and warp-glow
// envelope stay Python and are passed in (spec §6 call 5); the dev forced
// glow preview is the caller's (such a frame runs the Python update).
//
// The tunables are TWINS of subsystem_glow's module constants
// (render_feed_glow_constants() returns them; tests/unit/
// test_subsystem_glow_native_twin.py fails if the two drift): change both.

// Where the mirror cannot answer a render item's question (an unrepresentable
// setpoint, an impulse engine whose class is not the stock one): the caller
// takes the Python path for that ship.
struct RenderUnanswerable : std::runtime_error {
    using std::runtime_error::runtime_error;
};

// subsystem_glow.commanded_impulse_frac(ship, throttle_override): the
// override clamped to 0..1 when given, else |speed setpoint| over the impulse
// engine's GetAuthoredMaxSpeed, 0.0 with no setpoint, no engine or no
// usable max speed. Shared with the emitter lights (Task 7). Throws
// RenderUnanswerable (see above) for an unrepresentable setpoint, and
// UnnamedRef (sensor_detect.h) for an impulse engine the mirror cannot
// name or whose row is gone (the glow refuses that ship: dropped_ref).
double commanded_impulse_frac(const Mirror& m, const ObjectRow& ship,
                              std::optional<double> throttle_override);

// subsystem_glow.eased_frac and warp_gain, bit for bit.
double glow_eased_frac(double start, double target, double t0, double now);
double glow_warp_gain(double drive, double burst, double now);

struct GlowTwins {
    double damage_flicker_secs_per_percent, impulse_ease_tau,
        impulse_settle_eps, warp_gain_max, warp_burst_gain,
        warp_pulse_freq_hz, warp_pulse_amp, ai_glow_poll_s;
    Vec3 impulse_aft_axis, warp_whole_axis;
    // impulse_gain's (the emitter lights, item E).
    double gain_idle, gain_max, pulse_freq_hz, pulse_amp;
};
GlowTwins glow_twins();

struct GlowRegionSpec {
    int32_t idx;     // the renderer's region index
    int64_t sub;     // Subsystem row handle
    bool boost;      // an impulse region: the throttle gain
    bool warp;       // a warp region: the warp-sequence gain
};

// The per-instance glow state. Keyed by the instance's index and
// generation (a reused slot is a new key). register_ship replaces an
// instance's state with a fresh one: ShipGlowController's constructor state,
// except that `warp_unknown` (a path change, spec §6 call 8: the renderer
// may hold a gain the new state never pushed) makes each warp region send
// its gain once. forget() on instance removal; forget_handle() on a mirror
// row unregister, the ship's or a region subsystem's. Each update call keeps
// only the instances it registered or served since the last call (our
// design, as ShipFeedCache).
class GlowCache {
public:
    // kOffline: no power (subsystem_glow.OFFLINE, Mark's ruling 2026-11-13).
    enum State : int8_t { kHealthy, kDisabled, kDestroyed, kDamaged,
                          kOffline };
    struct Region {
        GlowRegionSpec spec;
        int8_t prev = kHealthy;
        double etime = -1.0;
        bool wgain_known = true;
        double wgain = 1.0;
        bool dim_set = false;  // pushed_dim is not None
        double dim = 0.0, dim_etime = 0.0, dim_flick = 0.0;
        bool imp_set = false;  // pushed_imp is not None
        double imp_start = 0.0, imp_target = 0.0, imp_t0 = 0.0;
        bool imp_powered = false;
        bool cond_set = false;  // cond is not None
        double cond = 0.0;
        double dmg_start = -1.0, dmg_until = -1.0;
    };
    struct Ship {
        uint64_t seen = 0;
        int64_t ship = -1;
        uint32_t stagger = 0;  // _stagger_slot: the instance index % 4
        double imp_start = 0.0, imp_target = 0.0, imp_t0 = 0.0;
        bool last_set = false;  // _last_now is not None
        double last_now = 0.0, next_poll = 0.0;
        bool warp_live = false;
        std::vector<Region> regions;
    };
    void register_ship(InstanceId id, int64_t ship,
                       const std::vector<GlowRegionSpec>& regions,
                       bool warp_unknown);
    // The instance's state, or nullptr; not stamped.
    Ship* find(InstanceId id);
    void served(Ship& s) { s.seen = call_ + 1; }
    void end_call();
    void forget(InstanceId id) { entries_.erase(key(id)); }
    void forget_handle(int64_t h);
    void clear() { entries_.clear(); }
    size_t size() const { return entries_.size(); }

private:
    static uint64_t key(InstanceId id) {
        return (static_cast<uint64_t>(id.index) << 32) | id.generation;
    }
    std::unordered_map<uint64_t, Ship> entries_;
    uint64_t call_ = 0;
};

GlowCache& glow_cache();

enum class GlowOpKind : uint8_t {
    Dim,      // set_glow_region_dim(iid, idx, a=dim, b=etime, c=flicker)
    Impulse,  // set_glow_region_impulse(iid, idx, a=start, b=target, c=t0,
              //                         powered, IMPULSE_AFT_AXIS)
    Gain,     // set_glow_region_gain(iid, idx, a=gain, WARP_WHOLE_AXIS)
};

struct GlowOp {
    GlowOpKind kind;
    size_t row;
    int32_t idx;
    double a = 0.0, b = 0.0, c = 0.0;
    bool powered = false;
};

struct GlowRow {
    int64_t ship;  // Object row handle
    InstanceId iid;
};

struct GlowInputs {
    double now = 0.0;          // game time
    int64_t player_row = -1;   // the row of the player ship; -1 none
    // The player's notch fraction (host loop), None: the AI setpoint.
    std::optional<double> player_throttle;
    // The player's (drive, burst) warp envelope, None: not warping.
    std::optional<std::pair<double, double>> player_warp;
};

// ShipGlowController.update for each row, the player's with the player's
// inputs. Appends each row's pushes to `ops` and the rows the mirror cannot
// answer to `fallback` (their indices; no op and no state change for them):
// no registered state for the instance (or one registered for another
// ship), a ship that is not a ShipClass row, and on a poll frame an
// unrepresentable setpoint or impulse engine, a gone region subsystem or
// one whose condition or predicates the mirror cannot answer. A region
// read meeting a ref the mirror cannot name, or a Property MaxCondition its
// row could not hold (UnnamedRef), goes to `refused` when given (the caller
// refuses the ship: no op, no Python; native App layer Stage 3e Task 6,
// our design), else to `fallback`.
void render_feed_glow_update(const Mirror& m, const std::vector<GlowRow>& rows,
                             const GlowInputs& in, GlowCache& cache,
                             std::vector<GlowOp>& ops,
                             std::vector<size_t>& fallback,
                             std::vector<size_t>* refused = nullptr);

// ── Item E: emitter lights ───────────────────────────────────────────────
// host_loop._build_emitter_light_render_data's per-ship body: the body-frame
// lights of the subsystem light emitters, health-gated
// (light_emitters.resolve_emitter_intensity), impulse-brightened, faded by
// the camera distance and carried by the articulated part each sits on
// (_articulate_emitter_light / _part_pose_at), tagged by row for the caller
// (who adds the instance_id: its own InstanceId object). They stay BODY
// frame: the renderer resolves them through the hull's own inst->world in
// frame() (resolve_attached_dynamic_lights). Python's frame-level gates
// (light_emitters.enabled, no viewed set, the forced glow preview) are the
// caller's.
//
// Registration stays Python (our design): host_loop._build_ship_emitter_cache
// walks the SDK's hardpoint properties (SDK-forced input) and
// native_render_feed hands this the result, with each emitter's part slot
// resolved by Python's own rule (part_severance.part_for_mount on the
// light's own position: emitter lights never read SetPhysicalParent) and
// stamped with the part-map generation, as the subsystems' part slots are.
//
// The structure-part severed mask (hull_breakup) is read per row; a ship
// with any structure part severed is the Python body's (its per-point part
// labels are a renderer query, cached per mask in Python), as is an
// articulated ship with a light on a detached part the mirror cannot see
// (EmitterRow::detached_unseen).

// subsystem_glow.impulse_gain(frac, now, powered), bit for bit.
double impulse_gain(double frac, double now, bool powered);

constexpr int32_t kEmitterNoPart = -1;        // no part, or an unrigged ship
constexpr int32_t kEmitterUnlistedPart = -2;  // a part not in the names

struct EmitterSpec {
    int64_t sub = -1;  // the parent Subsystem row handle
    bool is_impulse = false, is_warp = false;
    double phase = 0.0;
    double base = 0.0;  // float(spec["intensity"])
    // The index of the part the light sits on in posed_part_names (the
    // ship's pose table order), or kEmitterNoPart / kEmitterUnlistedPart.
    int32_t slot = kEmitterNoPart;
    // emitter_spec_to_struct's dict: its kind decides its keys.
    enum Kind : uint8_t { Point, Strip, Cone } kind = Point;
    Vec3 position{0, 0, 0}, position_b{0, 0, 0}, color{0, 0, 0},
        direction{0, 0, 0}, up{0, 0, 0};
    double radius = 0.0, intensity = 0.0, spot_tan_x = 0.0, spot_tan_y = 0.0;
};

struct EmitterShip {
    int64_t ship = -1;  // Object row handle
    // posed_part_names was non-empty when the slots were resolved.
    bool rigged = false;
    uint64_t part_gen = 0;  // the generation the slots were resolved at
    std::vector<EmitterSpec> emitters;
};

// Per render instance (index and generation: a reused slot is a new key).
// forget() on instance removal; forget_handle() on a mirror row unregister,
// the ship's or an emitter's subsystem's.
class EmitterStore {
public:
    void set(InstanceId id, EmitterShip ship) {
        entries_[key(id)] = std::move(ship);
    }
    const EmitterShip* find(InstanceId id) const {
        auto it = entries_.find(key(id));
        return it == entries_.end() ? nullptr : &it->second;
    }
    void forget(InstanceId id) { entries_.erase(key(id)); }
    void forget_handle(int64_t h);
    void clear() { entries_.clear(); }
    size_t size() const { return entries_.size(); }

private:
    static uint64_t key(InstanceId id) {
        return (static_cast<uint64_t>(id.index) << 32) | id.generation;
    }
    std::unordered_map<uint64_t, EmitterShip> entries_;
};

EmitterStore& emitter_store();

struct EmitterRow {
    int64_t ship;  // Object row handle
    InstanceId iid;
    // A part one of the ship's lights sits on is detached where the pose
    // table cannot show it (the ship unposed, or the part not in the
    // table): the caller's read of `_parts_detached` against the
    // registration (the deleted native_render_feed._emit_split, native App layer Stage 11+12 Task D1).
    bool detached_unseen = false;
    // hull_breakup.severed_mask(iid) (Instance::severed_parts).
    uint32_t severed = 0;
};

struct EmitterInputs {
    double now = 0.0;          // game time
    int64_t player_row = -1;   // the row of the player ship; -1 none
    // host_loop._warp_glow_envelope(player): (drive, burst), None.
    std::optional<std::pair<double, double>> player_warp;
    int64_t view = -1;         // frames.viewing_set() Set handle
    // host_loop._last_camera_eye and the DYN_LIGHT_* knobs.
    std::optional<Vec3> eye;
    double fade_start = 0.0, cull = 0.0;
};

struct EmitterLight {
    size_t row;
    EmitterSpec::Kind kind;
    Vec3 position, position_b, color, direction, up;
    double radius, intensity, spot_tan_x, spot_tan_y;
};

enum class EmitterFallback : uint8_t {
    Unregistered,  // no registration for the instance, or another ship's
    Unanswerable,  // a read the mirror cannot answer (see above)
    Routine,       // as Unanswerable, but a transient the caller expects: a
                   // severed or detached part, stale part slots
};

// The lights of each row in row order, emitter order, appended to `out`;
// the rows the mirror cannot answer to `fallback` (whole: no light of
// theirs is appended).
void render_feed_emitter_lights(
    const Mirror& m, const DarkState& dark, const EmitterStore& store,
    const std::vector<EmitterRow>& rows, const EmitterInputs& in,
    std::vector<EmitterLight>& out,
    std::vector<std::pair<size_t, EmitterFallback>>& fallback,
    std::vector<std::pair<size_t, std::string>>* reasons = nullptr);

}  // namespace dauntless::combat
