#include "dauntless/camera/framing.h"

#include <array>
#include <cmath>
#include <span>

#include <gtest/gtest.h>

#include "dauntless/camera/cinematic_tuning.h"

using namespace dauntless::camera;

namespace {
constexpr double kPi = 3.14159265358979323846;
double deg(double r) { return r * 180.0 / kPi; }
const Vec3 kUp{0, 0, 1};
}  // namespace

TEST(VisibleAspect, Ultrawide) {
    EXPECT_NEAR(visible_aspect(3840, 1200), 3.48, 0.01);
    EXPECT_EQ(letterbox_cover(3840, 1200), kLetterboxMin);
}

TEST(VisibleAspect, Sixteen9) {
    EXPECT_NEAR(letterbox_cover(1920, 1080), 1.0 - (1920.0 / kLetterboxAspect) / 1080.0, 1e-6);
    EXPECT_NEAR(visible_aspect(1920, 1080), kLetterboxAspect, 1e-6);
}

TEST(FitFov, HeightBinds) {
    // The spike's tangent test uses (z - r): 100 to the near surface = centre at 110.
    const std::array<Sphere, 1> s{{{{0, 110, 0}, 10.0}}};
    const double f = fit_fov({0, 0, 0}, {0, 110, 0}, kUp, s, 1.0, 1.0, 170.0, 1.0);
    EXPECT_NEAR(f, 2.0 * std::atan(10.0 / 100.0), 1e-6);
}

TEST(FitFov, WidthBinds) {
    const std::array<Sphere, 2> s{{{{-200, 100, 0}, 10.0}, {{200, 100, 0}, 10.0}}};
    const double aspect = 2.0;
    const double f = fit_fov({0, 0, 0}, {0, 100, 0}, kUp, s, 1.0, 1.0, 170.0, aspect);
    const double height_only = 2.0 * std::atan(10.0 / 90.0);
    EXPECT_GT(f, height_only);
    const double need = (200.0 + 10.0) / (100.0 - 10.0) / aspect;
    EXPECT_NEAR(f, 2.0 * std::atan(need), 1e-6);
}

TEST(FitFov, Clamps) {
    const std::array<Sphere, 1> s{{{{0, 100, 0}, 10.0}}};
    EXPECT_NEAR(fit_fov({0, 0, 0}, {0, 100, 0}, kUp, s, 1.0, 30.0, 40.0, 1.0), 30.0 * kPi / 180.0, 1e-9);
    EXPECT_NEAR(fit_fov({0, 0, 0}, {0, 100, 0}, kUp, s, 1.0, 1.0, 5.0, 1.0), 5.0 * kPi / 180.0, 1e-9);
    const double f = frame_fov(10.0, 100.0, 0.5, 4.0, 75.0);
    EXPECT_GE(deg(f), 4.0);
    EXPECT_LE(deg(f), 75.0);
    EXPECT_NEAR(deg(frame_fov(1000.0, 1.0, 0.5, 4.0, 75.0)), 75.0, 1e-9);
}

TEST(FitFov, DegenerateFinite) {
    const std::array<Sphere, 1> zero{{{{0, 0, 0}, 0.0}}};
    const double a = fit_fov({0, 0, 0}, {0, 0, 0}, kUp, zero, 1.3, 4.0, 75.0, 3.0);
    const double b = fit_fov({1, 2, 3}, {4, 5, 6}, kUp, std::span<const Sphere>{}, 1.3, 4.0, 75.0, 3.0);
    const double c = frame_fov(0.0, 0.0, 0.5, 4.0, 75.0);
    const double d = frame_fov(0.0, 10.0, 0.0, 4.0, 75.0);
    for (double v : {a, b, c, d}) {
        EXPECT_TRUE(std::isfinite(v));
        EXPECT_GE(deg(v), 4.0 - 1e-9);
        EXPECT_LE(deg(v), 75.0 + 1e-9);
    }
}

TEST(ScreenFov, KeepsTheSignedOffLook) {
    EXPECT_EQ(screen_fov(0.7, kLookCoverRef), 0.7);
    const double cover = 0.256;
    const double wide = screen_fov(0.7, cover);
    EXPECT_NEAR(std::tan(wide / 2) / std::tan(0.35), (1.0 - kLookCoverRef) / (1.0 - cover), 1e-12);
    EXPECT_GT(wide, 0.7);
}
