// native/src/host/transform_bindings.cc -- see transform_bindings.h.
//
// The transform store's bindings, moved out of host_bindings.cc unchanged
// (C runtime phase 2 hygiene, Task 3, Ruling H-27 (e)): three module-body
// blocks no other family owns, each an install called at its block's old
// place in PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as
// host_bindings.cc is not (the store's own queries are compiled in
// dauntless_transforms).
#include "transform_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "store_offmain.h"         // THE OFF-MAIN RULE (so::)
#include "dauntless/combat/mirror.h"   // refuse_during_compute (THE COMPUTE TRIPWIRE)
#include "dauntless/transform_store.h"

namespace py = pybind11;

namespace transform_bindings {
void install_store(py::module_& m) {
    // ── Transform store ──────────────────────────────────────────────────────
    // Authoritative position/rotation for every ObjectClass. See
    // docs/superpowers/specs/2026-09-05-native-transform-ownership-design.md.
    // THE COMPUTE TRIPWIRE (mirror.h compute_depth; Stage 11+12 Task A1):
    // the alloc, free and set doors throw std::logic_error (RuntimeError)
    // while a compute is released, as register_row does: a released kernel
    // (kernel M) reads and writes the store.
    // THE OFF-MAIN RULE (store_offmain.h; Stage 11+12 Task A2, ruling 6):
    // off the main thread the set doors queue a record
    // and the free is deferred, all applied in order by native_combat.drain()
    // -- the store is never touched there, so a released compute never sees
    // another thread's write -- and the alloc raises. The tripwire guards
    // the main-thread halves (the alloc's first: a refusal names the
    // compute, as before).
    namespace so = dauntless::host::store_offmain;
    const auto main_thread = []() {
        const int main = so::on_main_thread();
        if (main < 0) throw py::error_already_set();
        return main == 1;
    };
    m.def("transform_alloc", [main_thread]() {
              dauntless::combat::refuse_during_compute("transform_alloc");
              if (!main_thread())
                  throw std::runtime_error(
                      "transform_alloc: off the main thread "
                      "(the main thread)");
              return dauntless::transform_store().alloc();
          },
          "Allocate a transform slot. Returns (index, generation). Main thread "
          "only (RuntimeError off it).");

    m.def("transform_free",
          [main_thread](std::uint32_t i, std::uint32_t g) {
              if (!main_thread()) return so::queue_free(i, g);
              dauntless::combat::refuse_during_compute("transform_free");
              dauntless::transform_store().free(i, g);
          },
          py::arg("index"), py::arg("generation"),
          "Release a transform slot. Raises RuntimeError if the handle is stale. "
          "Off the main thread: deferred to native_combat.drain().");

    m.def("transform_get_position",
          [](std::uint32_t i, std::uint32_t g) {
              return dauntless::transform_store().position(i, g);
          },
          py::arg("index"), py::arg("generation"));

    m.def("transform_set_position",
          [main_thread](std::uint32_t i, std::uint32_t g, double x, double y, double z) {
              if (!main_thread()) return so::queue_position(i, g, x, y, z);
              dauntless::combat::refuse_during_compute(
                  "transform_set_position");
              dauntless::transform_store().set_position(i, g, x, y, z);
              so::note_main_position(i);   // supersedes a queued write (W-3)
          },
          py::arg("index"), py::arg("generation"),
          py::arg("x"), py::arg("y"), py::arg("z"),
          "Off the main thread: queued for native_combat.drain().");

    m.def("transform_get_rotation",
          [](std::uint32_t i, std::uint32_t g) {
              return dauntless::transform_store().rotation(i, g);
          },
          py::arg("index"), py::arg("generation"),
          "Row-major nine doubles.");

    m.def("transform_set_rotation",
          [main_thread](std::uint32_t i, std::uint32_t g, const std::array<double, 9>& r) {
              if (!main_thread()) return so::queue_rotation(i, g, r);
              dauntless::combat::refuse_during_compute(
                  "transform_set_rotation");
              dauntless::transform_store().set_rotation(i, g, r);
              so::note_main_rotation(i);   // supersedes a queued write (W-3)
          },
          py::arg("index"), py::arg("generation"), py::arg("rot9"),
          "Off the main thread: queued for native_combat.drain().");
    so::install(m);
}

void install_reads(py::module_& m) {
    m.def("transform_get_rotation_col",
          [](std::uint32_t i, std::uint32_t g, int col) {
              return dauntless::transform_store().rotation_col(i, g, col);
          },
          py::arg("index"), py::arg("generation"), py::arg("col"));

    m.def("transform_get_positions",
          [](const std::vector<std::pair<std::uint32_t, std::uint32_t>>& h) {
              return dauntless::transform_store().positions(h);
          },
          py::arg("handles"),
          "Bulk position read: one crossing instead of N.");
}

void install_queries(py::module_& m) {
    // ProximityManager.GetNearObjects: `handles` is a buffer of uint32
    // (index, generation) pairs; returns one byte per handle, 1 inside or on
    // the sphere. Taking a buffer and returning bytes keeps the crossing to
    // two conversions, where a list of tuples cost ~0.4 us per handle.
    m.def("transform_within_radius",
          [](py::buffer handles, double x, double y, double z, double r2) {
              const py::buffer_info info = handles.request();
              if (info.itemsize != sizeof(std::uint32_t) || info.ndim != 1 ||
                  info.shape[0] % 2 != 0)
                  throw py::value_error("handles: flat uint32 (index, generation) pairs");
              const std::size_t n = static_cast<std::size_t>(info.shape[0]) / 2;
              std::string out(n, '\0');
              const double p[3] = {x, y, z};
              dauntless::transform_store().within_radius(
                  static_cast<const std::uint32_t*>(info.ptr), n, p, r2,
                  reinterpret_cast<std::uint8_t*>(out.data()));
              return py::bytes(out);
          },
          py::arg("handles"), py::arg("x"), py::arg("y"), py::arg("z"),
          py::arg("r2"));

    // Hit positions (ascending) of the packed (index, generation) handles
    // within or on the sphere. Holds the GIL, as transform_within_radius does
    // (controller ruling R3: a ~65-handle loop is cheaper than a release).
    m.def("transform_near_indices",
          [](py::buffer handles, double x, double y, double z, double r2) {
              const py::buffer_info info = handles.request();
              if (info.itemsize != sizeof(std::uint32_t) || info.ndim != 1 ||
                  info.shape[0] % 2 != 0)
                  throw py::value_error("handles: flat uint32 (index, generation) pairs");
              const std::size_t n = static_cast<std::size_t>(info.shape[0]) / 2;
              std::vector<std::uint32_t> hits;
              const double p[3] = {x, y, z};
              dauntless::transform_store().near_indices(
                  static_cast<const std::uint32_t*>(info.ptr), n, p, r2, hits);
              py::list out;
              for (std::uint32_t k : hits) out.append(k);
              return out;
          },
          py::arg("handles"), py::arg("x"), py::arg("y"), py::arg("z"),
          py::arg("r2"));

    // BC's size rule (ruling 4): hit positions (ascending) of the packed
    // handles whose surface is within or on the sphere, reach = r +
    // max(radii[k], 0). `radii` is a float64 buffer, one per handle pair.
    // Holds the GIL, as transform_near_indices does (ruling R3).
    m.def("transform_near_indices_sized",
          [](py::buffer handles, py::buffer radii, double x, double y,
             double z, double r) {
              const py::buffer_info info = handles.request();
              if (info.itemsize != sizeof(std::uint32_t) || info.ndim != 1 ||
                  info.shape[0] % 2 != 0)
                  throw py::value_error("handles: flat uint32 (index, generation) pairs");
              const std::size_t n = static_cast<std::size_t>(info.shape[0]) / 2;
              const py::buffer_info rinfo = radii.request();
              if (rinfo.itemsize != sizeof(double) || rinfo.ndim != 1 ||
                  rinfo.format != py::format_descriptor<double>::format())
                  throw py::value_error("radii: flat float64 buffer");
              if (static_cast<std::size_t>(rinfo.shape[0]) != n)
                  throw py::value_error("radii: one per handle pair");
              std::vector<std::uint32_t> hits;
              const double p[3] = {x, y, z};
              dauntless::transform_store().near_indices_sized(
                  static_cast<const std::uint32_t*>(info.ptr), n,
                  static_cast<const double*>(rinfo.ptr), p, r, hits);
              py::list out;
              for (std::uint32_t k : hits) out.append(k);
              return out;
          },
          py::arg("handles"), py::arg("radii"), py::arg("x"), py::arg("y"),
          py::arg("z"), py::arg("r"));

    // TransformStore::proximity_report over four Python buffers (engine/
    // appc/transform_store.py's NativeTransformStore.proximity_report; its
    // compare's tests, tests/unit/test_transform_proximity_report.py). The
    // proximity pass itself calls the store from C over its own table
    // (proximity_pass.cc, released: report_released below; Stage 11+12
    // Task B3). Holds the GIL. Returns a list because it is nearly always
    // empty.
    m.def("transform_proximity_report",
          [](py::buffer anchors, py::buffer objects, py::buffer r2,
             py::buffer want, std::size_t start) {
              const py::buffer_info a = anchors.request();
              const py::buffer_info o = objects.request();
              const py::buffer_info r = r2.request();
              const py::buffer_info w = want.request();
              const std::size_t n = static_cast<std::size_t>(w.size);
              if (w.itemsize != 1 || r.itemsize != sizeof(double) ||
                  a.itemsize != sizeof(std::uint32_t) ||
                  o.itemsize != sizeof(std::uint32_t) ||
                  static_cast<std::size_t>(r.size) != n ||
                  static_cast<std::size_t>(a.size) != 2 * n ||
                  static_cast<std::size_t>(o.size) != 2 * n)
                  throw py::value_error(
                      "proximity pairs: uint32 anchor and object handle "
                      "pairs, one double r2 and one want byte per pair");
              std::vector<std::uint32_t> out;
              dauntless::transform_store().proximity_report(
                  static_cast<const std::uint32_t*>(a.ptr),
                  static_cast<const std::uint32_t*>(o.ptr),
                  static_cast<const double*>(r.ptr),
                  static_cast<const std::uint8_t*>(w.ptr), n, start, out);
              py::list res(out.size());
              for (std::size_t k = 0; k < out.size(); ++k)
                  res[k] = py::int_(out[k]);
              return res;
          },
          py::arg("anchors"), py::arg("objects"), py::arg("r2"),
          py::arg("want"), py::arg("start"));

    // Torpedo flight's broadphase (engine/appc/projectiles.py update_all):
    // every torpedo against every ship in one call, so Python only meets the
    // few pairs close enough for its narrow hit tests. Flat [t, s, ...].
    m.def("transform_sweep_candidates",
          [](py::buffer starts, py::buffer seg_lens, py::buffer skips,
             py::buffer centres, py::buffer bounds) {
              const py::buffer_info p = starts.request();
              const py::buffer_info l = seg_lens.request();
              const py::buffer_info k = skips.request();
              const py::buffer_info c = centres.request();
              const py::buffer_info b = bounds.request();
              const std::size_t nt = static_cast<std::size_t>(l.size);
              const std::size_t ns = static_cast<std::size_t>(b.size);
              if (p.itemsize != sizeof(double) || l.itemsize != sizeof(double) ||
                  c.itemsize != sizeof(double) || b.itemsize != sizeof(double) ||
                  k.itemsize != sizeof(std::int32_t) ||
                  static_cast<std::size_t>(p.size) != 3 * nt ||
                  static_cast<std::size_t>(k.size) != nt ||
                  static_cast<std::size_t>(c.size) != 3 * ns)
                  throw py::value_error(
                      "sweep: three double start coordinates, one double "
                      "length and one int32 skip per torpedo; three double "
                      "centre coordinates and one double bound per ship");
              std::vector<std::uint32_t> out;
              dauntless::sweep_candidates(
                  static_cast<const double*>(p.ptr),
                  static_cast<const double*>(l.ptr),
                  static_cast<const std::int32_t*>(k.ptr), nt,
                  static_cast<const double*>(c.ptr),
                  static_cast<const double*>(b.ptr), ns, out);
              py::list res(out.size());
              for (std::size_t i = 0; i < out.size(); ++i)
                  res[i] = py::int_(out[i]);
              return res;
          },
          py::arg("starts"), py::arg("seg_lens"), py::arg("skips"),
          py::arg("centres"), py::arg("bounds"));

    m.def("transform_live_count", []() {
              return dauntless::transform_store().live_count();
          });

    m.def("transform_capacity", []() {
              return dauntless::transform_store().capacity();
          });
}
}  // namespace transform_bindings
