// The native beam descriptor feed (beam_feed.h) on hand-built mirror rows:
// the order, `or` defaults, frame shifts, endpoint tiers and counted skips
// (there is no Python copy). Over real instances, the feed is checked
// against the render goldens recorded from the deleted Python builders
// (tests/host/test_native_beam_feed.py).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <vector>

#include "dauntless/combat/beam_feed.h"
#include "dauntless/combat/beam_geometry.h"
#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/py_math.h"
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

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kMut = 3.0, kPhaserB = 0.6, kTractorB = 0.5,
                 kTractorEnd = 1.25;

// The trace host: instance {1, 1} sits at `at` and its trace returns `hit`
// (instance-relative, as the binding's), any other id is stale.
struct FakeHost {
    Vec3 at{0.0, 0.0, 0.0};
    std::optional<TraceHit> hit;
    int calls = 0;
    // The last trace's arguments, as the binding receives them.
    float origin[3] = {0.0f, 0.0f, 0.0f};
    float max_dist = 0.0f;
    TraceHooks hooks() {
        TraceHooks h;
        h.translation = [this](InstanceId id) -> std::optional<Vec3> {
            if (id.index != 1 || id.generation != 1) return std::nullopt;
            return at;
        };
        h.trace = [this](InstanceId id, const float* o, const float*,
                         float md) -> std::optional<TraceHit> {
            ++calls;
            origin[0] = o[0];
            origin[1] = o[1];
            origin[2] = o[2];
            max_dist = md;
            if (id.index != 1 || id.generation != 1)
                throw StaleInstance("ray_trace_mesh: invalid InstanceId");
            return hit;
        };
        return h;
    }
};

struct World {
    TransformStore store;
    Mirror m{store};
    FakeHost host;
    int64_t set = -1;  // the viewed set, frame 1 at the origin
    int64_t next_id = 1;
    BeamFeedCtx ctx;

    World() {
        m.set_global_f(Global::SHIELD_ELLIPSOID_AXIS_SCALE, std::sqrt(3.0));
        set = add_set(1, {0.0, 0.0, 0.0});
        ctx.view = set;
        ctx.width_mutator = kMut;
        ctx.phaser_brightness = kPhaserB;
        ctx.tractor_brightness = kTractorB;
        ctx.tractor_end_width_scale = kTractorEnd;
    }
    int64_t add_set(int64_t frame_id, Vec3 anchor) {
        const int64_t s = m.register_row(Kind::Set);
        in_manager(m, s, frame_id, anchor);  // its row's frame
        return s;
    }
    // A ShipClass in `in_set` (the viewed set by default), no shields.
    int64_t ship(double x, double y, double z, int64_t in_set = -1) {
        auto [i, g] = store.alloc();
        store.set_position(i, g, x, y, z);
        const int64_t h = m.register_row(Kind::Object, i, g, next_id++);
        m.set_i(h, Field::is_ship_class, 1);
        m.set_i(h, Field::is_damageable, 1);
        m.set_ref(h, Field::_containing_set, in_set == -1 ? set : in_set);
        m.set_f(h, Field::o_radius, 5.0);
        m.set_f(h, Field::_scale, 1.0);
        return h;
    }
    int64_t system(int64_t ship_h, bool tractor = false) {
        const int64_t s = m.register_row(Kind::Subsystem);
        m.set_ref(s, Field::_parent_ship, ship_h);
        m.set_ref(ship_h,
                  tractor ? Field::_tractor_beam_system : Field::_phaser_system,
                  s);
        return s;
    }
    // A point emitter (Length 0) at the ship's origin, aimed at `target`,
    // with every beam visual set to a non-default value.
    int64_t bank(int64_t sys, int64_t target, bool firing = true,
                 double width = 0.4) {
        const int64_t b = m.register_row(Kind::Subsystem);
        m.set_ref(b, Field::_parent_subsystem, sys);
        m.set_fv(b, Field::_position, {0.0, 0.0, 0.0});
        m.set_fv(b, Field::_direction, {0.0, 1.0, 0.0});
        m.set_fv(b, Field::_up, {0.0, 0.0, 1.0});
        m.set_fv(b, Field::_right, {1.0, 0.0, 0.0});
        m.set_f(b, Field::_length, 0.0);
        m.set_i(b, Field::_firing, firing ? 1 : 0);
        m.set_ref(b, Field::_target, target);
        m.set_f(b, Field::_length_texture_tile_per_unit, 0.1);
        m.set_f(b, Field::_phaser_width, width);
        m.set_f(b, Field::_main_radius, 0.2);
        m.set_f(b, Field::_core_scale, 0.65);
        m.set_f(b, Field::_taper_radius, 0.03);
        m.set_f(b, Field::_taper_ratio, 0.4);
        m.set_f(b, Field::_taper_min_length, 7.0);
        m.set_f(b, Field::_taper_max_length, 40.0);
        m.set_f(b, Field::_perimeter_tile, 2.0);
        m.set_f(b, Field::_texture_speed, 0.5);
        m.set_i(b, Field::_num_sides, 8);
        m.set_fv(b, Field::_outer_shell_color, {1.0, 0.5, 0.25, 0.9});
        m.set_fv(b, Field::_inner_core_color, {0.2, 0.4, 0.6, 1.0});
        auto kids = m.get_ids(sys, Field::_children);
        kids.push_back(b);
        m.set_ids(sys, Field::_children, kids);
        return b;
    }
    // Live shields on `target`, with a unit hull box (bubble radius sqrt 3).
    void shields(int64_t target) {
        const int64_t sh = m.register_row(Kind::Subsystem);
        m.set_ref(target, Field::_shield_subsystem, sh);
        m.set_floats(sh, Field::_max_shields, {1.0});  // has_shields: sum > 0
        m.set_i(sh, Field::_is_on, 1);
        m.set_fv(target, Field::_shield_hull_box_center, {0.0, 0.0, 0.0});
        m.set_fv(target, Field::_shield_hull_box_half, {1.0, 1.0, 1.0});
        m.set_i(target, Field::hull_box_set, 1);
    }

    std::vector<BeamOut> phasers, tractors;
    BeamSkips skips{};
    void run(const std::vector<int64_t>& ships) {
        ctx.hooks = host.hooks();
        build_beam_feed(m, ships, ctx, phasers, tractors, skips);
    }
    int64_t skipped(BeamSkip w) const {
        return skips[static_cast<size_t>(w)];
    }
    int64_t total_skipped() const {
        int64_t n = 0;
        for (const int64_t k : skips) n += k;
        return n;
    }
};

bool same(const BeamOut& a, const BeamOut& b) {
    return a.emitter == b.emitter && a.target == b.target &&
           a.color == b.color && a.width == b.width &&
           a.u_tiles == b.u_tiles && a.num_sides == b.num_sides &&
           a.taper_radius == b.taper_radius &&
           a.taper_ratio == b.taper_ratio &&
           a.taper_min_length == b.taper_min_length &&
           a.taper_max_length == b.taper_max_length &&
           a.perimeter_tile == b.perimeter_tile &&
           a.texture_speed == b.texture_speed &&
           a.end_width_scale == b.end_width_scale;
}

bool same(const std::vector<BeamOut>& a, const std::vector<BeamOut>& b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i)
        if (!same(a[i], b[i])) return false;
    return true;
}

// A ship at the origin firing one bank at a ship 50 GU ahead (+y).
struct Scene {
    int64_t ship, sys, target, bank;
};
Scene scene(World& w) {
    Scene s;
    s.ship = w.ship(0.0, 0.0, 0.0);
    s.sys = w.system(s.ship);
    s.target = w.ship(0.0, 50.0, 0.0);
    s.bank = w.bank(s.sys, s.target);
    return s;
}

}  // namespace

TEST(BeamFeed, OnePhaserBankYieldsOuterThenInner) {
    World w;
    const Scene s = scene(w);
    w.run({s.ship, s.target});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_TRUE(w.tractors.empty());
    const BeamOut& o = w.phasers[0];
    const BeamOut& i = w.phasers[1];
    EXPECT_EQ(o.emitter, (Vec3{0.0, 0.0, 0.0}));
    EXPECT_EQ(o.target, (Vec3{0.0, 50.0, 0.0}));
    EXPECT_EQ(o.width, 0.4 * kMut);
    EXPECT_EQ(i.width, 0.2 * 0.65 * kMut);  // (main * core) * mut
    // The grouping is pinned: these values round differently the other way.
    ASSERT_NE(0.2 * 0.65 * kMut, 0.2 * (0.65 * kMut));
    EXPECT_EQ(o.color, (std::array<double, 4>{1.0 * kPhaserB, 0.5 * kPhaserB,
                                              0.25 * kPhaserB, 0.9}));
    EXPECT_EQ(i.color, (std::array<double, 4>{0.2 * kPhaserB, 0.4 * kPhaserB,
                                              0.6 * kPhaserB, 0.35}));
    for (const BeamOut* d : {&o, &i}) {
        EXPECT_EQ(d->u_tiles, py_max(1.0, 50.0 * 0.1));
        EXPECT_EQ(d->num_sides, 8);
        EXPECT_EQ(d->taper_radius, 0.03 * kMut);
        EXPECT_EQ(d->taper_ratio, 0.4);
        EXPECT_EQ(d->taper_min_length, 7.0);
        EXPECT_EQ(d->taper_max_length, 40.0);
        EXPECT_EQ(d->perimeter_tile, 2.0);
        EXPECT_EQ(d->texture_speed, 0.5);
        EXPECT_EQ(d->end_width_scale, 1.0);
    }
}

TEST(BeamFeed, PhasersBeforeTractorsInShipThenBankOrder) {
    World w;
    const int64_t a = w.ship(0.0, 0.0, 0.0);
    const int64_t b = w.ship(10.0, 0.0, 0.0);
    const int64_t t = w.ship(0.0, 50.0, 0.0);
    const int64_t pa = w.system(a);
    w.bank(pa, t, true, 1.0);
    w.bank(pa, t, false, 2.0);  // not firing: skipped
    w.bank(pa, t, true, 3.0);
    const int64_t ta = w.system(a, /*tractor=*/true);
    w.bank(ta, t, true, 4.0);
    const int64_t pb = w.system(b);
    w.bank(pb, t, true, 5.0);
    w.run({a, b, t});
    ASSERT_EQ(w.phasers.size(), 6u);
    const double want[] = {1.0, 3.0, 5.0};
    for (int k = 0; k < 3; ++k) {
        EXPECT_EQ(w.phasers[2 * k].width, want[k] * kMut) << k;
        EXPECT_EQ(w.phasers[2 * k + 1].width, 0.2 * 0.65 * kMut) << k;
    }
    EXPECT_EQ(w.phasers[4].emitter, (Vec3{10.0, 0.0, 0.0}));
    ASSERT_EQ(w.tractors.size(), 2u);
    EXPECT_EQ(w.tractors[0].width, 4.0 * kMut);
}

TEST(BeamFeed, TractorPairCarriesEndWidthScale) {
    World w;
    const int64_t ship = w.ship(0.0, 0.0, 0.0);
    const int64_t t = w.ship(0.0, 50.0, 0.0);
    w.bank(w.system(ship, /*tractor=*/true), t);
    w.run({ship, t});
    EXPECT_TRUE(w.phasers.empty());
    ASSERT_EQ(w.tractors.size(), 2u);
    for (const BeamOut& d : w.tractors) EXPECT_EQ(d.end_width_scale, kTractorEnd);
    EXPECT_EQ(w.tractors[0].color,
              (std::array<double, 4>{1.0 * kTractorB, 0.5 * kTractorB,
                                     0.25 * kTractorB, 0.9}));
    EXPECT_EQ(w.tractors[1].color,
              (std::array<double, 4>{0.2 * kTractorB, 0.4 * kTractorB,
                                     0.6 * kTractorB, 0.35}));
}

TEST(BeamFeed, OrDefaultsMatchPython) {
    World w;
    const Scene s = scene(w);
    // `x or d`: -0.0 and 0.0 are falsy, NaN is truthy.
    w.m.set_f(s.bank, Field::_core_scale, -0.0);
    w.m.set_f(s.bank, Field::_taper_ratio, kNan);
    // int(6.7) == 6 happens in the push (NativeField(int)); 6 is kept.
    w.m.set_i(s.bank, Field::_num_sides, 6);
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.phasers[1].width, 0.2 * 0.5 * kMut);
    EXPECT_TRUE(std::isnan(w.phasers[0].taper_ratio));
    EXPECT_EQ(w.phasers[0].num_sides, 6);

    // Every visual zero: each `or` default.
    for (const Field f :
         {Field::_phaser_width, Field::_main_radius, Field::_core_scale,
          Field::_taper_radius, Field::_taper_ratio, Field::_taper_min_length,
          Field::_taper_max_length, Field::_perimeter_tile,
          Field::_texture_speed})
        w.m.set_f(s.bank, f, 0.0);
    w.m.set_i(s.bank, Field::_num_sides, 0);
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    const BeamOut& o = w.phasers[0];
    EXPECT_EQ(o.width, 0.30 * kMut);
    EXPECT_EQ(w.phasers[1].width, 0.15 * 0.50 * kMut);
    EXPECT_EQ(o.num_sides, 6);
    EXPECT_EQ(o.taper_radius, 0.01 * kMut);
    EXPECT_EQ(o.taper_ratio, 0.25);
    EXPECT_EQ(o.taper_min_length, 5.0);
    EXPECT_EQ(o.taper_max_length, 30.0);
    EXPECT_EQ(o.perimeter_tile, 1.0);
    EXPECT_EQ(o.texture_speed, 0.0);
}

TEST(BeamFeed, ZeroShiftKeepsNegativeZero) {
    World w;
    // A -0.0 mount: R . (-0, -0, -0) is -0 per axis and -0 + -0 stays -0.
    const int64_t ship = w.ship(-0.0, 0.0, 0.0);
    const int64_t t = w.ship(-0.0, 50.0, 0.0);
    const int64_t b = w.bank(w.system(ship), t);
    w.m.set_fv(b, Field::_position, {-0.0, -0.0, -0.0});
    w.run({ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_TRUE(std::signbit(w.phasers[0].emitter[0]));
    EXPECT_TRUE(std::signbit(w.phasers[0].target[0]));
    // An explicit -0.0 origin is still `== _ZERO`: untouched.
    w.ctx.origin = {-0.0, 0.0, -0.0};
    w.run({ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_TRUE(std::signbit(w.phasers[0].emitter[0]));
}

TEST(BeamFeed, RenderOriginIsSubtracted) {
    World w;
    const Scene s = scene(w);
    w.ctx.origin = {10.0, 20.0, 30.0};
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    for (const BeamOut& d : w.phasers) {
        EXPECT_EQ(d.emitter, (Vec3{-10.0, -20.0, -30.0}));
        EXPECT_EQ(d.target, (Vec3{-10.0, 30.0, -30.0}));
    }
}

TEST(BeamFeed, CrossRegionPairMeetsInTheTargetsSet) {
    World w;
    // Three regions of one system (frame 7): the ship's at 0, the target's
    // at +1000 x, the viewed one at +200 x.
    const int64_t s1 = w.add_set(7, {0.0, 0.0, 0.0});
    const int64_t s2 = w.add_set(7, {1000.0, 0.0, 0.0});
    const int64_t s3 = w.add_set(7, {200.0, 0.0, 0.0});
    w.ctx.view = s3;
    const int64_t ship = w.ship(0.0, 0.0, 0.0, s1);
    const int64_t t = w.ship(-990.0, 50.0, 0.0, s2);  // (10, 50, 0) in s1
    w.bank(w.system(ship), t);
    w.run({ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    const BeamOut& o = w.phasers[0];
    // The emitter from s1 into s3: 0 - 200; the target from s2: 1000 - 200.
    EXPECT_EQ(o.emitter, (Vec3{-200.0, 0.0, 0.0}));
    EXPECT_EQ(o.target, (Vec3{-190.0, 50.0, 0.0}));
    // The length is measured in the target's set: (10, 50, 0).
    EXPECT_EQ(o.u_tiles, py_max(1.0, py_pow(10.0 * 10.0 + 50.0 * 50.0, 0.5) * 0.1));
}

TEST(BeamFeed, OtherFrameTargetDrawsNothing) {
    World w;
    const int64_t other = w.add_set(2, {0.0, 0.0, 0.0});
    const int64_t ship = w.ship(0.0, 0.0, 0.0);
    const int64_t t = w.ship(0.0, 50.0, 0.0, other);
    w.bank(w.system(ship), t);
    w.bank(w.system(ship, true), t);
    // A lock the mirror cannot name makes the aim point throw: the None
    // to_ship returns [] BEFORE the aim point, so nothing throws here.
    w.m.set_ref(ship, Field::_target_subsystem, kRefUnrepresentable);
    w.run({ship});
    EXPECT_TRUE(w.phasers.empty());
    EXPECT_TRUE(w.tractors.empty());
    EXPECT_EQ(w.total_skipped(), 0);
    // Same frame: the aim point is reached, and refuses: both pairs are
    // skipped, counted as geometry.
    w.m.set_ref(t, Field::_containing_set, w.set);
    w.run({ship});
    EXPECT_TRUE(w.phasers.empty());
    EXPECT_TRUE(w.tractors.empty());
    EXPECT_EQ(w.skipped(BeamSkip::Geometry), 2);
    EXPECT_EQ(w.total_skipped(), 2);
}

TEST(BeamFeed, ShipOutOfViewDrawsNothing) {
    World w;
    const Scene s = scene(w);
    w.ctx.view = w.add_set(2, {0.0, 0.0, 0.0});  // another frame viewed
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
    w.ctx.view = -1;  // nothing viewed
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
    // A ship in no set is in no frame.
    w.ctx.view = w.set;
    w.m.set_ref(s.ship, Field::_containing_set, -1);
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
}

TEST(BeamFeed, NoTargetDrawsNothing) {
    World w;
    const Scene s = scene(w);
    w.m.set_ref(s.bank, Field::_target, -1);
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
}

TEST(BeamFeed, ShieldsUpEndsOnTheBubble) {
    World w;
    const Scene s = scene(w);
    w.shields(s.target);
    w.host.hit = TraceHit{{0.0f, -1.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 49.0f};
    w.host.at = {0.0, 50.0, 0.0};
    w.ctx.iids[s.target] = K2Context::Iid{false, {1, 1}};
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    const auto entry = shield_bubble_entry(w.m, s.target, {0.0, 0.0, 0.0},
                                           {0.0, 1.0, 0.0}, 50.0 * 1.5);
    ASSERT_TRUE(entry.has_value());
    EXPECT_EQ(w.phasers[0].target, *entry);
    EXPECT_EQ(w.host.calls, 0);  // the bubble stops it before the trace
    EXPECT_EQ(w.phasers[0].u_tiles, py_max(1.0, (*entry)[1] * 0.1));
}

TEST(BeamFeed, ShieldsDownEndsOnTheHullTrace) {
    World w;
    const Scene s = scene(w);
    // Instance-relative hit 2 GU short of the target's centre.
    w.host.at = {0.0, 50.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 48.0f};
    w.ctx.iids[s.target] = K2Context::Iid{false, {1, 1}};
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.host.calls, 1);
    EXPECT_EQ(w.phasers[0].target, (Vec3{0.0, 48.0, 0.0}));
    EXPECT_EQ(w.phasers[1].target, (Vec3{0.0, 48.0, 0.0}));
    // A trace miss: the bounding sphere (radius 5) entry.
    w.host.hit.reset();
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    const SphereEntry e = ray_sphere_entry({0.0, 0.0, 0.0}, {0.0, 1.0, 0.0},
                                           50.0 * 1.5, {0.0, 50.0, 0.0}, 5.0);
    ASSERT_EQ(e.kind, SphereEntry::Kind::Point);
    EXPECT_EQ(w.phasers[0].target, e.point);
    EXPECT_NEAR(e.point[1], 45.0, 1e-9);
}

TEST(BeamFeed, HullTraceShiftsIntoTheViewAndBack) {
    World w;
    // One frame (7): the ship's region at 0, the target's at +1000 x, the
    // viewed one at +200 x. view_offset(target's set) = 1000 - 200 = 800;
    // the ship's set would give -200.
    const int64_t sa = w.add_set(7, {0.0, 0.0, 0.0});
    const int64_t sb = w.add_set(7, {1000.0, 0.0, 0.0});
    const int64_t sv = w.add_set(7, {200.0, 0.0, 0.0});
    w.ctx.view = sv;
    const int64_t ship = w.ship(0.0, 0.0, 0.0, sa);
    const int64_t t = w.ship(-990.0, 50.0, 0.0, sb);
    w.bank(w.system(ship), t);
    // The target's instance in VIEW space: (-990 + 800, 50, 0).
    w.host.at = {-190.0, 50.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 48.0f};
    w.ctx.iids[t] = K2Context::Iid{false, {1, 1}};
    w.run({ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    ASSERT_EQ(w.host.calls, 1);
    // emitter_t (-1000, 0, 0) in the target's set, +800 into the view
    // (-200, 0, 0), minus the instance translation: (-10, -50, 0).
    EXPECT_EQ(w.host.origin[0], -10.0f);
    EXPECT_EQ(w.host.origin[1], -50.0f);
    EXPECT_EQ(w.host.origin[2], 0.0f);
    // max_dist = raw_length * 1.5, narrowed as pybind narrows it.
    const double raw = py_pow(10.0 * 10.0 + 50.0 * 50.0, 0.5);
    EXPECT_EQ(w.host.max_dist, narrow_like_pybind(raw * 1.5));
    // The hit (-190, 48, 0) in view, -800 back into the target's set
    // (-990, 48, 0), then +800 into the view (the pair in view). Not
    // shifting back would draw it at (610, 48, 0).
    EXPECT_EQ(w.phasers[0].target, (Vec3{-190.0, 48.0, 0.0}));
    EXPECT_EQ(w.phasers[0].emitter, (Vec3{-200.0, 0.0, 0.0}));
    // The length is the target's set's: (10, 48, 0) from emitter_t.
    EXPECT_EQ(w.phasers[0].u_tiles,
              py_max(1.0, py_pow(10.0 * 10.0 + 48.0 * 48.0, 0.5) * 0.1));
}

TEST(BeamFeed, HullTraceMaxDistIsRawLengthTimesOnePointFive) {
    World w;
    const Scene s = scene(w);
    w.host.at = {0.0, 50.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 48.0f};
    w.ctx.iids[s.target] = K2Context::Iid{false, {1, 1}};
    w.run({s.ship});
    ASSERT_EQ(w.host.calls, 1);
    EXPECT_EQ(w.host.max_dist, narrow_like_pybind(50.0 * 1.5));
    // Same set as the view: no shift, so the origin is (0,0,0) - at.
    EXPECT_EQ(w.host.origin[1], -50.0f);
}

TEST(BeamFeed, BadIidTakesTheSphereTierWithoutATrace) {
    World w;
    const Scene s = scene(w);
    w.host.at = {0.0, 50.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 48.0f};
    // Not an InstanceId: host_io raises inside _resolve_hit_point's try.
    w.ctx.iids[s.target] = K2Context::Iid{true, {1, 1}};
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.host.calls, 0);
    const SphereEntry e = ray_sphere_entry({0.0, 0.0, 0.0}, {0.0, 1.0, 0.0},
                                           50.0 * 1.5, {0.0, 50.0, 0.0}, 5.0);
    ASSERT_EQ(e.kind, SphereEntry::Kind::Point);
    EXPECT_EQ(w.phasers[0].target, e.point);
}

TEST(BeamFeed, CrossRegionStripBankAimsAtTheShiftedTarget) {
    World w;
    const int64_t sa = w.add_set(7, {0.0, 0.0, 0.0});
    const int64_t sb = w.add_set(7, {1000.0, 0.0, 0.0});
    w.ctx.view = sa;
    const int64_t ship = w.ship(0.0, 0.0, 0.0, sa);
    const int64_t t = w.ship(-990.0, 50.0, 0.0, sb);  // (10, 50, 0) in sa
    const int64_t b = w.bank(w.system(ship), t);
    w.m.set_f(b, Field::_length, 2.0);
    w.m.set_f(b, Field::_arc_width_lo, -3.0);
    w.m.set_f(b, Field::_arc_width_hi, 3.0);
    // The strip point for the target in the SHIP's coordinates ...
    const Vec3 want = strip_emit_position(w.m, b, {10.0, 50.0, 0.0}, false);
    // ... which the unshifted target-local point would not give.
    ASSERT_NE(want, strip_emit_position(w.m, b, {-990.0, 50.0, 0.0}, false));
    w.run({ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.phasers[0].emitter, want);  // view == the ship's set
    EXPECT_EQ(w.phasers[0].target, (Vec3{10.0, 50.0, 0.0}));
}

TEST(BeamFeed, NoInstanceEndsOnTheAimPoint) {
    World w;
    const Scene s = scene(w);
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 48.0f};
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.host.calls, 0);
    EXPECT_EQ(w.phasers[0].target, (Vec3{0.0, 50.0, 0.0}));
}

TEST(BeamFeed, UTilesIsAtLeastOne) {
    World w;
    const Scene s = scene(w);
    w.m.set_f(s.bank, Field::_length_texture_tile_per_unit, 0.0);
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.phasers[0].u_tiles, 1.0);
    w.m.set_f(s.bank, Field::_length_texture_tile_per_unit, 0.001);
    w.run({s.ship});
    EXPECT_EQ(w.phasers[0].u_tiles, 1.0);  // max(1.0, 0.05)
    w.m.set_f(s.bank, Field::_length_texture_tile_per_unit, kNan);
    w.run({s.ship});
    EXPECT_EQ(w.phasers[0].u_tiles, 1.0);  // NaN > 0 is False
    // A tiny length (no aim unit): the target point, max(1.0, ~0).
    w.m.set_f(s.bank, Field::_length_texture_tile_per_unit, 2.0);
    const auto* row = w.m.object(s.target);
    w.store.set_position(static_cast<uint32_t>(row->xform_index),
                         static_cast<uint32_t>(row->xform_gen), 0.0, 1e-7, 0.0);
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.phasers[0].u_tiles, 1.0);
    EXPECT_EQ(w.phasers[0].target, (Vec3{0.0, 1e-7, 0.0}));
}

TEST(BeamFeed, UnresolvedFrameSkipsTheShip) {
    World w;
    const Scene s = scene(w);
    // A set whose frame_of raised at its door (the row's frame unresolved).
    const int64_t unresolved = w.m.register_row(Kind::Set);
    in_manager(w.m, unresolved, kFrameUnresolved, {0.0, 0.0, 0.0});
    w.m.set_ref(s.ship, Field::_containing_set, unresolved);
    w.m.set_ref(s.target, Field::_containing_set, unresolved);
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
    EXPECT_EQ(w.skipped(BeamSkip::Frames), 1);
    EXPECT_EQ(w.total_skipped(), 1);
}

// A set OUTSIDE the set manager (set_in_manager 0), though in the view's
// frame (frames.py would place it): skipped, as the deleted table (built
// from the manager's sets) had no entry for it (Stage 11+12 Task A3 fix 1).
TEST(BeamFeed, SetOutsideTheManagerSkipsTheShip) {
    World w;
    const Scene s = scene(w);
    const int64_t outside = w.add_set(1, {50.0, 0.0, 0.0});
    w.m.set_i(outside, Field::set_in_manager, 0);
    w.m.set_ref(s.ship, Field::_containing_set, outside);
    w.m.set_ref(s.target, Field::_containing_set, outside);
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
    EXPECT_EQ(w.skipped(BeamSkip::Frames), 1);
    EXPECT_EQ(w.total_skipped(), 1);
}

TEST(BeamFeed, UnsetColourSkipsThePair) {
    World w;
    const Scene s = scene(w);
    w.m.set_fv(s.bank, Field::_inner_core_color, {});
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
    EXPECT_EQ(w.skipped(BeamSkip::ColourUnset), 1);
    w.m.set_fv(s.bank, Field::_inner_core_color, {0.2, 0.4, 0.6, 1.0});
    w.m.set_fv(s.bank, Field::_outer_shell_color, {});
    w.run({s.ship});
    EXPECT_TRUE(w.phasers.empty());
    EXPECT_EQ(w.skipped(BeamSkip::ColourUnset), 1);
    EXPECT_EQ(w.total_skipped(), 1);  // reset per build
}

TEST(BeamFeed, NoRowShipIsSkippedInEachList) {
    World w;
    const Scene s = scene(w);
    w.run({s.ship, -1});
    EXPECT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.skipped(BeamSkip::ShipRow), 2);  // the phaser and tractor walks
    // ...and, as a blocker candidate, the rowless ship needs Python: the
    // drawn pair counts one "blocker" (and ends on its target).
    EXPECT_EQ(w.skipped(BeamSkip::Blocker), 1);
    EXPECT_EQ(w.phasers[0].target, (Vec3{0.0, 50.0, 0.0}));
    EXPECT_EQ(w.total_skipped(), 3);
}

TEST(BeamFeed, SkipReasonsHaveNames) {
    const char* want[] = {"ship_row",   "not_ship_class", "target_row",
                          "containing_set", "frames",     "part_stale",
                          "mount_unknown",  "colour_unset", "shields",
                          "geometry",   "error",          "blocker"};
    ASSERT_EQ(std::size(want), static_cast<size_t>(BeamSkip::kCount));
    for (size_t i = 0; i < std::size(want); ++i)
        EXPECT_STREQ(beam_skip_name(static_cast<BeamSkip>(i)), want[i]);
}

// combat.shields_block on an object whose GetShields is TGObject's stub (a
// plain DamageableObject: is_ship_class 0): the stub
// is truthy, so are HasShields() and IsOn(), and IsDisabled() is truthy
// too -- False. The beam then ends where _resolve_hit_point puts it, the
// hull trace here, exactly as for an unshielded ship.
TEST(BeamFeed, NonShipTargetIsUnshieldedAndEndsOnTheHullTrace) {
    World w;
    const Scene s = scene(w);
    w.m.set_i(s.target, Field::is_ship_class, 0);
    // A hull box and live-looking shield fields the stub never reaches.
    w.shields(s.target);
    // The K2 kernel's predicate still hands such a target back.
    EXPECT_THROW(shields_block(w.m, s.target, false, -1),
                 std::invalid_argument);
    w.host.at = {0.0, 50.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 48.0f};
    w.ctx.iids[s.target] = K2Context::Iid{false, {1, 1}};
    w.bank(w.system(s.ship, /*tractor=*/true), s.target);
    w.run({s.ship});
    EXPECT_EQ(w.total_skipped(), 0);
    ASSERT_EQ(w.phasers.size(), 2u);
    ASSERT_EQ(w.tractors.size(), 2u);
    EXPECT_EQ(w.host.calls, 2);
    for (const auto* v : {&w.phasers, &w.tractors})
        for (const BeamOut& d : *v) EXPECT_EQ(d.target, (Vec3{0.0, 48.0, 0.0}));
    // No instance: the aim point (the object's centre).
    w.ctx.iids.clear();
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.phasers[0].target, (Vec3{0.0, 50.0, 0.0}));
    // The dev cheat is never reached: the stub's IsDisabled answers first.
    w.ctx.npc_shields_off = true;
    w.run({s.ship});
    ASSERT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.total_skipped(), 0);
}

// A non-ShipClass target never blocks by shields and is never skipped for
// them: GetShields is ShipClass's alone, so no class has a real one the
// mirror cannot answer (Stage 3e: before it, a non-ShipClass with a real
// GetShields was skipped, counted "shields"; the key stays, reading 0).
TEST(BeamFeed, NonShipTargetIsNeverSkippedForShields) {
    World w;
    const Scene s = scene(w);
    w.m.set_i(s.target, Field::is_ship_class, 0);
    w.shields(s.target);  // live-looking fields the stub never reaches
    w.run({s.ship});
    EXPECT_EQ(w.phasers.size(), 2u);
    EXPECT_EQ(w.skipped(BeamSkip::Shields), 0);
    EXPECT_EQ(w.total_skipped(), 0);
}

// Every skip reason the feed can meet on hand-built rows: three shooters
// (A, B, C) fire one bank each at T; only B is broken, so the frame is A's
// and C's pairs exactly as drawn without the break, and the one reason is
// counted. ("error" -- an exception that is not an invalid_argument -- has no
// mirror state that raises it.) Where B is broken AS A BLOCKER CANDIDATE too
// (no row, not a ShipClass, an unnamed set: beam_block.h, NeedPython), A's
// and C's banks each count one "blocker" and are still drawn, unblocked.
TEST(BeamFeed, SkippedItemDropsOnlyItself) {
    struct Case {
        const char* name;
        BeamSkip why;
        int64_t count;
        int64_t blocker;  // the other shooters' banks' blocker skips
    };
    const Case cases[] = {
        {"ship_row", BeamSkip::ShipRow, 2, 2},
        {"not_ship_class", BeamSkip::NotShipClass, 2, 2},
        {"target_row", BeamSkip::TargetRow, 1, 0},
        {"containing_set", BeamSkip::ContainingSet, 1, 2},
        {"frames", BeamSkip::Frames, 1, 0},
        {"part_stale", BeamSkip::PartStale, 1, 0},
        {"mount_unknown", BeamSkip::MountUnknown, 1, 0},
        {"colour_unset", BeamSkip::ColourUnset, 1, 0},
        {"geometry", BeamSkip::Geometry, 1, 0},
    };
    for (const Case& c : cases) {
        SCOPED_TRACE(c.name);
        World w;
        const int64_t t = w.ship(0.0, 50.0, 0.0);
        const int64_t a = w.ship(-10.0, 0.0, 0.0);
        const int64_t b = w.ship(0.0, 0.0, 0.0);
        const int64_t cc = w.ship(10.0, 0.0, 0.0);
        w.bank(w.system(a), t, true, 1.0);
        const int64_t bb = w.bank(w.system(b), t, true, 2.0);
        w.bank(w.system(cc), t, true, 3.0);
        w.run({a, b, cc, t});
        ASSERT_EQ(w.phasers.size(), 6u);
        ASSERT_EQ(w.total_skipped(), 0);
        const std::vector<BeamOut> want{w.phasers[0], w.phasers[1],
                                        w.phasers[4], w.phasers[5]};
        std::vector<int64_t> ships{a, b, cc, t};
        switch (c.why) {
            case BeamSkip::ShipRow:
                ships[1] = -1;
                break;
            case BeamSkip::NotShipClass:
                w.m.set_i(b, Field::is_ship_class, 0);
                break;
            case BeamSkip::TargetRow:
                w.m.set_ref(bb, Field::_target, kRefUnrepresentable);
                break;
            case BeamSkip::ContainingSet:
                w.m.set_ref(b, Field::_containing_set, kRefUnrepresentable);
                break;
            case BeamSkip::Frames: {
                // A set whose frame_of raised at its door (unresolved).
                const int64_t unresolved = w.m.register_row(Kind::Set);
                in_manager(w.m, unresolved, kFrameUnresolved,
                                     {0.0, 0.0, 0.0});
                w.m.set_ref(b, Field::_containing_set, unresolved);
                break;
            }
            case BeamSkip::PartStale: {
                // B locks a subsystem of T, posed, whose slot is stale.
                const int64_t lock = w.m.register_row(Kind::Subsystem);
                w.m.set_ref(lock, Field::_parent_ship, t);
                w.m.set_fv(lock, Field::_position, {0.0, 1.0, 0.0});
                w.m.set_i(t, Field::has_posed_parts, 1);
                w.m.set_part_poses(t, {});
                w.m.set_part_gen(w.m.part_gen() + 1);
                w.m.set_ref(b, Field::_target_subsystem, lock);
                break;
            }
            case BeamSkip::MountUnknown:
                // B's Manual Aim pick on posed T, whose mount order holds a
                // row the mirror cannot name.
                w.m.set_i(b, Field::_use_target_offset, 1);
                w.m.set_fv(b, Field::_manual_target_offset, {0.0, 1.0, 0.0});
                w.m.set_i(t, Field::has_posed_parts, 1);
                w.m.set_mount_order(t, {kRefUnrepresentable});
                break;
            case BeamSkip::ColourUnset:
                w.m.set_fv(bb, Field::_outer_shell_color, {});
                break;
            case BeamSkip::Geometry:
                w.m.set_ref(b, Field::_target_subsystem, kRefUnrepresentable);
                break;
            default:
                FAIL();
        }
        w.run(ships);
        EXPECT_TRUE(same(w.phasers, want));
        EXPECT_EQ(w.skipped(c.why), c.count);
        EXPECT_EQ(w.skipped(BeamSkip::Blocker), c.blocker);
        EXPECT_EQ(w.total_skipped(), c.count + c.blocker);
    }
}

// ── THE BLOCKER: the drawn beam ends where the damage lands ─────────────────
// beam_endpoint calls first_blocker (beam_block.h) with contact_dist = |the
// endpoint it would have drawn - the emitter|, over the feed's ships in order
// and ctx.planets; a ship blocks at its bubble entry (else its point), a
// planet at its point. The scene's target has no shields and no instance,
// so that endpoint is the aim point (0, 50, 0) and contact_dist is 50.

namespace {

void expect_ends_at(const World& w, const Vec3& want) {
    ASSERT_EQ(w.phasers.size(), 2u);
    for (const BeamOut& d : w.phasers) {
        EXPECT_EQ(d.emitter, (Vec3{0.0, 0.0, 0.0}));
        for (int k = 0; k < 3; ++k) EXPECT_NEAR(d.target[k], want[k], 1e-9) << k;
    }
}

}  // namespace

TEST(BeamFeed, EndsOnShieldedBlocker) {
    World w;
    const Scene s = scene(w);
    const int64_t blocker = w.ship(0.0, 25.0, 0.0);
    w.shields(blocker);
    w.run({s.ship, blocker, s.target});
    const auto entry = shield_bubble_entry(w.m, blocker, {0.0, 0.0, 0.0},
                                           {0.0, 1.0, 0.0}, 50.0);
    ASSERT_TRUE(entry.has_value());
    ASSERT_LT((*entry)[1], 25.0);
    expect_ends_at(w, *entry);
    // The length is the blocked beam's.
    EXPECT_EQ(w.phasers[0].u_tiles, py_max(1.0, (*entry)[1] * 0.1));
    EXPECT_EQ(w.total_skipped(), 0);
}

TEST(BeamFeed, EndsOnPlanet) {
    World w;
    const Scene s = scene(w);
    BeamPlanet p;
    p.set = w.set;
    p.centre = {0.0, 25.0, 0.0};
    p.radius = 5.0;
    w.ctx.planets.push_back(p);
    w.run({s.ship, s.target});
    const SphereEntry e = ray_sphere_entry({0.0, 0.0, 0.0}, {0.0, 1.0, 0.0},
                                           50.0, {0.0, 25.0, 0.0}, 5.0);
    ASSERT_EQ(e.kind, SphereEntry::Kind::Point);
    expect_ends_at(w, e.point);
    EXPECT_NEAR(e.point[1], 20.0, 1e-9);
    EXPECT_EQ(w.total_skipped(), 0);
}

// A shielded blocker met at its bubble with a mesh hit behind it: the beam
// still ends on the bubble (the facing stops it, as it does on a target).
TEST(BeamFeed, BlockerMeshHitStillEndsOnItsBubble) {
    World w;
    const Scene s = scene(w);
    const int64_t blocker = w.ship(0.0, 25.0, 0.0);
    w.shields(blocker);
    w.host.at = {0.0, 25.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -1.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 24.0f};
    w.ctx.iids[blocker] = K2Context::Iid{false, {1, 1}};
    w.run({s.ship, blocker, s.target});
    const auto entry = shield_bubble_entry(w.m, blocker, {0.0, 0.0, 0.0},
                                           {0.0, 1.0, 0.0}, 50.0);
    ASSERT_TRUE(entry.has_value());
    EXPECT_EQ(w.host.calls, 1);  // the blocker's mesh was traced
    expect_ends_at(w, *entry);
}

// An unshielded blocker with a mesh hit: the beam ends on the hit.
TEST(BeamFeed, EndsOnUnshieldedBlockerMeshHit) {
    World w;
    const Scene s = scene(w);
    const int64_t blocker = w.ship(0.0, 25.0, 0.0);
    w.host.at = {0.0, 25.0, 0.0};
    w.host.hit = TraceHit{{0.0f, -2.0f, 0.0f}, {0.0f, -1.0f, 0.0f}, 23.0f};
    w.ctx.iids[blocker] = K2Context::Iid{false, {1, 1}};
    w.run({s.ship, blocker, s.target});
    expect_ends_at(w, {0.0, 23.0, 0.0});
    EXPECT_EQ(w.total_skipped(), 0);
}

// first_blocker cannot answer from the mirror (NeedPython: a candidate with
// no real IsDead): today's endpoint, the pair drawn, one "blocker" counted.
TEST(BeamFeed, BlockerNeedingPythonKeepsTodaysEndpoint) {
    World w;
    const Scene s = scene(w);
    const int64_t blocker = w.ship(0.0, 25.0, 0.0);
    w.shields(blocker);
    w.m.set_i(blocker, Field::is_damageable, 0);
    w.run({s.ship, blocker, s.target});
    expect_ends_at(w, {0.0, 50.0, 0.0});
    EXPECT_EQ(w.skipped(BeamSkip::Blocker), 1);
    EXPECT_EQ(w.total_skipped(), 1);
}

// Tractors are unchanged (spec section 3): a ship in a tractor's line is
// never consulted, the tractor ends on its target.
TEST(BeamFeed, TractorIgnoresBlocker) {
    World w;
    const int64_t ship = w.ship(0.0, 0.0, 0.0);
    const int64_t t = w.ship(0.0, 50.0, 0.0);
    const int64_t blocker = w.ship(0.0, 25.0, 0.0);
    w.shields(blocker);
    w.m.set_i(blocker, Field::is_damageable, 0);  // would count, if
                                                     // consulted
    BeamPlanet p;
    p.set = w.set;
    p.centre = {0.0, 30.0, 0.0};
    p.radius = 5.0;
    w.ctx.planets.push_back(p);
    w.bank(w.system(ship, /*tractor=*/true), t);
    w.run({ship, blocker, t});
    EXPECT_TRUE(w.phasers.empty());
    ASSERT_EQ(w.tractors.size(), 2u);
    for (const BeamOut& d : w.tractors) EXPECT_EQ(d.target, (Vec3{0.0, 50.0, 0.0}));
    EXPECT_EQ(w.total_skipped(), 0);
}

// A pair across two regions of one frame: the damage step never lands
// there (host_loop._same_set stops the bank), so the blocker check, which
// works in the shooter's set, is not run and the beam ends on its target.
TEST(BeamFeed, CrossRegionPairIsNotBlocked) {
    World w;
    const int64_t s1 = w.add_set(7, {0.0, 0.0, 0.0});
    const int64_t s2 = w.add_set(7, {1000.0, 0.0, 0.0});
    w.ctx.view = s1;
    const int64_t ship = w.ship(0.0, 0.0, 0.0, s1);
    const int64_t t = w.ship(-1000.0, 50.0, 0.0, s2);  // (0, 50, 0) in s1
    const int64_t blocker = w.ship(0.0, 25.0, 0.0, s1);
    w.shields(blocker);
    w.bank(w.system(ship), t);
    w.run({ship, blocker, t});
    expect_ends_at(w, {0.0, 50.0, 0.0});
    EXPECT_EQ(w.total_skipped(), 0);
}
