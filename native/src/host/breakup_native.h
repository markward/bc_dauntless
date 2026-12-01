// native/src/host/breakup_native.h
//
// THE BREAKUP AND THE SEVERANCE ARE C (C runtime phase 2 Task 12 slice 3d;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.3 track 4, §10). The deleted Python is the specification,
// statement for statement, in its order:
//
//   THE BREAKUP (the deleted engine/appc/hull_breakup.py): after_wear(ship,
//     iid, ship_instances=None, now=None) -- [] for a None iid, a ship
//     damage_geometry.breakables_allowed_for refuses, a rock, or a rigged
//     ship (its parts leave through THE SEVERANCE); inside the ship's 0.5 s
//     window (BREAKUP_CHECK_INTERVAL, keyed by id(ship)) the wear is marked
//     pending; else the check. drain(now=None): every awaiting ship's
//     check re-asked (a snapshot of the awaiting values), then every pending
//     ship whose window has elapsed (a snapshot of its items). The check
//     (_split): host_io.hull_split_parts(iid) -- an Exception swallowed
//     ("hull_split_parts"), None = running on a worker (the ship awaits);
//     the per-ship guard (a weak reference to the ship, its iid, the parts
//     already done) destroys an orphaned chunk instance of a part reported
//     twice; the subsystems inside each fresh piece are destroyed through
//     SetCondition(0.0) (unless IsDestroyed), the emitters on it silenced
//     (identity on `_emit_from`, position on `_emit_pos` through the voxel
//     label or the bounds), then a chunk (debris_chunk.spawn) or, with no
//     instance, the breach burst. part_at_rest_point / severed_mask /
//     on_severed_part (its labels cached per iid and mask), forget_instance,
//     reset. The frame profiler's hb.* scopes are gone (a C body opens no
//     Python scope).
//   THE SEVERANCE (the deleted part_severance.record_hit and the rest):
//     record_hit(ship, iid, body_point_model, absorbed_hull) attributes the
//     hull damage to the part the MODEL-units point (x MODEL_TO_SHIP) lands
//     on (articulation part_for_live_point), accumulates it in the ship's
//     `_part_damage` dict (a Python-object slot) and severs the part at its
//     threshold x max hull; under --developer it reports each quarter once.
//     sever: detached FIRST (death_native.h THE DETACHED PARTS), the
//     bridge's two pushes and hull_bounds.push_native_pieces, the part's
//     subsystems destroyed (physical_parents' rule), its emitters silenced,
//     part_detach_render.detach (swallowed). _mounted_subsystems,
//     authored_mount_subsystem / is_authored_mount, damage_on, reset_ship.
//
// THE RULE (method_table.h): an App method these bodies ask (GetHull,
// GetMaxCondition, GetPosition, GetX/Y/Z, IsDestroyed, SetCondition,
// GetScale, GetMass) is the C function the method table installed; a test
// double is asked by attribute. The ship's `_iter_subsystems` attribute (a
// test double's) is still honoured, else the C subsystem walk.
// Python called out, by name at each call (not this file's logic):
// damage_geometry.breakables_allowed_for (the rock flag is rocks_native.h's),
// damage_decals.current_game_time, host_io.hull_split_parts /
// structure_part_at / instance_severed_parts / breach_burst (the renderer
// facade), renderer.destroy_instance, debris_chunk.spawn,
// physical_parents.property_of and hull_bounds.push_native_pieces (the
// bridge's glue, Task 20; its posed-parts and detached pushes are
// part_slots.h's C), part_detach_render.detach, engine.core.ids.implements,
// print.
// The swallow log and the --developer flag are C (dev_log.h log_swallowed /
// developer_mode; Ruling OVR-1 slice 4f: no lookup); so is the particle
// registry the silencers walk (particle_records.h active_list; fix round 2
// F4e).
//
// THE C CALLERS: the damage queues' part check (damage_queues.cc: the
// warp-core wound's last record, a visible-damage hole, an internal blast)
// and HIT_PRESENT's hull wear and severance (hit_present.cc) call
// after_wear / record_hit below directly (checkpoint A sweep A2), each
// asking its part-check observer first (THE PART-CHECK OBSERVERS, below).
//
// The state (the window, the pending and awaiting ships, the per-ship
// guard, the labels, the announced quarters) is C-held; `breakup_state()`
// is its TEST-ONLY readback (copies).
//
// Main thread, the GIL held. Off the main thread (the main thread)
// every writer refuses FIRST (AB-2; checkpoint A sweep A10): the
// breakup_* / severance_* bindings that write (after_wear, drain, reset,
// forget_instance, on_severed_part, record_hit, sever, reset_ship,
// destroy_subsystems_on_part) and the C bodies after_wear / record_hit,
// before any argument is converted, any table touched or the fault point
// reached: RuntimeError naming the entry. The readbacks and the observer
// seams are not checked.
#pragma once

#include <Python.h>

namespace dauntless::host::breakup {

// Adds the module functions (breakup_*, severance_*). 0, or -1.
int install(PyObject* module);

// hull_breakup.after_wear(ship, iid): the list (NEW), or nullptr.
PyObject* after_wear(PyObject* ship, PyObject* iid, PyObject* ship_instances, PyObject* now);
// part_severance.record_hit: the severed part name or None (NEW), or nullptr.
PyObject* record_hit(PyObject* ship, PyObject* iid, PyObject* point, PyObject* absorbed);

// THE PART-CHECK OBSERVERS (TEST-ONLY; never set in production; checkpoint
// A sweep A2): the C callers of the two bodies (damage_queues.cc's part
// check, HIT_PRESENT's hull wear and severance) ask these first. With an
// observer set (`breakup_set_after_wear_observer(fn=None)` /
// `severance_set_record_hit_observer(fn=None)`; None, or no argument: off)
// the call is observer(args, body) INSTEAD: args = the tuple of the `n`
// positional arguments the caller passes ((ship, iid) or (ship, iid,
// ship_instances); record_hit's four), body = the binding
// (breakup_after_wear / severance_record_hit, held from install). The
// observer's result is discarded. 1: the observer ran, 0: none set, -1:
// its error (set). The tuple is built only when an observer is set.
//
// The split's chunk-spawn observer (T20 slice 20-R0;
// `breakup_set_chunk_spawn_observer(fn=None)`; tests/helpers/chunk_spawn.py)
// is asked by spawn_components itself at each chunk it spawns: fn(args,
// body) INSTEAD, args = (iid, ship, cells, centroid, radius_gu, parent_mass,
// total), body = the binding chunk_spawn_from_parent (held from install;
// without an observer the C body debris_chunks::spawn_from_parent is
// called directly: a patch of debris_chunk.spawn is never called),
// the observer's result the chunk the split returns; its error is the
// spawn's (swallowed as "debris_chunk.spawn", the orphan instance
// destroyed).
int observe_after_wear(PyObject* const* args, Py_ssize_t n);

// part_severance._mounted_subsystems(ship, keep_raising): the list of (sub,
// (x, y, z)) / (sub, None) (NEW), or nullptr; for the mount order
// (part_slots.h; T20 slice 20-I3a).
PyObject* mounted_subsystems_of(PyObject* ship, bool keep_raising);
int observe_record_hit(PyObject* const* args, Py_ssize_t n);

}  // namespace dauntless::host::breakup
