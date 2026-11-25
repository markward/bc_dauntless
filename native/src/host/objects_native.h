// native/src/host/objects_native.h
//
// THE OBJECTCLASS FAMILY IS NATIVE (C runtime phase 2 Task 8, Track 1;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.1, §5.2, §10; recon r1-object-ship.md §1).
//
// engine/appc/objects.py's ObjectClass, PhysicsObjectClass, DamageableObject,
// ObjectGroup and ObjectGroupWithInfo are shadows over native state:
//
//   THE NATIVE OBJECT RECORD. An ObjectClass's family members are its
//   combat-mirror Object row (dauntless/combat/mirror.h ObjectRow): the
//   values a kernel reads are the row's own fields (_radius, _scale,
//   _hidden, _containing_set, _velocity, _mass, _angular_velocity,
//   _angular_space, _static, _dead, _dying, _life_time, the splash,
//   obj_deleted), the rest its `members` (dauntless/combat/object_members.h).
//   The family's C methods (methods/object.def) read and write them; no
//   Python descriptor or instance attribute holds them, so a write is what
//   the kernels see at once (no push), and a native reader reads the record,
//   never a patched or overridden Python method (programme spec §3.2).
//
//   THE PARKED RECORD (our design). An object has an Object row only while
//   the mirror is live (registration, row_register.h: built before
//   configure() it waits; a test's forget_rows / a taken-back row leaves it row-less). Its
//   family members then live in the same struct parked on its native base
//   (native_base::Object::parked): drop_handle moves them out of the row
//   (park), bind moves them into the new row (unpark), so there is exactly
//   one copy at any time and the object keeps answering. A row-less object
//   is never read by a kernel (it has no handle), as before.
//
//   PYTHON-OBJECT SLOTS (spec §10 "Native base type"): what is held as a
//   Python object stays in the instance dict and is read and written there
//   by the C methods: `_name`, `_display_name`, `_script` (the value given:
//   a _TGString stays one), `_containing_set_keep` (the set the object is
//   in: its row holds the set's handle, -2 for a set with no row, as the
//   deleted OwnedRef did), `_property_set`; an ObjectGroup's `_names`,
//   `_event_flags`, `_default_flags` and a WithInfo group's `_info` (the
//   SDK's own values).
//
//   THE GROUP REGISTRY (spec §10 "Group membership delivery order"): every
//   live ObjectGroup in CREATION order, each LISTED or not (a mission
//   swap's object_groups_unlist unlists them all; SetEventFlag lists the
//   group again, the deleted `_live.add`), and the name index (name ->
//   the groups that may hold it, the deleted `_by_name`). Membership is
//   delivered in creation order (the deleted WeakSet's was address order):
//   tests/fixtures/p2_group_membership_multi_vectors.json.gz.
//
// SDK-forced and engine Python called out, each by name at call time as the
// deleted body made it: registry_texture, presentation_rng's
// scope, render_instances / renderer / frames (GetRandomPointOnModel),
// placement's waypoint registry, contact_refresh, ship_lifecycle,
// collision_state, glow_maps, ids.implements. SetLifeTime's
// object_lifetime.register and RemoveVisibleDamage's visible_damage.clear_for
// are their C functions, called directly (countdown_walks.h
// lifetime_register, damage_queues.h vd_clear_for; OVR-1 fix round 1 F4).
// The other host functions these bodies once fetched off `_dauntless_host`
// by name are called directly (checkpoint A sweep A8c-3): the tick queue's
// post_group (tick_queues.h), IsTypeOf (is_type_of.h), the draws
// (game_rng.h, presentation_rng.h) and the DeleteMe roster (set_index.h).
// Every event post (SetName, SetHailable, SetScannable, the membership and
// group-changed posts) is the C AddEvent, event_bus.h `post` (Ruling OVR-1
// slice 2b: a patch is seen by Python callers only).
//
// THREADS -- THE MAIN-THREAD RULE (Task 8 fix round 1, as Task 7's
// templates; Stage 11+12 A2-1 / AB-2): every write of an object's record --
// each C setter, object_init's making of it, the raw test writers, the
// lifetime walk, the deleted mark -- is refused off the main thread with
// RuntimeError "<Class>.<method>: ...", the thread checked FIRST, nothing
// written, every time (the deleted owned descriptors queued an off-main
// write; no engine thread writes these). The set doors check at entry
// (object_main_only), before their rename and broadcasts. On the main
// thread a kernel-read value's write also refuses while a released compute
// runs (THE COMPUTE TRIPWIRE, mirror.h). Reads answer on any thread. The
// GIL is held throughout.
#pragma once

#include <Python.h>

#include <array>
#include <cstdint>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::objects {

// Interns names and adds the module surface (object_install, object_init,
// object_set_containing_set, ...; objects_native.cc lists them). 0, or -1
// with a Python error.
int install(PyObject* module);

// THE PARKED RECORD's moves (native_base.cc, combat_write_apply.cc rowobj).
// `o`'s Object row `h` is being forgotten: its family members move to the
// parked record. Row `h` was just bound to `o`: a parked record moves in
// (the set's handle re-derived from `_containing_set_keep`). No-ops for a
// handle of another kind or an object that is no ObjectClass. Neither runs
// Python code (the dict read is an exact dict's).
void park(PyObject* o, std::int64_t h) noexcept;
void unpark(PyObject* o, std::int64_t h) noexcept;

// `o`'s record for a native reader (its row, else its parked record), or
// nullptr: `o` is no ObjectClass, or has neither (a stale handle). No error
// set, no Python run.
const dauntless::combat::ObjectRow* record_of(PyObject* o);

// `o`'s record when `o` is a DamageableObject (its _life_time and _dead are
// a DamageableObject's), for a native writer: nullptr (no error) for any
// other object, nullptr with ValueError for a stale handle; *row: the record
// is a row (the writer bumps the epoch: wrote()). Main thread, outside a
// released compute (the walks).
dauntless::combat::ObjectRow* damageable_record(PyObject* o, bool* row);
void wrote();

// The ship family's member access (C runtime phase 2 Task 13,
// ships_native.cc): `self`'s record -- its row, else its parked record, made
// with every family default when it has none -- for a writer of a member no
// kernel reads (THE MAIN-THREAD RULE first, then the record; no tripwire,
// no epoch bump), or for a reader (no thread check). nullptr with the error
// (off the main thread; a stale handle).
dauntless::combat::ObjectRow* member_record(PyObject* self, const char* method);
dauntless::combat::ObjectRow* member_record_read(PyObject* self);

// objects.broadcast_object_deleted(obj): marked gone, ET_DELETE_OBJECT_PUBLIC
// posted (a handler's Exception logged, as the binding), then forgotten.
// 0, or -1 with a Python error. Main thread, the GIL held.
int broadcast_deleted(PyObject* obj);

// objects.release_ids(obj): its own ids, then (never for a torpedo) what
// was attached to it. 0, or -1 with a Python error. Main thread, the GIL
// held. Its C callers (torpedoes_native.cc: a torpedo's expiry, the
// registry's reset) call it directly (checkpoint A sweep A8a). Fault
// points (cxx_errors.h THE FAULT SEAM, TEST-ONLY) "objects.release_ids"
// and "objects.broadcast_deleted" at the top of the two bodies.
int release_ids(PyObject* obj);

// `object_group_post_changed(group)` and `object_init(obj, kind)` for C
// callers (checkpoint A sweep A8c-3, Ruling OVR-1 option A: the bodies
// called directly, a patch of the binding seen by Python callers only):
// the tick queue's group drain (tick_queues.cc, H15) and a rock's BECOME
// (rocks_native.cc, H8). Each is its binding's body, argument checks and
// THE MAIN-THREAD RULE (object_init's record write) included: None, or
// nullptr with a Python error. A C++ exception may leave them: call
// through cxx_errors::call_direct.
PyObject* group_post_changed(PyObject* group);
PyObject* object_init(PyObject* self, PyObject* kind);

// `pSet.GetObject(name)` AS NATIVE CODE CALLS IT (checkpoint A sweep A8c-4,
// method_table.h THE RULE): SetClass's C GetObject (method_table::
// call_native), a patch or a subclass override seen by Python callers only;
// only the null set (engine/appc/sets.py _NullSet, BC's NULL pSet: the
// engine's search of every set) is asked by attribute. NEW, or nullptr.
PyObject* set_object_named(PyObject* pset, PyObject* name);

// `ObjectGroupWithInfo_Cast(o)`'s body (the target rating's priority read,
// host_bindings.cc; checkpoint A sweep A8c-4, M20): `o` if it is an
// ObjectGroupWithInfo, else None. NEW, or nullptr.
PyObject* with_info_cast(PyObject* o);

// THE MAIN-THREAD RULE for a native writer of `self`'s record (the C
// setters' own check, objects_native.cc): 0 on the main thread, else -1
// with RuntimeError "<Class>.<method>: ..." -- call it before writing.
int main_only(PyObject* self, const char* method);

// The transform store's and the velocity's writes, for a native writer
// outside the family (ship_motion_native.cc: the helm): SetTranslateXYZ's,
// SetMatrixRotation's (row-major) and _publish_velocity's, each with its
// own rules (the store's off-main queue, THE MAIN-THREAD RULE for the
// velocity; `what` names the method). None, or nullptr with the error.
PyObject* write_position(PyObject* self, double x, double y, double z);
PyObject* write_rotation(PyObject* self, const std::array<double, 9>& r9);
PyObject* write_velocity(PyObject* self, double x, double y, double z, const char* what);

// An ObjectClass's record for a native writer outside the family
// (articulation_native.cc: the leaf and the pose state): THE MAIN-THREAD
// RULE first, then its row (*row true) or its parked record (made when it
// has none). nullptr with no error for an object that is no ObjectClass;
// nullptr with the error off the main thread or for a stale handle. A
// write of a kernel-read value on a row bumps the mirror's epoch after.
dauntless::combat::ObjectRow* record_for_write(PyObject* o, const char* method, bool* row);

// THE GENERIC WRITERS' GUARD (Task 8 fix round 1, I3). The family's
// members keep their Object mirror field ids until Task 20 deletes the
// generic combat_get_* / combat_set_* bindings (the kernels write
// _velocity / _angular_velocity / _angular_space by id; the test dump names
// fields by id). A generic Python write of one of those ids (combat_set_f,
// _i, _ref, _fv, combat_push_scalar) calls this first: off the main thread
// RuntimeError "<binding>: <field> is an object's record member, written on
// the main thread only", then THE COMPUTE TRIPWIRE; Mirror::set_* bumps the
// epoch. 0, or -1 with the error. Any other field: 0.
bool is_family_field(dauntless::combat::Field f);
int guard_generic_write(dauntless::combat::Field f, const char* binding);

// 1 when `o` is an ObjectClass (so its App methods are this family's C
// functions, called directly by native readers: THE BLOCKER's planet rows,
// getters_rosters.cc), 0 when not (never an error). No override is looked
// for (Ruling OVR-1 retired is_stock_method, the last reader that did).
// The REAL type decides (a native object of ObjectClass or a subclass): an
// object that only claims the class through `__class__` or
// `__instancecheck__` (a Mock(spec=Planet)) has no record, so it is 0 and
// its own methods answer (OVR-1 fix round 1 F3, Ruling OVR-16).
int is_object_class(PyObject* o);
// 1 when `o` is a PhysicsObjectClass by its REAL type (as is_object_class:
// a `__class__` claim does not count), 0 when not, -1 with an error
// (engine.appc.objects has no such class yet). A Torpedo is an ObjectClass
// and no PhysicsObjectClass: its GetAccelerationTG is its own BC stub.
int is_physics_object_class(PyObject* o);

// `o`'s containing set as GetContainingSet answers it, a NEW reference
// (None when it is in none), or nullptr with an error. For a debris chunk,
// its record's (debris_chunks.h); any other object that is no ObjectClass,
// its `_containing_set` attribute.
PyObject* containing_set_of(PyObject* o);

// THE SET DOORS' write of `o`'s containing set (object_set_containing_set):
// an ObjectClass's record (the set's handle and `_containing_set_keep`),
// then, for a torpedo, its table row and scan group
// (torpedoes::containing_set_written); a debris chunk's record
// (debris_chunks::set_containing_set); any other object's
// `_containing_set` attribute. 0, or -1 with the error.
int set_containing_set(PyObject* o, PyObject* s);

// ── The method table's C functions (methods/object.def) ────────────────────
// Calling conventions: METH_NOARGS (self, nullptr), METH_O (self, value),
// METH_FASTCALL | METH_KEYWORDS (self, args, nargs, kwnames).
using Fast = PyObject* (*)(PyObject*, PyObject* const*, Py_ssize_t, PyObject*);

// ObjectClass
PyObject* is_type_of(PyObject* self, PyObject* cls);
PyObject* get_name(PyObject* self, PyObject*);
PyObject* set_name(PyObject* self, PyObject* name);
PyObject* get_script(PyObject* self, PyObject*);
PyObject* set_script(PyObject* self, PyObject* script);
PyObject* get_base_radius(PyObject* self, PyObject*);
PyObject* set_radius(PyObject* self, PyObject* r);
PyObject* get_scale(PyObject* self, PyObject*);
PyObject* set_scale(PyObject* self, PyObject* s);
PyObject* is_hidden(PyObject* self, PyObject*);
PyObject* set_hidden(PyObject* self, PyObject* h);
PyObject* get_display_name(PyObject* self, PyObject*);
PyObject* set_display_name(PyObject* self, PyObject* name);
PyObject* set_hailable(PyObject* self, PyObject* v);
PyObject* is_hailable(PyObject* self, PyObject*);
PyObject* set_scannable(PyObject* self, PyObject* v);
PyObject* is_scannable(PyObject* self, PyObject*);
PyObject* set_targetable(PyObject* self, PyObject* v);
PyObject* is_targetable(PyObject* self, PyObject*);
PyObject* replace_texture(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames);
PyObject* set_translate_xyz(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames);
PyObject* set_translate(PyObject* self, PyObject* point);
PyObject* set_world_location(PyObject* self, PyObject* pos);
PyObject* get_random_point_on_model(PyObject* self, PyObject*);
PyObject* set_matrix_rotation(PyObject* self, PyObject* matrix);
PyObject* random_orientation(PyObject* self, PyObject*);
PyObject* set_angle_axis_rotation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames);
PyObject* align_to_vectors(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames);
PyObject* no_op_args(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                     PyObject* kwnames);
PyObject* no_op(PyObject* self, PyObject*);
PyObject* place_object_by_name(PyObject* self, PyObject* name);
PyObject* attach_object(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);
PyObject* set_delete_me(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);
PyObject* is_delete_me(PyObject* self, PyObject*);
PyObject* get_node(PyObject* self, PyObject*);
PyObject* get_anim_node(PyObject* self, PyObject*);
PyObject* get_containing_set(PyObject* self, PyObject*);
PyObject* get_containing_set_name(PyObject* self, PyObject*);

// PhysicsObjectClass
PyObject* set_velocity(PyObject* self, PyObject* v);
PyObject* set_angular_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames);
PyObject* get_angular_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames);
PyObject* get_angular_velocity_tg(PyObject* self, PyObject*);
PyObject* get_mass(PyObject* self, PyObject*);
PyObject* set_mass(PyObject* self, PyObject* m);
PyObject* get_rotational_inertia(PyObject* self, PyObject*);
PyObject* set_rotational_inertia(PyObject* self, PyObject* i);
PyObject* zero(PyObject* self, PyObject*);
PyObject* false_(PyObject* self, PyObject*);
PyObject* set_static(PyObject* self, PyObject* v);
PyObject* is_static(PyObject* self, PyObject*);
PyObject* set_use_physics(PyObject* self, PyObject* v);
PyObject* is_using_physics(PyObject* self, PyObject*);
PyObject* line_collides(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);

// DamageableObject
PyObject* get_property_set(PyObject* self, PyObject*);
PyObject* set_life_time(PyObject* self, PyObject* v);
PyObject* set_dying(PyObject* self, PyObject* v);
PyObject* set_dead(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                   PyObject* kwnames);
PyObject* set_splash_damage(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames);
PyObject* get_splash_damage(PyObject* self, PyObject*);
PyObject* get_splash_damage_radius(PyObject* self, PyObject*);
PyObject* get_cloned_model_radius(PyObject* self, PyObject*);
PyObject* set_collisions_on(PyObject* self, PyObject* v);
PyObject* can_collide(PyObject* self, PyObject*);
PyObject* enable_collisions_with(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames);
PyObject* disable_glow_alpha_maps(PyObject* self, PyObject*);
PyObject* remove_visible_damage(PyObject* self, PyObject*);
PyObject* set_vis_radius_mod(PyObject* self, PyObject* v);
PyObject* set_vis_strength_mod(PyObject* self, PyObject* v);

// MetaNebula (T20 slice 20-NC): its spheres, damage, fbm dials and seed,
// the record's (spheres, _damage, _fbm + fbm_set, _seed + seed_set).
PyObject* add_nebula_sphere(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames);
PyObject* get_nebula_spheres(PyObject* self, PyObject*);
PyObject* setup_damage(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames);
PyObject* get_damage(PyObject* self, PyObject*);
PyObject* is_object_in_nebula(PyObject* self, PyObject* obj);
PyObject* set_fbm_dials(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);
PyObject* get_fbm_dials(PyObject* self, PyObject*);
PyObject* get_seed(PyObject* self, PyObject*);

// ObjectGroup / ObjectGroupWithInfo
PyObject* group_add_name(PyObject* self, PyObject* name);
PyObject* group_remove_name(PyObject* self, PyObject* name);
PyObject* group_remove_all_names(PyObject* self, PyObject*);
PyObject* group_is_name_in_group(PyObject* self, PyObject* name);
PyObject* group_num_active(PyObject* self, PyObject*);
PyObject* group_name_tuple(PyObject* self, PyObject*);
PyObject* group_active_in_set(PyObject* self, PyObject* set);
PyObject* group_active(PyObject* self, PyObject*);
PyObject* group_set_event_flag(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames);
PyObject* group_clear_event_flag(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames);
PyObject* group_is_event_flag_set(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames);
PyObject* info_add_name_and_info(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames);
PyObject* info_get_info(PyObject* self, PyObject* name);
PyObject* info_remove_name(PyObject* self, PyObject* name);

}  // namespace dauntless::host::objects
