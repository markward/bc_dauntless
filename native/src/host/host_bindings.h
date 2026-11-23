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

#include "dauntless/combat/mirror.h"

// OwnedRef._write's main-thread store, replicated in C (native App layer
// Stage 7c, spec 2026-11-18 §7; our design), in its order: set_ref(row, f,
// handle); pop `__dict__[descr._name]` (absent by the owned invariant, kept
// for exactness); `__dict__[descr._keep] = value`, or the keep popped for
// None (the old keep is released here, where the descriptor releases it).
// `descr` is the holder's class's descriptor for the field, already checked
// by the caller to be a stock `native_combat.OwnedRef` of field `f` and
// referent kind `k` (exact type, name, key, target, keep; not lazy, no
// part key). Stores only when every condition the descriptor's main-thread
// store tests holds: the holder sets attributes generically and resolves
// the name to `descr`, has a built str-keyed instance dict with an exact
// row handle (native_base.h), this is the main thread, and `value` is None or
// holds a row of kind `k` (a -2 referent is never stored here). Returns
// true when it stored; false (nothing written) means the caller falls back
// to `setattr`, so the descriptor runs: a -2 value, a stale handle (the
// descriptor raises), an off-main write (queued), a row-less holder.
namespace dauntless::host::owned {
bool ref_store(PyObject* obj, PyObject* descr, dauntless::combat::Field f,
               dauntless::combat::Kind k, PyObject* value);
// ref_store for a caller with no pybind11 (aitree.cc's RandomAI draw, Stage
// 7c Task 3): 1 stored, 0 not (the caller then calls setattr), -1 with the
// Python error ref_store's reads raised set.
int try_ref_store(PyObject* obj, PyObject* descr, dauntless::combat::Field f,
                  dauntless::combat::Kind k, PyObject* value);
}  // namespace dauntless::host::owned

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

