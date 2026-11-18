// The native render feed's items -- see render_feed.h. Each step names the
// Python it stands for.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/render_feed.h"

#include <cmath>
#include <exception>
#include <limits>

#include "dauntless/combat/fire_gates.h"
#include "dauntless/combat/part_pose.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/sensor_detect.h"
#include "dauntless/combat/torpedo_feed.h"
#include "frames_internal.h"
#include "geometry_internal.h"

namespace dauntless::combat {

namespace {

// engine/appc/objects.py DYING_THRESHOLD: IsDying reads _life_time below it.
constexpr double kDyingThreshold = 1.0e6;
// engine/appc/light_emitters.py _FLICKER_FLOOR.
constexpr double kFlickerFloor = 0.05;
// CloakingSubsystem.CLOAK_* (engine/appc/subsystems.py).
constexpr int64_t kCloakDecloaked = 0;
constexpr int64_t kCloakCloaking = 1;
constexpr int64_t kCloakCloaked = 2;
// native_combat._power_kind: the class flags this file accepts.
constexpr int64_t kPowerKindCloak = 2;
constexpr int64_t kPowerKindPlant = 3;

// A ShipClass row whose IsDead is the real one (is_damageable; its
// GetCloakingSubsystem is real too): the only kind of object the items
// answer for (anything else: the Python body).
const ObjectRow* ship_row(const Mirror& m, int64_t h) {
    const ObjectRow* o = m.object(h);
    if (!o || !o->is_ship_class || !o->is_damageable) return nullptr;
    return o;
}

// A subsystem ref of the given power_kind class: -1 (None) sets `none`; a
// row of another class, -2, or a gone row returns nullptr with `none` false.
const SubsystemRow* sub_ref(const Mirror& m, int64_t ref, int64_t kind,
                            bool& none) {
    none = (ref == -1);
    if (none || ref == kRefUnrepresentable) return nullptr;
    const SubsystemRow* s = m.subsystem(ref);
    if (!s || s->power_kind != kind) return nullptr;
    return s;
}

}  // namespace

void DarkState::set(int64_t object, bool dark) {
    if (dark)
        objects_.insert(object);
    else
        objects_.erase(object);
}

DarkState& dark_state() {
    static DarkState d;
    return d;
}

// light_emitters.emitter_flicker.
double emitter_flicker(double now, double phase) {
    const double a = py_sin(now * 37.0 + phase);
    const double b = py_sin(now * 11.3 + phase * 2.0);
    const double v = 0.35 + 0.65 * py_max(0.0, a * b);
    return kFlickerFloor +
           (1.0 - kFlickerFloor) * py_max(0.0, py_min(1.0, v));
}

// CloakingSubsystem.GetTransitionFraction.
double cloak_transition_fraction(const SubsystemRow& c) {
    if (c._cloak_state == kCloakDecloaked) return 0.0;
    if (c._cloak_state == kCloakCloaked) return 1.0;
    const double dur =
        (c._transition_duration > 0.0) ? c._transition_duration : 1.0;
    double f = c._transition_elapsed / dur;
    f = (f < 0.0) ? 0.0 : ((f > 1.0) ? 1.0 : f);
    return (c._cloak_state == kCloakCloaking) ? f : (1.0 - f);
}

// host_loop._push_cloak_refraction, per ship (the scope-hidden skip is the
// caller's: it never sends such a ship).
void render_feed_cloak(const Mirror& m, const std::vector<CloakRow>& rows,
                       int64_t player, CloakOut& out) {
    for (const CloakRow& r : rows) {
        const ObjectRow* o = ship_row(m, r.ship);
        if (!o) {
            out.fallback.push_back(r.key);
            continue;
        }
        // cloak = ship.GetCloakingSubsystem(); None -> continue
        bool none = false;
        const SubsystemRow* c =
            sub_ref(m, o->_cloaking_subsystem, kPowerKindCloak, none);
        if (none) continue;
        if (!c) {
            out.fallback.push_back(r.key);
            continue;
        }
        const double frac = cloak_transition_fraction(*c);
        if (frac <= 0.0) continue;              // fully decloaked: no shell
        out.hide.push_back(r.key);
        // bool(cloak.IsCloaked()) and ship is not player: invisible enemy
        if (c->_cloak_state == kCloakCloaked && r.ship != player) continue;
        out.push.emplace_back(r.key, frac);
    }
}

// running_lights.level_for, per ship.
void render_feed_running_levels(
    const Mirror& m, const DarkState& dark, const std::vector<RunningRow>& rows,
    const std::unordered_map<int64_t, double>& cloak_fracs, double now,
    std::vector<std::pair<int64_t, double>>& levels,
    std::vector<int64_t>& fallback) {
    for (const RunningRow& r : rows) {
        const ObjectRow* o = ship_row(m, r.ship);
        if (!o) {
            fallback.push_back(r.key);
            continue;
        }
        // The power plant is read first so a row the mirror cannot answer
        // falls back whatever the early-outs below would have said.
        bool none = false;
        const SubsystemRow* p =
            sub_ref(m, o->_power_subsystem, kPowerKindPlant, none);
        if (!p && !none) {
            fallback.push_back(r.key);
            continue;
        }
        // DamageableObject.IsDying / IsDead
        const bool dying =
            (o->_dying != 0) || (o->_life_time < kDyingThreshold);
        if (dying || o->_dead != 0) {
            levels.emplace_back(r.key, 0.0);
            continue;
        }
        if (dark.is_dark(r.ship)) {
            levels.emplace_back(r.key, 0.0);
            continue;
        }
        // subsystem_glow.glow_state: destroyed dominates disabled; None is
        // healthy. (Its dev-only forced state is the caller's: such a frame
        // runs the Python body.)
        double level = 1.0;
        if (p) {
            if (subsystem_is_destroyed(*p)) {
                levels.emplace_back(r.key, 0.0);
                continue;
            }
            if (subsystem_is_disabled(*p)) level = emitter_flicker(now, r.phase);
        }
        auto it = cloak_fracs.find(r.key);
        const double cf = (it != cloak_fracs.end()) ? it->second : 0.0;
        const double frac = py_min(1.0, py_max(0.0, cf));
        levels.emplace_back(r.key, level * (1.0 - frac));
    }
}

// ── Item A: the ship render feed ─────────────────────────────────────────

void ShipFeedCache::forget_handle(int64_t ship) {
    for (auto it = entries_.begin(); it != entries_.end();) {
        if (it->second.ship == ship)
            it = entries_.erase(it);
        else
            ++it;
    }
}

void ShipFeedCache::end_call() {
    ++call_;
    for (auto it = entries_.begin(); it != entries_.end();) {
        if (it->second.seen != call_)
            it = entries_.erase(it);
        else
            ++it;
    }
}

ShipFeedCache& ship_feed_cache() {
    static ShipFeedCache c;
    return c;
}

namespace {

bool same_iid(const InstanceId& a, const InstanceId& b) {
    return a.index == b.index && a.generation == b.generation;
}

// _sync_instance_transforms' _view_offset(obj): None with no viewed set or
// no containing set (neither resolved); else offset_between(view, pSet),
// None for None or an all-zero offset (any(off) is False, so -0.0 counts as
// zero, as is_zero_offset has it). Throws FramesUnanswerable where the table
// cannot place the set.
std::optional<Vec3> ship_view_offset(const Mirror& m, const FrameTable& f,
                                     int64_t view, int64_t pset) {
    if (view == -1 || pset == -1) return std::nullopt;
    const std::optional<Vec3> off = detail::offset_between(m, f, view, pset);
    if (!off || detail::is_zero_offset(*off)) return std::nullopt;
    return off;
}

// _set_interp_mode(session, xform_buf, iid, live) against entry `e`.
void interp_mode_ops(ShipFeedCache::Entry& e, size_t row, bool live,
                     std::vector<ShipOp>& ops) {
    if (e.mode == -1) {
        ops.push_back({ShipOpKind::Track, row});
        if (!live) {
            e.mode = 0;  // the native default
            return;
        }
    }
    if (e.mode != (live ? 1 : 0)) {
        ShipOp op{ShipOpKind::Live, row};
        op.live = live;
        ops.push_back(op);
        e.mode = live ? 1 : 0;
    }
}

}  // namespace

void render_feed_interp_mode(ShipFeedCache& cache, int64_t ship,
                             InstanceId iid, bool live,
                             std::vector<ShipOp>& ops) {
    ShipFeedCache::Entry& e = cache.at(iid);
    e.ship = ship;
    interp_mode_ops(e, 0, live, ops);
}

void render_feed_ships(const Mirror& m, const DarkState& dark,
                       const std::vector<ShipRow>& rows,
                       const ShipFeedInputs& in, ShipFeedCache& cache,
                       std::vector<ShipOp>& ops,
                       std::vector<size_t>& fallback) {
    static const FrameTable kNoFrames;
    const FrameTable& frames = in.frames ? *in.frames : kNoFrames;
    for (size_t i = 0; i < rows.size(); ++i) {
        const ShipRow& r = rows[i];
        const ObjectRow* o = m.object(r.ship);
        // Everything that can fall back is read before any op: a ship either
        // takes the whole item here or none of it.
        if (!o || !o->is_ship_class || !o->is_damageable ||
            o->xform_index < 0) {
            fallback.push_back(i);
            continue;
        }
        std::optional<Vec3> view_off;
        try {
            view_off = ship_view_offset(m, frames, in.view, o->_containing_set);
        } catch (const detail::FramesUnanswerable&) {
            fallback.push_back(i);
            continue;
        }
        const bool is_player = in.player && same_iid(*in.player, r.iid);
        ShipFeedCache::Entry& e = cache.at(r.iid);
        e.ship = r.ship;

        // _emissive_scale_for: _out_of_action (IsDying or IsDead) or
        // glow_maps.is_dark -> 0.0; else the boost for the player, 1.0.
        const bool dying = (o->_dying != 0) || (o->_life_time < kDyingThreshold);
        double es;
        if (dying || o->_dead != 0 || dark.is_dark(r.ship))
            es = 0.0;
        else
            es = is_player ? in.hd_boost : 1.0;
        // session.emissive_scales.get(iid) != _es
        if (!e.es_set || e.es != es) {
            ops.push_back({ShipOpKind::Emissive, i, es});
            e.es_set = true;
            e.es = es;
        }

        // _push_sim_source(session, ship, iid, model_scale * _ps, _off)
        const double scale = in.model_scale * o->_scale;
        const Vec3 off = view_off ? *view_off : Vec3{0.0, 0.0, 0.0};
        const bool same = e.src_set && e.index == o->xform_index &&
                          e.generation == o->xform_gen && e.scale == scale &&
                          e.off[0] == off[0] && e.off[1] == off[1] &&
                          e.off[2] == off[2];
        if (!same) {
            const bool snap = e.src_set &&
                              (e.index != o->xform_index ||
                               e.generation != o->xform_gen) &&
                              e.mode != -1;
            ShipOp op{ShipOpKind::SimSource, i, scale};
            op.index = o->xform_index;
            op.generation = o->xform_gen;
            op.off = off;
            ops.push_back(op);
            e.src_set = true;
            e.index = o->xform_index;
            e.generation = o->xform_gen;
            e.scale = scale;
            e.off = off;
            if (snap) ops.push_back({ShipOpKind::Snap, i});
        }

        // _set_interp_mode(session, xform_buf, iid,
        //                  iid == _player_iid and not player_is_interpolated)
        interp_mode_ops(e, i, is_player && !in.player_interpolated, ops);
    }
    cache.end_call();
}

// ── Item B: the subsystem glow controller ────────────────────────────────

namespace {

// subsystem_glow's module constants (TWINS: render_feed.h, item B).
constexpr double kDamageFlickerSecsPerPercent = 1.0;
constexpr double kImpulseEaseTau = 0.35;
constexpr double kImpulseSettleEps = 1e-3;
constexpr double kWarpGainMax = 1.8;
constexpr double kWarpBurstGain = 10.0;
constexpr double kWarpPulseFreqHz = 0.8;
constexpr double kWarpPulseAmp = 0.05;
constexpr double kAiGlowPollS = 0.05;
// impulse_gain's (subsystem_glow GAIN_IDLE, GAIN_MAX, PULSE_FREQ_HZ,
// PULSE_AMP): the emitter lights' throttle brightening (item E).
constexpr double kGainIdle = 1.0;
constexpr double kGainMax = 3.0;
constexpr double kPulseFreqHz = 0.4;
constexpr double kPulseAmp = 0.15;
constexpr Vec3 kImpulseAftAxis{0.0, -1.0, 0.0};
constexpr Vec3 kWarpWholeAxis{0.0, 0.0, 0.0};
constexpr double kPi = 3.141592653589793;  // math.pi
// native_combat.OwnedSpeedSetpoint's row (Stage 7c Task 2; the
// SpeedSetpointField encoding before it): [] is None, five floats the
// tuple, any other length unrepresentable.
constexpr size_t kSpeedSetpointLen = 5;

// subsystem_glow._clamp01.
double clamp01(double x) { return x < 0.0 ? 0.0 : (x > 1.0 ? 1.0 : x); }

// subsystem_glow.damage_flicker_secs.
double damage_flicker_secs(double lost_frac) {
    return py_max(0.0, lost_frac) * 100.0 * kDamageFlickerSecsPerPercent;
}

using GlowState = GlowCache::State;

// subsystem_glow.glow_edge.
double glow_edge(int8_t prev, int8_t cur, double prev_time, double now) {
    if (cur == GlowCache::kHealthy) return -1.0;
    if (cur != prev) return now;
    return prev_time;
}

// subsystem_glow._power_off(sub) for a subsystem row: `_radiation_out is
// True` (IS_TRUE: 1 only for the literal True), then `implements(sub,
// "GetPowerPercentageWanted") and sub.GetPowerPercentageWanted() == 0.0`.
// Only PoweredSubsystem defines that getter (the getter gate sends a class
// defining its own to Python), so it is implemented exactly by the
// PoweredSubsystem classes: native_combat._power_kind 0-2 (3 is
// PowerSubsystem, a ShipSubsystem; -1 not a consumer). The stock getter
// returns _power_percentage_wanted.
bool power_off(const SubsystemRow& sub) {
    if (sub._radiation_out) return true;
    const bool powered = sub.power_kind >= 0 && sub.power_kind <= 2;
    return powered && sub._power_percentage_wanted == 0.0;
}

// subsystem_glow.unpowered(sub): the subsystem or its parent system (Mark's
// ruling 2026-11-13). A parent the mirror cannot name (-2) or whose row is
// gone throws UnnamedRef: the glow refuses the ship (dropped_ref), never
// Python (Stage 3e Task 6 ruling; our design).
bool unpowered(const Mirror& m, const SubsystemRow& sub) {
    if (power_off(sub)) return true;
    const int64_t ref = sub._parent_subsystem;
    if (ref == -1) return false;
    const SubsystemRow* parent =
        (ref == kRefUnrepresentable) ? nullptr : m.subsystem(ref);
    if (!parent) throw UnnamedRef("parent subsystem has no row");
    return power_off(*parent);
}

// subsystem_glow.glow_state(sub) for a subsystem row (the dev forced state
// is the caller's: such a frame runs Python): destroyed, then offline (no
// power), then disabled, each by the class's own rule (fire_gates.h).
int8_t glow_state_of(const Mirror& m, const SubsystemRow& sub) {
    if (subsystem_class_is_destroyed(m, sub)) return GlowCache::kDestroyed;
    if (unpowered(m, sub)) return GlowCache::kOffline;
    if (subsystem_class_is_disabled(m, sub)) return GlowCache::kDisabled;
    return GlowCache::kHealthy;
}

// subsystem_glow.dim_and_flicker: (dim_target, flicker). Offline looks
// destroyed.
std::pair<double, double> dim_and_flicker(int8_t state) {
    if (state == GlowCache::kDisabled) return {0.0, 1.0};
    if (state == GlowCache::kDestroyed || state == GlowCache::kOffline)
        return {0.0, 0.0};
    return {1.0, 0.0};
}

}  // namespace

double commanded_impulse_frac(const Mirror& m, const ObjectRow& ship,
                              std::optional<double> throttle_override) {
    if (throttle_override) return clamp01(*throttle_override);
    // sp = ship.GetSpeedSetpoint(); `if not sp: return 0.0`
    const std::vector<double>& sp = ship._speed_setpoint;
    if (sp.empty()) return 0.0;
    if (sp.size() != kSpeedSetpointLen)
        throw RenderUnanswerable("speed setpoint is unrepresentable");
    const double commanded = std::fabs(sp[0]);
    // ies = ship.GetImpulseEngineSubsystem(); max_speed =
    // float(ies.GetAuthoredMaxSpeed()) if ies is not None else 0.0
    double max_speed = 0.0;
    const int64_t ref = ship._impulse_engine_subsystem;
    if (ref != -1) {
        const SubsystemRow* ies =
            (ref == kRefUnrepresentable) ? nullptr : m.subsystem(ref);
        // The engine's own authored max speed, whatever a Python class
        // overrides (the Appc contract; native App layer Stage 3c deleted
        // the motion class flag this read was gated on). An engine the
        // mirror cannot name (-2) or whose row is gone: UnnamedRef, as
        // unpowered's parent.
        if (!ies) throw UnnamedRef("impulse engine has no row");
        max_speed = ies->_max_speed;
    }
    if (max_speed <= 0.0) return 0.0;
    return clamp01(commanded / max_speed);
}

double glow_eased_frac(double start, double target, double t0, double now) {
    double e;
    if (now <= t0)
        e = start;
    else
        e = target + (start - target) * std::exp(-(now - t0) / kImpulseEaseTau);
    if (target == 0.0 && e < kImpulseSettleEps) return 0.0;
    return e;
}

double glow_warp_gain(double drive, double burst, double now) {
    drive = clamp01(drive);
    burst = clamp01(burst);
    const double base = 1.0 + (kWarpGainMax - 1.0) * drive;
    const double amp = kWarpPulseAmp * drive;
    const double gain =
        base * (1.0 + amp * py_sin(2.0 * kPi * kWarpPulseFreqHz * now));
    return gain + (kWarpBurstGain - gain) * burst;
}

GlowTwins glow_twins() {
    return {kDamageFlickerSecsPerPercent, kImpulseEaseTau, kImpulseSettleEps,
            kWarpGainMax, kWarpBurstGain, kWarpPulseFreqHz, kWarpPulseAmp,
            kAiGlowPollS, kImpulseAftAxis, kWarpWholeAxis,
            kGainIdle, kGainMax, kPulseFreqHz, kPulseAmp};
}

void GlowCache::register_ship(InstanceId id, int64_t ship,
                              const std::vector<GlowRegionSpec>& regions,
                              bool warp_unknown) {
    Ship& s = entries_[key(id)];
    s = Ship{};
    s.seen = call_ + 1;
    s.ship = ship;
    s.stagger = id.index % 4;
    s.regions.reserve(regions.size());
    for (const GlowRegionSpec& spec : regions) {
        Region g;
        g.spec = spec;
        g.wgain_known = !(warp_unknown && spec.warp && !spec.boost);
        s.regions.push_back(g);
    }
}

GlowCache::Ship* GlowCache::find(InstanceId id) {
    auto it = entries_.find(key(id));
    return it == entries_.end() ? nullptr : &it->second;
}

void GlowCache::end_call() {
    ++call_;
    for (auto it = entries_.begin(); it != entries_.end();) {
        if (it->second.seen != call_)
            it = entries_.erase(it);
        else
            ++it;
    }
}

void GlowCache::forget_handle(int64_t h) {
    for (auto it = entries_.begin(); it != entries_.end();) {
        bool hit = it->second.ship == h;
        for (const Region& g : it->second.regions) hit = hit || g.spec.sub == h;
        if (hit)
            it = entries_.erase(it);
        else
            ++it;
    }
}

GlowCache& glow_cache() {
    static GlowCache c;
    return c;
}

// ShipGlowController.update, per row.
void render_feed_glow_update(const Mirror& m, const std::vector<GlowRow>& rows,
                             const GlowInputs& in, GlowCache& cache,
                             std::vector<GlowOp>& ops,
                             std::vector<size_t>& fallback,
                             std::vector<size_t>* refused) {
    struct Read {
        int8_t state;
        double cond;
    };
    std::vector<Read> reads;
    const double now = in.now;
    for (size_t i = 0; i < rows.size(); ++i) {
        const GlowRow& r = rows[i];
        GlowCache::Ship* s = cache.find(r.iid);
        const ObjectRow* o = m.object(r.ship);
        if (!s || s->ship != r.ship || !o || !o->is_ship_class) {
            fallback.push_back(i);
            continue;
        }
        const bool is_player = static_cast<int64_t>(i) == in.player_row;
        const std::optional<std::pair<double, double>> warp_glow =
            is_player ? in.player_warp : std::nullopt;

        // The poll. Computed into locals: nothing is written before every
        // read below has succeeded (a row either takes the update here or
        // none of it).
        const bool reset = !s->last_set || now < s->last_now;
        double next_poll = s->next_poll;
        if (reset) {
            next_poll = now + kAiGlowPollS *
                                  static_cast<double>(s->stagger + 1) / 4.0;
        } else if (!(is_player || warp_glow || s->warp_live)) {
            if (now < next_poll) {
                s->last_now = now;  // self._last_now = now; return
                cache.served(*s);
                continue;
            }
            next_poll += kAiGlowPollS;
            if (next_poll <= now) next_poll = now + kAiGlowPollS;
        }

        // Every read: commanded_impulse_frac, then per region glow_state
        // (IsDestroyed, unpowered, IsDisabled) and _condition_frac.
        double target = 0.0;
        reads.clear();
        try {
            target = commanded_impulse_frac(
                m, *o, is_player ? in.player_throttle : std::nullopt);
            for (const GlowCache::Region& g : s->regions) {
                const SubsystemRow* sub =
                    (g.spec.sub < 0) ? nullptr : m.subsystem(g.spec.sub);
                if (!sub) throw RenderUnanswerable("region subsystem is gone");
                Read rd;
                rd.state = glow_state_of(m, *sub);
                rd.cond = condition_percentage(m, *sub);
                reads.push_back(rd);
            }
        } catch (const UnnamedRef&) {
            // A region subsystem's ref the mirror cannot name, or a
            // Property MaxCondition its row could not hold: refused, no
            // Python (native App layer Stage 3e Task 6; our design). Its
            // registration is kept (nothing of the call happened to it).
            if (refused) {
                cache.served(*s);
                refused->push_back(i);
            } else {
                fallback.push_back(i);
            }
            continue;
        } catch (const std::exception&) {
            fallback.push_back(i);
            continue;
        }

        s->last_set = true;
        s->last_now = now;
        s->next_poll = next_poll;
        if (reset) {
            s->imp_start = s->imp_target = target;
            s->imp_t0 = now;
        } else if (target != s->imp_target) {
            s->imp_start =
                glow_eased_frac(s->imp_start, s->imp_target, s->imp_t0, now);
            s->imp_target = target;
            s->imp_t0 = now;
        }

        bool warp_live = false;
        for (size_t k = 0; k < s->regions.size(); ++k) {
            GlowCache::Region& g = s->regions[k];
            int8_t state = reads[k].state;
            const double cond = reads[k].cond;
            if (g.cond_set && cond < g.cond) {
                if (now >= g.dmg_until) g.dmg_start = g.dmg_until = now;
                g.dmg_until += damage_flicker_secs(g.cond - cond);
            }
            g.cond_set = true;
            g.cond = cond;
            double etime;
            std::pair<double, double> df;
            if (state == GlowCache::kHealthy && now < g.dmg_until) {
                state = GlowCache::kDamaged;
                etime = g.dmg_start;
                df = dim_and_flicker(GlowCache::kDisabled);
            } else {
                etime = glow_edge(g.prev, state, g.etime, now);
                df = dim_and_flicker(state);
            }
            // (dim, etime, flick) != reg["pushed_dim"]
            if (!g.dim_set || df.first != g.dim || etime != g.dim_etime ||
                df.second != g.dim_flick) {
                GlowOp op{GlowOpKind::Dim, i, g.spec.idx};
                op.a = df.first;
                op.b = etime;
                op.c = df.second;
                ops.push_back(op);
                g.dim_set = true;
                g.dim = df.first;
                g.dim_etime = etime;
                g.dim_flick = df.second;
            }
            g.prev = state;
            g.etime = etime;
            if (g.spec.boost) {
                const bool healthy = state == GlowCache::kHealthy;
                const double ks = healthy ? s->imp_start : 0.0;
                const double kt = healthy ? s->imp_target : 0.0;
                const double k0 = healthy ? s->imp_t0 : 0.0;
                if (!g.imp_set || ks != g.imp_start || kt != g.imp_target ||
                    k0 != g.imp_t0 || healthy != g.imp_powered) {
                    GlowOp op{GlowOpKind::Impulse, i, g.spec.idx};
                    op.a = ks;
                    op.b = kt;
                    op.c = k0;
                    op.powered = healthy;
                    ops.push_back(op);
                    g.imp_set = true;
                    g.imp_start = ks;
                    g.imp_target = kt;
                    g.imp_t0 = k0;
                    g.imp_powered = healthy;
                }
            } else if (g.spec.warp) {
                const double drive = warp_glow ? warp_glow->first : 0.0;
                const double burst = warp_glow ? warp_glow->second : 0.0;
                const double gain = (state == GlowCache::kHealthy)
                                        ? glow_warp_gain(drive, burst, now)
                                        : 1.0;
                if (gain != 1.0 || !g.wgain_known || g.wgain != 1.0) {
                    GlowOp op{GlowOpKind::Gain, i, g.spec.idx};
                    op.a = gain;
                    ops.push_back(op);
                    g.wgain_known = true;
                    g.wgain = gain;
                    warp_live = warp_live || gain != 1.0;
                }
            }
        }
        s->warp_live = warp_live;
        cache.served(*s);
    }
    cache.end_call();
}

// ── Item E: emitter lights ───────────────────────────────────────────────

double impulse_gain(double frac, double now, bool powered) {
    if (!powered) return 1.0;
    frac = clamp01(frac);
    const double base = kGainIdle + (kGainMax - kGainIdle) * frac;
    const double amp = kPulseAmp * frac;
    const double pulse =
        1.0 + amp * py_sin(2.0 * kPi * kPulseFreqHz * now);
    return base * pulse;
}

void EmitterStore::forget_handle(int64_t h) {
    for (auto it = entries_.begin(); it != entries_.end();) {
        bool hit = it->second.ship == h;
        for (const EmitterSpec& e : it->second.emitters)
            hit = hit || e.sub == h;
        if (hit)
            it = entries_.erase(it);
        else
            ++it;
    }
}

EmitterStore& emitter_store() {
    static EmitterStore s;
    return s;
}

namespace {

// Thrown inside a row: the row falls back, whole.
struct EmitterUnanswerable : std::runtime_error {
    using std::runtime_error::runtime_error;
};

// light_emitters.resolve_emitter_intensity(spec, sub, now, throttle_frac=
// frac, is_impulse, powered=True, phase, is_warp, warp_glow), with `state`
// glow_state(sub). nullopt is Python's None (off).
std::optional<double> emitter_intensity(
    const EmitterSpec& e, int8_t state, double now, double frac,
    const std::optional<std::pair<double, double>>& warp_glow) {
    // Offline (no power, 2026-11-13) is off, like destroyed.
    if (state == GlowCache::kDestroyed || state == GlowCache::kOffline)
        return std::nullopt;
    double out = e.base;
    if (state == GlowCache::kDisabled)
        out = e.base * emitter_flicker(now, e.phase);
    if (e.is_impulse)
        out *= impulse_gain(frac, now, state == GlowCache::kHealthy);
    if (e.is_warp && warp_glow && state == GlowCache::kHealthy)
        out *= glow_warp_gain(warp_glow->first, warp_glow->second, now);
    if (out <= 0.0) return std::nullopt;
    return out;
}

// host_loop._part_pose_at(ship, iid, spec["position"]) past its severed
// structure-part test and with no detached part the table cannot show (both
// the caller's): the pose the light rides, nullptr for none (the light
// unchanged); `severed` for a detached part. Throws where the mirror cannot
// answer.
const PartPose* emitter_part_pose(const Mirror& m, const ObjectRow& o,
                                  const EmitterShip& reg, const EmitterSpec& e,
                                  bool& severed) {
    severed = false;
    // names = articulation.posed_part_names(ship); `if not names: None`.
    if (!reg.rigged) {
        // Registered with no names: posed parts now mean names it never saw.
        if (o.has_posed_parts)
            throw EmitterUnanswerable("posed parts on an unrigged ship");
        return nullptr;
    }
    if (reg.part_gen != m.part_gen())
        throw EmitterUnanswerable("emitter part slots are stale");
    // name = part_for_mount(leaf, position, iid); None -> None. Then
    // is_detached(name) -> severed (not here for a part outside the table:
    // the caller's detached_unseen), `name not in names` -> None.
    if (e.slot == kEmitterNoPart || e.slot == kEmitterUnlistedPart)
        return nullptr;
    // Unposed: every pose is the NIF pose (and no part detached: as above).
    if (!o.has_posed_parts) return nullptr;
    const auto i = static_cast<size_t>(e.slot);
    if (i >= o.part_poses.size())
        throw EmitterUnanswerable("emitter part slot past the pose table");
    const PartPose& p = o.part_poses[i];
    if (p.detached) {
        severed = true;
        return nullptr;
    }
    // part_pose.is_identity(pose) -> None.
    if (p.identity) return nullptr;
    return &p;
}

}  // namespace

// host_loop._build_emitter_light_render_data, per ship.
void render_feed_emitter_lights(
    const Mirror& m, const DarkState& dark, const EmitterStore& store,
    const std::vector<EmitterRow>& rows, const EmitterInputs& in,
    std::vector<EmitterLight>& out,
    std::vector<std::pair<size_t, EmitterFallback>>& fallback,
    std::vector<std::pair<size_t, std::string>>* reasons) {
    static const FrameTable kNoFrames;
    const FrameTable& frames = in.frames ? *in.frames : kNoFrames;
    std::vector<EmitterLight> lights;  // one row's, appended once whole
    for (size_t i = 0; i < rows.size(); ++i) {
        const EmitterRow& r = rows[i];
        const EmitterShip* reg = store.find(r.iid);
        if (!reg || reg->ship != r.ship) {
            fallback.emplace_back(i, EmitterFallback::Unregistered);
            continue;
        }
        const ObjectRow* o = m.object(r.ship);
        if (!o || !o->is_ship_class) {
            fallback.emplace_back(i, EmitterFallback::Unanswerable);
            if (reasons) reasons->emplace_back(i, "ship row is not a ship class");
            continue;
        }
        // _glow_maps.is_dark(ship): DisableGlowAlphaMaps / global glow off.
        if (dark.is_dark(r.ship)) continue;
        lights.clear();
        try {
            // loc = ship.GetWorldLocation(): the LIVE transform slot (the
            // transform_point binding's read). An invalid one raises there
            // (StaleHandleError: logged, the ship skipped): Python's.
            if (o->xform_index < 0 || o->xform_gen < 0 ||
                o->xform_index > std::numeric_limits<uint32_t>::max() ||
                o->xform_gen > std::numeric_limits<uint32_t>::max())
                throw EmitterUnanswerable("ship has no transform");
            const auto xi = static_cast<uint32_t>(o->xform_index);
            const auto xg = static_cast<uint32_t>(o->xform_gen);
            if (!m.store().valid(xi, xg))
                throw EmitterUnanswerable("ship transform is invalid");
            const auto& t = m.store().at(xi);
            const Vec3 loc{t.pos[0], t.pos[1], t.pos[2]};
            // frac = commanded_impulse_frac(ship): no override, the player
            // included (the Python body passes none).
            const double frac = commanded_impulse_frac(m, *o, std::nullopt);
            // hull = frames.in_view(view, containing_set(ship), loc)
            const std::optional<Vec3> hull =
                detail::in_view(m, frames, in.view, o->_containing_set, loc);
            if (!hull) continue;
            const std::optional<double> fade =
                dyn_light_camera_fade(in.eye, in.fade_start, in.cull, *hull);
            if (!fade) continue;
            const std::optional<std::pair<double, double>> wg =
                static_cast<int64_t>(i) == in.player_row ? in.player_warp
                                                         : std::nullopt;
            // severed = hull_breakup.severed_mask(iid): a structure part
            // gone sends the ship to Python (its point labels).
            if (r.severed != 0)
                throw EmitterUnanswerable("a structure part is severed");
            if (r.detached_unseen)
                throw EmitterUnanswerable("a detached part the table hides");
            for (const EmitterSpec& e : reg->emitters) {
                const SubsystemRow* sub =
                    (e.sub < 0) ? nullptr : m.subsystem(e.sub);
                if (!sub) throw EmitterUnanswerable("subsystem is gone");
                const std::optional<double> inten = emitter_intensity(
                    e, glow_state_of(m, *sub), in.now, frac, wg);
                if (!inten) continue;
                bool severed = false;
                const PartPose* pose =
                    emitter_part_pose(m, *o, *reg, e, severed);
                if (severed) continue;  // its part has been shot off
                EmitterLight l{i,          e.kind,       e.position,
                               e.position_b, e.color,    e.direction,
                               e.up,       e.radius,     e.intensity,
                               e.spot_tan_x, e.spot_tan_y};
                if (pose) {
                    // part_pose.apply on the points, apply_vector on the
                    // directions, for the keys the kind has.
                    l.position = apply_part_pose(*pose, l.position);
                    if (e.kind == EmitterSpec::Strip)
                        l.position_b = apply_part_pose(*pose, l.position_b);
                    if (e.kind == EmitterSpec::Cone) {
                        l.direction =
                            detail::mult_matrix_left(pose->r, l.direction);
                        l.up = detail::mult_matrix_left(pose->r, l.up);
                    }
                }
                l.intensity = *inten * *fade;
                lights.push_back(l);
            }
        } catch (const std::exception& e) {
            // EmitterUnanswerable, RenderUnanswerable, FramesUnanswerable.
            // The routine transients are named; the rest carry their text.
            const std::string why = e.what();
            const bool routine =
                why == "emitter part slots are stale" ||
                why == "a structure part is severed" ||
                why == "a detached part the table hides";
            fallback.emplace_back(i, routine ? EmitterFallback::Routine
                                             : EmitterFallback::Unanswerable);
            if (reasons && !routine) reasons->emplace_back(i, why);
            continue;
        }
        out.insert(out.end(), lights.begin(), lights.end());
    }
}

}  // namespace dauntless::combat
