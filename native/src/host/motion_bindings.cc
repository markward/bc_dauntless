// native/src/host/motion_bindings.cc -- see motion_bindings.h.
//
// THE MOTION STAGE'S BINDINGS (kernel M), moved out of host_bindings.cc's
// combat mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice
// 3.12; Mark 2026-12-02: the scope is split per system): the impulse and
// motion constants, the motion trace, the motion step and the rock drift,
// the published poses, and the tractor force. Three module-body blocks,
// each an install called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "motion_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "compute_release.h"
#include "kernel_drivers.h"
#include "set_index_bindings.h"
#include "ship_motion_native.h"
#include "store_offmain.h"
#include "travel_native.h"
#include "dauntless/combat/impulse.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/motion_step.h"
#include "dauntless/combat/published_poses.h"
#include "dauntless/combat/tractor_force.h"

namespace py = pybind11;

namespace motion_bindings {

namespace cb = dauntless::combat;

void install_step(py::module_& m) {
        // impulse.cc's walk (impulse.h; the Python walk's answers are
        // tests/fixtures/impulse_vectors.json.gz). Used by tests and by nothing
        // in play (kernel M, the motion API and the live limits call the
        // C++ directly). ValueError: the mirror cannot answer.
        m.def("combat_impulse_fractions",
              [](std::int64_t ies) {
                  const cb::ImpulseFractions f =
                      cb::impulse_fractions(cb::mirror(), ies);
                  return py::make_tuple(f.online, f.output);
              },
              py::arg("ies_handle"),
              "(online, output) of impulse.cc's walk; -1 is no IES.");

        // Kernel M, the ship-motion step (motion_step.h): one
        // released_compute around motion_step alone. The kernel commits the
        // fields it writes to the mirror rows, which own them (native App
        // layer Stage 3c, spec 2026-11-14 section 4.1): nothing is written
        // back into a Python object. A row it cannot answer is a refusal
        // (section 4.3), returned with its reason for the count; a
        // row-less ship is one too (NoRow; native App layer Stage 3e Task
        // 6). ValueError: `begin` out of range.
        m.def("combat_motion_constants",
              [] {
                  return py::make_tuple(cb::kFallbackMaxAccel,
                                        cb::kBcImpulseTau);
              },
              "(kFallbackMaxAccel, kBcImpulseTau): motion_step.h's twins of "
              "the Python law's FALLBACK_MAX_ACCEL and BC_IMPULSE_TAU "
              "(pinned equal to their recorded values by "
              "tests/unit/test_native_motion_kernel.py).");
        // THE MOTION WALK (native App layer Stage 3c, Task 7; spec
        // 2026-11-14 section 4.5): the stage's rows from the native roster
        // (roster::Cursor: the non-rock ships of every set, iter_non_rock_
        // ships' order, each set snapshotted when reached), one kernel call
        // per segment, to the end of the last set. A WARP_ROW stop (a ship
        // with an in-system warp flight) is flown HERE, in C, outside the
        // released compute (C runtime phase 2 Task 15: travel_native.h
        // flight_step; no Python body): the flight may post ET_IN_SYSTEM_
        // WARP, whose SDK handlers run at once -- THE STOP-AND-CALLOUT (spec
        // section 10): the walk is stopped there, so the post keeps its
        // place in the motion. The flight owned the tick: no thrust
        // (motion_no_thrust), the walk resumes after the row; an AI flight
        // holding for its parts: AT the row, past its warp check. Either
        // re-scans the rest of the set from its snapshot first (classes and
        // handles read again: a handler may delete, retarget, create or
        // reclassify a ship), and the player's handle is asked again
        // (`player_of()`: a handler may change the player). A row whose
        // object was collected since its set was reached is stepped
        // natively past its warp check, its flight skipped (counted). A
        // raise drops the walk and propagates. Returns ([(handle, reason)
        // refused], kernel calls, warp rows flown, collected skips).
        // TEST ONLY: a trace of the walk in the records the deleted Python
        // driver's calls made (tests/unit/test_stage3e_roster_handles.py's
        // digest, recorded on HEAD 39094f406): ("seg", mode, stop, handle,
        // calls, refusals) where the Python driver's binding call returned
        // (mode 0 START, 1 after a flown row, 2 at a held one; stop 1 at a
        // warp row, 0 at the end), and ("stop", handle) where it ran
        // warp_flight.step (a resolved ship). None: off (the default).
        static py::object* motion_trace = new py::object();
        m.def("combat_motion_trace",
              [](py::object fn) { *motion_trace = std::move(fn); },
              py::arg("fn"),
              "TEST ONLY: call fn(record) at each of the motion walk's "
              "segment ends and warp stops (combat_motion_step), or None.");
        m.def("combat_motion_step",
              [](py::object player_of, double dt) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_motion_step");
                  roster::Cursor& w = roster::motion_walk();
                  std::vector<std::pair<std::int64_t, int>> refusals;
                  std::int64_t calls = 0, warp_rows = 0, collected = 0;
                  // The trace's segment (combat_motion_trace).
                  const bool tracing =
                      motion_trace->ptr() != nullptr && !motion_trace->is_none();
                  int seg_mode = 0;
                  std::int64_t seg_calls = 0, seg_refused = 0;
                  auto seg = [&](int stop, std::int64_t h) {
                      if (tracing)
                          (*motion_trace)(py::make_tuple("seg", seg_mode, stop, h,
                                                         seg_calls, seg_refused));
                      seg_calls = 0;
                      seg_refused = 0;
                  };
                  auto result = [&] {
                      py::list refused;
                      for (auto& [h, why] : refusals)
                          refused.append(py::make_tuple(h, why));
                      return py::make_tuple(refused, calls, warp_rows,
                                            collected);
                  };
                  auto player_handle = [&] {
                      return player_of().cast<std::int64_t>();
                  };
                  std::int64_t player = player_handle();
                  w.begin(roster::Kind::NonRockShips);
                  if (!w.next_set()) {
                      w.clear();
                      seg(0, -1);
                      return result();
                  }
                  std::int64_t begin = 0;
                  bool resume = false;
                  try {
                      for (;;) {
                          const std::vector<std::int64_t>& rows = w.handles;
                          w.at = -1;
                          cb::MotionResult r = released_compute(
                              ComputeSite::Motion, [&] {
                                  return cb::motion_step(
                                      cb::mirror(),
                                      dauntless::transform_store(), rows,
                                      player, dt, begin, resume);
                              });
                          ++calls;
                          ++seg_calls;
                          seg_refused += static_cast<std::int64_t>(r.refused.size());
                          for (const cb::MotionRefusal& f : r.refused)
                              refusals.emplace_back(
                                  w.handles[static_cast<std::size_t>(f.at)],
                                  static_cast<int>(f.reason));
                          if (r.stop != cb::MotionStop::Done) {
                              w.at = r.at;
                              const std::int64_t stopped =
                                  w.handles[static_cast<std::size_t>(r.at)];
                              seg(1, stopped);
                              PyObject* raw = roster::registered(stopped);
                              if (raw == nullptr) {
                                  ++collected;
                                  resume = true;
                              } else {
                                  py::object ship =
                                      py::reinterpret_steal<py::object>(raw);
                                  if (tracing)
                                      (*motion_trace)(py::make_tuple("stop", stopped));
                                  ++warp_rows;
                                  const bool flew =
                                      dauntless::host::travel::flight_step(
                                          ship.ptr(), dt);
                                  if (flew &&
                                      dauntless::host::ship_motion::no_thrust(
                                          ship.ptr(), false) < 0)
                                      throw py::error_already_set();
                                  resume = !flew;
                                  player = player_handle();
                              }
                              // The flight's callout may have run a motion
                              // stage of its own (a handler ticking the
                              // stage), which shares this cursor: its end
                              // cleared it. Nothing is left to resume.
                              if (w.at < 0 ||
                                  w.at >= static_cast<std::int64_t>(w.pos.size()))
                                  throw std::logic_error(
                                      "combat_motion_step: no stop to resume (a "
                                      "motion stage ran inside a warp row's "
                                      "callout)");
                              w.rescan_after(static_cast<std::size_t>(w.at),
                                             resume);
                              begin = resume ? w.at : w.at + 1;
                              seg_mode = resume ? 2 : 1;
                              continue;
                          }
                          if (!w.next_set()) break;
                          begin = 0;
                          resume = false;
                      }
                  } catch (...) {
                      w.clear();
                      throw;
                  }
                  w.clear();
                  seg(0, -1);
                  return result();
              },
              py::arg("player_of"), py::arg("dt"),
              "One motion stage by kernel M over the native roster, "
              "committed to the mirror rows, its in-system warp rows flown "
              "natively (travel_native.h): (refused, calls, warp_rows, "
              "collected_skips); refused: [(handle, reason)] rows passed "
              "over, nothing of them written, reason by "
              "native_motion.REASONS. `player_of()` gives the player's "
              "handle (-1 none), asked at the start and after each warp "
              "row.");
        // THE ROCK DRIFT STAGE (Stage 3c, Task 8; spec 2026-11-14 section
        // 4.5): gl.rock_motion's drift.step over every rock, in the native
        // Rocks roster's order (tests/helpers/rosters.py iter_rocks is its
        // test twin; one kernel call per set segment),
        // to the end: nothing stops it (a row-less rock is a refusal, NoRow,
        // since native App layer Stage 3e Task 6). START walks the stage;
        // END drops a walk a raise left behind. Returns ([(handle, reason)]
        // refused, kernel calls made) (Stage 3e Task 7: handles).
        m.def("combat_rock_drift_step",
              [](double dt, int mode) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_rock_drift_step");
                  roster::Cursor& w = roster::drift_walk();
                  std::vector<std::pair<std::int64_t, int>> refusals;
                  std::int64_t calls = 0;
                  auto result = [&] {
                      py::list refused;
                      for (auto& [h, why] : refusals)
                          refused.append(py::make_tuple(h, why));
                      return py::make_tuple(refused, calls);
                  };
                  if (mode == kMotionWalkEnd) {
                      w.clear();
                      return result();
                  }
                  if (mode != kMotionWalkStart)
                      throw std::invalid_argument(
                          "combat_rock_drift_step: mode " +
                          std::to_string(mode));
                  w.begin(roster::Kind::Rocks);
                  try {
                      while (w.next_set()) {
                          const std::vector<std::int64_t>& rows = w.handles;
                          const std::int64_t begin = 0;
                          cb::MotionResult r = released_compute(
                              ComputeSite::Motion, [&] {
                                  return cb::drift_rows(
                                      cb::mirror(),
                                      dauntless::transform_store(), rows, dt,
                                      begin);
                              });
                          ++calls;
                          for (const cb::MotionRefusal& f : r.refused)
                              refusals.emplace_back(
                                  w.handles[static_cast<std::size_t>(f.at)],
                                  static_cast<int>(f.reason));
                          if (r.stop != cb::MotionStop::Done)
                              throw std::logic_error(
                                  "combat_rock_drift_step: the drift walk "
                                  "stopped");
                      }
                  } catch (...) {
                      w.clear();
                      throw;
                  }
                  w.clear();
                  return result();
              },
              py::arg("dt"), py::arg("mode"),
              "The rock drift stage by kernel M over the native rock roster: "
              "(refused [(handle, reason)], calls); mode native_motion._START "
              "/ _END.");
        // Kernel M over explicit rows (tests: the kernel differentials):
        // one released_compute around motion_step alone, from rows[begin].
        // ValueError: `begin` out of range.
        m.def("combat_motion_step_rows",
              [](const std::vector<std::int64_t>& rows, std::int64_t player,
                 double dt, std::int64_t begin, bool resume) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_motion_step_rows");
                  cb::MotionResult r =
                      released_compute(ComputeSite::Motion, [&] {
                          return cb::motion_step(
                              cb::mirror(), dauntless::transform_store(),
                              rows, player, dt, begin, resume);
                      });
                  py::list refused;
                  for (const cb::MotionRefusal& f : r.refused)
                      refused.append(py::make_tuple(
                          f.at, static_cast<int>(f.reason)));
                  return py::make_tuple(static_cast<int>(r.stop), r.at,
                                        refused);
              },
              py::arg("handles"), py::arg("player"), py::arg("dt"),
              py::arg("begin"), py::arg("resume_past_warp"),
              "Kernel M from rows[begin], committed to the mirror rows "
              "(tests): (stop, at, refused) (native_motion.DONE / WARP_ROW; "
              "refused: [(row, reason)] rows passed over, nothing of them "
              "written, reason by native_motion.REASONS).");
}

void install_publish(py::module_& m) {
        // The published-pose buffer (published_poses.h): the motion stage's
        // last act copies each ship row's pose and velocity here, tagged
        // with the tick. GIL held: one short copy, mirror unwritten. With
        // `handles` None the rows are the native non-rock roster's (the
        // stage's; roster::handles_of), -1 for a ship with no row.
        // Held by policy, not released (spec 2026-11-20 ruling 5: few
        // coarse release points; this is a µs copy).
        m.def("combat_motion_publish",
              [](const std::optional<std::vector<std::int64_t>>& handles,
                 std::int64_t tick) {
                  dauntless::host::store_offmain::require_main("combat_motion_publish");
                  const std::vector<std::int64_t> rows =
                      handles ? *handles
                              : roster::handles_of(
                                    roster::Kind::NonRockShips, false)
                                    .rows;
                  cb::published_poses().publish(
                      cb::mirror(), dauntless::transform_store(), rows,
                      tick);
              },
              py::arg("handles"), py::arg("tick"),
              "Replace the published-pose buffer with these Object handles' "
              "poses (None: the native non-rock roster's), tagged `tick` "
              "(-1 and stale handles skipped).");
        m.def("combat_motion_published",
              [] {
                  const cb::PublishedPoses& pp = cb::published_poses();
                  py::list out;
                  for (const cb::PublishedPose& p : pp.all())
                      out.append(py::make_tuple(
                          p.object,
                          py::make_tuple(p.pos[0], p.pos[1], p.pos[2]),
                          py::make_tuple(p.rot[0], p.rot[1], p.rot[2],
                                         p.rot[3], p.rot[4], p.rot[5],
                                         p.rot[6], p.rot[7], p.rot[8]),
                          py::make_tuple(p.vel[0], p.vel[1], p.vel[2])));
                  return py::make_tuple(pp.tick(), out);
              },
              "(tick, [(handle, pos3, rot9, vel3), ...]): the published "
              "buffer (tests).");
        m.def("combat_motion_published_clear",
              [] {
                  dauntless::host::store_offmain::require_main("combat_motion_published_clear");
                  cb::published_poses().clear();
              });
        // The read window (published_poses.h): publish opens it, this
        // closes it (native_motion.close_published).
        m.def("combat_motion_published_close",
              [] {
                  dauntless::host::store_offmain::require_main("combat_motion_published_close");
                  cb::published_poses().close();
              });
        m.def("combat_motion_published_open",
              [] { return cb::published_poses().is_open(); });
        m.def("combat_pose_read",
              [](std::int64_t h) {
                  const auto& t = cb::combat_pose(cb::mirror(), h);
                  return py::make_tuple(
                      py::make_tuple(t.pos[0], t.pos[1], t.pos[2]),
                      py::make_tuple(t.rot[0], t.rot[1], t.rot[2], t.rot[3],
                                     t.rot[4], t.rot[5], t.rot[6], t.rot[7],
                                     t.rot[8]));
              },
              py::arg("h"),
              "(pos3, rot9): the pose the combat kernels read for Object "
              "handle h right now -- published inside the read window, "
              "else live (tests).");
}

void install_tractor(py::module_& m) {
        // ── The tractor force (tractor_force.h) ──────────────────────────
        // One step over Object handles (host order, -1 for a ship with no
        // row; None: the native roster, roster::handles_of), writing the
        // transform store and, for each target HOLD damps, its row's
        // `_velocity` (native App layer Stage 3c, Task 7). Returns
        // (zero_velocity, captures, applied, skipped, row_less): the
        // targets HOLD damped, the engage geometry captured -- (system,
        // kind 1 hold_point / 2 tow_offset, (x, y, z)), already in the
        // mirror -- the firing projectors applied, the tractors the mirror
        // could not name, and the roster's ships with no Object row (left
        // out; 0 for explicit handles). The step runs with the GIL released
        // (Stage 11+12 Task B1): the roster before, the result after.
        // THE MAIN-THREAD RULE first (CPA-53; final review m2).
        m.def("combat_tractor_force_step",
              [](const std::optional<std::vector<std::int64_t>>& handles, double dt) {
                  dauntless::host::store_offmain::require_main("combat_tractor_force_step");
                  return dauntless::host::kbind::tractor_force_step(handles, dt);
              },
              py::arg("ship_handles"), py::arg("dt"),
              "One tractor force step (motion.tractors) over these Object "
              "handles, or with None the native roster's (every ship of "
              "every set, rocks included: iter_ships' order).");
}

}  // namespace motion_bindings
