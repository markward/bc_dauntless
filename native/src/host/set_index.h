// native/src/host/set_index.h
//
// The set index's writers and reads for C callers (checkpoint A sweep
// A8c-3; Ruling OVR-1 option A: the bodies are called directly, a patch of
// the `_dauntless_host` binding is seen by Python callers only). Defined in
// set_index_bindings.cc, in namespace dauntless::host::set_index beside the
// bindings, calling into that file's index (its namespace ::si); each is
// its binding's body, except members, which has no binding (C callers
// only).
//
//   set_delete_me(obj, flag)        set_index_set_delete_me: ObjectClass.
//                                   SetDeleteMe wrote obj's flag (H6)
//   class_objects(set, cls)         set_index_class_objects: GetClass-
//                                   ObjectList, a new list in `_objects`
//                                   order (the travel's obstacles, H9)
//   members(set)                   every entry of `set` in `_objects` order,
//                                   a new list: `list(set._objects.
//                                   values())`, with multiplicity, LEAVING
//                                   entries included; empty for a set the
//                                   index does not hold (the player's 1 Hz
//                                   sensor sweep, Ruling CPA-59: no Python
//                                   SetClass.GetObjectList on the sim path)
//   set_target(ship, target_id)     set_index_set_target: ShipClass.
//                                   SetTarget changed the ship's target to
//                                   the object with that GetObjID(), or -1
//                                   (ships_native.cc; the deleted
//                                   set_index.on_target_changed)
//   member_push(set)                set_index_member_push: the set's row
//                                   set_in_manager from the pushed set
//                                   order (set_frames.cc's frame push)
//   set_handle(obj, handle)         set_index_set_handle: registration gave
//                                   obj a row (row_register.cc): its handle,
//                                   for the rosters (a no-op when no set
//                                   holds obj)
//
// 0 (a new reference for class_objects and members), or -1 (nullptr) with the Python
// error the binding raised (a C++ exception translated as pybind's
// dispatcher translates it at the binding).
#pragma once

#include <Python.h>

namespace dauntless::host::set_index {

int set_delete_me(PyObject* obj, bool flag);
PyObject* class_objects(PyObject* set, PyObject* cls);
PyObject* members(PyObject* set);
int set_target(PyObject* ship, long long target_id);
int set_handle(PyObject* obj, long long handle);
int member_push(PyObject* set);
// The set's Set row `ships` / `nebulae` ids from the index (the
// set_index_write_contacts binding's body): 0, or -1.
int write_contacts(PyObject* set);
// set_index_offmain_drain()'s body (the drain's step 2, combat_drain.h; T20
// slice 20-F2): the Set rows' membership an off-main set order push
// deferred, settled. Main thread only (RuntimeError off it). 1 when one was
// pending, 0 when none, -1 with a Python error.
int offmain_drain();

}  // namespace dauntless::host::set_index
