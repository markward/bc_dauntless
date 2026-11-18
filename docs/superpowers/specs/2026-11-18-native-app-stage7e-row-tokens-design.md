# Native App layer Stage 7e — row lifetime without `weakref.finalize`

**Status:** design, 2026-11-18. Branch `ws/native-app-stage7e-row-tokens`
off the Stage 7a tip. Order: 7a → **7e** → 7b/7c → 7d (ruling 2026-11-18:
7e pays more than 7d; stage 9's batched row init builds on it). Recon:
session scratchpad `s7/recon-next/r-7de.md` §7e (probes `probe_finalize.py`,
`probe_proxy.py`).

## 1. Why

Every mirror row is freed by a Python `weakref.finalize`
(`native_combat._register_row`; `objects.py` ~138-158 for ObjectClass, which
also frees its transform slot). Each row costs **4-5 GC-tracked objects**
(`finalize`, `_Info`, its weakref, the `_registry` `KeyedRef`, plus the
ObjectClass args tuple); AI rows add a second weakref in aitree's native row
table. Measured: ≈ 16.5k finalize sets and ≈ 80k weakrefs at 128 ships
(SIG-246) — ≈ 35% of an AI tree's tracked objects; derived ≈ 66k fewer
tracked objects (≈ 18% of the unfrozen heap) if each row costs one. The free
path runs Python (`finalize.__call__` → `defer_free` → deque append) inside
whatever allocation triggers a GC — the last Python on the row-free path
(frees are already only *applied* at the main-thread drain since the
kernels-off-the-lock work, R2).

## 2. Design (option 1; our design)

**2.1 `RowToken`.** `combat_register` returns a non-GC C object (handle; for
an ObjectClass also its transform slot `(xi, xg)`). Python stores it in the
object's `__dict__` (name chosen in Task 2; `_nslot` stays the int every
reader uses). Its `tp_dealloc` appends the handle (and slot) to a C++
pending-free list: no Python, no allocation. `drain()` takes that list and
applies each free as `_apply_free` does today (store free, part-cache
forget, `combat_unregister`). Both `weakref.finalize` sites and
`_xform_finalizer` go. The 7a deferred-registration path creates the token
at construction with handle −1 and sets the handle at registration (one
token, not two finalizers).

**2.2 One native weak table.** A single native handle → weakref table (no
callback) for every row kind replaces `native_combat._registry`
(WeakValueDictionary) and aitree's `RowEntry` table; its ≈ 15 readers
(OwnedRef reads, `_members`, WARP_ROW, audit, `forget_rows`, pins) go
through it. Precedent: `_event_tables` (`event_bus.cc` ~170-237).

**2.3 Invariants.** A row lives exactly as long as its Python object's
`__dict__` (SDK-visible: C++-owned fields live only in the row, so a row
must never die while a script can still read the object). Pickling and
`_row_state` skip the token (AI rows' `__reduce_ex__` already drop `_nslot`
and keeps). Freed only at the drain, main thread, outside a kernel session.

## 3. Rejected

`__del__` on the row base classes (Python on the free path; a mod subclass
that does not chain leaks); a C base class for every row class (largest
blast radius, layout conflicts); explicit release at delete points
(SDK-visible); one finalizer per tree (unsound: grafted/shared nodes); a
borrowed handle table (unsafe during weakref callbacks).

## 4. Risks

Free order can change (LIFO free list in `mirror.cc` ~1017-1040), so later
rows get different handle values: invisible unless something orders by
handle — the golden A/B must stay identical. A rebound `__dict__` or a
`del` of the token frees early (none in the engine; guard test).

## 5. Verification

Non-launch: a tracked-objects-per-row census test (target ≤ 1 beyond the
object for Object, Subsystem, AiNode, Condition), the token guard, and free
events for refcount death, cycle death, frozen-then-thaw (6b), `forget_rows`,
`register` raising mid-init, and a GC free on another thread
(`test_native_off_lock_stress.py`'s intent). Launch (Mark's consent): golden
A/B and native AI A/B identical; Release GC census + spike re-capture
(`combat_stress` 128) against the 7e base: tracked objects, gen-2 pass ms,
engagement-cluster dips → new SIG.
