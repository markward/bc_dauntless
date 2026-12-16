// native/src/renderer/include/renderer/bridge_sky_shadow.h
//
// The bridge's overhead shadow: the pure maths behind BridgePass's three
// top-down depth maps (spec
// docs/superpowers/specs/2026-12-16-bridge-overhead-shadow-design.md §5.1).
// Header-only, no GL. The tuning values live in bridge_lighting_tuning.h.
#pragma once

#include <glm/glm.hpp>

#include <cmath>

namespace renderer {

/// Top-down orthographic projection over the box's footprint: x, y map to
/// -1..1 across the box (a half-extent under 1 is widened to 1), and height
/// maps to clip depth -1..1 over the box padded by 1 unit below and above.
/// `up` looks up from under the room (the padded bottom is near); otherwise it
/// looks down (the padded top is near). Written out by hand: this build's
/// glm::ortho maps depth to 0..1 while GL clips -1..1.
inline glm::mat4 sky_top_down(glm::vec3 box_min, glm::vec3 box_max, bool up) {
    const glm::vec3 c = 0.5f * (box_min + box_max);
    const glm::vec3 half = glm::max(0.5f * (box_max - box_min), glm::vec3(1.0f));
    const float zb = box_min.z - 1.0f, zt = box_max.z + 1.0f;
    const float range = zt - zb;
    glm::mat4 m(1.0f);
    m[0][0] = 1.0f / half.x;  m[3][0] = -c.x / half.x;
    m[1][1] = 1.0f / half.y;  m[3][1] = -c.y / half.y;
    m[2][2] = (up ? 2.0f : -2.0f) / range;
    m[3][2] = up ? -2.0f * zb / range - 1.0f : 2.0f * zt / range - 1.0f;
    return m;
}

/// Head clearance: how far above the floor a surface must be to count as
/// ceiling. `cut` x the eye's height over the floor under it; a third of the
/// room's height when that is not within 0.05..0.9 x `range` or not finite.
inline float sky_head_clearance(float eye_z, float floor_z, float range, float cut) {
    const float clearance = cut * (eye_z - floor_z);
    // Written so a NaN fails the test and takes the fallback.
    if (!(clearance > 0.05f * range && clearance < 0.9f * range)) return range / 3.0f;
    return clearance;
}

/// False for a box no map can be built over: an extent that is not finite,
/// not positive, or 1e4 or more (a model with no CPU geometry reports a box
/// of +-1e5 around the eye).
inline bool sky_box_usable(glm::vec3 box_min, glm::vec3 box_max) {
    const glm::vec3 e = box_max - box_min;
    for (int i = 0; i < 3; ++i) {
        if (!std::isfinite(e[i]) || !(e[i] > 0.0f) || e[i] >= 1e4f) return false;
    }
    return true;
}

}  // namespace renderer
