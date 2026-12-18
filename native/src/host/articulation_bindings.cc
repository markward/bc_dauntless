// native/src/host/articulation_bindings.cc -- see articulation_bindings.h.
//
// THE ARTICULATION BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12;
// Mark 2026-12-02: the scope is split per system): the articulation
// inputs' test read and the articulation step's state reads. One
// module-body block, an install called at its old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "articulation_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;

// An articulation pose as Python's part_pose stores one: ((R row 0), (row
// 1), (row 2)), (tx, ty, tz)) -- what combat_art_poses / _transitions hand
// back for the owned pose state (Stage 3c Task 13).
static py::tuple art_pose_value(const dauntless::combat::RigPose& p) {
    return py::make_tuple(
        py::make_tuple(py::make_tuple(p.r[0], p.r[1], p.r[2]),
                       py::make_tuple(p.r[3], p.r[4], p.r[5]),
                       py::make_tuple(p.r[6], p.r[7], p.r[8])),
        py::make_tuple(p.t[0], p.t[1], p.t[2]));
}

namespace articulation_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── Articulation inputs (native App layer Stage 3c, Task 11; spec
        // 2026-11-14-native-app-stage3c-motion-design.md §6.2) ───────────
        // Pushed by the C pushes (mirror_globals.h push_player,
        // part_slots.h push_art_detached) and, since C runtime phase 2 Task
        // 16, by articulation_native.cc (the rig store, the dev override, a
        // ship's leaf). TEST ONLY: the rig the store pushed for a leaf
        // (named off the generic combat_get_ prefix by T20 slice 20-G5b; it
        // reads a leaf's rig, not a row field, so it is no combat_dump
        // read). The rig is COPIED before any Python object is built
        // (CPA-66: a collection's callback may run Python that sets or
        // resets a rig; fix round 1, review X m-1).
        m.def("art_rig_pushed",
              [](const std::string& leaf) -> py::object {
                  std::optional<cb::Rig> held;
                  if (const cb::Rig* r = cb::mirror().rig(leaf)) held = *r;
                  if (!held) return py::none();
                  const cb::Rig& rig = *held;
                  py::list out;
                  for (const auto& p : rig) {
                      py::dict poses;
                      for (int s = 0; s < cb::kArtStates; ++s) {
                          const cb::RigPose& q = p.poses[s];
                          poses[py::str(cb::art_state_name(s))] =
                              py::make_tuple(
                                  py::make_tuple(q.r[0], q.r[1], q.r[2],
                                                 q.r[3], q.r[4], q.r[5],
                                                 q.r[6], q.r[7], q.r[8]),
                                  py::make_tuple(q.t[0], q.t[1], q.t[2]));
                      }
                      py::object anchor = py::none();
                      if (p.has_anchor)
                          anchor = py::make_tuple(p.anchor[0], p.anchor[1],
                                                  p.anchor[2]);
                      out.append(py::make_tuple(
                          p.name, anchor, p.transition_seconds, poses,
                          py::make_tuple(p.rot_spread, p.trans_spread)));
                  }
                  return out;
              },
              py::arg("leaf"),
              "TEST ONLY: the rig the store pushed for `leaf`: per part, in "
              "rig order, (name, anchor xyz or None, transition_seconds, "
              "{state: (r9 row-major, t3)}, (rotation spread, anchor-travel "
              "spread)), every state present; None for none.");
        // ── The articulation step's state (Stage 3c Task 12; mirror.h
        // ArtShipState, articulation_step.h) ─────────────────────────────
        // The audit's read: a lookup that never interns a leaf it has not
        // seen (leaf_id would add one, and a slot in the rig store).
        m.def("combat_rig_unrepresentable",
              [](const std::string& leaf) {
                  const cb::Mirror& mi = cb::mirror();
                  return mi.rig_unrepresentable(leaf);
              },
              py::arg("leaf"));
        m.def("combat_rig_leaves", [] { return cb::mirror().rig_leaves(); },
              "Every leaf the mirror holds a rig (or an unrepresentable "
              "mark) for.");
        m.def("combat_art_refusal_names", [] {
                  py::list out;
                  using cb::articulation::ArtRefusal;
                  for (int i = 0; i < static_cast<int>(ArtRefusal::kCount);
                       ++i)
                      out.append(cb::articulation::art_refusal_name(
                          static_cast<ArtRefusal>(i)));
                  return out;
              },
              "The articulation piece's refusal reasons, in code order.");
        // Stage 3c Task 13: the two dicts OWNED by the row (the record's
        // members since C runtime phase 2 Task 16: articulation_native.h is
        // their engine reader / writer). A whole-value write of one dict,
        // parsed before anything is stored; None: the attribute is absent.
        // The reads: a fresh dict in dict order, values built here as
        // Python's tick_ship stored them -- a pose ((R rows), (t)), a
        // transition (pose0, state, u, duration) -- or None for an absent
        // dict.
        m.def("combat_art_poses",
              [](std::int64_t h) -> py::object {
                  const cb::ArtShipState& st = cb::mirror().art_state(h);
                  if (!st.poses_set) return py::none();
                  py::dict out;
                  for (const cb::ArtPoseEntry& e : st.poses)
                      out[py::str(e.name)] = art_pose_value(e.pose);
                  return out;
              },
              py::arg("handle"),
              "A ship's articulation poses: None (absent) or a fresh "
              "{name: (R rows, t)}.");
        m.def("combat_art_transitions",
              [](std::int64_t h) -> py::object {
                  const cb::ArtShipState& st = cb::mirror().art_state(h);
                  if (!st.transitions_set) return py::none();
                  py::dict out;
                  for (const cb::ArtTransition& e : st.transitions)
                      out[py::str(e.name)] = py::make_tuple(
                          art_pose_value(e.pose0),
                          cb::art_state_name(e.state), e.u, e.duration);
                  return out;
              },
              py::arg("handle"),
              "A ship's articulation transitions: None (absent) or a fresh "
              "{name: (pose0, state, u, duration)}.");
        m.def("combat_art_state",
              [](std::int64_t h) {
                  const cb::ArtShipState& st = cb::mirror().art_state(h);
                  auto r9 = [](const cb::RigPose& p) {
                      return py::make_tuple(p.r[0], p.r[1], p.r[2], p.r[3],
                                            p.r[4], p.r[5], p.r[6], p.r[7],
                                            p.r[8]);
                  };
                  auto t3 = [](const cb::RigPose& p) {
                      return py::make_tuple(p.t[0], p.t[1], p.t[2]);
                  };
                  py::list poses, trs;
                  for (const cb::ArtPoseEntry& e : st.poses)
                      poses.append(py::make_tuple(e.name, r9(e.pose),
                                                  t3(e.pose)));
                  for (const cb::ArtTransition& e : st.transitions)
                      trs.append(py::make_tuple(
                          e.name, r9(e.pose0), t3(e.pose0),
                          cb::art_state_name(e.state), e.u, e.duration));
                  // `unrepresentable` is always False: the state's mark went
                  // in Task 5 slice 5G (no writer made it); the slot stays
                  // (recorders keep their keys, CC-6).
                  return py::make_tuple(st.poses_set, st.transitions_set,
                                        false, poses, trs);
              },
              py::arg("handle"),
              "A ship's articulation state: (poses_set, transitions_set, "
              "unrepresentable, [(name, r9, t3)], [(name, r9, t3, state, u, "
              "duration)]), dict order.");
}

}  // namespace articulation_bindings
