#pragma once

#include <cstdint>
#include <optional>
#include <unordered_map>

#include "dauntless/combat/mirror.h"

// Two inputs of the native collision walk (native App layer, Stage 1,
// design section 2.2).
namespace dauntless::combat {

// The C++ twin of engine/appc/warp_state.is_ship_warping: true only for a
// ShipClass row whose warp engine's _warp_state is not WES_NOT_WARPING (0).
// False for any other kind of object, a ship with no warp engine, a stale
// handle or a ref the mirror cannot name.
bool coll_is_warping(const Mirror& m, int64_t object);

// One set's frame, as Python resolved it for this call
// (native_collisions.set_frames): `system` is an index into a per-call list
// of frame keys (equal ids mean one system), `anchor` the region's anchor.
struct SetFrame {
    int64_t system = -1;
    Vec3 anchor{0, 0, 0};
};

// The twin of engine/systems/frames.offset_between. Zero for the same set
// handle (>= 0); nullopt for -1, for a set without a mapped frame, or for
// sets of different systems; else anchor_b - anchor_a, component-wise.
std::optional<Vec3> coll_offset_between(
    int64_t set_a, int64_t set_b,
    const std::unordered_map<int64_t, SetFrame>& frames);

}  // namespace dauntless::combat
