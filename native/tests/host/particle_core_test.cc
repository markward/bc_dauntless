// native/tests/host/particle_core_test.cc
//
// The particle controllers' lifecycle and registry rules, Python-free
// (native App layer Stage 9+10 Task D3; spec docs/superpowers/specs/
// 2026-11-19-native-app-stage9-10-design.md §7.2 D3). The behavioural
// authority was the deleted Python of engine/appc/particles.py
// (`_effective_stop_age`, `has_live_particles`, `register` / `deregister` /
// `advance`), recorded in tests/fixtures/presentation_feed_vectors.json.gz
// (R10); each test pins one of its rules on the core directly.
#include <gtest/gtest.h>

#include "particle_core.h"

#include <cmath>
#include <limits>
#include <vector>

namespace {

using namespace dauntless::host::particles;

ParticleState smoke(double life, double variance, double effect_life) {
    ParticleState s;
    s.emit_life = life;
    s.emit_life_variance = variance;
    s.effect_life_time = effect_life;
    return s;
}

TEST(ParticleCore, EffectiveStopAgeIsTheEffectLifeTimeWhileEmitting) {
    const ParticleState s = smoke(1.0, 0.0, 2.5);
    EXPECT_EQ(effective_stop_age(s), 2.5);
}

TEST(ParticleCore, EffectiveStopAgeTakesAnEarlierExplicitStop) {
    ParticleState s = smoke(1.0, 0.0, 2.5);
    s.has_stop_age = true;
    s.stop_age = 0.75;
    EXPECT_EQ(effective_stop_age(s), 0.75);
    s.stop_age = 9.0;   // a stop past the effect's life: the life wins
    EXPECT_EQ(effective_stop_age(s), 2.5);
}

TEST(ParticleCore, EffectiveStopAgeIsCappedByASparkDuration) {
    ParticleState s = smoke(1.0, 0.0, 2.5);
    s.has_duration = true;
    s.duration = 1.25;
    EXPECT_EQ(effective_stop_age(s), 1.25);
}

TEST(ParticleCore, EffectiveStopAgeIsPythonsMinForANan) {
    // min(inf, nan) is inf in Python (nan < inf is False): the first wins.
    ParticleState s = smoke(1.0, 0.0, std::numeric_limits<double>::quiet_NaN());
    EXPECT_TRUE(std::isinf(effective_stop_age(s)));
}

TEST(ParticleCore, HasLiveParticlesUntilTheLastParticleOfTheStop) {
    ParticleState s = smoke(1.0, 0.5, 100.0);
    s.effect_age = 5.0;
    stop_emitting(s);                 // stop_age 5.0, max life 1.5
    s.effect_age = 6.4;
    EXPECT_TRUE(has_live_particles(s));
    s.effect_age = 6.5;               // 5.0 + 1.5 > 6.5 is False
    EXPECT_FALSE(has_live_particles(s));
}

TEST(ParticleCore, ANegativeLifeVarianceAddsNothing) {
    ParticleState s = smoke(1.0, -3.0, 2.0);
    s.effect_age = 2.9;
    EXPECT_TRUE(has_live_particles(s));
    s.effect_age = 3.0;
    EXPECT_FALSE(has_live_particles(s));
}

TEST(ParticleCore, StopEmittingRecordsTheCurrentAgeAndIsSticky) {
    ParticleState s = smoke(1.0, 0.0, 10.0);
    EXPECT_TRUE(is_emitting(s));
    s.effect_age = 3.0;
    stop_emitting(s);
    EXPECT_FALSE(is_emitting(s));
    EXPECT_EQ(s.stop_age, 3.0);
}

TEST(ParticleCore, AdvanceKeepsThroughTheLifeAndTheLastParticles) {
    ParticleState s = smoke(1.0, 0.0, 2.0);
    EXPECT_TRUE(age_and_keep(s, 1.0));     // 1.0 <= 2.0
    EXPECT_TRUE(age_and_keep(s, 1.0));     // 2.0 <= 2.0 (inclusive)
    EXPECT_TRUE(age_and_keep(s, 0.5));     // 2.5: particles live to 3.0
    EXPECT_FALSE(age_and_keep(s, 0.5));    // 3.0: none left
    EXPECT_EQ(s.effect_age, 3.0);
}

TEST(ParticleCore, ColourKeysAreBrightenedAndSizeKeysScaled) {
    ParticleState s;
    s.color_keys = {{0.0, 1.0, 0.5, 0.25}, {1.0, 0.1, 0.2, 0.3}};
    s.size_keys = {{0.0, 2.0}};
    s.brightness = 2.0;
    s.size_scale = 0.5;
    const std::vector<Key4> c = scaled_color_keys(s);
    ASSERT_EQ(c.size(), 2u);
    EXPECT_EQ(c[0].t, 0.0);
    EXPECT_EQ(c[0].r, 2.0);
    EXPECT_EQ(c[0].g, 1.0);
    EXPECT_EQ(c[0].b, 0.5);
    EXPECT_EQ(c[1].r, 0.1 * 2.0);
    const std::vector<Key2> z = scaled_size_keys(s);
    ASSERT_EQ(z.size(), 1u);
    EXPECT_EQ(z[0].t, 0.0);
    EXPECT_EQ(z[0].v, 1.0);
    // The stored keys are untouched.
    EXPECT_EQ(s.color_keys[0].r, 1.0);
}

TEST(ParticleCore, RegistryAddsOnceByIdentityInOrder) {
    Registry<int> r;
    EXPECT_TRUE(r.add(1));
    EXPECT_TRUE(r.add(2));
    EXPECT_FALSE(r.add(1));
    EXPECT_EQ(r.live, (std::vector<int>{1, 2}));
}

TEST(ParticleCore, RegistryRemovesTheFirstMatchOnly) {
    Registry<int> r;
    r.add(1);
    r.add(2);
    r.add(3);
    int out = 0;
    EXPECT_TRUE(r.remove(2, &out));
    EXPECT_EQ(out, 2);
    EXPECT_FALSE(r.remove(7, &out));
    EXPECT_EQ(r.live, (std::vector<int>{1, 3}));
}

TEST(ParticleCore, RegistryPruneKeepsTheSurvivorsInOrderAndHandsBackTheRest) {
    Registry<int> r;
    for (int i = 0; i < 6; ++i) r.add(i);
    const std::vector<int> dropped = r.prune([](int v) { return v % 2 == 0; });
    EXPECT_EQ(r.live, (std::vector<int>{0, 2, 4}));
    EXPECT_EQ(dropped, (std::vector<int>{1, 3, 5}));
}

TEST(ParticleCore, RegistryTakeAllEmptiesIt) {
    Registry<int> r;
    r.add(4);
    r.add(5);
    EXPECT_EQ(r.take_all(), (std::vector<int>{4, 5}));
    EXPECT_TRUE(r.live.empty());
}

}  // namespace
