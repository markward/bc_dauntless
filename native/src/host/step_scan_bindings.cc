// native/src/host/step_scan_bindings.cc -- see step_scan_bindings.h.
//
// THE PER-STEP SCAN'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the K3/K4 step scan, its held
// roster, serial, reset, counts and dump (step_scan.h; the scan's body is
// kbind's, kernel_bindings.cc). One module-body block, an install called at
// its old place in PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "step_scan_bindings.h"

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
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/step_scan.h"

namespace py = pybind11;

namespace step_scan_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The per-step scan (K3/K4, step_scan.h) ──────────────────────
        m.def("combat_step_scan", &dauntless::host::kbind::step_scan,
              py::arg("obj_kind"), py::arg("kind_shift"),
              "([set handle, ...], [exclusion name counted for the first "
              "time, ...]): scan the tick's held Ships roster read "
              "(combat_step_roster) into the native step state "
              "(step_scan.h); a ship it cannot represent is left out.");
        m.def("combat_step_roster_held", &dauntless::host::kbind::step_roster_held,
              "Whether the tick's Ships roster read is held (taken by "
              "combat_step_roster; dropped by combat_step_reset and "
              "combat_clear).");
        m.def("combat_step_serial", &dauntless::host::kbind::step_serial,
              "The current step scan's serial (bumped by every scan and "
              "reset): K3's begin compares it with ctx[\"scan_serial\"].");
        m.def("combat_step_reset", &dauntless::host::kbind::step_reset,
              "Empty the step state: no scan taken this step, no tick "
              "roster held.");
        m.def("combat_step_counts", [] {
            const auto& s = cb::step_scan();
            py::dict why;
            for (size_t i = 0; i < s.counts.size(); ++i)
                why[cb::scan_why_name(static_cast<cb::ScanWhy>(i))] =
                    s.counts[i];
            py::dict d;
            d["scan_excluded"] = why;
            return d;
        });
        m.def("combat_step_reset_counts",
              [] {
                  dauntless::host::store_offmain::require_main("combat_step_reset_counts");
                  cb::step_scan().reset_counts();
              });
        m.def("combat_step_dump", [] {
            const auto& s = cb::step_scan();
            // The scan's sets' frames, from their rows (frames_table.h;
            // Stage 11+12 Task A3 deleted the per-step table): (set, key,
            // ax, ay, az), key the interned system id, or for a set's own
            // frame the set's own handle (unique, and never a system id:
            // a Set handle carries its kind in bits 60-62). A set whose
            // frame is unresolved has no entry, as the table had none.
            py::list frames;
            for (const std::int64_t h : s.sets) {
                const cb::SetRow* r = cb::mirror().set(h);
                if (r == nullptr || r->set_frame_sys == cb::kFrameUnresolved)
                    continue;
                const std::int64_t key =
                    r->set_frame_sys == cb::kFrameOwn ? h : r->set_frame_sys;
                const cb::Vec3& a = r->set_frame_anchor;
                frames.append(py::make_tuple(h, key, a[0], a[1], a[2]));
            }
            py::dict d;
            d["serial"] = s.serial;
            d["taken"] = s.taken;
            d["ships"] = s.ships;
            d["index"] = s.index;
            d["excluded"] = s.excluded;
            d["sets"] = s.sets;
            d["frames"] = frames;
            return d;
        });
}

}  // namespace step_scan_bindings
