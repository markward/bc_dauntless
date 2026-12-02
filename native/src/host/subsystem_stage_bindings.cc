// native/src/host/subsystem_stage_bindings.cc -- see subsystem_stage_bindings.h.
//
// THE SUBSYSTEM STAGE'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12;
// Mark 2026-12-02: the scope is split per system): the stage's kinds,
// its session type, its roster walk, its run and its skip counts. One
// module-body block, an install called at its old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "subsystem_stage_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "compute_release.h"
#include "damage_bindings.h"
#include "kernel_bindings.h"
#include "motion_bindings.h"
#include "set_index_bindings.h"
#include "store_offmain.h"
#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/subsystem_step.h"

namespace py = pybind11;

namespace subsystem_stage_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The subsystem stage (subsystem_step.h) ──────────────────────
        // One call per set runs the whole walk with no Python call (native
        // App layer Stage 3a): combat_subsys_run returns the session, whose
        // entries are already in the effect queue and whose repair
        // condition writes are already applied.
        m.def("combat_subsys_kinds", [] {
            py::dict pieces, effects, skips;
            for (int i = 0; i < static_cast<int>(cb::SubsystemPiece::kCount);
                 ++i)
                pieces[cb::subsystem_piece_name(
                    static_cast<cb::SubsystemPiece>(i))] = i;
            for (int i = 0; i < static_cast<int>(cb::SubsystemEffect::kCount);
                 ++i)
                effects[cb::subsystem_effect_name(
                    static_cast<cb::SubsystemEffect>(i))] = i;
            for (int i = 0; i < static_cast<int>(cb::SubsystemSkip::kCount);
                 ++i)
                skips[cb::subsystem_skip_name(
                    static_cast<cb::SubsystemSkip>(i))] = i;
            return py::make_tuple(pieces, effects, skips);
        }, "(pieces, entry kinds, skip reasons): name -> int.");
        py::class_<cb::SubsystemSession>(m, "combat_SubsystemSession")
            // The Object handles the walk ran, roster order (-1: no row).
            .def_readonly("ships", &cb::SubsystemSession::ships)
            .def_readonly("dt", &cb::SubsystemSession::dt)
            // THE ARTICULATION PIECE (subsystem_step.h): row handles in
            // roster order.
            .def_readonly("pose_changed", &cb::SubsystemSession::pose_changed)
            .def_readonly("flag_flipped", &cb::SubsystemSession::flag_flipped)
            .def_readonly("art_stepped", &cb::SubsystemSession::art_stepped)
            .def_property_readonly(
                "art_refusals",
                [](const cb::SubsystemSession& s) {
                    py::list out;
                    for (const auto& [pos, why] : s.art_refusals)
                        out.append(py::make_tuple(
                            pos, cb::articulation::art_refusal_name(
                                     static_cast<cb::articulation::ArtRefusal>(
                                         why))));
                    return out;
                },
                "The articulation piece's refusals: (ship position, reason "
                "name), walk order.")
            .def_property_readonly(
                "entry_counts",
                [](const cb::SubsystemSession& s) {
                    std::vector<std::int64_t> n(
                        static_cast<size_t>(cb::SubsystemEffect::kCount), 0);
                    for (const cb::SubsystemEntry& e : s.entries)
                        ++n[static_cast<size_t>(e.kind)];
                    return n;
                },
                "The entries the walk queued, by kind (combat_subsys_"
                "kinds()'s entry kinds index it).");
        // THE STAGE'S ROSTER (Stage 3e Task 8; roster::subsys_walk): the
        // native NonRockShips roster, a set at a time. mode START begins the
        // stage's walk (the set order as it begins) and reaches the first
        // set with ships; NEXT reaches the next one (snapshotted now, so
        // what the Python between two sets did to a later set is seen);
        // both return the reached set's handles (roster order, -1 for a
        // ship with no row), or None when no set is left (the walk is
        // over, nothing held). END drops a walk a raise left behind.
        m.def("combat_subsys_roster",
              [](int mode) -> py::object {
                  dauntless::host::store_offmain::require_main("combat_subsys_roster");
                  roster::Cursor& w = roster::subsys_walk();
                  if (mode == kMotionWalkEnd) {
                      w.clear();
                      return py::none();
                  }
                  if (mode == kMotionWalkStart)
                      w.begin(roster::Kind::NonRockShips);
                  else if (mode != kMotionWalkNext)
                      throw std::invalid_argument(
                          "combat_subsys_roster: mode " +
                          std::to_string(mode));
                  else if (w.sets.empty())
                      throw std::logic_error(
                          "combat_subsys_roster: no walk to go on with");
                  try {
                      if (!w.next_set()) {
                          w.clear();
                          return py::none();
                      }
                  } catch (...) {
                      w.clear();
                      throw;
                  }
                  return py::cast(w.handles);
              },
              py::arg("mode"),
              "The subsystem stage's roster (the native non-rock roster), "
              "a set at a time: mode native_subsystems._START / _NEXT -> "
              "the reached set's Object handles (-1: no row) or None (no "
              "set left); _END drops the walk.");
        m.def("combat_subsys_run",
              [](const std::optional<std::vector<std::int64_t>>& given,
                 double dt, py::object dmg_ctx) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_subsys_run");
                  // None: the set the stage's roster reached
                  // (combat_subsys_roster), copied: the walk runs with the
                  // GIL released, and the cursor is Python-reachable.
                  const roster::Cursor& w = roster::subsys_walk();
                  if (!given && w.pos.empty())
                      throw std::logic_error(
                          "combat_subsys_run: no set reached "
                          "(combat_subsys_roster first)");
                  const std::vector<std::int64_t> ships =
                      given ? *given : w.handles;
                  // The walk alone runs released (THE GIL RELEASE): it
                  // reads and writes the mirror only, and logs no write
                  // into Python; the entry appends and the repair batch
                  // below are CPython and keep the GIL.
                  cb::SubsystemSession s = released_compute(
                      ComputeSite::Subsystems, [&] {
                          return cb::subsystems::run(cb::mirror(), ships, dt);
                      });
                  // THE ENTRIES, in walk order: their state is already in
                  // the mirror (the rows own it), so they are queued now,
                  // whatever happens to the repair piece's entry batch
                  // below (rule F5).
                  subsys_append_entries(s.entries);
                  // The repair piece's condition writes (damage.h
                  // set_condition, killer None), every ship's: the rows
                  // own their values (Stage 3d), so only their entries are
                  // queued, in one batch, as combat_dmg_set_condition
                  // queues its own, under native_combat's damage applier
                  // context (its resolver).
                  if (!s.dmg.entries.empty()) {
                      PyObject* ctx = dmg_ctx.ptr();
                      if (!dmg_fast_ctx_ok(ctx)) {
                          s.dmg.clear();
                          throw std::runtime_error(
                              "subsystem stage: the damage applier context "
                              "is not usable (in use, or malformed)");
                      }
                      PyObject* done = dmg_fast_run(ctx, [&] {
                          damage_append_entries(s.dmg.entries, nullptr);
                          return DmgRun::Done;
                      });
                      s.dmg.clear();
                      if (done == nullptr) throw py::error_already_set();
                      Py_DECREF(done);
                  }
                  return s;
              },
              py::arg("ships"), py::arg("dt"), py::arg("dmg_ctx"),
              "One subsystem stage over `ships` (Object handles in roster "
              "order, -1 for a ship with no row; None: the set the stage's "
              "native roster reached, combat_subsys_roster) for a tick of "
              "`dt`: the whole walk (each ship's articulation piece last), "
              "its entries appended to the effect queue in walk "
              "order, then the repair piece's condition entries queued "
              "under `dmg_ctx` (native_combat._dmg_context()); the rows "
              "already own the condition values (Stage 3d).");
        m.def("combat_subsys_skips",
              [](const cb::SubsystemSession& s) {
                  py::list out;
                  for (const cb::SubsystemSkipRecord& k : s.skips)
                      out.append(py::make_tuple(
                          k.ship_pos, static_cast<int>(k.piece),
                          static_cast<int>(k.why), k.sub));
                  return out;
              },
              py::arg("session"),
              "The session's skips (subsystem_step.h THE SKIPS), in walk "
              "order: (ship_pos, piece, reason, subsystem handle or -1).");
        m.def("combat_subsys_skip_counts", [] {
            py::dict out;
            for (int p = 0; p < static_cast<int>(cb::SubsystemPiece::kCount);
                 ++p)
                for (int k = 0;
                     k < static_cast<int>(cb::SubsystemSkip::kCount); ++k) {
                    const auto n = cb::subsystems::skip_count(
                        static_cast<cb::SubsystemPiece>(p),
                        static_cast<cb::SubsystemSkip>(k));
                    if (n != 0)
                        out[py::make_tuple(
                            cb::subsystem_piece_name(
                                static_cast<cb::SubsystemPiece>(p)),
                            cb::subsystem_skip_name(
                                static_cast<cb::SubsystemSkip>(k)))] = n;
                }
            return out;
        }, "THE SKIPS, process-wide: {(piece, reason): count}, the non-zero "
           "ones, since the last combat_subsys_skip_counts_reset().");
        m.def("combat_subsys_skip_counts_reset",
              [] {
                  dauntless::host::store_offmain::require_main("combat_subsys_skip_counts_reset");
                  cb::subsystems::reset_skip_counts();
              },
              "Zero THE SKIPS' process-wide counts.");
}

}  // namespace subsystem_stage_bindings
