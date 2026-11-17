# Native App layer Stage 6a (AI-tick dips) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the three causes of the `gl.ai` frame dips at 128 ships (SIG-243) without changing game behaviour.

**Architecture:** Three independent Python changes: a boot prewarm of the stock combat AI scripts (`engine/host_loop.py`), cheaper AI row registration (`engine/appc/native_combat.py`), and a GC refreeze piggybacked on automatic full passes (`engine/core/gc_freeze.py`, a counter in `engine/appc/ai_driver.py`). No C++ change unless Task 2's optional step finds `aitree_kind_of` type-pure (then no C++ change either: it only memoises the call).

**Tech Stack:** CPython 3.11 embedded, pytest, the SDK loader (`tools/mission_harness.py` / `tests/conftest.py`), `tests/helpers/sdk_ai_world.py`.

**Spec:** `docs/superpowers/specs/2026-11-17-native-app-stage6a-ai-dips-design.md`

## Global Constraints

- Binding rules: `scratchpad/rules-stage6.md` (session scratchpad) — never launch the game or any launch-test file; banned git commands; explicit-path staging; `git commit -F`; build only `cmake --build build -j 6`.
- No golden or A/B expectation may move; no event-type number may move; SDK condition `__del__` timing may not move.
- Appc contract: no switch or per-call gate honouring a Python override of an App method.
- Label constraints SDK-forced / our design / platform in comments where a rule is non-obvious.
- Tasks 1-3 touch disjoint files and run in parallel in one worktree: stage only your own paths; if `git commit` hits `index.lock`, wait 5 s and retry.

## Review Focus

1. A prewarmed module that allocates an event type at import (directly or via a module-level import) — must be excluded; Task 1 test 1 pins it.
2. A test that swaps `native_combat._h` for a new object (or `None`) after `available()` was memoised — must re-evaluate; Task 2 tests.
3. A replaced AI tree that is cyclic garbage — Task 3 must stop BLOCKED, not freeze it.
4. A load request pending (Quick Battle End mid-frame) when a refreeze would fire — must not refreeze; Task 3 test.
5. Mod / campaign AI not on the prewarm list — still imports lazily exactly as before (no error, no behaviour change).

---

### Task 1: Prewarm the stock combat AI scripts at boot

**Files:**
- Modify: `engine/host_loop.py` (`_PREWARM_SDK_MODULES`, ~line 4335, and its comment)
- Test: `tests/unit/test_sdk_module_prewarm.py` (extend) and/or a new `tests/unit/test_ai_script_prewarm.py`

**Interfaces:**
- Consumes: `_prewarm_sdk_modules()` (unchanged mechanism), recon list in `s6/recon/r1-imports.md` §1 (scratchpad).
- Produces: `_PREWARM_SDK_MODULES` extended; nothing else depends on it.

- [ ] **Step 1: Write the failing tests** (real stock loader as `tests/conftest.py` installs it; no mission, no host):
  - `test_prewarm_does_not_allocate_event_types`: record `App._next_event_type_id`, call `host_loop._prewarm_sdk_modules()` after evicting the listed modules from `sys.modules` (restore afterwards), assert the counter is unchanged.
  - `test_prewarm_covers_stock_combat_compounds`: after the prewarm, for each of `AI.Compound.BasicAttack`, `FedAttack`, `NonFedAttack`, `CloakAttackWrapper`, `CloakAttack`, `StarbaseAttack`, build the compound for one ship with `tests/helpers/sdk_ai_world.py` and run its BuilderAI activation; assert the set of SDK modules newly added to `sys.modules` is a subset of the documented exclusions (`AI.PlainAI.Warp`, `Conditions.ConditionPulseReady`, and the modules that import `Warp` at module level).
  - `test_prewarm_names_are_stock_modules`: every name in `_PREWARM_SDK_MODULES` is in the stock manifest / resolves through the stock finder.
- [ ] **Step 2: Run them**: `uv run pytest <your test files> -p no:cacheprovider` — expect the coverage test to FAIL (list is only `("Effects",)`).
- [ ] **Step 3: Extend `_PREWARM_SDK_MODULES`** in dependency order (Preprocessors, BaseAI, PlainAI, Conditions, Parts, Compounds), excluding every event-type allocator found; update the comment (cause, SIG-243, the exclusion rule and why: `reset_sdk_globals` resets `_next_event_type_id` to 1200).
- [ ] **Step 4: Run** the new tests + `tests/unit/test_sdk_module_prewarm.py` + tree guards (`tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`) — all PASS. Report the measured prewarm wall time (a `time.perf_counter` print in a scratch run, not an assert).
- [ ] **Step 5: Commit** your paths only.

### Task 2: Cheaper AI row registration

**Files:**
- Modify: `engine/appc/native_combat.py` (`available` ~339, `_owned_fields_of` ~1249, `_push_extras` / `_flags` ~4877, `register` ~4372-4440)
- Test: new `tests/unit/test_ai_tree_construction_calls.py`; existing `tests/unit/test_ai_node_rows.py`, `test_ai_node_mirror_pushes.py`, `test_ai_node_owned_fields.py`, `test_builder_ai_activation.py`, `test_ai_sdk_scripts_differential.py`, `test_ai_dispatch_cache.py`, `test_ai_primitives.py`, `test_ai_walk_core.py`, `test_native_configure.py`, `test_native_fast_push.py`, `test_native_part_slots.py` (check each against the launch list before running).

**Interfaces:**
- Produces: `available()` same signature and results; `_owned_fields_of(cls)` same return value.

- [ ] **Step 1: Write the pinning test FIRST, on the unchanged code**: build one stock `AI.Compound.FedAttack` tree (and run its BuilderAI activation) through `sdk_ai_world` with `native_combat._h` wrapped in a recorder that logs every call name and args (handles normalised); assert the recorded sequence equals a fixture you record now from the unchanged code (store it in the test as data, compact: names + counts, plus the full ordered sequence for one AiNode and one Condition). It must PASS on the base commit — run it and say so in your report.
- [ ] **Step 2: Write failing tests**: `available()` returns the memoised verdict without probing (count `hasattr`-equivalent attribute reads on a fake `_h`); swapping `nc._h` to a new object lacking one binding re-evaluates to False; swapping to `None` gives False; `_owned_fields_of(cls)` called twice returns the same cached object.
- [ ] **Step 3: Implement** (spec §3.2 items 1-3): identity-keyed memo for `available()`; per-class cache for `_owned_fields_of`; AiNode/Condition first in `_push_extras` / `_flags` with kind ints resolved once. Item 4: read `native/src/host/aitree.cc` `aitree_kind_of`; memoise per type ONLY if it is a pure function of the type, and say which in your report.
- [ ] **Step 4: Run** all listed tests + tree guards — PASS, the Step 1 pin unchanged. Report a scratch microbench (not committed; script in the session scratchpad `s6/`, run with the worktree as cwd): time to build one FedAttack tree and 10,000 `available()` calls, before and after.
- [ ] **Step 5: Commit** your paths only.

### Task 3: Refreeze after an automatic full GC pass

**Files:**
- Modify: `engine/core/gc_freeze.py`, `engine/appc/ai_driver.py` (`_activate_builder`: bump a growth counter), `docs/reference/architecture/test-suite-memory.md` (§ GC freeze)
- Test: `tests/unit/test_gc_freeze.py` (extend) and a new `tests/unit/test_ai_tree_refcount_free.py`

**Interfaces:**
- Produces: `gc_freeze.note_growth()` (called by `_activate_builder`); `arm()` / `disarm()` / `thaw()` / `service()` keep their signatures.

- [ ] **Step 1: The precondition test FIRST** (`test_ai_tree_refcount_free.py`): with `gc.disable()` (re-enabled in `finally`), build a stock `FedAttack` tree for one ship via `sdk_ai_world`, run its BuilderAI activation for a few ticks (`ai_driver.tick_ai`) so its subtrees and condition scripts exist, take weakrefs to the root, to every node and to every SDK condition script instance, then `ship.SetAI(<a fresh trivial AI>)` (and separately `ClearAI()`), drop local references, and assert every weakref is dead WITHOUT any `gc.collect()`. **If it fails** (anything survives only via a cycle): STOP, do not implement the refreeze, report BLOCKED with the surviving types and the cycle (use `gc.get_referrers` in a scratch probe).
- [ ] **Step 2: Failing gc_freeze tests** (spec §3.3 list): refreeze happens on the `service()` after an automatic gen-2 pass when frozen + growth noted + no request pending + `gc.get_count()[2] == 0`, and does no gen-2 pass itself; no refreeze without growth, after `thaw()`, while a request is pending, or after only a gen-1 pass; the module's own `gc.collect` does not count; a cycle made after the refreeze still collects and its `weakref.finalize` fires; `thaw()` / `disarm()` remove the callback (`gc.callbacks` restored). Simulate the automatic pass by invoking the registered callback with `("stop", {"generation": 2, ...})` or a real `gc.collect(2)` made outside the module.
- [ ] **Step 3: Implement** in `gc_freeze.py` (callback sets a flag only; never freezes inside the callback), `note_growth()`, and the `_activate_builder` call; update the module docstring's mid-mission contract and `test-suite-memory.md`.
- [ ] **Step 4: Run** `tests/unit/test_gc_freeze.py`, the new file, `tests/unit/test_builder_ai_activation.py`, and tree guards — PASS.
- [ ] **Step 5: Commit** your paths only.

### Final (controller)

Whole-branch review; programme spec item 6 status line; CLAUDE.md only if a row needs it; then ask Mark for the A/B + Release re-capture launches.
