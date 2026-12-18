#pragma once
// Test-only helpers shared by the shot tests: the fill measurement and bands.
#include <algorithm>
#include <cmath>
#include <numbers>
#include <vector>

#include "dauntless/camera/camera_pose.h"
#include "dauntless/camera/framing.h"

namespace dauntless::camera::fixtures {

constexpr double kPi = std::numbers::pi;
inline double deg2rad(double d) { return d * kPi / 180.0; }

struct FovLimits {
    double lo, hi;  // radians
};

struct Band {
    double lo, hi;
};

// Fill = on-screen angular height of the subject(s) / fov_y. Each sphere (centre
// c, radius r, eye distance d) spans its centre's elevation angle (above the
// view axis, in the up/forward plane) +- asin(r/d); the group's height is the
// top of the highest minus the bottom of the lowest. For one centred sphere
// that is exactly 2*asin(r/d) / fov_y.
inline double fill_of(const CameraPose& p, const std::vector<Sphere>& group) {
    const Vec3 fwd = unit(p.look - p.eye);
    const Vec3 up = unit(p.up - fwd * dot(p.up, fwd));
    double top = -1e9, bot = 1e9;
    for (const Sphere& s : group) {
        const Vec3 v = s.c - p.eye;
        const double d = length(v);
        const double half = d > s.r ? std::asin(s.r / d) : kPi / 2.0;
        const double el = std::atan2(dot(v, up), dot(v, fwd));
        top = std::max(top, el + half);
        bot = std::min(bot, el - half);
    }
    return (top - bot) / p.fov_y;
}

inline bool finite(const Vec3& v) { return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z); }

}  // namespace dauntless::camera::fixtures
