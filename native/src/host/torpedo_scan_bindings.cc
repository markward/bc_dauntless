// native/src/host/torpedo_scan_bindings.cc -- see torpedo_scan_bindings.h.
//
// The incoming-torpedo table's bindings, moved out of host_bindings.cc
// unchanged (C runtime phase 2 hygiene, Task 3, Ruling H-27 (e)): one
// module-body block, its install called at the block's old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as
// host_bindings.cc is not.
#include "torpedo_scan_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <tuple>
#include <vector>

#include "store_offmain.h"         // require_main (THE MAIN-THREAD RULE)
#include "dauntless/torpedo_scan.h"

namespace py = pybind11;

namespace torpedo_scan_bindings {
void install(py::module_& m) {
    // ── Incoming-torpedo table ───────────────────────────────────────────────
    // Backs App.AIScriptAssist_GetIncomingTorpIDsInSet. Kept in step with
    // projectiles._active by engine/appc/torpedo_scan.py; see torpedo_scan.h.
    // THE MAIN-THREAD RULE first in every writer (CPA-53; Ruling T20-48):
    // the released K3 walk writes this table (k3_projectiles.cc
    // set_velocity), so off the main thread each refuses before it writes.
    m.def("torpedo_scan_add",
          [](std::int64_t id, std::uint32_t xi, std::uint32_t xg, double vx,
             double vy, double vz, bool has_source, std::int64_t source,
             std::int64_t group) {
              dauntless::host::store_offmain::require_main("torpedo_scan_add");
              dauntless::torpedo_scan().add(id, xi, xg, vx, vy, vz,
                                            has_source, source, group);
          });
    m.def("torpedo_scan_remove", [](std::int64_t id) {
              dauntless::host::store_offmain::require_main("torpedo_scan_remove");
              return dauntless::torpedo_scan().remove(id);
          });
    m.def("torpedo_scan_set_velocity",
          [](std::int64_t id, double vx, double vy, double vz) {
              dauntless::host::store_offmain::require_main("torpedo_scan_set_velocity");
              dauntless::torpedo_scan().set_velocity(id, vx, vy, vz);
          });
    m.def("torpedo_scan_set_source",
          [](std::int64_t id, bool has_source, std::int64_t source) {
              dauntless::host::store_offmain::require_main("torpedo_scan_set_source");
              dauntless::torpedo_scan().set_source(id, has_source, source);
          });
    m.def("torpedo_scan_set_group", [](std::int64_t id, std::int64_t group) {
              dauntless::host::store_offmain::require_main("torpedo_scan_set_group");
              dauntless::torpedo_scan().set_group(id, group);
          });
    m.def("torpedo_scan_velocity", [](std::int64_t id) -> py::object {
              auto v = dauntless::torpedo_scan().velocity(id);
              if (!v) return py::none();
              return py::make_tuple((*v)[0], (*v)[1], (*v)[2]);
          });
    m.def("torpedo_scan_clear", []() {
              dauntless::host::store_offmain::require_main("torpedo_scan_clear");
              dauntless::torpedo_scan().clear();
          });
    m.def("torpedo_scan_size", []() { return dauntless::torpedo_scan().size(); });
    m.def("torpedo_scan_incoming",
          [](const std::array<double, 3>& obs,
             const std::array<double, 3>& obs_vel, double threshold,
             bool match_source, std::int64_t firing_id,
             const std::vector<std::tuple<std::int64_t, double, double, double>>&
                 offsets) {
              std::vector<dauntless::TorpedoScan::GroupOffset> offs;
              offs.reserve(offsets.size());
              for (const auto& [g, x, y, z] : offsets) offs.push_back({g, {x, y, z}});
              return dauntless::torpedo_scan().incoming(
                  obs.data(), obs_vel.data(), threshold, match_source,
                  firing_id, offs);
          },
          py::arg("obs"), py::arg("obs_vel"), py::arg("threshold"),
          py::arg("match_source"), py::arg("firing_id"), py::arg("offsets"),
          "Ids of the torpedoes incoming on the observer, in table order. "
          "offsets: (group, dx, dy, dz) per set visible from the observer's.");
}
}  // namespace torpedo_scan_bindings
