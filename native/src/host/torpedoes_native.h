// native/src/host/torpedoes_native.h
//
// THE TORPEDO IS A NATIVE KIND (C runtime phase 2 Task 11c slice 1; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.1, §10; the K3 table, dauntless/combat/torpedo_table.h).
//
// engine/appc/projectiles.py's Torpedo is a shadow over native state:
//
//   THE TORPEDO RECORD. Its members -- `_age`, `_ttl`, `_guidance_lifetime`,
//   `_guidance_initial`, `_max_angular_accel`, `_damage`,
//   `_damage_radius_factor`, `_velocity`, `_target_offset`,
//   `_last_seen_target_pos`, `_last_target_vel`, `_target_ship`,
//   `_source_ship`, `_mount_key` -- are its K3 table row's (the row
//   `_k3_row` in its instance dict names) while it has one: what the kernel
//   reads and writes, so a write is what K3 sees at once. The deleted
//   native_combat.OwnedTorp* descriptors held them; no descriptor or
//   attribute does now. The family's C methods (methods/projectile.def)
//   read and write the record.
//
//   THE PARKED TORPEDO RECORD (as Task 8's for an ObjectClass and Task 13's
//   for a ship). A torpedo has a table row only while it is in flight
//   (projectiles._active) and the mirror is live. Its record then lives in
//   the same struct (a TorpedoRow) parked on its native base
//   (native_base::Object::torp_parked): torpedo_init makes it with the
//   deleted __init__'s defaults, `park` moves a row's values out of it
//   before the row is dropped (the deleted hand-back), `unpark` moves them
//   into a new row (the deleted _torp_put push), so there is exactly one
//   copy at any time and the torpedo keeps answering.
//
//   REFERENCES. A reference member holds a mirror handle in the row (-1
//   None, -2 one the mirror cannot name) and its referent in the instance
//   dict's `<name>_keep` (`_target_ship_keep`, `_source_ship_keep`,
//   `_mount_key_keep`: liveness, and the answer -- the SDK needs the target
//   object back even when it has no row, Torpedo.GetTargetID). A parked
//   record holds -2 for every named referent; unpark re-derives each handle
//   from its keep (a referent whose own handle is stale refuses the row:
//   ValueError, nothing written, the torpedo stays row-less, as the
//   deleted _StaleReferent did). The containing set is the ObjectClass
//   record's (objects_native.h, `_containing_set_keep`); the row's copy
//   (`cset`, which K3 reads) follows every set-door write
//   (containing_set_written) and is re-derived at unpark.
//
//   PYTHON-OBJECT SLOTS. The visual fields (`_core_texture`, the colours,
//   the sizes, `_is_disruptor`, the bolt's), `_id`, `_scan_live` and the
//   cached `_vis_native` stay Python objects in the instance (the colours
//   are the SDK's own TGColorA values); the C methods write them there.
//
// SDK-forced and engine Python called out, each by name at call time:
// native_combat.torpedo_visual_changed (the visual record's texture
// resolution), projectiles' registry bookkeeping (`_active.append` /
// `remove` with their scan and K3-table hooks, `_scan_regroup`,
// `_scan_follow`, `_radius_set`), the set doors (`AddObjectToSet`,
// `RemoveObjectFromSet`), ids.implements, objects.release_ids, and every
// event posted through `App.g_kEventManager.AddEvent`.
//
// THREADS -- THE MAIN-THREAD RULE (as objects_native.h): every write of a
// torpedo's record -- each C setter, torpedo_init, the raw test writer,
// park / unpark, the launch's writes -- is refused off the main thread
// with RuntimeError "<Class>.<method>: ...", checked FIRST, nothing
// written (the deleted descriptors queued an off-main write; no engine
// thread writes a torpedo). Reads answer on any thread. The GIL is held.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::torpedoes {

// Interns names and adds the module surface (torpedo_install, torpedo_init,
// torpedo_member, torpedo_set_members, torpedo_member_names, torpedo_park,
// torpedo_unpark, torpedo_register, torpedo_expire). 0, or -1.
int install(PyObject* module);

// `o` is a projectiles.Torpedo (the class torpedo_install named) or a
// subclass instance. False before torpedo_install. No error set.
bool is_torpedo(PyObject* o);

// The set doors' write of a torpedo's containing set (objects_native.cc
// object_set_containing_set, after the ObjectClass record's write): the
// row's `cset`, then -- when the set changed and the torpedo is in the
// incoming-torpedo scan -- projectiles._scan_regroup(t, old). 0, or -1.
int containing_set_written(PyObject* t, PyObject* old_set, PyObject* new_set);

// The launch's writes (weapons_native.cc SPAWN), each THE MAIN-THREAD RULE
// first: the record, never an attribute. 0, or -1 with the error.
int write_source(PyObject* t, PyObject* src);
int write_velocity(PyObject* t, double x, double y, double z);
int write_target(PyObject* t, PyObject* target);
// `_set_launch_offset(offset)`: a TGPoint3 (a set point) or None.
int write_launch_offset(PyObject* t, PyObject* offset);
int write_damage_radius_factor(PyObject* t, double v);
int write_damage(PyObject* t, double v);
int read_damage(PyObject* t, double* out);

// The target the record names (its keep), NEW (None for none), or nullptr.
PyObject* target_of(PyObject* t);
// The record's velocity into xyz. 0, or -1 with the error.
int velocity_of(PyObject* t, double xyz[3]);

// projectiles.register / projectiles.expire (the deleted bodies, in their
// order): None, or nullptr with the error.
PyObject* register_torpedo(PyObject* t, PyObject* kset);
PyObject* expire_torpedo(PyObject* t);

// ── The method table's C functions (methods/projectile.def) ───────────────
using Fast = PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t, PyObject*);

PyObject* create_torpedo_model(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames);
PyObject* create_disruptor_model(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames);
PyObject* set_damage(PyObject* self, PyObject* v);
PyObject* get_damage(PyObject* self, PyObject*);
PyObject* set_target_offset(PyObject* self, PyObject* v);
PyObject* get_target_offset(PyObject* self, PyObject*);
PyObject* set_launch_offset(PyObject* self, PyObject* v);
PyObject* set_damage_radius_factor(PyObject* self, PyObject* v);
PyObject* get_damage_radius_factor(PyObject* self, PyObject*);
PyObject* set_guidance_lifetime(PyObject* self, PyObject* v);
PyObject* set_lifetime(PyObject* self, PyObject* v);
PyObject* set_max_angular_accel(PyObject* self, PyObject* v);
PyObject* set_net_type(PyObject* self, PyObject* v);
PyObject* get_velocity_tg(PyObject* self, PyObject*);
PyObject* set_radius(PyObject* self, PyObject* r);

}  // namespace dauntless::host::torpedoes
