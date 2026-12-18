// native/src/host/roster_bindings.cc -- see roster_bindings.h.
//
// THE NATIVE ROSTERS' BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12;
// Mark 2026-12-02: the scope is split per system): a roster read whole
// (objects, the object list, the tick's Ships roster), the collision
// stage's members and the collision step's roster, THE BLOCKER's
// planets and the roster iterator. One module-body block, an install
// called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "roster_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "collision_bindings.h"
#include "debris_chunks.h"
#include "kernel_bindings.h"
#include "kernel_drivers.h"
#include "method_getters.h"
#include "set_index_bindings.h"
#include "store_offmain.h"
#include "dauntless/combat/collision_step.h"
#include "dauntless/combat/collision_store.h"

namespace py = pybind11;

namespace roster_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // A native roster, whole, for a walk that runs no Python between
        // its members (Stage 4c, spec 2026-11-15-native-app-stage4c-rosters
        // section 2.1): [(object, handle or -1)], kind by roster::
        // parse_kind ("ships": iter_ships, rocks included; "non_rock_ships";
        // "rocks"; "planets", a Sun included; "planets_no_sun";
        // "collidables", a ship or a planet; "delete_me"). The keys are
        // owned as each set is read: no Python runs between a set's
        // snapshot and those INCREFs, so every key is a live member.
        // `combat_roster` is the same read under its Stage 3c name (tests).
        // (Its body is kbind::roster_rows since T20 slice 20-I2b.)
        static constexpr auto roster_rows = &dauntless::host::kbind::roster_rows;
        auto roster_objects = [](const std::string& kind) {
            auto rows = roster_rows(roster::parse_kind(kind));
            py::list out;
            for (auto& [o, h] : rows) out.append(py::make_tuple(o, h));
            return out;
        };
        m.def("combat_roster_objects", roster_objects, py::arg("kind"),
              "A native roster, whole: [(object, handle or -1)] in set "
              "order (a snapshot: for a walk with no Python between its "
              "members).");
        m.def("combat_roster", roster_objects, py::arg("kind"),
              "combat_roster_objects under its Stage 3c name (tests).");
        // The same read, the objects alone, for a caller that never reads
        // the handles (host_loop._all_ships_for_tick, sim.ship_list; native
        // App layer Stage 4d Task 8): the same order and multiplicity, with
        // no (object, handle) pair for Python to unpack per member.
        m.def("combat_roster_object_list",
              [](const std::string& kind) {
                  auto rows = roster_rows(roster::parse_kind(kind));
                  py::list out;
                  for (auto& row : rows) out.append(std::move(row.first));
                  return out;
              },
              py::arg("kind"),
              "A native roster, whole, as combat_roster_objects reads it: "
              "[object] in set order (a new list; a snapshot).");
        // The tick's ship list AND the step scan's roster (native App
        // layer Stage 11+12 Task B2, spec 2026-11-20 §5.2 B2): the Ships
        // roster read once, as combat_roster_object_list("ships") reads it
        // (the same walk, so the tick's list is unchanged), its members'
        // handles (-1 row-less) held in the step state for the step's scan
        // (combat_step_scan), the objects returned for the tick's Python
        // readers. Called where the host takes the tick's list
        // (native_combat.tick_ships), so the scan sees the roster as the
        // tick's list does: a ship leaving or joining a set later in the
        // tick changes neither.
        m.def("combat_step_roster", &dauntless::host::kbind::step_roster,
              "The tick's Ships roster read: [object] in iter_ships' order "
              "(as combat_roster_object_list(\"ships\")), its handles held "
              "for the step scan.");
        // The collision stage's members (Stage 4c Task 3, spec 2026-11-15-
        // native-app-stage4c-rosters-design.md section 2.3; the frozen walk
        // is tests/helpers/collision_diff.iter_collidables): the
        // Collidables roster, read whole as combat_roster_objects reads it
        // (the walk ran no Python between members but the filter below),
        // then, in roster order, each member kept when `obj.GetRadius() >
        // 0.0` (method_getters::radius_positive: the call's own answer, read
        // NOW, so a radius that dropped to 0 leaves this very frame). A kept
        // member with no handle (R3) is returned apart, for the driver to
        // refuse and count as before; a GetRadius that raises leaves here
        // as the walk's exception did. (objects, handles, refused).
        // radius_positive assumes a GetRadius override is side-effect-free
        // (our design): the call runs once per member per tick, as the old
        // walk's did, but a side effect would now be ordered before the
        // chunk tail and not between members' pair work.
        // The members' read, shared with combat_coll_roster: each kept member
        // with a handle to objects + handles, a row-less one to refused.
        static const auto collidable_members =
            [](py::list& objects, std::vector<std::int64_t>& handles,
               py::list& refused) {
                auto rows = roster_rows(roster::Kind::Collidables);
                for (auto& [o, h] : rows) {
                    const int keep =
                        dauntless::host::method_getters::radius_positive(o.ptr());
                    if (keep < 0) throw py::error_already_set();
                    if (keep == 0) continue;
                    if (h < 0) {
                        refused.append(o);
                    } else {
                        objects.append(o);
                        handles.push_back(h);
                    }
                }
            };
        m.def("combat_collidables",
              []() {
                  py::list objects, refused;
                  std::vector<std::int64_t> handles;
                  collidable_members(objects, handles, refused);
                  return py::make_tuple(objects, py::cast(handles), refused);
              },
              "The collision stage's members: (objects, handles, refused) "
              "-- the Collidables roster with GetRadius() > 0.0, in "
              "iter_collidables' order; `refused` the row-less ones.");
        // THE COLLISION STEP'S ROSTER (Stage 11+12 Task C1, spec 2026-11-20
        // §6.2 C1): the members above, then the debris chunks in their live
        // order (debris_chunks.h live_entries: the deleted Python tail,
        // `for o in chunks_live(): ... chunk_key(o)`), held as (kind,
        // key) for the next combat_coll_begin, which reads no roster from
        // Python. Returns (objects, refused): the driver holds `objects` for
        // the whole step (a stop's record names its roster indices) and
        // refuses and counts `refused`. A raise (a GetRadius that raises)
        // holds nothing.
        m.def("combat_coll_roster",
              []() {
                  dauntless::host::store_offmain::require_main("combat_coll_roster");
                  py::list objects, refused;
                  std::vector<std::int64_t> handles;
                  collidable_members(objects, handles, refused);
                  std::vector<cb::RosterEntry> held;
                  held.reserve(handles.size());
                  for (const std::int64_t h : handles) {
                      cb::RosterEntry e;
                      e.kind = cb::kCollObject;
                      e.key = h;
                      held.push_back(e);
                  }
                  for (const auto& [key, chunk] :
                       dauntless::host::debris_chunks::live_entries()) {
                      objects.append(py::handle(chunk));
                      cb::RosterEntry e;
                      e.kind = cb::kCollChunk;
                      e.key = key;
                      held.push_back(e);
                  }
                  g_coll_roster = std::move(held);
                  g_coll_roster_held = true;
                  return py::make_tuple(objects, refused);
              },
              "The collision step's roster: (objects, refused) -- the "
              "Collidables members with GetRadius() > 0.0 then the live "
              "debris chunks oldest first; their (kind, key) held for the "
              "next combat_coll_begin.");
        m.def("combat_coll_roster_held",
              []() -> py::object {
                  if (!g_coll_roster_held) return py::none();
                  py::list out;
                  for (const cb::RosterEntry& e : g_coll_roster)
                      out.append(py::make_tuple(e.kind, e.key));
                  return std::move(out);
              },
              "The roster combat_coll_roster holds for the next begin, as "
              "[(kind, key)], or None when none is held (tests).");
        // THE BLOCKER's planets (Stage 4c Task 4, spec 2026-11-15-native-
        // app-stage4c-rosters-design.md section 2.4; the walk it replaced,
        // _k2_step_sets / _k2_planet_rows, is recorded as vectors in
        // tests/fixtures/k2_planets_vectors.json, Stage 7d Task 5):
        // (sets, rows), the walk's exactly, for K2's per-step context and
        // the beam feed (native_combat._K2PhaserContext, beam_feed):
        //  - sets: [(Set handle, set)] -- each ship's containing set (not
        //    None), once, in first-seen order, kept when it carries a Set
        //    handle (native_base.h). The ship's set is
        //    read from its Object row, which owns it since Stage 7d Task 5
        //    (cset::read: the row's live set, or at -2 the keep, as the
        //    descriptor reads it); a ship cset::read leaves (no Object row,
        //    a dict it cannot read in place, a pending off-main write, a row
        //    whose object entry is gone) is read by PyObject_GetAttr, the
        //    descriptor itself (AttributeError: None). Exact in every case;
        //  - rows: for each of those sets, its members from the set index
        //    (`_objects`' slot order, with multiplicity; snapshotted and
        //    owned when the walk reaches the set) whose Planet flag (a Sun
        //    included; isinstance Planet, pushed at the door and on
        //    reclassification) is set, each kept when frames.containing_
        //    set(obj) is that set, as (set handle, Object handle or -1,
        //    cx, cy, cz, world radius, planet_instances.get(obj), hidden)
        //    -- method_getters' k2_planet_* reads, in the walk's order (the
        //    call's own answer wherever an override would be reached).
        // `planet_instances` is read as `planet_instances or {}`: its truth
        // once, then `.get(obj)` per row (an exact dict's lookup inline; any
        // other mapping's own get). No table of it is built or held (our
        // design): a planet's entry is looked up by the planet itself, so
        // a row-less planet's entry is found too, and the map can never
        // keep a scene alive. A read that raises leaves here as the walk's
        // exception did. Two differences, unreachable with engine classes
        // [our design]: a set's members are its snapshot when reached (the
        // walk's live `_objects.values()` would raise if an override
        // changed the set mid-walk), and a member's Planet flag is read
        // then (an override reclassifying a member mid-walk).
        m.def("combat_k2_planets",
              &dauntless::host::kbind::k2_planets,
              py::arg("ships"), py::arg("planet_instances"),
              "THE BLOCKER's planets: (sets, rows) -- the step's [(Set "
              "handle, set)] and [(set handle, Object handle or -1, cx, cy, "
              "cz, radius, planet_instances.get(planet), hidden)], "
              "native_combat's old _k2_step_sets / _k2_planet_rows.");
        // A native roster, lazily, for a walk that runs Python between its
        // members (Stage 4c; roster::Lazy, the AI roster's rules): it
        // begins at the first next(), as a generator's body does, and
        // yields (object, handle or -1), the object owned. A member that
        // left every set since its set was reached and was collected is
        // passed over (R2); a row-less one too, counted (passed_row_less).
        // SHIP KINDS ONLY (ships, non_rock_ships, rocks; Stage 4c Task 1
        // fix round 1 ruling, our design): a member that left every set
        // is admitted on its snapshot's flags, exact for the ship and rock
        // flags (no stock path reclassifies an object no set holds) but not
        // for delete-me (SetDeleteMe works on any object) nor for row-less
        // non-ship members (a live torpedo would be passed over). Stage 4c
        // Task 5 adds warp_active (tick_warp_states' candidates): a ship
        // kind whose extra test (warp_pending) reads the mirror row when
        // the member is reached, so it is exact for a member that left
        // every set too. Every other kind raises ValueError: use
        // combat_roster_objects.
        struct RosterIter {
            roster::Kind kind = roster::Kind::Ships;
            bool started = false;
            roster::Lazy lazy;
        };
        py::class_<RosterIter>(m, "combat_RosterIter")
            .def("__iter__", [](py::object self) { return self; })
            .def("__next__",
                 [](RosterIter& it) {
                     if (!it.started) {
                         if (it.lazy.begin(it.kind) < 0)
                             throw py::error_already_set();
                         it.started = true;
                     }
                     std::int64_t handle = -1;
                     PyObject* o = it.lazy.next(&handle);
                     if (o == nullptr) {
                         if (PyErr_Occurred()) throw py::error_already_set();
                         throw py::stop_iteration();
                     }
                     return py::make_tuple(py::reinterpret_steal<py::object>(o),
                                           handle);
                 })
            .def("passed_row_less",
                 [](const RosterIter& it) { return it.lazy.row_less_passed; },
                 "Members passed over as row-less since the walk began.");
        m.def("combat_roster_iter",
              [](const std::string& kind) {
                  RosterIter it;
                  it.kind = roster::parse_kind(kind);
                  if (it.kind != roster::Kind::Ships &&
                      it.kind != roster::Kind::NonRockShips &&
                      it.kind != roster::Kind::Rocks &&
                      it.kind != roster::Kind::WarpActive)
                      throw std::invalid_argument(
                          "combat_roster_iter: kind must be 'ships', "
                          "'non_rock_ships', 'rocks' or 'warp_active', not '" +
                          kind + "' (use combat_roster_objects)");
                  return it;
              },
              py::arg("kind"),
              "A native ship roster (ships, non_rock_ships, rocks, "
              "warp_active) as a lazy "
              "iterator of (object, handle or -1), for a walk that runs "
              "Python between its members.");
}

}  // namespace roster_bindings
