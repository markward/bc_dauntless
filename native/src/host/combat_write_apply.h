// native/src/host/combat_write_apply.h
//
// The handle -> object resolver the combat queue entries use (our design).
// It was the damage-write applier: since native App layer Stage 3b the
// kernels K0, K1 and K2 deliver no write to Python, and since Stage 3d
// (spec 2026-11-14 §4.1) neither does the native damage chain (the rows own
// `_condition`, `_threshold_state` and every condition watcher's value), so
// its write half is deleted. What stays resolves the handles a kernel's or
// a damage call's queue entries name into the objects the entries hold from
// emission: K1Held (a launch's operands), k2_present_rest (a drained
// resting contact) and damage_append_entries (the damage kinds' R operands),
// all in host_bindings.cc. The file keeps its name (renaming is churn with
// no gain).
//
// THE CONTEXT (combat_set_applier). The driver hands the binding a 2-tuple
//   (pins, registry)
//   pins      the walk's handle -> object dict (`_K1Walk.pins`): what a
//             resolution found is pinned there for the session
//   registry  native_combat._registry (`.get(h)`: object or None)
// and restores the previous one when its session ends (sessions nest).
//
// THE REGISTRY. `live` reads `registry.get(h)`; for the real registry (an
// exact weakref.WeakValueDictionary) the resolver reads its `data` dict and
// the KeyedRef's referent in C, exactly as `.get` does (a dead ref is
// None), with no Python call. Any other registry is asked through `.get`
// (Python may run there: a test's registry).
//
// The GIL is held throughout. Nothing here writes a Python object: its one
// store is the pin into the context's own pins dict.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host {

class WriteApplier {
public:
    // Install `ctx` (the 2-tuple above, or None to remove it). Returns the
    // previous context (a new reference; None when there was none), or
    // nullptr with a Python error set (nothing changed) for a bad ctx.
    PyObject* set_context(PyObject* ctx);
    bool has_context() const { return ctx_ != nullptr; }
    // The installed context, borrowed (nullptr: none). Identity only: the
    // native damage entries' "is my reused context in use" check.
    PyObject* context() const { return ctx_; }

    // `walk.live(h)` on the context (_K1Walk.live): the object the handle
    // names, pinned on the way, or None (-1, or a row freed since). A new
    // reference; nullptr with a Python error set (also when no context is
    // installed: RuntimeError).
    PyObject* live(std::int64_t h);

private:
    PyObject* ctx_ = nullptr;  // owned: the 2-tuple
};

// The process-wide resolver (never destroyed: it owns Python references).
WriteApplier& write_applier();

}  // namespace dauntless::host
