// The native radiation driver (radiation_step.h) on hand-built mirror rows:
// the 16 Hz entries and the accumulator, the skips (difficulty, warping, an
// armed local nebula, no radiation), multiplicity, the outage list (ticking,
// ending by time, by a ship gone or out of action; reset and forget), the
// profile's radiation column, and THE REFUSALS. The Python side, against the
// frozen oracle, is tests/unit/test_stage4d_radiation_driver.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/nebula_track.h"
#include "dauntless/combat/profile_eval.h"
#include "dauntless/combat/radiation_step.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::radiation;
using dauntless::TransformStore;

namespace {

constexpr double kDt = 1.0 / 60.0;
constexpr double kAlive = 1.0e9;  // _life_time at or above DYING_THRESHOLD

struct World {
    TransformStore store;
    Mirror m{store};
    std::vector<RadiationMember> members;
    int64_t set = -1, profile = -1;

    // A mapped set: star at the origin, anchor (0, 1000, 0); the profile's
    // radiation `rad` everywhere.
    explicit World(double rad = 1.0) {
        profile = m.register_row(Kind::Profile);
        m.set_profile_rows(profile, {{0.0, 0.0, rad}}, 0.0);
        set = m.register_row(Kind::Set);
        m.set_frame(set, profile, {0.0, 1000.0, 0.0}, {0.0, 0.0, 0.0});
    }

    int64_t ship(double x = 0.0, bool warp_engine = true) {
        auto [xi, xg] = store.alloc();
        store.set_position(xi, xg, x, 0.0, 0.0);
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_ship_class, 1);
        m.set_i(h, Field::warp_lookup_stock, 1);
        m.set_f(h, Field::_life_time, kAlive);
        m.set_ref(h, Field::_containing_set, set);
        if (warp_engine) {
            const int64_t w = sub();
            m.set_ref(h, Field::_warp_engine_subsystem, w);
        }
        members.push_back({h, true});
        return h;
    }

    int64_t sub() {
        const int64_t s = m.register_row(Kind::Subsystem);
        m.set_i(s, Field::is_warping_stock, 1);
        return s;
    }

    int64_t warp_of(int64_t ship) {
        return m.get_ref(ship, Field::_warp_engine_subsystem);
    }

    RadiationSession run(double dt = kDt, double mult = 1.0) {
        return step(m, members, dt, mult);
    }
};

std::vector<int64_t> ships_of(const RadiationSession& s) {
    std::vector<int64_t> out;
    for (const RadiationEntry& e : s.entries) out.push_back(e.ship);
    return out;
}

size_t count(const RadiationSession& s, RadiationRefusal r) {
    return s.refusals[static_cast<size_t>(r)];
}

}  // namespace

TEST(RadiationStep, SixteenEventsASecondCarryingRAndM) {
    World w(0.4);
    const int64_t s = w.ship();
    std::vector<RadiationEntry> all;
    for (int i = 0; i < 61; ++i)
        for (const RadiationEntry& e : w.run(kDt, 0.5).entries)
            all.push_back(e);
    ASSERT_EQ(all.size(), 16u);
    EXPECT_EQ(all[0].ship, s);
    EXPECT_EQ(all[0].r, 0.4);
    EXPECT_EQ(all[0].m, 0.5);
}

TEST(RadiationStep, TheAccumulatorBanksAndCarriesTheRemainder) {
    World w;
    const int64_t s = w.ship();
    EXPECT_TRUE(w.run(0.05).entries.empty());
    auto acc = accumulators(w.m);
    ASSERT_EQ(acc.size(), 1u);
    EXPECT_EQ(acc[0].first, s);
    EXPECT_EQ(acc[0].second, 0.0 + 0.05);
    // 0.05 + 0.15 = 0.2 -> three events, 0.2 - 3/16 left.
    RadiationSession b = w.run(0.15);
    EXPECT_EQ(b.entries.size(), 3u);
    double want = 0.05 + 0.15;
    for (int i = 0; i < 3; ++i) want -= 1.0 / 16.0;
    EXPECT_EQ(accumulators(w.m)[0].second, want);
}

TEST(RadiationStep, SkipsDropTheAccumulator) {
    World w;
    const int64_t s = w.ship();
    w.run(0.05);
    ASSERT_EQ(accumulators(w.m).size(), 1u);
    // Easy difficulty: nobody is served, every accumulator dropped.
    EXPECT_TRUE(w.run(1.0, 0.0).entries.empty());
    EXPECT_TRUE(accumulators(w.m).empty());
    EXPECT_EQ(w.m.get_i(s, Field::rad_accum_set), 0);
    // Warping: skipped.
    w.m.set_i(w.warp_of(s), Field::_warp_state, 4);
    EXPECT_TRUE(w.run(1.0).entries.empty());
    w.m.set_i(w.warp_of(s), Field::_warp_state, 0);
    EXPECT_EQ(w.run(1.0 / 16.0).entries.size(), 1u);
}

TEST(RadiationStep, NoRadiationAndNoFrameAreClearSpace) {
    World w(0.0);
    w.ship();
    EXPECT_TRUE(w.run(1.0).entries.empty());
    World u;
    const int64_t s = u.ship();
    u.m.set_frame(u.set, -1, {0, 0, 0}, {0, 0, 0});  // unmapped
    EXPECT_TRUE(u.run(1.0).entries.empty());
    u.m.set_ref(s, Field::_containing_set, -1);       // in no set
    EXPECT_TRUE(u.run(1.0).entries.empty());
    EXPECT_TRUE(accumulators(u.m).empty());
}

TEST(RadiationStep, AShipInsideAnArmedNebulaRidesItsEvents) {
    World w;
    const int64_t s = w.ship();
    const int64_t t = w.ship(5000.0);
    // An armed stock nebula around s, tracked once.
    auto [xi, xg] = w.store.alloc();
    const int64_t n = w.m.register_row(Kind::Object, xi, xg);
    w.m.set_i(n, Field::is_meta_nebula, 1);
    w.m.set_i(n, Field::nebula_stock, 1);
    w.m.set_spheres(n, {{0.0, 0.0, 0.0, 100.0}});
    w.m.set_floats(n, Field::_damage, {0.0, 1600.0});
    std::vector<nebula::NebulaMember> nm{{n, false}, {s, true}, {t, true}};
    nebula::step(w.m, nm, kDt);
    EXPECT_EQ(ships_of(w.run(1.0 / 16.0)), std::vector<int64_t>{t});
}

TEST(RadiationStep, AShipListedTwiceIsVisitedTwiceSharingItsAccumulator) {
    World w;
    const int64_t s = w.ship();
    w.members.push_back({s, true});
    EXPECT_EQ(ships_of(w.run(1.0 / 16.0)), (std::vector<int64_t>{s, s}));
    // 1/32 + 1/32: the second visit fires.
    EXPECT_EQ(ships_of(w.run(1.0 / 32.0)), std::vector<int64_t>{s});
}

TEST(RadiationStep, TheRadiationColumnIsTheProfilesAtTheShipsDistance) {
    World w;
    w.m.set_profile_rows(w.profile,
                         {{0.0, 0.0, 1.0}, {100.0, 0.0, 0.2},
                          {200.0, 0.0, 0.0}},
                         0.0);
    // System position = local + anchor (0, 1000, 0): local (50, -1000, 0)
    // is 50 GU from the star.
    const int64_t s = w.ship(50.0);
    w.store.set_position(static_cast<uint32_t>(w.m.get_i(s, Field::xform_index)),
                         static_cast<uint32_t>(w.m.get_i(s, Field::xform_gen)),
                         50.0, -1000.0, 0.0);
    RadiationSession a = w.run(1.0 / 16.0);
    ASSERT_EQ(a.entries.size(), 1u);
    EXPECT_EQ(a.entries[0].r, 1.0 + (0.2 - 1.0) * 0.5);
}

TEST(RadiationStep, EvaluateRadiationIsTheSensorsBodyOnItsOwnColumn) {
    const ProfileRow rows[3] = {{0.0, 1.0, 0.3}, {100.0, 0.2, 0.9},
                                {200.0, 0.0, 0.1}};
    EXPECT_EQ(evaluate_radiation(rows, 3, -5.0), 0.3);
    EXPECT_EQ(evaluate_radiation(rows, 3, 100.0), 0.9);  // exact breakpoint
    EXPECT_EQ(evaluate_radiation(rows, 3, 50.0), 0.3 + (0.9 - 0.3) * 0.5);
    EXPECT_EQ(evaluate_radiation(rows, 3, 1e9), 0.1);
    EXPECT_EQ(evaluate_radiation(rows, 3, std::nan("")), 0.1);
    EXPECT_EQ(evaluate_radiation(nullptr, 0, 5.0), 0.0);
    EXPECT_EQ(evaluate_sensors(rows, 3, 50.0), 1.0 + (0.2 - 1.0) * 0.5);
}

TEST(RadiationStep, OutagesTickAndEndByTimeInStartOrder) {
    World w(0.0);
    const int64_t s = w.ship();
    const int64_t a = w.sub(), b = w.sub();
    ASSERT_TRUE(outage_start(w.m, a, s, 0.03));
    ASSERT_TRUE(outage_start(w.m, b, s, 1.0));
    EXPECT_EQ(w.m.get_i(a, Field::_radiation_out), 1);
    EXPECT_TRUE(outage_listed(w.m, a));
    w.run(0.02);
    auto o = outages(w.m);
    ASSERT_EQ(o.size(), 2u);
    EXPECT_EQ(o[0].first, a);
    EXPECT_EQ(o[0].second, 0.03 - 0.02);
    w.run(0.02);
    o = outages(w.m);
    ASSERT_EQ(o.size(), 1u);
    EXPECT_EQ(o[0].first, b);
    EXPECT_EQ(w.m.get_i(a, Field::_radiation_out), 0);
    EXPECT_FALSE(outage_listed(w.m, a));
    // Exactly at 0 seconds it ends (`<= 0.0`).
    const int64_t c = w.sub();
    outage_start(w.m, c, s, 0.25);
    w.run(0.25);
    EXPECT_FALSE(outage_listed(w.m, c));
}

TEST(RadiationStep, AnOutageEndsWhenItsShipIsGoneOrOutOfAction) {
    World w(0.0);
    const int64_t s = w.ship(), t = w.ship();
    const int64_t a = w.sub(), b = w.sub(), c = w.sub();
    outage_start(w.m, a, s, 10.0);
    outage_start(w.m, b, t, 10.0);
    outage_start(w.m, c, -1, 10.0);  // a ship with no row
    w.m.set_i(t, Field::_dying, 1);
    w.run();
    EXPECT_EQ(outages(w.m).size(), 1u);
    EXPECT_EQ(w.m.get_i(b, Field::_radiation_out), 0);
    EXPECT_EQ(w.m.get_i(c, Field::_radiation_out), 0);
    w.members.erase(w.members.begin());  // s leaves the set
    w.run();
    EXPECT_TRUE(outages(w.m).empty());
    EXPECT_EQ(w.m.get_i(a, Field::_radiation_out), 0);
}

TEST(RadiationStep, ResetEndsEveryOutageAndForgetWritesNothing) {
    World w;
    const int64_t s = w.ship();
    const int64_t a = w.sub();
    outage_start(w.m, a, s, 10.0);
    w.run(0.05);
    reset(w.m);
    EXPECT_TRUE(outages(w.m).empty());
    EXPECT_TRUE(accumulators(w.m).empty());
    EXPECT_EQ(w.m.get_i(a, Field::_radiation_out), 0);
    outage_start(w.m, a, s, 10.0);
    w.run(0.05);
    forget(w.m);
    EXPECT_TRUE(outages(w.m).empty());
    EXPECT_TRUE(accumulators(w.m).empty());
    EXPECT_EQ(w.m.get_i(a, Field::_radiation_out), 1);  // left as it was
    EXPECT_EQ(w.m.get_i(s, Field::rad_accum_set), 0);
}

TEST(RadiationStep, AnOutageOnAFreedRowEndsQuietly) {
    World w(0.0);
    const int64_t s = w.ship();
    const int64_t a = w.sub();
    EXPECT_FALSE(outage_start(w.m, -1, s, 1.0));
    outage_start(w.m, a, s, 1.0);
    w.m.unregister_row(a);
    w.m.unregister_row(s);
    w.members.clear();
    w.run();
    EXPECT_TRUE(outages(w.m).empty());
}

TEST(RadiationStep, RefusalsAreCountedAndNotServed) {
    World w;
    const int64_t ok = w.ship();
    const int64_t odd_ship = w.ship();
    w.m.set_i(odd_ship, Field::warp_lookup_stock, 0);
    const int64_t odd_warp = w.ship();
    w.m.set_i(w.warp_of(odd_warp), Field::is_warping_stock, 0);
    const int64_t bad_ref = w.ship(0.0, false);
    w.m.set_ref(bad_ref, Field::_warp_engine_subsystem, kRefUnrepresentable);
    w.members.push_back({-1, true});  // a ship with no row
    RadiationSession s = w.run(1.0 / 16.0);
    EXPECT_EQ(ships_of(s), std::vector<int64_t>{ok});
    EXPECT_EQ(count(s, RadiationRefusal::NOT_STOCK), 2u);
    EXPECT_EQ(s.not_stock,
              (std::vector<int64_t>{odd_ship, w.warp_of(odd_warp)}));
    EXPECT_EQ(count(s, RadiationRefusal::WARP_REF), 1u);
    EXPECT_EQ(count(s, RadiationRefusal::ROWLESS_SHIP), 1u);
    // Refused at easy difficulty? Never asked: m <= 0 comes first.
    RadiationSession e = w.run(1.0, 0.0);
    EXPECT_EQ(count(e, RadiationRefusal::NOT_STOCK), 0u);
}

TEST(RadiationStep, AnUnresolvableFrameIsRefused) {
    World w;
    w.ship();
    w.m.set_frame(w.set, kRefUnrepresentable, {0, 0, 0}, {0, 0, 0});
    RadiationSession s = w.run(1.0 / 16.0);
    EXPECT_TRUE(s.entries.empty());
    EXPECT_EQ(count(s, RadiationRefusal::FRAME), 1u);
}

TEST(RadiationStep, TheMirrorClearDropsTheState) {
    World w;
    const int64_t s = w.ship();
    outage_start(w.m, w.sub(), s, 1.0);
    w.run(0.05);
    w.m.clear();
    EXPECT_TRUE(w.m.radiation_state().outages.empty());
    EXPECT_TRUE(w.m.radiation_state().accum_ships.empty());
}
