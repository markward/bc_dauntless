// The native defensive-cloak controller (defensive_cloak.h) on hand-built
// mirror rows: entering, the three ways out, the cooldown, the reserve gate,
// StartCloaking / StopCloaking acting or not, multiplicity, the prune and
// the tracked list, the dev trace, and THE REFUSALS. The Python side,
// against the frozen oracle, is tests/unit/test_stage4d_defensive_cloak.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

#include "dauntless/combat/defensive_cloak.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::defensive_cloak;
using dauntless::TransformStore;

namespace {

constexpr double kDt = 1.0 / 60.0;

struct World {
    TransformStore store;
    Mirror m{store};
    std::vector<int64_t> ships;
    int64_t target = -1;

    // A crippled (hull `pct`), AI-driven ship with a functional cloak and a
    // target; no power plant.
    int64_t ship(double pct = 0.2, bool ai = true, bool has_target = true) {
        const int64_t h = m.register_row(Kind::Object);
        m.set_i(h, Field::is_ship_class, 1);
        m.set_i(h, Field::def_ship_stock, 1);
        m.set_i(h, Field::has_ai, ai ? 1 : 0);
        m.set_i(h, Field::has_target, has_target ? 1 : 0);
        const int64_t c = sub(SubsystemKind::Cloak);
        m.set_f(c, Field::_max_condition, 100.0);
        m.set_f(c, Field::_condition, 100.0);
        m.set_f(c, Field::_disabled_percentage, 0.5);
        m.set_ref(h, Field::_cloaking_subsystem, c);
        const int64_t hull = sub(SubsystemKind::None);
        m.set_f(hull, Field::_max_condition, 1000.0);
        m.set_f(hull, Field::_condition, 1000.0 * pct);
        m.set_ref(h, Field::_hull, hull);
        ships.push_back(h);
        return h;
    }

    // A subsystem row of `kind` (its kind record made by one of its
    // fields' writes, as a stand-in's is: subsystem_members.h).
    int64_t sub(SubsystemKind kind) {
        const int64_t s = m.register_row(Kind::Subsystem);
        if (kind == SubsystemKind::Cloak) m.set_i(s, Field::_cloak_state, 0);
        if (kind == SubsystemKind::PowerPlant) m.set_f(s, Field::_backup_battery_power, 0.0);
        return s;
    }

    // A power plant whose backup limit is `limit` and reserve `reserve`.
    int64_t plant(int64_t ship, double limit, double reserve) {
        const int64_t p = sub(SubsystemKind::PowerPlant);
        const int64_t prop = m.register_row(Kind::Property);
        m.set_f(prop, Field::BackupBatteryLimit, limit);
        m.set_i(prop, Field::power_props_ok, 1);
        m.set_ref(p, Field::_property, prop);
        m.set_f(p, Field::_backup_battery_power, reserve);
        m.set_ref(ship, Field::_power_subsystem, p);
        return p;
    }

    int64_t cloak(int64_t ship) {
        return m.get_ref(ship, Field::_cloaking_subsystem);
    }
    int64_t hull(int64_t ship) { return m.get_ref(ship, Field::_hull); }
    int64_t state(int64_t ship) {
        return m.get_i(cloak(ship), Field::_cloak_state);
    }
    void set_pct(int64_t ship, double pct) {
        m.set_f(hull(ship), Field::_condition, 1000.0 * pct);
    }
    const ObjectRow& row(int64_t ship) { return *m.object(ship); }

    DefensiveSession run(double dt = kDt, bool dev = false) {
        return step(m, ships, dt, dev);
    }
};

size_t count(const DefensiveSession& s, DefensiveRefusal r) {
    return s.refusals[static_cast<size_t>(r)];
}

std::vector<DefensiveEffect> kinds(const DefensiveSession& s) {
    std::vector<DefensiveEffect> out;
    for (const DefensiveEntry& e : s.entries) out.push_back(e.kind);
    return out;
}

}  // namespace

TEST(DefensiveCloak, ACrippledShipWithATargetHides) {
    World w;
    const int64_t a = w.ship(0.2);
    w.m.set_f(w.cloak(a), Field::_transition_elapsed, 0.75);
    const DefensiveSession s = w.run();
    EXPECT_EQ(w.state(a), 1);  // CLOAKING
    EXPECT_EQ(w.m.get_f(w.cloak(a), Field::_transition_elapsed), 0.0);
    ASSERT_EQ(s.entries.size(), 1u);  // no dev: no LOG
    EXPECT_EQ(s.entries[0].kind, DefensiveEffect::CLOAK_BEGIN);
    EXPECT_EQ(s.entries[0].subject, w.cloak(a));
    EXPECT_EQ(w.row(a).def_hiding, 1);
    EXPECT_EQ(w.row(a).def_elapsed, 0.0);
    EXPECT_TRUE(hiding(w.m, a));
}

TEST(DefensiveCloak, TheDevTraceFollowsItsEvent) {
    World w;
    const int64_t a = w.ship(0.2);
    const DefensiveSession s = w.run(kDt, true);
    ASSERT_EQ(kinds(s), (std::vector<DefensiveEffect>{
                            DefensiveEffect::CLOAK_BEGIN,
                            DefensiveEffect::LOG}));
    EXPECT_EQ(s.entries[1].subject, a);
    EXPECT_EQ(s.entries[1].code, DefensiveLog::HIDE);
    EXPECT_EQ(s.entries[1].pct, 0.2);
}

TEST(DefensiveCloak, AHealthyOrTargetlessShipStays) {
    World w;
    const int64_t healthy = w.ship(0.35);       // not < 0.35
    const int64_t alone = w.ship(0.1, true, false);
    EXPECT_TRUE(w.run().entries.empty());
    EXPECT_FALSE(hiding(w.m, healthy));
    EXPECT_FALSE(hiding(w.m, alone));
}

TEST(DefensiveCloak, AlreadyCloakingHidesWithNoEvent) {
    World w;
    const int64_t a = w.ship(0.2);
    w.m.set_i(w.cloak(a), Field::_cloak_state, 2);  // CLOAKED
    EXPECT_TRUE(w.run().entries.empty());
    EXPECT_TRUE(hiding(w.m, a));
    EXPECT_EQ(w.state(a), 2);
}

TEST(DefensiveCloak, NoAiOrALostCloakForgetsButKeepsTheCooldown) {
    World w;
    const int64_t a = w.ship(0.2, false);
    w.m.set_defensive(a, 1, 5.0, 1, 30.0);
    EXPECT_TRUE(w.run().entries.empty());
    EXPECT_EQ(w.row(a).def_hiding, 0);
    EXPECT_EQ(w.row(a).def_elapsed, 0.0);
    EXPECT_EQ(w.row(a).def_cooldown_set, 1);
    EXPECT_EQ(w.row(a).def_cooldown, 30.0);  // not run down: forgotten
    for (const char* how : {"disabled", "destroyed", "none"}) {
        World v;
        const int64_t b = v.ship(0.2);
        v.m.set_defensive(b, 1, 5.0, 0, 0.0);
        if (std::string(how) == "disabled")
            v.m.set_f(v.cloak(b), Field::_condition, 50.0);  // <= 0.5 * 100
        else if (std::string(how) == "destroyed")
            v.m.set_i(v.cloak(b), Field::_destroyed, 1);
        else
            v.m.set_ref(b, Field::_cloaking_subsystem, -1);
        EXPECT_TRUE(v.run().entries.empty()) << how;
        EXPECT_FALSE(hiding(v.m, b)) << how;
    }
}

TEST(DefensiveCloak, NoHullLeavesTheStateAlone) {
    World w;
    const int64_t a = w.ship(0.2);
    w.m.set_defensive(a, 1, 5.0, 0, 0.0);
    w.m.set_ref(a, Field::_hull, -1);
    EXPECT_TRUE(w.run().entries.empty());
    EXPECT_EQ(w.row(a).def_hiding, 1);
    EXPECT_EQ(w.row(a).def_elapsed, 5.0);  // not even advanced
}

TEST(DefensiveCloak, ForcedOutWhenTheCloakStoppedTrying) {
    World w;
    const int64_t a = w.ship(0.2);
    w.m.set_defensive(a, 1, 5.0, 0, 0.0);
    w.m.set_i(w.cloak(a), Field::_cloak_state, 3);  // DECLOAKING
    const DefensiveSession s = w.run(kDt, true);
    ASSERT_EQ(kinds(s), (std::vector<DefensiveEffect>{DefensiveEffect::LOG}));
    EXPECT_EQ(s.entries[0].code, DefensiveLog::FORCED_OUT);
    EXPECT_FALSE(hiding(w.m, a));
    EXPECT_EQ(w.row(a).def_cooldown_set, 0);
}

TEST(DefensiveCloak, HealedAtTheFitThresholdDecloaks) {
    World w;
    const int64_t a = w.ship(0.2);
    w.m.set_defensive(a, 1, 5.0, 0, 0.0);
    w.m.set_i(w.cloak(a), Field::_cloak_state, 2);
    w.set_pct(a, 0.6999);
    EXPECT_TRUE(w.run().entries.empty());
    EXPECT_EQ(w.row(a).def_elapsed, 5.0 + kDt);
    w.set_pct(a, 0.7);  // >= 0.70
    const DefensiveSession s = w.run(kDt, true);
    ASSERT_EQ(kinds(s), (std::vector<DefensiveEffect>{
                            DefensiveEffect::DECLOAK_BEGIN,
                            DefensiveEffect::LOG}));
    EXPECT_EQ(s.entries[0].subject, w.cloak(a));
    EXPECT_EQ(s.entries[1].code, DefensiveLog::REPAIRED);
    EXPECT_EQ(s.entries[1].pct, 0.7);
    EXPECT_EQ(w.state(a), 3);  // DECLOAKING
    EXPECT_FALSE(hiding(w.m, a));
}

TEST(DefensiveCloak, TimesOutAtSixtySecondsIntoACooldown) {
    World w;
    const int64_t a = w.ship(0.2);
    w.m.set_defensive(a, 1, 59.0, 0, 0.0);
    w.m.set_i(w.cloak(a), Field::_cloak_state, 1);
    const DefensiveSession s = w.run(1.0, true);  // 59 + 1 == 60
    ASSERT_EQ(kinds(s), (std::vector<DefensiveEffect>{
                            DefensiveEffect::DECLOAK_BEGIN,
                            DefensiveEffect::LOG}));
    EXPECT_EQ(s.entries[1].code, DefensiveLog::TIMEOUT);
    EXPECT_FALSE(hiding(w.m, a));
    EXPECT_EQ(w.row(a).def_cooldown_set, 1);
    EXPECT_EQ(w.row(a).def_cooldown, 60.0);
    // Cooling: it may not hide again, and the cooldown runs down...
    EXPECT_TRUE(w.run(30.0).entries.empty());
    EXPECT_EQ(w.row(a).def_cooldown, 30.0);
    // ...and at exactly 0 it goes, and the ship hides the same tick.
    w.m.set_i(w.cloak(a), Field::_cloak_state, 0);
    const DefensiveSession again = w.run(30.0);
    EXPECT_EQ(w.row(a).def_cooldown_set, 0);
    EXPECT_EQ(kinds(again), (std::vector<DefensiveEffect>{
                                DefensiveEffect::CLOAK_BEGIN}));
    EXPECT_TRUE(hiding(w.m, a));
}

TEST(DefensiveCloak, TheReserveGate) {
    struct Case { double limit, reserve; bool hides; };
    for (const Case c : {Case{0.0, 0.0, true}, Case{8000.0, 4000.0, true},
                         Case{8000.0, 3999.0, false},
                         Case{8000.0, 8000.0, true}}) {
        World w;
        const int64_t a = w.ship(0.2);
        w.plant(a, c.limit, c.reserve);
        w.run();
        EXPECT_EQ(hiding(w.m, a), c.hides) << c.limit << " " << c.reserve;
    }
    World w;  // a plant with no property: limit 0.0, ungated
    const int64_t a = w.ship(0.2);
    const int64_t p = w.plant(a, 8000.0, 0.0);
    w.m.set_ref(p, Field::_property, -1);
    w.run();
    EXPECT_TRUE(hiding(w.m, a));
}

TEST(DefensiveCloak, AShipListedTwiceIsDecidedTwice) {
    World w;
    const int64_t a = w.ship(0.2);
    w.ships.push_back(a);
    const DefensiveSession s = w.run();
    EXPECT_EQ(s.entries.size(), 1u);
    EXPECT_EQ(w.row(a).def_elapsed, 0.0 + kDt);  // the second visit hides
}

TEST(DefensiveCloak, ThePruneDropsShipsNotInTheSnapshot) {
    World w;
    const int64_t a = w.ship(0.2);
    const int64_t gone = w.ship(0.2, false);
    w.m.set_defensive(gone, 0, 0.0, 1, 30.0);
    w.run();
    EXPECT_EQ(w.row(gone).def_cooldown_set, 1);  // in play: kept
    w.ships = {a};
    w.run();
    EXPECT_EQ(w.row(gone).def_cooldown_set, 0);
    EXPECT_EQ(w.m.defensive_tracked(), (std::vector<int64_t>{a}));
    // A freed row drops out of the list.
    w.m.unregister_row(a);
    w.ships.clear();
    w.run();
    EXPECT_TRUE(w.m.defensive_tracked().empty());
}

TEST(DefensiveCloak, ClearDefensiveClearsEveryRow) {
    World w;
    const int64_t a = w.ship(0.2);
    const int64_t b = w.ship(0.2);
    w.m.set_defensive(a, 1, 3.0, 0, 0.0);
    w.m.set_defensive(b, 0, 0.0, 1, 3.0);
    w.m.clear_defensive();
    EXPECT_EQ(w.row(a).def_hiding, 0);
    EXPECT_EQ(w.row(a).def_elapsed, 0.0);
    EXPECT_EQ(w.row(b).def_cooldown_set, 0);
    EXPECT_TRUE(w.m.defensive_tracked().empty());
}

TEST(DefensiveCloak, TheGenericSettersRefuseTheState) {
    World w;
    const int64_t a = w.ship();
    EXPECT_THROW(w.m.set_i(a, Field::def_hiding, 1), std::invalid_argument);
    EXPECT_THROW(w.m.set_i(a, Field::def_cooldown_set, 1),
                 std::invalid_argument);
    EXPECT_THROW(w.m.set_f(a, Field::def_elapsed, 1.0),
                 std::invalid_argument);
    EXPECT_THROW(w.m.set_f(a, Field::def_cooldown, 1.0),
                 std::invalid_argument);
}

TEST(DefensiveCloak, Refusals) {
    World w;
    const int64_t odd_ship = w.ship(0.2);
    w.m.set_i(odd_ship, Field::def_ship_stock, 0);
    // A cloak slot holding a subsystem of another kind, and a power slot
    // holding a cloak (C runtime phase 2 Task 10: the kind is checked, the
    // class is not).
    const int64_t odd_cloak = w.ship(0.2);
    w.m.set_ref(odd_cloak, Field::_cloaking_subsystem, w.sub(SubsystemKind::None));
    const int64_t odd_power = w.ship(0.2);
    w.m.set_ref(odd_power, Field::_power_subsystem, w.sub(SubsystemKind::Cloak));
    const int64_t bad_cloak = w.ship(0.2);
    w.m.set_ref(bad_cloak, Field::_cloaking_subsystem, kRefUnrepresentable);
    const int64_t bad_hull = w.ship(0.2);
    w.m.set_ref(bad_hull, Field::_hull, kRefUnrepresentable);
    const int64_t bad_prop = w.ship(0.2);
    const int64_t p = w.plant(bad_prop, 8000.0, 8000.0);
    w.m.set_i(w.m.get_ref(p, Field::_property), Field::power_props_ok, 0);
    const int64_t bad_max = w.ship(0.2);
    const int64_t hp = w.m.register_row(Kind::Property);
    w.m.set_i(hp, Field::MaxCondition_ok, 0);
    w.m.set_ref(w.hull(bad_max), Field::_property, hp);
    w.ships.push_back(-1);
    const DefensiveSession s = w.run();
    EXPECT_TRUE(s.entries.empty());
    EXPECT_EQ(count(s, DefensiveRefusal::NOT_STOCK), 3u);
    EXPECT_EQ(s.not_stock,
              (std::vector<int64_t>{odd_ship, w.cloak(odd_cloak),
                                    w.m.get_ref(odd_power,
                                                Field::_power_subsystem)}));
    EXPECT_EQ(count(s, DefensiveRefusal::CLOAK_REF), 1u);
    EXPECT_EQ(count(s, DefensiveRefusal::HULL), 2u);
    EXPECT_EQ(count(s, DefensiveRefusal::POWER), 1u);
    EXPECT_EQ(count(s, DefensiveRefusal::ROWLESS_SHIP), 1u);
    for (const int64_t h : w.ships)
        if (h >= 0) EXPECT_FALSE(hiding(w.m, h));
    EXPECT_STREQ(defensive_refusal_name(DefensiveRefusal::HULL), "hull");
}
