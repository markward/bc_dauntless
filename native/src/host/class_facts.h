// native/src/host/class_facts.h
//
// THE CLASS FACTS, natively (C runtime phase 2, T20 slice 20-G5a commit C1;
// t20-deep-E-to-Z.md "20-G5", decision G5-1). What native_combat.py's
// `_flags` computed for a row at every registration and pushed through
// `combat_set_i` (the deleted `_push_extras` loop), moved out statement for
// statement (CC-5): the facts a row's kernels read by what the class IS
// (Stage 3e spec §3; the Appc contract: no override and no patch is
// obeyed). The deleted Python is frozen in tests/helpers/oracle_class_facts.py.
//
//   * An Object row, in the deleted dict's order:
//       is_meta_nebula   isinstance(obj, MetaNebula)
//       is_damageable    isinstance(obj, DamageableObject)
//       has_posed_parts  the posed flag (part_slots.h) for a ShipClass, else 0
//       is_ship_class    isinstance(obj, ShipClass)
//       arriving         the arriving flag (travel_native.h arriving_flag)
//     (The dict's nebula_stock, warp_lookup_stock, def_ship_stock and
//     warp_hold_stock, and a Subsystem row's is_warping_stock, are no row
//     fields since T20 slice 20-G5b -- each was 1, or the same isinstance as
//     a fact above -- so neither is computed nor written; the frozen oracle
//     still answers them.)
//     each class read BY NAME at the call (`from engine.appc.nebula import
//     MetaNebula`, `.objects import DamageableObject`, `.ships import
//     ShipClass`: each module's attribute, read now), the isinstance asked
//     of Python (PyObject_IsInstance) as the Python asked it.
//   * A Subsystem row, in order: weapon_kind, dmg_class, power_kind,
//     is_repair_bay, warp_in_kind -- each a property of
//     the row object's TYPE (PyObject_IsSubclass, in the deleted tables'
//     order), below.
//   * Any other row (Property, Set, Ammo, AiNode, Condition): no fact.
// Every fact is computed before the first is written (the deleted `_flags`
// built its dict, then the loop wrote it), then the facts are written in
// that order. Then, for an Object row whose written is_ship_class is 1 and
// whose object still has a handle, the ship's pose table is pushed with the
// written has_posed_parts (part_slots.h push_pose_table: the deleted
// `_push_extras`' next statement, which read the facts' dict; C reads the
// facts back from the ROW, so a fact written late is seen late).
//
// THE PER-TYPE ANSWERS (the deleted per-class functions, same isinstance
// order, same MRO reads):
//   weapon_kind    the first of (PhaserSystem 1, PulseWeaponSystem 2,
//                  TractorBeamSystem 3, TorpedoSystem 4, PhaserBank 5,
//                  PulseWeapon 6, TractorBeam 7, TorpedoTube 8) the class
//                  derives from, else 0 (a bank is not a system);
//   dmg_class      1 (DMG_AGGREGATE) for a WeaponSystem, else 0 (DMG_LEAF);
//   power_kind     the first of (PowerSubsystem 3, CloakingSubsystem 2,
//                  TractorBeamSystem 1, PoweredSubsystem 0), else -1;
//   is_repair_bay  a RepairSubsystem;
//   warp_in_kind   a WarpEngineSubsystem (read at every call: the deleted
//                  function had no cache).
// The stock tables (weapon kinds, power kinds, the aggregate class) are read
// ONCE per process and held (the deleted `_WEAPON_KINDS`, `_POWER_KINDS` and
// `_dmg_stock`, which no reset cleared): `from engine.appc import
// weapon_subsystems` / `subsystems` as the package's attribute, `from
// engine.appc.weapon_subsystems import WeaponSystem`. RepairSubsystem is
// read by name at each decision, WarpEngineSubsystem at each call.
// THE MEMO: weapon_kind, dmg_class, power_kind and is_repair_bay are each
// decided once per type VERSION (instance_dict.h type_tag: a class changed
// since, or re-based, is decided afresh), in direct-mapped slots holding no
// reference (a class a test defines is freed once the test drops it).
// forget() empties it (native_combat.reset(): the deleted caches' clears).
// A type with no valid tag is decided at every ask. Only the main thread
// writes the memo (and the TEST-ONLY decisions counter); another thread's
// ask decides and writes nothing.
//
// THE MAIN-THREAD RULE: write() and forget() refuse off the main thread
// FIRST: RuntimeError "<door>: off the main thread (the main thread only);
// nothing was written". The per-type reader writes no state off it.
//
// CPA-66: no table pointer or row reference is held across Python; a row's
// facts are read back into locals right before the pose table's push.
//
// Bindings (install):
//   class_facts_write(obj, h)   write(obj, h): native_combat._push_extras'
//                               first statement (every registration, every
//                               pending row's push, reclassify, the
//                               subsystem stage's resync)
//   weapon_kind_of_class(cls)   weapon_kind(cls) (native_render_feed, the
//                               SDK fire routes)
//   class_facts_forget()        forget() (native_combat.reset())
//   test_class_facts_of_class(cls) -> {weapon_kind, dmg_class, power_kind,
//                               is_repair_bay, warp_in_kind}   TEST ONLY
//   test_class_facts_counts() -> {"decided": n, "written": n}  TEST ONLY:
//                               per-type decisions made on the main thread
//                               and rows written, for the process (never
//                               cleared)
//
// Every function: the GIL held.
#pragma once

#include <Python.h>

#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::class_facts {

// The row `h` of `obj`'s class facts written (above), then an Object
// ship's pose table pushed. 0, or -1 with the error.
int write(PyObject* obj, std::int64_t h);

// weapon_kind(cls) (above); `cls` any object issubclass takes. 0..8, or -1
// with the error.
int weapon_kind(PyObject* cls);

// weapon_kind(type(obj)). 0..8, or -1 with the error.
int weapon_kind_of(PyObject* obj);

// THE MEMO emptied (main thread first). 0, or -1 with the error.
int forget();

void install(pybind11::module_& m);

}  // namespace dauntless::host::class_facts
