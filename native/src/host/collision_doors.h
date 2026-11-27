// native/src/host/collision_doors.h
//
// THE SDK COLLISION DOORS (C runtime phase 2 Task 20, slice 20-J, Ruling
// CPA-83): DamageableObject.SetCollisionsOn and EnableCollisionsWith, whose
// state is the collision store's (dauntless/combat/collision_store.h: the
// collisions-on flag and the disabled-id set, keyed by the object's mirror
// Object handle or a debris chunk's key). The deleted Python writers
// (engine/appc/collision_state.py's set_collisions_on / set_collision_with,
// `_main_or_queue`, `_MAIN_WRITES`) are the specification, with the
// departures listed below.
//
//   set_collisions_on(obj, on)
//   set_collision_with(obj, peer_id, enabled)   peer_id: the peer's ObjID
//
// THE THREAD FIRST -- after one exception: EnableCollisionsWith converts the
// peer id to an int BEFORE the thread test (an `__index__` runs there, on
// the calling thread; a non-int raises TypeError / OverflowError at the call
// on any thread), because the supersede count its record carries is keyed
// by that int (the deleted Python hashed the peer as its count's dict key
// before its thread test too). Off the main thread (store_offmain::
// on_main_thread) a door with an object QUEUES FIRST (ruling AB-2 / C-2: SDK calls a mod's own
// thread can make, a real off-main caller): a TYPED record of THE OFF-MAIN
// QUEUE (offmain_queue.h: CollOn "SetCollisionsOn" / CollWith
// "EnableCollisionsWith"), the owner held weakly, the value as given (`on`;
// `(peer id, enabled)`) and THE SUPERSEDE COUNT the door saw now. Nothing
// else is read or written there; TypeError when no weak reference can hold
// the object. The main thread's drain applies it through apply_on /
// apply_with (below). A None object is never queued (the Python's
// `obj is not None` rule): it takes the main-thread body on any thread,
// which refuses it.
//
// ON THE MAIN THREAD:
//   1. the compute tripwire (RuntimeError while a compute is released: the
//      collision walk reads the store);
//   2. the value parsed (every value before the first write: a raise
//      propagates and nothing is counted or written):
//      SetCollisionsOn: no key -> the keyless refusal (below), unparsed;
//        else the truthiness of `on`.
//      EnableCollisionsWith: the object's disabled ids (none for no key),
//        then the truthiness of `enabled`;
//   3. the key read again (the parse may run Python that released a chunk;
//      no key now -> the keyless refusal, "disabled-ids" for the pair);
//   4. THE SUPERSEDE COUNT of that key goes up (the flag's, or the pair's
//      with this peer id: only an object with a store key keeps one), then
//      the write: the flag, or the peer id discarded (true) / added and the
//      sorted ids written.
// THE KEYLESS REFUSAL (T20 slice 20-Z2 B2: the deleted
// engine.appc.collision_state._refuse, no longer called by name): counted
// (THE KEYLESS REFUSALS, a C int: coll_keyless_refusals, zeroed by
// coll_reset_keyless) and said once through THE ONCE TABLE under
// ("collision_state", "keyless"). The engine's own store writers reach it
// through coll_refuse_keyless.
//
// THE SUPERSEDE COUNT (never an older value over a newer main write: the
// invariant of the deleted `_main_or_queue`, ruling C-2): per store key and
// per kind of write, the main thread's writes (CollisionState on_writes /
// with_writes[peer]). A queued record carries the count it saw; at the drain
// it writes (steps 1 and 3, no count) only if the count is unchanged -- a
// write the main thread superseded is dropped. A queued write that lands
// does not count, so two queued writes land in call order.
//
// DEPARTURES from the deleted Python (our design; none reachable from the
// SDK, whose doors pass a live object and GetObjID's int):
//   - the counts live with the collision state (per store key), not weakly
//     per object: an object with no key keeps none (its queued write is
//     always applied at the drain, where it is refused again), and
//     combat_coll_forget / combat_coll_clear (a row freed, a mission reset)
//     drop them with the state;
//   - the tripwire, and the value's parse, come before the count (the
//     Python counted, then parsed, then its binding refused);
//   - the peer id is converted to an int at the call (TypeError /
//     OverflowError there), not at the write.
//
// Bindings (install): coll_set_collisions_on(obj, on),
// coll_set_collision_with(obj, peer_id, enabled) -- collision_state's
// set_collisions_on / set_collision_with are these (aliases). The GIL held.
#pragma once

#include <Python.h>

#include <pybind11/pybind11.h>

namespace dauntless::host::collision_doors {

// The doors: 0, or -1 with a Python error.
int set_collisions_on(PyObject* obj, PyObject* on);
int set_collision_with(PyObject* obj, PyObject* peer_id, PyObject* enabled);

void install(pybind11::module_& m);

}  // namespace dauntless::host::collision_doors
