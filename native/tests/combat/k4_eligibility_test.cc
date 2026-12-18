#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

#include "dauntless/combat/k4_eligibility.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/step_scan.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

struct World {
    TransformStore store;
    Mirror m{store};
    StepScan scan;

    // A set's frame starts UNRESOLVED (frame_of raised at its door: a
    // compare that needs it is K4's `frame` refusal, as a set missing from
    // the per-step table was) until frame() writes one.
    int64_t set() {
        const int64_t h = m.register_row(Kind::Set);
        m.set_system_frame(h, kFrameUnresolved, {0.0, 0.0, 0.0});
        return h;
    }
    void frame(int64_t s, int64_t sys, const Vec3& anchor) {
        m.set_system_frame(s, sys, anchor);
    }

    int64_t ship(int64_t in_set, double x, double radius, uint64_t py_id) {
        auto [i, g] = store.alloc();
        store.set_position(i, g, x, 0.0, 0.0);
        const int64_t h = m.register_row(Kind::Object, i, g, -1, py_id);
        m.set_i(h, Field::is_damageable, 1);
        m.set_i(h, Field::is_ship_class, 1);
        m.set_ref(h, Field::_containing_set, in_set);
        m.set_f(h, Field::o_radius, radius);
        return h;
    }

    // The binding's part of the scan (every entry a row, list indices
    // 0..n-1), then the row checks. Returns how many were left out.
    int64_t scan_ships(const std::vector<int64_t>& ships) {
        scan.begin();
        scan.reset_counts();
        scan.ships = ships;
        scan.index.clear();
        for (size_t i = 0; i < ships.size(); ++i)
            scan.index.push_back(static_cast<int64_t>(i));
        check_rows(m, scan);
        int64_t out = 0;
        for (const int64_t n : scan.counts) out += n;
        return out;
    }
    int64_t excluded(ScanWhy why) const {
        return scan.counts[static_cast<size_t>(why)];
    }
};

}  // namespace

// Equal scores (identical ships at one point) break by py_id, ascending,
// whatever the list order.
TEST(K4, TieBreak) {
    World w;
    const int64_t s = w.set();
    const int64_t player = w.ship(s, 0.0, 2.0, 1000);
    // py_ids deliberately out of list order.
    const uint64_t ids[] = {907, 300, 512, 120, 777, 640, 233, 450};
    std::vector<int64_t> ships{player};
    for (uint64_t id : ids) ships.push_back(w.ship(s, 5.0, 2.0, id));
    ASSERT_EQ(w.scan_ships(ships), 0);
    const K4Result r = k4_eligible(w.m, w.scan, player, 6, 1.0, 1.0);
    ASSERT_TRUE(r.ok);
    // Five slots after the player: py_ids 120, 233, 300, 450, 512, which
    // sit at list indices 4, 7, 2, 8, 3.
    EXPECT_EQ(r.indices, (std::vector<int64_t>{4, 7, 2, 8, 3}));
    // max_count 1: the player alone; 0 and negative likewise.
    EXPECT_TRUE(k4_eligible(w.m, w.scan, player, 1, 1.0, 1.0).indices.empty());
    EXPECT_TRUE(k4_eligible(w.m, w.scan, player, 0, 1.0, 1.0).indices.empty());
    EXPECT_TRUE(k4_eligible(w.m, w.scan, player, -3, 1.0, 1.0).indices.empty());
    // No player: six slots, the player row is just another ship (py_id 1000
    // is the largest, so it loses every tie).
    const K4Result np = k4_eligible(w.m, w.scan, -1, 6, 1.0, 1.0);
    ASSERT_TRUE(np.ok);
    EXPECT_EQ(np.indices, (std::vector<int64_t>{4, 7, 2, 8, 3, 6}));
}

// The size term reads the SCALED radius (world_radius): a base-1.0 ship at
// scale 3 outsizes a base-2.0 one; a NaN scale falls back to the base.
TEST(K4, SizeUsesScaledRadius) {
    World w;
    const int64_t s = w.set();
    const int64_t a = w.ship(s, 1.0, 1.0, 1);
    const int64_t b = w.ship(s, 1.0, 2.0, 2);
    ASSERT_EQ(w.scan_ships({a, b}), 0);
    w.m.set_f(a, Field::_scale, 3.0);
    K4Result r = k4_eligible(w.m, w.scan, -1, 1, 0.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{0}));
    w.m.set_f(a, Field::_scale, std::numeric_limits<double>::quiet_NaN());
    r = k4_eligible(w.m, w.scan, -1, 1, 0.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{1}));
}

// E1: max(radii, default=0.0) or 1.0 -- all-zero radii (either sign) and
// an empty list divide by 1.0; a negative maximum stays.
TEST(K4, MaxROrOne) {
    World w;
    const int64_t s = w.set();
    // All zero: size 0.0 everywhere, so proximity alone decides: nearest
    // first.
    std::vector<int64_t> ships{w.ship(s, 3.0, -0.0, 1), w.ship(s, 1.0, 0.0, 2),
                               w.ship(s, 2.0, 0.0, 3)};
    const int64_t player = w.ship(s, 0.0, 0.0, 4);
    ASSERT_EQ(w.scan_ships(ships), 0);
    K4Result r = k4_eligible(w.m, w.scan, player, 3, 1.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{1, 2}));
    // A NaN size would show up here: 0.0 / 0.0. With max_r 1.0 every score
    // is finite, so the call succeeds; a weight of 0 on proximity leaves
    // every score 0.0 and the order to py_id.
    r = k4_eligible(w.m, w.scan, player, 3, 0.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{0, 1}));
    // Empty list: nothing to add.
    ASSERT_EQ(w.scan_ships({}), 0);
    r = k4_eligible(w.m, w.scan, player, 6, 1.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_TRUE(r.indices.empty());
    // Negative radii: max_r is the (negative) maximum, not 1.0, so size =
    // r / max_r flips the order: -4 / -1 = 4 beats -1 / -1 = 1.
    World n;
    const int64_t ns = n.set();
    std::vector<int64_t> neg{n.ship(ns, 0.0, -1.0, 1), n.ship(ns, 0.0, -4.0, 2)};
    ASSERT_EQ(n.scan_ships(neg), 0);
    r = k4_eligible(n.m, n.scan, -1, 1, 1.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{1}));
    // A NaN radius: refused, nothing eligible.
    n.m.set_f(neg[0], Field::o_radius, std::numeric_limits<double>::quiet_NaN());
    r = k4_eligible(n.m, n.scan, -1, 1, 1.0, 1.0);
    EXPECT_FALSE(r.ok);
    EXPECT_EQ(r.why, K4Refusal::nonfinite);
    EXPECT_TRUE(r.indices.empty());
}

// offset_between(a, a): exact zeros for a live set whose frame is
// unresolved (Python never resolves it); None for no set; -2
// unrepresentable.
TEST(Frames, SameSetShortCircuit) {
    World w;
    const int64_t s = w.set();
    Vec3 out{9.0, 9.0, 9.0};
    ASSERT_EQ(w.m.set(s)->set_frame_sys, kFrameUnresolved);
    EXPECT_EQ(offset_between(w.m, w.scan, s, s, out), OffsetStatus::ok);
    EXPECT_EQ(std::signbit(out[0]), false);
    EXPECT_EQ(out, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(offset_between(w.m, w.scan, -1, -1, out), OffsetStatus::none);
    EXPECT_EQ(offset_between(w.m, w.scan, kRefUnrepresentable,
                             kRefUnrepresentable, out),
              OffsetStatus::unrepresentable);
    // A freed set is not a set any more.
    const int64_t gone = w.set();
    w.m.unregister_row(gone);
    EXPECT_EQ(offset_between(w.m, w.scan, gone, gone, out),
              OffsetStatus::unrepresentable);
}

// Different sets: different frame keys (or a None frame) -> None; one key
// -> b.anchor - a.anchor; a set with no entry -> missing.
TEST(Frames, DifferentKeysNone) {
    World w;
    const int64_t a = w.set(), b = w.set(), c = w.set(), d = w.set(),
                  e = w.set();
    w.frame(a, 0, {10.0, 0.5, -2.0});
    w.frame(b, 0, {1000.25, 0.5, 3.0});
    w.frame(c, 1, {10.0, 0.5, -2.0});
    w.frame(d, kFrameOwn, {0.0, 0.0, 0.0});
    Vec3 out{};
    EXPECT_EQ(offset_between(w.m, w.scan, a, c, out), OffsetStatus::none);
    EXPECT_EQ(offset_between(w.m, w.scan, a, d, out), OffsetStatus::none);
    EXPECT_EQ(offset_between(w.m, w.scan, d, a, out), OffsetStatus::none);
    EXPECT_EQ(offset_between(w.m, w.scan, a, -1, out), OffsetStatus::none);
    EXPECT_EQ(offset_between(w.m, w.scan, -1, a, out), OffsetStatus::none);
    ASSERT_EQ(offset_between(w.m, w.scan, a, b, out), OffsetStatus::ok);
    EXPECT_EQ(out, (Vec3{1000.25 - 10.0, 0.5 - 0.5, 3.0 - -2.0}));
    ASSERT_EQ(offset_between(w.m, w.scan, b, a, out), OffsetStatus::ok);
    EXPECT_EQ(out, (Vec3{10.0 - 1000.25, 0.5 - 0.5, -2.0 - 3.0}));
    EXPECT_EQ(offset_between(w.m, w.scan, a, e, out), OffsetStatus::missing);
    EXPECT_EQ(offset_between(w.m, w.scan, a, kRefUnrepresentable, out),
              OffsetStatus::unrepresentable);
}

// The row checks leave each ship they cannot represent OUT of the scan,
// counted by why -- a later duplicate (the first stays), no real IsDead,
// not a ShipClass, an unrepresentable set, a stale row -- and keep the
// rest, with their ships_list indices; the scan is always taken. The sets
// in play are the kept ships', then the torpedoes' own, their targets' and
// their sources', distinct, in first-seen order.
TEST(StepScan, LeavesOutEachShipItCannotRepresent) {
    World w;
    const int64_t s1 = w.set(), s2 = w.set(), s3 = w.set(), s4 = w.set();
    const int64_t a = w.ship(s2, 0.0, 1.0, 1), b = w.ship(s1, 0.0, 1.0, 2),
                  c = w.ship(-1, 0.0, 1.0, 3), d = w.ship(s2, 0.0, 1.0, 4);
    const int64_t far = w.ship(s4, 0.0, 1.0, 5);  // not listed
    const int64_t t = w.m.torpedoes().add(-1, -1);
    w.m.set_torpedo_ref(t, TorpField::_containing_set, s3);
    w.m.set_torpedo_ref(t, TorpField::_target_ship, far);
    const int64_t t2 = w.m.torpedoes().add(-1, -1);
    w.m.set_torpedo_ref(t2, TorpField::_containing_set, s1);
    ASSERT_EQ(w.scan_ships({a, b, c, d}), 0);
    EXPECT_TRUE(w.scan.taken);
    EXPECT_EQ(w.scan.sets, (std::vector<int64_t>{s2, s1, s3, s4}));
    EXPECT_EQ(w.scan_ships({a, b, a}), 1);
    EXPECT_EQ(w.excluded(ScanWhy::duplicate), 1);
    EXPECT_EQ(w.scan.ships, (std::vector<int64_t>{a, b}));
    EXPECT_EQ(w.scan.index, (std::vector<int64_t>{0, 1}));
    EXPECT_TRUE(w.scan.excluded.empty());  // a duplicate's row stays in
    w.m.set_i(d, Field::is_damageable, 0);
    EXPECT_EQ(w.scan_ships({a, d, b}), 1);
    EXPECT_EQ(w.excluded(ScanWhy::is_dead), 1);
    EXPECT_EQ(w.scan.ships, (std::vector<int64_t>{a, b}));
    EXPECT_EQ(w.scan.index, (std::vector<int64_t>{0, 2}));
    EXPECT_EQ(w.scan.excluded, (std::vector<int64_t>{d}));
    // Not a ShipClass: an engine class (ProximityCheck) may answer
    // GetRadius from another attribute.
    w.m.set_i(d, Field::is_damageable, 1);
    w.m.set_i(d, Field::is_ship_class, 0);
    EXPECT_EQ(w.scan_ships({a, d}), 1);
    EXPECT_EQ(w.excluded(ScanWhy::not_ship), 1);
    w.m.set_ref(b, Field::_containing_set, kRefUnrepresentable);
    EXPECT_EQ(w.scan_ships({a, b}), 1);
    EXPECT_EQ(w.excluded(ScanWhy::set), 1);
    w.m.unregister_row(c);
    EXPECT_EQ(w.scan_ships({a, c}), 1);
    EXPECT_EQ(w.excluded(ScanWhy::stale), 1);
    EXPECT_EQ(w.scan.ships, (std::vector<int64_t>{a}));
    EXPECT_TRUE(w.scan.taken);
    const uint64_t serial = w.scan.serial;
    w.scan.begin();
    EXPECT_EQ(w.scan.serial, serial + 1);
    EXPECT_FALSE(w.scan.taken);
    EXPECT_TRUE(w.scan.ships.empty() && w.scan.sets.empty() &&
                w.scan.index.empty());
}

// A why is "fresh" the first time it is counted (the driver's one log
// line), and not again until reset_counts().
TEST(StepScan, AnExclusionIsFreshOnce) {
    World w;
    const int64_t s = w.set();
    const int64_t a = w.ship(s, 0.0, 1.0, 1);
    w.scan_ships({a, a});
    const uint32_t bit = 1u << static_cast<int>(ScanWhy::duplicate);
    EXPECT_EQ(w.scan.fresh, bit);
    w.scan.fresh = 0;
    w.scan.begin();
    w.scan.ships = {a, a};
    w.scan.index = {0, 1};
    check_rows(w.m, w.scan);
    EXPECT_EQ(w.scan.fresh, 0u);
    EXPECT_EQ(w.excluded(ScanWhy::duplicate), 2);
}

// The scan's gather over the tick's held roster read (native App layer
// Stage 11+12 Task B2): each member with an Object handle kept at its
// roster position, a row-less member (-1) or a non-Object handle left out
// (no_row, counted, fresh once); begin() keeps the held read, so a second
// scan in the step scans the same members; drop_roster() ends it.
TEST(StepScan, GatherRosterKeepsRosterIndicesAndLeavesOutRowLess) {
    World w;
    const int64_t s = w.set();
    const int64_t a = w.ship(s, 0.0, 1.0, 1), b = w.ship(s, 1.0, 1.0, 2);
    const int64_t obj = static_cast<int64_t>(Kind::Object);
    const int shift = kHandleKindShift;
    w.scan.hold_roster({a, -1, b, s});
    ASSERT_TRUE(w.scan.roster_held);
    for (int pass = 0; pass < 2; ++pass) {
        w.scan.begin();
        gather_roster(w.scan, obj, shift);
        check_rows(w.m, w.scan);
        EXPECT_EQ(w.scan.ships, (std::vector<int64_t>{a, b}));
        EXPECT_EQ(w.scan.index, (std::vector<int64_t>{0, 2}));
        EXPECT_EQ(w.excluded(ScanWhy::no_row), 2 * (pass + 1));
        const uint32_t bit = 1u << static_cast<int>(ScanWhy::no_row);
        EXPECT_EQ(w.scan.fresh, pass == 0 ? bit : 0u);
        EXPECT_TRUE(w.scan.taken);
        EXPECT_TRUE(w.scan.roster_held);
    }
    w.scan.drop_roster();
    EXPECT_FALSE(w.scan.roster_held);
    EXPECT_TRUE(w.scan.roster.empty());
}

// A ship left out of the scan is never eligible, and its radius is not in
// E1's maximum; K4 returns the kept ships' ships_list indices.
TEST(K4, AnExcludedShipIsNeverEligible) {
    World w;
    const int64_t s = w.set();
    const int64_t big = w.ship(s, 1.0, 50.0, 1);
    const int64_t a = w.ship(s, 2.0, 1.0, 2), b = w.ship(s, 3.0, 2.0, 3);
    w.m.set_i(big, Field::is_ship_class, 0);
    ASSERT_EQ(w.scan_ships({big, a, b}), 1);
    const K4Result r = k4_eligible(w.m, w.scan, -1, 5, 0.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{2, 1}));
}

// No scan taken this step: a protocol error, never a silent empty set.
TEST(K4, NoScanIsAProtocolError) {
    World w;
    w.scan.begin();
    EXPECT_THROW(k4_eligible(w.m, w.scan, -1, 5, 1.0, 1.0), std::logic_error);
}

// A ship in another frame (or in no set) gets prox 0.0; one in the same
// system but another region is shifted by the anchor difference.
TEST(K4, CrossFrameNoProximity) {
    World w;
    const int64_t a1 = w.set(), a2 = w.set(), b1 = w.set();
    const int64_t player = w.ship(a1, 10.0, 1.0, 1);
    const int64_t other_frame = w.ship(b1, 10.0, 1.0, 2);
    const int64_t far_same = w.ship(a1, 900.0, 1.0, 3);
    const int64_t shifted = w.ship(a2, -990.0, 1.0, 4);  // 0 GU after shift
    const int64_t setless = w.ship(-1, 10.0, 1.0, 5);
    ASSERT_EQ(w.scan_ships({player, other_frame, far_same, shifted, setless}),
              0);
    // No frames yet: the cross-set compare is missing an entry (refused).
    K4Result r = k4_eligible(w.m, w.scan, player, 3, 1.0, 1.0);
    EXPECT_FALSE(r.ok);
    EXPECT_EQ(r.why, K4Refusal::frame);
    w.frame(a1, 0, {0.0, 0.0, 0.0});
    w.frame(a2, 0, {1000.0, 0.0, 0.0});
    w.frame(b1, 1, {0.0, 0.0, 0.0});
    r = k4_eligible(w.m, w.scan, player, 3, 1.0, 1.0);
    ASSERT_TRUE(r.ok);
    EXPECT_EQ(r.indices, (std::vector<int64_t>{3, 2}));
    // A stale player: refused, nothing eligible.
    r = k4_eligible(w.m, w.scan, setless + 1, 3, 1.0, 1.0);
    EXPECT_FALSE(r.ok);
    EXPECT_EQ(r.why, K4Refusal::player);
}
