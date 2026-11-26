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
// `_part_registered`, `_part_prune`, `_art_leaf_written`) are C, each in
// the Python's statement order.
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

void install(pybind11::module_& m);

}  // namespace dauntless::host::part_slots
