// The native nebula tracker (nebula_track.h) on hand-built mirror rows: its
// entries and their order, first sightings and the re-arm quirk, the 16 Hz
// environment events, multiplicity, exits, the no-nebula restore, the
// tracker's queries and THE REFUSALS. The Python side, against the frozen
// oracle, is tests/unit/test_stage4d_nebula_tracker.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cstdint>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/nebula_track.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::nebula;
using dauntless::TransformStore;

namespace {

constexpr double kDt = 1.0 / 60.0;

struct World {
    TransformStore store;
    Mirror m{store};
    std::vector<NebulaMember> members;

    int64_t ship(double x, double y, double z) {
        auto [xi, xg] = store.alloc();
        store.set_position(xi, xg, x, y, z);
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_ship_class, 1);
        members.push_back({h, true});
        return h;
    }

    void move(int64_t h, double x, double y, double z) {
        store.set_position(static_cast<uint32_t>(m.get_i(h, Field::xform_index)),
                           static_cast<uint32_t>(m.get_i(h, Field::xform_gen)),
                           x, y, z);
    }

    // A stock MetaNebula: one sphere at the origin of radius `r`.
    int64_t nebula(double r, double hull, double shield, bool stock = true) {
        auto [xi, xg] = store.alloc();
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_meta_nebula, 1);
        m.set_i(h, Field::nebula_stock, stock ? 1 : 0);
        m.set_spheres(h, {{0.0, 0.0, 0.0, r}});
        m.set_floats(h, Field::_damage, {hull, shield});
        members.push_back({h, false});
        return h;
    }

    NebulaSession run(double dt = kDt) { return step(m, members, dt); }
};

std::vector<NebulaEffect> kinds(const NebulaSession& s) {
    std::vector<NebulaEffect> out;
    for (const NebulaEntry& e : s.entries) out.push_back(e.kind);
    return out;
}

}  // namespace

TEST(NebulaTrack, EnterOnceThenExitWhenTheShipLeaves) {
    World w;
    const int64_t n = w.nebula(100.0, 0.0, 0.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    NebulaSession a = w.run();
    ASSERT_EQ(a.entries.size(), 1u);
    EXPECT_EQ(a.entries[0].kind, NebulaEffect::ENTER);
    EXPECT_EQ(a.entries[0].nebula, n);
    EXPECT_EQ(a.entries[0].ship, s);
    EXPECT_TRUE(a.entries[0].first);  // present at the first sighting
    EXPECT_TRUE(inside_any(w.m, s));
    EXPECT_TRUE(w.run().entries.empty());  // still inside: nothing
    w.move(s, 0.0, 500.0, 0.0);
    NebulaSession c = w.run();
    EXPECT_EQ(kinds(c), std::vector<NebulaEffect>{NebulaEffect::EXIT});
    EXPECT_FALSE(inside_any(w.m, s));
}

TEST(NebulaTrack, ASphereEdgeIsInside) {
    World w;
    w.nebula(100.0, 0.0, 0.0);
    w.ship(100.0, 0.0, 0.0);  // dx*dx == r*r
    EXPECT_EQ(kinds(w.run()), std::vector<NebulaEffect>{NebulaEffect::ENTER});
}

TEST(NebulaTrack, AShipEnteringLaterIsNotAFirstSightingAndCarriesTheDamage) {
    World w;
    w.nebula(100.0, 150.0, 20.0);
    const int64_t s = w.ship(0.0, 500.0, 0.0);
    EXPECT_TRUE(w.run().entries.empty());
    w.move(s, 0.0, 0.0, 0.0);
    NebulaSession b = w.run();
    ASSERT_EQ(b.entries.size(), 1u);
    EXPECT_FALSE(b.entries[0].first);
    EXPECT_EQ(b.entries[0].hull, 150.0);
    EXPECT_EQ(b.entries[0].shield, 20.0);
}

TEST(NebulaTrack, AnArmedNebulaRaisesTheEnvironmentEventSixteenTimesASecond) {
    World w;
    w.nebula(100.0, 0.0, 1600.0);
    w.ship(0.0, 0.0, 0.0);
    int env = 0;
    for (int i = 0; i < 60; ++i)
        for (const NebulaEntry& e : w.run().entries)
            env += e.kind == NebulaEffect::ENV;
    EXPECT_EQ(env, 16);
    // ships_in_armed_nebula: inside an armed one.
    EXPECT_EQ(ships_in_armed(w.m).size(), 1u);
}

TEST(NebulaTrack, AnUnarmedNebulaRaisesNoEnvironmentEvent) {
    World w;
    w.nebula(100.0, 0.0, 0.0);
    w.ship(0.0, 0.0, 0.0);
    for (int i = 0; i < 60; ++i)
        for (const NebulaEntry& e : w.run().entries)
            EXPECT_NE(e.kind, NebulaEffect::ENV);
    EXPECT_TRUE(ships_in_armed(w.m).empty());
}

TEST(NebulaTrack, AShipListedTwiceEntersTwiceAndExitsOnce) {
    World w;
    w.nebula(100.0, 0.0, 1600.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    w.members.push_back({s, true});  // a second identifier
    NebulaSession a = w.run(1.0 / 16.0);
    EXPECT_EQ(kinds(a), (std::vector<NebulaEffect>{
                            NebulaEffect::ENTER, NebulaEffect::ENV,
                            NebulaEffect::ENTER, NebulaEffect::ENV}));
    w.move(s, 0.0, 500.0, 0.0);
    EXPECT_EQ(kinds(w.run()), std::vector<NebulaEffect>{NebulaEffect::EXIT});
}

TEST(NebulaTrack, ExitsGoInTheOrderTheShipsFirstAppear) {
    World w;
    w.nebula(100.0, 0.0, 0.0);
    const int64_t a = w.ship(0.0, 0.0, 0.0);
    const int64_t b = w.ship(0.0, 0.0, 0.0);
    const int64_t c = w.ship(0.0, 0.0, 0.0);
    w.run();
    // Reorder the members: c, a, b.
    w.members = {w.members[0], {c, true}, {a, true}, {b, true}};
    for (int64_t h : {a, b, c}) w.move(h, 0.0, 500.0, 0.0);
    NebulaSession s = w.run();
    ASSERT_EQ(s.entries.size(), 3u);
    EXPECT_EQ(s.entries[0].ship, c);
    EXPECT_EQ(s.entries[1].ship, a);
    EXPECT_EQ(s.entries[2].ship, b);
}

TEST(NebulaTrack, AShipThatLeftTheSetExitsSilently) {
    World w;
    w.nebula(100.0, 0.0, 0.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    w.run();
    w.members.pop_back();
    EXPECT_TRUE(w.run().entries.empty());
    EXPECT_FALSE(inside_any(w.m, s));
}

TEST(NebulaTrack, ASetWithNoNebulaRestoresScaledShipsAndReArmsTheFirstSighting) {
    World w;
    const int64_t n = w.nebula(100.0, 0.0, 0.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    w.run();
    w.m.set_i(s, Field::nebula_sensor_saved, 1);  // Python scaled it
    const std::vector<NebulaMember> with_nebula = w.members;
    w.members = {{s, true}, {s, true}};
    NebulaSession r = w.run();
    ASSERT_EQ(r.entries.size(), 1u);  // once, however often listed
    EXPECT_EQ(r.entries[0].kind, NebulaEffect::RESTORE);
    EXPECT_EQ(r.entries[0].ship, s);
    EXPECT_FALSE(inside_any(w.m, s));
    w.members = with_nebula;
    NebulaSession back = w.run();
    ASSERT_EQ(back.entries.size(), 1u);
    EXPECT_EQ(back.entries[0].nebula, n);
    EXPECT_TRUE(back.entries[0].first);  // the re-arm quirk
}

TEST(NebulaTrack, TheAccumulatorSurvivesASetWithNoNebula) {
    World w;
    w.nebula(100.0, 0.0, 1600.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    const std::vector<NebulaMember> with_nebula = w.members;
    w.run(0.05);  // accum 0.05: no event yet
    w.members = {{s, true}};
    w.run(0.05);
    w.members = with_nebula;
    NebulaSession b = w.run(0.02);  // 0.07 >= 1/16
    EXPECT_EQ(kinds(b), (std::vector<NebulaEffect>{NebulaEffect::ENTER,
                                                   NebulaEffect::ENV}));
}

TEST(NebulaTrack, RefusalsAreCountedAndNothingIsEmittedForThem) {
    World w;
    w.nebula(100.0, 0.0, 0.0, /*stock=*/false);
    w.ship(0.0, 0.0, 0.0);
    w.members.push_back({-1, true});  // a ship with no row
    NebulaSession s = w.run();
    EXPECT_TRUE(s.entries.empty());
    EXPECT_EQ(s.refusals[static_cast<size_t>(NebulaRefusal::NOT_STOCK)], 1u);
    EXPECT_EQ(s.refusals[static_cast<size_t>(NebulaRefusal::ROWLESS_SHIP)],
              1u);
}

TEST(NebulaTrack, ANebulaWithoutItsDamageIsRefused) {
    World w;
    const int64_t n = w.nebula(100.0, 0.0, 0.0);
    w.m.set_floats(n, Field::_damage, {});
    w.ship(0.0, 0.0, 0.0);
    NebulaSession s = w.run();
    EXPECT_TRUE(s.entries.empty());
    EXPECT_EQ(s.refusals[static_cast<size_t>(NebulaRefusal::DAMAGE)], 1u);
}

TEST(NebulaTrack, AFreedShipLeavesEveryInsideListAndResetClearsTheSavedFlags) {
    World w;
    w.nebula(100.0, 0.0, 1600.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    const int64_t t = w.ship(0.0, 0.0, 0.0);
    w.run();
    w.m.set_i(t, Field::nebula_sensor_saved, 1);
    w.m.unregister_row(s);
    w.members.erase(w.members.begin() + 1);
    EXPECT_EQ(ships_in_armed(w.m), std::vector<int64_t>{t});
    reset(w.m);
    EXPECT_EQ(w.m.get_i(t, Field::nebula_sensor_saved), 0);
    EXPECT_FALSE(inside_any(w.m, t));
    NebulaSession again = w.run();
    ASSERT_FALSE(again.entries.empty());
    EXPECT_TRUE(again.entries[0].first);  // a fresh tracker
}

TEST(NebulaTrack, AFreedNebulasSlotReusedByANewOneIsAFreshFirstSighting) {
    World w;
    const int64_t n = w.nebula(100.0, 0.0, 1600.0);
    const int64_t s = w.ship(0.0, 0.0, 0.0);
    w.run();
    ASSERT_EQ(w.m.nebula_tracker().tracks.size(), 1u);
    w.m.unregister_row(n);
    w.members.erase(w.members.begin());
    // The freed nebula's track is gone with its row: the ship is no longer
    // inside it, nor inside an armed one.
    EXPECT_TRUE(w.m.nebula_tracker().tracks.empty());
    EXPECT_FALSE(inside_any(w.m, s));
    EXPECT_TRUE(ships_in_armed(w.m).empty());
    // A new nebula takes the freed slot (same index, next generation).
    const int64_t n2 = w.nebula(100.0, 0.0, 0.0);
    ASSERT_NE(n2, n);
    ASSERT_EQ(n2 & 0xFFFFFFFFLL, n & 0xFFFFFFFFLL);
    NebulaSession b = w.run();
    ASSERT_EQ(b.entries.size(), 1u);
    EXPECT_EQ(b.entries[0].kind, NebulaEffect::ENTER);
    EXPECT_EQ(b.entries[0].nebula, n2);
    EXPECT_TRUE(b.entries[0].first);  // a fresh first sighting
    EXPECT_EQ(w.m.nebula_tracker().tracks.size(), 1u);
}

TEST(NebulaTrack, TheMirrorClearDropsTheTracker) {
    World w;
    w.nebula(100.0, 0.0, 0.0);
    w.ship(0.0, 0.0, 0.0);
    w.run();
    EXPECT_FALSE(w.m.nebula_tracker().tracks.empty());
    w.m.clear();
    EXPECT_TRUE(w.m.nebula_tracker().tracks.empty());
}
