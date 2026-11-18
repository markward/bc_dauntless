// native/src/host/set_iteration.h
//
// SetClass.GetObject / GetFirstObject / GetNextObject as C fixed getters
// (native App layer Stage 7d Task 4; spec
// docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md
// section 2.4; our design). method_getters.cc's kFixed names them
// ("SetClass.GetObject", ...); engine/appc/c_getters.py installs them. They
// are defined in host_bindings.cc, beside the set index (namespace si) that
// GetNextObject reads.
//
//   get_object(self, name)        METH_O: `self._objects.get(name)`. On the
//       read-only SetMembers itself (exact type) that is PyDict_GetItemWithError
//       on the same dict (the same TypeError for an unhashable name); any other
//       `_objects` (a test's SetMembers subclass) is asked `.get(name)`.
//   get_first_object(self)        METH_NOARGS: `None` for an empty
//       `self._objects`, else its first value (PyDict_Next on the exact type;
//       the body's own steps, truth then `next(iter(.values()))`, otherwise).
//   get_next_object(self, obj_id) METH_O: an EXACT int that fits int64 asks
//       the index (SetIndex::next_after_id: the entry after the FIRST entry
//       whose object's own id, recorded at the door, matches; wrapping; LEAVING
//       entries included; kNoId (-1) never matches), no Python run. Any other
//       argument (bool, float, str, a stub, a wider int) is
//       `self._get_next_object_py(obj_id)`, the Python body kept verbatim:
//       argument-shape dispatch, not a gate on an override (the Appc
//       contract). Where they differ, all unreachable with engine classes:
//       spec section 5.1.
//
// GIL held. Each returns a new reference, or nullptr with a Python error.
#pragma once

#include <Python.h>

namespace dauntless::host::set_iteration {

PyObject* get_object(PyObject* self, PyObject* name);
PyObject* get_first_object(PyObject* self, PyObject* unused);
PyObject* get_next_object(PyObject* self, PyObject* obj_id);

}  // namespace dauntless::host::set_iteration
