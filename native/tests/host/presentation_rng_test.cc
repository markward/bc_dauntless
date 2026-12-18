// native/tests/host/presentation_rng_test.cc
//
// The presentation generator P's Python-free core (native App layer Stage
// 9+10 Task D1; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-
// design.md §7.2 D1, decision 3): xoshiro256** seeded by splitmix64, the
// bounded draw, Python's randrange rules, the gauss cache, reset and the
// test-only script mapping (tests/helpers/hit_present_corpus.ScriptedP's).
#include <gtest/gtest.h>

#include "presentation_rng_core.h"

#include <cstdint>
#include <set>
#include <vector>

namespace {

using dauntless::host::presrng::Generator;
using dauntless::host::presrng::Range;

TEST(PresentationRng, RandIsInRangeAndZeroForNonPositiveWithoutADraw) {
    Generator g;
    const auto before = g.state();
    EXPECT_EQ(g.rand(0), 0);
    EXPECT_EQ(g.rand(-3), 0);
    EXPECT_EQ(g.state(), before);           // no draw for n <= 0
    std::set<std::int64_t> seen;
    for (int i = 0; i < 2000; ++i) {
        const std::int64_t v = g.rand(10);
        ASSERT_GE(v, 0);
        ASSERT_LT(v, 10);
        seen.insert(v);
    }
    EXPECT_EQ(seen.size(), 10u);
    EXPECT_NE(g.state(), before);
}

TEST(PresentationRng, RandomIsInTheUnitIntervalAndUniformUsesPythonsFormula) {
    Generator g;
    for (int i = 0; i < 2000; ++i) {
        const double r = g.random();
        ASSERT_GE(r, 0.0);
        ASSERT_LT(r, 1.0);
    }
    Generator a(5), b(5);
    const double r = a.random();
    EXPECT_EQ(b.uniform(2.0, 3.0), 2.0 + (3.0 - 2.0) * r);
}

TEST(PresentationRng, TheBoundedDrawIsUnbiased) {
    // n = 3 * 2^62: a plain `next() % n` folds the top quarter of the
    // outputs onto [0, 2^62), landing there half the time; the rejection
    // draw lands there one time in three.
    const std::uint64_t n = std::uint64_t{3} << 62;
    Generator g(99);
    int low = 0;
    const int kDraws = 4000;
    for (int i = 0; i < kDraws; ++i) {
        const std::uint64_t v = g.below(n);
        ASSERT_LT(v, n);
        if (v < (std::uint64_t{1} << 62)) ++low;
    }
    const double frac = static_cast<double>(low) / kDraws;
    EXPECT_GT(frac, 0.30);
    EXPECT_LT(frac, 0.37);
}

TEST(PresentationRng, ResetRepeatsTheSequenceAndTakesASeed) {
    Generator g;
    std::vector<double> a{g.random(), g.uniform(2.0, 3.0), g.gauss(0.0, 1.0),
                          static_cast<double>(g.rand(9))};
    g.seed(Generator::kDefaultSeed);
    std::vector<double> b{g.random(), g.uniform(2.0, 3.0), g.gauss(0.0, 1.0),
                          static_cast<double>(g.rand(9))};
    EXPECT_EQ(a, b);
    g.seed(1234);
    std::vector<std::int64_t> c;
    for (int i = 0; i < 5; ++i) c.push_back(g.rand(1 << 30));
    g.seed(1234);
    std::vector<std::int64_t> d;
    for (int i = 0; i < 5; ++i) d.push_back(g.rand(1 << 30));
    EXPECT_EQ(c, d);
    g.seed(Generator::kDefaultSeed);
    std::vector<std::int64_t> e;
    for (int i = 0; i < 5; ++i) e.push_back(g.rand(1 << 30));
    EXPECT_NE(c, e);
}

TEST(PresentationRng, GaussCachesItsSecondValueAndResetClearsTheCache) {
    Generator g;
    g.gauss(0.0, 1.0);
    const auto after_first = g.state();
    g.gauss(0.0, 1.0);                      // the cached value: no draw
    EXPECT_EQ(g.state().s, after_first.s);
    EXPECT_FALSE(g.state().gauss_valid);
    g.gauss(0.0, 1.0);
    EXPECT_TRUE(g.state().gauss_valid);
    g.seed(Generator::kDefaultSeed);
    EXPECT_FALSE(g.state().gauss_valid);
}

TEST(PresentationRng, RandrangeFollowsPythonsArgumentRules) {
    Generator g;
    std::int64_t out = 0;
    // randrange(n)
    EXPECT_EQ(g.randrange(0, false, 0, true, &out), Range::kEmptyNoStop);
    EXPECT_EQ(g.randrange(-2, false, 0, true, &out), Range::kEmptyNoStop);
    EXPECT_EQ(g.randrange(5, false, 2, false, &out), Range::kMissingStop);
    // randrange(a, b)
    EXPECT_EQ(g.randrange(5, true, 5, true, &out), Range::kEmptyUnitStep);
    EXPECT_EQ(g.randrange(5, true, 3, true, &out), Range::kEmptyUnitStep);
    // randrange(a, b, s)
    EXPECT_EQ(g.randrange(0, true, 10, false, &out, 0), Range::kZeroStep);
    EXPECT_EQ(g.randrange(0, true, 10, false, &out, -1), Range::kEmpty);
    EXPECT_EQ(g.randrange(10, true, 0, false, &out, 1 + 1), Range::kEmpty);
    for (int i = 0; i < 500; ++i) {
        ASSERT_EQ(g.randrange(5, true, 50, true, &out), Range::kOk);
        ASSERT_GE(out, 5);
        ASSERT_LT(out, 50);
        ASSERT_EQ(g.randrange(10, true, 0, false, &out, -3), Range::kOk);
        ASSERT_TRUE(out == 10 || out == 7 || out == 4 || out == 1) << out;
        ASSERT_EQ(g.randrange(3, false, 0, true, &out), Range::kOk);
        ASSERT_TRUE(out >= 0 && out < 3);
    }
    // the whole int64 span (width 2^64 - 1) still draws inside it
    ASSERT_EQ(g.randrange(INT64_MIN, true, INT64_MAX, true, &out), Range::kOk);
    ASSERT_LT(out, INT64_MAX);
}

TEST(PresentationRng, TheScriptMapsEachValueAsScriptedPDoes) {
    // hit_present_corpus.ScriptedP: rand / randrange(n) v % n; randrange(a,
    // b, s) a + (v % len) * s; random (v % 1000) / 1000; uniform a + (b - a)
    // * random-mapped; gauss mu + sigma * ((v % 1000) / 500 - 1).
    Generator g;
    g.set_script({7, 2, 1009, -3, 250, 999, 4, 17});
    const auto real = g.state();
    EXPECT_EQ(g.rand(5), 2);                                   // 7 % 5
    EXPECT_EQ(g.random(), 2 / 1000.0);                         // 2
    EXPECT_EQ(g.uniform(2.0, 4.0), 2.0 + (4.0 - 2.0) * (9 / 1000.0));
    std::int64_t out = 0;
    ASSERT_EQ(g.randrange(10, false, 0, true, &out), Range::kOk);
    EXPECT_EQ(out, 7);                                         // -3 % 10
    EXPECT_EQ(g.gauss(1.0, 2.0), 1.0 + 2.0 * (250 / 500.0 - 1.0));
    ASSERT_EQ(g.randrange(10, true, 0, false, &out, -3), Range::kOk);
    EXPECT_EQ(out, 10 + (999 % 4) * -3);                       // range(10,0,-3)[3]
    ASSERT_EQ(g.randrange(5, true, 50, true, &out), Range::kOk);
    EXPECT_EQ(out, 5 + 4);
    EXPECT_EQ(g.rand(0), 0);                                   // no value used
    EXPECT_EQ(g.rand(10), 7);                                  // 17 % 10
    EXPECT_EQ(g.rand(10), 7);                                  // the cycle: 7
    EXPECT_EQ(g.state().s, real.s);                            // generator untouched
    g.seed(Generator::kDefaultSeed);                           // ScriptedP.seed: i = 0
    EXPECT_EQ(g.rand(100), 7);
    g.clear_script();
    EXPECT_EQ(g.state().script_pos, -1);
}

}  // namespace
