// The rock-field strength port (field_strength.h) on fixed cases. Each
// expected answer is engine/rocks/density.py's table_a / evaluate or
// engine/rocks/far_tier.py's source_strength run on the same DiscSource
// values by CPython 3.11, printed with float.hex() and pasted here. The
// seeded comparison through the binding is
// tests/unit/test_subsystems_hidden_native.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <vector>

#include "dauntless/combat/field_strength.h"

namespace cb = dauntless::combat;

namespace {

const double kNaN = std::numeric_limits<double>::quiet_NaN();

// density.DiscSource(shape="disc", centre_gu=(1, 2, 3), normal=(0, 0, 1),
// table=kTable, outer_fade_gu=15.0, scale_height_frac=0.1,
// scale_height_min_gu=2.0) unless the arguments say otherwise.
const std::vector<std::array<double, 2>> kTable = {
    {10.0, 0.3}, {20.0, 0.7}, {25.5, 0.9}, {40.0, 0.2}};

cb::FieldSource disc(std::vector<std::array<double, 2>> table = kTable,
                     double fade = 15.0, double nx = 0.0, double ny = 0.0,
                     double nz = 1.0, double frac = 0.1, double hmin = 2.0) {
    cb::FieldSource s{};
    s.sphere = false;
    s.cx = 1.0;
    s.cy = 2.0;
    s.cz = 3.0;
    s.nx = nx;
    s.ny = ny;
    s.nz = nz;
    s.outer_fade_gu = fade;
    s.scale_height_frac = frac;
    s.scale_height_min_gu = hmin;
    s.table = std::move(table);
    return s;
}

// shape="sphere", centre_gu=(0, 0, 0).
cb::FieldSource sphere(double radius, double edge) {
    cb::FieldSource s{};
    s.sphere = true;
    s.radius = radius;
    s.edge_frac = edge;
    return s;
}

double sphere_at(double radius, double edge, double x, double y, double z) {
    const double p[3] = {x, y, z};
    const double zero[3] = {0.0, 0.0, 0.0};
    return cb::source_strength(sphere(radius, edge), p, zero);
}

double eval_at(const cb::FieldSource& s, double x, double y, double z) {
    const double p[3] = {x, y, z};
    return cb::evaluate(s, p);
}

}  // namespace

TEST(FieldStrength, TableRows) {
    const cb::FieldSource s = disc();
    // Inward of the first row: clamped to its value (`rho <= t[0][0]`).
    EXPECT_EQ(cb::table_a(s, 5.0), 0x1.3333333333333p-2);
    EXPECT_EQ(cb::table_a(s, 10.0), 0x1.3333333333333p-2);
    // Interpolation between rows, a row itself (`rho <= t[i][0]`).
    EXPECT_EQ(cb::table_a(s, 13.7), 0x1.cac083126e978p-2);
    EXPECT_EQ(cb::table_a(s, 20.0), 0x1.6666666666666p-1);
    EXPECT_EQ(cb::table_a(s, 23.1), 0x1.a01dca01dca02p-1);
    EXPECT_EQ(cb::table_a(s, 33.3), 0x1.0c016993f349ep-1);
    EXPECT_EQ(cb::table_a(s, 40.0), 0x1.999999999999cp-3);
    // The outer fade past the last row, and its end (`u >= 1.0`).
    EXPECT_EQ(cb::table_a(s, 47.5), 0x1.999999999999ap-4);
    EXPECT_EQ(cb::table_a(s, 55.0), 0.0);
    EXPECT_EQ(cb::table_a(s, 70.0), 0.0);
    // No fade (`not (outer_fade_gu > 0.0)`, NaN included), no rows.
    EXPECT_EQ(cb::table_a(disc(kTable, 0.0), 47.5), 0.0);
    EXPECT_EQ(cb::table_a(disc(kTable, kNaN), 47.5), 0.0);
    EXPECT_EQ(cb::table_a(disc({}), 3.0), 0.0);
}

TEST(FieldStrength, TableZeroSpanTakesTheNextRow) {
    // `span > 0.0` fails (here: a NaN row) -> u = 1.0.
    const cb::FieldSource s = disc({{0.0, 0.2}, {kNaN, 0.5}, {30.0, 0.8}}, 1.0);
    EXPECT_EQ(cb::table_a(s, 10.0), 0x1.999999999999ap-1);
}

TEST(FieldStrength, Evaluate) {
    const cb::FieldSource s = disc();
    EXPECT_EQ(eval_at(s, 14.0, 2.0, 3.0), 0x1.ae147ae147ae1p-2);
    EXPECT_EQ(eval_at(s, 5.0, 9.0, 4.5), 0x1.cfc600ea3e880p-3);
    // rho == 0: h is scale_height_min_gu.
    EXPECT_EQ(eval_at(s, 1.0, 2.0, 3.5), 0x1.29bf9a65206b5p-2);
    EXPECT_EQ(eval_at(s, 1.0, 2.0, 9.0), 0x1.b4d2d218084e8p-9);
    EXPECT_EQ(eval_at(s, 31.0, -7.0, -1.25), 0x1.f8e347d1b12e5p-3);
    const cb::FieldSource tilt = disc(kTable, 15.0, 0.6, 0.0, 0.8);
    EXPECT_EQ(eval_at(tilt, 14.0, 2.0, 3.0), 0x1.49febd277ce4ep-13);
    EXPECT_EQ(eval_at(tilt, 5.0, 9.0, 4.5), 0x1.e65b1884a81bbp-5);
}

TEST(FieldStrength, EvaluateScaleHeightAtItsFloor) {
    // scale_height_frac * rho < scale_height_min_gu: h is the floor.
    const cb::FieldSource s = disc(kTable, 15.0, 0.0, 0.0, 1.0, 0.01, 6.5);
    EXPECT_EQ(eval_at(s, 12.0, 4.0, 7.0), 0x1.2636cbca39bc9p-2);
}

TEST(FieldStrength, EvaluateZeroScaleHeightIsAFlatBelt) {
    // h * h == 0 (density.evaluate): the table's a on the plane, 0 off it.
    for (const auto& fh : {std::array<double, 2>{0.0, 0.0}, {0.0, -5.0}, {1e-200, 0.0}}) {
        const cb::FieldSource flat = disc(kTable, 15.0, 0.0, 0.0, 1.0, fh[0], fh[1]);
        EXPECT_EQ(eval_at(flat, 1.0, 2.0, 3.0), 0.3);
        EXPECT_EQ(eval_at(flat, 16.0, 2.0, 3.0), cb::table_a(flat, 15.0));
        EXPECT_EQ(eval_at(flat, 16.0, 2.0, 3.0 + 1e-9), 0.0);
        EXPECT_EQ(eval_at(flat, 16.0, 2.0, 0.0), 0.0);
    }
}

TEST(FieldStrength, EvaluateRaisesWherePythonRaises) {
    // `x ** 2` past the double range: Python's OverflowError.
    try {
        (void)sphere_at(10.0, 0.2, 1e200, 0.0, 0.0);
        FAIL() << "no FieldRaises";
    } catch (const cb::FieldRaises& e) {
        EXPECT_EQ(e.kind, cb::FieldRaises::Kind::Overflow);
    }
}

TEST(FieldStrength, SphereEdges) {
    // d == R: outside (`d >= R`). With no edge (inner == R) the ramp would
    // not answer it: `d <= inner` reads 1.0.
    EXPECT_EQ(sphere_at(3.0, 0.2, 3.0, 0.0, 0.0), 0.0);
    EXPECT_EQ(sphere_at(3.0, 0.0, 3.0, 0.0, 0.0), 0.0);
    EXPECT_EQ(sphere_at(3.0, -1.0, 0.0, -3.0, 0.0), 0.0);
    // d == inner (R * (1 - 0.25) = 7.5): inside (`d <= inner`).
    EXPECT_EQ(sphere_at(10.0, 0.25, 4.5, 6.0, 0.0), 1.0);
    EXPECT_EQ(sphere_at(10.0, 0.25, 2.0, 3.0, 4.0), 1.0);
    // The ramp.
    EXPECT_EQ(sphere_at(10.0, 0.25, 9.0, 0.0, 0.0), 0x1.999999999999ap-2);
    EXPECT_EQ(sphere_at(10.0, 0.2, 5.0, 6.0, 5.0), 0x1.73e846cc87cc0p-2);
    EXPECT_EQ(sphere_at(10.0, 0.3, 1.5, -7.25, 3.0), 0x1.5755b579663e3p-1);
    // edge_frac outside 0..1 is clamped (NaN reads 0: `max(0.0, nan)`).
    EXPECT_EQ(sphere_at(10.0, -0.5, 9.0, 0.0, 0.0), 1.0);
    EXPECT_EQ(sphere_at(10.0, 1.7, 6.0, 0.0, 0.0), 0x1.999999999999ap-2);
    EXPECT_EQ(sphere_at(10.0, kNaN, 9.0, 0.0, 0.0), 1.0);
    // R <= 0: nothing.
    EXPECT_EQ(sphere_at(0.0, 0.2, 0.0, 0.0, 0.0), 0.0);
    EXPECT_EQ(sphere_at(-4.0, 0.2, 0.0, 0.0, 0.0), 0.0);
}

TEST(FieldStrength, SphereSumFollowsTheInterpretersRule) {
    // The squares are (1e16, 1, 1). CPython 3.11's sum adds left to right:
    // 1e16 + 1 rounds back to 1e16 twice, so d = 1e8 and the ramp reads
    // exactly 0.5. 3.12's sum (Neumaier) carries the two lost 1s and adds
    // them at the end: 1e16 + 2, d one ulp past 1e8. Both values are
    // CPython 3.11 arithmetic (float.hex()): 3.11's sum, and the 3.12 one
    // computed as (2e8 - (1e16 + 2.0) ** 0.5) / 2e8 (math.fsum gives the
    // same 1e16 + 2). Which interpreter selects the rule is the binding's
    // (fieldstr::sum_rule), owed a run under 3.12 (5b spec §7.4).
    const cb::FieldSource s = sphere(2e8, 1.0);   // inner = 0: the ramp
    const double p[3] = {1e8, 1.0, 1.0};
    const double zero[3] = {0.0, 0.0, 0.0};
    EXPECT_EQ(cb::source_strength(s, p, zero, cb::SumRule::Py311), 0x1.0000000000000p-1);
    EXPECT_EQ(cb::source_strength(s, p, zero, cb::SumRule::Py312), 0x1.fffffffffffffp-2);
    // The default is 3.11's.
    EXPECT_EQ(cb::source_strength(s, p, zero), 0x1.0000000000000p-1);
}

TEST(FieldStrength, DiscThroughSourceStrength) {
    // A belt reads density.evaluate at anchor + point, clamped to 0..1.
    const double p[3] = {4.0, -3.0, 1.5};
    const double anchor[3] = {10.0, 5.0, 2.0};
    EXPECT_EQ(cb::source_strength(disc(), p, anchor), 0x1.a0d90b5a60963p-2);
    const double q[3] = {1.0, 2.0, 3.0};
    const double zero[3] = {0.0, 0.0, 0.0};
    EXPECT_EQ(cb::source_strength(disc({{0.0, 3.0}}, 0.0), q, zero), 1.0);
}

TEST(FieldStrength, FieldStrengthIsTheStrongestSource) {
    const std::vector<cb::FieldSource> tiles = {sphere(10.0, 0.25), sphere(10.0, 0.2)};
    const std::vector<cb::FieldSource> belt = {disc()};
    const double p[3] = {9.0, 0.0, 0.0};
    const double zero[3] = {0.0, 0.0, 0.0};
    // sphere(10, 0.25) at d 9 -> 0.4; sphere(10, 0.2) -> (10 - 9) / 2 = 0.5;
    // the disc at (9, 0, 0): table_a past its rows' start, small.
    const double want = cb::py_max(cb::py_max(cb::py_max(0.0, 0x1.999999999999ap-2), 0.5),
                                   cb::source_strength(disc(), p, zero));
    EXPECT_EQ(cb::field_strength(tiles, belt, p, zero), want);
    EXPECT_EQ(cb::field_strength(tiles, belt, p, zero), 0.5);
    // Nothing: 0.0.
    EXPECT_EQ(cb::field_strength({}, {}, p, zero), 0.0);
    // The fold continues from `best` (the belt after the tiles).
    EXPECT_EQ(cb::fold_strength(0.5, std::span<const cb::FieldSource>(), p, zero), 0.5);
}

TEST(FieldStrength, ViewPointAddsTheFrameOffset) {
    // p + tuple(b - a for a, b in zip(view_anchor, set_anchor)).
    const double p[3] = {1.5, -2.0, 0.25};
    const double view[3] = {100.0, 0.1, -3.0};
    const double set[3] = {250.5, 0.3, 7.0};
    double out[3];
    cb::field_view_point(p, view, set, out);
    EXPECT_EQ(out[0], 1.5 + (250.5 - 100.0));
    EXPECT_EQ(out[1], -2.0 + (0.3 - 0.1));
    EXPECT_EQ(out[2], 0.25 + (7.0 - -3.0));
}
