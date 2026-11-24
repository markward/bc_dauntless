// native/src/host/set_index.h
//
// The set index's writers and reads for C callers (checkpoint A sweep
// A8c-3; Ruling OVR-1 option A: the bodies are called directly, a patch of
// the `_dauntless_host` binding is seen by Python callers only). Defined in
// host_bindings.cc beside the bindings (namespace si); each is its
// binding's body.
//
//   set_delete_me(obj, flag)        set_index_set_delete_me: ObjectClass.
//                                   SetDeleteMe wrote obj's flag (H6)
//
// 0, or -1 with the Python error the binding raised (a C++ exception
// translated as pybind's dispatcher translates it at the binding).
#pragma once

#include <Python.h>

namespace dauntless::host::set_index {

int set_delete_me(PyObject* obj, bool flag);

}  // namespace dauntless::host::set_index
