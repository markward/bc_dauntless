// native/src/host/environment_bindings.cc -- see environment_bindings.h.
//
// THE ENVIRONMENT STAGES' BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the 16 Hz event rates' twins,
// the nebula tracker (nebula_track.h) and the radiation driver
// (radiation_step.h). Two module-body blocks, each an install called at its
// old place in PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "environment_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "combat_effect_queue.h"
#include "compute_release.h"
#include "set_index_bindings.h"
#include "store_offmain.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/nebula_track.h"
#include "dauntless/combat/radiation_step.h"

namespace py = pybind11;

namespace environment_bindings {

namespace cb = dauntless::combat;

void install_event_hz(py::module_& m) {
        m.def("combat_env_event_hz",
              [] {
                  return py::make_tuple(cb::radiation::kEventHz,
                                        cb::nebula::kEnvDamageEventHz);
              },
              "(radiation kEventHz, nebula kEnvDamageEventHz): "
              "radiation_step.h's and nebula_track.h's 16 Hz event "
              "rates (no Python name; the Python EVENT_HZ / "
              "ENV_DAMAGE_EVENT_HZ they twinned are deleted).");
}

void install(py::module_& m) {
        // ── The nebula tracker (nebula_track.h; native App layer Stage 4d
        // Task 1) ──────────────────────────────────────────────────────────
        // One NebulaTracker.update over a set: its members read from the
        // set index (the `_objects` order, multiplicity kept; the record's
        // ShipClass flag and row handle), the whole step natively, then its
        // entries appended to the effect queue in emission order as the
        // NEB_* kinds (their delivery is Python's: nebula_runtime). No
        // Python runs in between: the member keys are borrowed only until
        // the snapshot is copied into handles. The step runs with the GIL
        // released (Stage 11+12 Task B1).
        m.def("combat_nebula_step",
              [](py::handle pset, double dt) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_nebula_step");
                  namespace nb = cb::nebula;
                  namespace hq = dauntless::host;
                  auto& ix = si::host().ix;
                  std::vector<nb::NebulaMember> members;
                  for (const si::Key k : ix.members(si::key_of(pset))) {
                      nb::NebulaMember mb;
                      if (const auto r = ix.record(k)) {
                          mb.handle = r->handle;
                          mb.ship = r->is_ship;
                      }
                      members.push_back(mb);
                  }
                  const nb::NebulaSession s =
                      released_compute(ComputeSite::Nebula, [&] {
                          return cb::nebula::step(cb::mirror(), members, dt);
                      });
                  hq::EffectQueue& q = hq::effect_queue();
                  for (const nb::NebulaEntry& e : s.entries) {
                      switch (e.kind) {
                          case nb::NebulaEffect::ENTER:
                              q.append_native(hq::EffectKind::NEB_ENTER,
                                              e.nebula, e.ship,
                                              hq::EffectBool{e.first},
                                              e.hull, e.shield);
                              break;
                          case nb::NebulaEffect::ENV:
                              q.append_native(hq::EffectKind::NEB_ENV,
                                              e.nebula, e.ship);
                              break;
                          case nb::NebulaEffect::EXIT:
                              q.append_native(hq::EffectKind::NEB_EXIT,
                                              e.nebula, e.ship);
                              break;
                          case nb::NebulaEffect::RESTORE:
                              q.append_native(hq::EffectKind::NEB_RESTORE,
                                              e.ship);
                              break;
                          case nb::NebulaEffect::kCount:
                              throw std::logic_error(
                                  "nebula step: unknown queue entry");
                      }
                  }
                  py::dict refusals;
                  for (size_t i = 0; i < s.refusals.size(); ++i)
                      refusals[nb::nebula_refusal_name(
                          static_cast<nb::NebulaRefusal>(i))] =
                          s.refusals[i];
                  return refusals;
              },
              py::arg("pset"), py::arg("dt"),
              "One native nebula tracker step over set `pset` for a tick of "
              "`dt` (nebula_track.h): its entries appended to the effect "
              "queue as NEB_ENTER / NEB_ENV / NEB_EXIT / NEB_RESTORE; "
              "returns this call's refusals ({reason: count}).");
        m.def("combat_nebula_ships_in_armed",
              [] { return cb::nebula::ships_in_armed(cb::mirror()); },
              "The Object handles of the ships inside a nebula whose last "
              "visit armed it (ships_in_armed_nebula), each once.");
        m.def("combat_nebula_inside_any",
              [](std::int64_t ship) {
                  return cb::nebula::inside_any(cb::mirror(), ship);
              },
              py::arg("ship"),
              "Whether Object handle `ship` is inside any tracked nebula.");
        m.def("combat_nebula_reset",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_nebula_reset");
                  cb::nebula::reset(cb::mirror());
              },
              "NebulaTracker.reset: the tracker's state gone, every row's "
              "nebula_sensor_saved cleared.");
        // ── The radiation driver (radiation_step.h; Stage 4d Task 2) ─────
        // The set's members from the set index, as combat_nebula_step reads
        // them, the whole step natively, then its entries appended to the
        // effect queue in emission order as RAD_ENV (delivery: radiation.
        // deliver_env). The step runs with the GIL released (Stage 11+12
        // Task B1).
        m.def("combat_radiation_step",
              [](py::handle pset, double dt, double mult) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_radiation_step");
                  namespace rd = cb::radiation;
                  namespace hq = dauntless::host;
                  auto& ix = si::host().ix;
                  std::vector<rd::RadiationMember> members;
                  for (const si::Key k : ix.members(si::key_of(pset))) {
                      rd::RadiationMember mb;
                      if (const auto r = ix.record(k)) {
                          mb.handle = r->handle;
                          mb.ship = r->is_ship;
                      }
                      members.push_back(mb);
                  }
                  const rd::RadiationSession s =
                      released_compute(ComputeSite::Radiation, [&] {
                          return cb::radiation::step(cb::mirror(), members,
                                                     dt, mult);
                      });
                  hq::EffectQueue& q = hq::effect_queue();
                  for (const rd::RadiationEntry& e : s.entries)
                      q.append_native(hq::EffectKind::RAD_ENV, e.ship, e.r,
                                      e.m);
                  py::dict refusals;
                  for (size_t i = 0; i < s.refusals.size(); ++i)
                      refusals[rd::radiation_refusal_name(
                          static_cast<rd::RadiationRefusal>(i))] =
                          s.refusals[i];
                  return refusals;
              },
              py::arg("pset"), py::arg("dt"), py::arg("mult"),
              "One native radiation driver step over set `pset` for a tick "
              "of `dt` at difficulty multiplier `mult` (radiation_step.h): "
              "its entries appended to the effect queue as RAD_ENV; returns "
              "this call's refusals ({reason: count}).");
        m.def("combat_radiation_outage_start",
              [](std::int64_t sub, std::int64_t ship, double seconds) {
                  dauntless::host::store_offmain::require_main(
                      "combat_radiation_outage_start");
                  return cb::radiation::outage_start(cb::mirror(), sub, ship,
                                                     seconds);
              },
              py::arg("sub"), py::arg("ship"), py::arg("seconds"),
              "Subsystem `sub` out for `seconds` (its _radiation_out 1), "
              "ship `ship` (-1 none); False when `sub` names no live row.");
        m.def("combat_radiation_outage_listed",
              [](std::int64_t sub) {
                  return cb::radiation::outage_listed(cb::mirror(), sub);
              },
              py::arg("sub"), "Whether subsystem `sub` is out (listed).");
        m.def("combat_radiation_outages",
              [] { return cb::radiation::outages(cb::mirror()); },
              "[(subsystem handle, seconds left)] in start order.");
        m.def("combat_radiation_accumulators",
              [] { return cb::radiation::accumulators(cb::mirror()); },
              "[(ship handle, seconds banked)] for every accumulator.");
        m.def("combat_radiation_reset",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_radiation_reset");
                  cb::radiation::reset(cb::mirror());
              },
              "RadiationDriver.reset: every outage ended (written 0), every "
              "accumulator dropped.");
        m.def("combat_radiation_forget",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_radiation_forget");
                  cb::radiation::forget(cb::mirror());
              },
              "A new RadiationDriver: the outage list and the accumulators "
              "forgotten, nothing written.");
}

}  // namespace environment_bindings
