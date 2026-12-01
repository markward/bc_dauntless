// native/src/host/is_type_of.h
//
// ObjectClass.IsTypeOf and ShipSubsystem.IsTypeOf's C bodies for C callers
// (checkpoint A sweep A8c-3, H3 / H7; Ruling OVR-1 option A: the bodies are
// called directly, a patch of the `_dauntless_host` bindings `is_type_of` /
// `subsystem_is_type_of` is seen by Python callers only). Defined in
// geometry_type_bindings.cc (namespace istype, beside the bindings): each is its
// binding's body, argument check and exception translation included.
//
//   is_type_of(obj, cls, cache)   ObjectClass.IsTypeOf (`cache` is
//                                 objects._ISTYPEOF_CACHE, a dict)
//   subsystem_is_type_of(obj, cls) ShipSubsystem.IsTypeOf
//
// Each answers a new reference (int 0 / 1), or nullptr with a Python error.
// No C++ exception leaves them.
#pragma once

#include <Python.h>

namespace dauntless::host::istype {

PyObject* is_type_of(PyObject* obj, PyObject* cls, PyObject* cache);
PyObject* subsystem_is_type_of(PyObject* obj, PyObject* cls);

}  // namespace dauntless::host::istype
