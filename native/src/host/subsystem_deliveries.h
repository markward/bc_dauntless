// native/src/host/subsystem_deliveries.h
//
// The subsystem family's delivery bodies in C (C runtime phase 2 Task 10;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.2, §10). The deleted Python is the specification, body for
// body, in its order:
//
//   THE EVENT POSTS   ShipSubsystem._fire_threshold_event (source the
//                     subsystem, destination its owning ship),
//                     PoweredSubsystem._fire (source = destination = the
//                     parent ship, else the subsystem), CloakingSubsystem.
//                     _fire (the contact list marked dirty first, unguarded),
//                     RepairSubsystem._fire_repair_event (a TGObjPtrEvent:
//                     source and objptr the subsystem, destination the bay's
//                     owning ship unless given). Each post is raise-safe as
//                     the deleted body was: an Exception goes to
//                     engine.dev_mode.log_swallowed(<its context>, e), a
//                     BaseException propagates.
//   THE CLOAK'S EFFECTS  StartCloaking's (the dev log, ET_CLOAK_BEGINNING,
//                     the "Cloak" SFX, the weapon stop) and StopCloaking's
//                     (the dev log, ET_DECLOAK_BEGINNING, "Uncloak").
//   THE NATIVE BODIES  effect_drain::set_native_body for every subsystem-
//                     family kind: TRACTOR_STARTED / _STOPPED, SHIELD_CROSS,
//                     BATTERY_CROSS, BREACH, DECLOAK, CLOAK_DONE,
//                     REPAIR_CANNOT, REPAIR_DONE, CLOAK_BEGIN, DECLOAK_BEGIN,
//                     DEF_LOG, COND_WATCH, SUBSYS_EVENT, REPAIR_ADD (and
//                     Task 12's ZERO_CROSS, SPLASH, WEAPON_HIT), so
//                     effect_queue._DELIVER's slots for them are never read
//                     (each raises "delivered natively" if called).
//   THE HULL CASCADE  subsystem_cascade's gate (IsDestroyBrokenSystems) and
//                     fire (every subsystem once: the hull, the power plant,
//                     then the subsystem walk's leaves (subsystems_native.h
//                     iter_subsystems, C since Task 12); each through the
//                     ship's DestroySystem, the C method since Task 12
//                     slice 3, or the death bodies' TEST seam).
//   THE DAMAGE KINDS' BODIES (Task 12, carry T10-1)  ZERO_CROSS (THE CHECK,
//                     death_native.h), SPLASH (ship_death.deliver_splash) and
//                     WEAPON_HIT (the deleted combat.post_weapon_hit: a
//                     WeaponHitEvent posted through the event manager).
//
// THE RULE (method_table.h): an App method the bodies ask of an App object
// is the C function the method table installed (resolve_fixed); a method
// not yet native (ShipClass's GetRepairSubsystem, IsDestroyBrokenSystems)
// and an object that is no
// App object (a test double) are asked by attribute. SDK-forced and
// not-moving Python is called out to, by name at each call (a watcher's
// crossings are its C walk, watcher_native.h fire_crossed, whose posts run
// the SDK's range handlers), contact_refresh.mark_dirty,
// objects' IsTargetable fallback, the sound
// manager, ship_death.deliver_splash, events.WeaponHitEvent,
// engine.core.ids.implements, print. The swallow log and the --developer
// flag are C (dev_log.h log_swallowed / developer_mode; Ruling OVR-1 slice
// 4f: no lookup), and so is every event post: the C AddEvent, event_bus.h
// `post` (Ruling OVR-1 slice 2b: a patch is seen by Python callers only).
//
// THE TRACTOR'S DELIVERY STATE: the two bodies above carry none (the entry
// holds the system and its ship). The firing-edge latch `_was_firing` that
// decides them is the tractor system's kind record (subsystem_members.h
// SubsystemTractorSystem, C runtime phase 2 Task 11): K1's tractor walk
// writes it (k1_fire_control.cc tractor_sync) and so does its C twin,
// TractorBeamSystem.StopFiring's sync (weapons_native.cc tractor_sync).
//
// THREADS: every body runs in the drain on the main thread with the GIL;
// the record writes they reach (the queue's discard, the cloak) check the
// thread first (subsystems_native.h).
#pragma once

#include <Python.h>

namespace dauntless::host::subsystem_deliveries {

// Attaches the native bodies and adds the cascade's module functions
// (subsys_cascade_wanted). 0, or -1 with a Python error.
int install(PyObject* module);

// The deleted `sub._fire(event_attr)`: a cloak's marks the contact list
// dirty first. 0, or -1 (a BaseException, or the dirty mark's error).
int fire(PyObject* sub, const char* event_attr);

int cloak_begin_effects(PyObject* cloak);
int decloak_begin_effects(PyObject* cloak);
// The deleted `cloak._cloak_dev_log(verb)` (dev mode only).
int cloak_dev_log(PyObject* cloak, const char* verb);

// The deleted `bay._fire_repair_event(event_attr, sub, dest)`; `dest`
// nullptr: the bay's owning ship, else the bay.
int repair_event(PyObject* bay, const char* event_attr, PyObject* sub, PyObject* dest);

// subsystem_cascade's gate: `ship is not None` and its
// IsDestroyBrokenSystems() (True when the ship does not implement it).
// 1 / 0 / -1.
int cascade_wanted(PyObject* ship);
// subsystem_cascade's fire (the deleted `_fire`): 0, or -1 (a
// BaseException; an Exception is logged and swallowed).
int cascade_fire(PyObject* ship);

}  // namespace dauntless::host::subsystem_deliveries
