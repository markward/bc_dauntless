// The native defensive-cloak controller -- see defensive_cloak.h. step()
// ports tick_defensive_cloak and _update_ship (tests/helpers/
// cloak_warp_oracle.py, the frozen reference) statement by statement and in
// the same order: keep them in step.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/defensive_cloak.h"

#include <algorithm>
#include <optional>
#include <stdexcept>

#include "dauntless/combat/sensor_detect.h"

namespace dauntless::combat::defensive_cloak {

const char* defensive_refusal_name(DefensiveRefusal r) {
    switch (r) {
        case DefensiveRefusal::ROWLESS_SHIP: return "rowless_ship";
        case DefensiveRefusal::NOT_STOCK: return "not_stock";
        case DefensiveRefusal::CLOAK_REF: return "cloak_ref";
        case DefensiveRefusal::HULL: return "hull";
        case DefensiveRefusal::POWER: return "power";
        case DefensiveRefusal::kCount: break;
    }
    return nullptr;
}

namespace {

// CloakingSubsystem.CLOAK_*.
constexpr int64_t kDecloaked = 0, kCloaking = 1, kCloaked = 2,
                  kDecloaking = 3;

void refuse(DefensiveSession& s, DefensiveRefusal r) {
    ++s.refusals[static_cast<size_t>(r)];
}

void not_stock(DefensiveSession& s, int64_t h) {
    refuse(s, DefensiveRefusal::NOT_STOCK);
    s.not_stock.push_back(h);
}

void log(DefensiveSession& s, bool dev, int64_t ship, DefensiveLog code,
         double pct = 0.0) {
    if (dev)
        s.entries.push_back({DefensiveEffect::LOG, ship, code, pct});
}

// _forget(sid, cooldown): hiding and elapsed dropped; a cooldown > 0 set.
void forget(Mirror& m, int64_t h, double cooldown = 0.0) {
    const ObjectRow& o = *m.object(h);
    if (cooldown > 0.0)
        m.set_defensive(h, 0, 0.0, 1, cooldown);
    else
        m.set_defensive(h, 0, 0.0, o.def_cooldown_set, o.def_cooldown);
}

// The row a ref names, or nullptr (-2, or a freed row).
const SubsystemRow* sub_of(const Mirror& m, int64_t ref) {
    return ref == kRefUnrepresentable ? nullptr : m.subsystem(ref);
}

// CloakingSubsystem.StartCloaking's state change; the entry stands for the
// rest of it.
void start_cloaking(Mirror& m, DefensiveSession& s, int64_t ch,
                    const SubsystemRow& c) {
    const int64_t state = c.cloak()._cloak_state;
    if (state == kCloaked || state == kCloaking) return;
    m.set_i(ch, Field::_cloak_state, kCloaking);
    m.set_f(ch, Field::_transition_elapsed, 0.0);
    s.entries.push_back({DefensiveEffect::CLOAK_BEGIN, ch});
}

// CloakingSubsystem.StopCloaking's state change, likewise.
void stop_cloaking(Mirror& m, DefensiveSession& s, int64_t ch,
                   const SubsystemRow& c) {
    const int64_t state = c.cloak()._cloak_state;
    if (state == kDecloaked || state == kDecloaking) return;
    m.set_i(ch, Field::_cloak_state, kDecloaking);
    m.set_f(ch, Field::_transition_elapsed, 0.0);
    s.entries.push_back({DefensiveEffect::DECLOAK_BEGIN, ch});
}

// _reserve_recovered(ship). nullopt: refused.
std::optional<bool> reserve_recovered(const Mirror& m, const ObjectRow& o,
                                      DefensiveSession& s) {
    const int64_t ph = o._power_subsystem;
    if (ph == -1) return true;  // power is None
    const SubsystemRow* p = sub_of(m, ph);
    if (p == nullptr) {
        refuse(s, DefensiveRefusal::POWER);
        return std::nullopt;
    }
    if (!(p->def_sub_roles & kRolePower)) {
        not_stock(s, ph);
        return std::nullopt;
    }
    // limit = GetBackupBatteryLimit(): _prop_f, 0.0 with no property, else
    // `float(data-bag value or 0.0)` (power_props_ok: read exactly so).
    double limit = 0.0;
    if (p->_property != -1) {
        const PropertyRecord* prop = p->_property == kRefUnrepresentable
                                      ? nullptr
                                      : m.property(p->_property);
        if (prop == nullptr || prop->power_props_ok != 1) {
            refuse(s, DefensiveRefusal::POWER);
            return std::nullopt;
        }
        limit = prop->BackupBatteryLimit;
    }
    if (limit == 0.0) return true;  // `not limit` (a NaN is truthy)
    const double reserve = p->plant()._backup_battery_power;
    return reserve >= kReentryReserveFraction * limit;
}

void update_ship(Mirror& m, DefensiveSession& s, int64_t h, double dt,
                 bool dev) {
    const ObjectRow& o = *m.object(h);
    if (!o.def_ship_stock) return not_stock(s, h);
    // ai = ship.GetAI(): never the player.
    if (o.has_ai == 0) return forget(m, h);
    // _functional_cloak(ship)
    const int64_t ch = o._cloaking_subsystem;
    if (ch == -1) return forget(m, h);
    const SubsystemRow* c = sub_of(m, ch);
    if (c == nullptr) return refuse(s, DefensiveRefusal::CLOAK_REF);
    if (!(c->def_sub_roles & kRoleCloak)) return not_stock(s, ch);
    if (subsystem_is_disabled(*c) || subsystem_is_destroyed(*c))
        return forget(m, h);
    // _hull_pct(ship)
    const int64_t hh = o._hull;
    if (hh == -1) return;
    const SubsystemRow* hull = sub_of(m, hh);
    if (hull == nullptr) return refuse(s, DefensiveRefusal::HULL);
    if (!(hull->def_sub_roles & kRoleHull)) return not_stock(s, hh);
    double pct = 0.0;
    try {
        pct = condition_percentage(m, *hull);
    } catch (const std::invalid_argument&) {
        return refuse(s, DefensiveRefusal::HULL);
    }

    if (o.def_hiding) {
        const double elapsed = o.def_elapsed + dt;
        m.set_defensive(h, o.def_hiding, elapsed, o.def_cooldown_set,
                        o.def_cooldown);
        // Exit conditions (forced-out / healed / timed-out).
        const int64_t state = c->cloak()._cloak_state;
        if (!(state == kCloaking || state == kCloaked)) {
            forget(m, h);
            return log(s, dev, h, DefensiveLog::FORCED_OUT);
        }
        if (pct >= kFitToFightThreshold) {
            stop_cloaking(m, s, ch, *c);
            forget(m, h);
            return log(s, dev, h, DefensiveLog::REPAIRED, pct);
        }
        if (elapsed >= kTimeoutS) {
            stop_cloaking(m, s, ch, *c);
            forget(m, h, kCooldownS);
            log(s, dev, h, DefensiveLog::TIMEOUT);
        }
        return;
    }

    // NORMAL: run down any post-timeout re-hide cooldown.
    if (o.def_cooldown_set) {
        const double left = o.def_cooldown - dt;
        if (left <= 0.0)
            m.set_defensive(h, o.def_hiding, o.def_elapsed, 0, 0.0);
        else
            m.set_defensive(h, o.def_hiding, o.def_elapsed, 1, left);
    }

    // Enter: crippled + in combat (has a target), reserve recovered, not
    // cooling down.
    if (pct < kCloakHullThreshold && o.has_target) {
        if (o.def_cooldown_set) return;
        const std::optional<bool> ok = reserve_recovered(m, o, s);
        if (!ok || !*ok) return;
        start_cloaking(m, s, ch, *c);
        m.set_defensive(h, 1, 0.0, o.def_cooldown_set, o.def_cooldown);
        log(s, dev, h, DefensiveLog::HIDE, pct);
    }
}

}  // namespace

DefensiveSession step(Mirror& m, std::span<const int64_t> ships, double dt,
                      bool dev) {
    DefensiveSession s;
    std::vector<int64_t> keep;
    keep.reserve(ships.size());
    for (const int64_t h : ships) {
        if (h < 0 || m.object(h) == nullptr) {
            refuse(s, DefensiveRefusal::ROWLESS_SHIP);
            continue;
        }
        keep.push_back(h);
        update_ship(m, s, h, dt, dev);
    }
    // Drop state for ships that left play (the whole snapshot is live).
    std::sort(keep.begin(), keep.end());
    m.prune_defensive(keep);
    return s;
}

bool hiding(const Mirror& m, int64_t ship) {
    if (ship < 0) return false;
    const ObjectRow* o = m.object(ship);
    return o != nullptr && o->def_hiding != 0;
}

}  // namespace dauntless::combat::defensive_cloak
