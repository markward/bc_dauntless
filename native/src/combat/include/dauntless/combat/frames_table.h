#pragma once

#include <cstdint>
#include <optional>
#include <unordered_map>

#include "dauntless/combat/mirror.h"

// The frames table the native render feeds read (beam_feed.h,
// torpedo_feed.h): engine/systems/frames.py's frame_of for every registered
// Set, sent per frame by native_combat._beam_frames.

namespace dauntless::combat {

// frames.frame_of(set): the frame's key as a small id (two sets share a
// frame exactly when their ids are equal) and its anchor_gu.
struct BeamFrame {
    int64_t id;
    Vec3 anchor;
};

// Set handle -> its frame.
using FrameTable = std::unordered_map<int64_t, BeamFrame>;

// frames.to_render(view, pSet, *p): `p` (in pSet's coordinates) in RENDER
// space, or nullopt (Python's None: another frame, -1 for either set).
// Throws std::invalid_argument (frames_internal.h FramesUnanswerable) where
// the table cannot answer as frames.py would: a set handle with no live Set
// row, or a set missing from the table. For readers outside this library
// (the host's VFX feeds); the feeds here use frames_internal.h directly.
std::optional<Vec3> frames_to_render(const Mirror& m, const FrameTable& frames,
                                     const Vec3& origin, int64_t view,
                                     int64_t pset, const Vec3& p);

}  // namespace dauntless::combat
