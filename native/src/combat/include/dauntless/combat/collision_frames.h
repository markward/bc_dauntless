#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <unordered_map>
#include <vector>

#include "dauntless/combat/mirror.h"

// Two inputs of the native collision walk (native App layer, Stage 1,
// design section 2.2).
namespace dauntless::combat {

// The C++ twin of engine/appc/warp_state.is_ship_warping: true only for a
// ShipClass row whose warp engine's _warp_state is not WES_NOT_WARPING (0).
// False for any other kind of object, a ship with no warp engine, a stale
// handle or a ref the mirror cannot name.
bool coll_is_warping(const Mirror& m, int64_t object);

// One mapped set's frame: `system` its row's set_frame_sys (an interned
// system id: equal ids mean one system), `anchor` the region's anchor
// (frames_table.h).
struct SetFrame {
    int64_t system = -1;
    Vec3 anchor{0, 0, 0};
};

// Every live Set row in a system's frame (set_frame_sys >= 0) that is in
// the set manager (set_in_manager) or is one of `also` (the roster's debris
// chunks' sets), by handle: the table combat_coll_begin hands the step
// (native App layer Stage 11+12 Task A3; it replaced
// native_collisions.set_frames, built over exactly those sets). A set in its
// own frame, one whose frame is unresolved, or one outside both is left
// out: never interacts across sets. `unresolved`, when given, is set to the
// number of sets left out for an UNRESOLVED frame (kFrameUnresolved) that
// the table would otherwise hold (in the manager or in `also`): the host
// counts them (combat_coll_frame_skips; Track A+B fix round 1, ruling AB-3).
std::unordered_map<int64_t, SetFrame> coll_frames_from_rows(
    const Mirror& m, const std::vector<int64_t>& also = {},
    std::size_t* unresolved = nullptr);

// The twin of engine/systems/frames.offset_between. Zero for the same set
// handle (>= 0); nullopt for -1, for a set without a mapped frame, or for
// sets of different systems; else anchor_b - anchor_a, component-wise.
std::optional<Vec3> coll_offset_between(
    int64_t set_a, int64_t set_b,
    const std::unordered_map<int64_t, SetFrame>& frames);

}  // namespace dauntless::combat
