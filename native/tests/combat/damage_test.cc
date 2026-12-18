// The native hit and condition chain (damage.h) on hand-built mirror rows:
// the ramp bands, the entries a write and a hit emit, in order, the class
// rules and the fallback's rollback. The native-vs-Python differential is
// tests/integration/test_native_damage_differential.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string_view>
#include <variant>
#include <vector>

#include "dauntless/combat/damage.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

constexpr std::array<double, 9> kIdentity{1, 0, 0, 0, 1, 0, 0, 0, 1};

struct World {
    TransformStore store;
    Mirror m{store};
    int64_t ship = -1, hull = -1, sensor = -1, shields = -1, system = -1,
            bank1 = -1, bank2 = -1;

    World() {
        auto [xi, xg] = store.alloc();
        store.set_position(xi, xg, 0.0, 0.0, 0.0);
        store.set_rotation(xi, xg, kIdentity);
        ship = m.register_row(Kind::Object, xi, xg, 1);
        m.set_i(ship, Field::is_ship_class, 1);
        m.set_i(ship, Field::_hurtable, 1);
        m.set_f(ship, Field::_scale, 1.0);
        m.set_fv(ship, Field::_shield_hull_box_center, {0.0, 0.0, 0.0});
        m.set_fv(ship, Field::_shield_hull_box_half, {1.0, 2.0, 0.5});
        m.set_i(ship, Field::hull_box_set, 1);

        hull = subsystem(1000.0, {0, 0, 0}, 0.0);
        m.set_i(hull, Field::_critical, 1);
        m.set_f(hull, Field::_disabled_percentage, 0.5);
        m.set_ref(ship, Field::_hull, hull);
        sensor = subsystem(200.0, {0.0, 1.5, 0.0}, 0.5);
        shields = subsystem(100.0, {0.0, 0.0, -3.0}, 0.0);
        m.set_i(shields, Field::_is_on, 1);
        m.set_floats(shields, Field::_current_shields,
                     {1000, 1000, 1000, 1000, 1000, 1000});
        m.set_floats(shields, Field::_max_shields,
                     {1000, 1000, 1000, 1000, 1000, 1000});
        m.set_floats(shields, Field::_ramp_fraction, {0, 0, 0, 0, 0, 0});
        m.set_floats(shields, Field::_ramp_set, {0, 0, 0, 0, 0, 0});
        m.set_ref(ship, Field::_shield_subsystem, shields);
        system = subsystem(100.0, {0.0, 0.0, 5.0}, 0.3);
        m.set_i(system, Field::dmg_class, kDmgAggregate);
        bank1 = subsystem(80.0, {0.5, 0.5, 0.3}, 0.3);
        bank2 = subsystem(80.0, {-0.5, 0.5, 0.3}, 0.3);
        for (int64_t b : {bank1, bank2}) {
            m.set_ref(b, Field::_parent_ship, -1);
            m.set_ref(b, Field::_parent_subsystem, system);
        }
        m.set_ids(system, Field::_children, {bank1, bank2});
        m.set_mount_order(ship, {sensor, system, bank1, bank2, shields});
    }

    int64_t subsystem(double max, const Vec3& pos, double radius) {
        int64_t s = m.register_row(Kind::Subsystem);
        m.set_f(s, Field::_max_condition, max);
        m.set_f(s, Field::_condition, max);
        m.set_f(s, Field::_disabled_percentage, 0.25);
        m.set_fv(s, Field::_position, {pos[0], pos[1], pos[2]});
        m.set_f(s, Field::s_radius, radius);
        m.set_ref(s, Field::_parent_ship, ship);
        m.set_i(s, Field::dmg_class, kDmgLeaf);
        return s;
    }

    double cond(int64_t s) const { return m.get_f(s, Field::_condition); }
    double face(int f) const {
        return m.get_floats(shields, Field::_current_shields).at(f);
    }

    HitInput hit(double damage, const Vec3& point) const {
        HitInput in;
        in.ship = ship;
        in.damage = damage;
        in.point = point;
        in.r_hit = 0.15;
        return in;
    }
};

std::vector<DamageKind> kinds(const DamageOut& out) {
    std::vector<DamageKind> k;
    for (const DamageEntry& e : out.entries) k.push_back(e.kind);
    return k;
}

using K = DamageKind;

}  // namespace

// ── The ramp (ShieldSubsystem.ApplyDamage) ──────────────────────────────────

TEST(Damage, NoRampYetReadsTheFaceLiveAndAbsorbsAtFullCharge) {
    World w;
    DamageOut out;
    apply_hit(w.m, w.hit(300.0, {0.0, 2.0, 0.0}), {}, out);
    EXPECT_EQ(w.face(0), 700.0);              // frac 1.0 >= 0.6: b = 0
    EXPECT_EQ(w.cond(w.hull), 1000.0);
    EXPECT_EQ(kinds(out), (std::vector<K>{K::HIT_PRESENT, K::WEAPON_HIT}));
}

TEST(Damage, TheLinearBandPassesAShareThrough) {
    World w;
    w.m.set_float_at(w.shields, Field::_current_shields, 0, 450.0);
    w.m.set_float_at(w.shields, Field::_ramp_fraction, 0, 0.45);
    w.m.set_float_at(w.shields, Field::_ramp_set, 0, 1.0);
    DamageOut out;
    apply_hit(w.m, w.hit(100.0, {0.0, 2.0, 0.0}), {}, out);
    const double b = 0.6 * (1.0 - 2.0 * (0.45 - 0.1));
    EXPECT_EQ(w.face(0), 450.0 - (1.0 - b) * 100.0);
    EXPECT_EQ(w.cond(w.hull), 1000.0 - b * 100.0);
}

TEST(Damage, AtOrBelowATenthTheFaceIsBypassed) {
    World w;
    w.m.set_float_at(w.shields, Field::_current_shields, 1, 50.0);
    w.m.set_float_at(w.shields, Field::_ramp_fraction, 1, 0.05);
    w.m.set_float_at(w.shields, Field::_ramp_set, 1, 1.0);
    DamageOut out;
    apply_hit(w.m, w.hit(80.0, {0.0, -2.0, 0.0}), {}, out);
    EXPECT_EQ(w.face(1), 50.0);
    EXPECT_EQ(w.cond(w.hull), 920.0);
}

TEST(Damage, AnOverdrawEmptiesTheFaceAndBleedsTheRest) {
    World w;
    w.m.set_float_at(w.shields, Field::_current_shields, 0, 400.0);
    w.m.set_float_at(w.shields, Field::_ramp_fraction, 0, 0.4);
    w.m.set_float_at(w.shields, Field::_ramp_set, 0, 1.0);
    DamageOut out;
    apply_hit(w.m, w.hit(900.0, {0.0, 2.0, 0.0}), {}, out);
    const double b = 0.6 * (1.0 - 2.0 * (0.4 - 0.1));
    const double nw = 400.0 - (1.0 - b) * 900.0;
    EXPECT_EQ(w.face(0), 0.0);
    EXPECT_EQ(w.cond(w.hull), 1000.0 - (b * 900.0 - nw));
}

TEST(Damage, TheFaceIsTheHullBoxsDominantAxis) {
    World w;
    // Normalised by the half-extents (1, 2, 0.5): z wins at (0.3, 0.3, 0.3)
    // although x and y are as long.
    EXPECT_EQ(shield_face(w.m, w.ship, {0.3, 0.3, 0.3}), 2);
    EXPECT_EQ(shield_face(w.m, w.ship, {0.3, 0.3, -0.3}), 3);
    EXPECT_EQ(shield_face(w.m, w.ship, {0.0, -1.0, 0.0}), 1);
    EXPECT_EQ(shield_face(w.m, w.ship, {-0.9, 0.1, 0.0}), 4);
    EXPECT_EQ(shield_face(w.m, w.ship, {0.9, 0.1, 0.0}), 5);
    // A tie of y with x goes to y (y -> z -> x).
    EXPECT_EQ(shield_face(w.m, w.ship, {1.0, 2.0, 0.0}), 0);
}

TEST(Damage, ANanHalfExtentKeepsTheBoxAsPythonDoes) {
    // _hull_box_for rejects only `hx <= 0.0`: a NaN half-extent keeps the
    // box, its x delta NaN, and every compare with it false -> face 5. The
    // raw-axis rule would read (0, 1, 0) as face 0.
    World w;
    w.m.set_fv(w.ship, Field::_shield_hull_box_half,
               {std::nan(""), 2.0, 0.5});
    EXPECT_EQ(shield_face(w.m, w.ship, {0.0, 1.0, 0.0}), 5);
    w.m.set_fv(w.ship, Field::_shield_hull_box_half, {0.0, 2.0, 0.5});
    EXPECT_EQ(shield_face(w.m, w.ship, {0.0, 1.0, 0.0}), 0);
}

// ── The condition chain ─────────────────────────────────────────────────────

TEST(Damage, AWriteEmitsWatchersThenTheEventThenTheRepair) {
    World w;
    w.m.set_i(w.sensor, Field::comb_watch_checks, 1);
    w.m.set_f(w.sensor, Field::comb_watch_value, 1.0);
    w.m.set_i(w.sensor, Field::cond_watch_checks, 0);   // a watcher, no checks
    w.m.set_f(w.sensor, Field::cond_watch_value, 1.0);
    DamageOut out;
    set_condition(w.m, w.sensor, 40.0, -1, -1, out);    // 20%: disabled
    EXPECT_EQ(kinds(out), (std::vector<K>{K::COND_WATCH, K::SUBSYS_EVENT,
                                          K::REPAIR_ADD}));
    const DamageEntry& watch = out.entries[0];
    EXPECT_EQ(watch.ops[1].integer, 1);                 // WATCH_COMBINED
    EXPECT_EQ(watch.ops[2].number, 1.0);
    EXPECT_EQ(watch.ops[3].number, 0.2);
    EXPECT_EQ(out.entries[1].ops[1].integer, 1);        // SUBSYS_DISABLED
    EXPECT_EQ(w.m.get_f(w.sensor, Field::comb_watch_value), 0.2);
    EXPECT_EQ(w.m.get_f(w.sensor, Field::cond_watch_value), 0.2);
    EXPECT_EQ(w.m.get_i(w.sensor, Field::_threshold_state), 1);
    // The row OWNS the watchers' values too (Stage 3d; our design): a
    // mirror write each, with its undo, in the Python's order (the
    // condition, the combined watcher, the condition watcher, the state).
    std::vector<Field> fields;
    for (const DamageUndo& u : out.undo) fields.push_back(u.f);
    EXPECT_EQ(fields, (std::vector<Field>{
                          Field::_condition, Field::comb_watch_value,
                          Field::cond_watch_value, Field::_threshold_state}));
    undo_damage(w.m, out.undo);
    EXPECT_EQ(w.m.get_f(w.sensor, Field::comb_watch_value), 1.0);
    EXPECT_EQ(w.m.get_f(w.sensor, Field::cond_watch_value), 1.0);
}

// Nothing a damage call does is delivered to Python as a write (Stage 3d:
// the rows own every value the chain writes), so DamageOut carries only the
// entries and the undo log.
template <class T>
constexpr bool kHasWrites = requires(T t) { t.writes; };

TEST(Damage, DamageOutCarriesNoWrites) {
    EXPECT_FALSE(kHasWrites<DamageOut>);
}

TEST(Damage, AConditionWriteIsNotLoggedForPythonAndKeepsItsUndo) {
    // The row OWNS `_condition` and `_threshold_state` (native App layer
    // Stage 3d; our design): the mirror write is the whole write, never
    // logged for a copy-back into Python (DamageOut has no writes); the
    // undo still holds the old value, so a fallback restores it.
    World w;                                            // no watchers
    DamageOut out;
    set_condition(w.m, w.sensor, 40.0, -1, -1, out);    // 20%: disabled
    EXPECT_EQ(w.cond(w.sensor), 40.0);
    EXPECT_EQ(w.m.get_i(w.sensor, Field::_threshold_state), 1);
    ASSERT_EQ(out.undo.size(), 2u);
    EXPECT_EQ(out.undo[0].h, w.sensor);
    EXPECT_EQ(out.undo[0].f, Field::_condition);
    EXPECT_EQ(out.undo[0].d, 200.0);
    EXPECT_EQ(out.undo[1].f, Field::_threshold_state);
    EXPECT_EQ(out.undo[1].i, 0);
    undo_damage(w.m, out.undo);
    EXPECT_EQ(w.cond(w.sensor), 200.0);
    EXPECT_EQ(w.m.get_i(w.sensor, Field::_threshold_state), 0);
}

TEST(Damage, AQueuedSubsystemEmitsNoRepair) {
    World w;
    w.m.set_i(w.sensor, Field::_in_repair_queue, 1);
    DamageOut out;
    set_condition(w.m, w.sensor, 150.0, -1, -1, out);
    EXPECT_TRUE(out.entries.empty());
}

TEST(Damage, ACriticalSubsystemAtZeroReportsItsCrossingOnce) {
    World w;
    DamageOut out;
    damage_system(w.m, w.ship, w.hull, 5000.0, 77, out);
    ASSERT_EQ(kinds(out), (std::vector<K>{K::SUBSYS_EVENT, K::REPAIR_ADD,
                                          K::ZERO_CROSS}));
    const DamageEntry& zc = out.entries[2];
    EXPECT_EQ(zc.ops[0].handle, w.ship);
    EXPECT_EQ(zc.ops[1].handle, w.hull);
    EXPECT_TRUE(zc.ops[2].boolean);                     // crossed
    EXPECT_EQ(zc.ops[3].type, DamageOperand::Type::Held);
    EXPECT_EQ(zc.ops[3].handle, 77);
    out.clear();
    w.m.set_i(w.hull, Field::_in_repair_queue, 1);
    set_condition(w.m, w.hull, 0.0, -1, -1, out);       // still at 0
    ASSERT_EQ(kinds(out), (std::vector<K>{K::ZERO_CROSS}));
    EXPECT_FALSE(out.entries[0].ops[2].boolean);        // critical, not crossed
}

TEST(Damage, AWeaponSystemIsDisabledOnlyWhenEveryBankIs) {
    World w;
    DamageOut out;
    set_condition(w.m, w.bank1, 0.0, -1, -1, out);
    EXPECT_EQ(w.m.get_i(w.system, Field::_threshold_state), 0);
    out.clear();
    set_condition(w.m, w.system, 10.0, -1, -1, out);    // its own write
    EXPECT_EQ(w.m.get_i(w.system, Field::_threshold_state), 0);  // bank2 up
    set_condition(w.m, w.bank2, 0.0, -1, -1, out);
    out.clear();
    set_condition(w.m, w.system, 9.0, -1, -1, out);
    EXPECT_EQ(w.m.get_i(w.system, Field::_threshold_state), 2);
}

// ── The hit ─────────────────────────────────────────────────────────────────

TEST(Damage, OverlapsAreDamagedInMountOrderAndTheFirstOfATieIsPrimary) {
    World w;
    HitInput in = w.hit(60.0, {0.0, 0.5, 0.3});
    in.bypass_shields = true;
    in.r_hit = 0.6;
    DamageOut out;
    apply_hit(w.m, in, {}, out);
    EXPECT_EQ(w.cond(w.hull), 940.0);
    EXPECT_EQ(w.cond(w.sensor), 140.0);
    EXPECT_EQ(w.cond(w.bank1), 20.0);
    EXPECT_EQ(w.cond(w.bank2), 20.0);
    EXPECT_EQ(w.cond(w.system), 100.0);                 // out of reach
    const DamageEntry& present = out.entries[out.entries.size() - 2];
    ASSERT_EQ(present.kind, K::HIT_PRESENT);
    EXPECT_EQ(present.count, 35);
    EXPECT_EQ(present.ops[11].handle, w.bank1);         // the tie's first
    EXPECT_EQ(present.ops[13].number, 180.0);           // three offered 60
    EXPECT_EQ(out.entries.back().kind, K::WEAPON_HIT);
    EXPECT_EQ(out.entries.back().count, 14);
    EXPECT_TRUE(out.entries.back().ops[13].boolean);    // a hull hit
}

TEST(Damage, AnUnhurtableShipTakesNothingAndStillReportsTheHit) {
    World w;
    w.m.set_i(w.ship, Field::_hurtable, 0);
    DamageOut out;
    apply_hit(w.m, w.hit(300.0, {0.0, 2.0, 0.0}), {}, out);
    EXPECT_EQ(w.face(0), 1000.0);
    EXPECT_TRUE(out.undo.empty());                      // nothing written
    ASSERT_EQ(kinds(out), (std::vector<K>{K::HIT_PRESENT, K::WEAPON_HIT}));
    EXPECT_FALSE(out.entries[0].ops[18].boolean);       // persist_decal
    EXPECT_EQ(out.entries[0].ops[12].number, 300.0);    // absorbed, as shown
}

TEST(Damage, TheCheatsActOnThePlayerOnly) {
    World w;
    DamageContext ctx;
    ctx.player = w.ship;
    ctx.god_mode = true;
    DamageOut out;
    apply_hit(w.m, w.hit(300.0, {0.0, 2.0, 0.0}), ctx, out);
    EXPECT_EQ(w.face(0), 1000.0);                       // god mode
    ctx.god_mode = false;
    ctx.double_damage = true;
    HitInput in = w.hit(100.0, {0.0, 2.0, 0.0});
    in.source = w.ship;                                 // the player fires
    apply_hit(w.m, in, ctx, out);
    EXPECT_EQ(w.face(0), 800.0);
    ctx.double_damage = false;
    ctx.npc_shields_off = true;
    ctx.player = -1;                                    // the ship is an NPC
    apply_hit(w.m, w.hit(50.0, {0.0, 2.0, 0.0}), ctx, out);
    EXPECT_EQ(w.face(0), 800.0);
    EXPECT_EQ(w.cond(w.hull), 950.0);
}

TEST(Damage, AFallbackRestoresEveryWriteAndKeepsWhatOutHeld) {
    World w;
    DamageOut out;
    set_condition(w.m, w.sensor, 150.0, -1, -1, out);
    const size_t entries = out.entries.size(), undo = out.undo.size();
    // The hull is written first, then the walk meets a row it cannot name.
    w.m.set_mount_order(w.ship, {w.sensor, kRefUnrepresentable});
    HitInput in = w.hit(100.0, {0.0, 1.0, 0.0});
    in.bypass_shields = true;
    EXPECT_THROW(apply_hit(w.m, in, {}, out), std::invalid_argument);
    EXPECT_EQ(w.cond(w.hull), 1000.0);
    EXPECT_EQ(w.cond(w.sensor), 150.0);
    EXPECT_EQ(w.m.get_i(w.hull, Field::_threshold_state), 0);
    EXPECT_EQ(out.entries.size(), entries);
    EXPECT_EQ(out.undo.size(), undo);
}

TEST(Damage, UndoDamageRestoresAHitAndOutKeepsOneUndoPerWrite) {
    // K2's pulse is rolled back with its walk (k2_beams.h): the undo log a
    // call leaves in `out` restores every value it wrote, faces included.
    // No write is delivered to Python (the row owns `_current_shields`,
    // Stage 3a, and every condition value, Stage 3d): every undo record
    // stands for a mirror write alone.
    World w;
    w.m.set_float_at(w.shields, Field::_current_shields, 0, 450.0);
    w.m.set_float_at(w.shields, Field::_ramp_fraction, 0, 0.45);
    w.m.set_float_at(w.shields, Field::_ramp_set, 0, 1.0);
    DamageOut out;
    set_condition(w.m, w.sensor, 150.0, -1, -1, out);
    const size_t first = out.undo.size();
    EXPECT_EQ(first, 1u);                               // the condition
    apply_hit(w.m, w.hit(100.0, {0.0, 2.0, 0.0}), {}, out);
    EXPECT_GT(out.undo.size(), first + 1);              // face 0, the hull
    EXPECT_NE(w.face(0), 450.0);
    EXPECT_NE(w.cond(w.hull), 1000.0);
    undo_damage(w.m, out.undo, first);
    EXPECT_EQ(w.face(0), 450.0);
    EXPECT_EQ(w.cond(w.hull), 1000.0);
    EXPECT_EQ(w.m.get_i(w.hull, Field::_threshold_state), 0);
    EXPECT_EQ(w.cond(w.sensor), 150.0);   // before `first`: kept
    undo_damage(w.m, out.undo);
    EXPECT_EQ(w.cond(w.sensor), 200.0);
}

// ── subsystems.py ShipSubsystem.SetMaxCondition (Stage 3d spec §3.4) ───────

TEST(Damage, SetMaxConditionSeedsTheConditionOnlyWhenAtMax) {
    World w;
    DamageOut at_max;                                   // 200 of 200
    set_max_condition(w.m, w.sensor, 300.0, at_max);
    EXPECT_EQ(w.cond(w.sensor), 300.0);                 // seeded
    EXPECT_EQ(w.m.get_f(w.sensor, Field::_max_condition), 300.0);
    std::vector<Field> fields;
    for (const DamageUndo& u : at_max.undo) fields.push_back(u.f);
    EXPECT_EQ(fields, (std::vector<Field>{Field::_condition,
                                          Field::_max_condition}));

    w.m.set_f(w.sensor, Field::_condition, 150.0);      // below max
    DamageOut below;
    set_max_condition(w.m, w.sensor, 700.0, below);     // ~21%: disabled
    EXPECT_EQ(w.cond(w.sensor), 150.0);                 // not seeded
    EXPECT_EQ(w.m.get_f(w.sensor, Field::_max_condition), 700.0);
    fields.clear();
    for (const DamageUndo& u : below.undo) fields.push_back(u.f);
    EXPECT_EQ(fields, (std::vector<Field>{Field::_max_condition,
                                          Field::_threshold_state}));
    EXPECT_EQ(kinds(below), (std::vector<K>{K::SUBSYS_EVENT}));
    undo_damage(w.m, below.undo);
    EXPECT_EQ(w.m.get_f(w.sensor, Field::_max_condition), 300.0);
    EXPECT_EQ(w.m.get_i(w.sensor, Field::_threshold_state), 0);
}

TEST(Damage, SetMaxConditionRefusalLeavesNothingToUndo) {
    // A refusal after the first write (the watcher's percentage reads a
    // _property the mirror cannot name) rolls the session back: nothing
    // changed, and what `out` held before the call is kept.
    World w;
    DamageOut out;
    set_condition(w.m, w.sensor, 150.0, -1, -1, out);
    const size_t entries = out.entries.size(), undo = out.undo.size();
    w.m.set_i(w.sensor, Field::cond_watch_checks, 0);   // handed out
    w.m.set_ref(w.sensor, Field::_property, kRefUnrepresentable);
    EXPECT_THROW(set_max_condition(w.m, w.sensor, 300.0, out),
                 std::invalid_argument);
    EXPECT_EQ(w.cond(w.sensor), 150.0);
    EXPECT_EQ(w.m.get_f(w.sensor, Field::_max_condition), 200.0);
    EXPECT_EQ(out.entries.size(), entries);
    EXPECT_EQ(out.undo.size(), undo);
}

TEST(Damage, APropertyWhoseMaxConditionIsNotOkRefuses) {
    // Stage 3e Task 3: a Property row whose MaxCondition the row could not
    // hold (MaxCondition_ok 0, the value stored neutral) is kept, and the
    // chain's GetMaxCondition refuses, as for a _property it cannot name:
    // the caller's Python body runs (`unrepresentable`).
    World w;
    DamageOut out;
    const int64_t p = w.m.register_row(Kind::Property);
    w.m.set_i(p, Field::MaxCondition_ok, 1);
    w.m.set_ref(w.sensor, Field::_property, p);
    set_condition(w.m, w.sensor, 150.0, -1, -1, out);   // answered
    const size_t entries = out.entries.size(), undo = out.undo.size();
    w.m.set_i(p, Field::MaxCondition_ok, 0);
    EXPECT_THROW(set_condition(w.m, w.sensor, 120.0, -1, -1, out),
                 std::invalid_argument);
    EXPECT_EQ(w.cond(w.sensor), 150.0);
    EXPECT_EQ(out.entries.size(), entries);
    EXPECT_EQ(out.undo.size(), undo);
}

TEST(Damage, AHitOnAnObjectThatIsNoShipClassOnlyReportsItself) {
    // C runtime phase 2 Task 12 (THE SHIP RULES): shields, the hull, the
    // subsystem walk and the immunity flag are a ShipClass's, so an Object
    // row of another class -- with a hull, a shield and mounts the ship
    // rules would read -- writes nothing and reports the whole damage as
    // reaching the hull, committed (never immune: `_hurtable` 0 here).
    World w;
    DamageOut out;
    w.m.set_i(w.ship, Field::is_ship_class, 0);
    w.m.set_i(w.ship, Field::_hurtable, 0);
    apply_hit(w.m, w.hit(150.0, {0.0, 1.5, 0.0}), {}, out);
    EXPECT_TRUE(out.undo.empty());
    EXPECT_EQ(w.cond(w.hull), 1000.0);
    EXPECT_EQ(w.cond(w.sensor), 200.0);
    EXPECT_EQ(w.face(0), 1000.0);
    ASSERT_EQ(kinds(out), (std::vector<K>{K::HIT_PRESENT, K::WEAPON_HIT}));
    const DamageEntry& p = out.entries[0];
    EXPECT_EQ(p.ops[0].handle, w.ship);
    EXPECT_EQ(p.ops[10].number, 150.0);        // damage
    EXPECT_EQ(p.ops[11].handle, -1);           // no primary subsystem
    EXPECT_EQ(p.ops[12].number, 0.0);          // absorbed_shields
    EXPECT_EQ(p.ops[13].number, 0.0);          // absorbed_subsystem
    EXPECT_EQ(p.ops[14].number, 0.0);          // absorbed_hull
    EXPECT_TRUE(p.ops[18].boolean);            // persist_decal (commit)
    EXPECT_TRUE(out.entries[1].ops[13].boolean);   // is_hull_hit
}

TEST(Damage, ARowlessHitReportsItsTargetOperand) {
    // A debris chunk or a torpedo: no row, so the report's target is the
    // Target operand the binding resolves; the 2x cheat reads the source.
    World w;
    DamageOut out;
    HitInput in = w.hit(10.0, {1.0, 2.0, 3.0});
    in.ship = -1;
    in.source = w.ship;
    DamageContext ctx;
    ctx.player = w.ship;
    ctx.double_damage = true;
    apply_hit_rowless(w.m, in, ctx, out);
    EXPECT_TRUE(out.undo.empty());
    ASSERT_EQ(kinds(out), (std::vector<K>{K::HIT_PRESENT, K::WEAPON_HIT}));
    for (const DamageEntry& e : out.entries)
        EXPECT_EQ(e.ops[0].type, DamageOperand::Type::Target);
    EXPECT_EQ(out.entries[0].ops[10].number, 20.0);
    EXPECT_EQ(out.entries[1].ops[2].number, 20.0);
    EXPECT_TRUE(out.entries[0].ops[18].boolean);
}

// ── Representability (phase 6 follow-up 3: no per-tick patch scan) ──────────
// What a kernel checks before it applies a hit: answered from the mirror
// alone. An instance attribute on the ship or its subsystems is not looked
// for (spec Part A: a stage never falls back because a method was patched).

TEST(Damage, RepresentableTargetWithLiveSubsystems) {
    World w;
    EXPECT_TRUE(dmg_target_representable(w.m, w.ship));
    // None (-1) is representable: no hull, no shield generator, an empty
    // mount order.
    w.m.set_ref(w.ship, Field::_hull, -1);
    w.m.set_ref(w.ship, Field::_shield_subsystem, -1);
    w.m.set_mount_order(w.ship, {});
    EXPECT_TRUE(dmg_target_representable(w.m, w.ship));
}

TEST(Damage, UnrepresentableMountHandsBack) {
    World w;
    w.m.set_mount_order(w.ship, {w.sensor, kRefUnrepresentable});
    EXPECT_FALSE(dmg_target_representable(w.m, w.ship));
    // A freed row in the mount order: the mirror cannot name it either.
    World g;
    g.m.unregister_row(g.sensor);
    EXPECT_FALSE(dmg_target_representable(g.m, g.ship));
}

TEST(Damage, GoneHullRowHandsBack) {
    World w;
    w.m.unregister_row(w.hull);
    EXPECT_FALSE(dmg_target_representable(w.m, w.ship));
    World u;
    u.m.set_ref(u.ship, Field::_hull, kRefUnrepresentable);
    EXPECT_FALSE(dmg_target_representable(u.m, u.ship));
}

TEST(Damage, UnrepresentableShieldHandsBack) {
    World w;
    w.m.set_ref(w.ship, Field::_shield_subsystem, kRefUnrepresentable);
    EXPECT_FALSE(dmg_target_representable(w.m, w.ship));
}

TEST(Damage, NoObjectRowHandsBack) {
    World w;
    EXPECT_FALSE(dmg_target_representable(w.m, -1));
    EXPECT_FALSE(dmg_target_representable(w.m, kRefUnrepresentable));
    EXPECT_FALSE(dmg_target_representable(w.m, w.sensor));  // another kind
    const int64_t ship = w.ship;
    w.m.unregister_row(ship);                                // freed
    EXPECT_FALSE(dmg_target_representable(w.m, ship));
}
