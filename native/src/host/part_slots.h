// native/src/host/part_slots.h
//
// THE PART STATE, natively (C runtime phase 2, T20 slice 20-I3a; Ruling
// T20-13 I3-4; t20-deep-I-F.md "20-I3"). The posed-parts bookkeeping that
// was native_combat's module state (spec 2026-11-01-native-combat-posed-
// parts §4.1-4.3; map docs/reference/engine/native-combat/posed-parts-
// map.md §2-3), moved out statement for statement (CC-5):
//
//   * THE GENERATION (the deleted `_part_gen`): the global part-map
//     generation a resolved part slot is stamped with. ONE source (I3-4):
//     this counter. It is monotonic for the process (never reset), starts
//     at 1, and is COUNTED BEFORE configure(): a bump moves it whatever
//     native_combat._enabled says, and pushes it to the combat mirror
//     (Mirror::set_part_gen, the kernels' copy) only while `_enabled is
//     True` (configure() pushes it: native_combat._push_mirror_state).
//   * THE EPOCH (`_part_epoch`): moves at every write that can make a ship
//     stale or pending while a sweep runs (a bump, a forget, a mark, a
//     prune): the sweep then finds its remaining candidates again.
//   * THE SLOT NAMES (`_slot_names`): ship handle -> the names of the pose
//     table last pushed for it, recorded once its leaf is known (a tuple,
//     held strongly).
//   * THE RESOLVED STAMPS (`_resolved_gen`): ship handle -> the generation
//     its slots were last resolved at.
//   * THE PENDING SET (`_part_pending`, `_part_leafed`, `_part_swept`):
//     the leafed handles that may be stale; the leafed handles -> their
//     ship, held WEAKLY (a WeakValueDictionary's rule: a collected ship is
//     no entry); the generation the last prune ran at.
//
// The transitions (the deleted `_forget_part_caches`, `_part_mark`,
// `_part_registered`, `_part_prune`, `_art_leaf_written`, `_leaf_learned`)
// are C, each in the Python's statement order, and so is what reads and
// writes the state (commit C2): the posed flag (`_posed_flag`), the pose
// table and its push (`_pose_names`, `_pose_table`, `_push_pose_table`,
// push_posed_parts), the part-slot resolution (`_slot_subsystems`,
// `_part_slot`, resolve_part_slots), the mount order (`_mount_order`,
// push_mount_order), the articulation step's left-over (art_after_step)
// and, commit C3, the sweep (resolve_stale_part_slots), which the K1 entry
// and the K2, beam feed and step-scan drivers call directly.
// What stays Python, called BY NAME at the call (callout.h; Ruling T20-13
// I3-1): physical_parents.property_of (the mount's property rule),
// hull_bounds.sync_native_pieces (the collision pieces), native_combat.
// _log_once, engine.appc.part_pose.IDENTITY (a constant). The App methods
// (a ship's GetSubsystems, a subsystem's GetPosition) are called as native
// code calls them (subsystems::shared::c_call0: call_fixed, by attribute only
// for a test double; Option A).
//
// THE MAIN-THREAD RULE: every write refuses off the main thread FIRST
// (RuntimeError "<door>: off the main thread (the main thread only);
// nothing was written", the deleted Python refusal's text), before a
// handle is read or a counter moves (CPA-53). A read answers anywhere (the
// GIL is held).
//
// Every function: the GIL held. The C++ forms throw py::error_already_set;
// the *_c forms (the C-API callers': subsystems, properties, articulation,
// row registration) return 0, or -1 with the Python error set.
#pragma once

#include <Python.h>

#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::part_slots {

// THE GENERATION, now.
std::uint64_t gen();

// bump_part_gen(): an input of the part-slot resolution changed. The
// generation and the epoch move; the mirror's copy is pushed while
// native_combat._enabled is True (read now, by name).
void bump();
int bump_c();

// _forget_part_caches(): every handle's names and stamp forgotten (every
// leafed handle reads stale: the last prune's generation back to 0).
void forget_all();
// _forget_part_caches(h): a freed row's names, stamp, pending entry and
// leafed entry forgotten.
void forget(std::int64_t h);
// forget_rows()' part state: forget_all, the pending set and the leafed
// table emptied, then a bump (the cleared mirror's generation is pushed
// again).
void forget_rows();

// _part_registered(obj, h): register's new Object row, pending if its
// leaf is known already.
int registered_c(PyObject* obj, std::int64_t h);

// _art_leaf_written(obj): a ship's leaf was written (articulation_native.cc
// write_leaf): its row pending, its pose table re-pushed.
int leaf_written_c(PyObject* obj);

// resolve_stale_part_slots' early out: no leafed handle maybe stale (the
// generation swept, nothing pending). A read.
bool any_stale();

// THE SLOT NAMES' entry for `h` (a NEW reference), or a null pointer with
// no error set for none.
PyObject* slot_names_of(std::int64_t h);

// push_posed_parts(ship): the row's has_posed_parts flag, then its pose
// table (ships_native SetupProperties, articulation's forced poses, the
// severance's pushes).
int push_posed_c(PyObject* ship);

// The posed flag (the deleted `_posed_flag`): 1 while some part of `ship`
// is drawn off its NIF pose, 0, or -1 with the error (class_facts.h's
// has_posed_parts).
int posed_flag_c(PyObject* ship);

// _push_pose_table(ship, h, flag): row `h`'s pose table pushed (empty while
// `flag` is 0), its names recorded (class_facts.h: `_push_extras`' step
// after the class facts). No thread check of its own: its caller checked
// first. 0, or -1 with the error.
int push_pose_table_c(PyObject* ship, std::int64_t h, int flag);

// push_art_detached(ship): the ship's severed part names (part_severance's
// `_parts_detached`, None or a set of names) into its Object row (the
// deleted native_combat.push_art_detached; T20 slice 20-I3b): THE
// MAIN-THREAD RULE first; nothing for a ship with no Object row; names that
// cannot be made strs (TypeError) push []. Death's first detached read,
// breakup's sever and reset_ship call it after the posed push.
int push_art_detached_c(PyObject* ship);

// push_mount_order(ship): the mount order pushed, the ship's stamp dropped,
// then a bump (ships_native's slot write, AddChildSubsystem, registration's
// second pass).
int push_mount_order_c(PyObject* ship);

// resolve_stale_part_slots(ships): the sweep (the drivers' step-boundary
// call, kernel_drivers.h resolve_stale_parts; the K1 entry's). Throws.
void resolve_stale_parts(PyObject* ships);

// resolve_part_slots(ship) for a C-API caller (THE MOUNT, weapons_native.h:
// a stale slot resolved before the mount is answered). THE MAIN-THREAD RULE
// first. 0, or -1 with the Python error set.
int resolve_c(PyObject* ship);

// The ship row `h`'s last pose-table push could not be encoded (its slots
// stale until a push succeeds; forget clears it). A read.
bool pose_table_unencodable(std::int64_t h);

void install(pybind11::module_& m);

}  // namespace dauntless::host::part_slots
