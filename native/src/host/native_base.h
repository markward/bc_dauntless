// native/src/host/native_base.h
//
// _dauntless_host.NativeBase: THE NATIVE BASE TYPE (C runtime programme
// phase 2, Task 5; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-
// native-objects-design.md §5.1 and §10 "Native base type"; our design).
//
// A C base type whose instance struct carries an App object's native record
// handles: its combat-mirror row handle (`h`) and, for an ObjectClass, its
// transform-store slot (`xi`, `xg`). engine.core.ids.TGObject derives it,
// so every App class does (TGModelProperty is a TGObject since Task 5, as
// BC's is); TGCondition and ArtificialIntelligence, which are not TGObjects
// but own rows, derive it directly. It replaced the per-object RowToken in
// `__dict__["_nrow"]` and the `__dict__["_nslot"]` handle every reader
// used (Stage 7e): the handle is read from the struct, by C
// (handle_of(PyObject*)) and by Python (`_dauntless_host.handle_of(obj)`),
// never from the instance dict.
//
// LAYOUT. The base adds the three int64s to PyObject_HEAD and nothing
// else: no instance dict and no weakref list of its own. A Python class
// deriving it (TGObject) gets CPython's own `__dict__` (3.11: a managed
// dict, the fast attribute path) and `__weakref__`, exactly as a plain
// class does, so `isinstance`, class-attribute assignment, `__class__`
// assignment between two such classes (RockClass), weak references and
// instance attributes all behave as before. The base is GC-aware
// (Py_TPFLAGS_HAVE_GC): it holds no Python reference itself (its traverse
// and clear visit nothing), and a subclass's instance dict -- where every
// Python-object slot lives -- is visited and cleared by CPython's
// subtype_traverse / subtype_clear, so the collector sees every cycle
// through it (an AI node -> its SDK script instance -> pCodeAI -> the node).
//
// LIFETIME stays Python's reference count (spec §5.1): the shadow owns its
// native records. Its dealloc records the free of its row and transform
// slot in the PENDING-FREE LIST below, running no Python, on whatever
// thread the death or the collection happened; THE DRAIN (combat_drain.h;
// native_combat.drain is its binding) applies it at the drain points
// (never mid-kernel). A row's object is
// found again through THE ROW OBJECT TABLE (combat_write_apply.h, namespace
// rowobj), whose entry is a back-pointer to the shadow that owns nothing --
// a callback-less weak reference the collector does not track -- cleared
// by CPython at the shadow's death (and, in a cyclic collection, before any
// finaliser runs, as the SDK's condition __del__ lookups rely on):
// shadow_of(h) answers the shadow or nullptr. So a row costs the collector
// nothing beyond its object (the census,
// tests/unit/test_native_row_cost_census.py).
//
// THE HANDLE CHANGES ONLY HERE: bind (registration: row_register.cc's
// row, ai_native_objects.cc's AI records) sets it with the table entry;
// a row taken back (combat_row_forget: native_combat._take_back_rows) and
// a test's forget_rows (combat_rows_clear) set it back to -1 while the
// object lives, so its later death records nothing for a row that is
// already gone; native_release (a failed registration) records the free
// at once and sets it to -1. A row freed behind a live object's back (a
// direct combat_unregister: tests) leaves a STALE handle, which every
// reader refuses (the mirror's generation check), and whose free at the
// object's death finds nothing. A NativeBase with no row has h == -1
// (built before configure(), after forget_rows, a Torpedo -- row-less
// until Task 11 -- or a TGObject kind with no row). native_set_handle
// (tests only) names a row WITHOUT owning it (owns_row false).
//
// Copy and pickle (r0 A.2 traps; our design): `copy.copy`, `copy.deepcopy`
// and `pickle` of a NativeBase subclass instance raise TypeError: CPython's
// object.__reduce_ex__ refuses a type whose basic size exceeds what it can
// rebuild ("cannot pickle"), and the base's three int64s are that state.
// So an object's records are never shared (Stage 7e's copy.copy shared the
// dict-held token and its row) and never lost. A class with its own
// `__reduce_ex__` (the AI nodes and conditions, engine/appc/ai.py: a fresh
// row, then the state) pickles and copies as before.
// tests/unit/test_native_base_lifetime.py pins both.
//
// GIL held for every call below (deallocs included).
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <vector>

#include <pybind11/pybind11.h>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::native_base {

struct Object {
    PyObject_HEAD
    std::int64_t h;   // combat-mirror row handle, -1: none
    std::int64_t xi;  // transform slot index, -1: none
    std::int64_t xg;  // its generation
    // The row is the object's own (bind): its dealloc frees it. False for a
    // handle set by native_set_handle (tests' stand-ins naming a row they
    // do not own): their death frees nothing and touches no table entry.
    bool owns_row;
    // THE PARKED RECORD (C runtime phase 2 Task 8; objects_native.h): an
    // ObjectClass's family members while it has no Object row (built before
    // configure(), after a test's forget_rows / a taken-back row). Owned;
    // nullptr while the row holds them (bind moves them in, drop_handle
    // moves them out) and for every non-ObjectClass. Freed with the object.
    dauntless::combat::ObjectRow* parked;
    // THE PARKED SUBSYSTEM RECORD (C runtime phase 2 Task 9;
    // subsystems_native.h): a ShipSubsystem's record while it has no
    // Subsystem row, as `parked` is an ObjectClass's. nullptr for every
    // other object. Freed with the object.
    dauntless::combat::SubsystemRow* sub_parked;
    // THE PARKED TORPEDO RECORD (C runtime phase 2 Task 11c;
    // torpedoes_native.h): a Torpedo's record while it has no K3 table
    // row, as `parked` is an ObjectClass's. nullptr for every other object
    // and while the row holds it. Freed with the object.
    dauntless::combat::TorpedoRow* torp_parked;
    // THE PARKED AMMO RECORD (C runtime phase 2 Task 11c; ammo_native.h): a
    // TorpedoAmmoType's counts while it has no Ammo row, as `parked` is an
    // ObjectClass's. nullptr for every other object and while the row
    // holds them. Freed with the object.
    dauntless::combat::AmmoRow* ammo_parked;
    // A family's own native index (objects_native.h: an ObjectGroup's slot
    // in THE GROUP REGISTRY), -1 for none. Frees nothing.
    std::int64_t aux;
};

// The type (ready from module init: install()).
PyTypeObject* type();

// `o` is a NativeBase (or a subclass instance). No error set.
inline bool check(PyObject* o) {
    return o != nullptr && PyObject_TypeCheck(o, type());
}

// The row handle `o` carries, or -1 (none, or `o` is no NativeBase). No
// Python runs, no error set.
inline std::int64_t handle_of(PyObject* o) {
    return check(o) ? reinterpret_cast<Object*>(o)->h : -1;
}

// handle_of(o) when it names a row of `kind`, else -1.
inline std::int64_t handle_of(PyObject* o, dauntless::combat::Kind kind) {
    const std::int64_t v = handle_of(o);
    return dauntless::combat::handle_is_kind(v, static_cast<std::int64_t>(kind)) ? v : -1;
}

// The live shadow of row `h`, BORROWED, or nullptr (no such row in the row
// object table, a stale generation, or its shadow is gone). No error set.
PyObject* shadow_of(std::int64_t h);

// Give `o` row `h`: the struct's handle and the row object table's entry
// (back-pointer), together. 0, or -1 with a Python error set (nothing
// changed): TypeError for an object that is no NativeBase, ValueError for a
// handle that is no live mirror row or an object that already carries
// another handle.
int bind(PyObject* o, std::int64_t h);

// Row `h` is gone (rowobj::forget / clear): `o`'s handle back to -1 (and
// no row owned) when it is `h`. Runs no Python.
void drop_handle(PyObject* o, std::int64_t h);

// ── THE PENDING-FREE LIST (was rowtok, Stage 7e Task 2) ─────────────────────
// (row handle, transform slot index, its generation), -1 for none: what a
// dealloc records and THE DRAIN applies, in recorded order. Thread safety
// (platform: CPython 3.11, the GIL): every touch -- a dealloc,
// combat_defer_free, a take, a read -- runs with the GIL held and never
// releases it partway, so a plain vector needs no lock; growing it is C++
// allocation (never Python's), reserved up front; an allocation failure
// drops the record (counted "lost"). Heap-held and never destroyed:
// shadows still alive at interpreter teardown dealloc after statics may be
// gone (those records are never drained; the process is ending).
void record_free(std::int64_t h, std::int64_t xi, std::int64_t xg) noexcept;
bool any_pending_free();

// One recorded free: (row handle, transform slot index, its generation),
// -1 for none.
struct PendingFree {
    std::int64_t h;
    std::int64_t xi;
    std::int64_t xg;
};

// The drain's side of the list (combat_drain.h; T20 slice 20-F2). No Python
// runs in any of these.
//   take_frees(out): the whole list moved into `out` (emptied first), the
//     live list left empty (a dealloc meanwhile appends to it, never to
//     the batch);
//   requeue_frees(batch, from): batch[from:] back IN FRONT of the live
//     list, in order (an apply raised);
//   recycle_frees(buf): a drained batch's buffer, emptied, kept as the
//     next take's spare (so recording after a take does not allocate);
//   copy_frees(): the list as it is, copied (a read);
//   pending_free_count(): its length;
//   count_applied(): one entry applied by a drain, counted by the thread
//     that applied it (combat_row_free_counts' "applied_main" /
//     "applied_off_main", the same thread rule as "recorded_off_main").
void take_frees(std::vector<PendingFree>& out);
void requeue_frees(const std::vector<PendingFree>& batch, std::size_t from);
void recycle_frees(std::vector<PendingFree>& buf);
std::vector<PendingFree> copy_frees();
std::size_t pending_free_count();
void count_applied() noexcept;

// Registers NativeBase and the bindings over it and the pending-free list
// (handle_of, native_*, combat_pending_free_count, combat_row_free_counts)
// on the module; the list's recording, reading and draining bindings are
// combat_drain.h's. Called once from host_bindings.cc's module init.
void install(pybind11::module_& m);

}  // namespace dauntless::host::native_base
