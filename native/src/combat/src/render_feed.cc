// The native render feed's cloak and running-light items -- see
// render_feed.h. Each step names the Python it stands for.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/render_feed.h"

#include "dauntless/combat/py_math.h"
#include "dauntless/combat/sensor_detect.h"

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

}  // namespace dauntless::combat
