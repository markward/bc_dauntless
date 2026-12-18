# SDK lifetime fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop event-type numbers being issued twice, and release a replaced AI tree at `SetAI` / `ClearAI` as BC does.

**Architecture:** Task 1 deletes the mission-start counter reset and makes the allocator skip fixed ints (`App.py`, `engine/host_loop.py`). Task 2 adds `ai_teardown.release_tree` and calls it from `ShipClass.SetAI` / `ClearAI` (`engine/appc/ai_teardown.py`, `engine/appc/ships.py`). Disjoint files: the tasks run in parallel.

**Tech Stack:** CPython 3.11, pytest, `tests/helpers/sdk_ai_world.py`.

**Spec:** `docs/superpowers/specs/2026-11-17-sdk-lifetime-fixes-design.md`

## Global Constraints

- Binding rules: `scratchpad/rules-stage6b.md` (session scratchpad): no launches, no launch-list tests, banned git, explicit-path staging, `git commit -F`.
- Task 1 may not move any golden / A/B expectation. Task 2's expected moves are reported, never re-recorded by an implementer.
- Never baseline, skip or xfail a test; a launch-list test that needs editing is edited and NOT run (the controller runs it in the launch batch).
- Two implementers share the worktree: stage only your own paths; on `index.lock`, wait 5 s and retry.

## Review Focus

1. A Dauntless fixed event int reached by the counter in a long session (Task 1 skip).
2. `ClearAI(0, pOldAI)` (fleet override graft) — the old tree must survive and be reinstallable (Task 2).
3. `SetAI(same_tree)` — must not release the tree it installs.
4. A shared condition used by two trees — releasing one tree must not break the other's handlers.
5. The death path after Task 2 — `tear_down` and `release_tree` must not double-release.

---

### Task 1: Event-type counter never resets

**Files:** `App.py` (allocator ~1079-1095), `engine/host_loop.py` (`reset_sdk_globals` ~4512 and its docstring), `tests/host/test_mission_session.py` (~45: edit only, do not run), new `tests/unit/test_event_type_counter_survives_swap.py`.

- [ ] **Step 1:** Write failing tests (non-launch): calling `host_loop.reset_sdk_globals()` (or the narrowest function that contains the reset; avoid booting anything) leaves `App._next_event_type_id` where it was; a module-level-style allocation made before it is never re-issued after it; the allocator never returns any of Dauntless's fixed event ints (set the counter just below each one and allocate across it). Confirm the fixed set from `App.py` / `engine/appc/constants*` (recon names `0x1000`, `0x1400`, `0x5E01`-`0x5E03`; find any others).
- [ ] **Step 2:** Run them: FAIL.
- [ ] **Step 3:** Delete the reset; keep the 1200 start; add the skip; fix the docstring; update `tests/host/test_mission_session.py`'s 1200 assertion to the new contract (not run here). Check `tests/conftest.py`'s per-test reset still isolates tests.
- [ ] **Step 4:** Run the new file + `tests/unit/test_ai_script_prewarm.py`, `tests/unit/test_sdk_module_prewarm.py`, any non-launch test that greps for `_next_event_type_id` / `GetNextEventType` (check the launch list), tree guards. PASS.
- [ ] **Step 5:** Commit.

### Task 2: Release a replaced AI tree

**Files:** `engine/appc/ai_teardown.py`, `engine/appc/ships.py` (`SetAI`, `ClearAI`, `_deactivate_ai_tree`), new `tests/unit/test_ai_tree_release_on_replace.py`.

- [ ] **Step 1:** Write failing tests (non-launch; build trees via `tests/helpers/sdk_ai_world.py` as the recon probe does: `s6/recon2/probe/`): with cyclic GC disabled, after `SetAI(new)` the old stock FedAttack tree's nodes and SDK condition scripts are dead by refcount (allow only what the recon found alive in every arm, and name it); the `Conditions.ConditionIncomingTorps.g_dInternalInstances` entry is released at once; same for `ClearAI()` and `SetAI(None)`; `ClearAI(0, old)` leaves `old` fully alive and reinstallable with `SetAI(old)` (it runs); `SetAI(current)` releases nothing; `ET_AI_DONE` still posts and LostFocus still runs with scripts attached; a ship's death after a swap does not double-release. Use the recon's sketches (`r-torps-leak.md` §tests).
- [ ] **Step 2:** Run them: FAIL (the refcount ones).
- [ ] **Step 3:** Implement `release_tree(root)` (split from `tear_down`; also clears `_preprocess_arity_cache_keep` / `_evalfn_cache_keep` and removes the tree's handlers from shared conditions) and call it per spec §2 order. Make `tear_down` use it so the death path also clears the memo keeps.
- [ ] **Step 4:** Run the new file + the recon's list of existing non-launch AI tests (verify each against the launch list; `tests/unit/test_ai_walk_differential.py` only with `-k "not k1_gameloop and not sdk_dumb_fire"`), tree guards. PASS. List, in the report, the launch tests and golden scenes you expect to move and why.
- [ ] **Step 5:** Commit.

### Final (controller)

Whole-branch review; launch batch with Mark's consent: the edited launch files, `test_k1_gameloop_ai_trees`, `test_presentation_rng_falsifier`, golden A/B against `2e3610454`; show Mark every moved scene before any re-record.
