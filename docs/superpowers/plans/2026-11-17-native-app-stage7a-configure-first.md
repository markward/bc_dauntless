# Stage 7a (configure first) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Configure the native mirror before the first mission load everywhere, then delete the pre-configure storage model.

**Architecture:** Task 1 moves `configure()` early (behaviour change, A/B'd alone). Tasks 2-4 delete the second storage model in layers: Python core (D1 deferred registration, `reset()` keeps the mirror live), Python readers and kernel entries, C++ arms. Task 5 sweeps tests, oracles and docs. Task 6 is the approved cleanup.

**Tech Stack:** Python 3.11, C++ (pybind11), pytest.

**Spec:** `docs/superpowers/specs/2026-11-17-native-app-stage7a-configure-first-design.md`. Recon with every site and file:line: session scratchpad `s7/recon/r-7a.md` (§1-§5).

## Global Constraints

- Rules: session scratchpad `rules-stage7.md` (no launches, no launch-list tests, banned git, explicit staging, `git commit -F`, `cmake --build build -j 6` only).
- Commit trailer lines (exactly): `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- Invariant after Task 2: an object has `_nslot` only when its row is pushed.
- Never baseline/skip/xfail; a launch-list test that needs editing is edited, not run.
- Appc contract: no gate honouring a Python override of an App method.

## Review Focus

1. Objects created between `import App` and `configure()` (the two singletons, anything Foundation plugins build) — deferred and registered Sets-first.
2. A test that unconfigures (`_unconfigure`) and then builds objects — must not leave half-registered rows for the next test.
3. `forget_rows` / `hand_back_owned` (save/load, test isolation) after `resync` is gone.
4. A kernel entry reached before configure — must raise loudly, never silently run Python.
5. C++ getters on a row-less object — dict path still answered correctly.

---

### Task 1: Configure before the first load

**Files:** `tools/mission_harness.py` (`setup_sdk`) or each entry point; `engine/host_loop.py` (`run`, after `_setup_sdk`); `tools/gameloop_harness.py`; test helpers `tests/helpers/{k1_fight,posed_fight,motion_fight,native_ai_ab,subsystems_scene}.py` (configure before `headless_mission.load`; fix `posed_fight`'s comment). New non-launch tests: an AST order guard (`configure` precedes `loader.load` / `load_quickbattle` in `host_loop.run`); `setup_sdk()` leaves `nc._enabled` true; `configure()` works in a bare process after `import App` with no game.
- [ ] Failing tests → implement → run new tests + tree guards → commit. Report which entry points changed and why that placement. The controller runs the golden A/B (launch).

### Task 2: One storage model in Python (D1 + reset semantics)

**Files:** `engine/appc/native_combat.py` (pending registration two-pass Sets-first; deferred Object row finalizer with `engine/appc/objects.py`; `configure()` always pushes globals/rigs/player; `reset()` keeps the mirror live; test-only `_unconfigure`; delete `resync` and every descriptor/push `_enabled` arm, `OwnedRef._hand_back`'s arm, `_off_row`'s mirror-off arm); `rowless.forget_row` rewritten onto the pending path. Tests: "`_nslot` ⇒ pushed" for the two import-time singletons across `configure()`; pending objects get rows Sets-first with refs resolved; `configure()` after `combat_clear` re-pushes globals; rewrite/delete the explicit `_enabled=False` tests and the named pre-configure tests (recon §2.4) — keep their intent where it still exists.
- [ ] Failing tests → implement → focused runs (recon §5 Task 2 list, non-launch only) + tree guards → commit.

### Task 3: Kernel entries and external readers

**Files:** `native_combat.py` (`fire_control_native`, `_require_live`, `_feed_ready`, the four damage arms → a loud `_configured` assert or nothing); `sensor_detection.py`, `sensor_occlusion.py`, `float_range_watcher.py`, `projectiles.py`, `native_motion.py`, `native_subsystems.py`, `nebula_runtime.py`, `radiation.py`, `native_render_feed.py` (`_live()`). Tests per recon §5 Task 3 (non-launch), including one that a kernel entry before configure raises.
- [ ] Failing tests → implement → focused runs + tree guards → commit.

### Task 4: C++ pre-configure arms

**Files:** `native/src/host/getters_owned.cc`, `method_getters.{h,cc}`, `aitree.{h,cc}`, `host_bindings.cc`, `getters_rows.cc` (comment). Build `cmake --build build -j 6 --target dauntless _dauntless_host`. Tests per recon §5 Task 4 (non-launch) + `test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire"`.
- [ ] Failing tests where behaviour is observable → implement → build → focused runs → commit.

### Task 5: Tests, oracles, docs

Sweep the reset-and-stay-off fixture files (recon `reset_scan.tsv`) with focused non-launch runs; retire oracles 7a would otherwise force porting (spec §2.7: record vectors, show they catch the same mutations, delete); update the `native_combat` module docstring, CLAUDE.md's rows that describe pre-configure / go-live / resync behaviour (Owned fields, Native combat mirror, Native AI tree engine — update for 7a's changes only; release/0.4's CLAUDE.md is otherwise current: the removed switches are already gone from it, and `main`'s mentions are correct for `main`; keep within each row's 1200-char budget), 3e spec §6 status, programme spec item 7.
- [ ] Implement → focused runs + tree guards → commit.

### Task 6: Cleanup (independent; may run in parallel with Task 1)

Delete `PythonTransformStore` (`engine/appc/transform_store.py`; conformance tests in `test_transform_store_conformance.py`, `test_torpedo_scan_conformance.py`, `test_transform_within_radius.py`, `test_transform_sweep_candidates.py` keep concrete-value assertions on the native store; record vectors where a case only compared backends) and the opt-in engine avoidance scan (`ai_optimized.py` ~1036-1074 + `_replace_avoid_obstacles` / `_engine_avoidance_class` if only it uses them; `test_avoid_obstacles_engine_node.py`, the direct registration in `test_avoid_cadence_still_clears.py` (launch-list? check), `perf-cadences-and-latency.md` section).
- [ ] Implement → focused non-launch runs + tree guards → commit.

### Final (controller)

Whole-branch review; launch batch (Mark's consent): spec §4 list + first-load timing A/B; merge gate; Mark's live check.
