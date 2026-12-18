# Native App Stage 4c (fixes) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Type version tags that work on Python 3.11-3.14+, and native combat that frees ships without a reset; the 4a test-order failure's root fixed.

**Architecture:** One `type_tag()` helper with a runtime self-probe replaces every flag-based tag read. A RED retention test plus a refcount-gap bisect finds and fixes the real holders.

**Tech Stack:** C++ (`native/src/host`), CPython C API, Python engine, pytest, ctest.

**Spec:** `docs/superpowers/specs/2026-11-15-native-app-stage4c-fixes-design.md`. **Recon:** `.superpowers/sdd/2026-11-15-native-app-stage4c-fixes/recon/report.md`.

## Global Constraints
- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-4c-fixes`, branch `ws/native-app-stage4c-fixes`; never touch another worktree.
- Never launch the game, headless included (no `./build/dauntless`, `tools/golden_ab.py`, headless missions, perf runs, `tests/host`).
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Explicit paths; `git commit -F <file>`; messages end `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Temporary mutation by cp/restore/diff.
- Build `cmake --build build -j 6 --target dauntless _dauntless_host` (+ gtest target when C++ tests change); never reconfigure; never bare `-j`.
- Focused test files only + tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate, an empty file list, `uv run --active`. Don't run Python from the session scratchpad root.
- No golden or A/B expectation moves (BLOCKED). Never baseline or skip a failing test.
- A leak found in game code: fix it in `engine.host_loop.reset_mission_state` (both the swap and the per-test reset call it), and say so in the report.
- Label constraints SDK-forced / our design / platform.

## Review Focus
1. A class modified past CPython 3.13's per-class tag budget: caches miss, results stay exact.
2. The probe failing: every tag read returns 0; every cache misses; results exact.
3. A ship still referenced by a test after its scene ends must stay alive (Fix 2 frees only unreferenced ships).
4. The motion differential without its reset workaround still compares the same scenes.
5. The order-failure regression reproduces in ONE process (the failing order), not only in isolation.

---

### Task 1: `type_tag()` helper and every tag reader on it
**Files:** `native/src/host/instance_dict.h` (helper + probe), `native/src/host/host_bindings.cc` (`k0_type_tag` body; proxnear `fast_radius` inline flag test; any other reader found by grep `tp_version_tag|VALID_VERSION_TAG` in `native/src/host`), `native/src/host/method_getters.cc` (`valid_tag`); a binding `_dauntless_host.type_tag_probe()` returning the probe verdict and `type_tag_of(cls)` for tests; test `tests/unit/test_type_tag.py` (+ gtest if C++ tests fit better).
- [ ] Failing tests: a fresh heap class gets a nonzero tag; `setattr` on it and on its base each change its tag; a forced probe failure (test-only switch) makes every tag 0 and the K0/proxnear/method-getter caches still give exact results; `k0_type_tag` and proxnear agree with `type_tag`.
- [ ] Implement per spec §1 (3.12+ `PyUnstable_Type_AssignVersionTag`; 3.11 flag path).
- [ ] Build; run the new test, `tests/unit/test_c_getters.py`, `tests/unit/test_stage4b_*.py`, the K0 and proxnear test files (grep `k0_|proxnear|near_objects`), ctest `-R combat_`, tree guards → commit `fix(stage4c): one type-version-tag helper for Python 3.11-3.14+`.

### Task 2: native combat frees ships without a reset
**Files:** `engine/appc/native_combat.py` (and whatever the bisect names, possibly C++ statics), the 3c motion differential's `_free_last_scene` (find it: grep `_free_last_scene` in tests/), new `tests/unit/test_native_combat_frees_ships.py`.
- [ ] RED: spec §2 test (weakrefs dead without `nc.reset`), plus Review Focus 3 (a ship the test still holds stays alive and readable).
- [ ] Bisect with the refcount-gap method; record each candidate and verdict in the report.
- [ ] Fix the holder(s) (e.g. iids pins held by `weakref.ref`); then replace `_free_last_scene`'s workaround with assertions that the scene's ships are freed.
- [ ] Run the new test, the 3c motion differential, `tests/integration/test_quickbattle_end_frees_battle.py`, the K2/K3/beam feed test files (grep `_iids_`), `tests/integration/test_native_ai_ab.py`, ctest `-R combat_`, tree guards → commit `fix(stage4c): native combat frees ships without a reset`.

### Task 3: the 4a order failure's root
**Files:** whatever holds the surviving AI (likely `engine/host_loop.py` `reset_mission_state`, an SDK-module state reset, or a test helper); `tests/unit/test_stage4a_getter_differential.py` (hermetic); a regression test reproducing the order in one process (`tests/unit/test_ai_freed_after_scene.py` or similar).
- [ ] Reproduce: run `tests/unit/test_native_motion_driver.py` then the failing case in one process (`uv run pytest <motion_driver file> "tests/unit/test_stage4a_getter_differential.py::test_stock_scene_objects_agree[motion_branches]"`); referrer BFS from a surviving AI node; record the chain.
- [ ] RED regression test in one process; fix the root (game leak → `reset_mission_state`; test-only → test helpers); then make the 4a test hermetic per spec §3.
- [ ] Run the regression test, the two orders that failed, `tests/integration/test_native_k3_differential.py` + the 4a differential together, any test of `reset_mission_state` (grep), tree guards → commit `fix(stage4c): <root> no longer outlives a scene; 4a differential hermetic`.

### Task 4: deleted sets' ships freed across a mission swap (added 2026-11-15; Task 3 finding)
**Files:** the swap paths (`engine/core/mission_change.py`, `engine.host_loop.reset_mission_state`, the set-deletion path), `engine/core/ids.py` (id registry release), `ship_lifecycle`; test `tests/unit/test_ships_freed_on_mission_swap.py`.
- [ ] RED: after a campaign-shaped `mission_change.change()` and after a dev-swap-shaped `reset_mission_state`, every ship of a deleted set is freed (weakref dead), its id no longer resolves (`GetObjectByID` → None), and it is not in `ship_lifecycle._live`; the carried-over player in the persistent "warp" set and the bridge set's objects are untouched and still resolve.
- [ ] Fix where the deletion happens (one path both swaps use, if possible); no blanket rule beyond "an object deleted with its set is released as `DeleteObjectFromSet` would".
- [ ] Run the new test, every mission_change / reset_mission_state / ship_lifecycle / id-registry test file (grep), `tests/integration/test_quickbattle_end_frees_battle.py`, the campaign warp-transition and in-process mission integration files, tree guards → commit `fix(stage4c): a mission swap releases the deleted sets' ships`.
