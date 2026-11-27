// The subsystem stage's walk (subsystem_step.h) on hand-built mirror rows:
// its walk order, its pieces, the entries it queues and THE SKIPS (a piece
// the mirror cannot run). The Python side is
// tests/unit/test_native_subsystems_*.py and the goldens.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/subsystem_step.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

constexpr double kDt = 1.0 / 60.0;
constexpr double kHalf = 0.5;  // exact against the 1.0 s power interval

struct World {
    TransformStore store;
    Mirror m{store};

    // A ship whose four subsystems the mirror cannot name
    // (kRefUnrepresentable): each of its SHIELD, POWER, CLOAK and REPAIR
    // pieces is a REF skip, and it has no leaf, so no articulation
    // (the walk-order tests below).
    int64_t ship() {
        const int64_t h = bare_ship();
        m.set_ref(h, Field::_shield_subsystem, kRefUnrepresentable);
        m.set_ref(h, Field::_power_subsystem, kRefUnrepresentable);
        m.set_ref(h, Field::_cloaking_subsystem, kRefUnrepresentable);
        m.set_ref(h, Field::_repair_subsystem, kRefUnrepresentable);
        return h;
    }

    // A ship with no subsystems at all (every ref None: no call); shield()
    // gives it a generator. No leaf: no articulation.
    int64_t bare_ship() {
        auto [xi, xg] = store.alloc();
        return m.register_row(Kind::Object, xi, xg);
    }

    // A ShipClass row with no shield generator and no plant yet: plant()
    // gives it one, consumer() its consumers.
    int64_t power_ship() {
        auto [xi, xg] = store.alloc();
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_ship_class, 1);
        // Alive: every subsystem's offline test reaches its parent ship
        // (GetParentShip is every ShipSubsystem's, Stage 3e).
        m.set_i(h, Field::is_damageable, 1);
        m.set_f(h, Field::_life_time, 1.0e9);
        return h;
    }

    // A ShipClass row with no shield generator, plant, cloak or bay (all
    // None: no call); cloak() and bay() give it the last two. No
    // leaf: no articulation.
    int64_t stage_ship() {
        auto [xi, xg] = store.alloc();
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_ship_class, 1);
        // Alive: every subsystem's offline test reaches its parent ship
        // (GetParentShip is every ShipSubsystem's, Stage 3e).
        m.set_i(h, Field::is_damageable, 1);
        m.set_f(h, Field::_life_time, 1.0e9);
        return h;
    }

    // A healthy leaf subsystem: condition 1000 of 1000, disabled at half.
    int64_t healthy() {
        const int64_t h = m.register_row(Kind::Subsystem);
        m.set_f(h, Field::_max_condition, 1000.0);
        m.set_f(h, Field::_condition, 1000.0);
        m.set_f(h, Field::_disabled_percentage, 0.5);
        m.set_f(h, Field::_repair_complexity, 1.0);
        return h;
    }

    // A healthy cloak on `ship` in `state` (0 DECLOAKED, 1 CLOAKING, 2
    // CLOAKED, 3 DECLOAKING), its clock at `elapsed` of `duration`, the
    // stock 1000/s drain and a full reserve; MIN_RESERVE_TO_HOLD_CLOAK 0.
    int64_t cloak(int64_t ship, int64_t state, double elapsed,
                  double duration) {
        const int64_t h = healthy();
        m.set_i(h, Field::power_kind, 2);
        m.set_i(h, Field::_cloak_state, state);
        m.set_f(h, Field::_transition_elapsed, elapsed);
        m.set_f(h, Field::_transition_duration, duration);
        m.set_f(h, Field::CLOAK_RESERVE_DRAIN_PER_SECOND, 1000.0);
        m.set_f(h, Field::_backup_reserve, 5000.0);
        m.set_global_f(Global::MIN_RESERVE_TO_HOLD_CLOAK, 0.0);
        m.set_ref(ship, Field::_cloaking_subsystem, h);
        return h;
    }

    // A RepairSubsystemProperty read through its data bag.
    int64_t repair_prop(double points, int64_t teams) {
        const int64_t p = m.register_row(Kind::Property);
        m.set_f(p, Field::MaxRepairPoints, points);
        m.set_i(p, Field::NumRepairTeams, teams);
        m.set_i(p, Field::repair_props_ok, 1);
        m.set_i(p, Field::MaxCondition_ok, 1);
        return p;
    }

    // A repair bay on `ship`, at half condition (its percentage 0.5).
    int64_t bay(int64_t ship, int64_t prop) {
        const int64_t h = healthy();
        m.set_i(h, Field::is_repair_bay, 1);
        m.set_f(h, Field::_condition, 500.0);
        m.set_ref(h, Field::_property, prop);
        m.set_ref(ship, Field::_repair_subsystem, h);
        return h;
    }

    // A queued subsystem at `cond` of 1000 (its threshold state as the
    // state machine left it), `complexity` its GetRepairComplexity.
    int64_t item(double cond, double complexity = 1.0) {
        const int64_t h = healthy();
        m.set_f(h, Field::_condition, cond);
        m.set_f(h, Field::_repair_complexity, complexity);
        m.set_i(h, Field::_in_repair_queue, 1);
        m.set_i(h, Field::_threshold_state,
                cond <= 0.0 ? 2 : (cond <= 500.0 ? 1 : 0));
        return h;
    }


    // A PowerProperty: the five per-tick values, all read through the data
    // bag (power_props_ok), MaxCondition unset.
    int64_t power_prop(double output, double main_limit, double backup_limit,
                       double main_cap, double backup_cap) {
        const int64_t p = m.register_row(Kind::Property);
        m.set_f(p, Field::PowerOutput, output);
        m.set_f(p, Field::MainBatteryLimit, main_limit);
        m.set_f(p, Field::BackupBatteryLimit, backup_limit);
        m.set_f(p, Field::MainConduitCapacity, main_cap);
        m.set_f(p, Field::BackupConduitCapacity, backup_cap);
        m.set_i(p, Field::power_props_ok, 1);
        m.set_i(p, Field::MaxCondition_ok, 1);
        return p;
    }

    // A native-ready plant on `ship` (its parent ship, whose consumers the
    // pump walks), healthy, interval clock at `interval`, both battery
    // watchers adopted with no checks; the 1.0 s interval pushed. `prop`
    // -1: no property.
    int64_t plant(int64_t ship, int64_t prop, double main, double backup,
                  double interval) {
        const int64_t h = m.register_row(Kind::Subsystem);
        m.set_i(h, Field::power_kind, 3);
        m.set_f(h, Field::_max_condition, 1000.0);
        m.set_f(h, Field::_condition, 1000.0);
        m.set_f(h, Field::_disabled_percentage, 0.5);
        m.set_ref(h, Field::_property, prop);
        m.set_ref(h, Field::_parent_ship, ship);
        m.set_f(h, Field::_main_battery_power, main);
        m.set_f(h, Field::_backup_battery_power, backup);
        m.set_f(h, Field::_interval_elapsed, interval);
        m.set_i(h, Field::power_watch_ok, 1);
        m.set_floats(h, Field::power_watch_values, {1.0, 1.0});
        m.set_floats(h, Field::power_watch_checks, {0.0, 0.0});
        m.set_global_f(Global::POWER_INTERVAL, 1.0);
        m.set_ref(ship, Field::_power_subsystem, h);
        return h;
    }

    // A consumer of `kind` (the row's power_kind: class_facts.h, which
    // replaced the deleted native_combat._power_kind) appended to `ship`'s
    // consumers: on, `normal` per second, slider 1.0, draw mode `mode`.
    int64_t consumer(int64_t ship, int64_t kind, double normal,
                     int64_t mode = 0) {
        const int64_t h = m.register_row(Kind::Subsystem);
        m.set_i(h, Field::power_kind, kind);
        m.set_i(h, Field::POWER_MODE, mode);
        m.set_i(h, Field::_is_on, 1);
        m.set_f(h, Field::_normal_power, normal);
        m.set_f(h, Field::_power_percentage_wanted, 1.0);
        m.set_f(h, Field::_efficiency, 1.0);
        m.set_f(h, Field::_power_factor, 1.0);
        std::vector<int64_t> list = m.get_ids(ship, Field::_powered_consumers);
        list.push_back(h);
        m.set_ids(ship, Field::_powered_consumers, list);
        return h;
    }

    // A native-ready shield generator on `ship`: every face max 100,
    // current 5, 2/s, generator on and healthy, seven watchers adopted with
    // no checks (shield_watch_ok 1), the 0.5 s cadence pushed.
    int64_t shield(int64_t ship) {
        const int64_t h = m.register_row(Kind::Subsystem);
        m.set_floats(h, Field::_max_shields, std::vector<double>(6, 100.0));
        m.set_floats(h, Field::_current_shields, std::vector<double>(6, 5.0));
        m.set_floats(h, Field::_charge_per_second, std::vector<double>(6, 2.0));
        m.set_floats(h, Field::_ramp_fraction, std::vector<double>(6, 0.0));
        m.set_floats(h, Field::_ramp_set, std::vector<double>(6, 0.0));
        m.set_f(h, Field::_max_condition, 1000.0);
        m.set_f(h, Field::_condition, 1000.0);
        m.set_f(h, Field::_disabled_percentage, 0.5);
        m.set_i(h, Field::_is_on, 1);
        m.set_i(h, Field::shield_watch_ok, 1);
        m.set_floats(h, Field::shield_watch_values,
                     std::vector<double>(7, 0.05));
        m.set_floats(h, Field::shield_watch_checks,
                     std::vector<double>(7, 0.0));
        m.set_global_f(Global::SHIELD_CHARGE_PERIOD_S, 0.5);
        m.set_ref(ship, Field::_shield_subsystem, h);
        return h;
    }
};

// One stage over `ships` for a tick of `dt` (the whole walk, one call).
SubsystemSession run(World& w, std::vector<int64_t> ships, double dt) {
    return subsystems::run(w.m, ships, dt);
}

// One stage over `ship`; `wrote` (when given) says whether it wrote the
// mirror at all (its epoch moved).
SubsystemSession stage(World& w, int64_t ship, double dt,
                       bool* wrote = nullptr) {
    const uint64_t e0 = w.m.epoch();
    SubsystemSession s = subsystems::run(w.m, std::vector{ship}, dt);
    if (wrote != nullptr) *wrote = w.m.epoch() != e0;
    return s;
}

// An entry's fields, compared whole.
SubsystemEntry entry(SubsystemEffect k, int64_t sub, int64_t code = 0,
                     double old_value = 0.0, double new_value = 0.0) {
    SubsystemEntry e;
    e.kind = k;
    e.sub = sub;
    e.code = code;
    e.old_value = old_value;
    e.new_value = new_value;
    return e;
}

void expect_entries(const SubsystemSession& s,
                    const std::vector<SubsystemEntry>& want) {
    ASSERT_EQ(s.entries.size(), want.size());
    for (size_t k = 0; k < want.size(); ++k) {
        EXPECT_EQ(s.entries[k].kind, want[k].kind) << k;
        EXPECT_EQ(s.entries[k].sub, want[k].sub) << k;
        EXPECT_EQ(s.entries[k].code, want[k].code) << k;
        EXPECT_EQ(s.entries[k].old_value, want[k].old_value) << k;
        EXPECT_EQ(s.entries[k].new_value, want[k].new_value) << k;
    }
}

constexpr SubsystemPiece kSkippable[] = {
    SubsystemPiece::SHIELD, SubsystemPiece::POWER, SubsystemPiece::CLOAK,
    SubsystemPiece::REPAIR};

// The session's skips from `from` on are `ship_pos`'s four pieces, `why`.
void expect_four_skips(const SubsystemSession& s, size_t from,
                       int64_t ship_pos, SubsystemSkip why) {
    ASSERT_GE(s.skips.size(), from + 4);
    for (size_t k = 0; k < 4; ++k) {
        const SubsystemSkipRecord& r = s.skips[from + k];
        EXPECT_EQ(r.ship_pos, ship_pos) << k;
        EXPECT_EQ(r.piece, kSkippable[k]) << k;
        EXPECT_EQ(r.why, why) << k;
    }
}

}  // namespace

TEST(SubsystemStep, UnnamedSubsystemsAreSkippedShipThenPiece) {
    World w;
    subsystems::reset_skip_counts();
    const std::vector<int64_t> ships = {w.ship(), w.ship(), w.ship()};
    const SubsystemSession s = run(w, ships, kDt);
    EXPECT_EQ(s.dt, kDt);
    EXPECT_EQ(s.ships, ships);
    // No ship has a leaf: the articulation piece steps none.
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
    EXPECT_TRUE(s.entries.empty());
    // THE SKIPS: in walk order, each with the ref it could not name.
    ASSERT_EQ(s.skips.size(), 12u);
    for (int64_t i = 0; i < 3; ++i)
        expect_four_skips(s, static_cast<size_t>(4 * i), i, SubsystemSkip::REF);
    EXPECT_EQ(s.skips[0].sub, kRefUnrepresentable);
    // ... and counted process-wide, per (piece, reason).
    for (SubsystemPiece p : kSkippable)
        EXPECT_EQ(subsystems::skip_count(p, SubsystemSkip::REF), 3u);
    EXPECT_EQ(subsystems::skip_count(SubsystemPiece::SHIELD,
                                     SubsystemSkip::NO_ROW), 0u);
    subsystems::reset_skip_counts();
    EXPECT_EQ(subsystems::skip_count(SubsystemPiece::SHIELD,
                                     SubsystemSkip::REF), 0u);
}

TEST(SubsystemStep, AShipWithNoRowIsSkipped) {
    // A ship the mirror has no row for (-1 or a handle already stale when
    // the walk starts): its four pieces are NO_ROW skips (its articulation
    // is the driver's no_row refusal).
    World w;
    const int64_t gone = w.ship();
    w.m.unregister_row(gone);
    const SubsystemSession s = run(w, {-1, gone}, kDt);
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
    ASSERT_EQ(s.skips.size(), 8u);
    expect_four_skips(s, 0, 0, SubsystemSkip::NO_ROW);
    expect_four_skips(s, 4, 1, SubsystemSkip::NO_ROW);
}

TEST(SubsystemStep, AnEmptyListDoesNothing) {
    World w;
    const uint64_t e0 = w.m.epoch();
    const SubsystemSession s = run(w, {}, kDt);
    EXPECT_EQ(s.art_stepped, 0);
    EXPECT_TRUE(s.entries.empty());
    EXPECT_TRUE(s.skips.empty());
    EXPECT_EQ(w.m.epoch(), e0);
}

TEST(SubsystemStep, EntriesAreInWalkOrder) {
    // Ship by ship, piece by piece: ship 0's shield crossing, its plant's
    // breach, its cloak's completion and its bay's cannot-complete; then
    // ship 1's shield crossing. Every one is queued, none stops the walk.
    World w;
    const int64_t s0 = w.stage_ship();
    const int64_t sh0 = w.shield(s0);
    std::vector<double> checks(7, 0.0);
    checks[0] = 1.0;
    checks.insert(checks.begin() + 1, {0.06, 1.0});     // face 0 upward
    w.m.set_floats(sh0, Field::shield_watch_checks, checks);
    w.m.set_f(sh0, Field::_charge_accum, 0.49);
    const int64_t ps = w.plant(
        s0, w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0), 500.0,
        500.0, 0.0);
    w.m.set_f(ps, Field::_condition, 0.0);              // breach due
    const int64_t cl = w.cloak(s0, 1, 0.0, kDt);        // completes now
    const int64_t bay = w.bay(s0, w.repair_prop(60.0, 2));
    const int64_t dead = w.item(0.0);
    w.m.set_ids(bay, Field::_queue, {dead});
    const int64_t s1 = w.bare_ship();
    const int64_t sh1 = w.shield(s1);
    w.m.set_floats(sh1, Field::shield_watch_checks, checks);
    w.m.set_f(sh1, Field::_charge_accum, 0.49);
    const SubsystemSession s = run(w, {s0, s1}, kDt);
    const double v0 = w.m.get_floats(sh0, Field::shield_watch_values)[0];
    const double v1 = w.m.get_floats(sh1, Field::shield_watch_values)[0];
    EXPECT_GT(v0, 0.06);
    expect_entries(s, {entry(SubsystemEffect::SHIELD_CROSS, sh0, 0, 0.05, v0),
                       entry(SubsystemEffect::BREACH, ps),
                       entry(SubsystemEffect::CLOAK_DONE, cl, 1),
                       entry(SubsystemEffect::REPAIR_CANNOT, bay, dead),
                       entry(SubsystemEffect::SHIELD_CROSS, sh1, 0, 0.05,
                             v1)});
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
}

// ── The shield piece (Task 3; subsystem_step.h THE SHIELD PIECE) ──────────

TEST(ShieldStep, ChargesOnTheThirtiethOrThirtyFirstTick) {
    // Python, `a = 0.0; a = a + 1.0/60` until `a >= 0.5`: it first holds on
    // tick 31, with a == 0x1.0888888888888p-1 (computed in CPython 3.11 and
    // stored here, not re-derived). The face then gets 5 + 2 * a.
    constexpr int kChargeTick = 31;
    constexpr double kAccum = 0x1.0888888888888p-1;
    constexpr double kFace = 0x1.8222222222222p+2;  // 5.0 + 2.0 * kAccum
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    double accum = 0.0;
    for (int tick = 1; tick <= kChargeTick; ++tick) {
        const SubsystemSession s = run(w, {ship}, kDt);
        // The shield piece is native; no leaf, no articulation.
        EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
        EXPECT_TRUE(s.entries.empty());
        accum = accum + kDt;
        if (tick < kChargeTick) {
            ASSERT_LT(accum, 0.5) << tick;
            EXPECT_EQ(w.m.get_f(sh, Field::_charge_accum), accum) << tick;
            EXPECT_EQ(w.m.get_floats(sh, Field::_current_shields)[0], 5.0);
            // Only the accumulator moved: no ramp yet.
            EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_set)[0], 0.0) << tick;
            continue;
        }
        EXPECT_EQ(accum, kAccum);
        EXPECT_EQ(w.m.get_f(sh, Field::_charge_accum), 0.0);
        for (int f = 0; f < 6; ++f) {
            EXPECT_EQ(w.m.get_floats(sh, Field::_current_shields)[f], kFace);
            EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_fraction)[f], 0.05);
            EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_set)[f], 1.0);
        }
        // Every watcher took its value (no checks: written, no entry):
        // faces kFace / 100, the combined one the sums' ratio.
        const std::vector<double> v =
            w.m.get_floats(sh, Field::shield_watch_values);
        for (int f = 0; f < 6; ++f) EXPECT_EQ(v[f], kFace / 100.0);
        double tc = 0.0, tm = 0.0;
        for (int f = 0; f < 6; ++f) {
            tc += kFace;
            tm += 100.0;
        }
        EXPECT_EQ(v[6], tc / tm);
    }
}

TEST(ShieldStep, ClampsToMaxAndSkipsFacesWithNoMax) {
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    w.m.set_floats(sh, Field::_max_shields,
                   {100.0, 0.0, 100.0, 100.0, 100.0, 100.0});
    w.m.set_floats(sh, Field::_current_shields,
                   {99.5, 7.0, 5.0, 5.0, 5.0, 5.0});
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    run(w, {ship}, kDt);
    const std::vector<double> cur =
        w.m.get_floats(sh, Field::_current_shields);
    EXPECT_EQ(cur[0], 100.0);   // 99.5 + 2 * 0.5066... clamped
    EXPECT_EQ(cur[1], 7.0);     // max 0: never written
    EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_fraction)[1], 0.0);
    // The other four faces regenerated: 5 + 2 * 0.5066...
    for (int f = 2; f < 6; ++f) EXPECT_GT(cur[f], 5.0) << f;
}

TEST(ShieldStep, OfflineZeroesAllFaces) {
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    w.m.set_floats(sh, Field::_max_shields,
                   {100.0, 0.0, 100.0, 100.0, 100.0, 100.0});
    w.m.set_floats(sh, Field::_current_shields,
                   {40.0, 3.0, 5.0, 0.0, 5.0, 5.0});
    // Disabled: condition at or below DisabledPercentage x MaxCondition.
    w.m.set_f(sh, Field::_condition, 500.0);
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    run(w, {ship}, kDt);
    // Every face, the max-0 one too, drops to zero; the ramp was refreshed
    // first, from the faces as they were.
    EXPECT_EQ(w.m.get_floats(sh, Field::_current_shields),
              std::vector<double>(6, 0.0));
    EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_fraction)[0], 0.4);
    // Every face ramped, faces 1 (max 0) and 3 (at 0.0) too.
    EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_set),
              std::vector<double>(6, 1.0));
    const std::vector<double> v =
        w.m.get_floats(sh, Field::shield_watch_values);
    for (int f = 0; f < 7; ++f) EXPECT_EQ(v[f], 0.0) << f;

    // Already all zero: the ramp is refreshed from the zero faces, and the
    // watchers are not run (no face to drain).
    w.m.set_floats(sh, Field::shield_watch_values,
                   std::vector<double>(7, 0.5));
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    run(w, {ship}, kDt);
    EXPECT_EQ(w.m.get_f(sh, Field::_charge_accum), 0.0);
    EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_fraction),
              std::vector<double>(6, 0.0));
    EXPECT_EQ(w.m.get_floats(sh, Field::shield_watch_values),
              std::vector<double>(7, 0.5));
}

TEST(ShieldStep, RadiationOutageIsOffline) {
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    w.m.set_i(sh, Field::_radiation_out, 1);
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    run(w, {ship}, kDt);
    EXPECT_EQ(w.m.get_floats(sh, Field::_current_shields),
              std::vector<double>(6, 0.0));
}

TEST(ShieldStep, ACrossingCommitsItsValueAndIsQueued) {
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    // Face 2 at 0.499 with a check at 0.5 (code 1: upward): the regen
    // crosses it.
    std::vector<double> checks(7, 0.0);
    checks[2] = 1.0;
    checks.insert(checks.begin() + 3, {0.5, 1.0});
    w.m.set_floats(sh, Field::shield_watch_checks, checks);
    w.m.set_floats(sh, Field::_current_shields,
                   {5.0, 5.0, 49.9, 5.0, 5.0, 5.0});
    std::vector<double> vals(7, 0.05);
    vals[2] = 0.499;
    w.m.set_floats(sh, Field::shield_watch_values, vals);
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    const SubsystemSession s = run(w, {ship}, kDt);
    const std::vector<double> faces =
        w.m.get_floats(sh, Field::_current_shields);
    const double v2 = faces[2] / 100.0;
    EXPECT_GE(v2, 0.5);
    // The crossing is queued with its old and new values; the new one is
    // committed to the row at once (the watcher's value is the row's), as
    // every other watcher's.
    expect_entries(s, {entry(SubsystemEffect::SHIELD_CROSS, sh, 2, 0.499,
                             v2)});
    const std::vector<double> took =
        w.m.get_floats(sh, Field::shield_watch_values);
    for (int f = 0; f < 6; ++f) EXPECT_EQ(took[f], faces[f] / 100.0) << f;
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
}

TEST(ShieldStep, CheckDirectionsAndUncrossedChecksWrite) {
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    // Face 0: a downward-only check (code 2) the upward move cannot fire;
    // face 1: an upward check above the new value.
    std::vector<double> checks = {1.0, 0.06, 2.0, 1.0, 0.9, 1.0,
                                  0.0, 0.0, 0.0, 0.0, 0.0};
    w.m.set_floats(sh, Field::shield_watch_checks, checks);
    w.m.set_floats(sh, Field::shield_watch_values,
                   std::vector<double>(7, 0.05));
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    const SubsystemSession s = run(w, {ship}, kDt);
    EXPECT_TRUE(s.entries.empty());
    // No check crossed: every watcher took its new value.
    const std::vector<double> took =
        w.m.get_floats(sh, Field::shield_watch_values);
    for (int k = 0; k < 7; ++k) EXPECT_NE(took[k], 0.05) << k;

    // Downward through 0.06 now fires the code-2 check.
    w.m.set_floats(sh, Field::_current_shields, std::vector<double>(6, 1.0));
    w.m.set_floats(sh, Field::shield_watch_values,
                   std::vector<double>(7, 0.07));
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    w.m.set_floats(sh, Field::_charge_per_second, std::vector<double>(6, 0.0));
    const SubsystemSession down = run(w, {ship}, kDt);
    expect_entries(down,
                   {entry(SubsystemEffect::SHIELD_CROSS, sh, 0, 0.07, 0.01)});
    EXPECT_EQ(w.m.get_floats(sh, Field::shield_watch_values)[0], 0.01);
}

TEST(ShieldStep, NoShieldIsNoCallAndUnreadyIsSkipped) {
    World w;
    const int64_t none = w.bare_ship();
    const int64_t foreign = w.bare_ship();
    const int64_t sh = w.shield(foreign);
    w.m.set_i(sh, Field::shield_watch_ok, 0);   // a watcher not adopted
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    const uint64_t e0 = w.m.epoch();
    const SubsystemSession s = run(w, {none, foreign}, kDt);
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
    EXPECT_EQ(w.m.epoch(), e0);     // nothing written
    ASSERT_EQ(s.skips.size(), 1u);
    EXPECT_EQ(s.skips[0].ship_pos, 1);
    EXPECT_EQ(s.skips[0].piece, SubsystemPiece::SHIELD);
    EXPECT_EQ(s.skips[0].why, SubsystemSkip::SHIELD_UNREADY);
    EXPECT_EQ(s.skips[0].sub, sh);
    EXPECT_EQ(w.m.get_f(sh, Field::_charge_accum), 0.49);
    // A face list not six long is not ready either.
    w.m.set_i(sh, Field::shield_watch_ok, 1);
    w.m.set_floats(sh, Field::_current_shields, {5.0});
    const SubsystemSession t = run(w, {foreign}, kDt);
    ASSERT_EQ(t.skips.size(), 1u);
    EXPECT_EQ(t.skips[0].why, SubsystemSkip::SHIELD_UNREADY);
    // A generator the mirror cannot name, or one freed: REF.
    w.m.set_ref(foreign, Field::_shield_subsystem, kRefUnrepresentable);
    const SubsystemSession u = run(w, {foreign}, kDt);
    ASSERT_EQ(u.skips.size(), 1u);
    EXPECT_EQ(u.skips[0].why, SubsystemSkip::REF);
}

TEST(ShieldStep, AnUnanswerableOfflineQuestionWritesNothing) {
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    // A parent ship the mirror cannot prove is a ShipClass: _out_of_action
    // is Python's (is_offline_after_condition throws).
    w.m.set_ref(sh, Field::_parent_ship, ship);
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    const uint64_t e0 = w.m.epoch();
    const SubsystemSession s = run(w, {ship}, kDt);
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
    EXPECT_EQ(w.m.epoch(), e0);     // nothing written
    EXPECT_EQ(w.m.get_f(sh, Field::_charge_accum), 0.49);
    ASSERT_EQ(s.skips.size(), 1u);
    EXPECT_EQ(s.skips[0].piece, SubsystemPiece::SHIELD);
    EXPECT_EQ(s.skips[0].why, SubsystemSkip::OFFLINE);
}

// ── The power piece (subsystem_step.h THE POWER PIECE) ───────────────────
// Ticks of 0.5 s against the 1.0 s interval keep every sum exact: a clock
// at 0.5 reaches the interval with elapsed exactly 1.0.

TEST(PowerStep, IntervalResetNotSubtract) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(100.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 500.0, 0.75);
    const SubsystemSession s = run(w, {ship}, kHalf);
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
    EXPECT_TRUE(s.entries.empty());
    // 0.75 + 0.5 = 1.25 >= 1.0: elapsed 1.25, the clock RESET to 0 (a
    // subtract would leave 0.25).
    EXPECT_EQ(w.m.get_f(ps, Field::_interval_elapsed), 0.0);
    // Recharge 100 * 1.0 * 1.25 into main; budgets min(battery, cap*1.25).
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 625.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_battery_power), 500.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_conduit_current), 625.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_conduit_current), 500.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_available_power), 1125.0);
    // Both watchers took their fractions, 625/1000 and 500/1000.
    EXPECT_EQ(w.m.get_floats(ps, Field::power_watch_values),
              (std::vector<double>{0.625, 0.5}));

    // The next tick is inside the interval: only the clock moves.
    run(w, {ship}, kHalf);
    EXPECT_EQ(w.m.get_f(ps, Field::_interval_elapsed), 0.5);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 625.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_available_power), 1125.0);
}

TEST(PowerStep, MainSpillsToBackup) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(300.0, 1000.0, 200.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 900.0, 150.0, 0.5);
    run(w, {ship}, kHalf);
    // 300 generated: 100 fills main, 50 of the 200 spilled fills backup,
    // the other 150 is discarded.
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 1000.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_battery_power), 200.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_available_power), 1200.0);
}

TEST(PowerStep, OfflineSkipsTheRechargeNotTheBudgets) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(300.0, 1000.0, 1000.0, 1000.0, 50.0);
    const int64_t ps = w.plant(ship, prop, 900.0, 150.0, 0.5);
    w.m.set_f(ps, Field::_condition, 400.0);    // disabled: <= 0.5 * 1000
    run(w, {ship}, kHalf);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 900.0);
    // main budget health-scaled: min(900, 1000 * 0.4 * 1.0); backup not.
    EXPECT_EQ(w.m.get_f(ps, Field::_main_conduit_current), 400.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_conduit_current), 50.0);
}

TEST(PowerStep, NoPropertySkipsPump) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t ps = w.plant(ship, -1, 500.0, 500.0, 0.5);
    const int64_t c = w.consumer(ship, 0, 60.0);
    w.m.set_f(c, Field::_power_wanted, 7.0);
    const uint64_t e0 = w.m.epoch();
    const SubsystemSession s = run(w, {ship}, kHalf);
    EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
    EXPECT_TRUE(s.skips.empty());
    // Update returned at `prop is None`: no clock, no pump, no watchers --
    // nothing written at all.
    EXPECT_EQ(w.m.epoch(), e0);
    EXPECT_EQ(w.m.get_f(ps, Field::_interval_elapsed), 0.5);
    EXPECT_EQ(w.m.get_f(c, Field::_power_wanted), 7.0);
    EXPECT_EQ(w.m.get_floats(ps, Field::power_watch_values),
              (std::vector<double>{1.0, 1.0}));
}
TEST(PowerStep, DirectMainFallsToElseBranch) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 500.0, 0.5);
    // PSM_DIRECT_MAIN (3) on a conduit consumer: _draw's final else, i.e.
    // backup only. Then a main-first one, which takes main.
    const int64_t direct = w.consumer(ship, 0, 60.0, 3);
    const int64_t main = w.consumer(ship, 0, 20.0, 0);
    run(w, {ship}, kHalf);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_battery_power), 470.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_conduit_current), 470.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 490.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_conduit_current), 490.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_power_dispensed), 40.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_power_wanted_total), 40.0);
    EXPECT_EQ(w.m.get_f(direct, Field::_power_wanted), 30.0);
    EXPECT_EQ(w.m.get_f(direct, Field::_power_received), 30.0);
    EXPECT_EQ(w.m.get_f(direct, Field::_efficiency), 1.0);
    EXPECT_EQ(w.m.get_f(direct, Field::_power_factor), 1.0);
    EXPECT_EQ(w.m.get_f(main, Field::_power_received), 10.0);

    // A backup-only draw with backup empty starves: main is never touched.
    w.m.set_f(ps, Field::_backup_battery_power, 0.0);
    w.m.set_f(ps, Field::_interval_elapsed, 0.5);
    run(w, {ship}, kHalf);
    EXPECT_EQ(w.m.get_f(direct, Field::_power_received), 0.0);
    EXPECT_EQ(w.m.get_f(direct, Field::_efficiency), 0.0);
    EXPECT_EQ(w.m.get_f(direct, Field::_power_factor), 0.0);
}

TEST(PowerStep, TractorAndCloakStealsNotDispensed) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 600.0, 0.5);
    // A tractor system holding a beam: a flat StealPower(normal*dt) from
    // main, unscaled by the slider (its wanted IS scaled).
    const int64_t tractor = w.consumer(ship, 1, 100.0);
    w.m.set_i(tractor, Field::DRAWS_DIRECT_FROM_MAIN, 1);
    w.m.set_f(tractor, Field::_power_percentage_wanted, 1.25);
    const int64_t beam = w.m.register_row(Kind::Subsystem);
    w.m.set_i(beam, Field::weapon_kind, 7);
    w.m.set_i(beam, Field::_firing, 1);
    w.m.set_ids(tractor, Field::_children, {beam});
    // A cloak trying to cloak: StealPowerFromReserve(1000 * dt).
    const int64_t cloak = w.consumer(ship, 2, 0.0, 2);
    w.m.set_i(cloak, Field::_cloak_state, 2);
    w.m.set_f(cloak, Field::CLOAK_RESERVE_DRAIN_PER_SECOND, 1000.0);
    // ... and a conduit consumer, the only one dispensed.
    const int64_t sensors = w.consumer(ship, 0, 40.0);
    run(w, {ship}, kHalf);
    EXPECT_EQ(w.m.get_f(tractor, Field::_power_wanted), 62.5);
    EXPECT_EQ(w.m.get_f(tractor, Field::_power_received), 50.0);
    EXPECT_EQ(w.m.get_f(tractor, Field::_efficiency), 1.0);
    EXPECT_EQ(w.m.get_f(cloak, Field::_power_wanted), 500.0);
    EXPECT_EQ(w.m.get_f(cloak, Field::_power_received), 500.0);
    EXPECT_EQ(w.m.get_f(cloak, Field::_backup_reserve), 100.0);
    EXPECT_EQ(w.m.get_f(sensors, Field::_power_received), 20.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 430.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_battery_power), 100.0);
    // The steals bypass the conduits and the dispensed total.
    EXPECT_EQ(w.m.get_f(ps, Field::_main_conduit_current), 480.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_backup_conduit_current), 600.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_power_dispensed), 20.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_power_wanted_total), 582.5);

    // Idle (no beam firing, cloak decloaked): both zeroed, the cloak's
    // reserve snapshot still taken.
    w.m.set_i(beam, Field::_firing, 0);
    w.m.set_i(cloak, Field::_cloak_state, 0);
    run(w, {ship}, kHalf);
    for (int64_t c : {tractor, cloak}) {
        EXPECT_EQ(w.m.get_f(c, Field::_power_wanted), 0.0);
        EXPECT_EQ(w.m.get_f(c, Field::_power_received), 0.0);
        EXPECT_EQ(w.m.get_f(c, Field::_efficiency), 0.0);
        EXPECT_EQ(w.m.get_f(c, Field::_power_factor), 0.0);
    }
    EXPECT_EQ(w.m.get_f(cloak, Field::_backup_reserve), 100.0);
}

TEST(PowerStep, BatteryWatcherCrossingCommitsAndIsQueued) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 510.0, 500.0, 0.0);
    w.m.set_floats(ps, Field::power_watch_values, {0.51, 0.5});
    // Main: a downward check at 0.5 (code 2); backup: none.
    w.m.set_floats(ps, Field::power_watch_checks, {1.0, 0.5, 2.0, 0.0});
    w.m.set_f(ps, Field::_main_conduit_current, 1000.0);
    w.consumer(ship, 0, 60.0);              // takes 30 from main
    const SubsystemSession s = run(w, {ship}, kHalf);
    // The crossing is queued (old, new) and the value committed; the
    // backup watcher, after it, took its own value.
    expect_entries(s, {entry(SubsystemEffect::BATTERY_CROSS, ps, 0, 0.51,
                             480.0 / 1000.0)});
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 480.0);
    EXPECT_EQ(w.m.get_floats(ps, Field::power_watch_values),
              (std::vector<double>{0.48, 0.5}));

    // The backup one crossing too: its entry follows the main one's.
    w.m.set_floats(ps, Field::power_watch_values, {0.51, 0.51});
    w.m.set_floats(ps, Field::power_watch_checks,
                   {1.0, 0.5, 2.0, 1.0, 0.505, 2.0});
    w.m.set_f(ps, Field::_main_battery_power, 510.0);
    w.m.set_f(ps, Field::_interval_elapsed, 0.0);
    const SubsystemSession t = run(w, {ship}, kHalf);
    expect_entries(t, {entry(SubsystemEffect::BATTERY_CROSS, ps, 0, 0.51,
                             0.48),
                       entry(SubsystemEffect::BATTERY_CROSS, ps, 1, 0.51,
                             0.5)});
}

TEST(PowerStep, BreachIsQueuedBeforeTheRest) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 500.0, 0.0);
    w.m.set_f(ps, Field::_condition, 0.0);      // destroyed
    const SubsystemSession s = run(w, {ship}, kHalf);
    expect_entries(s, {entry(SubsystemEffect::BREACH, ps)});
    EXPECT_EQ(w.m.get_i(ps, Field::_breach_fired), 1);
    // The rest of Update ran on after it.
    EXPECT_EQ(w.m.get_f(ps, Field::_interval_elapsed), 0.5);
    // Latched: never again.
    EXPECT_TRUE(run(w, {ship}, kHalf).entries.empty());
}

TEST(PowerStep, AnUnreadyPlantIsSkippedWithNothingWritten) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(100.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 500.0, 0.5);
    w.consumer(ship, 0, 60.0);
    // Each unready reason in turn: skipped, nothing written, counted under
    // its reason (a healthy plant: no breach due).
    const auto skipped = [&](SubsystemSkip why) {
        const uint64_t e0 = w.m.epoch();
        const SubsystemSession s = run(w, {ship}, kHalf);
        EXPECT_EQ(s.art_stepped, 0);   // rigless: no leaf
        EXPECT_EQ(w.m.epoch(), e0);     // nothing written
        ASSERT_EQ(s.skips.size(), 1u);
        EXPECT_EQ(s.skips[0].piece, SubsystemPiece::POWER);
        EXPECT_EQ(s.skips[0].why, why);
        EXPECT_EQ(s.skips[0].sub, ps);
        EXPECT_EQ(w.m.get_i(ps, Field::_breach_fired), 0);
        EXPECT_EQ(w.m.get_f(ps, Field::_interval_elapsed), 0.5);
    };
    // A property whose values are not all read through its data bag.
    w.m.set_i(prop, Field::power_props_ok, 0);
    skipped(SubsystemSkip::PROPERTY);
    w.m.set_i(prop, Field::power_props_ok, 1);
    // Battery watchers not adopted.
    w.m.set_i(ps, Field::power_watch_ok, 0);
    skipped(SubsystemSkip::BATTERY_WATCH);
    w.m.set_i(ps, Field::power_watch_ok, 1);
    // A parent ship that is not a ShipClass row.
    w.m.set_i(ship, Field::is_ship_class, 0);
    skipped(SubsystemSkip::PARENT_SHIP);
    w.m.set_i(ship, Field::is_ship_class, 1);
    // The interval's offline question unanswerable: a healthy plant (so
    // IsDisabled / IsDestroyed do not answer it first) whose parent
    // subsystem the mirror cannot name.
    w.m.set_ref(ps, Field::_parent_subsystem, kRefUnrepresentable);
    skipped(SubsystemSkip::OFFLINE);
    w.m.set_ref(ps, Field::_parent_subsystem, -1);
    // A plant the mirror cannot name, or a row that is not a plant: REF.
    w.m.set_i(ps, Field::power_kind, 0);
    skipped(SubsystemSkip::REF);
    w.m.set_i(ps, Field::power_kind, 3);
    // No plant at all: no call, no skip.
    w.m.set_ref(ship, Field::_power_subsystem, -1);
    const SubsystemSession none = run(w, {ship}, kHalf);
    EXPECT_EQ(none.art_stepped, 0);   // rigless: no leaf
    EXPECT_TRUE(none.skips.empty());
}

TEST(PowerStep, AnUnreadyConsumerIsSkippedAloneAndThePlantStillRuns) {
    // A consumer the pump cannot run is passed over and counted (CONSUMER,
    // that consumer only); the plant still recharges, sets its budgets,
    // feeds every other consumer and its watchers.
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(100.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 500.0, 0.5);
    const int64_t ok = w.consumer(ship, 0, 60.0);
    std::vector<int64_t> list = w.m.get_ids(ship, Field::_powered_consumers);
    list.insert(list.begin(), kRefUnrepresentable);   // first in the order
    w.m.set_ids(ship, Field::_powered_consumers, list);
    const SubsystemSession s = run(w, {ship}, kHalf);
    ASSERT_EQ(s.skips.size(), 1u);
    EXPECT_EQ(s.skips[0].piece, SubsystemPiece::POWER);
    EXPECT_EQ(s.skips[0].why, SubsystemSkip::CONSUMER);
    EXPECT_EQ(s.skips[0].sub, kRefUnrepresentable);
    // 0.5 + 0.5 reaches the interval: recharged 100 into main, the clock
    // reset; the ready consumer drew its 30 (60/s x 0.5 s) from main.
    EXPECT_EQ(w.m.get_f(ps, Field::_interval_elapsed), 0.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_main_battery_power), 570.0);
    EXPECT_EQ(w.m.get_f(ok, Field::_power_received), 30.0);
    EXPECT_EQ(w.m.get_f(ps, Field::_power_wanted_total), 30.0);
    EXPECT_EQ(w.m.get_floats(ps, Field::power_watch_values),
              (std::vector<double>{0.57, 0.5}));
}

TEST(PowerStep, ADestroyedPlantWithAnUnreadyConsumerStillBreaches) {
    // The breach check runs before readiness: an unready consumer cannot
    // keep a destroyed plant from latching its breach.
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps = w.plant(ship, prop, 500.0, 500.0, 0.0);
    w.m.set_f(ps, Field::_condition, 0.0);      // destroyed
    w.m.set_ids(ship, Field::_powered_consumers, {kRefUnrepresentable});
    const SubsystemSession s = run(w, {ship}, kHalf);
    expect_entries(s, {entry(SubsystemEffect::BREACH, ps)});
    EXPECT_EQ(w.m.get_i(ps, Field::_breach_fired), 1);
    ASSERT_EQ(s.skips.size(), 1u);
    EXPECT_EQ(s.skips[0].why, SubsystemSkip::CONSUMER);
    // And a plant otherwise unready (its property) still breaches; the rest
    // of its tick is then that reason's skip.
    World v;
    const int64_t ship2 = v.power_ship();
    const int64_t prop2 = v.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    const int64_t ps2 = v.plant(ship2, prop2, 500.0, 500.0, 0.0);
    v.m.set_f(ps2, Field::_condition, 0.0);
    v.m.set_i(prop2, Field::power_props_ok, 0);
    const SubsystemSession t = run(v, {ship2}, kHalf);
    expect_entries(t, {entry(SubsystemEffect::BREACH, ps2)});
    ASSERT_EQ(t.skips.size(), 1u);
    EXPECT_EQ(t.skips[0].why, SubsystemSkip::PROPERTY);
    EXPECT_EQ(v.m.get_f(ps2, Field::_interval_elapsed), 0.0);
}

// ── The cloak piece (Task 5; subsystem_step.h THE CLOAK PIECE) ───────────

TEST(CloakStep, CompletesAtDuration) {
    World w;
    const int64_t ship = w.stage_ship();
    const int64_t cl = w.cloak(ship, 1, 0.0, 1.0);
    // 0.5 s ticks against a 1.0 s transition: exact sums.
    EXPECT_TRUE(run(w, {ship}, kHalf).entries.empty());
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), 0.5);
    EXPECT_EQ(w.m.get_i(cl, Field::_cloak_state), 1);

    // At the duration: the state snaps and the clock resets, written in
    // Update's order, then the completion is queued.
    const SubsystemSession t = run(w, {ship}, kHalf);
    expect_entries(t, {entry(SubsystemEffect::CLOAK_DONE, cl, 1)});
    EXPECT_EQ(w.m.get_i(cl, Field::_cloak_state), 2);
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), 0.0);
    EXPECT_EQ(t.art_stepped, 0);   // rigless: no leaf

    // CLOAKED holds: nothing moves.
    bool u = true;
    EXPECT_TRUE(stage(w, ship, kHalf, &u).entries.empty());
    EXPECT_FALSE(u);

    // DECLOAKING completes to DECLOAKED.
    w.m.set_i(cl, Field::_cloak_state, 3);
    w.m.set_f(cl, Field::_transition_elapsed, 0.75);
    expect_entries(run(w, {ship}, kHalf),
                   {entry(SubsystemEffect::CLOAK_DONE, cl, 0)});
    EXPECT_EQ(w.m.get_i(cl, Field::_cloak_state), 0);

    // At 1/60 s against the stock 4.5 s: the tick Python's own
    // `e += 1/60` first reaches 4.5 on (the same additions here).
    w.m.set_i(cl, Field::_cloak_state, 1);
    w.m.set_f(cl, Field::_transition_elapsed, 0.0);
    w.m.set_f(cl, Field::_transition_duration, 4.5);
    double e = 0.0;
    int want = 0;
    while (true) {
        ++want;
        e = e + kDt;
        if (!(e < 4.5)) break;
    }
    int tick = 0;
    for (; tick < 1000; ++tick)
        if (!run(w, {ship}, kDt).entries.empty()) break;
    EXPECT_EQ(tick + 1, want);
}

TEST(CloakStep, ReserveOutForcesDecloakNatively) {
    World w;
    const int64_t ship = w.stage_ship();
    const int64_t cl = w.cloak(ship, 2, 0.75, 4.5);
    // CLOAKED with the reserve dry: the piece snaps the state to DECLOAKED
    // and resets the clock itself (CloakingSubsystem._force_decloak's two
    // writes), then queues DECLOAK, was-cloaked set.
    w.m.set_f(cl, Field::_backup_reserve, 0.0);
    expect_entries(run(w, {ship}, kDt),
                   {entry(SubsystemEffect::DECLOAK, cl, 1)});
    EXPECT_EQ(w.m.get_i(cl, Field::_cloak_state), 0);
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), 0.0);
    // CLOAKING too, was-cloaked clear (no ET_DECLOAK_COMPLETED).
    w.m.set_i(cl, Field::_cloak_state, 1);
    w.m.set_f(cl, Field::_transition_elapsed, 0.25);
    expect_entries(run(w, {ship}, kDt),
                   {entry(SubsystemEffect::DECLOAK, cl, 0)});
    EXPECT_EQ(w.m.get_i(cl, Field::_cloak_state), 0);
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), 0.0);
    // A free cloak (no drain) is never starved: the clock runs.
    w.m.set_i(cl, Field::_cloak_state, 1);
    w.m.set_f(cl, Field::CLOAK_RESERVE_DRAIN_PER_SECOND, 0.0);
    EXPECT_TRUE(run(w, {ship}, kDt).entries.empty());
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), kDt);
    // Not trying to cloak (DECLOAKING): the dry reserve is no matter.
    w.m.set_f(cl, Field::CLOAK_RESERVE_DRAIN_PER_SECOND, 1000.0);
    w.m.set_i(cl, Field::_cloak_state, 3);
    w.m.set_f(cl, Field::_transition_elapsed, 0.0);
    EXPECT_TRUE(run(w, {ship}, kDt).entries.empty());
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), kDt);

    // Disabled (IsDisabled: condition <= half of max): CLOAKING is forced
    // off; DECLOAKING and DECLOAKED do nothing at all, the clock included.
    w.m.set_f(cl, Field::_backup_reserve, 5000.0);
    w.m.set_f(cl, Field::_condition, 400.0);
    w.m.set_i(cl, Field::_cloak_state, 1);
    expect_entries(run(w, {ship}, kDt),
                   {entry(SubsystemEffect::DECLOAK, cl, 0)});
    for (int64_t st : {0, 3}) {
        w.m.set_i(cl, Field::_cloak_state, st);
        w.m.set_f(cl, Field::_transition_elapsed, 0.25);
        bool q = true;
        EXPECT_TRUE(stage(w, ship, kDt, &q).entries.empty());
        EXPECT_FALSE(q);
        EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), 0.25);
    }
    // Destroyed (the explicit flag) is offline too.
    w.m.set_f(cl, Field::_condition, 1000.0);
    w.m.set_i(cl, Field::_destroyed, 1);
    w.m.set_i(cl, Field::_cloak_state, 2);
    expect_entries(run(w, {ship}, kDt),
                   {entry(SubsystemEffect::DECLOAK, cl, 1)});
    EXPECT_EQ(w.m.get_i(cl, Field::_cloak_state), 0);
    // A radiation outage is NOT the cloak's offline test (asymmetric
    // gates): the transition runs.
    w.m.set_i(cl, Field::_destroyed, 0);
    w.m.set_i(cl, Field::_radiation_out, 1);
    w.m.set_i(cl, Field::_cloak_state, 1);
    w.m.set_f(cl, Field::_transition_elapsed, 0.0);
    EXPECT_TRUE(run(w, {ship}, kDt).entries.empty());
    EXPECT_EQ(w.m.get_f(cl, Field::_transition_elapsed), kDt);

    // A cloak the mirror cannot name, or a row that is not a cloak's: a
    // REF skip. No cloak: no call, no skip.
    for (int64_t ref : {kRefUnrepresentable, cl}) {
        w.m.set_ref(ship, Field::_cloaking_subsystem, ref);
        if (ref == cl) w.m.set_i(cl, Field::power_kind, 0);
        const SubsystemSession s = run(w, {ship}, kDt);
        ASSERT_EQ(s.skips.size(), 1u);
        EXPECT_EQ(s.skips[0].piece, SubsystemPiece::CLOAK);
        EXPECT_EQ(s.skips[0].why, SubsystemSkip::REF);
    }
    w.m.set_ref(ship, Field::_cloaking_subsystem, -1);
    EXPECT_TRUE(run(w, {ship}, kDt).skips.empty());
}

// ── The repair piece (Task 5; subsystem_step.h THE REPAIR PIECE) ─────────

namespace {

double cond(World& w, int64_t h) { return w.m.get_f(h, Field::_condition); }

}  // namespace

TEST(RepairStep, SplitsPointsAcrossWorkedItems) {
    World w;
    const int64_t ship = w.stage_ship();
    const int64_t bay = w.bay(ship, w.repair_prop(60.0, 2));
    const int64_t a = w.item(100.0);
    const int64_t gone = w.item(0.0);           // destroyed: skipped
    const int64_t c = w.item(200.0, 2.0);       // twice as hard
    const int64_t d = w.item(300.0);            // no team left for it
    w.m.set_ids(bay, Field::_queue, {a, gone, c, d});
    const SubsystemSession s = run(w, {ship}, kHalf);
    // The destroyed member is told once (queued), and the walk goes on.
    expect_entries(s, {entry(SubsystemEffect::REPAIR_CANNOT, bay, gone)});
    EXPECT_EQ(w.m.get_ids(bay, Field::_cannot_complete_notified),
              std::vector<int64_t>{gone});
    // raw = 60 * 0.5 * 0.5 = 15 over the two worked: 7.5 each, c's halved.
    EXPECT_EQ(cond(w, a), 107.5);
    EXPECT_EQ(cond(w, c), 203.75);
    EXPECT_EQ(cond(w, d), 300.0);
    EXPECT_EQ(cond(w, gone), 0.0);
    // The condition writes are set_condition's (damage.h), in item order:
    // mirror writes only (the row owns `_condition`, Stage 3d), so the undo
    // log names them.
    ASSERT_EQ(s.dmg.undo.size(), 2u);
    EXPECT_EQ(s.dmg.undo[0].h, a);
    EXPECT_EQ(s.dmg.undo[1].h, c);
    EXPECT_TRUE(s.dmg.entries.empty());   // no threshold crossed, queued

    // Told once: the next tick only repairs (no second REPAIR_CANNOT, the
    // notified set as it was).
    EXPECT_TRUE(run(w, {ship}, kHalf).entries.empty());
    EXPECT_EQ(w.m.get_ids(bay, Field::_cannot_complete_notified),
              std::vector<int64_t>{gone});
    EXPECT_EQ(cond(w, a), 115.0);

    // Brought back from destroyed (a script's SetCondition): it leaves the
    // notified set the first time the walk works it.
    w.m.set_f(gone, Field::_condition, 50.0);
    w.m.set_ids(bay, Field::_queue, {gone});
    run(w, {ship}, kHalf);
    EXPECT_TRUE(w.m.get_ids(bay, Field::_cannot_complete_notified).empty());
    EXPECT_EQ(cond(w, gone), 65.0);             // the whole 15 on one item

    // Completion: clamped to max, then REPAIR_DONE (delivery discards it
    // and fires ET_REPAIR_COMPLETED); the threshold machine's OPERATIONAL
    // is a damage entry, as SetCondition's native chain queues it.
    const int64_t e = w.item(499.0);
    const int64_t f = w.item(990.0);
    w.m.set_ids(bay, Field::_queue, {e, f});
    w.m.set_f(bay, Field::_condition, 1000.0);  // raw 30: 15 each
    w.m.set_f(w.m.get_ref(bay, Field::_property), Field::MaxRepairPoints,
              60.0);
    const SubsystemSession v = run(w, {ship}, kHalf);
    expect_entries(v, {entry(SubsystemEffect::REPAIR_DONE, bay, f)});
    EXPECT_EQ(cond(w, f), 1000.0);
    EXPECT_EQ(cond(w, e), 514.0);
    ASSERT_EQ(v.dmg.entries.size(), 1u);        // e: disabled -> operational
    EXPECT_EQ(v.dmg.entries[0].kind, DamageKind::SUBSYS_EVENT);

    // Complexity <= 0 is 1.0; a property not read through its data bag is
    // a PROPERTY skip with nothing written, a bay row that is not a bay's a
    // REF skip; no teams or points is no work.
    const int64_t g = w.item(100.0, 0.0);
    w.m.set_ids(bay, Field::_queue, {g});
    run(w, {ship}, kHalf);
    EXPECT_EQ(cond(w, g), 130.0);
    const int64_t prop = w.m.get_ref(bay, Field::_property);
    w.m.set_i(prop, Field::repair_props_ok, 0);
    const uint64_t e0 = w.m.epoch();
    const SubsystemSession p = run(w, {ship}, kHalf);
    EXPECT_EQ(w.m.epoch(), e0);     // nothing written
    ASSERT_EQ(p.skips.size(), 1u);
    EXPECT_EQ(p.skips[0].piece, SubsystemPiece::REPAIR);
    EXPECT_EQ(p.skips[0].why, SubsystemSkip::PROPERTY);
    EXPECT_EQ(cond(w, g), 130.0);
    w.m.set_i(prop, Field::repair_props_ok, 1);
    w.m.set_i(bay, Field::is_repair_bay, 0);
    const SubsystemSession q = run(w, {ship}, kHalf);
    ASSERT_EQ(q.skips.size(), 1u);
    EXPECT_EQ(q.skips[0].why, SubsystemSkip::REF);
    w.m.set_i(bay, Field::is_repair_bay, 1);
    w.m.set_i(prop, Field::NumRepairTeams, 0);
    EXPECT_TRUE(run(w, {ship}, kHalf).skips.empty());
    EXPECT_EQ(cond(w, g), 130.0);
    w.m.set_ref(bay, Field::_property, -1);     // no property: no teams
    EXPECT_TRUE(run(w, {ship}, kHalf).skips.empty());
}

TEST(RepairStep, CannotCompleteIsQueuedAndTheWalkGoesOn) {
    World w;
    const int64_t ship = w.stage_ship();
    const int64_t bay = w.bay(ship, w.repair_prop(60.0, 2));
    const int64_t x = w.item(0.0);
    const int64_t y = w.item(100.0);
    const int64_t z = w.item(200.0);
    w.m.set_ids(bay, Field::_queue, {x, y, z});
    const SubsystemSession s = run(w, {ship}, kHalf);
    // x is told (queued); the walk goes straight on to y and z, 7.5 each.
    expect_entries(s, {entry(SubsystemEffect::REPAIR_CANNOT, bay, x)});
    EXPECT_EQ(cond(w, y), 107.5);
    EXPECT_EQ(cond(w, z), 207.5);

    // Two destroyed members: each told once, in queue order.
    const int64_t x2 = w.item(0.0);
    w.m.set_ids(bay, Field::_queue, {x2, y, w.item(0.0), z});
    const SubsystemSession t = run(w, {ship}, kHalf);
    ASSERT_EQ(t.entries.size(), 2u);
    EXPECT_EQ(t.entries[0].code, x2);
    EXPECT_EQ(cond(w, y), 115.0);
    EXPECT_EQ(cond(w, z), 215.0);

    // A member the mirror cannot name (unrepresentable, or a row already
    // freed) is passed over (a QUEUE_MEMBER skip, ruling R8-4) and the walk
    // goes on natively -- z takes the whole 15.
    w.m.unregister_row(y);
    w.m.set_ids(bay, Field::_queue, {kRefUnrepresentable, y, z});
    const SubsystemSession u = run(w, {ship}, kHalf);
    EXPECT_EQ(cond(w, z), 230.0);
    ASSERT_EQ(u.skips.size(), 2u);
    for (const SubsystemSkipRecord& k : u.skips) {
        EXPECT_EQ(k.piece, SubsystemPiece::REPAIR);
        EXPECT_EQ(k.why, SubsystemSkip::QUEUE_MEMBER);
    }
    EXPECT_EQ(u.skips[0].sub, kRefUnrepresentable);
    EXPECT_EQ(u.skips[1].sub, y);
}

TEST(RepairStep, AnItemTheMirrorCannotRepairIsSkipped) {
    // An item whose condition write the native chain cannot finish (here a
    // property template the mirror cannot name) has its writes undone and
    // is passed over: a REPAIR_ITEM skip, counted; there is no Python
    // hand-back (the Appc contract). Every other worked item keeps the
    // share it had.
    World w;
    subsystems::reset_skip_counts();
    const int64_t ship = w.stage_ship();
    const int64_t bay = w.bay(ship, w.repair_prop(60.0, 3));
    const int64_t a = w.item(100.0);
    const int64_t b = w.item(200.0);
    const int64_t c = w.item(300.0);
    w.m.set_ref(b, Field::_property, kRefUnrepresentable);
    w.m.set_ids(bay, Field::_queue, {a, b, c});
    const SubsystemSession s = run(w, {ship}, kHalf);
    // raw 15 over three: 5 each; b none.
    EXPECT_EQ(cond(w, a), 105.0);
    EXPECT_EQ(cond(w, b), 200.0);
    EXPECT_EQ(cond(w, c), 305.0);
    ASSERT_EQ(s.dmg.undo.size(), 2u);           // b's undone with b
    EXPECT_EQ(s.dmg.undo[0].h, a);
    EXPECT_EQ(s.dmg.undo[1].h, c);
    EXPECT_TRUE(s.entries.empty());
    ASSERT_EQ(s.skips.size(), 1u);
    EXPECT_EQ(s.skips[0].piece, SubsystemPiece::REPAIR);
    EXPECT_EQ(s.skips[0].why, SubsystemSkip::REPAIR_ITEM);
    EXPECT_EQ(s.skips[0].sub, b);
    EXPECT_EQ(subsystems::skip_count(SubsystemPiece::REPAIR,
                                     SubsystemSkip::REPAIR_ITEM), 1u);

    // The bay's property freed: a PROPERTY skip, before any write (the
    // same read the condition percentage would need).
    w.m.set_ids(bay, Field::_queue, {c});
    const int64_t rp = w.m.get_ref(bay, Field::_property);
    w.m.set_i(rp, Field::MaxCondition_set, 1);
    w.m.unregister_row(rp);
    const SubsystemSession u = run(w, {ship}, kHalf);
    ASSERT_EQ(u.skips.size(), 1u);
    EXPECT_EQ(u.skips[0].why, SubsystemSkip::PROPERTY);
}

// ── The articulation piece (Stage 3c Task 12; subsystem_step.h THE
// ARTICULATION PIECE; the step itself: articulation_step_test.cc) ────────

// Where the piece sits among a ship's pieces (last: where the driver ran
// tick_ship) has no effect a session can show: no earlier piece writes what
// the articulation step reads (the rig, the leaf, alert_level, has_target,
// the warp engine's _warp_state, the player). What is observable is the
// roster order of its lists, pinned here with two rigged ships around a
// rigless one.
TEST(ArticulationPiece, RiggedShipsAreSteppedAndListedInRosterOrder) {
    World w;
    const int64_t later = w.stage_ship();
    const int64_t rigless = w.stage_ship();
    const int64_t rigged = w.stage_ship();
    RigPart part;
    part.name = "wing";
    part.transition_seconds = 2.0;
    part.poses[static_cast<int>(ArtState::Cruise)].t[0] = 1.0;
    part.trans_spread = 1.0;
    w.m.set_rig("bop", Rig{part});
    const std::string leaf = "bop";
    w.m.set_art_leaf(rigged, &leaf);
    w.m.set_art_leaf(later, &leaf);
    const SubsystemSession s = run(w, {rigged, rigless, later}, kHalf);
    EXPECT_EQ(s.art_stepped, 2);
    EXPECT_EQ(s.pose_changed, (std::vector<int64_t>{rigged, later}));
    EXPECT_EQ(s.flag_flipped, (std::vector<int64_t>{rigged, later}));
    EXPECT_TRUE(s.art_refusals.empty());
    EXPECT_EQ(w.m.get_i(rigged, Field::has_posed_parts), 1);
    EXPECT_EQ(w.m.get_i(later, Field::has_posed_parts), 1);
    EXPECT_EQ(w.m.get_i(rigless, Field::has_posed_parts), 0);
    // The oracle's arm leaves the piece out.
    const SubsystemSession t =
        subsystems::run(w.m, std::vector<int64_t>{rigless, rigged}, kHalf,
                        false);
    EXPECT_EQ(t.art_stepped, 0);
    EXPECT_TRUE(t.pose_changed.empty());
}

TEST(ArticulationPiece, ANoRowShipIsOnlyANoRowSkip) {
    // Its articulation is the driver's refusal (articulation_refusals
    // no_row; there is no Python tick_ship since Stage 3e): the session
    // lists no articulation for it, only its four NO_ROW skips.
    World w;
    const SubsystemSession s = run(w, {-1}, kHalf);
    EXPECT_EQ(s.art_stepped, 0);
    EXPECT_TRUE(s.art_refusals.empty());
    EXPECT_EQ(s.skips.size(), 4u);
}

TEST(ArticulationPiece, AnUnrepresentableRigIsRefused) {
    World w;
    const int64_t ship = w.stage_ship();
    const std::string leaf = "bad";
    w.m.set_rig_unrepresentable(leaf);
    w.m.set_art_leaf(ship, &leaf);
    const SubsystemSession s = run(w, {ship}, kHalf);
    ASSERT_EQ(s.art_refusals.size(), 1u);
    EXPECT_EQ(s.art_refusals[0].first, 0);
    EXPECT_EQ(s.art_refusals[0].second,
              static_cast<int32_t>(articulation::ArtRefusal::RIG));
    EXPECT_EQ(s.art_stepped, 0);
}

// The stage writes every value it computes, an unchanged one too (the
// identical-write skip went with the write log, Stage 3a): the row owns it.

TEST(SubsystemStep, AChangedValueIsWritten) {
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    w.plant(ship, prop, 500.0, 500.0, 0.0);
    const int64_t c = w.consumer(ship, 0, 60.0);
    run(w, {ship}, 0.25);
    EXPECT_EQ(w.m.get_f(c, Field::_power_wanted), 15.0);
    w.m.set_f(c, Field::_normal_power, 120.0);   // wants more: 30, not 15
    run(w, {ship}, 0.25);
    EXPECT_EQ(w.m.get_f(c, Field::_power_wanted), 30.0);
}

TEST(SubsystemStep, NegativeZeroIsOverwrittenWithZero) {
    // A consumer that wants nothing (off) writes 0.0 to every field; a row
    // holding -0.0 there takes the +0.0.
    World w;
    const int64_t ship = w.power_ship();
    const int64_t prop = w.power_prop(0.0, 1000.0, 1000.0, 1000.0, 1000.0);
    w.plant(ship, prop, 500.0, 500.0, 0.0);
    const int64_t c = w.consumer(ship, 0, 60.0);
    w.m.set_i(c, Field::_is_on, 0);
    w.m.set_f(c, Field::_power_wanted, 0.0);
    w.m.set_f(c, Field::_power_received, -0.0);
    w.m.set_f(c, Field::_efficiency, 0.0);
    w.m.set_f(c, Field::_power_factor, 0.0);
    run(w, {ship}, 0.25);
    EXPECT_FALSE(std::signbit(w.m.get_f(c, Field::_power_received)));
}

TEST(SubsystemStep, ANeverRampedFaceAtZeroIsSetByItsFirstRamp) {
    // Python's _ramp_fraction[f] starts None: fraction 0.0 with _ramp_set
    // 0.0. A first ramp of 0.0 sets it (None -> 0.0 float).
    World w;
    const int64_t ship = w.bare_ship();
    const int64_t sh = w.shield(ship);
    w.m.set_floats(sh, Field::_current_shields, std::vector<double>(6, 0.0));
    w.m.set_floats(sh, Field::_charge_per_second, std::vector<double>(6, 0.0));
    w.m.set_floats(sh, Field::_ramp_set, std::vector<double>(6, 0.0));
    w.m.set_f(sh, Field::_charge_accum, 0.49);
    run(w, {ship}, kDt);
    EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_set),
              std::vector<double>(6, 1.0));
    EXPECT_EQ(w.m.get_floats(sh, Field::_ramp_fraction),
              std::vector<double>(6, 0.0));
}
