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
//   THE REGISTRY (C runtime phase 2 Task 11 fix round 1). The in-flight
//   list `projectiles._active` is a TorpedoActiveList (projectiles.
//   _ActiveList), a list whose mutators keep two tables in step, each read
//   by name at call time (a test may put a plain list in its place, which is
//   then rebuilt at every read):
//     - the incoming-torpedo scan (dauntless/torpedo_scan.h): a torpedo is
//       in it iff its `_scan_live` slot equals the registry's generation; a
//       rebuild bumps the generation; while dirty, writers skip it and only
//       incoming_ids rebuilds. Its groups (the set behind each live row's
//       group id, held strongly, with its row count) go the moment it goes
//       dirty. The record's velocity / source writers and the set doors keep
//       a live row current (scan_follow, scan_regroup).
//     - the K3 torpedo table (dauntless/combat/torpedo_table.h): a row at
//       append, dropped at remove / pop (its values parked first), every
//       other mutation marks it dirty; a dirty table keeps its rows and is
//       reordered before K3 or the feed reads it (torpedo_table_current /
//       _feed_prepare). Rows exist only while native_combat's mirror is live
//       (`_enabled is True`). A row whose referent's handle is stale is
//       refused once (TorpedoStaleReferent, a ValueError; the torpedo stays
//       row-less until torpedo_table_clear).
//   Plus the sized torpedoes (a radius > 0: the proximity walk), forget,
//   reset, get_by_id and incoming_ids. These are the deleted
//   projectiles._ActiveList / _scan_* / _groups / _sized / forget / reset /
//   get_by_id / incoming_ids and native_combat's _k3_rows / _k3_refused /
//   _k3_dirty / _torp_put / torpedo_row_* / torpedo_table_*; Python keeps
//   name bindings. torpedo_registry_probe reads the state (tests, audits).
//
// THE VISUAL RECORD (T20 slice 20-I2a): Create*Model caches the torpedo's
// static visual record (`_vis_native`) in C, the deleted native_combat.
// _torp_visual_record statement for statement (frozen in tests/helpers/
// oracle_torpedo_visual.py), and torpedo_init sets the bare torpedo's
// (the deleted DEFAULT_TORPEDO_VISUAL, one C-held tuple).
//
// SDK-forced and engine Python called out, each by name at call time:
// engine.paths.game_asset (the visual record's texture resolution),
// native_combat's `_enabled` and available(), the
// incoming-torpedo table's store check (torpedo_scan.get_scan),
// frames.containing_set / offset_between (incoming_ids),
// proximity_cache.bump, the set doors (`AddObjectToSet`,
// `RemoveObjectFromSet`), ids.implements, and every event posted through
// `App.g_kEventManager.AddEvent`. objects.release_ids is its C body,
// called directly (objects_native.h; checkpoint A sweep A8a).
//
// THREADS -- THE MAIN-THREAD RULE (as objects_native.h): every write of a
// torpedo's record -- each C setter, torpedo_init, the raw test writer,
// park / unpark, the launch's writes -- is refused off the main thread
// with RuntimeError "<Class>.<method>: ...", checked FIRST, nothing
// written (the deleted descriptors queued an off-main write; no engine
// thread writes a torpedo). So is every write of THE REGISTRY: the list's
// mutators ("_ActiveList.<method>: ..."), and torpedo_scan_mark_dirty /
// _rebuild, torpedo_incoming_ids (it rebuilds the scan), torpedo_table_
// mark_dirty / _clear / _rebuild / _current / _feed_prepare and
// torpedo_row_push_visual ("<function>: ..."; Task 11 fix round 2). Reads
// answer on any thread. The GIL is held. The callouts find their module in
// sys.modules (imported only when absent): no import machinery per call.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::torpedoes {

// Interns names and adds the module surface (torpedo_install, torpedo_init,
// torpedo_member, torpedo_set_members, torpedo_member_names, torpedo_park,
// torpedo_unpark, torpedo_register, torpedo_expire, and THE REGISTRY's:
// TorpedoActiveList, TorpedoStaleReferent, torpedo_scan_*, torpedo_table_*,
// torpedo_forget / _reset / _get_by_id / _incoming_ids / _sized_in /
// _rows_objects / _row_push_visual / _registry_probe). 0, or -1.
int install(PyObject* module);

// THE REGISTRY's table bindings a native caller calls directly (the render
// feeds, render_feeds.h; the step drivers, step_drivers.h):
// torpedo_table_feed_prepare() -> (expected rows, repeats, redirty),
// torpedo_table_mark_dirty() -> None, torpedo_table_current() -> None (the
// table made current) and torpedo_rows_objects(handles) -> [torpedo]
// (KeyError for a handle with none), each but the last THE MAIN-THREAD
// RULE first. A new reference, or nullptr with the error.
namespace reg {
PyObject* py_table_feed_prepare(PyObject*, PyObject*);
PyObject* py_table_mark_dirty(PyObject*, PyObject*);
PyObject* py_table_current(PyObject*, PyObject*);
PyObject* py_rows_objects(PyObject*, PyObject* handles);
}  // namespace reg

// `o` is a projectiles.Torpedo (the class torpedo_install named) or a
// subclass instance. False before torpedo_install. No error set.
bool is_torpedo(PyObject* o);

// The set doors' write of a torpedo's containing set (objects_native.cc
// object_set_containing_set, after the ObjectClass record's write): the
// row's `cset`, then -- when the set changed and the torpedo is in the
// incoming-torpedo scan -- its row's group (THE REGISTRY). 0, or -1.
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
// order): None, or nullptr with the error. register_torpedo's C caller,
// the launch (weapons_native.cc SPAWN), calls it directly (checkpoint A
// sweep A8a; its TEST-ONLY register observer first); fault point
// "torpedo.register" (cxx_errors.h THE FAULT SEAM) at its top.
PyObject* register_torpedo(PyObject* t, PyObject* kset);
PyObject* expire_torpedo(PyObject* t);

// projectiles.forget(t): out of flight, no event (already gone: nothing).
// 0, or -1 with the error. Its C caller (objects_native.cc
// forget_deleted_all) calls it directly (checkpoint A sweep A8a); fault
// point "torpedo.forget" at its top.
int forget_torpedo(PyObject* t);

// `combat_torp_set_visual(h, v)`'s body (the binding calls it; so does the
// registry's push, checkpoint A sweep A8c-3 H14: never by name): row `h`'s
// visual record from the 21-tuple `v` (all-or-nothing), or none for
// None. 0, or -1 with the binding's Python error: TypeError / RuntimeError
// (pybind's cast_error) for a malformed tuple, ValueError for a stale or
// unknown handle or a wrong size (std::invalid_argument), each C++
// exception translated as pybind's dispatcher translates it.
int set_visual(std::int64_t h, PyObject* v);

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
PyObject* set_velocity(PyObject* self, PyObject* v);
PyObject* get_velocity_tg(PyObject* self, PyObject*);
PyObject* set_radius(PyObject* self, PyObject* r);
PyObject* get_source_ship(PyObject* self, PyObject*);

}  // namespace dauntless::host::torpedoes
