// native/src/host/render_scope_math.h
//
// The render scope's draw-distance arithmetic (native App layer Stage 11+12
// Task D3; Task P, P-19: split out so a gtest pins it; our design), the
// deleted engine/systems/render_scope.py within_draw_distance exactly: the
// limit is `distance`, times (1 + hysteresis) when the ship is already
// shown; dx*dx + dy*dy + dz*dz <= limit*limit, left to right. Header-only
// and inline: render_reconcile.cc (an exact-FP TU, no contraction) is its
// one production user.
#pragma once

#include <array>

namespace dauntless::host::render_scope_math {

inline bool within_draw_distance(const std::array<double, 3>& pos,
                                 const std::array<double, 3>& centre,
                                 double distance, double hysteresis,
                                 bool shown) {
    double limit = distance;
    if (shown) limit *= 1.0 + hysteresis;
    const double dx = pos[0] - centre[0];
    const double dy = pos[1] - centre[1];
    const double dz = pos[2] - centre[2];
    return dx * dx + dy * dy + dz * dz <= limit * limit;
}

}  // namespace dauntless::host::render_scope_math
