// native/src/host/k2_beam_bindings.cc -- see k2_beam_bindings.h.
//
// THE K2 BEAM KERNEL'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the session's kinds and begin,
// its scan rows, walk, drain, rests, end, counts and last hits (their bodies
// are kbind's, kernel_bindings.cc; k2_beams.h), and its counts' reset. The
// render feeds and the fast damage entries sit between the blocks. Three
// module-body blocks, each an install called at its old place in
// PYBIND11_MODULE. Not on DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "k2_beam_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <scenegraph/instance.h>

#include "combat_geometry_bindings.h"
#include "k2_present.h"
#include "kernel_bindings.h"
#include "kernel_drivers.h"
#include "store_offmain.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;

namespace {

// A drained rest's contact fields, from `bank` to `flush_dwell`
// (combat_k2_drain's layout); `vec` makes an xyz tuple. shields_block is
// None only when the kernel could not answer it (K2Rest).
template <class Vec>
void k2_contact_fields(py::list& items, const dauntless::combat::K2Contact& c,
                       const Vec& vec) {
    static constexpr const char* kTiers[] = {"mesh", "sphere", "fallback",
                                             "origin"};
    auto opt = [&vec](const std::optional<dauntless::combat::Vec3>& v) {
        return v ? py::object(vec(*v)) : py::object(py::none());
    };
    py::object shields = py::none();
    if (c.shields_block) shields = py::bool_(*c.shields_block);
    items.append(c.bank);
    items.append(c.target);
    items.append(c.ship);
    items.append(c.system);
    items.append(vec(c.emitter));
    items.append(vec(c.target_pos));
    items.append(c.dist);
    items.append(opt(c.aim_unit));
    items.append(vec(c.hit.point));
    items.append(opt(c.hit.normal));
    // THE BLOCKER: the impact point IS the bubble entry.
    items.append(c.point_is_bubble ? "bubble"
                                   : kTiers[static_cast<int>(c.hit.tier)]);
    items.append(opt(c.bubble));
    items.append(shields);
    items.append(c.flush_dwell);
}

}  // namespace

namespace k2_beam_bindings {

namespace cb = dauntless::combat;

// THE K2 TIERS' names (a pure alias of kbind::kK2Tiers, re-stated once per
// file: install_drain's combat_k2_last_hits reads it).
// (kbind::kK2Tiers since T20 slice 20-I2b: K3's next() reads it.)
static constexpr const auto& kK2Tiers = dauntless::host::kbind::kK2Tiers;

using combat_geometry_bindings::vec;

void install_begin(py::module_& m) {
        // ── The K2 beam kernel (k2_beams.h) ──────────────────────────────
        // One session over the mirror: the `cb.phasers` loop. next() runs
        // the whole walk and returns one record
        //   (DONE, refused_new)
        // (Stage 3b: no Python mid-kernel; what the mirror cannot answer
        // is a refusal, k2_beams.h REFUSALS). No write goes to Python (the
        // rows own the weapon fields and, since Stage 3d, every value a
        // damage pulse writes: k2_beams.h THE DAMAGE PULSE). Its queue
        // entries (a firing bank's LOOP_STOP, each pulse's damage entries,
        // in walk order) go into the combat effect queue after the walk,
        // their operands resolved through the applier context.
        // refused_new: the K2Refusal names counted for the first time since
        // the counts' reset (the driver logs each once). After DONE,
        // combat_k2_drain presents the resting
        // contacts queued for the drain that it can (the shield splash,
        // k2_present_rest) and hands over the rest (k2_beams.h, RESTING
        // CONTACTS). A drained rest's layout (handles -1 = None, xyz = a
        // 3-tuple):
        //   (bank, target, ship, system, emitter_xyz, target_pos_xyz, dist,
        //    aim_unit_xyz | None, impact_xyz, normal_xyz | None, tier,
        //    bubble_xyz | None, shields_block True / False / None,
        //    flush_dwell, level, iid | None, view_offset_xyz | None)
        //       tier: "mesh", "sphere", "fallback", "origin", "bubble"
        //       (a blocker's: the impact point IS the bubble entry)
        // The context dict (combat_k2_begin: every key optional, defaults
        // below, except that a begin without "iids" keeps the previous
        // session's table):
        //   "npc_shields_off": bool (False)
        //   "player": Object handle or -1 (-1)
        //   "view_offsets": {Set handle: (x, y, z) or None} ({})
        //   "iids": {Object handle: ship_instances value} ({}): None is
        //       absent, an InstanceId traces, anything else is "not an
        //       InstanceId" (the sphere tier)
        //   "trace": bool (True): the installed hooks; False when
        //       host_io._h is None (every trace a miss)
        //   "pulse": THE DAMAGE PULSE's context (k2_pulse_ctx's dict; absent:
        //       every damage pulse is refused, pulse_context)
        //   "planets": THE BLOCKER's planets, a list of (set handle, Object
        //       handle or -1, cx, cy, cz, radius, planet_instances value,
        //       hidden) -- the value as "iids"', hidden planet.IsHidden() as
        //       a bool ([])
        auto k2_apply_ctx = &dauntless::host::kbind::k2_apply_ctx;
        m.def("combat_k2_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K2Kind::kCount); ++i)
                d[cb::k2_kind_name(static_cast<cb::K2Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase's slice
        // 1.1): the session doors check, then call the body alone.
        m.def("combat_k2_begin",
              [](std::vector<std::int64_t> ships, double dt, double now,
                 bool use_memo, double drift_now, const py::dict& ctx) {
                  dauntless::host::store_offmain::require_main("combat_k2_begin");
                  dauntless::host::kbind::k2_begin(std::move(ships), dt, now,
                                                   use_memo, drift_now, ctx);
              },
              py::arg("ship_handles"), py::arg("dt"), py::arg("now"),
              py::arg("use_memo"), py::arg("drift_now"), py::arg("ctx"),
              "The cb.phasers loop over Object handles (-1: no row). `now` "
              "and `drift_now` are K1's can_detect clocks "
              "(weapon_subsystems._game_time(), native_combat.now()); "
              "use_memo step_memo.active(); ctx as above.");
}

void install_drain(py::module_& m) {
        // The driver's per-ship check (k2_scan_rows), answered from the
        // mirror. Its name is native_combat._REQUIRED_BINDINGS' stale-build
        // marker for the mirror scan (phase 6 follow-up 3b).
        m.def("combat_k2_scan_rows",
              [](py::handle ships, py::handle obj_kind,
                 py::handle kind_shift) {
                  PyObject* r = k2_scan_rows(ships.ptr(), obj_kind.ptr(),
                                             kind_shift.ptr());
                  if (r == nullptr) throw py::error_already_set();
                  return py::reinterpret_steal<py::list>(r);
              },
              py::arg("ships"), py::arg("obj_kind"), py::arg("kind_shift"),
              "[handle, ...]: each ship's Object handle, -1 none (see "
              "k2_scan_rows).");
        // THE MAIN-THREAD RULE first (CPA-53; final review m2).
        m.def("combat_k2_next",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_next");
                  return dauntless::host::kbind::k2_next();
              },
              "The session's walk: (DONE, refused_new) (see above).");
        m.def("combat_k2_drain",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_drain");
                  return dauntless::host::kbind::k2_drain();
              },
              "Present the resting contacts queued for the drain, taken "
              "(the queue is left empty): after DONE, before combat_k2_end "
              "(k2_beams.h, RESTING CONTACTS; k2_present.h). Needs the "
              "session's applier context and the constants "
              "(combat_k2_present_constants) when there is one to present. "
              "Returns the presentation refusals counted for the first time "
              "since the counts' reset (\"k2_present_unpresentable\"), for "
              "native_combat._k2_log_refusals.");
        m.def("combat_k2_rests",
              [] {
                  // TEST-ONLY readback: the queue as it stands (not taken).
                  py::list out;
                  for (const cb::K2Rest& e : cb::k2_kernel().rests()) {
                      py::list items;
                      k2_contact_fields(items, e.contact, vec);
                      items.append(e.level);
                      items.append(
                          e.iid ? py::cast(scenegraph::InstanceId{
                                      e.iid->index, e.iid->generation})
                                : py::object(py::none()));
                      out.append(py::tuple(items));
                  }
                  return out;
              },
              "TEST-ONLY: the resting contacts queued for the drain, in walk "
              "order, not taken: CONTACT's fields from `bank` to "
              "`flush_dwell`, then what the kernel took at contact time "
              "(k2_beams.h, K2Rest): level, iid (an InstanceId) or None.");
        m.def("combat_k2_end",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_end");
                  dauntless::host::kbind::k2_end();
              },
              "End the session (it must have returned DONE).");
        m.def("combat_k2_abandon",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_abandon");
                  dauntless::host::kbind::k2_abandon();
              },
              "End the session whatever its state (exception path).");
        m.def("combat_k2_open", &dauntless::host::kbind::k2_open);
        m.def("combat_k2_counts", &dauntless::host::kbind::k2_counts);
        m.def("combat_k2_last_hits",
              [] {
                  py::list out;
                  for (const auto& [b, t, bubble, tier] : k2_last_hits())
                      out.append(py::make_tuple(b, t, bubble, kK2Tiers[tier]));
                  return out;
              },
              "[(bank, target, bubble, tier), ...]: the damage pulses the "
              "last DONE record carried (THE DAMAGE PULSE; for the "
              "differentials' tallies).");
        m.def("combat_k2_take_hits",
              [] {
                  dauntless::host::store_offmain::require_main("combat_k2_take_hits");
                  return dauntless::host::kbind::k2_take_hits();
              },
              "The damage pulses the records returned since the last call "
              "carried (THE DAMAGE PULSE).");
}

void install_reset_counts(py::module_& m) {
        m.def("combat_k2_reset_counts", [] {
            dauntless::host::store_offmain::require_main("combat_k2_reset_counts");
            cb::k2_kernel().reset_counts();
            dauntless::host::k2_present::counts() = {};
        });
}

}  // namespace k2_beam_bindings
