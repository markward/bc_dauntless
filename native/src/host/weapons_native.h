// native/src/host/weapons_native.h
//
// WEAPONS ARE NATIVE (C runtime phase 2 Task 11, Track 3; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.1-§5.3, §10; recon r2-subsystems-weapons.md §1).
//
// engine/appc/weapon_subsystems.py's Weapon, WeaponSystem, TorpedoSystem,
// PhaserSystem, PulseWeaponSystem, TractorBeamSystem, PhaserBank,
// PulseWeapon, TractorBeam, TorpedoTube and TorpedoAmmoType are shadows over
// native state:
//
//   THE RECORD. A weapon's state is its Subsystem row's weapon kind record
//   and weapon parts (dauntless/combat/subsystem_members.h: SubsystemWeapon,
//   SubsystemWeaponSystem, SubsystemEnergyWeapon, SubsystemPulseWeapon,
//   SubsystemTube, SubsystemTorpedoSystem, SubsystemPhaserSystem,
//   SubsystemTractorSystem), an ammo type's its Ammo row (mirror.h AmmoRow).
//   The family's C methods (methods/weapon.def) read and write them; no
//   Python descriptor holds them. SetupProperties' pass 4 is C and writes
//   the energy-weapon and tube values into the record (ships_native.cc).
//   The pulse cannon's charge watcher (`_charge_watcher`) is a Python-object
//   slot whose state (`_watch_checks`, `_watch_value`) is the pulse record's
//   (subsystems_native.cc THE WATCHERS; weapons_native.cc THE PULSE CANNON'S
//   CHARGE WATCHER).
//
//   UpdateCharge IS THE C K0 STEP (k0_charging.h step_energy / step_pulse /
//   pulse_watch on the one weapon): its writes land in the record and its
//   effects -- a depleted bank's LOOP_STOP, a pulse cannon's WATCH -- are
//   appended to the effect queue while it defers, else delivered at once
//   (effect_drain::deliver_now), as the deleted Python's StopFiring and
//   watcher line did. The Python bodies are frozen in tests/helpers/
//   oracle_k0.py (the K0 differentials' reference).
//
//   THE DELIVERIES. The weapon effect kinds' bodies are C here (FIRE_SOUND,
//   LOOP_STOP, WEAPON_FIRED, WEAPON_FIRE_FAILED, TORPEDO_FIRED,
//   AMMO_CONSUMED, TORPEDO_RELOAD, WATCH, SPAWN), attached to the drain
//   (effect_drain::set_native_body), body for body the deleted Python's, in
//   its order with its error guards; effect_queue._DELIVER's slots for them
//   raise "delivered natively". SPAWN is the launch: the torpedo built, the
//   SDK projectile module's Create called out, the fire-time values written,
//   the set join (ET_TORPEDO_ENTERED_SET's synchronous handlers), the launch
//   sound, then ET_TORPEDO_FIRED or the bolt's damage scale and
//   ET_WEAPON_FIRED. Each SDK call stops the body and calls out; the
//   torpedo is held by a strong reference across every callout, so a
//   handler that deletes it mid-launch frees nothing the body still reads
//   (Review Focus 4).
//
// THE RULE (method_table.h): an App method a body asks of an App object is
// the C function the method table installed (resolve_fixed); a patch or
// subclass override changes Python callers only. SDK-forced and not-yet-
// native Python is called out to, by name at each call: native_combat's K1
// SDK routes (k1_can_fire, k1_fire, k1_dumb_fire; the bridge, Task 20; the
// launch pushes are C, launch_cache.h), weapon_subsystems' module helpers
// (_game_time, the projectile module resolution), the sound manager,
// projectiles.register (a charge watcher's crossings are its C walk,
// watcher_native.h fire_crossed), dev_mode, subsystems.subsystem_world_position
// (CanHit's mount, only where the twin cannot answer: below) and
// frames.containing_set (the range gate's same-set test). Every event post
// is the C AddEvent, event_bus.h `post` (Ruling OVR-1 slice 2b: a patch is
// seen by Python callers only).
//
// THE WEAPON GEOMETRY (Task 11 fix round 1): CalculateRoughDirection,
// PhaserBank.CanHit and PhaserSystem._can_engage compute through
// weapon_geometry.h's one implementation (emitter_world_direction /
// emitter_in_arc / within_range, which the kernels' twins call), reading
// the emitter's record and the ship's GetWorldRotation / the objects'
// GetWorldLocation as the deleted Python helpers did (weapons_native.cc
// geom; frozen oracle tests/helpers/oracle_weapon_geometry.py). The module
// functions weapon_emitter_world_direction / weapon_emitter_in_arc /
// weapon_target_within_range_gu are those front-ends, bound to
// weapon_subsystems' names for engine callers.
//
// CanHit's MOUNT (Task 11 fix round 2): the kernels' twin
// subsystem_world_position(Mirror&, ...) (weapon_geometry.h; its memo while
// step_memo is active) for a bank with a row and a ship that is None or has
// one. The Python subsystems.subsystem_world_position answers, by name, for
// a row-less bank or ship, a twin refusal (PartStale and every other
// std::invalid_argument), and while the published-pose read window is open
// (ruling T11-R4: the twin reads the published pose there, the SDK's CanHit
// read the live store; stock code never calls CanHit inside the window, its
// one SDK caller being a timer process).
//
// ShipSubsystem.GetWorldLocation's mount is the same twin, by the same rule
// (mount_twin below; checkpoint A sweep A5a, m11).
//
// THREADS: every record write refuses off the main thread FIRST, nothing
// written (subsystems_native.h main_only). Reads are any thread's (the GIL).
#pragma once

#include <Python.h>

namespace dauntless::host::weapons {

// Attaches the delivery bodies and adds the module surface (weapon_init,
// weapon_kind_init). 0, or -1 with a Python error.
int install(PyObject* module);

// THE MOUNT TWIN (CanHit's MOUNT above, and ShipSubsystem.GetWorldLocation's):
// the kernels' subsystem_world_position(sub, ship) for a subsystem with a
// row and a ship that is None or has one, outside the published-pose read
// window (ruling T11-R4), memoised while step_memo is active. 1 with
// out[0..2]; 0 when the Python subsystems.subsystem_world_position must
// answer (a row-less subsystem or ship, the window open, a twin refusal:
// any std::invalid_argument, PartStale included); -1 with an error.
int mount_twin(PyObject* sub, PyObject* ship, double out[3]);

// THE MOUNT FALLBACKS (TEST ONLY: test_mount_fallbacks()): `reason` counted.
void count_mount(const char* reason);

// THE MOUNT (T20 slice 20-Xb X-1b): the world mount of `sub` on `ship`
// (None: the ship `sub` climbs to) as the deleted
// subsystems.subsystem_world_position answered it -- the twin above where
// it answers (`allow_memo`: its step memo while step_memo is active), else
// THE PORT, that body statement for statement in C: the sub's GetPosition,
// its part's articulation (articulation.part_transform_point's C, the
// property rule physical_parents.property_of by name), the ship's
// GetWorldLocation / GetWorldRotation, all as native code calls them. The
// port takes every case the twin cannot: a subsystem or ship with no row
// (an object emitter's property, a test double), the published-pose read
// window open (ruling T11-R4: the live store, what the getters read), a
// posed ship's part slot not current (PartStale) and any other twin
// refusal. No Python function answers it any more. 0 with out[0..2], or -1.
int mount_world(PyObject* sub, PyObject* ship, bool allow_memo, double out[3]);

// The deleted subsystems._mount_at_pose(sub, ship, loc, rot): THE PORT with
// an explicit pose (`rot` nullptr: the ship's GetWorldRotation). 0, or -1.
int mount_at(PyObject* sub, PyObject* ship, PyObject* ship_pos, PyObject* rot, double out[3]);

// ── The method table's C functions (methods/weapon.def) ─────────────────────
// Calling conventions as subsystems_native.h's.

// Weapon (a TorpedoTube's base)
PyObject* w_fire(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* w_can_fire(PyObject* self, PyObject*);
PyObject* w_stop_firing(PyObject* self, PyObject*);
PyObject* w_is_firing(PyObject* self, PyObject*);
PyObject* w_fire_dumb(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* w_rough_direction(PyObject* self, PyObject*);
PyObject* w_weapon_appeal(PyObject* self, PyObject*);
PyObject* w_is_member_of_group(PyObject* self, PyObject* g);
PyObject* zero(PyObject* self, PyObject*);
PyObject* one(PyObject* self, PyObject*);

// WeaponSystem (ws_target_list: the members as a tuple, tests and the
// golden harness' reads)
PyObject* ws_set_single_fire(PyObject* self, PyObject* v);
PyObject* ws_should_be_aimed(PyObject* self, PyObject*);
PyObject* ws_get_firing_chains(PyObject* self, PyObject*);
PyObject* ws_set_firing_chain_mode(PyObject* self, PyObject* n);
PyObject* ws_active_chain_groups(PyObject* self, PyObject*);
PyObject* ws_add_target(PyObject* self, PyObject* target);
PyObject* ws_get_num_targets(PyObject* self, PyObject*);
PyObject* ws_target_list(PyObject* self, PyObject*);
PyObject* ws_is_in_target_list(PyObject* self, PyObject* target);
PyObject* ws_stop_firing(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* ws_stop_firing_at_target(PyObject* self, PyObject* target);
PyObject* ws_is_firing(PyObject* self, PyObject*);
PyObject* ws_get_target(PyObject* self, PyObject*);
PyObject* ws_set_target(PyObject* self, PyObject* target);
PyObject* ws_get_weapon_system_type(PyObject* self, PyObject*);
PyObject* ws_set_weapon_system_type(PyObject* self, PyObject* v);
PyObject* ws_get_num_weapons(PyObject* self, PyObject*);
PyObject* ws_get_weapon(PyObject* self, PyObject* i);

// The energy weapons (PhaserBank, PulseWeapon, TractorBeam)
PyObject* ew_can_fire(PyObject* self, PyObject*);
// THE STRIP (T20 slice 20-Z2 A6): ShipSubsystem._emitter_world_position()
// (THE MOUNT with no ship) and _strip_emit_position(target_world) (the
// phaser strip's closest point to the target in yaw), the deleted Python of
// engine/appc/subsystems.py statement for statement, frozen in
// tests/helpers/oracle_strip_geometry.py. Each a fresh TGPoint3.
PyObject* ss_emitter_world_position(PyObject* self, PyObject*);
PyObject* ss_strip_emit_position(PyObject* self, PyObject* target_world);
PyObject* ew_fire(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* ew_stop_firing(PyObject* self, PyObject*);
PyObject* ew_is_firing(PyObject* self, PyObject*);
PyObject* ew_is_beam_on(PyObject* self, PyObject*);
PyObject* ew_accumulate_dwell(PyObject* self, PyObject* dt);
PyObject* ew_take_dwell(PyObject* self, PyObject*);
PyObject* ew_set_power_setting(PyObject* self, PyObject* v);
PyObject* ew_update_charge(PyObject* self, PyObject* dt);
PyObject* ew_get_charge_percentage(PyObject* self, PyObject*);
PyObject* ew_set_charge_level(PyObject* self, PyObject* v);
PyObject* pb_charge_percentage(PyObject* self, PyObject*);
PyObject* pb_can_hit(PyObject* self, PyObject* point);
PyObject* pu_set_property(PyObject* self, PyObject* prop);
PyObject* pu_get_launch_speed(PyObject* self, PyObject*);
PyObject* pu_get_charge_watcher(PyObject* self, PyObject*);
PyObject* pu_get_damage_scale(PyObject* self, PyObject*);
PyObject* pu_shot_cost(PyObject* self, PyObject*);
PyObject* pu_stop_firing(PyObject* self, PyObject*);

// TorpedoSystem
PyObject* ts_get_num_ammo_types(PyObject* self, PyObject*);
PyObject* ts_remove_ammo_type(PyObject* self, PyObject* slot);
PyObject* ts_load_ammo_type(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* ts_get_num_ready(PyObject* self, PyObject*);
PyObject* ts_get_num_available(PyObject* self, PyObject* slot);
PyObject* ts_fill_ammo_type(PyObject* self, PyObject* slot);
PyObject* ts_is_ammo_type_selectable(PyObject* self, PyObject* slot);
PyObject* ts_get_selectable_ammo_slots(PyObject* self, PyObject*);
PyObject* ts_get_current_ammo_slot(PyObject* self, PyObject*);
PyObject* ts_add_ammo_type(PyObject* self, PyObject* ammo);
PyObject* ts_set_ammo_type(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* ts_unload_all_tubes(PyObject* self, PyObject* reload_at_once);
PyObject* ts_get_ammo_type(PyObject* self, PyObject* slot);
PyObject* ts_get_current_ammo_type(PyObject* self, PyObject*);
PyObject* ts_set_current_ammo_slot(PyObject* self, PyObject* slot);
PyObject* ts_cycle_ammo_type(PyObject* self, PyObject*);
PyObject* ts_set_skew_fire(PyObject* self, PyObject* flag);
PyObject* ts_set_firing_chain_mode(PyObject* self, PyObject* n);
PyObject* ts_post_cant_fire(PyObject* self, PyObject*);

// PhaserSystem
PyObject* ps_set_power_level(PyObject* self, PyObject* v);
PyObject* ps_get_aimed_weapon(PyObject* self, PyObject*);
PyObject* ps_set_aimed_weapon(PyObject* self, PyObject* v);
PyObject* ps_can_engage(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);

// TractorBeamSystem
PyObject* tbs_wants_power(PyObject* self, PyObject*);
PyObject* tbs_any_child_firing(PyObject* self, PyObject*);
PyObject* tbs_set_mode(PyObject* self, PyObject* mode);
PyObject* tbs_is_engaged(PyObject* self, PyObject*);
PyObject* tbs_is_firing(PyObject* self, PyObject*);
PyObject* tbs_stop_firing(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* held_can_engage(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);

// TorpedoTube
PyObject* tt_resize_slots(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* tt_set_num_ready(PyObject* self, PyObject* v);
PyObject* tt_inc_num_ready(PyObject* self, PyObject*);
PyObject* tt_dec_num_ready(PyObject* self, PyObject*);
PyObject* tt_set_last_fire_time(PyObject* self, PyObject* v);
PyObject* tt_reload_torpedo(PyObject* self, PyObject*);
PyObject* tt_unload_torpedo(PyObject* self, PyObject*);
PyObject* tt_set_skew_fire(PyObject* self, PyObject* flag);
PyObject* tt_set_slot(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* tt_restart_reloading_slots(PyObject* self, PyObject* now);
PyObject* tt_reload_slot_progress(PyObject* self, PyObject*);

// The test-only members surface (subsystems_native.cc subsystem_members /
// subsystem_set_members): the weapon members with no plain field form --
// `_target`, `_held_target` (objects), `_target_offset`, `_held_offset`
// (TGPoint3 or None), `_target_list` (a tuple), `_ammo_by_slot` (a dict),
// `_selected_slot` (None for -1), `_engage_state` (None or the captured
// geometry's dict). NEW / 0, or nullptr / -1.
PyObject* member_get(PyObject* sub, const char* name);
int member_set(PyObject* sub, const char* name, PyObject* value);

// The projectile script PulseWeapon.Fire would import for a pulse cannon
// (the deleted weapon_subsystems.pulse_module_script as native code reads it;
// test_pulse_module_script, TEST ONLY; the launch cache's
// read, launch_cache.h): its property's GetModuleName(), or "" -- both App
// methods as native code calls them (a patch is not honoured; a test
// double is asked by attribute). NEW, or nullptr with the error.
PyObject* module_script(PyObject* bank);

// ── Shared with host_bindings.cc's StartFiring (namespace startfire) ──────
// The engage's writes, on a ShipSubsystem's record (refused off the main
// thread first): 0, or -1 with a Python error.
namespace shared {
// which: 0 the held trigger (`_fire_held`), 1 the force update.
int set_flag(PyObject* sys, int which);
int set_held_target(PyObject* sys, PyObject* value);
int set_held_offset(PyObject* sys, PyObject* value);
int add_target(PyObject* sys, PyObject* target);
// The target list's members, a NEW list in *out (its tidy made).
int target_members(PyObject* sys, PyObject** out);
}  // namespace shared

}  // namespace dauntless::host::weapons
