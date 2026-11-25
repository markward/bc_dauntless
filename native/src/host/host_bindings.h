// native/src/host/host_bindings.h
#pragma once

#include <Python.h>

// Module init function exported by host_bindings.cc. The host executable
// registers it via PyImport_AppendInittab before Py_InitializeEx; the Python
// extension module .so exposes it as the standard PyInit__dauntless_host
// entry point.
// PyMODINIT_FUNC, not a bare extern "C" declaration: PYBIND11_MODULE defines
// this symbol with the platform export attribute, and on Windows that is
// __declspec(dllexport). A plain declaration differs in linkage and MSVC
// rejects the definition as a redefinition (C2375). PyMODINIT_FUNC carries
// extern "C" plus the correct attribute on every platform.
PyMODINIT_FUNC PyInit__dauntless_host();

namespace dauntless::host::fire_sync {
// ai_driver._sync_fire_script_target_subsystem's C body (Stage 5b Task 7;
// the binding `fire_sync_target_subsystem` IS that global): 0, or -1 with
// the error set. The AI walk calls it directly (Ruling OVR-1 slice 3e: a
// patched `ai_driver._sync_fire_script_target_subsystem` is not
// consulted). With the TEST-ONLY observer set
// (`_dauntless_host.fire_sync_set_observer`, the ensure_select seam's
// shape) every call, native or Python, is handed to observer(inst, body)
// in place of the body; unset, one null check.
int sync_target_subsystem(PyObject* inst);
}  // namespace dauntless::host::fire_sync

