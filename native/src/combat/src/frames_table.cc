// frames_to_render (frames_table.h): frames.py's to_render over a FrameTable
// for a reader outside the combat library (the host's VFX feeds,
// native/src/host/vfx_tables.cc), through the same helpers the beam and
// torpedo feeds use (frames_internal.h), so there is one copy of the rule.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/frames_table.h"

#include "frames_internal.h"

namespace dauntless::combat {

std::optional<Vec3> frames_to_render(const Mirror& m, const FrameTable& frames,
                                     const Vec3& origin, int64_t view,
                                     int64_t pset, const Vec3& p) {
    return detail::to_render(m, frames, origin, view, pset, p);
}

}  // namespace dauntless::combat
