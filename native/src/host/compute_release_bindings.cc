// native/src/host/compute_release_bindings.cc -- see compute_release_bindings.h.
//
// THE COMPUTE RELEASE'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the compute timers' take
// (kernel_session.h), THE GIL PROBE's test seams, the compute depth and the
// GIL guard's build flag (compute_release.h). One module-body block, an
// install called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "compute_release_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "compute_release.h"
#include "gil_guard.h"
#include "kernel_session.h"
#include "store_offmain.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;

namespace {

using dauntless::host::kernel_session::ComputeTaken;
using dauntless::host::kernel_session::compute_take;

}  // namespace

namespace compute_release_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        m.def("combat_compute_take",
              [](int kernel) {
                  dauntless::host::store_offmain::require_main("combat_compute_take");
                  if (kernel < 0 || kernel >= kComputeKernels)
                      throw py::value_error(
                          "combat_compute_take: kernel 0-13 (K0-K4, M, "
                          "the subsystem walk, the Stage 11+12 sites: "
                          "compute_kernel)");
                  const ComputeTaken taken = compute_take(kernel);
                  return py::make_tuple(taken.ms, taken.calls);
              },
              py::arg("kernel"),
              "(ms, calls): kernel K<kernel>'s compute-only time since the "
              "last take, and its compute calls, then zeroed (the compute "
              "timers, kernels off the lock Task 1).");
        // THE GIL PROBE (test only; see GilProbe).
        m.def("combat_gil_probe_arm",
              [](bool armed, int holds, double hold_ms, int throw_site) {
                  if (throw_site < -1 || throw_site >= kComputeSites)
                      throw py::value_error(
                          "combat_gil_probe_arm: throw_site -1 or 0-14 "
                          "(a ComputeSite)");
                  GilProbe& p = gil_probe();
                  p.holds = holds;
                  p.hold_ns = static_cast<std::int64_t>(hold_ms * 1e6);
                  p.throw_site = throw_site;
                  p.armed.store(armed);
              },
              py::arg("armed"), py::arg("holds") = 0,
              py::arg("hold_ms") = 0.0, py::arg("throw_site") = -1,
              "Test only. Arm (or disarm) the GIL probe: count each released "
              "compute call per site (a ComputeSite: K0, K1, K2, K3 next(), "
              "K3 apply_hits, the motion step, the subsystem walk, then the "
              "Stage 11+12 sites K4 to ProxReport) "
              "and whether the GIL was released in it; hold the next "
              "`holds` calls until another thread steps (up to hold_ms); "
              "throw from inside the next call at `throw_site`.");
        m.def("combat_gil_probe_hold",
              [](int holds, double hold_ms) {
                  GilProbe& p = gil_probe();
                  p.holds = holds;
                  p.hold_ns = static_cast<std::int64_t>(hold_ms * 1e6);
              },
              py::arg("holds"), py::arg("hold_ms"),
              "Test only. Hold the next `holds` released compute calls until "
              "another thread steps (combat_gil_probe_step), up to hold_ms.");
        m.def("combat_gil_probe_step",
              [] { gil_probe().steps.fetch_add(1); },
              "Test only. A churning thread's progress mark (it holds the "
              "GIL as it calls this).");
        m.def("combat_compute_depth",
              [] { return cb::compute_depth().load(); },
              "Test only. How many released computes are running now (THE "
              "COMPUTE TRIPWIRE, mirror.h): register_row and unregister_row "
              "throw while it is > 0.");
        m.def("gil_guard_compiled",
              [] {
#ifdef NDEBUG
                  return false;
#else
                  return true;
#endif
              },
              "Whether THE DEBUG GIL GUARD (gil_guard.h "
              "DAUNTLESS_REQUIRE_GIL) is compiled in: false under NDEBUG, "
              "where a walk 'under the guard' proves nothing (tests).");
        m.def("combat_gil_probe_check", [] { return PyGILState_Check(); },
              "Test only. PyGILState_Check() here: 1 (a binding holds the "
              "GIL), the probe's negative control.");
        m.def("combat_gil_probe_take",
              [] {
                  GilProbe& p = gil_probe();
                  auto list = [](const auto& a) {
                      return std::vector<std::int64_t>(a.begin(), a.end());
                  };
                  py::dict d;
                  d["calls"] = list(p.calls);
                  d["released"] = list(p.released);
                  d["ran"] = list(p.ran);
                  d["during"] = list(p.during);
                  d["thrown"] = p.thrown;
                  p.calls = {};
                  p.released = {};
                  p.ran = {};
                  p.during = {};
                  p.thrown = 0;
                  return d;
              },
              "Test only. The probe's counters per site (calls, released, "
              "ran, during) and throws, then zeroed.");
}

}  // namespace compute_release_bindings
