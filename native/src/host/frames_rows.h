// native/src/host/frames_rows.h
//
// THE FRAMES TABLE ON THE SET ROW, host side (native App layer Stage 11+12
// Task A3; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-
// design.md §4.2 A3, ruling 9; our design).
//
// engine/systems/frames.py's frame_of(set) lives on every Set row
// (SetRow::set_frame_sys / set_frame_anchor, the combat library's
// frames_table.h), written by its one door, native_combat.push_set_frame
// (SetClass.SetName, region_hooks.mark_mapped, a Set's registration,
// resolve.reset_cache's re-push of every live set). This file owns what the
// combat library cannot (it names no system and holds no Python):
//
//   * the interned system ids: a frame key's system name -> a small id,
//     process-wide, never reissued (two sets share a system frame exactly
//     when their ids are equal and >= 0; ids are this process's, never
//     compared across runs: only equality is observable);
//   * frame_of / offset_between over cb::mirror() (frames_table.h's rule);
//   * the VIEWED SET, a scalar: frames.viewing_set()'s Set handle, pushed
//     once a frame by host_loop._push_frame_view before its first reader
//     (the scene reconcile). -1: nothing viewed, a row-less view, or a row
//     freed since the push (view_handle() re-checks it).
//
// Bindings (install):
//   frame_system_id(name) -> int          the interned id of a system name
//   combat_set_system_frame(h, sys, anchor)
//                                         the row write (push_set_frame)
//   frame_of_set(h) -> (sys, ax, ay, az)  ValueError: no live Set row
//   frame_offset(a, b) -> (x, y, z)|None  frames.offset_between's rule;
//                                         ValueError: an unnamed handle or
//                                         an unresolved frame (where
//                                         Python's frame_of raised)
//   frame_view_set(set_or_None)           the viewed-set push
//   frame_view_handle() -> int            the viewed Set handle, -1 none
#pragma once

#include <cstdint>
#include <optional>
#include <string>

#include <pybind11/pybind11.h>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::frames_rows {

// The id of `system` (a frame key's system name), interned on first use.
std::int64_t system_id(const std::string& system);

struct Frame {
    std::int64_t sys = dauntless::combat::kFrameOwn;
    dauntless::combat::Vec3 anchor{0.0, 0.0, 0.0};
};

// The Set row `set`'s frame. std::invalid_argument: no live Set row.
Frame frame_of(std::int64_t set);

// frames.offset_between(a, b) over the rows (-1 None): nullopt for None.
// std::invalid_argument for an unnamed handle or an unresolved frame.
std::optional<dauntless::combat::Vec3> offset_between(std::int64_t a,
                                                      std::int64_t b);

// The viewed set: its handle as pushed, -1 for none / row-less / freed.
void set_view(std::int64_t set);
std::int64_t view_handle();

void install(pybind11::module_& m);

}  // namespace dauntless::host::frames_rows
