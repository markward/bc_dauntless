// native/tests/host/vfx_tables_test.cc
//
// The native VFX tables' ageing and pruning (native App layer Stage 9+10
// Task D2; spec 2026-11-19-native-app-stage9-10-design.md §7.2 D2). The
// behavioural authority was the deleted Python of engine/appc/{hit_vfx,
// shockwaves,warp_in_flash,explosion_lights,camera_shake}.py, recorded in
// tests/fixtures/presentation_feed_vectors.json.gz (R10); each test pins
// one of its rules on the core directly: the strict `<` lifetimes, the
// 1e-9 slack, the birth catch-up on a long frame, the clamps.
#include <gtest/gtest.h>

#include "vfx_tables.h"

#include <cmath>
#include <cstdint>
#include <vector>

namespace {

using namespace dauntless::host::vfx;

HitVfx hit(std::int64_t sparks) {
    HitVfx e;
    e.spark_count = sparks;
    return e;
}

TEST(VfxTables, HitFlashOnlyPrunesAtItsLifetimeStrictly) {
    HitVfxTable t;
    t.entries.push_back(hit(0));
    t.update_ages(0.5);
    ASSERT_EQ(t.entries.size(), 1u);
    EXPECT_EQ(t.entries[0].age, 0.5);
    // 0.5 + 0.2 == 0.7 exactly: not below the lifetime, dropped.
    t.update_ages(0.2);
    EXPECT_TRUE(t.entries.empty());
}

TEST(VfxTables, HitSparkBearingLivesToTheSparkLifetime) {
    HitVfxTable t;
    t.entries.push_back(hit(0));
    t.entries.push_back(hit(8));
    t.update_ages(2.0);
    ASSERT_EQ(t.entries.size(), 1u);
    EXPECT_EQ(t.entries[0].spark_count, 8);
    t.update_ages(1.1);   // 3.1 < 3.2
    ASSERT_EQ(t.entries.size(), 1u);
    t.update_ages(0.1);   // 3.2: dropped
    EXPECT_TRUE(t.entries.empty());
}

TEST(VfxTables, HitAPrunedEntryKeepsItsOrderAmongSurvivors) {
    HitVfxTable t;
    for (int k = 0; k < 4; ++k) {
        HitVfx e = hit(k % 2 ? 6 : 0);
        e.weapon_kind = k;
        t.entries.push_back(e);
    }
    t.update_ages(1.0);
    ASSERT_EQ(t.entries.size(), 2u);
    EXPECT_EQ(t.entries[0].weapon_kind, 1);
    EXPECT_EQ(t.entries[1].weapon_kind, 3);
}

TEST(VfxTables, ShockwaveDroppedWhenItsAgeReachesItsLifetime) {
    ShockwaveTable t;
    Shockwave s;
    s.lifetime = 0.7;
    t.entries.push_back(s);
    t.advance(0.69);
    ASSERT_EQ(t.entries.size(), 1u);
    EXPECT_EQ(t.entries[0].age, 0.69);
    t.advance(0.01);      // 0.69 + 0.01 == 0.7 in doubles: dropped
    EXPECT_EQ(0.69 + 0.01 < 0.7, t.entries.size() == 1u);
}

TEST(VfxTables, WarpInFlashKeepsTheOneInABillionSlack) {
    WarpInTable t;
    WarpInFlash f;
    f.lifetime = 1.5;
    t.entries.push_back(f);
    t.spawned = 1;
    // 89 ticks of 1/60: alive; the 90th sums to 1.4999999999999996, which
    // the slack retires.
    for (int k = 0; k < 89; ++k) t.advance(1.0 / 60.0);
    ASSERT_EQ(t.entries.size(), 1u);
    t.advance(1.0 / 60.0);
    EXPECT_TRUE(t.entries.empty());
    EXPECT_EQ(t.spawned, 1);   // the counter is not the table
}

TEST(VfxTables, WarpInFlashDoesNotAgeAtZeroOrNegativeDt) {
    WarpInTable t;
    WarpInFlash f;
    f.lifetime = 1.0;
    t.entries.push_back(f);
    t.advance(0.0);
    t.advance(-1.0);
    ASSERT_EQ(t.entries.size(), 1u);
    EXPECT_EQ(t.entries[0].age, 0.0);
    t.reset();
    EXPECT_TRUE(t.entries.empty());
    EXPECT_EQ(t.spawned, 0);
}

struct Births {
    std::vector<std::int64_t> asked;
    double x = 0.0;
    bool ok = true;
    bool operator()(std::int64_t ship, Birth* b) {
        asked.push_back(ship);
        if (!ok) return false;
        b->position = {x, 0.0, 0.0};
        b->set = 7;
        x += 1.0;
        return true;
    }
};

TEST(VfxTables, ExplosionFirstBlastIsBornOnTheFirstAdvance) {
    ExplosionTable t;
    t.sequences.push_back(BlastSequence{11, 10.0, 4, 1.25, 3.0, 0.0});
    Births births;
    t.advance(1.0 / 60.0, births);
    ASSERT_EQ(t.blasts.size(), 1u);
    EXPECT_EQ(t.blasts[0].set, 7);
    // Born, then aged in the same advance.
    EXPECT_EQ(t.blasts[0].age, 1.0 / 60.0);
    ASSERT_EQ(t.sequences.size(), 1u);
    EXPECT_EQ(t.sequences[0].remaining, 3);
    EXPECT_EQ(t.sequences[0].next_at, -1.0 / 60.0 + 1.25);
}

TEST(VfxTables, ExplosionALongFrameBearsEveryBirthItCrosses) {
    ExplosionTable t;
    t.sequences.push_back(BlastSequence{11, 10.0, 4, 0.5, 100.0, 0.0});
    Births births;
    t.advance(1.2, births);   // births at 0, 0.5 and 1.0
    EXPECT_EQ(t.blasts.size(), 3u);
    ASSERT_EQ(t.sequences.size(), 1u);
    EXPECT_EQ(t.sequences[0].remaining, 1);
    t.advance(10.0, births);
    EXPECT_EQ(t.blasts.size(), 4u);
    EXPECT_TRUE(t.sequences.empty());   // spent: dropped
    EXPECT_EQ(births.asked, (std::vector<std::int64_t>{11, 11, 11, 11}));
}

TEST(VfxTables, ExplosionZeroSpacingBearsTheWholeSequenceAtOnce) {
    ExplosionTable t;
    t.sequences.push_back(BlastSequence{3, 1.0, 5, 0.0, 1.0, 0.0});
    Births births;
    t.advance(0.1, births);
    EXPECT_EQ(t.blasts.size(), 5u);
    EXPECT_TRUE(t.sequences.empty());
}

TEST(VfxTables, ExplosionAnUnreadableShipSpendsItsBlastsLightingNothing) {
    ExplosionTable t;
    t.sequences.push_back(BlastSequence{-2, 1.0, 2, 1.0, 1.0, 0.0});
    Births births;
    births.ok = false;
    t.advance(1.0 / 60.0, births);
    t.advance(1.0, births);
    EXPECT_TRUE(t.blasts.empty());
    EXPECT_TRUE(t.sequences.empty());
}

TEST(VfxTables, ExplosionBlastExpiresStrictlyAtItsLife) {
    ExplosionTable t;
    t.blasts.push_back(Blast{{0, 0, 0}, -1, 1.0, 0.0, 0.5});
    Births births;
    t.advance(0.25, births);
    ASSERT_EQ(t.blasts.size(), 1u);
    t.advance(0.25, births);   // 0.5: not below the life
    EXPECT_TRUE(t.blasts.empty());
    t.blasts.push_back(Blast{{0, 0, 0}, -1, 1.0, 0.0, 0.5});
    t.advance(0.0, births);    // dt <= 0: nothing at all
    ASSERT_EQ(t.blasts.size(), 1u);
    EXPECT_EQ(t.blasts[0].age, 0.0);
}

TEST(VfxTables, ExplosionEnvelopeBloomsFastAndFades) {
    EXPECT_EQ(envelope(0.0, 0.12, 2.0), 0.0);
    EXPECT_EQ(envelope(1.0, 0.12, 2.0), 0.0);
    EXPECT_EQ(envelope(0.06, 0.12, 2.0), 0.06 / 0.12);
    const double decay = (0.5 - 0.12) / (1.0 - 0.12);
    EXPECT_EQ(envelope(0.5, 0.12, 2.0), std::pow(1.0 - decay, 2.0));
}

TEST(VfxTables, ExplosionLightsDropTheFaintAndFloorTheRadius) {
    ExplosionTable t;
    t.blasts.push_back(Blast{{1, 2, 3}, 4, 1.0, 0.3, 1.0});     // radius floor
    t.blasts.push_back(Blast{{0, 0, 0}, 4, 10.0, 0.0, 1.0});    // t = 0: dark
    t.blasts.push_back(Blast{{0, 0, 0}, 5, 10.0, 0.3, 1.0});
    const std::vector<BlastLight> got = blast_lights(t);
    ASSERT_EQ(got.size(), 2u);
    EXPECT_EQ(got[0].position, (V3{1, 2, 3}));
    EXPECT_EQ(got[0].set, 4);
    EXPECT_EQ(got[0].radius, 60.0);
    EXPECT_EQ(got[1].radius, 10.0 * 34.0);
    EXPECT_EQ(got[1].intensity, 3.0 * envelope(0.3, 0.12, 2.0));
    EXPECT_EQ(got[1].color, (V3{1.0, 0.62, 0.28}));
}

TEST(VfxTables, CameraShakeKicksClampAndDecay) {
    CameraShake s;
    s.apply_kick(10.0);
    EXPECT_EQ(s.energy, 10.0 / 50.0);
    s.apply_kick(10000.0);              // one kick at most 0.5
    EXPECT_EQ(s.energy, 10.0 / 50.0 + 0.5);
    s.apply_kick(10000.0);              // the pool at most 1.0
    EXPECT_EQ(s.energy, 1.0);
    s.apply_kick(0.0);
    s.apply_kick(-5.0);
    EXPECT_EQ(s.energy, 1.0);
    s.update(0.1);
    EXPECT_EQ(s.energy, 1.0 * std::exp(-0.1 / 0.15));
    EXPECT_EQ(s.phase, 0.1);
    s.update(0.0);
    EXPECT_EQ(s.phase, 0.1);
    s.set_enabled(false);
    EXPECT_EQ(s.energy, 0.0);
    EXPECT_EQ(s.phase, 0.0);
    s.apply_kick(100.0);
    EXPECT_EQ(s.energy, 0.0);
}

TEST(VfxTables, CameraShakePerturbIsIdentityWithoutEnergyOrAView) {
    CameraShake s;
    V3 e, t;
    EXPECT_FALSE(perturb(s, {0, 0, 100}, {0, 0, 0}, {0, 1, 0}, &e, &t));
    s.apply_kick(100.0);
    s.update(0.05);
    // eye == target: no forward axis.
    EXPECT_FALSE(perturb(s, {1, 1, 1}, {1, 1, 1}, {0, 1, 0}, &e, &t));
    // forward parallel to up: no right axis.
    EXPECT_FALSE(perturb(s, {0, 0, 0}, {0, 5, 0}, {0, 1, 0}, &e, &t));
    EXPECT_TRUE(perturb(s, {0, 0, 100}, {0, 0, 0}, {0, 1, 0}, &e, &t));
    EXPECT_NE(t, (V3{0, 0, 0}));
}

}  // namespace
