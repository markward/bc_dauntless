# Native App Stage 4d (main line) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The last four per-tick Python passes over ships (nebula tracker, radiation driver, defensive cloak, warp-state step) become native steps with SDK events delivered in today's order; `method_getters.cc` is split.

**Architecture:** Each pass becomes a C++ step over SetIndex rosters reading mirror rows, emitting entries into the combat effect queue that Python delivers (the SDK-facing half stays Python). Frozen oracles + seeded differentials prove each.

**Tech Stack:** C++ (`native/src/combat`, `native/src/host`), CPython C API, Python engine, pytest, ctest/gtest.

**Spec:** `docs/superpowers/specs/2026-11-16-native-app-stage4d-main-design.md`. **Recon:** `.superpowers/sdd/2026-11-16-native-app-stage4d-main/recon/report.md`.

## Global Constraints
- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage4d-main`.
- Never launch the game, headless included (no `./build/dauntless`, `tools/golden_ab.py`, headless binary missions, perf runs, `tests/host`).
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Explicit paths; `git commit -F <file>`; messages end `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Temporary mutation by cp backup → mutate → cp restore → diff; never `git show HEAD:<f> > <f>` over uncommitted work.
- Build `cmake --build build -j 6 --target dauntless _dauntless_host` (+ combat gtest target; `ctest -R combat_` from build/); never reconfigure; never bare `-j`.
- Focused test files only + tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate, an empty file list, `uv run --active`. Don't run Python from the session scratchpad root.
- Spec R1-R8 bind every task. No golden or A/B expectation moves (BLOCKED). Never baseline or skip a failing test.
- Float maths: in `native/src/combat` (directory-wide `-ffp-contract=off`) or in a host file listed with that flag.
- Label constraints SDK-forced / our design / platform.

## Review Focus
1. An SDK handler of a delivered event that changes the next ship's inputs within the same stage call (R1): pinned by a named test per task showing today's vs new behaviour.
2. A ship deleted, killed or moved between sets after the native decision but before delivery: the "gone" rule (R3) skips exactly as today's Python would have.
3. Multiplicity: a ship under two names in one set is visited twice, as today.
4. A type that overrides one of the stock predicates (R5): refused, counted, logged once — never silently mis-decided.
5. Pre-configure / row-less ships: refused and counted (R4); the stage never crashes.

---

### Task 1: native nebula tracker
**Files:** prep commit `engine/appc/nebula_runtime.py` (exit order = first occurrence in the ship list); `tests/helpers/nebula_radiation_oracle.py` (frozen after the prep); `native/src/combat/src/nebula_track.cc` (+ header), Mirror state; `engine/appc/nebula.py` (`_damage` mirrored), effect-queue kinds (C++ `EffectKind` + `effect_queue.KIND_NAMES` + layouts + ship-subject gone rule, R3), bindings, `host_loop.py` call site (two stages R2), `nebula_runtime.py` delivery + wrapper; tests `tests/unit/test_stage4d_nebula_tracker.py` + rewrites (recon §E list).
- [ ] Prep commit with its own test (exit order deterministic) → freeze the oracle.
- [ ] Failing differential (seeded worlds per recon §E) + named R1 test + Review Focus 2-5.
- [ ] Implement; delete the Python per-tick body.
- [ ] Build; run the new file, `test_nebula.py`, `tests/oracle/test_nebula.py`, the effect-kind contract tests (recon §E list), `test_damage_queue_order.py`, test_native_ai_ab.py, test_golden_fights.py, ctest, tree guards → commit.

### Task 2: native radiation driver
**Files:** `ProfileRow` radiation column (`profile_eval.{h,cc}`, `_profile_rows`, `combat_set_profile_rows`); `native/src/combat/src/radiation_step.cc`; outage list + row accumulator; `RAD_ENV` kind; `radiation.py` delivery + wrapper; oracle (same file as Task 1); tests `tests/unit/test_stage4d_radiation_driver.py` + `test_radiation.py` rewrite + `test_native_combat_mirror.py`, `test_native_damage_differential.py`.
- [ ] Failing differential (event sequence + passed, shields/hull hex, outages, `_radiation_out`, RNG state, accumulators) incl. IgnoreEvent and a CoreDamage-like handler; Review Focus.
- [ ] Implement; delete the Python per-tick walk.
- [ ] Build; run the new file, test_radiation.py, the Task 1 set, the effect-kind contract tests, test_native_ai_ab.py, test_golden_fights.py, ctest, tree guards → commit.

### Task 3: native defensive cloak
**Files:** row fields `def_*` (mirror), `aitree.cc` (read `def_hiding`; delete `g_defensive` / `aitree_set_defensive`), `native/src/combat/src/defensive_cloak.{h,cc}`, `CLOAK_BEGIN` / `DECLOAK_BEGIN` kinds, `subsystems.py` (factor `_cloak_begin_effects` / `_decloak_begin_effects`), `defensive_cloak.py` (binding + session; delete `_DefensiveIds`, the Python body), `tests/helpers/cloak_warp_oracle.py` (freeze the cloak bodies — stop importing engine), tests per recon §B list + `tests/unit/test_stage4d_defensive_cloak.py`.
- [ ] Failing differential (≥ 2,000 scenes) + R1 named test + R7 test + Review Focus.
- [ ] Implement.
- [ ] Build; run the new file + recon §B list + test_ai_walk_differential.py + test_native_ai_ab.py + test_golden_fights.py + ctest + tree guards → commit.

### Task 4: own `_angular_velocity` / `_angular_space`
**Files:** `engine/appc/objects.py` (OwnedPoint optional / owned int), native_combat push/release, the six test files that touch them (grep), kernel M unchanged.
- [ ] Failing: ownership tests (absent from `__dict__` configured; row read; hand-back exact; pre-configure dict) in the `test_native_owned_fields.py` style.
- [ ] Implement.
- [ ] Run the six files, the motion differentials (grep `test_native_motion`), ctest, tree guards → commit.

### Task 5: warp-state step in kernel M
**Files:** `subsystems.py` (own `_warp_state`, `_transition_remaining`, `_dewarp_drive` + view, `_placement`), `native/src/combat/src/warp_in_step.cc` (or in motion_step.cc), binding at `gl.warp_states`, `warp_state.py` (delete the Python walk), oracle (freeze step_dewarp_drive, tick_transition, _hold_ship, _end_dewarp_drive — stop importing engine), shuttle_service's `_end_dewarp_drive` writes rows, delete the 4c PresenceFields; tests per recon §C list + `tests/unit/test_stage4d_warp_state_step.py`.
- [ ] Failing bit-exact differential (cases per recon §C) + Review Focus.
- [ ] Implement.
- [ ] Build; run the new file + recon §C list + warp_in files + test_native_ai_ab.py + test_golden_fights.py + ctest + tree guards → commit.

### Task 6: split `method_getters.cc`
**Files:** per recon §D; CMake exact-fp list + tree guard `tests/tools/test_exact_fp_sources.py`; test hook `getter_fast_path(obj, id)` (test-only) + a test that the fast path is taken for stock ships; a test-only hit counter on proxnear's TypeMemo (host_bindings.cc `m.fast = tag != 0 && ...`) re-proving that a forced tag failure skips it (lost at integration, 454473625); an event-bus differential case under a forced tag failure; event_bus.cc duplicate helpers folded where identical.
- [ ] Commit 1 pure move (build + the 4a/4b/4c getter files + event-bus differential + ctest green, no behaviour change).
- [ ] Commit 2 folds (+ the hook test failing first).
- [ ] Run the same set + tree guards → commit.

### Task 7: docs and the Stage 4 exit check
- [ ] A test `tests/unit/test_stage4_exit_no_python_ship_pass.py` (or a reviewed list in the spec Outcome) that enumerates the per-tick / per-frame sim-path call sites and asserts none walks ships in Python (e.g. a frame-trace probe over one combat_stress-shaped in-process tick counting Python frames inside `iter_ships` / `_objects` iteration on the tick path).
- [ ] The stubs stream's leftover doc minors (integration review I1): engine/core/app_surface.py docstring — an out-of-engine class named like a BC class IS mapped by name (bc_classes_of), not "adds nothing" (M3); characters.py `_NullMenuClass` (~1771) no longer has "the full (inert) menu surface" (M1); notes on a two-base mod class failing at definition (M2) and copy.copy carrying `_obj_id` (M5); the stubs spec §6 Outcome's two missing notes (M6); the stub-heatmap line (M7).
- [ ] CLAUDE.md rows (Passive/Native motion/Native AI tree defensive, Radial system profile, nebula), programme item 4 status incl. the "No mirrors" project, `motion-law.md` warp-in mode, `perf-cadences-and-latency.md` if anything moved, event-inventory rows; spec Outcome. Run tests/docs → commit.

### Task 8: the three per-ship passes the exit check found (added 2026-11-16)
**Files:** `engine/host_loop.py` (`_all_ships_for_tick`), `engine/appc/native_combat.py` (`k1_pump`'s per-ship `slot(ship)`, `resolve_stale_part_slots`), the kernels' handle intake (K0 `k0_ship_handles`, K1, `step_scan`, K2, beam feed), `native/src/host/host_bindings.cc`; `tests/unit/test_stage4_exit_no_python_ship_pass.py` (empty `REMAINING`).
- [ ] `_all_ships_for_tick`: the list of ship objects built in C (a binding returning only the objects, roster order + multiplicity), no Python comprehension per ship.
- [ ] Kernel handle intake: K0/K1/step_scan/K2/beam feed take the roster's handles directly (one native list per tick), so no per-ship `slot(ship)` Python call. Exactness: handles equal the `_nslot` each kernel reads today (prove per kernel with the existing K0-K4 differentials; a row-less ship still refused/handed as today).
- [ ] `resolve_stale_part_slots`: find why it scans the whole ship list three times a tick in a 16-ship fight (a pending set that never empties?); fix the cause so it only visits ships with a stale part slot (a native pending list or a fixed leak); test it.
- [ ] The exit test's `REMAINING` is empty; run it + the K0-K4 differentials + test_native_ai_ab.py + test_golden_fights.py + ctest + tree guards → commit.

### Task 9: K0 tests broken by the catch-all removal; the patched-getter regression; _fresh_world (added 2026-11-16)
**Files:** the K0 test files (dispatch, differential, `test_native_k0_patches_not_honoured`), whatever engine/native code the patched-getter regression points at, the test helper `_fresh_world`.
- [ ] Nine K0 tests hand the watcher a plain TGEvent (no SetFloat since the catch-all went): give them the event class BC uses there (no assertion weakened); the K0 differential must prove something again (a mutant of K0 must fail it).
- [ ] `test_native_k0_patches_not_honoured[ship_class_getter]`: the patched getter is now CALLED — find why (stub/mask install vs the native stock check? a fallback path?). If native K0 now calls Python per ship, that is a regression to fix in the engine (never honour the patch; never a per-call gate); if only the test's spy shape changed, fix the test. Explain.
- [ ] `_fresh_world` leaks the previous load's world for any test that loads twice: delete the sets + reset between loads (as Task 8 did for the exit fixture).
- [ ] Grep tests/unit + tests/integration for other fakes handing plain TGEvents where SDK-typed events are expected, and for tests not run since the stub merge (run the K0-K4, damage, subsystem, weapon, torpedo, tractor, cloak test files) — report anything else broken.
