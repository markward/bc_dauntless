// The native render feed's cloak and running-light items (render_feed.h) on
// hand-built mirror rows. The bit-exact native-vs-Python differential runs
// from tests/integration/test_native_render_feed_differential.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/render_feed.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

struct World {
    TransformStore store;
    Mirror m{store};
    DarkState dark;

    int64_t ship() {
        int64_t s = m.register_row(Kind::Object, -1, -1, 1);
        m.set_i(s, Field::is_ship_class, 1);
        m.set_i(s, Field::has_cloak_getter, 1);
        m.set_i(s, Field::has_real_is_dead, 1);
        m.set_f(s, Field::_life_time, 1.0e9);
        return s;
    }
    int64_t sub(int64_t power_kind) {
        int64_t s = m.register_row(Kind::Subsystem);
        m.set_i(s, Field::power_kind, power_kind);
        m.set_f(s, Field::_max_condition, 100.0);
        m.set_f(s, Field::_condition, 100.0);
        m.set_f(s, Field::_disabled_percentage, 0.5);
        return s;
    }
    int64_t cloak(int64_t ship_h, int64_t state, double elapsed,
                  double duration) {
        int64_t c = sub(2);
        m.set_i(c, Field::_cloak_state, state);
        m.set_f(c, Field::_transition_elapsed, elapsed);
        m.set_f(c, Field::_transition_duration, duration);
        m.set_ref(ship_h, Field::_cloaking_subsystem, c);
        return c;
    }
    int64_t power(int64_t ship_h) {
        int64_t p = sub(3);
        m.set_ref(ship_h, Field::_power_subsystem, p);
        return p;
    }
};

}  // namespace

// light_emitters.emitter_flicker, recorded from the Python (float.hex).
TEST(render_feed, EmitterFlickerMatchesPython) {
    struct Case {
        double now, phase, want;
    };
    const Case cases[] = {
        {0.0, 0.0, 0x1.87ae147ae147ap-2},
        {1.25, 0.0, 0x1.b64372c3543c8p-1},
        {647.6655, 150.8492, 0x1.33e530cb6bfc1p-1},
        {1071.764, 365.6889, 0x1.c88f93227a493p-2},
        {74.9913, 433.6457, 0x1.4177f04f01954p-1},
        {139.7108, 90.713, 0x1.8cbeab346c0eap-1},
        {849.0384, 826.8521, 0x1.8a1eeaa9c01fep-1},
        {1254.8664, 947.7089, 0x1.b28318d30716ep-2},
        {1952.5102, 46.5827, 0x1.dd33bd45f05f2p-1},
        {616.9636, 816.1264, 0x1.d224913651a37p-2},
        {361.4528, 581.6002, 0x1.3460c87edef86p-1},
        {1095.4889, 62.789, 0x1.ff401c4a852d8p-2},
    };
    for (const Case& c : cases)
        EXPECT_EQ(emitter_flicker(c.now, c.phase), c.want)
            << "now=" << c.now << " phase=" << c.phase;
}

TEST(render_feed, TransitionFraction) {
    World w;
    const int64_t s = w.ship();
    const int64_t c = w.cloak(s, 1, 1.0, 4.0);
    EXPECT_EQ(cloak_transition_fraction(*w.m.subsystem(c)), 0.25);
    w.m.set_i(c, Field::_cloak_state, 3);
    EXPECT_EQ(cloak_transition_fraction(*w.m.subsystem(c)), 0.75);
    w.m.set_i(c, Field::_cloak_state, 2);
    EXPECT_EQ(cloak_transition_fraction(*w.m.subsystem(c)), 1.0);
    w.m.set_i(c, Field::_cloak_state, 0);
    EXPECT_EQ(cloak_transition_fraction(*w.m.subsystem(c)), 0.0);
    // A zero duration reads 1.0; past the end clamps.
    w.m.set_i(c, Field::_cloak_state, 1);
    w.m.set_f(c, Field::_transition_duration, 0.0);
    w.m.set_f(c, Field::_transition_elapsed, 7.0);
    EXPECT_EQ(cloak_transition_fraction(*w.m.subsystem(c)), 1.0);
}

TEST(render_feed, CloakRules) {
    World w;
    const int64_t plain = w.ship();                 // no cloak at all
    const int64_t player = w.ship();
    w.cloak(player, 2, 0.0, 4.0);                   // player fully cloaked
    const int64_t enemy = w.ship();
    w.cloak(enemy, 2, 0.0, 4.0);                    // enemy fully cloaked
    const int64_t fading = w.ship();
    w.cloak(fading, 1, 2.0, 4.0);                   // enemy mid-transition
    const int64_t open = w.ship();
    w.cloak(open, 0, 0.0, 4.0);                     // decloaked
    CloakOut out;
    render_feed_cloak(w.m,
                      {{plain, 10}, {player, 11}, {enemy, 12}, {fading, 13},
                       {open, 14}},
                      player, out);
    ASSERT_EQ(out.push.size(), 2u);
    EXPECT_EQ(out.push[0].first, 11);
    EXPECT_EQ(out.push[0].second, 1.0);
    EXPECT_EQ(out.push[1].first, 13);
    EXPECT_EQ(out.push[1].second, 0.5);
    EXPECT_EQ(out.hide, (std::vector<int64_t>{11, 12, 13}));
    EXPECT_TRUE(out.fallback.empty());
}

TEST(render_feed, CloakFallsBackWhereTheMirrorCannotAnswer) {
    World w;
    const int64_t unrep = w.ship();
    w.m.set_ref(unrep, Field::_cloaking_subsystem, kRefUnrepresentable);
    const int64_t not_ship = w.ship();
    w.m.set_i(not_ship, Field::is_ship_class, 0);
    const int64_t wrong_kind = w.ship();
    w.m.set_ref(wrong_kind, Field::_cloaking_subsystem, w.sub(0));
    CloakOut out;
    render_feed_cloak(w.m, {{unrep, 1}, {not_ship, 2}, {wrong_kind, 3},
                            {int64_t(12345), 4}},
                      -1, out);
    EXPECT_TRUE(out.push.empty());
    EXPECT_TRUE(out.hide.empty());
    EXPECT_EQ(out.fallback, (std::vector<int64_t>{1, 2, 3, 4}));
}

TEST(render_feed, RunningLevels) {
    World w;
    const int64_t lit = w.ship();
    const int64_t dying = w.ship();
    w.m.set_i(dying, Field::_dying, 1);
    const int64_t dead = w.ship();
    w.m.set_i(dead, Field::_dead, 1);
    const int64_t short_life = w.ship();
    w.m.set_f(short_life, Field::_life_time, 3.0);
    const int64_t dark = w.ship();
    w.dark.set(dark, true);
    const int64_t gone = w.ship();
    const int64_t gone_p = w.power(gone);
    w.m.set_i(gone_p, Field::_destroyed, 1);
    const int64_t flick = w.ship();
    const int64_t flick_p = w.power(flick);
    w.m.set_f(flick_p, Field::_condition, 10.0);
    const int64_t cloaked = w.ship();
    w.power(cloaked);
    std::unordered_map<int64_t, double> fracs{{8, 0.25}};
    std::vector<std::pair<int64_t, double>> levels;
    std::vector<int64_t> fallback;
    const double now = 647.6655, phase = 150.8492;
    render_feed_running_levels(
        w.m, w.dark,
        {{lit, 1, 0.0}, {dying, 2, 0.0}, {dead, 3, 0.0},
         {short_life, 4, 0.0}, {dark, 5, 0.0}, {gone, 6, 0.0},
         {flick, 7, phase}, {cloaked, 8, 0.0}},
        fracs, now, levels, fallback);
    EXPECT_TRUE(fallback.empty());
    ASSERT_EQ(levels.size(), 8u);
    const double want[] = {1.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                           emitter_flicker(now, phase), 0.75};
    for (size_t i = 0; i < 8; ++i) {
        EXPECT_EQ(levels[i].first, static_cast<int64_t>(i + 1));
        EXPECT_EQ(levels[i].second, want[i]) << "row " << i;
    }
    // The global glow switch darkens everyone.
    w.dark.set_global(true);
    levels.clear();
    render_feed_running_levels(w.m, w.dark, {{lit, 1, 0.0}}, fracs, now,
                               levels, fallback);
    EXPECT_EQ(levels[0].second, 0.0);
}

TEST(render_feed, RunningLevelsFallBack) {
    World w;
    const int64_t unrep = w.ship();
    w.m.set_ref(unrep, Field::_power_subsystem, kRefUnrepresentable);
    const int64_t stub_dead = w.ship();
    w.m.set_i(stub_dead, Field::has_real_is_dead, 0);
    const int64_t odd_power = w.ship();
    w.m.set_ref(odd_power, Field::_power_subsystem, w.sub(0));
    std::vector<std::pair<int64_t, double>> levels;
    std::vector<int64_t> fallback;
    render_feed_running_levels(w.m, w.dark,
                               {{unrep, 1, 0.0}, {stub_dead, 2, 0.0},
                                {odd_power, 3, 0.0}},
                               {}, 0.0, levels, fallback);
    EXPECT_TRUE(levels.empty());
    EXPECT_EQ(fallback, (std::vector<int64_t>{1, 2, 3}));
}

TEST(render_feed, DarkState) {
    DarkState d;
    EXPECT_FALSE(d.is_dark(5));
    d.set(5, true);
    EXPECT_TRUE(d.is_dark(5));
    d.set(5, false);
    EXPECT_FALSE(d.is_dark(5));
    d.set(5, true);
    d.clear_objects();
    EXPECT_FALSE(d.is_dark(5));
    d.set_global(true);
    EXPECT_TRUE(d.is_dark(6));
}
