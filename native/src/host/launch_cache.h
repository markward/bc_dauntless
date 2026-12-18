// native/src/host/launch_cache.h
//
// THE LAUNCH CACHE, natively (C runtime phase 2, T20 slice 20-I2a; Rulings
// T20-9 I2-1, I2-2, I2-4; t20-deep-I-F.md "20-I2"). The per-type launch
// cache K1's native launches read (launch deferral, ruling P6 extended to
// tubes; spec 2026-11-02-combat-launch-deferral §4.1), moved out of
// native_combat (push_pulse_params, push_ammo_launch, push_slot0_launch,
// _refresh_stale_launches, refresh_stale_pulse_params, refresh_pulse_params,
// mark_pulse_stale, reset()'s window close) and weapon_subsystems (its three
// push-side caches and tube_launch_params), statement for statement (CC-5).
//
// THE STATE (C, the main thread's):
//   * tube: {torpedo script: (state, speed)} -- a script's launch as the
//     cache learnt it (the deleted weapon_subsystems._tube_launch_cache);
//   * pulse_params: {pulse script: (module_ok, launch_speed, lifetime)}
//     (_pulse_params_cache);
//   * pulse_modules: {pulse script: the module those params were read
//     from}, insertion order kept (_pulse_modules);
//   * stale: the projectile-module cache was reset (a mission swap) and the
//     rows already built have not re-read their launch (native_combat.
//     _pulse_stale: THE P6 WINDOW).
// The states are mirror.h's ammo_launch_state: 0 not cached, 1 cached,
// 2 unresolved (no module, or no script).
//
// What stays Python and is called out BY NAME, only on a cache miss (I2-1;
// callout.h): weapon_subsystems._resolve_projectile_module(script) (the SDK
// import, its photon fallback, its own memo `_projectile_modules` and its
// once-log gate) and _resolve_pulse_module(script); the module a cached
// launch carries is read from weapon_subsystems._projectile_modules by
// name. (The pulse cannon test is THE CLASS FACTS' weapon kind, C:
// class_facts.h; T20 slice 20-G5a.) Also by name: engine.appc.properties.
// WeaponSystemProperty (the slot-0 isinstance), App.g_kModelPropertyManager
// (its `_local` / `_global` stores); the live test is THE LIVE FLAG
// (row_register.h, C). A pulse cannon's script is weapons_native.h module_script
// (GetProperty / GetModuleName as native code calls them: a patch is not
// honoured, I2-4 Option A). tube_launch_params calls the resolved module's
// GetLaunchSpeed BY ATTRIBUTE (I2-2: an SDK script module, not an App
// object; through the object resolved, never a fresh sys.modules lookup).
//
// THE DOORS (each refuses off the main thread FIRST, store_offmain.h
// require_main's RuntimeError naming the door, before any read or write;
// CPA-53):
//   launch_push_pulse(bank)       a pulse cannon's module, module_ok, then
//                                 launch_speed and lifetime (each only while
//                                 the bank still has its row); the window
//                                 closed first (the deleted native_combat.
//                                 push_pulse_params);
//   launch_push_ammo(ammo)        the window closed first, the script's
//                                 launch cached (a learnt launch re-pushes
//                                 every live weapon system template whose
//                                 slot 0 names it), the Ammo row pushed
//                                 (push_ammo_launch; alias of the name);
//   launch_push_slot0(prop)       a weapon system template's slot 0: its
//                                 script's launch cached, then written into
//                                 the template's record (the deleted
//                                 push_slot0_launch; no window check, as
//                                 the Python);
//   launch_mark_stale()           the window opened (mark_pulse_stale);
//   launch_refresh_stale()        closed with a re-read of every built bank,
//                                 ammo type and REACHABLE template
//                                 (refresh_stale_pulse_params);
//   launch_refresh_stale_launches() the K1 entry's: the window closed, then
//                                 every pulse module no longer sys.modules'
//                                 dropped from both caches and every cannon
//                                 of it re-pushed (the deleted
//                                 _refresh_stale_launches);
//   launch_close_window()         reset()'s: the window closed with no
//                                 resolve (each live template re-reads the
//                                 cache as it stands) while native_combat.
//                                 _enabled is True;
//   launch_cache_clear()          the three caches emptied (weapon_
//                                 subsystems._reset_projectile_module_cache).
// TEST ONLY: test_launch_cache(set=None) -> {"tube", "pulse_params",
// "pulse_modules" (copies), "stale", "resolves" (SDK resolve callouts
// made), "sites" ({"refresh_all", "compare"}: the refresh's and the module
// comparison's entries)} read before any Python runs (CPA-66), or the
// state replaced (each cache by a copy of the dict given); test_tube_launch_
// params(mod) -> tube_launch_params(mod).
//
// Every function: the GIL held; C++ ones throw py::error_already_set (or a
// C++ exception the boundary translates). The *_c forms are the C-API
// callers' (weapons_native, ammo_native, properties_native): 0, or -1 with
// the Python error set.
#pragma once

#include <Python.h>

#include <pybind11/pybind11.h>

namespace dauntless::host::launch_cache {

void push_pulse(PyObject* bank);
void push_ammo(PyObject* ammo);
void push_slot0(PyObject* prop);
void mark_stale();
void refresh_stale();
void refresh_stale_launches();
void close_window();
void clear();

// Whether refresh_stale_launches() has anything to do (the K1 entry's cheap
// check, kernel_session.h entry): the window open, or a pulse module that
// is no longer sys.modules' (or sys.modules is not a dict). A read: no
// Python runs, nothing written.
bool launches_stale();

// K2's step 5 (kernel_drivers.h): the window open.
bool window_open();

int push_pulse_c(PyObject* bank);
int push_ammo_c(PyObject* ammo);
int push_slot0_c(PyObject* prop);

void install(pybind11::module_& m);

}  // namespace dauntless::host::launch_cache
