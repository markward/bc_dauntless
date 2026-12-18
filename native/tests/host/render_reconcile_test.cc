// native/tests/host/render_reconcile_test.cc
//
// The render scope's arithmetic (render_scope_math.h; native App layer
// Stage 11+12 Task P, P-19): the deleted render_scope.within_draw_distance.
// The limit, the <= boundary, the hysteresis widening for a shown ship and
// the per-axis difference. Values are exact in binary floating point (a
// 3-4-5 triple scaled, hysteresis 0.5), so the boundary does not depend on
// contraction. Python is never involved.
#include <gtest/gtest.h>

#include "render_scope_math.h"

namespace {

using dauntless::host::render_scope_math::within_draw_distance;
using V = std::array<double, 3>;

constexpr double kDist = 100.0;
constexpr double kHyst = 0.5;

TEST(RenderReconcile, TheBoundaryIsInclusive) {
    const V o{0.0, 0.0, 0.0};
    EXPECT_TRUE(within_draw_distance({60.0, 80.0, 0.0}, o, kDist, kHyst,
                                     false));        // exactly 100
    EXPECT_FALSE(within_draw_distance({60.0, 80.0, 1.0}, o, kDist, kHyst,
                                      false));       // just past it
    EXPECT_TRUE(within_draw_distance({0.0, 0.0, 99.0}, o, kDist, kHyst,
                                     false));
}

TEST(RenderReconcile, AShownShipHasTheHysteresisBand) {
    const V o{0.0, 0.0, 0.0};
    const V p{90.0, 120.0, 0.0};                     // 150: the widened limit
    EXPECT_FALSE(within_draw_distance(p, o, kDist, kHyst, false));
    EXPECT_TRUE(within_draw_distance(p, o, kDist, kHyst, true));
    EXPECT_FALSE(within_draw_distance({90.0, 120.0, 1.0}, o, kDist, kHyst,
                                      true));
}

TEST(RenderReconcile, TheCentreIsSubtractedPerAxis) {
    const V c{1000.0, -2000.0, 300.0};
    EXPECT_TRUE(within_draw_distance({1060.0, -1920.0, 300.0}, c, kDist,
                                     kHyst, false));
    EXPECT_FALSE(within_draw_distance({60.0, 80.0, 0.0}, c, kDist, kHyst,
                                      true));
}

TEST(RenderReconcile, ZeroHysteresisChangesNothingWhenShown) {
    const V o{0.0, 0.0, 0.0};
    EXPECT_TRUE(within_draw_distance({60.0, 80.0, 0.0}, o, kDist, 0.0, true));
    EXPECT_FALSE(within_draw_distance({60.0, 80.0, 1.0}, o, kDist, 0.0, true));
}

}  // namespace
