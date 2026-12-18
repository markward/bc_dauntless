# Native App layer Stage 7e — row lifetime without `weakref.finalize`

**Status:** built 2026-11-18 (Outcome §6), review fixes a8d708976 (M1 bind ordering, M2 handle validation raises ValueError, M6 None for an out-of-range handle) and the final-review docs commit; the golden A/B, the launch-tier tests and the Release GC census are owed at the end of 7e. Design 2026-11-18. Branch `ws/native-app-stage7e-row-tokens`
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

## 6. Outcome (2026-11-18)

Built on `ws/native-app-stage7e-row-tokens`: `0b55b24de` (free-event pins and
the per-row tracked-object census), `6ac9965c3` (row tokens), `2cf0533de`
(review fixes: no lost batch, a second init keeps its row, no realloc),
`50dce822b` (one native row object table).

- **Tokens.** Every row's object holds a native `RowToken` in its `__dict__`
  (`native_combat.ROW_TOKEN`; an ObjectClass's carries its transform slot
  too). Its dealloc records the free in a native list and runs no Python;
  the drain applies it. No `weakref.finalize` remains on a row.
- **Table.** `native_combat._registry` and aitree's `RowEntry` table are gone.
  ONE native table (`rowobj::`, `native/src/host/combat_write_apply.h`) holds
  a no-callback weakref a row: `row_object(h)` / `row_objects()` in Python,
  `combat_row_object` on a hot path, an inline in C++.
- **Measured** by `tests/unit/test_native_row_cost_census.py` (CPython 3.11,
  Debug), tracked objects a row beyond the object: Object 5 -> 1, Subsystem
  4 -> 1, AiNode 5 -> 1, Condition 5 -> 1 (the condition's id-registry weak
  entry, +3, is excluded: E2M0's lookup, not the row).
- **Deviations from §2.** `combat_register` still returns an int; the token
  and the table entry come from one `combat_row_token(h, xi, xg, obj)` call
  (`combat_row_bind` for an ObjectClass, whose token exists from
  construction). Against PRE-7e code (016ac4b40) that is +2 host calls per Object
  row (`combat_row_token(-1, slot)` at construction, plus `combat_row_bind`),
  +1 per Subsystem, Set, Ammo or Property row, and +-0 per AI row
  (`aitree_bind_row` folded in; the host-call pin in
  `test_ai_tree_construction_calls.py` was adapted and its digest recomputed
  from the old code). The table follows the mirror: a row freed behind its
  object's back names nothing at once (the old `_registry` kept answering).
- **Hazards, documented not guarded:** rebinding `__dict__` or deleting the
  token frees the row there (guarded by test); `copy.copy` of a non-AI row
  object shares the token, `copy.deepcopy` raises TypeError.
- **Owed:** golden A/B and native AI A/B (byte-identical expected: no free
  order and no handle value moved), the launch-tier tests Tasks 2-3 edited,
  and the Release GC census + spike re-capture (stage-7 end).
