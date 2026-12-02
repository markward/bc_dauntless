// native/src/host/articulation_native.h
//
// ARTICULATION IS C (C runtime phase 2 Task 16, Track 4; spec docs/
// superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md §3
// "Pulled in", §10; recon docs/superpowers/plans/2026-11-21-c-runtime-
// phase2-recon/r4-travel-sweep.md A5). The feature is OUR DESIGN (BC has
// no articulation surface; engine/appc/articulation.py's docstring has the
// model). What used to be Python logic over the native articulation step's
// state is here, operand for operand (the deleted Python's arithmetic:
// -ffp-contract=off, Python's min / max, libm called alone, every sum a
// left-to-right loop from 0.0):
//
//   THE POSE MATH (engine/appc/part_pose.py's bodies): a pose is (R, t), R
//   a tuple of three ROW tuples, t a 3-tuple, drawing x at R.x + t. The
//   module binds these functions (part_pose_*); the step's own math
//   (articulation_step.h) is shared, not copied.
//
//   THE TEMPLATE (engine/appc/articulated_part.py ArticulatedPartProperty):
//   a native record inside the object (ArticulatedPartBase, a C base type
//   the Python class derives: its struct owns the record, freed with it;
//   no handle, no row). Its setters, pose_for / pose6_for /
//   authored_states and the anchor / transition_seconds / break_fraction
//   reads are C (methods/articulation.def; the reads are the base type's
//   getset). A hardpoint file calls the setters (the SDK-shaped template
//   surface, r4 A8).
//
//   THE RIG STORE (the deleted articulated_part._BY_LEAF): leaf -> the
//   templates a snapshot holds, in insertion order (a dict's), each held
//   strongly (process-lifetime, as the module dict was; bounded by the
//   classes). Every change pushes the leaf's rig to the combat mirror by
//   value (Mirror::set_rig; a rig whose math raises is marked
//   unrepresentable and logged once, as push_rig did), and a pose-shaping
//   setter of a held template re-pushes every leaf holding it. A snapshot,
//   restore or reset counts a generation and bumps the part-slot generation.
//
//   THE SHIP'S LEAF (the deleted ObjectClass._articulation_leaf
//   PartLeafField): a member of the ship's record (ObjectMembers art_leaf;
//   unset = not resolved, "" = resolved with no rig), its row's interned
//   leaf id kept with it. leaf_for resolves it once: the script name from
//   ObjectClass's C GetScript (Ruling OVR-1: a patched or overridden
//   GetScript is not consulted), its GetShipStats called through
//   engine.appc.override_routing.hardpoint_leaf_for_script (SDK script
//   code); an object no App class declares GetScript on (a test double)
//   through override_routing.hardpoint_leaf_for_ship. A write notes the
//   leaf written in THE PART STATE (part_slots.h, C since T20 slice 20-I3a;
//   the deleted native_combat._art_leaf_written).
//
//   THE QUERIES (the deleted articulation.py bodies): posed_part_names,
//   pose_for_part, transitions_of, time_to_reach, detachable_for,
//   part_transform_point / _vector and the forced poses (force_pose,
//   force_part_pose, force_state_poses: the SPV's event edges), over the
//   ship's record (its row, or the parked record) and the rig store. The
//   dev override is C's (the step's Globals art_dev_override).
//
//   THE ATTRIBUTION TABLE (the deleted articulation._derived_boxes /
//   _leaf_models, part_severance._mount_parts, physical_parents._preview /
//   _warned): per leaf, the part boxes and the model handle learned at
//   realize from the render instance (part_boxes_for(leaf, iid):
//   renderer::model_parts), the authored-point answers the model gave
//   (renderer::nearest_model_part, cached per (leaf, point rounded to 6
//   places) for the process), and the SPV's physical-parent preview
//   overlay. part_for_point (the box rule), part_for_mount, part_for_live_
//   point, part_for_property and source_for read it.
//
// Python still called, by name at call time (each the engine's own Python
// or SDK script code, not an App method): override_routing.
// hardpoint_leaf_for_script / _for_ship (the leaf), part_severance.is_detached (the
// severed parts: Task 12's). (The part-slot bookkeeping -- the generation
// bump, the leaf-written note -- is part_slots.h's and the once-lines THE
// ONCE TABLE's, dev_log.h: C since T20 slice 20-I3a / 20-Z.) A PART
// or PROPERTY given by the caller that is no template / native property is
// asked by attribute (GetName / GetPhysicalParent: a test double, a
// physical_parents.PropRef; Ruling CPA-17 OD-A3: these stay). Python may
// add rows under such a call, so no record pointer is held across one.
//
// THE SHIP IS ROUTED BY TYPE (Ruling CPA-17 OD-A1; checkpoint A sweep
// A6-4): an ObjectClass (objects::is_object_class, the real type) has its
// leaf and pose state in its record whether it has a row, a parked record
// or no record yet (a read answers the defaults; a write makes the parked
// record), and no attribute of it is asked or grown. A ship argument that
// is no ObjectClass (a test double, None) has no record and no Python path
// (rulings T14-1, CPA-17 OD-A2, CPA-36): RuntimeError "<entry>: no native
// record (<type>)", nothing of it read or written, <entry> the entry that
// was called (posed_part_names, time_to_reach, part_transform_point ...),
// never an inner helper's.
//
// THE MAIN-THREAD RULE (objects_native.h): every write (a template setter,
// the store, a ship's leaf and pose state, the dev override, the
// attribution table) refuses off the main thread with RuntimeError, checked
// FIRST, nothing written: before the ship's type is looked at (an
// ObjectClass and a ship that is none alike), before an argument is
// validated and before the ship script is asked (ship_for_write: the leaf
// write, force_pose, force_part_pose, force_state_poses). A read that fills
// a cache is a write. The entries art_leaf_for and leaf_of ask the ship
// script and fill the ship's leaf, so they refuse off the main thread
// first, even for a leaf already cached. The C leaf_for behind every other
// entry that needs a leaf (posed_part_names, time_to_reach,
// part_transform_point / _vector, part_for_live_point) answers a leaf
// already kept anywhere, and refuses off the main thread only for one not
// resolved yet, before the script is asked. Other reads answer anywhere.
// The GIL is held.
#pragma once

#include <Python.h>

namespace dauntless::host::articulation {

// Readies ArticulatedPartBase and adds it and the module functions
// (articulation_native.cc lists them) to `module`. 0, or -1 with an error.
int install(PyObject* module);

// ── The method table's C functions (methods/articulation.def) ──────────────
PyObject* set_pivot(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                    PyObject* kwnames);
PyObject* set_axis(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                   PyObject* kwnames);
PyObject* set_state_angle(PyObject* self, PyObject* const* args,
                          Py_ssize_t nargs, PyObject* kwnames);
PyObject* set_detach_fraction(PyObject* self, PyObject* v);
PyObject* get_name(PyObject* self, PyObject*);
PyObject* set_anchor(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                     PyObject* kwnames);
PyObject* set_transition_seconds(PyObject* self, PyObject* v);
PyObject* set_state_pose(PyObject* self, PyObject* const* args,
                         Py_ssize_t nargs, PyObject* kwnames);
PyObject* set_break_fraction(PyObject* self, PyObject* v);
PyObject* pose6_for(PyObject* self, PyObject* state);
PyObject* pose_for(PyObject* self, PyObject* state);
PyObject* authored_states(PyObject* self, PyObject*);

// The attribution answers as the module functions give them (NEW, or
// nullptr), for C callers (breakup_native.cc; Task 12 slice 3d):
// art_leaf_for(ship), art_detachable_for(leaf), art_rig_parts(leaf),
// art_part_for_live_point(ship, point, iid), art_part_for_property(leaf,
// prop, point, iid).
PyObject* leaf_of(PyObject* ship);
PyObject* detachable_of(PyObject* leaf);
PyObject* rig_parts_of(PyObject* leaf);
PyObject* live_point_part(PyObject* ship, PyObject* point, PyObject* iid);
PyObject* property_part(PyObject* leaf, PyObject* prop, PyObject* point, PyObject* iid);

// For the part state (part_slots.h; T20 slice 20-I3a), the module
// functions' answers (NEW, or nullptr): art_leaf(ship) (the leaf as
// written, None: not resolved), art_poses(ship), art_posed_part_names(ship),
// part_pose_is_identity(pose) (1, 0, or -1) and art_part_for_mount(leaf,
// point).
PyObject* leaf_as_written(PyObject* ship);
PyObject* poses_of(PyObject* ship);
PyObject* posed_part_names_of(PyObject* ship);
int pose_is_identity(PyObject* pose);
PyObject* mount_part(PyObject* leaf, PyObject* point);

// articulation.part_transform_point(ship, point, prop=prop) (the
// `art_part_transform_point` binding's answer: NEW, or nullptr), for THE
// MOUNT's port (weapons_native.h; T20 slice 20-Xb X-1b).
PyObject* transform_point_of(PyObject* ship, PyObject* point, PyObject* prop);

// The dev override's state index (-1: none), read from this module's C
// global (the mirror's art_dev_override global is a copy of it): the
// `art_dev_override_code` binding's answer, for the globals push
// (mirror_globals.cc; T20 slice 20-I3b).
long dev_override_code();

// articulation.time_to_reach(ship, state): seconds (a NEW float), or
// nullptr with the error set; for the travel (travel_native.cc parts_time;
// checkpoint A sweep A8b). Its C++ exceptions are the caller's to
// translate (cxx_errors.h; the fault point "articulation.time_to_reach").
PyObject* time_to_reach(PyObject* ship, PyObject* state);
// The `art_time_to_reach` binding's PyMethodDef row, for a C caller that
// hands the C function to Python as a callable (the travel's TEST-ONLY
// parts-time observer's `body`; checkpoint A sweep A8c-3: never fetched off
// `_dauntless_host` by name).
PyMethodDef* time_to_reach_def();

}  // namespace dauntless::host::articulation
