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
//   * the set-manager membership on each Set row (SetRow::set_in_manager):
//     written at the manager's doors -- the set order push of
//     SetManager._sets (set_index_bindings.cc set_index_set_order: the old
//     order's sets cleared, the new one's set) and a Set's frame push
//     (set_index_member_push: a row made while its set is already in the
//     manager). The render feeds, the collision step and frame_offset
//     refuse a set outside the manager, as the deleted per-frame tables
//     (built from the manager's sets) had no entry for it; each reader
//     first syncs a replaced App.g_kSetManager (sync_manager);
//   * the host's frame rule over Set objects and the SIM pose read
//     (offset_between_sets, sim_world_location: below), shared by the
//     scene reconcile and the attached-source pump;
//   * the VIEWED SET, a scalar: frames.viewing_set()'s Set handle. Its
//     readers are the native chunk tick (debris_chunks.cc) and the
//     collision walk's stops (collision_stops.cc), both after host_loop.
//     _run_frame_sim's push right before the chunk tick (dc.tick);
//     host_loop._push_frame_view pushes it again once a frame, live or
//     frozen, before the scene reconcile, which reads no scalar (it is
//     handed the view: D3-1). -1: nothing viewed, a row-less view, or a
//     row freed since the push (view_handle() re-checks it).
//
// Bindings (install):
//   frame_system_id(name) -> int          the interned id of a system name
//   test_set_row_put(set, set_in_manager=, frame=, profile_frame=)
//                                         TEST ONLY: the Set rows' family put
//                                         (the row frame's write itself is
//                                         push_set_frame's, set_frames.h)
//   frame_of_set(h) -> (sys, ax, ay, az)  ValueError: no live Set row
//   frame_offset(a, b) -> (x, y, z)|None  frames.offset_between's rule;
//                                         ValueError: an unnamed handle, a
//                                         set outside the set manager, or
//                                         an unresolved frame (where
//                                         Python's frame_of raised)
//   frame_view_set(set_or_None)           the viewed-set push
//   frame_view_handle() -> int            the viewed Set handle, -1 none
//   (set_index_bindings.cc, beside set_index_set_order, which owns the
//   order:)
//   set_index_offmain_drain() -> bool     settle a deferred membership
//                                         (native_combat.drain(); main
//                                         thread, RuntimeError off it)
#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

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

// sets.current_manager_sync made natively (aitree::sets_manager_sync): a
// replaced App.g_kSetManager is registered (its order pushed, so the
// membership follows) before a reader reads set_in_manager. GIL held;
// throws pybind11::error_already_set on a Python error.
void sync_manager();

// The row handle `set` carries (native_base.h), or -1 (none).
std::int64_t handle_of(pybind11::handle set);

// set_in_manager = `v` on the live Set row of each object in `sets`.
void mark_members(const std::vector<pybind11::object>& sets, std::int64_t v);

// set_in_manager on `set`'s live row: 1 when it is in `order` (identity).
void refresh_member(pybind11::handle set,
                    const std::vector<pybind11::object>& order);

// THE MEMBERSHIP'S OFF-MAIN RULE (Track A+B fix round 1, ruling AB-2; our
// design). A set order pushed OFF the main thread (a mod
// thread's AddSet / RemoveSet: a real off-main caller) swaps the order at
// once -- no compute reads it, as before Task A3 -- but writes no Set row:
// a released compute (kernel M) writes the mirror and bumps its epoch, and
// so would set_i. The membership is DEFERRED (defer_members) and settled on
// the main thread, whole, from the order as it is THEN (settle_members:
// every live Set row's set_in_manager = whether its set is in `order`), by
// the first of: native_combat.drain() (set_index_offmain_drain, beside the
// transform store's drain: once a tick at the latest) or the next
// main-thread set order push (whose incremental marks alone would miss a
// set the off-main order dropped). Invisible until then, as the store's
// queued writes (store_offmain.h). Holds no Python object: nothing for the
// resets to drop.
void defer_members();
bool members_deferred();
// Settle a deferral against `order` (main thread; the compute tripwire):
// true when one was pending.
bool settle_members(const std::vector<pybind11::object>& order);

// The viewed set: its handle as pushed, -1 for none / row-less / freed.
void set_view(std::int64_t set);
std::int64_t view_handle();

// ── THE HOST FRAME RULE over Set OBJECTS (final review W-6; our design) ──
// The one host copy of frames.offset_between and of the SIM pose read that
// the scene reconcile (render_reconcile.cc) and the attached-source pump
// (audio_attach.cc) share; each keeps its own counts (passed in) and its
// own handling of a raised read and of a returned point.
//
// offset_between_sets(a, b, rowless_offsets): frames.offset_between(a, b)
// over the Set rows (kept by push_set_frame's doors: ruling 9), Python's
// rule -- the combat library's frames_internal.h detail::offset_between
// without its set-manager membership refusal (Python's offset_between asks
// none, and a viewed set outside the manager must still answer) -- one
// set: zeros; two sets: the same system frame (an interned id >= 0, equal)
// gives anchor_b - anchor_a, any other pair None (nullopt). A set with no
// live Set row (no row, another kind, a row freed since), or whose frame is
// unresolved (frame_of raised at its door), is a counted REFUSAL (T20 slice
// 20-Xb X-2, Ruling T20-26): nullopt, `rowless_offsets` counted, one log
// line per reason through THE ONCE TABLE (dev_log.h); no Python
// offset is asked (every App Set has a row). GIL held; a Python error
// throws pybind11::error_already_set.
std::optional<dauntless::combat::Vec3> offset_between_sets(
    PyObject* a, PyObject* b, std::int64_t& rowless_offsets);

// sim_world_location(obj, entry, out, point): `obj.GetWorldLocation()`, the
// SIM pose, for an ObjectClass (routed by TYPE, objects::is_object_class:
// Ruling CPA-17 OD-A1; a patched or overridden GetWorldLocation is never
// called). Its C getter's body runs here: `self._xform` read, the transform
// store's position, as getters_rosters.cc planet_location reads it --
// kDoubles, `out` filled (no point built). Where the getter builds its
// point its own way, kPoint with the returned object in `point`, for the
// caller to read. kRaised: the read raised, the Python error set (the
// reconcile propagates it; the pump drops the record on an Exception).
// An `obj` that is no ObjectClass has no native record and no Python path:
// RuntimeError "<entry>: no native record (<type>)", thrown as
// pybind11::error_already_set (both callers check the thread at their door,
// before this; neither can hand one today: the set index's ship records
// and the pump's row owners are ObjectClass by construction).
enum class SimLocation { kDoubles, kPoint, kRaised };
SimLocation sim_world_location(PyObject* obj, const char* entry,
                               dauntless::combat::Vec3& out,
                               pybind11::object& point);

void install(pybind11::module_& m);

}  // namespace dauntless::host::frames_rows
