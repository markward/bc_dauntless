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
// int `_nslot` (a row), this is the main thread, and `value` is None or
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

// A RowToken freeing row `h` (combat_row_token(h)'s, no transform slot), for
// a unit other than host_bindings.cc (native App layer Stage 9+10 Task A3:
// ai_row_init.cc). A new reference, or nullptr with a Python error set.
namespace dauntless::host::rowtok_api {
PyObject* make_token(std::int64_t h);
}  // namespace dauntless::host::rowtok_api
