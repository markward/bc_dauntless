// native/src/host/combat_write_apply.h
//
// The handle -> object resolver the combat queue entries use (our design).
// It was the damage-write applier: since native App layer Stage 3b the
// kernels K0, K1 and K2 deliver no write to Python, and since Stage 3d
// (spec 2026-11-14 §4.1) neither does the native damage chain (the rows own
// `_condition`, `_threshold_state` and every condition watcher's value), so
// its write half is deleted. What stays resolves the handles a kernel's or
// a damage call's queue entries name into the objects the entries hold from
// emission: K1Held (a launch's operands), in kernel_bindings.cc,
// k2_present_rest (a drained resting contact), in k2_beam_bindings.cc, and
// damage_append_entries (the damage kinds' R operands), in
// damage_bindings.cc. The file keeps its name (renaming is churn with no
// gain).
//
// THE CONTEXT (combat_applier_install). The driver hands the binding a 2-tuple
//   (pins, registry)
//   pins      the walk's handle -> object dict (`_K1Walk.pins`): what a
//             resolution found is pinned there for the session
//   registry  None: THE ROW OBJECT TABLE below (native_combat's own
//             context); anything else is asked `.get(h)` (object or None;
//             a test's registry, where Python may run)
// and restores the previous one when its session ends (sessions nest).
//
// THE ROW OBJECT TABLE (Stage 7e Task 3; C runtime phase 2 Task 5; our
// design). ONE handle -> object table for every mirror row kind, owned
// here: per kind a vector indexed by the handle's index, each entry
// (handle, registration order, the row's BACK-POINTER to its shadow, a
// NativeBase: native_base.h). The shadow owns its row; the back-pointer
// owns nothing. It is a callback-less weak reference that the collector
// does NOT track (Task 5: untracked at bind; it references no Python
// object, so it can sit in no cycle), so a row costs the collector nothing
// beyond its object (the census, tests/unit/test_native_row_cost_census.py)
// while CPython itself clears it: at the shadow's refcount death AFTER its
// __del__ (a lookup from inside that __del__ finds the object being
// finalised: the finaliser resurrected it for the call), and at a CYCLIC
// collection BEFORE any finaliser or callback runs (a lookup from any
// finaliser of that collection finds nothing, so it never hands out cyclic
// trash: tests/unit/test_ai_id_registry.py pins both; a plain borrowed
// pointer cleared at dealloc could not keep the second). Filled at
// registration (bind: combat_row_bind; an AI record's C __init__,
// ai_native_objects.cc), which sets the
// shadow's handle in the same step; emptied for a handle by forget
// (combat_unregister, the drain's free; combat_row_forget, a row taken
// back) and wholly by clear (combat_rows_clear, native_combat.forget_rows),
// both of which set a live shadow's handle back to -1. A lookup answers the
// object only while the entry names exactly that handle (THE GENERATION
// RULE: a stale handle, or one of another kind at the same index, finds
// nothing) and the referent is alive. It replaced native_combat._registry
// (a WeakValueDictionary: a KeyedRef a row), aitree's row table (AI rows'
// second weakref) and, at Task 5, the entry's tracked weakref beside the
// dict-held RowToken. GIL held for every touch; no lookup runs Python or
// raises. The handle layout is decoded through mirror.h's helpers.
//
// The resolver's GIL is held throughout. Nothing here writes a Python
// object: its one store is the pin into the context's own pins dict.
#pragma once

#include <Python.h>

#include "dauntless/combat/mirror.h"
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
    PyObject* ref = nullptr;  // owned, UNTRACKED, callback-less weakref; nullptr: empty
};

// One vector per possible kind field (mirror.h: 7 bits).
constexpr int kKinds = dauntless::combat::kHandleKindLimit;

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
    const std::vector<Entry>& v = table().kinds[dauntless::combat::handle_kind(h)];
    const auto i = dauntless::combat::handle_index(h);
    if (i >= v.size()) return nullptr;
    const Entry& e = v[i];
    return e.handle == h && e.ref != nullptr ? &e : nullptr;
}

// `e`'s shadow, BORROWED, or nullptr (gone, or cleared by a collection).
inline PyObject* referent(const Entry* e) {
    // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
    PyObject* o = PyWeakref_GetObject(e->ref);
    return o == nullptr || o == Py_None ? nullptr : o;
}

// The live object under `h`, BORROWED, or nullptr: no row of that handle in
// the table, or its object is gone. Never sets an error.
inline PyObject* borrowed(std::int64_t h) {
    const Entry* e = entry(h);
    return e == nullptr ? nullptr : referent(e);
}

// borrowed() as a NEW reference, or nullptr (no error set).
inline PyObject* get(std::int64_t h) {
    PyObject* o = borrowed(h);
    return o != nullptr ? Py_NewRef(o) : nullptr;
}

// combat_row_object(h)'s body, its one copy (T20 slice 20-Z2 B5; 20-I2b X
// m3): the live object of the row Python int `h` names, NEW, or None (no
// such row; an int outside int64 names none, as `_registry.get` answered:
// review M6); nullptr with the error for a non-int.
inline PyObject* object_or_none(PyObject* h) {
    int overflow = 0;
    const long long v = PyLong_AsLongLongAndOverflow(h, &overflow);
    if (overflow != 0) return Py_NewRef(Py_None);
    if (v == -1 && PyErr_Occurred()) return nullptr;
    PyObject* o = get(v);
    return o != nullptr ? o : Py_NewRef(Py_None);
}

// Row `h`'s entry is a back-pointer to `obj`, replacing what its index
// held, and `obj`'s handle is `h` (native_base::bind). 0, or -1 with a
// Python error set (nothing changed): ValueError for a handle that is not a
// live mirror row or an object already carrying another handle, TypeError
// for an object that is no NativeBase or cannot be weakly referenced,
// MemoryError. Making the weakref may run a collection (and so Python):
// the vector is touched only after it.
int bind(std::int64_t h, PyObject* obj);

// `obj` lets go of row `h` while it lives (native_set_handle): the entry's
// back-pointer dropped if it names `obj`. Runs no Python.
void release_shadow(std::int64_t h, PyObject* obj) noexcept;

// The entry emptied if it names exactly `h` (a freed row). `drop`: a live
// shadow's handle goes back to -1 (a row taken back,
// native_combat._take_back_rows); else it keeps the now-stale handle, as
// the drain's free of a dead shadow's row and a direct combat_unregister
// leave it (a stale handle reads as one: every reader refuses it).
void forget(std::int64_t h, bool drop = false);

// Every entry emptied (native_combat.forget_rows); every live shadow's
// handle goes back to -1.
void clear();

// [(handle, object)] for every entry whose object is alive, in
// registration order. A new reference, or nullptr with an error set.
PyObject* live_list();

}  // namespace rowobj

}  // namespace dauntless::host
