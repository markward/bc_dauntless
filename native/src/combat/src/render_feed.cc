// The native render feed's cloak and running-light items -- see
// render_feed.h. Each step names the Python it stands for.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/render_feed.h"

#include "dauntless/combat/py_math.h"
#include "dauntless/combat/sensor_detect.h"
#include "frames_internal.h"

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

// A ShipClass row whose IsDead is the real one: the only kind of object the
// items answer for (anything else: the Python body).
const ObjectRow* ship_row(const Mirror& m, int64_t h) {
    const ObjectRow* o = m.object(h);
    if (!o || !o->is_ship_class || !o->has_cloak_getter ||
        !o->has_real_is_dead)
        return nullptr;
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
            out.fallback.push_back(r.iid);
            continue;
        }
        // cloak = ship.GetCloakingSubsystem(); None -> continue
        bool none = false;
        const SubsystemRow* c =
            sub_ref(m, o->_cloaking_subsystem, kPowerKindCloak, none);
        if (none) continue;
        if (!c) {
            out.fallback.push_back(r.iid);
            continue;
        }
        const double frac = cloak_transition_fraction(*c);
        if (frac <= 0.0) continue;              // fully decloaked: no shell
        out.hide.push_back(r.iid);
        // bool(cloak.IsCloaked()) and ship is not player: invisible enemy
        if (c->_cloak_state == kCloakCloaked && r.ship != player) continue;
        out.push.emplace_back(r.iid, frac);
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
            fallback.push_back(r.iid);
            continue;
        }
        // The power plant is read first so a row the mirror cannot answer
        // falls back whatever the early-outs below would have said.
        bool none = false;
        const SubsystemRow* p =
            sub_ref(m, o->_power_subsystem, kPowerKindPlant, none);
        if (!p && !none) {
            fallback.push_back(r.iid);
            continue;
        }
        // DamageableObject.IsDying / IsDead
        const bool dying =
            (o->_dying != 0) || (o->_life_time < kDyingThreshold);
        if (dying || o->_dead != 0) {
            levels.emplace_back(r.iid, 0.0);
            continue;
        }
        if (dark.is_dark(r.ship)) {
            levels.emplace_back(r.iid, 0.0);
            continue;
        }
        // subsystem_glow.glow_state: destroyed dominates disabled; None is
        // healthy. (Its dev-only forced state is the caller's: such a frame
        // runs the Python body.)
        double level = 1.0;
        if (p) {
            if (subsystem_is_destroyed(*p)) {
                levels.emplace_back(r.iid, 0.0);
                continue;
            }
            if (subsystem_is_disabled(*p)) level = emitter_flicker(now, r.phase);
        }
        auto it = cloak_fracs.find(r.iid);
        const double cf = (it != cloak_fracs.end()) ? it->second : 0.0;
        const double frac = py_min(1.0, py_max(0.0, cf));
        levels.emplace_back(r.iid, level * (1.0 - frac));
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
        if (!o || !o->is_ship_class || !o->has_real_is_dead ||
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

}  // namespace dauntless::combat
