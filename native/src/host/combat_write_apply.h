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
//   registry  None: THE ROW OBJECT TABLE below (native_combat's own
//             context); anything else is asked `.get(h)` (object or None;
//             a test's registry, where Python may run)
// and restores the previous one when its session ends (sessions nest).
//
// THE ROW OBJECT TABLE (Stage 7e Task 3; spec
// docs/superpowers/specs/2026-11-18-native-app-stage7e-row-tokens-design.md
// §2.2; our design). ONE handle -> object table for every mirror row kind,
// owned here: per kind a vector indexed by the handle's index, each entry
// (handle, registration order, one weak reference to the object with no
// callback). It replaced native_combat._registry (a WeakValueDictionary: a
// KeyedRef a row) and aitree's row table (the AI rows' second weakref), so
// a row costs the collector its one weakref. Filled at registration
// (combat_row_token(h, ..., obj) / combat_row_bind; native_combat.
// _register_row), emptied for a handle by combat_unregister (the drain's
// free) and wholly by combat_rows_clear (native_combat.forget_rows). A
// lookup answers the object only while the entry names exactly that handle
// (THE GENERATION RULE: a stale handle, or one of another kind at the same
// index, finds nothing) and the referent is alive. Weak, never borrowed
// (spec §3). Platform (CPython 3.11): the CYCLIC collector clears every
// weakref to an unreachable object before any callback or finaliser runs,
// so a lookup never hands out cyclic trash. On a REFCOUNT death the
// object's __del__ (tp_finalize) runs BEFORE its weakrefs are cleared: a
// lookup from inside that __del__ (or anything it calls) finds the object
// being finalised. That is safe -- the finaliser has resurrected it for the
// call -- and is what the KeyedRef of the old _registry answered too. A
// bind is refused for a handle that is not a live mirror row. GIL held for
// every touch; no lookup runs Python or raises. The handle layout is
// decoded here too (kind `(h >> 60) & 7`, index `h & 0xFFFFFFFF`): it
// changes with mirror.h's (the note there).
//
// The resolver's GIL is held throughout. Nothing here writes a Python
// object: its one store is the pin into the context's own pins dict.
#pragma once

#include <Python.h>

#include "gil_guard.h"

#include <cstdint>
#include <vector>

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

namespace rowobj {

struct Entry {
    std::int64_t handle = -1;
    std::uint64_t seq = 0;    // registration order (combat_row_objects)
    PyObject* ref = nullptr;  // owned weak reference; nullptr: empty
};

// A handle's kind is 3 bits (mirror.h): eight vectors.
constexpr int kKinds = 8;
constexpr std::int64_t kIndexMask = 0xFFFFFFFFLL;

struct Table {
    std::vector<Entry> kinds[kKinds];
    std::uint64_t next_seq = 0;
};

// Heap-held and never destroyed: a lookup at interpreter teardown never
// meets a destroyed static.
Table& table();

// The entry naming exactly `h`, or nullptr. Every lookup comes through
// here: GIL held, outside any NoPythonScope (THE DEBUG GIL GUARD,
// gil_guard.h; the entries own weak references).
inline const Entry* entry(std::int64_t h) {
    DAUNTLESS_REQUIRE_GIL("rowobj lookup");
    if (h < 0) return nullptr;
    const std::vector<Entry>& v = table().kinds[(h >> 60) & 7];
    const auto i = static_cast<std::size_t>(h & kIndexMask);
    if (i >= v.size()) return nullptr;
    const Entry& e = v[i];
    return e.handle == h && e.ref != nullptr ? &e : nullptr;
}

// The live object under `h`, BORROWED, or nullptr: no row of that handle in
// the table, or its object is gone. Never sets an error.
inline PyObject* borrowed(std::int64_t h) {
    const Entry* e = entry(h);
    if (e == nullptr) return nullptr;
    // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
    PyObject* o = PyWeakref_GetObject(e->ref);
    return o == nullptr || o == Py_None ? nullptr : o;
}

// borrowed() as a NEW reference, or nullptr (no error set).
inline PyObject* get(std::int64_t h) {
    PyObject* o = borrowed(h);
    return o != nullptr ? Py_NewRef(o) : nullptr;
}

// Row `h`'s entry is a weak reference to `obj`, replacing what its index
// held. 0, or -1 with a Python error set (nothing changed): ValueError for
// a handle that is not a live mirror row, TypeError for an object that
// cannot be weakly referenced, MemoryError. Making the weakref may run a
// collection (and so Python): the vector is touched only after it.
int bind(std::int64_t h, PyObject* obj);

// The entry emptied if it names exactly `h` (a freed row).
void forget(std::int64_t h);

// Every entry emptied (native_combat.forget_rows).
void clear();

// [(handle, object)] for every entry whose object is alive, in
// registration order. A new reference, or nullptr with an error set.
PyObject* live_list();

}  // namespace rowobj

}  // namespace dauntless::host
