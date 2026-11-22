// native/src/host/death_native.h
//
// THE DEATH AND DAMAGE BODIES ARE C (C runtime phase 2 Task 12 slice 3;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.3 track 4, §10). The deleted Python is the specification,
// statement for statement, in its order:
//
//   THE CONDITION WRITE (the deleted objects.write_condition): a
//     ShipSubsystem through its native chain (subsystems_native.h
//     set_condition_chain), which reports its own crossing; anything else
//     (a test double) `before = sub.GetCondition()`, `sub.SetCondition(v)`,
//     then NOTE_WRITE.
//   NOTE_WRITE (the deleted death_check.note_write): nothing for a None ship
//     or subsystem or a condition still > 0 after the write; else ZERO_CROSS
//     (ship, sub, crossed, killer) appended to the effect queue when the
//     write crossed > 0 -> 0 or left a critical subsystem at 0.
//   NOTE_BREACH (the deleted death_check.note_breach): the destroyed-plant
//     trigger (the BREACH delivery) appends a crossing ZERO_CROSS for the
//     plant, so there is ONE death path (ruling R9).
//   THE CHECK (the deleted death_check._check; ZERO_CROSS's delivery, at
//     the tick boundary, rulings M3, M5, R4, R5, I1): an invincible ship
//     NOW (`implements(ship, "IsInvincible") and ship.IsInvincible()`)
//     does nothing; a subsystem no longer at 0 does nothing; else the
//     crossing is routed -- a crossing of a TARGETABLE power plant arms the
//     warp-core breach (damage_queues.h breach_arm), of the hull schedules
//     the subsystem cascade (countdown_walks.h cascade_schedule) -- and,
//     unless the ship is dying or dead, a critical subsystem, or the ship's
//     targetable power plant destroyed, begins the death through the one
//     death entry: `rocks.death.begin(ship, killer=)` for a rock
//     (`rocks.rock.is_rock`), else `ship_death.begin(ship, killer=)`.
//   DamageableObject.DamageSystem(subsystem, amount, source=None) and
//     DestroySystem(subsystem): the methods (methods/object.def).
//     DamageSystem: None and `float(amount) <= 0` return; the native entry
//     (native_combat.damage_system, by name: the bridge's glue until Task
//     20) takes a ShipSubsystem; a refusal writes `max(0.0, cur - amt)`
//     through THE CONDITION WRITE with `source` the killer. DestroySystem:
//     None returns; THE CONDITION WRITE of 0.0, then `sub.SetDestroyed(
//     True)` when it has one.
//
//   THE BLAST QUEUE (the deleted internal_blast.queue): a subsystem's
//     transition to DESTROYED (the SUBSYS_EVENT body) queues its internal
//     blast: nothing without a ship (`sub._climb_to_ship()` when it has
//     one), for the ship's hull, or a ship that is dying; the radius
//     `float(sub.GetRadius()) * RADIUS_SCALE` (an Exception there: nothing),
//     nothing at <= 0; else damage_queues.h ib_push.
//   THE DETACHED PARTS (part_severance.detached_parts / is_detached; carry
//     T16): the ship's `_parts_detached` set (a Python-object slot), made on
//     first use with the bridge's two pushes (native_combat.push_posed_parts
//     / push_art_detached); a ship refusing the write answers a fresh set.
//     articulation_native.cc asks is_detached directly (no lookup by name).
//
// THE RULE (method_table.h): an App method these bodies ask is the C
// function the method table installed (a patch or an instance attribute is
// never called: programme spec §3.2); a test double is asked by attribute.
// Python called out, by name at each call: native_combat.damage_system,
// engine.core.ids.implements (through the type lookup it caches),
// rocks.rock.is_rock, rocks.death.begin, ship_death.begin.
//
// THE RECORDER'S SEAM (TEST ONLY): `_test_death_spy(fn)` (None clears):
// while set, the hull cascade's fire calls `fn("DestroySystem", ship, sub)`
// in place of the ship's DestroySystem -- the death-schedule recorder
// (tests/helpers/death_schedule_diff.py) records the cascade's walk there,
// as its per-ship wrap of the deleted Python method did. One global null
// check on the production path.
//
// Main thread, the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::death {

// Adds the module functions (death_is_targetable, _test_death_spy). 0, or
// -1 with a Python error.
int install(PyObject* module);

// ZERO_CROSS's delivery (THE CHECK). 0, or -1 with a Python error.
int check(PyObject* ship, PyObject* sub, bool crossed, PyObject* killer);
// THE BREACH trigger (NOTE_BREACH). 0, or -1.
int note_breach(PyObject* ship, PyObject* plant);
// The hull cascade's destroy of one subsystem: the seam when set, else the
// ship's DestroySystem as native code calls it. 0, or -1.
int cascade_destroy(PyObject* ship, PyObject* sub);

// THE BLAST QUEUE. 0, or -1 (a BaseException, a non-Exception error).
int queue_blast(PyObject* sub);
// THE DETACHED PARTS: the set (NEW), or nullptr; is_detached 1 / 0 / -1.
PyObject* detached_parts(PyObject* ship);
int is_detached(PyObject* ship, PyObject* part_name);

// objects._is_targetable: `sub is None or not hasattr(sub, "IsTargetable")`
// -> 1, else bool(sub.IsTargetable()). 1 / 0 / -1.
int is_targetable(PyObject* sub);

// The methods (methods/object.def).
PyObject* damage_system(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);
PyObject* destroy_system(PyObject* self, PyObject* sub);

}  // namespace dauntless::host::death
