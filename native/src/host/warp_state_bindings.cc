// native/src/host/warp_state_bindings.cc -- see warp_state_bindings.h.
//
// THE WARP-STATE STEP'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the warp states' step, the
// dewarp sub-step and the warp-in constants (warp_in_step.h). One module-
// body block, an install called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "warp_state_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "combat_write_apply.h"
#include "compute_release.h"
#include "set_index_bindings.h"
#include "store_offmain.h"
#include "subsystems_native.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/warp_in_step.h"

namespace py = pybind11;

namespace warp_state_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The warp-state step (warp_in_step.h; native App layer Stage 4d
        // Task 5) ─────────────────────────────────────────────────────────
        // warp_state.tick_warp_states at gl.warp_states: the warp_active
        // roster read whole at the call (every set in order, each set's
        // members in `_objects` order, multiplicity kept; a member is
        // admitted on the row's slide or transition, -1 for one with no
        // row), then warp_in_step per handle in that order
        // (warp_in_step_all: the loop is the library's, so one release
        // covers it; Stage 11+12 Task B1). No Python runs in between and
        // no event is emitted. Admission read at the
        // snapshot is exact: a step only ever clears a slide or a
        // transition, so it never makes a later member admissible, and a
        // later member an earlier step cleared reads nothing to do.
        m.def("combat_warp_states_step",
              [](double dt) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_warp_states_step");
                  namespace wi = cb::warp_in;
                  const roster::Handles ships =
                      roster::handles_of(roster::Kind::WarpActive, false);
                  const std::vector<wi::WarpStepRefused> r =
                      released_compute(ComputeSite::WarpStates, [&] {
                          return cb::warp_in::warp_in_step_all(
                              cb::mirror(), dauntless::transform_store(),
                              ships.rows, dt);
                      });
                  // The keep follows the handle: a slide this step ended
                  // wrote `_placement` -1 with no Python, and the deleted
                  // _end_dewarp_drive's `self._placement = None` dropped
                  // `_placement_keep` too (T20 slice 20-Xa fix round 1;
                  // 20-Xa review Y I-2). Back under the GIL, per roster
                  // ship, in roster order: its warp engine's keep goes when
                  // the record's placement is -1 (a -2 referent keeps it).
                  for (const std::int64_t h : ships.rows) {
                      const cb::ObjectRow* o = h < 0 ? nullptr : cb::mirror().object(h);
                      if (o == nullptr || o->_warp_engine_subsystem < 0) continue;
                      const std::int64_t sub = o->_warp_engine_subsystem;
                      const cb::SubsystemRow* srow = cb::mirror().subsystem(sub);
                      if (srow == nullptr || srow->warp()._placement != -1) continue;
                      PyObject* sobj = dauntless::host::rowobj::get(sub);
                      if (sobj == nullptr) continue;
                      const int rc = dauntless::host::subsystems::we_drop_placement_keep(sobj);
                      Py_DECREF(sobj);
                      if (rc < 0) throw py::error_already_set();
                  }
                  py::list refused;
                  for (const wi::WarpStepRefused& x : r)
                      refused.append(py::make_tuple(
                          x.handle, wi::warp_refusal_name(x.why),
                          x.not_stock));
                  return refused;
              },
              py::arg("dt"),
              "One native warp-state step (warp_in_step.h) over the "
              "warp_active roster for a tick of `dt`: [(ship handle, "
              "reason, the not-stock handle or -1)] for each ship refused "
              "(nothing of it written).");
        m.def("combat_warp_sub_step",
              [](std::int64_t sub, double dt, int part) {
                  namespace wi = cb::warp_in;
                  dauntless::host::store_offmain::require_main(
                      "combat_warp_sub_step");
                  wi::WarpStepResult r;
                  if (part == 0)
                      r = wi::dewarp_drive_step(
                          cb::mirror(), dauntless::transform_store(), sub,
                          dt);
                  else if (part == 1)
                      r = wi::transition_step(cb::mirror(), sub, dt);
                  else
                      throw std::invalid_argument(
                          "combat_warp_sub_step: part must be 0 (the "
                          "slide) or 1 (the transition)");
                  return py::make_tuple(wi::warp_refusal_name(r.refusal),
                                        r.not_stock);
              },
              py::arg("sub"), py::arg("dt"), py::arg("part"),
              "One warp engine's step_dewarp_drive (part 0) or "
              "tick_transition (part 1) natively: (reason, the not-stock "
              "handle or -1); reason 'none' when it ran.");
        m.def("combat_warp_in_constants",
              [] {
                  namespace wi = cb::warp_in;
                  return py::make_tuple(wi::kDriveSeconds, wi::kLandEpsilon,
                                        wi::kNotWarping, wi::kWorldSpace,
                                        wi::kDyingThreshold);
              },
              "(DEWARP_DRIVE_SECONDS, _LAND_EPSILON, WES_NOT_WARPING, "
              "DIRECTION_WORLD_SPACE, DYING_THRESHOLD): warp_in_step.h's "
              "twins of the Python constants (pinned equal by a test).");
}

}  // namespace warp_state_bindings
