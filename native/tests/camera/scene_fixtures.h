#pragma once
// Test-only scene builders shared by the camera tests.
#include <cmath>
#include <cstdint>
#include <numbers>

#include "dauntless/camera/scene_view.h"

namespace dauntless::camera::fixtures {

// A ship at `pos` facing `fwd` with an orthonormal right-handed basis (right = fwd x up).
inline ShipView ship(int64_t id, Vec3 pos, Vec3 fwd, double radius) {
    ShipView s;
    s.id = id;
    s.pos = pos;
    s.radius = radius;
    const Vec3 f = unit(fwd, {0, 1, 0});
    Vec3 up_ref{0, 0, 1};
    if (std::abs(dot(f, up_ref)) > 0.999) up_ref = {0, 1, 0};
    const Vec3 right = unit(cross(f, up_ref));
    const Vec3 up = cross(right, f);
    s.rot = {right, f, up};
    return s;
}

// Player (id 1, r 2) at the origin heading +Y at 2 GU/s; no others, no target.
inline SceneView cruise_scene() {
    SceneView s;
    s.player = ship(1, {0, 0, 0}, {0, 1, 0}, 2.0);
    s.player.vel = {0, 2, 0};
    s.have_player = true;
    return s;
}

// Cruise plus a target (id 2, r 3) `dist` GU dead ahead, also in `others`, and targeted.
inline SceneView combat_scene(double dist) {
    SceneView s = cruise_scene();
    s.others.push_back(ship(2, {0, dist, 0}, {0, -1, 0}, 3.0));
    s.target_id = 2;
    return s;
}

// Cruise plus n ships (ids 2.., r 2) spaced on a ring of radius `spread` GU around the player.
inline SceneView crowd_scene(int n, double spread) {
    SceneView s = cruise_scene();
    for (int i = 0; i < n; ++i) {
        const double a = 2.0 * std::numbers::pi * i / (n > 0 ? n : 1);
        const Vec3 p{spread * std::cos(a), spread * std::sin(a), 0.0};
        s.others.push_back(ship(2 + i, p, {-std::sin(a), std::cos(a), 0}, 2.0));
    }
    return s;
}

}  // namespace dauntless::camera::fixtures
