// The in-system warp planner (warp_path.h; C runtime phase 2 Task 15) and
// the py_math helpers it brought (hypot, `%`, atan2). The bit-for-bit
// comparison with the frozen Python's recorded answers is
// tests/unit/test_warp_path_native.py;
// these pins fail fast in C++ alone.
#include <gtest/gtest.h>

#include <cmath>

#include "dauntless/combat/py_math.h"
#include "dauntless/combat/warp_path.h"

using namespace dauntless::combat;
namespace wp = dauntless::combat::warp_path;

TEST(PyMathTravel, HypotModAndAtan2AreCPythons) {
    EXPECT_EQ(py_hypot2(3.0, 4.0), 5.0);
    EXPECT_EQ(py_hypot2(0.0, -0.0), 0.0);
    // Python: -1.0 % 3.0 == 2.0 (the divisor's sign), 1.0 % -3.0 == -2.0,
    // and a zero remainder takes the divisor's sign: 3.0 % -3.0 == -0.0.
    EXPECT_EQ(py_mod(-1.0, 3.0), 2.0);
    EXPECT_EQ(py_mod(1.0, -3.0), -2.0);
    EXPECT_TRUE(std::signbit(py_mod(3.0, -3.0)));
    EXPECT_EQ(py_atan2(0.0, -1.0), 3.14159265358979323846);
    EXPECT_TRUE(std::signbit(py_atan2(-0.0, 1.0)));
}

TEST(WarpPath, AClearLineIsStraightAndSampledAlongIt) {
    const wp::Path p = wp::plan_path({0, 0, 0}, {100000, 0, 0}, {}, std::nullopt, std::nullopt);
    EXPECT_FALSE(p.smooth);
    EXPECT_TRUE(p.comfort_kept);
    EXPECT_EQ(p.length_gu, 100000.0);
    EXPECT_EQ(p.point_at(25000.0), (wp::V3{25000.0, 0.0, 0.0}));
    EXPECT_EQ(p.point_at(-5.0), (wp::V3{0.0, 0.0, 0.0}));
    EXPECT_EQ(p.point_at(1e9), (wp::V3{100000.0, 0.0, 0.0}));
    EXPECT_EQ(p.tangent_at(50.0), (wp::V3{1.0, 0.0, 0.0}));
}

TEST(WarpPath, ABodyOnTheLineIsCurvedRoundWithItsComfortMargin) {
    const std::vector<wp::Obstacle> sun{{"Sun", {50000.0, 0.0, 0.0}, 5000.0}};
    const wp::Path p = wp::plan_path({0, 0, 0}, {100000, 0, 0}, sun, std::nullopt, std::nullopt);
    EXPECT_TRUE(p.smooth);
    EXPECT_TRUE(p.comfort_kept);
    EXPECT_GT(p.length_gu, 100000.0);
    double worst = 1e300;
    for (int i = 0; i <= 2000; ++i) {
        const wp::V3 q = p.point_at(p.length_gu * i / 2000.0);
        const double d = std::sqrt((q[0] - 50000.0) * (q[0] - 50000.0) + q[1] * q[1] + q[2] * q[2]);
        worst = std::min(worst, d - 5000.0 - wp::comfort_gu(5000.0));
    }
    EXPECT_GE(worst, -1e-6);
    EXPECT_FALSE(wp::line_clear({0, 0, 0}, {100000, 0, 0}, sun, true, false));
}

TEST(WarpPath, MarginsDropOutAndSpeed) {
    EXPECT_EQ(wp::clearance_gu(1000.0), 2000.0);
    EXPECT_EQ(wp::clearance_gu(40000.0), 10000.0);
    EXPECT_EQ(wp::comfort_gu(1800.0), 4000.0);
    EXPECT_FALSE(wp::keep_out_gu(100.0, 50.0, false).has_value());  // endpoint inside
    EXPECT_EQ(wp::set_course_speed(0.0), wp::kDashMinGups);
    EXPECT_EQ(wp::set_course_speed(5e7), wp::kDashMaxGups);
    // A body ahead on the ray: drop out at the standoff from its centre.
    const std::vector<wp::Obstacle> rock{{"Rock", {0.0, 50000.0, 0.0}, 1000.0}};
    const auto d = wp::drop_out({0, 0, 0}, {0, 1, 0}, 1e5, rock, {2000.0});
    ASSERT_TRUE(d.has_value());
    EXPECT_EQ(*d, (wp::V3{0.0, 48000.0, 0.0}));
    EXPECT_FALSE(wp::drop_out({0, 0, 0}, {0, -1, 0}, 1e5, rock, {2000.0}).has_value());
    // A body beside the ray (1,500 GU off it, radius 1,000) never counts.
    const std::vector<wp::Obstacle> beside{{"Beside", {1500.0, 30000.0, 0.0}, 1000.0}};
    EXPECT_FALSE(wp::drop_out({0, 0, 0}, {0, 1, 0}, 1e5, beside, {2000.0}).has_value());
}

// R5's halfway exemption is strict at its boundary (the deleted Python's
// `near_gu < hard + _ROUTE_EPS_GU`, and the same for the comfort margin):
// at exactly the margin plus the routing slack the full margin stands; one
// ulp nearer, the keep-out is halfway from the surface. (Slice 2.13: a `<=`
// here passed every recorded geometry.)
TEST(WarpPath, KeepOutHalfwayExemptionIsStrictAtItsBoundary) {
    const double r = 1000.0;
    const double hard_edge = r + wp::clearance_gu(r) + 1e-3;    // 3000.001
    EXPECT_EQ(wp::keep_out_gu(r, hard_edge, false).value(), 3000.0);
    const double inside_hard = std::nextafter(hard_edge, 0.0);
    EXPECT_EQ(wp::keep_out_gu(r, inside_hard, false).value(), r + 0.5 * (inside_hard - r));
    const double soft_edge = r + wp::comfort_gu(r) + 1e-3;      // 5000.001
    EXPECT_EQ(wp::keep_out_gu(r, soft_edge, true).value(), 5000.0);
    const double inside_soft = std::nextafter(soft_edge, 0.0);
    EXPECT_EQ(wp::keep_out_gu(r, inside_soft, true).value(), r + 0.5 * (inside_soft - r));
}
