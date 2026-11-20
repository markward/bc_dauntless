#pragma once

#include <cstdint>
#include <optional>

#include "dauntless/combat/mirror.h"

// The frames table on the Set row (native App layer Stage 11+12, Task A3;
// spec 2026-11-20-native-app-stage11-12-design.md §4.2 A3, ruling 9).
// engine/systems/frames.py's frame_of(set) is written onto every Set row by
// its one door (native_combat.push_set_frame: SetClass.SetName,
// region_hooks.mark_mapped, a Set's registration, resolve.reset_cache):
// SetRow::set_frame_sys (an interned system id, kFrameOwn, kFrameUnresolved)
// and set_frame_anchor. Two sets share a frame exactly when both ids are
// equal and >= 0, or they are the same set (frames.offset_between). The
// readers here, and frames_internal.h's for the feeds in this library,
// read those rows; no per-frame table is built.

namespace dauntless::combat {

// frames.offset_between(set_a, set_b) over the rows. `a`, `b`: Set handles
// as an Object row's _containing_set holds them (-1 None).
//   ok          `out` holds the offset (exact zeros for one set)
//   none        Python returns None: another frame, or a None set
//   unresolved  a set whose frame_of raised at its door (kFrameUnresolved):
//               Python would raise here
//   outside     a set outside App.g_kSetManager (SetRow::set_in_manager 0):
//               the deleted per-frame table had no entry for it
//   unnamed     a handle naming no live Set row (-2, stale)
// Same handle: zeros for a live Set (its frame never resolved, as `a is b`
// short-cuts), None for -1. Otherwise both frames are looked up in Python's
// order (a, then b) before either None decides.
enum class FrameStatus : int32_t { ok, none, unresolved, outside, unnamed };
FrameStatus frame_offset(const Mirror& m, int64_t a, int64_t b, Vec3& out);

// frames.to_render(view, pSet, *p): `p` (in pSet's coordinates) in RENDER
// space, or nullopt (Python's None: another frame, -1 for either set).
// Throws std::invalid_argument (frames_internal.h FramesUnanswerable) where
// the rows cannot answer as the deleted table did: a set handle with no
// live Set row, a set outside the set manager, or one whose frame is
// unresolved. For readers outside this library
// (the host's VFX feeds); the feeds here use frames_internal.h directly.
std::optional<Vec3> frames_to_render(const Mirror& m, const Vec3& origin,
                                     int64_t view, int64_t pset,
                                     const Vec3& p);

}  // namespace dauntless::combat
