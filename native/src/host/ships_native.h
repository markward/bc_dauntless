// native/src/host/ships_native.h
//
// SHIPCLASS'S NON-MOTION SURFACE AND SetupProperties ARE C (C runtime phase 2
// Task 13, Track 3; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-
// native-objects-design.md §5.1, §5.2, §10; recon r1-object-ship.md §1.7).
//
// engine/appc/ships.py's ShipClass is a shadow over native state for its
// identity, flags, targets, AI attachment, subsystem slots, alert level,
// death script and SetupProperties; its motion surface is Task 14's
// (ship_motion_native.*), its in-system warp Task 15's (SetAI / ClearAI
// call its C end, travel_native.h end_in_system_warp), its articulation
// Task 16's.
//
//   THE IDENTITY MEMBERS. Genus, species, affiliation, damage resolution,
//   the specular coefficient, the net player id and the docked / destroy-
//   broken-systems flags are members of the ship's native object record
//   (dauntless/combat/object_members.h, ObjectMembers' ShipClass part): its
//   Object row, else THE PARKED RECORD (objects_native.h), so they survive a
//   lost row like every ObjectClass member. The strings (ship name, AI
//   string, model file, death explosion sound, death script), the raw net
//   type and the object emitters are Python objects, held in the instance
//   dict (spec §10's Python-object slots).
//
//   THE ROW-BACKED STATE. The target, the target subsystem, the manual aim
//   offset and its flag, the AI root, the twelve subsystem slots and the
//   powered-consumer list, the hurtable / invincible / stationary flags and
//   the alert level are the ship's Object row fields the kernels read. The C
//   methods read and write them there, in the rows' encodings with the
//   deleted Python bodies' side effects (a slot's mount-order push, the warp
//   slot's arriving push, has_target, has_ai, the `<name>_keep` liveness
//   keep and its -2 answer). Fix round 1 (ruling T13-1): while the ship has
//   no row they live in THE PARKED RECORD with the identity members
//   (objects_native.h): park keeps every referent in its keep and stores -2
//   (a handle can go stale while the ship has no row), unpark and the push's
//   ship_refresh_refs re-derive each handle from its keep (a ShipClass
//   instance's only: another Object row's fields are left alone). Never an
//   attribute (ruling T14-1). object_init("ship") writes their defaults.
//   No class attribute of those names exists (T20 slice 20-S deleted the
//   test-only ships._ShipField bridge; tests/unit/test_p2_exit.py clause 7):
//   a test reads and writes them by name through ship_members /
//   ship_set_members (raw, no attach, no event, refused off the main thread;
//   tests/helpers/ship_members.py). The engine's native readers call slot_of / get_ai /
//   get_target (subsystem_match, death_walk, damage_queues, travel_native,
//   the firesync glue, IsCloaked).
//
//   THE HULL BOX AND THE AI DUE STAMP (T20 slice 20-M2; their owned
//   descriptors are deleted). The cached shield hull box (the row's
//   _shield_hull_box_center / _half with hull_box_set: the K2 face rule's,
//   the bubble entry's and the collision's input) is written by the realize
//   step through ShipClass._set_shield_hull_box (an EXTENSION, decision
//   M2-1): None, or exactly a list or tuple of (centre, half extents), each
//   a list or tuple of three ints and floats; anything else is TypeError,
//   counted in setter_refusals() under `_shield_hull_box`, nothing written
//   (the deleted OwnedHullBox's rule); the main-thread check comes first.
//   combat._hull_box_for reads it through ship_shield_hull_box(ship). The
//   AI roster's due stamp (ai_next_walk_due, NaN = no stamp; aitree.cc
//   reads and writes the row) is read by the AI inspector through
//   ship_ai_walk_due(ship) (None with no stamp). Both readers refuse what
//   is no ObjectClass (TypeError; their Python callers route by type) and
//   take no thread check. Both members park and return with the record
//   (objects_native.cc copy_family), and are ship_members names.
//
//   THE SETTERS' REFUSALS (Task 13 fix round 2). Each App setter refuses
//   what the deleted Python body and its owned descriptor refused, with the
//   same error, before anything is written: SetAlertLevel / SetStationary
//   take int(v) (int()'s own error), then an int past int64 is TypeError
//   "<name> cannot hold int: ...", counted in native_combat.
//   setter_refusals() (the deleted OwnedScalar(int)); SetTarget's referent
//   with no truth value is TypeError, counted under `_target` (the deleted
//   OwnedTargetRef); SetHurtable / SetInvincible / UseTargetOffsetTG raise
//   bool()'s / int()'s own error, as their bodies did. The test-only write
//   (ship_set_members) stays raw: int()'s error, OverflowError.
//
//   NATIVE CALLS (THE RULE, method_table.h). A method of another App object
//   (a subsystem's SetMaxCondition, a property's GetMass, the cloak's
//   IsTryingToCloak) is called through the C function the method table
//   installed on the first App class of its MRO (method_table::resolve_
//   fixed); a patch, a subclass override or an instance attribute is never
//   consulted. One exception, a callout by attribute: an object whose MRO
//   declares no such C function (a test double, an ObjectEmitter, a menu).
//   (THE WEAPON JOIN -- a weapon or weapon system called by attribute while
//   its family was Python -- left with C runtime phase 2 Task 11c: the
//   weapons' C functions are called, and SetupProperties' pass 4 writes
//   their charge and reload values into the weapon record through the
//   member setters, ships_native.cc copy_weapon_field.)
//
//   CALLOUTS (SDK-forced or engine Python that does not move here), each by
//   name at call time as the deleted body made it:
//   set_index.target_id for a target that is no ObjectClass (SetTarget's
//   set index write is C: set_index.h, checkpoint A sweep A8c-3; the
//   deleted set_index.on_target_changed); the target menu's rows (SetTarget's
//   headless fallback, swallowed); the projectile
//   modules (`__import__`, GetName / GetLaunchSpeed / GetPowerCost); the
//   subsystem, weapon and ObjectEmitter constructors (the bridge's
//   mount-order, arriving and posed-parts pushes, Task 20, are C:
//   part_slots.h, travel_native.h); events._resolve_handler and
//   the death script. (A swallow logs through the C log_swallowed,
//   dev_log.h: Ruling OVR-1 slice 4f, no lookup. SetAI / ClearAI's retired
//   tree is released by the C release_tree, ai_teardown_native.h, since
//   Ruling OVR-1 slice 4e-ii: no callout. Every event post,
//   ET_TARGET_WAS_CHANGED unguarded, is the C AddEvent, event_bus.h `post`
//   (Ruling OVR-1 slice 2b: a patch is seen by Python callers only).)
//
// THREADS -- THE MAIN-THREAD RULE: every record write (each setter, SetAI,
// ClearAI, SetTarget, SetAlertLevel, SetupProperties) is refused off the
// main thread with RuntimeError "<Class>.<method>: ... nothing was
// written", the thread checked FIRST; a row-backed write then refuses
// while a released compute runs (THE COMPUTE TRIPWIRE, mirror.h). Reads
// answer on any thread. The GIL is held throughout.
#pragma once

#include <Python.h>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::ships {

// Adds the module surface (ship_resolve_torpedo_ammo, ship_detach_ai,
// ship_set_slot, ship_powered_consumers). 0, or -1.
int install(PyObject* module);

// ── For native callers (C runtime phase 2 Task 13 fix round 1) ─────────────
// The twelve subsystem slots, in GetSubsystems' order: sensor, impulse,
// warp, torpedo, phaser, pulse, tractor, shield, power, repair, cloak, hull.
constexpr int kNumSlots = 12;
enum SlotIndex : int { kSlotImpulse = 1, kSlotPower = 8, kSlotCloak = 10, kSlotHull = 11 };
// Slot `i`'s referent as its C getter answers it, NEW; nullptr with
// RuntimeError for a ship with no native record (ruling T14-1).
PyObject* slot_of(PyObject* ship, int i);
// The powered consumers in attach order, a NEW tuple (or nullptr).
PyObject* powered_consumers_of(PyObject* ship);
// `ship`'s AI root cleared with no retirement and no ET_AI_DONE (the death
// walk's and ai_teardown's detach; a rock's): the row's ai_root / has_ai and
// the keep. THE MAIN-THREAD RULE first. 0, or -1 with the error.
int detach_ai(PyObject* ship);
// `ship.<slot i> = value` with the slot write's own side effects (the mount
// order push, the warp slot's arriving flag) and no attach (a rock's hull,
// SetupProperties' pass 3). 0, or -1.
int write_slot(PyObject* ship, int i, PyObject* value);
// THE LOCK-OWNERSHIP RULE (Mark 2026-12-03, "parent first"), shared by
// SetTarget's foreign-lock drop and the FireScript sync's
// _subsystem_belongs_to (fire_script_bindings.cc): `sub`, a ShipSubsystem,
// belongs to `target` when its parent climb (GetParentShip: the field,
// else the climb) reaches it. Only a subsystem with NO parent ship is
// asked for by slot: a ShipClass target's 12 slots, every one read and
// then compared as `in` does; any other target's GetSubsystems() only when
// `ask_other` (else it is not the target's). A slot read, the compare or
// that call raising an Exception reads "no"; anything else propagates.
// 1, 0, or -1 with the error.
int subsystem_belongs_to(PyObject* sub, PyObject* target, bool ask_other);

// THE PARKED RECORD's references (objects_native.cc park / unpark): the
// row's referents kept in their `<name>_keep` and the parked fields -2 (a
// keep answers; a handle can go stale while the ship has no row); at a new
// row, each handle re-derived from its keep. A ShipClass's only (by its
// real type): any other Object row is left alone. Python code can run in a
// module attribute read, an exact dict's item writes (a dropped value's
// dealloc) and the kept target's truth test; any error is cleared, and a
// C++ exception (an allocation's) loses the references, never escapes.
void park_refs(PyObject* o, const dauntless::combat::ObjectRow& row,
               dauntless::combat::ObjectRow& parked) noexcept;
// unpark_refs takes the row's HANDLE and fetches the row itself, after the
// one read that runs Python (the kept target's truth test).
void unpark_refs(PyObject* o, std::int64_t h) noexcept;

// ── The method table's C functions (methods/ship.def) ──────────────────────
using Fast = PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t, PyObject*);

// Identity and flags.
PyObject* get_genus(PyObject* self, PyObject*);
PyObject* set_genus(PyObject* self, PyObject* v);
PyObject* get_species(PyObject* self, PyObject*);
PyObject* set_species(PyObject* self, PyObject* v);
PyObject* get_affiliation(PyObject* self, PyObject*);
PyObject* set_affiliation(PyObject* self, PyObject* v);
PyObject* get_ship_name(PyObject* self, PyObject*);
PyObject* set_ship_name(PyObject* self, PyObject* v);
PyObject* get_ai_string(PyObject* self, PyObject*);
PyObject* set_ai_string(PyObject* self, PyObject* v);
PyObject* get_damage_resolution(PyObject* self, PyObject*);
PyObject* set_damage_resolution(PyObject* self, PyObject* v);
PyObject* get_model_filename(PyObject* self, PyObject*);
PyObject* set_model_filename(PyObject* self, PyObject* v);
PyObject* is_stationary(PyObject* self, PyObject*);
PyObject* set_stationary(PyObject* self, PyObject* v);
// T20 slice 20-M2: the realize step's cache of the hull AABB (an EXTENSION).
PyObject* set_shield_hull_box(PyObject* self, PyObject* box);
PyObject* is_immobile(PyObject* self, PyObject*);
PyObject* get_death_explosion_sound(PyObject* self, PyObject*);
PyObject* set_death_explosion_sound(PyObject* self, PyObject* v);
PyObject* get_specular_ks(PyObject* self, PyObject*);
PyObject* set_specular_ks(PyObject* self, PyObject* v);
PyObject* set_net_type(PyObject* self, PyObject* v);
PyObject* get_net_type(PyObject* self, PyObject*);
PyObject* get_net_player_id(PyObject* self, PyObject*);
PyObject* set_net_player_id(PyObject* self, PyObject* v);
PyObject* is_player_ship(PyObject* self, PyObject*);
PyObject* get_ship_property(PyObject* self, PyObject*);
PyObject* is_docked(PyObject* self, PyObject*);
PyObject* set_docked(PyObject* self, PyObject* v);
PyObject* is_destroy_broken_systems(PyObject* self, PyObject*);
PyObject* set_destroy_broken_systems(PyObject* self, PyObject* v);
PyObject* is_invincible(PyObject* self, PyObject*);
PyObject* set_invincible(PyObject* self, PyObject* v);
PyObject* is_hurtable(PyObject* self, PyObject*);
PyObject* set_hurtable(PyObject* self, PyObject* v);
PyObject* is_immune_to_damage(PyObject* self, PyObject*);
PyObject* set_death_script(PyObject* self, PyObject* v);
PyObject* get_death_script(PyObject* self, PyObject*);
PyObject* run_death_script(PyObject* self, PyObject*);

// Alert level.
PyObject* get_alert_level(PyObject* self, PyObject*);
PyObject* set_alert_level(PyObject* self, PyObject* v);
PyObject* process_event(PyObject* self, PyObject* event);

// AI attachment.
PyObject* get_ai(PyObject* self, PyObject*);
PyObject* set_ai(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* clear_ai(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                   PyObject* kwnames);

// Targets.
PyObject* get_target(PyObject* self, PyObject*);
PyObject* set_target(PyObject* self, PyObject* target);
PyObject* get_target_subsystem(PyObject* self, PyObject*);
PyObject* set_target_subsystem(PyObject* self, PyObject* s);
PyObject* get_target_offset_tg(PyObject* self, PyObject*);
PyObject* use_target_offset_tg(PyObject* self, PyObject* v);
PyObject* set_manual_target_offset(PyObject* self, PyObject* offset);
PyObject* is_using_target_offset(PyObject* self, PyObject*);

// Subsystem slots.
PyObject* attach_subsystem(PyObject* self, PyObject* s);
PyObject* add_powered_consumer(PyObject* self, PyObject* s);
PyObject* get_sensor(PyObject* self, PyObject*);
PyObject* set_sensor(PyObject* self, PyObject* s);
PyObject* get_impulse(PyObject* self, PyObject*);
PyObject* set_impulse(PyObject* self, PyObject* s);
PyObject* get_warp(PyObject* self, PyObject*);
PyObject* set_warp(PyObject* self, PyObject* s);
PyObject* get_torpedo(PyObject* self, PyObject*);
PyObject* set_torpedo(PyObject* self, PyObject* s);
PyObject* get_phaser(PyObject* self, PyObject*);
PyObject* set_phaser(PyObject* self, PyObject* s);
PyObject* get_pulse(PyObject* self, PyObject*);
PyObject* set_pulse(PyObject* self, PyObject* s);
PyObject* get_tractor(PyObject* self, PyObject*);
PyObject* set_tractor(PyObject* self, PyObject* s);
PyObject* get_shield(PyObject* self, PyObject*);
PyObject* set_shield(PyObject* self, PyObject* s);
PyObject* get_power(PyObject* self, PyObject*);
PyObject* set_power(PyObject* self, PyObject* s);
PyObject* get_repair(PyObject* self, PyObject*);
PyObject* set_repair(PyObject* self, PyObject* s);
PyObject* get_cloak(PyObject* self, PyObject*);
PyObject* set_cloak(PyObject* self, PyObject* s);
PyObject* get_hull(PyObject* self, PyObject*);
PyObject* set_hull(PyObject* self, PyObject* s);
PyObject* get_weapon_system_group(PyObject* self, PyObject* group);
PyObject* stop_firing_weapons(PyObject* self, PyObject*);
PyObject* is_trying_to_cloak(PyObject* self, PyObject*);
PyObject* get_subsystems(PyObject* self, PyObject*);
PyObject* get_object_emitters(PyObject* self, PyObject*);
PyObject* get_subsystem_by_property(PyObject* self, PyObject* prop);

// Setup.
PyObject* setup_properties(PyObject* self, PyObject*);

// The object_refresh_containing_set / ship_refresh_refs /
// subsystem_refresh_refs binding's body: 0, or -1 with the error.
int refresh_refs_c(PyObject* o);

}  // namespace dauntless::host::ships
