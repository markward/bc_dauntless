# Stage 7e (row tokens) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Free every mirror row without `weakref.finalize`: a non-GC native `RowToken` in the object's `__dict__` plus one native handle → object weak table.

**Architecture:** Task 1 pins today's free events and the per-row tracked-object cost (the census test starts red). Task 2 adds the token and moves the free record into C++. Task 3 replaces `_registry` and aitree's row table with one native weak table. Task 4 docs.

**Tech Stack:** C++ (CPython C API type in `native/src/host`), Python 3.11, pytest.

**Spec:** `docs/superpowers/specs/2026-11-18-native-app-stage7e-row-tokens-design.md`. Recon: `s7/recon-next/r-7de.md` §7e (session scratchpad; copied beside the ledger).

## Global Constraints

- Rules: session scratchpad `rules-stage7.md`; build only `cmake --build build -j 6 --target dauntless _dauntless_host`.
- Commit trailers (exactly): `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` / `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- A row lives exactly as long as its Python object's `__dict__`; frees applied only at the drain (main thread, outside a kernel session).
- Standing consent (Mark 2026-11-18): end-of-sub-stage headless golden A/B + own launch-tier tests; a moved scene stops and goes to Mark.

## Review Focus

1. A row freed while its object is still reachable (dict rebind, `del` of the token, pickling round trip).
2. A token dealloc on a non-main thread (GC triggered there) — recorded, applied only at the drain.
3. The 7a deferred-registration path (token created at construction with handle −1).
4. Handle reuse order after the change (LIFO free list) — golden A/B must not move.
5. AiNode/Condition rows: the aitree row table merge — the walk's handle → object lookups unchanged.

---

### Task 1: Pin today's free events and per-row cost (S)
New non-launch tests: tracked-objects-per-row census (target ≤ 1 beyond the object for Object, Subsystem, AiNode, Condition — red today at ~5); free events for refcount death, cycle death, frozen-then-thaw, `forget_rows`, `register` raising mid-init, a GC-triggered free on another thread (recorded, applied at drain); token-guard tests written but expected-red until Task 2 (mark which). Commit.

### Task 2: `RowToken` + native pending-free list (M)
Non-GC C type; `tp_dealloc` appends `(handle[, xi, xg])` to a C++ pending list (no Python, no allocation in dealloc); `drain()` takes the native list and applies frees as `_apply_free` does (store free, part-cache forget, `combat_unregister`). Registration installs the token; ObjectClass's transform slot rides in it; delete both `weakref.finalize` sites and `_xform_finalizer`; the 7a deferred path creates the token at construction (handle −1) and sets it at registration; `_row_state` / `__reduce_ex__` skip it. Census test green for Object/Subsystem; guard tests green. Build; focused runs (recon §7e.3 non-launch list). Commit.

### Task 3: One native weak table (M)
Native handle → weakref table (all kinds, no callback) replacing `native_combat._registry` and aitree's `RowEntry` table; rewrite its ≈ 15 readers; `forget_rows` clears it. Census green for AiNode/Condition. Build; focused runs incl. `test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire"`. Commit.

### Task 4: Docs (S)
`native_combat` docstring, `objects.py` lifetime comment, lock-map §2.2, `gc_freeze` docstring, programme item 7, spec Outcome.

### End of 7e (controller)
Golden A/B (standing consent) + own launch-tier tests (`test_native_off_lock_stress.py`, `test_quickbattle_end_frees_battle.py`, `test_host_frame_sim.py`, `test_native_combat_frees_ships.py` if launch-listed). GC census + perf deferred to end of stage 7.
