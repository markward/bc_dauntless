#pragma once

// engine/systems/frames.py's point helpers over the Set rows' frames
// (frames_table.h; Stage 11+12 Task A3), shared by the native render feeds
// (beam_feed.cc, torpedo_feed.cc, render_feed.cc) and frames_table.cc.
// Internal to the combat library; included only AFTER the including
// source's `#pragma clang fp contract(off)`.
//
// Every helper throws FramesUnanswerable (a std::invalid_argument) where the
// rows cannot answer as the deleted per-frame table did: a set handle with
// no live Set row; (FramesOutsideManager) a set outside App.g_kSetManager
// (SetRow::set_in_manager 0: the table, built from the manager's sets, had
// no entry for it, though frames.py would answer); (FramesUnresolved) a set
// whose frame_of raised at its door. The feeds skip that item (counted
// "frames"). -1 is Python's None.

#include <optional>
#include <stdexcept>
#include <string>

#include "dauntless/combat/frames_table.h"
#include "dauntless/combat/mirror.h"
#include "geometry_internal.h"

namespace dauntless::combat::detail {

struct FramesUnanswerable : std::invalid_argument {
    using std::invalid_argument::invalid_argument;
};
// A set whose frame is kFrameUnresolved: frame_of raised at the door, so
// Python's frame_of(set) raises here too.
struct FramesUnresolved : FramesUnanswerable {
    using FramesUnanswerable::FramesUnanswerable;
};
// A set outside the set manager (SetRow::set_in_manager 0).
struct FramesOutsideManager : FramesUnanswerable {
    using FramesUnanswerable::FramesUnanswerable;
};

[[noreturn]] inline void frames_unanswerable(const char* why) {
    throw FramesUnanswerable(std::string("combat frames: ") + why);
}

// frame_of(pSet): None for a non-set (-1); else the set's row, whose
// set_frame_sys / set_frame_anchor are the frame.
inline const SetRow* frame_of(const Mirror& m, int64_t s) {
    if (s == -1) return nullptr;
    const SetRow* r = s < 0 ? nullptr : m.set(s);
    if (r == nullptr) frames_unanswerable("set handle unnamed");
    if (r->set_in_manager == 0)
        throw FramesOutsideManager(
            "combat frames: the set is not in the set manager");
    if (r->set_frame_sys == kFrameUnresolved)
        throw FramesUnresolved("combat frames: the set's frame is unresolved");
    return r;
}

// THE FRAME RULE's combat-library copy (final review W-6): the host's one
// copy over Set objects is native/src/host/frames_rows.h offset_between_sets
// (the reconcile and the audio pump); this one refuses a set outside the set
// manager and an unnamed handle, as the deleted per-frame tables had none.
// offset_between(set_a, set_b): `set_a is set_b` -> _ZERO when it is a Set
// (without resolving its frame), else None; different frames -> None (an
// own frame, kFrameOwn, is never another set's); else
// tuple(b - a for a, b in zip(fa.anchor_gu, fb.anchor_gu)).
inline std::optional<Vec3> offset_between(const Mirror& m, int64_t a,
                                          int64_t b) {
    if (a == b) {
        if (a == -1) return std::nullopt;
        if (a < 0 || !m.set(a)) frames_unanswerable("set handle unnamed");
        return Vec3{0.0, 0.0, 0.0};
    }
    const SetRow* fa = frame_of(m, a);
    const SetRow* fb = frame_of(m, b);
    if (!fa || !fb || fa->set_frame_sys < 0 ||
        fa->set_frame_sys != fb->set_frame_sys)
        return std::nullopt;
    const Vec3& aa = fa->set_frame_anchor;
    const Vec3& ab = fb->set_frame_anchor;
    return Vec3{ab[0] - aa[0], ab[1] - aa[1], ab[2] - aa[2]};
}

// in_view(view, pSet, x, y, z): None outside the viewed frame; the point
// untouched for an offset `== _ZERO` (so -0.0 counts, and a -0.0 coordinate
// survives); else p + off per axis.
inline std::optional<Vec3> in_view(const Mirror& m, int64_t view, int64_t pset,
                                   const Vec3& p) {
    const std::optional<Vec3> off = offset_between(m, view, pset);
    if (!off) return std::nullopt;
    if (is_zero_offset(*off)) return p;
    return Vec3{p[0] + (*off)[0], p[1] + (*off)[1], p[2] + (*off)[2]};
}

// view_to_render(p) for a point (not None): p untouched when the origin
// `== _ZERO`, else p - origin per axis.
inline Vec3 view_to_render(const Vec3& origin, const Vec3& p) {
    if (is_zero_offset(origin)) return p;
    return Vec3{p[0] - origin[0], p[1] - origin[1], p[2] - origin[2]};
}

// to_render(view, pSet, x, y, z) = view_to_render(in_view(...)).
inline std::optional<Vec3> to_render(const Mirror& m, const Vec3& origin,
                                     int64_t view, int64_t pset,
                                     const Vec3& p) {
    const std::optional<Vec3> v = in_view(m, view, pset, p);
    if (!v) return std::nullopt;
    return view_to_render(origin, *v);
}

// view_offset(pSet): offset_between(viewing_set(), pSet), None for None or
// _ZERO (and for pSet None).
inline std::optional<Vec3> view_offset(const Mirror& m, int64_t view,
                                       int64_t pset) {
    if (pset == -1) return std::nullopt;
    const std::optional<Vec3> off = offset_between(m, view, pset);
    if (!off || is_zero_offset(*off)) return std::nullopt;
    return off;
}

}  // namespace dauntless::combat::detail
