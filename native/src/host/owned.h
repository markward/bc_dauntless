// native/src/host/owned.h
//
// WEAPONSYSTEM'S STARTFIRING WRITES (`owned`, k1_session_bindings.cc
// "WeaponSystem's StartFiring writes"; C runtime phase 2 hygiene, Task 3
// slices 3.6 and 3.8; Ruling H-30: the K1 session family owns them).
// What another file's family calls is declared here: FireScript's Update
// (`fire`, fire_script_bindings.cc). File-private in host_bindings.cc
// until the Task 3 split; external now (Task 5 narrows it). Declarations
// only.
#pragma once

#include <Python.h>

#include "pyhelp.h"   // pyhelp::Ref

namespace owned {

// `obj.__dict__` for a type whose `__dict__` is CPython's own: the
// instance dict (built if it was not yet). Null when the type's is not.
pyhelp::Ref instance_dict(PyObject* o);

}  // namespace owned
