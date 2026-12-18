# Native App Stage 4c (rosters) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every per-tick and per-frame Python walk of set membership on the sim path is replaced by a native SetIndex roster, order-exact.

**Architecture:** New SetIndex flags (`is_planet`, `is_sun`, `delete_me`) and roster kinds (`Planets`, `PlanetsNoSun`, `Collidables`) feed each consumer; the replaced Python walks become frozen oracles driving differentials.

**Tech Stack:** C++ (`native/src/combat` SetIndex, `native/src/host`), Python engine, pytest, ctest.

**Spec:** `docs/superpowers/specs/2026-11-15-native-app-stage4c-rosters-design.md`. **Recon:** `.superpowers/sdd/2026-11-15-native-app-stage4c-rosters/recon/report.md` (§A, §B, §F; hb lines predate 4b Task 7 — re-check).

## Global Constraints
- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage4c-rosters`; never touch another worktree.
- Never launch the game, headless included (no `./build/dauntless`, `tools/golden_ab.py`, headless binary missions, perf runs, `tests/host`).
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Explicit paths; `git commit -F <file>`; messages end `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Temporary mutation by cp/restore/diff.
- Build `cmake --build build -j 6 --target dauntless _dauntless_host` (+ the combat gtest target when C++ tests change; `ctest -R combat_` from build/); never reconfigure; never bare `-j`.
- Focused test files only + tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate, an empty file list, `uv run --active`. Don't run Python from the session scratchpad root.
- Order equality with the replaced walk (spec R1); the only accepted difference is R2 (a collected ship skipped).
- Float maths for radius file-local under `-ffp-contract=off` (R6).
- No golden or A/B expectation moves (BLOCKED). Never baseline or skip a failing test.
- No gate honouring a patch of an App method; type/class decisions at registration or per type version, never per call.
- Label constraints SDK-forced / our design / platform.

## Review Focus
1. An object registered in a set under two identifiers appears twice in every roster, like the Python walk.
2. A rock reclassified (`__class__` swap) mid-session moves between `Ships`/`NonRockShips`/`Rocks` rosters and stays in `Collidables`.
3. A walk that runs Python between members (warp states): a ship added or removed mid-walk follows the same snapshot-when-reached rule as the generator.
4. A planet or ship whose radius changes to 0 drops out of `Collidables` the same frame (radius read per row at scan time).
5. Objects flagged `SetDeleteMe` in a set the deletion pass hasn't reached yet are deleted in the same order as the old walk.

---

### Task 1: SetIndex flags, roster kinds, the door-op differential
**Files:** `native/src/combat/include/dauntless/combat/set_index.h`, `native/src/combat/src/set_index.cc` (flags, kinds), `engine/appc/set_index.py` (push `is_planet`/`is_sun` at `on_added`/`on_reclassified`; `delete_me` from `SetDeleteMe`), `native/src/host/host_bindings.cc` (`roster::parse_kind`/`admits_flags`; `combat_roster_objects(kind) -> list[(obj, handle)]`; a lazy C iterator for Python-between-members walks); tests: extend `tests/unit/test_set_index.py`, new ctest cases in the set_index gtest.
- [ ] Failing tests: a randomised door-op differential (seeded; add, overwrite, remove, delete, reclassify, `_sets` order push, two-name member, `_NamedStub`, generator with Python mid-walk) comparing every kind against its Python scan; Review Focus 1-3.
- [ ] Implement.
- [ ] Build; run the set_index tests, `ctest -R combat_`, tree guards → commit `feat(stage4c): SetIndex planet/sun/delete flags and roster kinds`.

### Task 2: `sim.ship_list` from the roster
**Files:** `engine/host_loop.py` (`_all_ships_for_tick`), optionally the kernels' handle intake (K0 `k0_ship_handles`, K1, `step_scan`, K2, beam feed).
- [ ] Failing: list equality vs `list(iter_ships())` under the door-op scenes and a `combat_stress` build (a rock, a stub member, a two-name member); effect-queue event order unchanged in the K0-K4 differentials.
- [ ] Implement; keep `iter_ships` for load/dev paths.
- [ ] Run the K0-K4 differential files (grep `test_native_k[0-4]`), `tests/integration/test_native_ai_ab.py`, `test_golden_fights.py`, ctest, tree guards → commit `perf(stage4c): the per-tick ship list is a native roster`.

### Task 3: collisions from the `Collidables` roster
**Files:** `engine/appc/native_collisions.py`, `native/src/host/host_bindings.cc` (radius filter per row, file-local maths), `engine/appc/collisions.py` (`iter_collidables` → `tests/helpers/collidables_oracle.py`).
- [ ] Failing: pair/event order equality vs the oracle (incl. E1M2 `ET_PLANET_COLLISION` ordering test, chunk tail order, Review Focus 4, row-less refusal).
- [ ] Implement.
- [ ] Run the native-collision test files (grep `native_collisions|collision_oracle`), `test_golden_fights.py`, ctest, tree guards → commit `perf(stage4c): collisions read the Collidables roster`.

### Task 4: K2 planet rows natively
**Files:** `engine/appc/native_combat.py` (`_k2_step_sets`/`_k2_planet_rows` → oracle in `tests/helpers`), `native/src/host/host_bindings.cc` (planet rows from the `Planets` roster/bucket + mirror rows; planet-iid table cached by version).
- [ ] Failing: K2 and beam-feed blocker differentials vs the oracle (two-set members via `_containing_set`, hidden planets, Sun included).
- [ ] Implement.
- [ ] Run `tests/unit/test_native_k2_blocker.py`, the K2/beam-feed files, `test_native_ai_ab.py`, ctest, tree guards → commit `perf(stage4c): K2 planet rows from the native roster`.

### Task 5: cloak and warp-state walks
**Files:** `engine/appc/warp_state.py`, `engine/appc/defensive_cloak.py`, `engine/appc/native_combat.py` (mirror the warp-active flag), bindings.
- [ ] Failing: `ET_CLOAK_*` event-order differential and warp-in/dewarp behaviour vs the old walks; idle ships never visited (a counter); Review Focus 3.
- [ ] Implement per spec §2.5 / R5.
- [ ] Run the cloak and warp-in test files (grep `defensive_cloak|warp_state|warp_in`), ctest, tree guards → commit `perf(stage4c): cloak and warp-state walks visit only candidates`.

### Task 6: host walks — deletions and the active set
**Files:** `engine/host_loop.py` (`_process_object_deletions`, `_resolve_active_set`), the `delete_me` flag from Task 1; oracle in `tests/helpers`.
- [ ] Failing: deletion order equality vs the oracle (Review Focus 5); active-set equality across set moves.
- [ ] Implement.
- [ ] Run the deletion and active-set test files (grep `_process_object_deletions|SetDeleteMe|_resolve_active_set`), tree guards → commit `perf(stage4c): deletions and the active set from the SetIndex`.

### Task 7: docs
- [ ] CLAUDE.md (a row or an extension of the Native ship motion / SetIndex rows: new kinds and flags, oracles, R2), programme item 4 status, spec Outcome. Run `tests/docs` → commit `docs(stage4c): native rosters`.
