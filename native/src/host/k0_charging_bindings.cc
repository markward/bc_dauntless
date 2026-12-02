// native/src/host/k0_charging_bindings.cc -- see k0_charging_bindings.h.
//
// THE K0 CHARGING KERNEL'S BINDINGS, moved out of host_bindings.cc's
// combat mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice
// 3.12; Mark 2026-12-02: the scope is split per system): the session's
// kinds and doors (their bodies are kbind's, kernel_bindings.cc) and its
// counts. Two module-body blocks, each an install called at its old
// place in PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "k0_charging_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "kernel_drivers.h"
#include "store_offmain.h"
#include "dauntless/combat/k0_charging.h"

namespace py = pybind11;

namespace k0_charging_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The K0 charging kernel (k0_charging.h) ───────────────────────
        // One session over the mirror: host_loop._advance_weapons in the
        // per-tick model. next() runs the whole walk and returns one record
        //   (kind, refused_new)
        // of kind DONE (Stage 3b: no Python mid-kernel; what the mirror
        // cannot represent is a refusal, k0_charging.h REFUSALS). The rows
        // own every field K0 writes, so no write goes to Python. Its
        // entries go into the combat effect queue as it is returned
        // (k0_append_entries). refused_new: the K0Reason names refused for the first time since
        // the counts' reset (the driver logs each once).
        m.def("combat_k0_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K0Kind::kCount); ++i)
                d[cb::k0_kind_name(static_cast<cb::K0Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase's slice
        // 1.1): the session doors below check, then call the body alone.
        m.def("combat_k0_begin",
              [](py::handle ships, double dt, double now) {
                  dauntless::host::store_offmain::require_main("combat_k0_begin");
                  dauntless::host::kbind::k0_begin(ships, dt, now);
              },
              py::arg("ships"), py::arg("dt"), py::arg("now"),
              "Begin _advance_weapons(ships, dt) for one tick: `ships` the "
              "Python ship list (each one's Object handle read from its "
              "native base), `now` weapon_subsystems._game_time(). Every ship and "
              "weapon is native; what the mirror cannot represent is a "
              "counted refusal (no override guard, no hand-back).");
        // THE MAIN-THREAD RULE first (CPA-53; final review m2): each
        // binding below that runs a released compute (or opens the session
        // one runs) refuses off the main thread before anything is read or
        // written. The C drivers call the bodies, after their own check.
        m.def("combat_k0_next",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_next");
                  return dauntless::host::kbind::k0_next();
              },
              "The session's record, the whole walk: (DONE, refused_new) (see "
           "combat_k0_kinds).");
        m.def("combat_k0_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_end");
                  dauntless::host::kbind::k0_end();
              },
              "Close the session (it must have returned DONE).");
        m.def("combat_k0_abandon",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_abandon");
                  dauntless::host::kbind::k0_abandon();
              },
              "Close the session whatever its state (exception path).");
        m.def("combat_k0_open", &dauntless::host::kbind::k0_open);
        m.def("combat_k0_counts", &dauntless::host::kbind::k0_counts);
}

void install_reset_counts(py::module_& m) {
        m.def("combat_k0_reset_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k0_reset_counts");
                  cb::k0_session().reset_counts();
              });
}

}  // namespace k0_charging_bindings
