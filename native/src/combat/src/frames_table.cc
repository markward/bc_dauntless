// The frames table on the Set row (frames_table.h): frame_offset and
// frames_to_render for readers outside this library (the host's frames_rows
// and VFX feeds, native/src/host/{frames_rows,vfx_tables}.cc), through the
// same helpers the beam and torpedo feeds use (frames_internal.h), so there
// is one copy of the rule in this library (final review W-6: the host's
// copy over Set objects, which asks Python where a row cannot answer and
// refuses no set outside the manager, is native/src/host/frames_rows.h
// offset_between_sets).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/frames_table.h"

#include "frames_internal.h"

namespace dauntless::combat {

FrameStatus frame_offset(const Mirror& m, int64_t a, int64_t b, Vec3& out) {
    try {
        const std::optional<Vec3> off = detail::offset_between(m, a, b);
        if (!off) return FrameStatus::none;
        out = *off;
        return FrameStatus::ok;
    } catch (const detail::FramesUnresolved&) {
        return FrameStatus::unresolved;
    } catch (const detail::FramesOutsideManager&) {
        return FrameStatus::outside;
    } catch (const detail::FramesUnanswerable&) {
        return FrameStatus::unnamed;
    }
}

std::optional<Vec3> frames_to_render(const Mirror& m, const Vec3& origin,
                                     int64_t view, int64_t pset,
                                     const Vec3& p) {
    return detail::to_render(m, origin, view, pset, p);
}

}  // namespace dauntless::combat
