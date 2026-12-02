// native/src/host/defensive_cloak_bindings.cc -- see defensive_cloak_bindings.h.
//
// THE DEFENSIVE-CLOAK CONTROLLER'S BINDINGS, moved out of host_bindings.cc's
// combat mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice
// 3.12; Mark 2026-12-02: the scope is split per system): the controller's
// step, its state read and its test setter and reset (defensive_cloak.h).
// One module-body block, an install called at its old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "defensive_cloak_bindings.h"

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
#include "dauntless/combat/defensive_cloak.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;

namespace defensive_cloak_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The defensive-cloak controller (defensive_cloak.h; native App
        // layer Stage 4d Task 3) ──────────────────────────────────────────
        // tick_defensive_cloak: the Ships roster read whole at the call (as
        // `list(iter_ships())`: every set in order, each set's members in
        // `_objects` order, multiplicity kept; -1 for a member with no
        // row), the whole step natively, then its entries appended to the
        // effect queue in emission order as CLOAK_BEGIN / DECLOAK_BEGIN /
        // DEF_LOG (their delivery is Python's: effect_queue). No Python
        // runs in between. The step runs with the GIL released (Stage
        // 11+12 Task B1): the roster gathered before, the appends after.
        m.def("combat_defensive_cloak_step",
              [](double dt, bool dev) {
                  // THE MAIN-THREAD RULE first (CPA-53; final review m2).
                  dauntless::host::store_offmain::require_main("combat_defensive_cloak_step");
                  namespace dc = cb::defensive_cloak;
                  namespace hq = dauntless::host;
                  const roster::Handles ships =
                      roster::handles_of(roster::Kind::Ships, false);
                  const dc::DefensiveSession s =
                      released_compute(ComputeSite::Cloak, [&] {
                          return cb::defensive_cloak::step(
                              cb::mirror(), ships.rows, dt, dev);
                      });
                  hq::EffectQueue& q = hq::effect_queue();
                  for (const dc::DefensiveEntry& e : s.entries) {
                      switch (e.kind) {
                          case dc::DefensiveEffect::CLOAK_BEGIN:
                              q.append_native(hq::EffectKind::CLOAK_BEGIN,
                                              e.subject);
                              break;
                          case dc::DefensiveEffect::DECLOAK_BEGIN:
                              q.append_native(hq::EffectKind::DECLOAK_BEGIN,
                                              e.subject);
                              break;
                          case dc::DefensiveEffect::LOG:
                              q.append_native(
                                  hq::EffectKind::DEF_LOG, e.subject,
                                  hq::EffectInt{static_cast<std::int64_t>(
                                      e.code)},
                                  e.pct);
                              break;
                      }
                  }
                  py::dict refusals;
                  for (size_t i = 0; i < s.refusals.size(); ++i)
                      refusals[dc::defensive_refusal_name(
                          static_cast<dc::DefensiveRefusal>(i))] =
                          s.refusals[i];
                  return py::make_tuple(refusals, s.not_stock);
              },
              py::arg("dt"), py::arg("dev"),
              "One native defensive-cloak step over the Ships roster for a "
              "tick of `dt` (defensive_cloak.h), the dev trace queued only "
              "with `dev`: its entries appended to the effect queue as "
              "CLOAK_BEGIN / DECLOAK_BEGIN / DEF_LOG; returns this call's "
              "refusals ({reason: count}, [the handle of each NOT_STOCK "
              "ship, cloak, hull or plant]).");
        m.def("combat_defensive_cloak_state",
              [](std::int64_t ship) -> py::object {
                  const cb::ObjectRow* o =
                      ship < 0 ? nullptr : cb::mirror().object(ship);
                  if (o == nullptr) return py::none();
                  return py::make_tuple(
                      o->def_hiding != 0, o->def_elapsed,
                      o->def_cooldown_set
                          ? py::object(py::float_(o->def_cooldown))
                          : py::object(py::none()));
              },
              py::arg("ship"),
              "Object handle `ship`'s controller state, (hiding, elapsed, "
              "cooldown or None); None for a handle that names no live "
              "Object row.");
        m.def("combat_defensive_cloak_set",
              [](std::int64_t ship, std::int64_t hiding, double elapsed,
                 std::optional<double> cooldown) {
                  dauntless::host::store_offmain::require_main(
                      "combat_defensive_cloak_set");
                  cb::mirror().set_defensive(ship, hiding, elapsed,
                                             cooldown ? 1 : 0,
                                             cooldown ? *cooldown : 0.0);
              },
              py::arg("ship"), py::arg("hiding"), py::arg("elapsed"),
              py::arg("cooldown"),
              "Write Object handle `ship`'s controller state (tests; the "
              "step is the engine's only writer).");
        m.def("combat_defensive_cloak_reset",
              [] {
                  dauntless::host::store_offmain::require_main(
                      "combat_defensive_cloak_reset");
                  cb::mirror().clear_defensive();
              },
              "reset_defensive_cloak_state: every row's controller state "
              "cleared.");
}

}  // namespace defensive_cloak_bindings
