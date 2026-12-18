// native/src/host/sensor_kernel_bindings.cc -- see sensor_kernel_bindings.h.
//
// THE SENSOR KERNEL'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the detection kernel's skip
// counts, can_detect and its pieces, the occlusion and latch state, the step
// memo's clear, and the kernel's TEST-ONLY seams (sensor_detect.h). One
// module-body block, an install called at its old place in PYBIND11_MODULE.
// Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "sensor_kernel_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "native_base.h"
#include "store_offmain.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/sensor_detect.h"

namespace py = pybind11;

namespace sensor_kernel_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The detection kernel (sensor_detect.h) ───────────────────────
        // The HANDLE-LEVEL bindings (tests, recorders, the audit): each is
        // the kernel function of the same name, for Object row handles and
        // the clocks given. ValueError is the kernel's refusal: a ref the
        // query reached is unrepresentable (-2) or gone, a transform is
        // invalid, the nebula noise met a non-finite value, or the mirror
        // cannot prove the rule's answer. The engine's public names
        // (sensor_detection.can_detect, ...) are the object-level entries
        // of sensor_queries.cc ("sensor_<query>"), not these. Named
        // sensor_kernel_* since T20 slice 20k-c (Ruling CPA-48 N-1).
        // sensor_detect.h SensorSkips: set-list members can_detect skipped
        // because the mirror cannot name them, by list.
        m.def("combat_sensor_skip_counts", [] {
            const auto& s = cb::sensor_skips();
            py::dict d;
            d["rock_members"] = s.rock_members;
            d["concealment_nebulae"] = s.concealment_nebulae;
            d["jammed_nebulae"] = s.jammed_nebulae;
            return d;
        });
        m.def("combat_sensor_reset_skip_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_sensor_reset_skip_counts");
                  cb::sensor_skips() = cb::SensorSkips{};
              });
        m.def("sensor_kernel_can_detect",
              [](std::int64_t obs, std::int64_t tgt, double now, bool use_memo,
                 std::optional<double> dist_sq, bool apply_concealment,
                 std::optional<double> concealment,
                 std::optional<double> occ_now) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_can_detect");
                  return cb::can_detect(cb::mirror(), obs, tgt, now, use_memo,
                                        dist_sq, apply_concealment,
                                        concealment, occ_now);
              },
              py::arg("obs"), py::arg("tgt"), py::arg("now"),
              py::arg("use_memo"), py::arg("dist_sq") = py::none(),
              py::arg("apply_concealment") = true,
              py::arg("concealment") = py::none(),
              py::arg("occ_now") = py::none(),
              "The kernel's can_detect for two Object row handles; use_memo "
              "is step_memo.active(). `now` is the nebula drift clock, "
              "`occ_now` the occlusion cache's (sensor_clocks()); absent, "
              "occ_now is now.");
        m.def("sensor_kernel_concealment_at",
              [](std::int64_t obj, double now) {
                  return cb::concealment_at(cb::mirror(), obj, now);
              },
              py::arg("obj"), py::arg("now"),
              "sensor_detection.concealment_at.");
        m.def("sensor_kernel_effective_sensor_range",
              [](std::int64_t obj) {
                  return cb::effective_sensor_range(cb::mirror(), obj);
              },
              py::arg("obj"), "sensor_detection.effective_sensor_range.");
        m.def("sensor_kernel_in_reach",
              [](std::int64_t obs, std::int64_t tgt) {
                  return cb::in_reach(cb::mirror(), obs, tgt);
              },
              py::arg("obs"), py::arg("tgt"), "sensor_detection.in_reach.");
        m.def("sensor_kernel_is_hidden_by_cloak",
              [](std::int64_t tgt) {
                  return cb::is_hidden_by_cloak(cb::mirror(), tgt);
              },
              py::arg("tgt"), "sensor_detection.is_hidden_by_cloak.");
        m.def("sensor_kernel_jammed",
              [](std::int64_t obs, std::int64_t tgt) {
                  return cb::jammed(cb::mirror(), obs, tgt);
              },
              py::arg("obs"), py::arg("tgt"), "sensor_detection.jammed.");
        m.def("sensor_kernel_occ_blocked",
              [](std::int64_t obs, std::int64_t tgt, double now) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_occ_blocked");
                  return cb::occ_blocked(cb::mirror(), obs, tgt, now);
              },
              py::arg("obs"), py::arg("tgt"), py::arg("now"),
              "sensor_occlusion.blocked, with its per-set caches.");
        // THE MAIN-THREAD RULE first (CPA-53; final review I1): the
        // occlusion caches, the tick time and the latch are the sensor
        // kernel's, so off the main thread each refuses before it writes.
        m.def("sensor_kernel_occ_begin_tick",
              [](double t) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_occ_begin_tick");
                  cb::occ_begin_tick(cb::mirror(), t);
              },
              py::arg("t"), "sensor_occlusion.begin_tick.");
        m.def("sensor_kernel_occ_reset",
              [] {
                  dauntless::host::store_offmain::require_main("sensor_kernel_occ_reset");
                  cb::occ_reset(cb::mirror());
              },
              "sensor_occlusion.reset (the caches and the tick time).");
        m.def("sensor_kernel_latch_reset",
              [] {
                  dauntless::host::store_offmain::require_main("sensor_kernel_latch_reset");
                  cb::latch_reset(cb::mirror());
              },
              "sensor_detection.reset_concealment_state.");
        m.def("sensor_kernel_latched",
              [](std::int64_t obs, std::int64_t tgt) {
                  return cb::latched(cb::mirror(), obs, tgt);
              },
              py::arg("obs"), py::arg("tgt"),
              "The latch for two Object row handles (ValueError on a stale one).");
        m.def("sensor_kernel_set_latched",
              [](std::int64_t obs, std::int64_t tgt, bool broken) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_set_latched");
                  cb::set_latched(cb::mirror(), obs, tgt, broken);
              },
              py::arg("obs"), py::arg("tgt"), py::arg("broken"),
              "Write the latch for two Object row handles. ValueError, "
              "writing nothing, on a stale handle.");
        m.def("sensor_kernel_latch_snapshot",
              [](std::int64_t tgt) {
                  return cb::latch_snapshot(cb::mirror(), tgt);
              },
              py::arg("tgt"),
              "Observers latched against tgt, sorted (the audit's snapshot).");
        m.def("sensor_kernel_latch_restore",
              [](std::int64_t tgt, const std::vector<std::int64_t>& obs) {
                  dauntless::host::store_offmain::require_main("sensor_kernel_latch_restore");
                  cb::latch_restore(cb::mirror(), tgt, obs);
              },
              py::arg("tgt"), py::arg("observers"),
              "Replace tgt's latch pairs with sensor_kernel_latch_snapshot's list.");
        m.def("sensor_kernel_latch_pairs",
              [](std::int64_t h) {
                  return cb::latch_pairs_of(cb::mirror(), h);
              },
              py::arg("h"),
              "Every latched (observer, target) pair h is in, sorted.");
        m.def("combat_memo_clear",
              [] {
                  // The thread first (the hygiene phase's slice 1.3, Ruling
                  // H-4): K1 and K2 read and write both maps with the GIL
                  // released; combat.apply_hit forgets on the main thread
                  // only (an off-main hit forgets at the drain's replay).
                  dauntless::host::store_offmain::require_main("combat_memo_clear");
                  cb::memo_clear(cb::mirror());
              },
              "step_memo.forget() for can_detect's answers and the mount memo. "
              "Main thread only, checked first.");
        // ── The sensor kernel's TEST-ONLY seams (C runtime phase 2 Task
        // 20, slice 20k-a; Ruling T20k-1 K-1). Listed in tests/helpers/
        // in_flight.py TEST_SEAMS (sensor_test_clear).
        m.def("sensor_test_set_local_concealment",
              [](py::object obj, py::object value) {
                  // The thread FIRST: nothing converted, nothing written.
                  dauntless::host::store_offmain::require_main(
                      "sensor_test_set_local_concealment");
                  // The value BEFORE the row: its __float__ can run Python
                  // (which can take the row away); the handle is read after.
                  double v = 0.0;
                  if (!value.is_none()) {
                      v = PyFloat_AsDouble(value.ptr());
                      if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
                  }
                  const std::int64_t h = dauntless::host::native_base::handle_of(
                      obj.ptr(), cb::Kind::Object);
                  if (h < 0 || cb::mirror().object(h) == nullptr)
                      throw py::value_error(
                          "sensor_test_set_local_concealment: the object has "
                          "no Object row");
                  auto& values = cb::mirror().sensor_state().test_local_concealment;
                  if (value.is_none()) {
                      values.erase(h);
                      return;
                  }
                  values[h] = v;
              },
              py::arg("obj"), py::arg("value"),
              "TEST ONLY: the local MetaNebula density the sensor kernel "
              "reads at `obj` (a real object with an Object row) is `value`; "
              "None removes it. concealment_at still takes max(local, "
              "min(profile term, cap)) and every rule after the sample runs. "
              "Keyed by the row HANDLE: set it after any forget_row; it goes "
              "with the row, with combat_clear and with sensor_test_clear. "
              "Main thread only.");
        m.def("sensor_test_clear",
              [] {
                  dauntless::host::store_offmain::require_main("sensor_test_clear");
                  cb::mirror().sensor_state().test_local_concealment.clear();
                  cb::sensor_query_counts() = cb::SensorQueryCounts{};
              },
              "TEST ONLY: every sensor_test_set_local_concealment value "
              "removed and sensor_query_counts zeroed. Main thread only.");
        m.def("sensor_query_counts",
              [] {
                  const auto& c = cb::sensor_query_counts();
                  py::dict d;
                  d["can_detect"] = c.can_detect;
                  d["concealment_at"] = c.concealment_at;
                  d["in_reach"] = c.in_reach;
                  d["jammed"] = c.jammed;
                  d["effective_sensor_range"] = c.effective_sensor_range;
                  d["is_hidden_by_cloak"] = c.is_hidden_by_cloak;
                  d["blocked"] = c.blocked;
                  return d;
              },
              "TEST readback: per sensor query, the kernel's answers since "
              "sensor_test_clear (a throw is not one; a query asked from "
              "inside another is counted too).");
        m.def("sensor_occ_state",
              [] {
                  const auto& st = cb::mirror().sensor_state();
                  py::dict d;
                  d["pair_sets"] = st.pair_cache.size();
                  d["rock_sets"] = st.rock_cache.size();
                  if (st.tick_time_set)
                      d["tick_time"] = st.tick_time;
                  else
                      d["tick_time"] = py::none();
                  return d;
              },
              "TEST readback: how many sets hold an occlusion pair cache / "
              "a major-rock list, and begin_tick's time (None until it runs).");
}

}  // namespace sensor_kernel_bindings
