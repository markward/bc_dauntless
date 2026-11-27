// native/src/host/offmain_queue.h
//
// THE OFF-MAIN QUEUE (C runtime phase 2 Task 20, slice 20-F1; Ruling T20-3
// F-5; our design). The writes to data a released compute reads that a
// thread other than the main thread may REALLY make (ruling AB-2: queued
// when a real off-main caller exists, refused otherwise) are recorded here
// and applied by the main thread's drain (combat_drain.h, after the
// pending frees; native_combat.drain is its alias), in the order recorded
// across every kind. Everything else
// that writes that data refuses off the main thread and records nothing.
//
// The writes with a real off-main caller, and their records:
//
//   SetContacts   a set door or a hide made on a mod's thread left the Set
//                 row's contact ids unwritten (set_index's DEFERRED): the
//                 drain writes the ids the set holds THEN
//                 (si::write_contacts). Label "push_set_members".
//   Findable      an id left or rejoined the id registry on another thread
//                 (a finalizer: the packaged build's log-follower thread
//                 allocates, so it can run a collection): the drain writes
//                 whether the object's id resolves to it THEN
//                 (object_ids.h THE FINDABLE WRITE). Label "obj_id_findable".
//   CollOn        SetCollisionsOn made on a mod's thread (ruling C-2): the
//                 value as given and the supersede count it saw; the drain
//                 calls the C writer (collision_doors.h), which lands it
//                 only if no main-thread write to the flag came since.
//                 Label "SetCollisionsOn" (T20 slice 20-J, Ruling CPA-83).
//   CollWith      EnableCollisionsWith made on a mod's thread: the (peer
//                 id, enabled) as given and the pair's supersede count, the
//                 same rule. Label "EnableCollisionsWith".
//   Call          a deferred Python call `fn(owner, arg)`: the damage
//                 entries queued whole (native_combat._dmg_defer, label
//                 "dmg") and the set's frame (set_frames.h push_set_frame,
//                 label "push_set_frame": a mod thread's SetManager.AddSet
//                 renames the set, ruling AB-2's own off-main caller; its
//                 record's callable is the C body's replay, defer_call
//                 below). The damage bodies are Python until they move.
//
// A record holds its owner WEAKLY: a collected owner's record is skipped.
// An owner a weak reference cannot hold raises TypeError where it is
// recorded. A record leaves the queue AFTER it was applied, and only the
// main thread takes one out (other threads append); a nested drain (the
// applied Python called drain) may have taken it already. A record whose
// apply raises an Exception is reported to the drain's `on_error(site,
// label, exception)` and the drain carries on; any other BaseException
// leaves the queue consistent and propagates.
//
// THE APPLY OBSERVER (TEST ONLY, offmain_set_apply_observer(fn)): while set,
// fn(label, owner, landed) runs after each record whose apply returned,
// before the record leaves (an error from it is the record's, reported as
// above). `landed` is False for a CollOn / CollWith record its applier
// dropped because a main-thread write superseded it (nothing written),
// True for every other record. The drain's applied count counts both.
// Cleared per test (tests/helpers/in_flight.py TEST_SEAMS).
//
// The GIL is held by every caller (the queue is not locked). Emptied
// unapplied by clear(): forget_rows' discard (combat_drain.h
// combat_discard_pending_rows: the mirror was rebuilt) and
// tests/helpers/in_flight.py.
//
// Bindings (install):
//   offmain_pending() -> [(owner | None, label)]   in recorded order
//   offmain_queue_size() -> int
//   offmain_queue_drain(on_error) -> int           main thread only: the
//                                                  records applied
//   offmain_queue_clear()
//   offmain_defer_call(owner, fn, arg, label)      a Call record
//   set_index_defer_contacts(pSet)                 a SetContacts record
//   offmain_set_apply_observer(fn=None) -> old     TEST ONLY, main thread
//                                                  first
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::offmain_queue {

enum class Kind { SetContacts = 0, Findable = 1, Call = 2, CollOn = 3, CollWith = 4 };

// The owner-only typed kinds' appliers, given the live owner (borrowed): 0,
// or -1 with a Python error. Set once by the kind's owner (host_bindings.cc's
// set index, object_ids.cc).
using Apply = int (*)(PyObject* owner);
void set_apply(Kind kind, Apply apply);

// The value kinds' appliers (CollOn, CollWith; collision_doors.cc), given
// the live owner, the value recorded (borrowed) and the count seen: 1 (the
// write ran), 0 (superseded: dropped), or -1 with a Python error.
using ApplyValue = int (*)(PyObject* owner, PyObject* value, std::uint64_t seen);
void set_apply_value(Kind kind, ApplyValue apply);

// Record a typed write for `owner`: 0, or -1 with a Python error (TypeError:
// no weak reference to it; SystemError: not a typed kind -- a Call goes
// through defer_call, a value kind through push_value). The GIL held.
int push(Kind kind, PyObject* owner);

// Record a value kind's write for `owner`: the value (a new reference is
// taken) and the count seen. 0, or -1 with a Python error (TypeError: no
// weak reference to the owner; SystemError: not a value kind). The GIL held.
int push_value(Kind kind, PyObject* owner, PyObject* value, std::uint64_t seen);

// Record a Call `fn(owner, arg)` under `label` (C callers: set_frames.cc's
// push_set_frame off the main thread): 0, or -1 with a Python error
// (TypeError: no weak reference to the owner). The GIL held.
int defer_call(PyObject* owner, PyObject* fn, PyObject* arg, const char* label);

// Whether anything is recorded (K1's entry, StartFiring's prescan: a write
// is behind its row). The GIL held.
bool nonempty();

// The drain's step (combat_drain.h; T20 slice 20-F2): the records present
// now, oldest first, each applied BEFORE it leaves; a record whose apply
// raises an Exception calls on_error(site, label, exception) and the drain
// carries on. The records applied, or -1 with a Python error. The caller
// is the main thread (it checks); the GIL held.
Py_ssize_t drain_records(PyObject* on_error);

// Every record dropped unapplied (combat_drain.h's forget_rows discard).
// The GIL held.
void clear_records();

void install(pybind11::module_& m);

}  // namespace dauntless::host::offmain_queue
