// native/src/host/set_index.h
//
// The set index's writers and reads for C callers (checkpoint A sweep
// A8c-3; Ruling OVR-1 option A: the bodies are called directly, a patch of
// the `_dauntless_host` binding is seen by Python callers only). Defined in
// host_bindings.cc, in namespace dauntless::host::set_index beside the
// bindings, calling into that file's index (its namespace ::si); each is
// its binding's body.
//
//   set_delete_me(obj, flag)        set_index_set_delete_me: ObjectClass.
//                                   SetDeleteMe wrote obj's flag (H6)
//   class_objects(set, cls)         set_index_class_objects: GetClass-
//                                   ObjectList, a new list in `_objects`
//                                   order (the travel's obstacles, H9)
//   set_target(ship, target_id)     set_index_set_target: ShipClass.
//                                   SetTarget changed the ship's target to
//                                   the object with that GetObjID(), or -1
//                                   (ships_native.cc; the deleted
//                                   set_index.on_target_changed)
//
// 0 (a new reference for class_objects), or -1 (nullptr) with the Python
// error the binding raised (a C++ exception translated as pybind's
// dispatcher translates it at the binding).
#pragma once

#include <Python.h>

namespace dauntless::host::set_index {

int set_delete_me(PyObject* obj, bool flag);
PyObject* class_objects(PyObject* set, PyObject* cls);
int set_target(PyObject* ship, long long target_id);

}  // namespace dauntless::host::set_index
