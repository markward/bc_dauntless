// The native render feed's cloak and running-light items (render_feed.h) on
// hand-built mirror rows. The render half's contract is R1
// (tests/unit/test_render_half_vectors.py), which replaced the bit-exact
// native-vs-Python differential at native App layer Stage 11+12 Task D1.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>
#include <vector>

#include "dauntless/combat/mirror.h"
#include "dauntless/combat/render_feed.h"
#include "dauntless/combat/sensor_detect.h"
#include "dauntless/combat/torpedo_feed.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using dauntless::TransformStore;

namespace {

// A Set row in the set manager with its frame (frames_table.h; Stage 11+12
// Task A3): what the manager's door and the frame's door leave on it.
void in_manager(Mirror& m, int64_t s, int64_t sys, const Vec3& anchor) {
    m.set_system_frame(s, sys, anchor);
    m.set_i(s, Field::set_in_manager, 1);
}

struct World {
    TransformStore store;
    Mirror m{store};
    DarkState dark;

    int64_t ship() {
        int64_t s = m.register_row(Kind::Object, -1, -1, 1);
        m.set_i(s, Field::is_ship_class, 1);
        m.set_i(s, Field::is_damageable, 1);
        m.set_f(s, Field::_life_time, 1.0e9);
        return s;
    }
    int64_t sub(int64_t power_kind) {
        int64_t s = m.register_row(Kind::Subsystem);
        m.set_i(s, Field::power_kind, power_kind);
        // PoweredSubsystem.__init__: BC spawns at 100% (power_kind 0-2 are
        // the PoweredSubsystem classes; the glow's power rule reads it).
        if (power_kind >= 0 && power_kind <= 2)
            m.set_f(s, Field::_power_percentage_wanted, 1.0);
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
    w.m.set_i(stub_dead, Field::is_damageable, 0);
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

// ── Item A: the ship render feed ────────────────────────────────────────────

namespace {

// A ShipClass row with a transform slot (index 7, generation 3).
int64_t feed_ship(World& w) {
    const int64_t s = w.ship();
    return s;
}

int64_t slotted_ship(World& w, int64_t index = 7, int64_t gen = 3) {
    int64_t s = w.m.register_row(Kind::Object, index, gen, 1);
    w.m.set_i(s, Field::is_ship_class, 1);
    w.m.set_i(s, Field::is_damageable, 1);
    w.m.set_f(s, Field::_life_time, 1.0e9);
    return s;
}

InstanceId iid(uint32_t index, uint32_t gen = 1) { return {index, gen}; }

ShipFeedInputs inputs() {
    ShipFeedInputs in;
    in.model_scale = 0.5;
    in.hd_boost = 1.75;
    return in;
}

std::vector<ShipOpKind> kinds(const std::vector<ShipOp>& ops) {
    std::vector<ShipOpKind> out;
    for (const ShipOp& o : ops) out.push_back(o.kind);
    return out;
}

}  // namespace

// First sight: emissive, sim source, track (not live: the native default,
// so no Live op), in the Python body's order; a second frame sends nothing.
TEST(render_feed, ShipFeedFirstFramePushesThenOnlyChanges) {
    World w;
    const int64_t s = slotted_ship(w);
    w.m.set_f(s, Field::_scale, 3.0);
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{s, iid(1)}}, inputs(), cache, ops,
                      fallback);
    EXPECT_TRUE(fallback.empty());
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{
                              ShipOpKind::Emissive, ShipOpKind::SimSource,
                              ShipOpKind::Track}));
    EXPECT_EQ(ops[0].value, 1.0);
    EXPECT_EQ(ops[1].index, 7);
    EXPECT_EQ(ops[1].generation, 3);
    EXPECT_EQ(ops[1].value, 0.5 * 3.0);
    EXPECT_EQ(ops[1].off, (Vec3{0.0, 0.0, 0.0}));
    ops.clear();
    render_feed_ships(w.m, w.dark, {{s, iid(1)}}, inputs(), cache, ops,
                      fallback);
    EXPECT_TRUE(ops.empty());
    // SetScale mid-mission: only the sim source moves.
    w.m.set_f(s, Field::_scale, 1.0);
    render_feed_ships(w.m, w.dark, {{s, iid(1)}}, inputs(), cache, ops,
                      fallback);
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::SimSource}));
    EXPECT_EQ(ops[0].value, 0.5);
}

// _emissive_scale_for: dying / dead / dark -> 0, the player the boost.
TEST(render_feed, ShipFeedEmissive) {
    World w;
    const int64_t plain = slotted_ship(w);
    const int64_t player = slotted_ship(w);
    const int64_t dying = slotted_ship(w);
    w.m.set_i(dying, Field::_dying, 1);
    const int64_t timed = slotted_ship(w);
    w.m.set_f(timed, Field::_life_time, 3.0);
    const int64_t dead = slotted_ship(w);
    w.m.set_i(dead, Field::_dead, 1);
    const int64_t dark = slotted_ship(w);
    w.dark.set(dark, true);
    ShipFeedInputs in = inputs();
    in.player = iid(2);
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark,
                      {{plain, iid(1)}, {player, iid(2)}, {dying, iid(3)},
                       {timed, iid(4)}, {dead, iid(5)}, {dark, iid(6)}},
                      in, cache, ops, fallback);
    std::vector<double> es;
    for (const ShipOp& o : ops)
        if (o.kind == ShipOpKind::Emissive) es.push_back(o.value);
    EXPECT_EQ(es, (std::vector<double>{1.0, 1.75, 0.0, 0.0, 0.0, 0.0}));
}

// The player drawn live: Track then Live(true); interpolated again: Live
// (false); the snap rule on a new slot under a tracked iid.
TEST(render_feed, ShipFeedInterpModeAndSnap) {
    World w;
    const int64_t a = slotted_ship(w, 7, 3);
    const int64_t b = slotted_ship(w, 9, 4);
    ShipFeedInputs in = inputs();
    in.player = iid(1);
    in.player_interpolated = false;
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{a, iid(1)}}, in, cache, ops, fallback);
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{
                              ShipOpKind::Emissive, ShipOpKind::SimSource,
                              ShipOpKind::Track, ShipOpKind::Live}));
    EXPECT_TRUE(ops[3].live);
    ops.clear();
    in.player_interpolated = true;
    render_feed_ships(w.m, w.dark, {{a, iid(1)}}, in, cache, ops, fallback);
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::Live}));
    EXPECT_FALSE(ops[0].live);
    ops.clear();
    // Another object's slot under the same tracked iid: re-sourced, snapped.
    render_feed_ships(w.m, w.dark, {{b, iid(1)}}, in, cache, ops, fallback);
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::SimSource,
                                                   ShipOpKind::Snap}));
    EXPECT_EQ(ops[0].index, 9);
}

// The view offset from the Set rows' frames: zero in the viewed set
// (None), the anchor difference in a sibling of the same frame.
TEST(render_feed, ShipFeedViewOffset) {
    World w;
    const int64_t view = w.m.register_row(Kind::Set);
    const int64_t sib = w.m.register_row(Kind::Set);
    const int64_t here = slotted_ship(w);
    w.m.set_ref(here, Field::_containing_set, view);
    const int64_t there = slotted_ship(w);
    w.m.set_ref(there, Field::_containing_set, sib);
    in_manager(w.m, view, 0, {100.0, 0.0, 0.0});
    in_manager(w.m, sib, 0, {1100.0, -5.0, 2.5});
    ShipFeedInputs in = inputs();
    in.view = view;
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{here, iid(1)}, {there, iid(2)}}, in,
                      cache, ops, fallback);
    EXPECT_TRUE(fallback.empty());
    std::vector<Vec3> offs;
    for (const ShipOp& o : ops)
        if (o.kind == ShipOpKind::SimSource) offs.push_back(o.off);
    EXPECT_EQ(offs, (std::vector<Vec3>{{0.0, 0.0, 0.0},
                                       {1000.0, -5.0, 2.5}}));
}

// A ship in a set OUTSIDE the set manager (set_in_manager 0), in the
// view's frame: it falls back (the Python body), as it did when the deleted
// table (the manager's sets) had no entry for its set; its sibling in the
// manager is answered natively (Stage 11+12 Task A3 fix 1).
TEST(render_feed, ShipFeedSetOutsideTheManagerFallsBack) {
    World w;
    const int64_t view = w.m.register_row(Kind::Set);
    const int64_t inside = w.m.register_row(Kind::Set);
    const int64_t outside = w.m.register_row(Kind::Set);
    in_manager(w.m, view, 0, {0.0, 0.0, 0.0});
    in_manager(w.m, inside, 0, {10.0, 0.0, 0.0});
    w.m.set_system_frame(outside, 0, {10.0, 0.0, 0.0});
    const int64_t a = slotted_ship(w);
    w.m.set_ref(a, Field::_containing_set, inside);
    const int64_t b = slotted_ship(w);
    w.m.set_ref(b, Field::_containing_set, outside);
    ShipFeedInputs in = inputs();
    in.view = view;
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{a, iid(1)}, {b, iid(2)}}, in, cache, ops,
                      fallback);
    EXPECT_EQ(fallback, (std::vector<size_t>{1}));
    for (const ShipOp& o : ops) EXPECT_EQ(o.row, 0u);
}

// What the mirror cannot answer falls back per ship, with no op for it.
TEST(render_feed, ShipFeedFallsBack) {
    World w;
    const int64_t view = w.m.register_row(Kind::Set);
    // A set whose frame_of raised at its door (its row frame unresolved).
    const int64_t unlisted = w.m.register_row(Kind::Set);
    in_manager(w.m, unlisted, kFrameUnresolved, {0.0, 0.0, 0.0});
    const int64_t ok = slotted_ship(w);
    const int64_t not_ship = slotted_ship(w);
    w.m.set_i(not_ship, Field::is_ship_class, 0);
    const int64_t stub_dead = slotted_ship(w);
    w.m.set_i(stub_dead, Field::is_damageable, 0);
    const int64_t no_slot = feed_ship(w);           // xform_index -1
    const int64_t odd_set = slotted_ship(w);
    w.m.set_ref(odd_set, Field::_containing_set, kRefUnrepresentable);
    const int64_t lost = slotted_ship(w);
    w.m.set_ref(lost, Field::_containing_set, unlisted);
    in_manager(w.m, view, 0, {0.0, 0.0, 0.0});
    ShipFeedInputs in = inputs();
    in.view = view;
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark,
                      {{ok, iid(1)}, {not_ship, iid(2)}, {stub_dead, iid(3)},
                       {no_slot, iid(4)}, {odd_set, iid(5)}, {lost, iid(6)},
                       {int64_t(123456), iid(7)}},
                      in, cache, ops, fallback);
    EXPECT_EQ(fallback, (std::vector<size_t>{1, 2, 3, 4, 5, 6}));
    for (const ShipOp& o : ops) EXPECT_EQ(o.row, 0u);
    EXPECT_EQ(cache.size(), 1u);
    // No viewed set: Python's _view_offset never resolves the ship's set.
    in.view = -1;
    fallback.clear();
    ops.clear();
    render_feed_ships(w.m, w.dark, {{odd_set, iid(5)}}, in, cache, ops,
                      fallback);
    EXPECT_TRUE(fallback.empty());
}

// forget(iid) and forget_handle(h) clear the "last pushed" cache: the next
// frame pushes again.
TEST(render_feed, ShipFeedCacheForgets) {
    World w;
    const int64_t a = slotted_ship(w);
    const int64_t b = slotted_ship(w);
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{a, iid(1)}, {b, iid(2)}}, inputs(),
                      cache, ops, fallback);
    EXPECT_EQ(cache.size(), 2u);
    cache.forget(iid(1));
    EXPECT_EQ(cache.size(), 1u);
    cache.forget_handle(b);
    EXPECT_EQ(cache.size(), 0u);
    ops.clear();
    render_feed_ships(w.m, w.dark, {{a, iid(1)}}, inputs(), cache, ops,
                      fallback);
    EXPECT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::Emissive,
                                                   ShipOpKind::SimSource,
                                                   ShipOpKind::Track}));
    // A reused slot index with a new generation is another key.
    ops.clear();
    render_feed_ships(w.m, w.dark, {{a, iid(1, 2)}}, inputs(), cache,
                      ops, fallback);
    EXPECT_EQ(ops.size(), 3u);
}

TEST(render_feed, DarkStateForgetsAnUnregisteredHandle) {
    DarkState d;
    d.set(5, true);
    d.forget(5);
    EXPECT_FALSE(d.is_dark(5));
}

// The frame's pre-sync player mode (host_loop._set_interp_mode before the
// sync) against the same cache: the sync then sends nothing more for it.
TEST(render_feed, ShipFeedPlayerInterpModeSharesTheCache) {
    World w;
    const int64_t p = slotted_ship(w);
    ShipFeedInputs in = inputs();
    in.player = iid(1);
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    render_feed_interp_mode(cache, p, iid(1), true, ops);
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::Track,
                                                   ShipOpKind::Live}));
    EXPECT_TRUE(ops[1].live);
    ops.clear();
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{p, iid(1)}}, in, cache, ops, fallback);
    EXPECT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::Emissive,
                                                   ShipOpKind::SimSource}));
    ops.clear();
    render_feed_interp_mode(cache, p, iid(1), true, ops);
    EXPECT_TRUE(ops.empty());
    render_feed_interp_mode(cache, p, iid(1), false, ops);
    ASSERT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::Live}));
    // Its handle is recorded: an unregister forgets it.
    cache.forget_handle(p);
    EXPECT_EQ(cache.size(), 0u);
}

// Each call keeps only the entries it served (and a pre-sync player mode
// since the last call): an instance that left the native rows is forgotten
// with no Python-side bookkeeping.
TEST(render_feed, ShipFeedCallForgetsWhatItDidNotServe) {
    World w;
    const int64_t a = slotted_ship(w);
    const int64_t b = slotted_ship(w);
    ShipFeedCache cache;
    std::vector<ShipOp> ops;
    std::vector<size_t> fallback;
    render_feed_ships(w.m, w.dark, {{a, iid(1)}, {b, iid(2)}}, inputs(),
                      cache, ops, fallback);
    EXPECT_EQ(cache.size(), 2u);
    // The pre-sync mode of a third instance survives the next call that
    // serves it.
    render_feed_interp_mode(cache, b, iid(3), true, ops);
    render_feed_ships(w.m, w.dark, {{a, iid(1)}, {b, iid(3)}}, inputs(),
                      cache, ops, fallback);
    EXPECT_EQ(cache.size(), 2u);
    ops.clear();
    render_feed_ships(w.m, w.dark, {{a, iid(1)}, {b, iid(2)}}, inputs(),
                      cache, ops, fallback);
    // iid(2) was dropped by the call before: it pushes afresh.
    EXPECT_EQ(kinds(ops), (std::vector<ShipOpKind>{ShipOpKind::Emissive,
                                                   ShipOpKind::SimSource,
                                                   ShipOpKind::Track}));
    // A fallback row is not served either.
    w.m.set_i(b, Field::is_ship_class, 0);
    render_feed_ships(w.m, w.dark, {{a, iid(1)}, {b, iid(2)}}, inputs(),
                      cache, ops, fallback);
    EXPECT_EQ(cache.size(), 1u);
}

// ── Item B: the subsystem glow controller ───────────────────────────────

namespace {

// A ShipClass row with an impulse engine of authored max speed 6.0.
struct GlowWorld {
    World w;
    int64_t ship = -1, ies = -1;

    GlowWorld() {
        ship = slotted_ship(w);
        ies = w.sub(0);
        w.m.set_f(ies, Field::_max_speed, 6.0);
        w.m.set_ref(ship, Field::_impulse_engine_subsystem, ies);
    }
    void speed(double v) {
        w.m.set_floats(ship, Field::_speed_setpoint, {v, 0.0, 1.0, 0.0, 0.0});
    }
    int64_t pod() { return w.sub(0); }
};

std::vector<GlowOp> glow_frame(GlowWorld& g, GlowCache& cache, InstanceId id,
                               double now, bool player = false,
                               std::optional<double> throttle = std::nullopt,
                               std::vector<size_t>* fallback = nullptr) {
    GlowInputs in;
    in.now = now;
    in.player_row = player ? 0 : -1;
    in.player_throttle = throttle;
    std::vector<GlowOp> ops;
    std::vector<size_t> fb;
    render_feed_glow_update(g.w.m, {{g.ship, id}}, in, cache, ops, fb);
    if (fallback) *fallback = fb;
    return ops;
}

std::vector<GlowOpKind> glow_kinds(const std::vector<GlowOp>& ops) {
    std::vector<GlowOpKind> out;
    for (const GlowOp& o : ops) out.push_back(o.kind);
    return out;
}

}  // namespace

// subsystem_glow.commanded_impulse_frac, every branch.
TEST(render_feed, GlowCommandedImpulseFrac) {
    GlowWorld g;
    const ObjectRow& o = *g.w.m.object(g.ship);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, o, 1.5), 1.0);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, o, -0.2), 0.0);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, o, 4.0 / 9.0), 4.0 / 9.0);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, o, std::nullopt), 0.0);  // None
    g.speed(3.0);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                     std::nullopt),
              0.5);
    g.speed(-9.0);  // abs(), then clamped
    EXPECT_EQ(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                     std::nullopt),
              1.0);
    g.w.m.set_f(g.ies, Field::_max_speed, 0.0);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                     std::nullopt),
              0.0);
    g.w.m.set_ref(g.ship, Field::_impulse_engine_subsystem, -1);
    EXPECT_EQ(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                     std::nullopt),
              0.0);
    // Any impulse engine's own authored max speed is read, whatever its
    // Python class (the Appc contract: native App layer Stage 3c deleted
    // the motion class flag this was gated on).
    g.w.m.set_ref(g.ship, Field::_impulse_engine_subsystem, g.ies);
    g.w.m.set_f(g.ies, Field::_max_speed, 6.0);
    EXPECT_GT(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                     std::nullopt),
              0.0);
    // An impulse-engine ref the mirror cannot name: an UnnamedRef (the
    // glow refuses the ship).
    g.w.m.set_ref(g.ship, Field::_impulse_engine_subsystem,
                  kRefUnrepresentable);
    EXPECT_THROW(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                        std::nullopt),
                 UnnamedRef);
    g.w.m.set_ref(g.ship, Field::_impulse_engine_subsystem, g.ies);
    // An unrepresentable row (the deleted SpeedSetpointField's encoding;
    // OwnedSpeedSetpoint refuses such a value at its setter, Stage 7c).
    g.w.m.set_floats(g.ship, Field::_speed_setpoint,
                     {0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
    EXPECT_THROW(commanded_impulse_frac(g.w.m, *g.w.m.object(g.ship),
                                        std::nullopt),
                 RenderUnanswerable);
}

// eased_frac and warp_gain, recorded from the Python (float.hex).
TEST(render_feed, GlowEaseAndWarpGainMatchPython) {
    struct Ease {
        double start, target, t0, now, want;
    };
    const Ease eases[] = {
        {0.0, 1.0, 2.0, 2.1, 0x1.fcf9791470b90p-3},
        {0.25, 0.75, 10.0, 10.35, 0x1.21d2a7274c430p-1},
        {1.0, 0.0, 3.0, 3.5, 0x1.eace299fc26b5p-3},
        {1.0, 0.0, 3.0, 6.0, 0x0.0p+0},
        {0.5, 0.2, 7.0, 6.9, 0x1.0000000000000p-1},
        {0.1111111111111111, 0.5555555555555556, 41.0, 41.0166666,
         0x1.0de22cc063618p-3},
    };
    for (const Ease& e : eases)
        EXPECT_EQ(glow_eased_frac(e.start, e.target, e.t0, e.now), e.want);
    struct Warp {
        double drive, burst, now, want;
    };
    const Warp warps[] = {
        {0.0, 0.0, 5.0, 0x1.0000000000000p+0},
        {1.0, 0.0, 5.0, 0x1.ccccccccccccdp+0},
        {0.5, 0.25, 12.345, 0x1.c40a0233bd3d6p+1},
        {1.0, 1.0, 7.0, 0x1.4000000000000p+3},
        {2.0, -1.0, 3.3, 0x1.bb0c20c2b3efdp+0},
        {0.3, 0.0, 100.01666, 0x1.3dd6999c6032ap+0},
    };
    for (const Warp& w : warps)
        EXPECT_EQ(glow_warp_gain(w.drive, w.burst, w.now), w.want);
}

// The first update pushes every region's dim and the boost region's
// impulse; a warp region at gain 1.0 is never touched; a steady second
// frame pushes nothing.
TEST(render_feed, GlowFirstFramePushesThenOnlyChanges) {
    GlowWorld g;
    g.speed(3.0);
    const int64_t warp = g.pod(), sensor = g.pod();
    GlowCache cache;
    cache.register_ship(iid(1), g.ship,
                        {{0, g.ies, true, false},
                         {1, warp, false, true},
                         {2, sensor, false, false}},
                        false);
    auto ops = glow_frame(g, cache, iid(1), 10.0, true);
    ASSERT_EQ(glow_kinds(ops),
              (std::vector<GlowOpKind>{GlowOpKind::Dim, GlowOpKind::Impulse,
                                       GlowOpKind::Dim, GlowOpKind::Dim}));
    EXPECT_EQ(ops[0].idx, 0);
    EXPECT_EQ(ops[0].a, 1.0);
    EXPECT_EQ(ops[0].b, -1.0);
    EXPECT_EQ(ops[0].c, 0.0);
    EXPECT_EQ(ops[1].a, 0.5);  // start: the first frame snaps to the target
    EXPECT_EQ(ops[1].b, 0.5);
    EXPECT_EQ(ops[1].c, 10.0);
    EXPECT_TRUE(ops[1].powered);
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 10.0 + 1.0 / 60.0, true).empty());
    // A new setpoint re-bases the ease at the value it had reached.
    g.speed(6.0);
    ops = glow_frame(g, cache, iid(1), 10.5, true);
    ASSERT_EQ(glow_kinds(ops), (std::vector<GlowOpKind>{GlowOpKind::Impulse}));
    EXPECT_EQ(ops[0].a, glow_eased_frac(0.5, 0.5, 10.0, 10.5));
    EXPECT_EQ(ops[0].b, 1.0);
    EXPECT_EQ(ops[0].c, 10.5);
    // The player's notch wins over the setpoint.
    ops = glow_frame(g, cache, iid(1), 10.6, true, 2.0 / 9.0);
    ASSERT_EQ(glow_kinds(ops), (std::vector<GlowOpKind>{GlowOpKind::Impulse}));
    EXPECT_EQ(ops[0].b, 2.0 / 9.0);
}

// A condition drop starts the disabled flicker for 1 s per 1% lost; a
// second hit inside the window extends it without restarting it; disabled
// and destroyed take their own edges.
TEST(render_feed, GlowDamageFlickerDisabledDestroyed) {
    GlowWorld g;
    const int64_t pod = g.pod();
    GlowCache cache;
    cache.register_ship(iid(1), g.ship, {{4, pod, false, false}}, false);
    glow_frame(g, cache, iid(1), 1.0, true);
    g.w.m.set_f(pod, Field::_condition, 98.0);  // 2% lost: a 2 s window
    auto ops = glow_frame(g, cache, iid(1), 2.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].a, 0.0);
    EXPECT_EQ(ops[0].b, 2.0);
    EXPECT_EQ(ops[0].c, 1.0);
    g.w.m.set_f(pod, Field::_condition, 97.0);  // +1 s, phase kept
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 3.0, true).empty());
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 4.9, true).empty());
    // 2.0 + 2 + 1 s, give or take the rounding of 1.0 - 0.98 etc.
    ops = glow_frame(g, cache, iid(1), 5.1, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].a, 1.0);
    EXPECT_EQ(ops[0].b, -1.0);
    g.w.m.set_f(pod, Field::_condition, 40.0);  // disabled (and a drop)
    ops = glow_frame(g, cache, iid(1), 6.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].a, 0.0);
    EXPECT_EQ(ops[0].b, 6.0);  // the disabled edge: now
    EXPECT_EQ(ops[0].c, 1.0);
    g.w.m.set_f(pod, Field::_condition, 0.0);  // destroyed
    ops = glow_frame(g, cache, iid(1), 7.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].b, 7.0);
    EXPECT_EQ(ops[0].c, 0.0);
}

// Mark's ruling 2026-11-13: a region whose subsystem or parent system has
// its power slider at exactly 0.0, or a radiation outage, is OFFLINE (the
// destroyed look, after destroyed, before disabled); partial power is
// healthy; a PowerSubsystem (power_kind 3, no GetPowerPercentageWanted) or
// a non-consumer (-1) never reads the slider.
TEST(render_feed, GlowOfflineSliderAndRadiation) {
    GlowWorld g;
    const int64_t sys = g.w.sub(0);
    const int64_t pod = g.w.sub(-1);   // a pod: ShipSubsystem, no slider
    g.w.m.set_ref(pod, Field::_parent_subsystem, sys);
    GlowCache cache;
    cache.register_ship(iid(1), g.ship, {{4, pod, false, false}}, false);
    glow_frame(g, cache, iid(1), 1.0, true);
    g.w.m.set_f(sys, Field::_power_percentage_wanted, 0.5);
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 1.5, true).empty());
    g.w.m.set_f(sys, Field::_power_percentage_wanted, 0.0);
    auto ops = glow_frame(g, cache, iid(1), 2.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].a, 0.0);
    EXPECT_EQ(ops[0].b, 2.0);
    EXPECT_EQ(ops[0].c, 0.0);  // no flicker: the destroyed look
    // Offline beats disabled: a hit to disabled changes nothing.
    g.w.m.set_f(pod, Field::_condition, 40.0);
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 3.0, true).empty());
    // Destroyed beats offline: a fresh edge.
    g.w.m.set_f(pod, Field::_condition, 0.0);
    ops = glow_frame(g, cache, iid(1), 4.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].b, 4.0);
    // Repaired and powered, past the damage window (60 s + 40 s from
    // 3.0): on (-1).
    g.w.m.set_f(pod, Field::_condition, 100.0);
    g.w.m.set_f(sys, Field::_power_percentage_wanted, 1.0);
    ops = glow_frame(g, cache, iid(1), 200.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].a, 1.0);
    EXPECT_EQ(ops[0].b, -1.0);
    // A radiation outage on the parent system.
    g.w.m.set_i(sys, Field::_radiation_out, 1);
    ops = glow_frame(g, cache, iid(1), 201.0, true);
    ASSERT_EQ(ops.size(), 1u);
    EXPECT_EQ(ops[0].b, 201.0);
    EXPECT_EQ(ops[0].c, 0.0);
    g.w.m.set_i(sys, Field::_radiation_out, 0);
    EXPECT_EQ(glow_frame(g, cache, iid(1), 202.0, true)[0].a, 1.0);
    // A plant (power_kind 3) reads no slider, even at 0.0.
    const int64_t plant = g.w.sub(3);
    g.w.m.set_ref(pod, Field::_parent_subsystem, plant);
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 203.0, true).empty());
    // A parent the mirror cannot name: with no refusal out-param, the
    // fallback (GlowRefusesAnUnnamedParentOrImpulseEngine: refused).
    g.w.m.set_ref(pod, Field::_parent_subsystem, kRefUnrepresentable);
    std::vector<size_t> fb;
    glow_frame(g, cache, iid(1), 204.0, true, std::nullopt, &fb);
    EXPECT_EQ(fb, (std::vector<size_t>{0}));
}

// AI ships poll at 20 Hz, phased by the instance index (% 4): the first
// interval is ((index % 4) + 1) / 4 of a poll.
TEST(render_feed, GlowAiStagger) {
    GlowWorld g;
    const int64_t pod = g.pod();
    GlowCache cache;
    cache.register_ship(iid(6), g.ship, {{0, pod, false, false}}, false);
    glow_frame(g, cache, iid(6), 1.0);  // slot 2: next poll at ~1.0375
    g.w.m.set_f(pod, Field::_condition, 40.0);
    EXPECT_TRUE(glow_frame(g, cache, iid(6), 1.03).empty());
    EXPECT_EQ(glow_frame(g, cache, iid(6), 1.04).size(), 1u);
    g.w.m.set_f(pod, Field::_condition, 0.0);  // next poll at ~1.0875
    EXPECT_TRUE(glow_frame(g, cache, iid(6), 1.08).empty());
    EXPECT_EQ(glow_frame(g, cache, iid(6), 1.09).size(), 1u);
    // The clock going back is a reset: poll now.
    g.w.m.set_f(pod, Field::_condition, 40.0);
    EXPECT_EQ(glow_frame(g, cache, iid(6), 0.5).size(), 1u);
}

// A warp region takes the player's envelope while healthy and one trailing
// 1.0 after it; registered after a path change it re-sends 1.0 once.
TEST(render_feed, GlowWarpGain) {
    GlowWorld g;
    const int64_t pod = g.pod();
    GlowCache cache;
    cache.register_ship(iid(1), g.ship, {{3, pod, false, true}}, false);
    GlowInputs in;
    in.player_row = 0;
    in.now = 4.0;
    in.player_warp = std::make_pair(0.5, 0.25);
    std::vector<GlowOp> ops;
    std::vector<size_t> fb;
    render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb);
    ASSERT_EQ(glow_kinds(ops),
              (std::vector<GlowOpKind>{GlowOpKind::Dim, GlowOpKind::Gain}));
    EXPECT_EQ(ops[1].a, glow_warp_gain(0.5, 0.25, 4.0));
    ops.clear();
    in.player_warp.reset();
    in.now = 4.1;
    render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb);
    ASSERT_EQ(glow_kinds(ops), (std::vector<GlowOpKind>{GlowOpKind::Gain}));
    EXPECT_EQ(ops[0].a, 1.0);
    ops.clear();
    render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb);
    EXPECT_TRUE(ops.empty());
    cache.register_ship(iid(1), g.ship, {{3, pod, false, true}}, true);
    render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb);
    ASSERT_EQ(glow_kinds(ops),
              (std::vector<GlowOpKind>{GlowOpKind::Dim, GlowOpKind::Gain}));
    EXPECT_EQ(ops[1].a, 1.0);
}

// A row the mirror cannot answer falls back with no op and no state
// change; one never registered too.
TEST(render_feed, GlowFallsBack) {
    GlowWorld g;
    const int64_t pod = g.pod();
    GlowCache cache;
    std::vector<size_t> fb;
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 1.0, true, std::nullopt, &fb)
                    .empty());
    EXPECT_EQ(fb, (std::vector<size_t>{0}));
    cache.register_ship(iid(1), g.ship, {{0, pod, false, false}}, false);
    g.w.m.set_floats(g.ship, Field::_speed_setpoint,
                     {0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 1.0, true, std::nullopt, &fb)
                    .empty());
    EXPECT_EQ(fb, (std::vector<size_t>{0}));
    g.speed(0.0);
    // Still the first frame: everything is pushed.
    EXPECT_EQ(glow_frame(g, cache, iid(1), 1.1, true, std::nullopt, &fb)
                  .size(),
              1u);
    EXPECT_TRUE(fb.empty());
    g.w.m.unregister_row(pod);
    EXPECT_TRUE(glow_frame(g, cache, iid(1), 1.2, true, std::nullopt, &fb)
                    .empty());
    EXPECT_EQ(fb, (std::vector<size_t>{0}));
}

// A region read meeting a Property MaxCondition its row could not hold
// (Stage 3e Task 3's ok flag 0: an UnnamedRef) is refused when the caller
// asks for refusals (native App layer Stage 3e Task 6): no op, not a
// fallback; without the out-param it falls back as before.
TEST(render_feed, GlowRefusesAnUnnamedRef) {
    GlowWorld g;
    const int64_t pod = g.pod();
    const int64_t prop = g.w.m.register_row(Kind::Property);
    g.w.m.set_i(prop, Field::MaxCondition_ok, 0);
    g.w.m.set_ref(pod, Field::_property, prop);
    GlowCache cache;
    cache.register_ship(iid(1), g.ship, {{0, pod, false, false}}, false);
    GlowInputs in;
    in.now = 1.0;
    in.player_row = 0;
    std::vector<GlowOp> ops;
    // Twice: the refusal keeps the ship's registration (a fallback's row
    // would be forgotten, and its next call would fall back on that).
    for (int k = 0; k < 2; ++k) {
        std::vector<size_t> fb, refused;
        render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb,
                                &refused);
        EXPECT_TRUE(ops.empty()) << k;
        EXPECT_TRUE(fb.empty()) << k;
        EXPECT_EQ(refused, (std::vector<size_t>{0})) << k;
    }
    // A good value back: the region is stepped.
    g.w.m.set_i(prop, Field::MaxCondition_ok, 1);
    std::vector<size_t> fb, refused;
    render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb,
                            &refused);
    EXPECT_FALSE(ops.empty());
    EXPECT_TRUE(fb.empty() && refused.empty());
    // Without the out-param the same read falls back.
    g.w.m.set_i(prop, Field::MaxCondition_ok, 0);
    in.now = 2.0;
    ops.clear();
    render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb);
    EXPECT_TRUE(ops.empty());
    EXPECT_EQ(fb, (std::vector<size_t>{0}));
}

// A region's parent subsystem, or the ship's impulse engine, that the mirror
// cannot name (-2) or whose row is gone is an UnnamedRef too: refused when
// the caller asks for refusals (native_render_feed dropped_ref), never the
// Python glow (final fix wave; Stage 3e Task 6 ruling, our design).
TEST(render_feed, GlowRefusesAnUnnamedParentOrImpulseEngine) {
    for (int which = 0; which < 4; ++which) {
        GlowWorld g;
        const int64_t pod = g.pod();
        const int64_t sys = g.w.sub(1);
        g.w.m.set_ref(pod, Field::_parent_subsystem, sys);
        g.speed(3.0);  // the impulse engine is read only with a setpoint
        GlowCache cache;
        cache.register_ship(iid(1), g.ship, {{0, pod, false, false}}, false);
        if (which == 0)
            g.w.m.set_ref(pod, Field::_parent_subsystem, kRefUnrepresentable);
        else if (which == 1)
            g.w.m.unregister_row(sys);
        else if (which == 2)
            g.w.m.set_ref(g.ship, Field::_impulse_engine_subsystem,
                          kRefUnrepresentable);
        else
            g.w.m.unregister_row(g.ies);
        GlowInputs in;
        in.now = 1.0;
        in.player_row = 0;
        std::vector<GlowOp> ops;
        std::vector<size_t> fb, refused;
        render_feed_glow_update(g.w.m, {{g.ship, iid(1)}}, in, cache, ops, fb,
                                &refused);
        EXPECT_TRUE(ops.empty()) << which;
        EXPECT_TRUE(fb.empty()) << which;
        EXPECT_EQ(refused, (std::vector<size_t>{0})) << which;
    }
}

// The cache forgets an instance, a ship row, a region's subsystem row, and
// whatever a call neither registered nor served.
TEST(render_feed, GlowCacheForgets) {
    GlowWorld g;
    const int64_t pod = g.pod();
    GlowCache cache;
    cache.register_ship(iid(1), g.ship, {{0, pod, false, false}}, false);
    cache.register_ship(iid(2), g.ship, {{0, pod, false, false}}, false);
    cache.register_ship(iid(3), g.ship, {{0, g.ies, true, false}}, false);
    EXPECT_EQ(cache.size(), 3u);
    cache.forget(iid(1));
    EXPECT_EQ(cache.size(), 2u);
    cache.forget_handle(pod);
    EXPECT_EQ(cache.size(), 1u);
    cache.forget_handle(g.ship);
    EXPECT_EQ(cache.size(), 0u);
    cache.register_ship(iid(1), g.ship, {{0, pod, false, false}}, false);
    cache.register_ship(iid(2), g.ship, {{0, pod, false, false}}, false);
    glow_frame(g, cache, iid(1), 1.0, true);  // serves 1; 2 was registered
    EXPECT_EQ(cache.size(), 2u);
    glow_frame(g, cache, iid(1), 1.1, true);  // 2 neither registered nor served
    EXPECT_EQ(cache.size(), 1u);
    // A new generation on the same index is a new instance.
    std::vector<size_t> fb;
    glow_frame(g, cache, iid(1, 2), 1.2, true, std::nullopt, &fb);
    EXPECT_EQ(fb, (std::vector<size_t>{0}));
}

// ── Item E: emitter lights ───────────────────────────────────────────────

namespace {

// A ShipClass row with a REAL transform slot at `pos`, an impulse engine of
// authored max speed 6.0, and one healthy subsystem per emitter.
struct EmitWorld {
    World w;
    int64_t ship = -1, ies = -1, set = -1;
    InstanceId id{5, 1};

    explicit EmitWorld(Vec3 pos = {0.0, 0.0, 0.0}) {
        const auto slot = w.store.alloc();
        w.store.set_position(slot.first, slot.second, pos[0], pos[1], pos[2]);
        ship = w.m.register_row(Kind::Object, slot.first, slot.second, 1);
        w.m.set_i(ship, Field::is_ship_class, 1);
        w.m.set_i(ship, Field::is_damageable, 1);
        w.m.set_f(ship, Field::_life_time, 1.0e9);
        ies = w.sub(0);
        w.m.set_f(ies, Field::_max_speed, 6.0);
        w.m.set_ref(ship, Field::_impulse_engine_subsystem, ies);
        set = w.m.register_row(Kind::Set);
        w.m.set_ref(ship, Field::_containing_set, set);
        in_manager(w.m, set, 0, {0.0, 0.0, 0.0});
    }
    EmitterSpec point(int64_t sub, double base = 2.0) {
        EmitterSpec e;
        e.sub = sub;
        e.base = base;
        e.kind = EmitterSpec::Point;
        e.position = {1.0, 2.0, 3.0};
        e.color = {1.0, 0.9, 0.7};
        e.radius = 1.5;
        e.intensity = base;
        return e;
    }
    EmitterSpec cone(int64_t sub) {
        EmitterSpec e = point(sub);
        e.kind = EmitterSpec::Cone;
        e.direction = {0.0, -1.0, 0.0};
        e.up = {0.0, 0.0, 1.0};
        e.spot_tan_x = 0.5;
        e.spot_tan_y = 0.25;
        e.radius = 2.0;
        return e;
    }
    EmitterInputs inputs(double now = 3.5) const {
        EmitterInputs in;
        in.now = now;
        in.view = set;
        in.fade_start = 13.0 / 0.175;
        in.cull = 15.0 / 0.175;
        return in;
    }
    // One frame over this ship alone.
    std::vector<EmitterLight> frame(
        const EmitterStore& store, const EmitterInputs& in,
        std::vector<std::pair<size_t, EmitterFallback>>* fb = nullptr,
        bool detached_unseen = false, uint32_t severed = 0) {
        std::vector<EmitterLight> out;
        std::vector<std::pair<size_t, EmitterFallback>> f;
        render_feed_emitter_lights(w.m, w.dark, store,
                                   {{ship, id, detached_unseen, severed}}, in,
                                   out, f);
        if (fb) *fb = f;
        return out;
    }
};

}  // namespace

// Mark's ruling 2026-11-13: an emitter whose subsystem (or its parent
// system) is unpowered is off, like a destroyed one.
TEST(render_feed, EmitterOfflineIsOff) {
    EmitWorld g;
    const int64_t sys = g.w.sub(0), bank = g.w.sub(0);
    g.w.m.set_ref(bank, Field::_parent_subsystem, sys);
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.emitters = {g.point(bank)};
    store.set(g.id, reg);
    ASSERT_EQ(g.frame(store, g.inputs()).size(), 1u);
    g.w.m.set_f(sys, Field::_power_percentage_wanted, 0.0);
    EXPECT_TRUE(g.frame(store, g.inputs()).empty());
    g.w.m.set_f(sys, Field::_power_percentage_wanted, 0.25);
    ASSERT_EQ(g.frame(store, g.inputs()).size(), 1u);
    g.w.m.set_i(bank, Field::_radiation_out, 1);
    EXPECT_TRUE(g.frame(store, g.inputs()).empty());
}

// subsystem_glow.impulse_gain, recorded from the Python (float.hex).
TEST(render_feed, EmitterImpulseGainMatchesPython) {
    struct Case {
        double frac, now, want;
    };
    const Case cases[] = {
        {0.0, 0.0, 0x1.0000000000000p+0},
        {0.5, 1.25, 0x1.0000000000000p+1},
        {1.0, 647.6655, 0x1.97460d3ee1042p+1},
        {0.25, 1071.764, 0x1.72281f0b9cedfp+0},
        {2.0, 74.9913, 0x1.7ebd9b22a1068p+1},
        {-1.0, 3.0, 0x1.0000000000000p+0},
        {0.75, 139.7108, 0x1.2813de850b6d5p+1},
    };
    for (const Case& c : cases)
        EXPECT_EQ(impulse_gain(c.frac, c.now, true), c.want)
            << c.frac << " " << c.now;
    EXPECT_EQ(impulse_gain(0.75, 139.7108, false), 1.0);
}

// The body-frame struct comes back as stored, tagged by row, with the
// health-gated intensity; a dark ship casts nothing and is still served.
TEST(render_feed, EmitterLightsShapesAndHealth) {
    EmitWorld g;
    const int64_t a = g.w.sub(0), b = g.w.sub(0), c = g.w.sub(0);
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.emitters = {g.point(a), g.cone(b), g.point(c, 3.0)};
    reg.emitters[2].phase = 1.7;
    store.set(g.id, reg);
    std::vector<std::pair<size_t, EmitterFallback>> fb;
    std::vector<EmitterLight> out = g.frame(store, g.inputs(), &fb);
    EXPECT_TRUE(fb.empty());
    ASSERT_EQ(out.size(), 3u);
    EXPECT_EQ(out[0].kind, EmitterSpec::Point);
    EXPECT_EQ(out[0].position, (Vec3{1.0, 2.0, 3.0}));
    EXPECT_EQ(out[0].intensity, 2.0);  // no eye: fade 1.0
    EXPECT_EQ(out[1].kind, EmitterSpec::Cone);
    EXPECT_EQ(out[1].direction, (Vec3{0.0, -1.0, 0.0}));
    EXPECT_EQ(out[1].spot_tan_y, 0.25);
    // Disabled: base x flicker(now, phase). Destroyed: off.
    g.w.m.set_f(c, Field::_condition, 10.0);
    g.w.m.set_f(b, Field::_condition, 0.0);
    g.w.m.set_i(b, Field::_destroyed, 1);
    out = g.frame(store, g.inputs(), &fb);
    ASSERT_EQ(out.size(), 2u);
    EXPECT_EQ(out[1].intensity, 3.0 * emitter_flicker(3.5, 1.7));
    // DisableGlowAlphaMaps: nothing, still answered here.
    g.w.dark.set(g.ship, true);
    out = g.frame(store, g.inputs(), &fb);
    EXPECT_TRUE(out.empty());
    EXPECT_TRUE(fb.empty());
}

// Impulse emitters brighten with the AI setpoint while healthy; warp
// emitters take the player's envelope, and only the player's.
TEST(render_feed, EmitterImpulseAndWarp) {
    EmitWorld g;
    const int64_t a = g.w.sub(0), b = g.w.sub(0);
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.emitters = {g.point(a), g.point(b)};
    reg.emitters[0].is_impulse = true;
    reg.emitters[1].is_warp = true;
    store.set(g.id, reg);
    g.w.m.set_floats(g.ship, Field::_speed_setpoint, {3.0, 0.0, 1.0, 0.0, 0.0});
    EmitterInputs in = g.inputs();
    in.player_warp = std::make_pair(0.5, 0.25);
    std::vector<EmitterLight> out = g.frame(store, in);  // not the player
    ASSERT_EQ(out.size(), 2u);
    EXPECT_EQ(out[0].intensity, 2.0 * impulse_gain(0.5, 3.5, true));
    EXPECT_EQ(out[1].intensity, 2.0);
    in.player_row = 0;
    out = g.frame(store, in);
    EXPECT_EQ(out[1].intensity, 0x1.d71865879ca43p+3 /
                                    impulse_gain(0.5, 3.5, true));
    EXPECT_EQ(out[1].intensity, 2.0 * glow_warp_gain(0.5, 0.25, 3.5));
    // A disabled impulse pod flickers without the throttle gain.
    g.w.m.set_f(a, Field::_condition, 10.0);
    out = g.frame(store, in);
    EXPECT_EQ(out[0].intensity, 2.0 * emitter_flicker(3.5, 0.0) * 1.0);
}

// The camera-distance gate, per ship: full inside the fade start, a
// smoothstep across the band, nothing past the cull.
TEST(render_feed, EmitterCameraFade) {
    EmitWorld g({80.0, 0.0, 0.0});
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.emitters = {g.point(g.w.sub(0))};
    store.set(g.id, reg);
    EmitterInputs in = g.inputs();
    in.eye = Vec3{0.0, 0.0, 0.0};
    std::vector<EmitterLight> out = g.frame(store, in);
    ASSERT_EQ(out.size(), 1u);
    const std::optional<double> fade =
        dyn_light_camera_fade(in.eye, in.fade_start, in.cull, {80.0, 0, 0});
    ASSERT_TRUE(fade.has_value());
    EXPECT_GT(*fade, 0.0);
    EXPECT_LT(*fade, 1.0);
    EXPECT_EQ(out[0].intensity, 2.0 * *fade);
    in.eye = Vec3{-10.0, 0.0, 0.0};  // 90 GU: culled
    std::vector<std::pair<size_t, EmitterFallback>> fb;
    EXPECT_TRUE(g.frame(store, in, &fb).empty());
    EXPECT_TRUE(fb.empty());
}

// An emitter on an articulated part rides its published pose; a detached
// part takes it off; an identity pose leaves it untouched.
TEST(render_feed, EmitterArticulation) {
    EmitWorld g;
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.rigged = true;
    reg.part_gen = g.w.m.part_gen();
    reg.emitters = {g.cone(g.w.sub(0)), g.point(g.w.sub(0))};
    reg.emitters[0].slot = 1;
    reg.emitters[1].slot = kEmitterNoPart;
    store.set(g.id, reg);
    PartPose ident;
    PartPose swing;  // 90 degrees about Z, then up 0.5
    const double r[9] = {0, -1, 0, 1, 0, 0, 0, 0, 1};
    std::copy(r, r + 9, swing.r);
    swing.t[2] = 0.5;
    swing.identity = false;
    g.w.m.set_part_poses(g.ship, {ident, swing});
    g.w.m.set_i(g.ship, Field::has_posed_parts, 1);
    std::vector<EmitterLight> out = g.frame(store, g.inputs());
    ASSERT_EQ(out.size(), 2u);
    EXPECT_EQ(out[0].position, (Vec3{-2.0, 1.0, 3.5}));
    EXPECT_EQ(out[0].direction, (Vec3{1.0, 0.0, 0.0}));
    EXPECT_EQ(out[0].up, (Vec3{0.0, 0.0, 1.0}));
    EXPECT_EQ(out[1].position, (Vec3{1.0, 2.0, 3.0}));
    // Unposed (flag 0): every part at its NIF pose.
    g.w.m.set_i(g.ship, Field::has_posed_parts, 0);
    out = g.frame(store, g.inputs());
    EXPECT_EQ(out[0].position, (Vec3{1.0, 2.0, 3.0}));
    // Detached: the light is gone.
    swing.detached = true;
    g.w.m.set_part_poses(g.ship, {ident, swing});
    g.w.m.set_i(g.ship, Field::has_posed_parts, 1);
    out = g.frame(store, g.inputs());
    ASSERT_EQ(out.size(), 1u);
    EXPECT_EQ(out[0].kind, EmitterSpec::Point);
}

// What the mirror cannot answer falls back per ship, whole: no light of it.
// The ship's set OUTSIDE the set manager, viewed from another set of its
// frame: Unanswerable (the Python body), as when the deleted table had no
// entry for it (Stage 11+12 Task A3 fix 1).
TEST(render_feed, EmitterSetOutsideTheManagerFallsBack) {
    EmitWorld g;
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.emitters = {g.point(g.w.sub(0))};
    store.set(g.id, reg);
    EmitterInputs in = g.inputs();
    in.view = g.w.m.register_row(Kind::Set);
    in_manager(g.w.m, in.view, 0, {0.0, 0.0, 0.0});
    std::vector<std::pair<size_t, EmitterFallback>> fb;
    EXPECT_EQ(g.frame(store, in, &fb).size(), 1u);  // in the manager: drawn
    EXPECT_TRUE(fb.empty());
    g.w.m.set_i(g.set, Field::set_in_manager, 0);
    EXPECT_TRUE(g.frame(store, in, &fb).empty());
    EXPECT_EQ(fb, (std::vector<std::pair<size_t, EmitterFallback>>{
                      {0, EmitterFallback::Unanswerable}}));
}

TEST(render_feed, EmitterFallsBack) {
    EmitWorld g;
    const int64_t a = g.w.sub(0);
    EmitterStore store;
    std::vector<std::pair<size_t, EmitterFallback>> fb;
    using F = EmitterFallback;
    using P = std::pair<size_t, F>;
    // Not registered, or registered for another ship.
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb).empty());
    EXPECT_EQ(fb, (std::vector<P>{{0, F::Unregistered}}));
    EmitterShip reg;
    reg.ship = g.ship + 1;
    reg.emitters = {g.point(a), g.point(g.w.sub(0))};
    store.set(g.id, reg);
    g.frame(store, g.inputs(), &fb);
    EXPECT_EQ(fb, (std::vector<P>{{0, F::Unregistered}}));
    reg.ship = g.ship;
    store.set(g.id, reg);
    // A severed structure part (labelled by Python), a gone subsystem, an
    // unanswerable impulse engine, a view whose frame is unresolved.
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb, false, 4u).empty());
    EXPECT_EQ(fb, (std::vector<P>{{0, F::Routine}}));
    g.w.m.set_floats(g.ship, Field::_speed_setpoint,
                     {0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb).empty());
    EXPECT_EQ(fb, (std::vector<P>{{0, F::Unanswerable}}));
    g.w.m.set_floats(g.ship, Field::_speed_setpoint, {1.0, 0.0, 1.0, 0.0, 0.0});
    g.w.m.unregister_row(a);
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb).empty());
    EXPECT_EQ(fb, (std::vector<P>{{0, F::Unanswerable}}));
    reg.emitters = {g.point(g.w.sub(0))};
    store.set(g.id, reg);
    // Viewed from a set whose frame is unresolved (the ship's own set needs
    // no frame: `set_a is set_b`).
    EmitterInputs in = g.inputs();
    in.view = g.w.m.register_row(Kind::Set);
    in_manager(g.w.m, in.view, kFrameUnresolved, {0.0, 0.0, 0.0});
    EXPECT_TRUE(g.frame(store, in, &fb).empty());
    EXPECT_EQ(fb, (std::vector<P>{{0, F::Unanswerable}}));
    // Another frame: nothing, answered.
    in_manager(g.w.m, in.view, 1, {0.0, 0.0, 0.0});
    EXPECT_TRUE(g.frame(store, in, &fb).empty());
    EXPECT_TRUE(fb.empty());
    EXPECT_EQ(g.frame(store, g.inputs(), &fb).size(), 1u);
    EXPECT_TRUE(fb.empty());
}

// The articulation questions the mirror cannot answer: a stale part
// generation, a detached part it cannot see (the caller's flag: unposed, or
// a part outside the table), posed parts on a ship registered unrigged.
TEST(render_feed, EmitterArticulationFallsBack) {
    EmitWorld g;
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.rigged = true;
    reg.part_gen = g.w.m.part_gen();
    reg.emitters = {g.point(g.w.sub(0))};
    reg.emitters[0].slot = 0;
    store.set(g.id, reg);
    std::vector<std::pair<size_t, EmitterFallback>> fb;
    EXPECT_EQ(g.frame(store, g.inputs(), &fb).size(), 1u);
    EXPECT_TRUE(fb.empty());
    // A light's part detached where the table cannot show it.
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb, true).empty());
    EXPECT_EQ(fb.size(), 1u);
    // A named part outside the table: unchanged (not detached).
    reg.emitters[0].slot = kEmitterUnlistedPart;
    store.set(g.id, reg);
    EXPECT_EQ(g.frame(store, g.inputs(), &fb).size(), 1u);
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb, true).empty());
    EXPECT_EQ(fb.size(), 1u);
    // A stale generation.
    reg.emitters[0].slot = 0;
    store.set(g.id, reg);
    g.w.m.set_part_gen(g.w.m.part_gen() + 1);
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb).empty());
    EXPECT_EQ(fb.size(), 1u);
    // Registered unrigged, now posed: its names changed under it.
    reg.rigged = false;
    reg.emitters[0].slot = kEmitterNoPart;
    store.set(g.id, reg);
    EXPECT_EQ(g.frame(store, g.inputs(), &fb).size(), 1u);
    g.w.m.set_i(g.ship, Field::has_posed_parts, 1);
    EXPECT_TRUE(g.frame(store, g.inputs(), &fb).empty());
    EXPECT_EQ(fb.size(), 1u);
}

// The store forgets an instance, a ship row, an emitter's subsystem row.
TEST(render_feed, EmitterStoreForgets) {
    EmitWorld g;
    const int64_t a = g.w.sub(0), b = g.w.sub(0);
    EmitterStore store;
    EmitterShip reg;
    reg.ship = g.ship;
    reg.emitters = {g.point(a)};
    store.set({1, 1}, reg);
    reg.emitters = {g.point(b)};
    store.set({2, 1}, reg);
    store.set({3, 1}, reg);
    EXPECT_EQ(store.size(), 3u);
    store.forget({1, 1});
    EXPECT_EQ(store.size(), 2u);
    EXPECT_EQ(store.find({1, 1}), nullptr);
    EXPECT_EQ(store.find({2, 2}), nullptr);  // another generation
    store.forget_handle(b);
    EXPECT_EQ(store.size(), 0u);
    store.set({1, 1}, reg);
    store.forget_handle(g.ship);
    EXPECT_EQ(store.size(), 0u);
    store.set({1, 1}, reg);
    store.clear();
    EXPECT_EQ(store.size(), 0u);
}
