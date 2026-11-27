# C runtime phase 1 clean-up Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Delete dead and test-only Python from `engine/`, count the row-less sensor path, and make the target-menu child walk linear, with no stock-game behaviour change.

**Architecture:** Four independent tasks on one branch. Deletions take their tests and docs with them; test-only references move to `tests/helpers/` frozen; the target menu memoises its projection.

**Tech Stack:** Python 3.11, pytest, the `_dauntless_host` extension (no C++ change in this plan).

**Spec:** `docs/superpowers/specs/2026-11-21-c-runtime-phase1-cleanup-design.md` (rulings R1-R5 bind). Verified inventory with every file:line: `/private/tmp/claude-501/-Users-mward-Documents-Projects-bc-dauntless/1785df3c-066c-47ac-8676-61b2cc84ef4c/scratchpad/cleanup/inventory.md` — read the row for your task.

## Global Constraints

- Branch `ws/native-cleanup`, worktree `.claude/worktrees/native-app-stage0`. Commit with `git commit -F <file>`, explicit pathspecs only; trailers `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`.
- Run ONLY the focused test files you touch or that import what you change, by literal path (never an empty file list, never a directory such as `tests/unit`), plus `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`. Never run `scripts/gate_full.sh` / `scripts/gate_merge.sh`. `tests/unit/test_gate_tiers.py` may fail ONLY on stale entries for tests this task deleted (R5); report them, do not edit `tests/gate_tiers/*.txt`.
- `uv run pytest ...`; never `uv run --active`. No build is needed (no C++ change); if a test needs the extension, the worktree's `build/` is current.
- No golden, vector or fixture re-record. A test that compared against moved code must keep comparing (import from `tests/helpers/`).
- Every docstring, comment and doc that names deleted or moved code is updated in the same task (inventory §4 lists them per row).
- Never launch the game.

## Review Focus

1. SDK `CycleTarget` (`TacticalInterfaceHandlers.py`) walking `GetNextChild`/`GetPrevChild` across a push that changes `_contacts` mid-walk must answer as before (a row no longer listed → None).
2. A ship listed twice in `_contacts` (duplicate records) keeps first-match answers from `GetNextChild` and `contact_for`.
3. Code that mutates `menu._children` on the target menu (`STMenu.AddChild` & co) must not change what the menu lists.
4. A torpedo (row-less) as observer or target still gets the same `can_detect` / `blocked` answer after the audit arms go; only a counter changes.
5. Moved oracles: the bit-exact K2 blocker differential and the interp twin test still compare native against the frozen Python.

---

### Task 1: Linear target-menu walk (F1)

**Files:**
- Modify: `engine/appc/target_menu.py` (`_rows`, `_children`, `GetFirstChild/LastChild/NextChild/PrevChild/NumChildren`, `contact_for`, `RebuildShipMenu`, `ClearTargetList`, `forget_ship`)
- Test: `tests/unit/test_target_menu_memo.py` (new); keep green the files in inventory §3 "Tests that pin the menu"

**Interfaces:** produces no new public name; `STTargetMenu` answers identically.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_target_menu_memo.py`:
  `test_full_walk_builds_rows_once` (patch a counter on the row build; a full `GetFirstChild`→`GetNextChild` walk over 20 contacts builds the projection once),
  `test_contact_for_is_a_lookup` (same counter: 20 `contact_for` calls, one build),
  `test_stale_row_next_child_is_none_after_forget_ship`,
  `test_rebuild_ship_menu_row_appears_without_new_push`,
  `test_add_child_leaves_projection_unchanged`,
  `test_duplicate_ship_keeps_first_match` (`GetNextChild` and `contact_for`),
  `test_new_contacts_object_invalidates` (assign `_contacts` directly).
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_target_menu_memo.py -q` — the two counting tests FAIL, the rest may pass.
- [ ] **Step 3: Implement the memo** per spec §4 (memo tuple, `row_gen` bumps, `index_of` / `contact_of` first-match maps, `_children` returns `list(rows)`).
- [ ] **Step 4: Run** the new file plus every file in inventory §3's list, plus the tree guards. All pass.
- [ ] **Step 5: Commit** `perf(target-menu): one projection build per contact push (linear child walk)`.

### Task 2: Delete the Python avoidance port (D1)

**Files:**
- Delete: `engine/appc/collision_avoidance.py`, `tests/integration/test_collision_avoidance.py`, `tests/unit/test_avoidance_convergence_gate.py`, `tests/unit/test_avoidance_no_pieces_shortcircuit.py`
- Modify: `engine/core/loop.py:43-47`; the avoidance cases/seed lines in the test files of inventory row 1 (`test_ship_only_loops_filter_non_ships.py`, `test_object_types.py`, `test_avoid_cadence_still_clears.py`, `test_shuttle_service.py`, `tests/helpers/{k1_fight,k3_fight,native_ai_ab}.py`, `tests/host/test_native_k2_differential.py`, `tests/integration/test_native_damage_differential.py`, `test_avoid_obstacles_engine_node.py`); docs and docstrings in inventory row 1 / §4 (`perf-cadences-and-latency.md`, `frame-profiler.md`, `avoidance-duplication.md` marked historical, `native-combat/{collisions-map,rng-map}.md`, `npc-ai-contract-review-2026-09-19.md`, `aieditor-ai-surface-and-gaps.md`, `shuttle_service.py:963`, `hull_bounds.py`, `math.py`, `defensive_cloak.py`, `combat_stress.py:75`)

- [ ] **Step 1:** `grep -rn "collision_avoidance" engine App.py tools tests native docs CLAUDE.md` and record the list in your report.
- [ ] **Step 2:** delete the module and the loop call; remove the test cases and seed lines (R2); `native_ai_ab._rng_tail` drops the element.
- [ ] **Step 3:** update every doc / docstring hit (no reference to a deleted name remains outside history notes).
- [ ] **Step 4: Run** every modified test file, `tests/integration/test_native_ai_ab.py`, `tests/integration/test_avoid_cadence_still_clears.py`, the tree guards. Pass (test_gate_tiers: stale entries only).
- [ ] **Step 5: Commit** `refactor(ai): delete the Python AvoidObstacles port (no production caller)`.

### Task 3: Torpedo scan, sensor audit arms, row-less counter (D2, D3, C1)

**Files:**
- Modify: `engine/appc/torpedo_scan.py`, `engine/appc/sensor_detection.py`, `engine/appc/sensor_occlusion.py`, `engine/core/frame_profiler.py` (report line), `tests/unit/test_torpedo_scan_conformance.py`, CLAUDE.md "Native combat mirror + kernels K0-K4" row, `docs/reference/engine/native-combat/native-infra-patterns.md`, `docs/reference/engine/frame-profiler.md`
- Test: `tests/unit/test_sensor_rowless_counter.py` (new)

**Interfaces:** produces `sensor_detection.counts() -> dict` with keys `native`, `python_rowless`, `python_args` (int/bool optional args), `python_probe_walk`, `fallbacks_valueerror`; `sensor_detection.reset_counts()`; registered in `engine.host_loop.reset_mission_state` / the per-test reset like the other counters. The profiler report prints one line `sensor queries: native N, python rowless N, args N, probe N, valueerror N`.

- [ ] **Step 1: Write the failing test**: a torpedo observer → `can_detect` increments `python_rowless`; a registered ship pair → `native`; an int `dist_sq_gu` → `python_args`; same for `sensor_occlusion.blocked` where it has the same branches; the answers equal the pre-change answers (compare against `_py_can_detect` directly).
- [ ] **Step 2: Run it** — FAIL (no `counts`).
- [ ] **Step 3:** delete `PythonTorpedoScan` and its docstring sentence, drop the `python` backend param; delete the audit arms (inventory row 7) keeping the switch; add the counters and the profiler line; correct the CLAUDE.md row ("row-less sensor queries run the Python rule, counted").
- [ ] **Step 4: Run** the new test, `test_torpedo_scan_conformance.py`, every test file importing `sensor_detection` or `sensor_occlusion` (grep), the frame-profiler tests, the tree guards.
- [ ] **Step 5: Commit** `refactor(sensors): drop audit arms and the Python torpedo scan; count row-less queries`.

### Task 4: Move test-only references out of engine/ (M1-M4)

**Files:**
- Move: `engine/core/handover_smoother.py` → `tests/helpers/handover_smoother.py`; `transform_buffer.TransformBuffer` + `interpolate.lerp_point` / `lerp_transform` → `tests/helpers/transform_buffer_oracle.py`; `engine/appc/beam_blockers.py` → `tests/helpers/beam_blockers_oracle.py`; `collisions.iter_collidables` → `tests/helpers/collidables.py` (or point tests at `collision_diff.iter_collidables` if identical)
- Modify: every importer (inventory rows 3, 4, 5, 9), CLAUDE.md "Beam blocking" row, native comments (`interp_buffer.h:14-15,22,50`, `host_bindings.cc:17132,17152`, `beam_block.h`, `k2_beams.h:130-134`), `host_loop.py:9742,12673`, `native_transform_buffer.py:10`, `native_collisions.py:24-25`, `collisions.py:247`, docs `native-combat/{k2-beams-map,posed-parts-map}.md`, `native-motion/golden-fights-for-motion.md`, `tests/conftest.py:1941`, `tests/helpers/cloak_warp_oracle.py:145`

- [ ] **Step 1:** each moved file gets a header: "FROZEN test oracle (moved from engine/ in C runtime phase 1, spec 2026-11-21 R1): the reference the native X is compared against; never imported by engine/." Content otherwise byte-identical (diff against the original in your report).
- [ ] **Step 2:** repoint importers; `test_handover_continuity.py` gets `SMOOTH_DURATION_S` from the new place.
- [ ] **Step 3:** add `tests/unit/test_engine_imports_no_oracles.py`: no module under `engine/` imports `tests.helpers.*` (AST over engine/).
- [ ] **Step 4: Run** every repointed test file (including `test_native_k2_blocker.py`, `test_native_interp_twin.py`, `test_stage4c_collidables_roster.py`), the new guard, the tree guards. Native comment edits need no rebuild (comments only).
- [ ] **Step 5: Commit** `refactor: move test-only Python references out of engine/ into tests/helpers`.
