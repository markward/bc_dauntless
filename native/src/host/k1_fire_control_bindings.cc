// native/src/host/k1_fire_control_bindings.cc -- see k1_fire_control_bindings.h.
//
// THE K1 FIRE-CONTROL KERNEL'S BINDINGS, moved out of host_bindings.cc's
// combat mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice
// 3.12; Mark 2026-12-02: the scope is split per system): the session's
// kinds, doors and walk (their bodies are kbind's, kernel_bindings.cc), its
// results and counts (k1_fire_control.h). One module-body block, an install
// called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "k1_fire_control_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "k1_step.h"
#include "k1session.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "store_offmain.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/weapon_geometry.h"

namespace py = pybind11;

namespace k1_fire_control_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The K1 fire-control kernel (k1_fire_control.h) ───────────────
        // A stack of sessions over the mirror, each run whole by ONE
        // combat_k1_next (ONE CALL PER SESSION): its record is
        //   (DONE, no_fire_new)
        // No write goes to Python: the rows own every field K1 writes
        // (Stage 3b). `no_fire_new`: the K1NoFire names counted for the
        // first time since the counts were reset (the driver logs each
        // once). The record's queue entries go into the combat effect queue
        // (k1_append_entries) before it is returned.
        m.def("combat_k1_kinds", [] {
            py::dict d;
            for (int i = 0; i < static_cast<int>(cb::K1Kind::kCount); ++i)
                d[cb::k1_kind_name(static_cast<cb::K1Kind>(i))] = i;
            return d;
        });
        // THE MAIN-THREAD RULE first in every session door (CPA-53; the
        // hygiene phase's slice 1.1): each begin pushes a session a
        // released compute runs, an end or abandon pops one.
        m.def("combat_k1_begin_pump",
              [](std::vector<std::int64_t> ships, double dt, double now,
                 bool use_memo, double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_pump");
                  cb::k1_kernel().begin_pump(std::move(ships), dt, now,
                                             use_memo, drift_now);
              },
              py::arg("ship_handles"), py::arg("dt"), py::arg("now"),
              py::arg("use_memo"), py::arg("drift_now"),
              "_pump_held_weapons over Object handles (-1: no row). `now` is "
              "weapon_subsystems._game_time(), `drift_now` native_combat.now() "
              "(can_detect's nebula drift clock), use_memo step_memo.active().");
        m.def("combat_k1_begin_system",
              [](std::int64_t system, double dt, double now, bool use_memo,
                 double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_system");
                  cb::k1_kernel().begin_system(system, dt, now, use_memo,
                                               drift_now);
              },
              py::arg("system"), py::arg("dt"), py::arg("now"),
              py::arg("use_memo"), py::arg("drift_now"),
              "StartFiring's immediate update (dt 0) on one system.");
        m.def("combat_k1_begin_tractor",
              [](std::int64_t system, std::int64_t target,
                 std::optional<std::array<double, 3>> offset, double now,
                 bool use_memo, double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_tractor");
                  cb::k1_kernel().begin_tractor(system, target, offset, now,
                                                use_memo, drift_now);
              },
              py::arg("system"), py::arg("target"), py::arg("offset"),
              py::arg("now"), py::arg("use_memo"), py::arg("drift_now"),
              "TractorBeamSystem.StartFiring's engage (k1_fire_control.h, THE "
              "TRACTOR WALK), its intent already written: `target` an Object "
              "handle (-1 None, -2 unnamed), `offset` the StartFiring "
              "offset's xyz when it is a TGPoint3, else None (the session's "
              "walk 1).");
        // THE SDK ROUTES' kernel steps (k1_fire_control.h): the SDK's own
        // weapon calls as one-weapon sessions and CanFire's native answer.
        // The routes themselves (k1_sdk_routes.h, k1session) call the
        // kernel directly since T20 slice 20-Z2 A4; these bindings serve
        // tests (the frozen oracle that also called them,
        // tests/helpers/oracle_sdk_routes.py, was deleted by hygiene slice
        // 2.11).
        m.def("combat_k1_begin_dumb",
              [](std::int64_t tube, double now, bool use_memo,
                 double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_dumb");
                  cb::k1_kernel().begin_dumb(tube, now, use_memo, drift_now);
              },
              py::arg("tube"), py::arg("now"), py::arg("use_memo"),
              py::arg("drift_now"),
              "Weapon.FireDumb(0, 1) on `tube` (its Subsystem handle).");
        m.def("combat_k1_begin_fire",
              [](std::int64_t weapon, std::int64_t target,
                 std::optional<std::array<double, 3>> offset,
                 std::optional<std::int64_t> ship_target, double now,
                 bool use_memo, double drift_now) {
                  dauntless::host::store_offmain::require_main("combat_k1_begin_fire");
                  cb::k1_kernel().begin_fire(weapon, target, offset,
                                             ship_target, now, use_memo,
                                             drift_now);
              },
              py::arg("weapon"), py::arg("target"), py::arg("offset"),
              py::arg("ship_target"), py::arg("now"), py::arg("use_memo"),
              py::arg("drift_now"),
              "weapon.Fire(target, offset): `target` an Object handle (-1 "
              "None, -2 unnamed), `offset` Fire's offset xyz when it is a "
              "TGPoint3 (else None), `ship_target` the weapon's ship's "
              "GetTarget() handle, None when not read. combat_k1_result() "
              "after DONE: 1 fired, 0 not (a no-fire included).");
        m.def("combat_k1_result", [] { return cb::k1_kernel().result(); },
              "The top session's result (combat_k1_begin_fire), read after "
              "its DONE and before combat_k1_end.");
        m.def("combat_k1_can_fire",
              [](std::int64_t weapon, double now) {
                  const cb::CanFireResult r =
                      cb::k1_kernel().sdk_can_fire(weapon, now);
                  return py::make_tuple(r.ok, r.clear_depleted);
              },
              py::arg("weapon"), py::arg("now"),
              "weapon.CanFire() from the mirror: (ok, clear_depleted). "
              "ValueError when the mirror cannot answer.");
        // CanFire's latch clear (THE SDK ROUTES' CanFire, k1_sdk_routes.h,
        // calls k1session::clear_depleted itself): the weapon row's
        // `_depleted` := 0, the deleted generic combat_set_i(h,
        // _fid("_depleted"), 0)'s write (T20 slice 20-G5b). THE MAIN-THREAD
        // RULE first (RuntimeError, nothing written), then a released
        // compute's refusal; a stale or non-Subsystem handle, or a row of
        // no energy weapon, is the mirror's ValueError.
        m.def("combat_k1_clear_depleted",
              [](std::int64_t weapon) { k1session::clear_depleted(weapon); },
              py::arg("weapon"),
              "CanFire's latch clear: the weapon row's `_depleted` 0. The main "
              "thread only.");
        // weapon.Fire's read of the weapon row's stamped target (THE SDK
        // ROUTES' Fire, k1_sdk_routes.h, reads it in C; this binding serves
        // tests): its `_target` as an int, the deleted
        // generic combat_get_ref(h, _fid("_target"))'s read (T20 slice
        // 20-G5b): a handle, -1 none (or a referent whose row is gone), -2
        // a referent the mirror cannot name. A stale or non-Subsystem
        // handle is the mirror's ValueError. A read: writes nothing.
        m.def("combat_k1_weapon_target",
              [](std::int64_t weapon) {
                  return cb::mirror().get_ref(weapon, cb::Field::_target);
              },
              py::arg("weapon"),
              "The weapon row's stamped `_target` handle (-1 none, -2 "
              "unnamed).");
        m.def("combat_k1_next", [] {
            // THE MAIN-THREAD RULE first (CPA-53; final review m2).
            dauntless::host::store_offmain::require_main("combat_k1_next");
            // k1_step: the released compute and the entry appends (THE GIL
            // RELEASE; shared with the C K1 session, Stage 5b).
            const K1Step r = k1_step();
            return py::make_tuple(
                r.kind, py::reinterpret_steal<py::tuple>(
                            k1_no_fire_names(r.no_fire_new).release()));
        }, "The top session's record, the whole session: (DONE, "
           "no_fire_new) (see combat_k1_kinds).");
        m.def("combat_k1_walk_manual_offset",
              [](std::int64_t walk) -> py::object {
                  const std::optional<cb::Vec3> o =
                      cb::k1_kernel().walk_manual_offset(walk);
                  if (!o) return py::none();
                  return py::make_tuple((*o)[0], (*o)[1], (*o)[2]);
              },
              py::arg("walk"),
              "THE WALK OFFSET: the Manual Aim pick the top session's walk "
              "`walk` took its offset from, (x, y, z), or None when it was "
              "the system's _held_offset.");
        m.def("combat_k1_walk_offset",
              [](std::int64_t system) -> py::object {
                  const cb::Mirror& mm = cb::mirror();
                  const std::optional<cb::Vec3> o = cb::k1_live_held_offset(
                      mm, system, cb::climb_to_ship_of(mm, system));
                  if (!o) return py::none();
                  return py::make_tuple((*o)[0], (*o)[1], (*o)[2]);
              },
              py::arg("system"),
              "The walk offset K1 computes for `system` (its "
              "_live_held_offset() from the mirror): (x, y, z) or None.");
        m.def("combat_k1_end", [] {
                  dauntless::host::store_offmain::require_main("combat_k1_end");
                  cb::k1_kernel().end();
              },
              "Pop the top session (it must have returned DONE).");
        m.def("combat_k1_abandon", [] {
                  dauntless::host::store_offmain::require_main("combat_k1_abandon");
                  cb::k1_kernel().abandon();
                  // The exception path: whatever Python made of the
                  // session's record, trust no offset source.
                  cb::mirror().forget_offset_sources();
              },
              "Pop the top session whatever its state (exception path).");
        m.def("combat_k1_depth",
              [] { return cb::k1_kernel().depth(); });
        m.def("combat_k1_counts", [] {
            const auto& c = cb::k1_kernel().counts();
            py::dict d;
            d["k1_records"] = c.records;
            py::dict posed;
            posed["walks"] = c.posed_walks;
            posed["target_aims"] = c.posed_target_aims;
            d["k1_posed"] = posed;
            // The walk starts, and the effects logged as writes (round
            // trips): Fires on a beam already firing and stops of a bank not
            // firing.
            py::dict logged;
            logged["walk_start"] = c.logged_walk_start;
            logged["beam_sustain"] = c.logged_beam_sustain;
            // ... and the sustain stamps it skipped as changing nothing
            // (phase 6 A3).
            logged["beam_sustain_skips"] = c.logged_beam_sustain_skips;
            logged["idle_bank_stop"] = c.logged_idle_bank_stop;
            // ... and, as writes plus queue entries (spec 2026-11-02-combat-
            // fire-events §4.3): beam edges, failed aims, firing banks'
            // stops and the pump's system stops.
            logged["beam_edge"] = c.logged_beam_edge;
            logged["fire_failed"] = c.logged_fire_failed;
            logged["firing_bank_stop"] = c.logged_firing_bank_stop;
            logged["system_stop"] = c.logged_system_stop;
            // ... and launches at the boundary (spec 2026-11-02-combat-
            // launch-deferral §4.1): tube and dumb launches made as writes
            // plus a SPAWN, dumb fires refused.
            logged["tube_launch"] = c.logged_tube_launch;
            logged["dumb_launch"] = c.logged_dumb_launch;
            logged["dumb_refused"] = c.logged_dumb_refused;
            // ... and a cannon's: its drain, cooldown and SPAWN.
            logged["pulse_launch"] = c.logged_pulse_launch;
            // ... and the tractor walks (fire control native only, M4): the
            // pump's, and StartFiring's sessions.
            logged["tractor_walk"] = c.logged_tractor_walk;
            logged["tractor_start"] = c.logged_tractor_start;
            // ... and the SDK's own weapon calls (THE SDK ROUTES).
            logged["sdk_dumb_fire"] = c.logged_sdk_dumb_fire;
            logged["sdk_fire"] = c.logged_sdk_fire;
            logged["sdk_can_fire"] = c.logged_sdk_can_fire;
            d["k1_logged"] = logged;
            // Walks that did not fire that tick, by why (NO FIRE: R2, R3),
            // the driver's own summed in (kernel_session.h THE DRIVER'S
            // NO-FIRES; T20 slice 20-Z: no longer native_combat.counts').
            py::dict no_fire;
            for (size_t i = 0; i < c.no_fire.size(); ++i)
                no_fire[cb::k1_no_fire_name(static_cast<cb::K1NoFire>(i))] =
                    c.no_fire[i];
            dauntless::host::kernel_session::k1_py_no_fire_into(no_fire.ptr());
            d["k1_no_fire"] = no_fire;
            // The launches the kernel could not make, by why.
            py::dict launch;
            for (size_t i = 0; i < c.launch_why.size(); ++i)
                launch[cb::k1_launch_why_name(static_cast<cb::K1LaunchWhy>(i))] =
                    c.launch_why[i];
            d["k1_launch_reasons"] = launch;
            // The queue entries K1 produced, by kind.
            py::dict entries;
            for (size_t i = 0; i < c.entries.size(); ++i)
                entries[cb::k1_effect_name(static_cast<cb::K1Effect>(i))] =
                    c.entries[i];
            d["k1_entries"] = entries;
            return d;
        });
        m.def("combat_k1_reset_counts", [] {
            dauntless::host::store_offmain::require_main("combat_k1_reset_counts");
            cb::k1_kernel().reset_counts();
            dauntless::host::kernel_session::k1_py_no_fire_reset();
        });
        m.def("combat_k1_no_fire",
              [](py::handle why, py::handle message) {
                  dauntless::host::store_offmain::require_main("combat_k1_no_fire");
                  dauntless::host::kernel_session::k1_no_fire(why.ptr(), message.ptr());
              },
              py::arg("why"), py::arg("message"),
              "Fire control's driver-side no-fire (kernel_session.h THE DRIVER'S "
              "NO-FIRES): counted under `why` and logged once per why.");
}

}  // namespace k1_fire_control_bindings
