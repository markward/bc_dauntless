// native/src/host/k4_eligibility_bindings.cc -- see k4_eligibility_bindings.h.
//
// THE K4 ELIGIBILITY KERNEL'S BINDINGS, moved out of host_bindings.cc's
// combat mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice
// 3.12; Mark 2026-12-02: the scope is split per system): K4 over the step
// scan (its body is kbind's, kernel_bindings.cc) and its counts
// (k4_eligibility.h). Two module-body blocks, each an install called at its
// old place in PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "k4_eligibility_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "kernel_drivers.h"
#include "store_offmain.h"
#include "dauntless/combat/k4_eligibility.h"

namespace py = pybind11;

namespace k4_eligibility_bindings {

namespace cb = dauntless::combat;

void install_eligible(py::module_& m) {
        // K4 (damage eligibility) over the step's scan: the kernel reads
        // only the mirror rows and the native step state, so it runs with
        // the GIL released (native App layer Stage 11+12 Task B2, spec
        // 2026-11-20 §5.2 B2); its counts and the result list are made
        // after, under the GIL.
        // THE MAIN-THREAD RULE first (CPA-53; final review m2).
        m.def("combat_k4_eligible",
              [](std::int64_t player, std::int64_t max_count, double prox_w,
                 double size_w) {
                  dauntless::host::store_offmain::require_main("combat_k4_eligible");
                  return dauntless::host::kbind::k4_eligible(player, max_count, prox_w, size_w);
              },
              py::arg("player_handle"), py::arg("max_count"),
              py::arg("prox_w"), py::arg("size_w"),
              "select_eligible over the step scan: (indices into ships_list "
              "after the player, or None when refused: nothing eligible, "
              "hull only; the K4Refusal name when counted for the first "
              "time, else None).");
}

void install_counts(py::module_& m) {
        m.def("combat_k4_counts", [] {
            const auto& c = cb::k4_counts();
            py::dict why;
            for (size_t i = 0; i < c.refusals.size(); ++i)
                why[cb::k4_refusal_name(static_cast<cb::K4Refusal>(i))] =
                    c.refusals[i];
            py::dict d;
            d["k4_runs"] = c.runs;
            d["k4_refusals"] = why;
            return d;
        });
        m.def("combat_k4_reset_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k4_reset_counts");
                  cb::k4_counts() = cb::K4Counts{};
              });
}

}  // namespace k4_eligibility_bindings
