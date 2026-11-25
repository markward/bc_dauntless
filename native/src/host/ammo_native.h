// native/src/host/ammo_native.h
//
// THE TORPEDO AMMO TYPE IS NATIVE (C runtime phase 2 Task 11c slice 3; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.1, §10).
//
// engine/appc/weapon_subsystems.py's TorpedoAmmoType is a shadow over
// native state:
//
//   THE AMMO RECORD. Its counts -- `_unlimited`, `_available`,
//   `_max_torpedoes` -- and its launch cache (`ammo_launch_state`,
//   `ammo_launch_speed`, native_combat.push_ammo_launch's) are its Ammo
//   mirror row's (dauntless/combat/mirror.h AmmoRow) while it has one: what
//   K1 reads and writes (a launch's AddAvailable(-1), the fire gate's
//   finite check). The deleted native_combat.OwnedScalar descriptors held
//   the counts; no descriptor or attribute does now. Its App methods are C
//   (methods/weapon.def, TorpedoAmmoType).
//
//   THE PARKED AMMO RECORD (as Task 8's for an ObjectClass). An ammo type
//   has an Ammo row only while the mirror is live (registration,
//   row_register.h: built before configure() it waits; a test's forget_rows
//   leaves it row-less). Its record then lives in the same struct parked on its
//   native base (native_base::Object::ammo_parked): ammo_init makes it,
//   `park` moves a row's values out of it (drop_handle, before the row is
//   freed), `unpark` moves them into a new row (bind), so there is exactly
//   one copy at any time and the type keeps answering.
//
//   PYTHON-OBJECT SLOTS. `_name`, `_launch_speed`, `_power_cost` and
//   `_script` stay Python objects in the instance dict (the SDK's own
//   values); the C methods read and write them there.
//
// Engine Python called out, by name at call time: native_combat.
// push_ammo_launch (the launch cache's resolve of the projectile module),
// the module found in sys.modules (imported only when absent).
//
// THREADS -- THE MAIN-THREAD RULE (as objects_native.h): every write of the
// record -- each C setter, ammo_init, the raw test writer -- is refused off
// the main thread with RuntimeError "<Class>.<method>: ...", checked FIRST
// (before an argument's conversion, AddAvailable's read and its unlimited
// no-op too; Task 11 fix round 2), nothing written (the deleted descriptors queued an off-main write; no
// engine thread writes an ammo type). Reads answer on any thread.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::ammo {

// The module surface (ammo_init, ammo_member, ammo_set_members,
// ammo_member_names). 0, or -1.
int install(PyObject* module);

// THE PARKED AMMO RECORD's moves (native_base.cc drop_handle / release,
// combat_write_apply.cc bind). No-ops for a handle of another kind or an
// object with no native base. Neither runs Python.
void park(PyObject* o, std::int64_t h) noexcept;
void unpark(PyObject* o, std::int64_t h) noexcept;

// `getattr(ammo, "_unlimited", dflt)` as native readers ask it (the
// launch, the fire gates, startfire): a TorpedoAmmoType's record, any other
// object's attribute (a test double). *out 1 / 0; 0, or -1 with the error.
int unlimited(PyObject* ammo, bool dflt, int* out);

// ── The method table's C functions (methods/weapon.def) ───────────────────
PyObject* get_ammo_name(PyObject* self, PyObject*);
PyObject* get_max_torpedoes(PyObject* self, PyObject*);
PyObject* set_max_torpedoes(PyObject* self, PyObject* n);
PyObject* get_torpedo_script(PyObject* self, PyObject*);
PyObject* set_torpedo_script(PyObject* self, PyObject* script);
PyObject* get_available(PyObject* self, PyObject*);
PyObject* is_unlimited(PyObject* self, PyObject*);
PyObject* set_available(PyObject* self, PyObject* n);
PyObject* add_available(PyObject* self, PyObject* delta);
PyObject* get_launch_speed(PyObject* self, PyObject*);
PyObject* get_power_cost(PyObject* self, PyObject*);

}  // namespace dauntless::host::ammo
