// native/src/host/step_drivers.h
//
// THE STEP DRIVERS, natively (C runtime phase 2, T20 slice 20-I2b; Ruling
// T20-6 D-IF-1; t20-deep-I-F.md "20-I2"): native_combat's per-step scan --
// the tick's Ships roster read and the scan K4 and K3 share -- as native
// calls, statement for statement with the Python they replaced (CC-5), on
// the shared session pieces of kernel_session.h and the drivers' pieces of
// kernel_drivers.h. native_combat keeps the public names bound to the
// bindings (CC-1: `tick_ships = _h.combat_tick_ships`, `step_scan =
// _h.combat_take_step_scan`, `clear_step = _h.combat_clear_step`), so
// host_loop calls them as `_native_combat.step_scan()` and a test patches
// them there.
//
// THE STEP STATE (the deleted native_combat._step / _tick_ships): the tick's
// Ships roster read (a Python list, held until the step ends) and the
// step's scan (a StepScan, held likewise). Both are strong references; no
// pointer into either is held across Python.
//
// A StepScan (the deleted _StepScan; its type is _dauntless_host.StepScan,
// never built from Python): `ships` (the roster read it scanned: K4's
// indices are into it), `ok` (True once taken), `sets` (the Set handles in
// play, a list K4 may append to), `serial` (combat_step_serial() when it
// was taken: the drivers re-scan when the native state has been scanned
// since) and `k4_fresh` (True until K4 has used it). Each is a plain
// writable attribute.
//
// combat_tick_ships() -> list (native_combat.tick_ships): off the main
// thread RuntimeError FIRST (CPA-53); the Ships roster read
// (combat_step_roster's body: its handles held natively), held as the
// tick's read; returned.
//
// combat_take_step_scan() -> StepScan (native_combat.step_scan), in this
// order: off the main thread RuntimeError; require_configured (native_
// combat._require_live's RuntimeError); the held roster read, or a fresh
// one (tick_ships) when none is held or the native roster is not;
// native_combat.resolve_stale_part_slots(ships) by name (a step boundary);
// a new StepScan over that read, held as the step's (the one it replaces
// dropped); the torpedo table made current (torpedo_table_current's body)
// BEFORE the native scan reads the rows; combat_step_scan's body; each
// exclusion counted for the first time logged once through
// native_combat._log_once(("scan_excluded", why), text) by name (until
// 20-Z moves the once-table); then ok = True, sets, serial.
//
// THE CURRENT SCAN (the deleted _current_scan; K3 and K4 call it): the held
// scan, re-taken (combat_take_step_scan's body) when there is none or its
// serial is not the native state's.
//
// combat_clear_step() (native_combat.clear_step): off the main thread
// RuntimeError; when a scan or a roster read is held: the scan dropped,
// then the read, then the native step state emptied (combat_step_reset's
// body).
//
// Bindings (install): combat_tick_ships, combat_take_step_scan,
// combat_clear_step, combat_step_drivers_reset() (native_combat.reset's
// statements: the scan and the read dropped), and until K3 and K4 are C
// combat_current_scan() / combat_held_scan() (their Python's reads of THE
// CURRENT SCAN and of the held scan); TEST ONLY: test_step_state() ->
// {"held": the native roster held, "ships": the held read or None, "step":
// the held scan or None, "serial": the native serial}. Main thread, GIL
// held; every writer checks the main thread first.
#pragma once

#include <pybind11/pybind11.h>

#include "kernel_session.h"

namespace dauntless::host::step_drivers {

void install(pybind11::module_& m);

// THE CURRENT SCAN (the held scan, re-taken when stale): a new reference.
pyhelp::Ref current_scan(dauntless::host::kernel_session::Host& h);

}  // namespace dauntless::host::step_drivers
