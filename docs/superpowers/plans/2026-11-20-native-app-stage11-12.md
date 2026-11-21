# Stage 11+12 (threading-ready native stages; per-frame feeds from C++ state) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After this stage every held native sim stage runs its compute
with the GIL released behind asserted guards, the store has an off-main
rule, and the per-frame feeds of ours (render roster, hide mask,
reconcile, audio pump, contact distances, collision inputs, debris,
frames) are built from C++ state, entering Python only per change, per
event or for SDK code.

**Architecture:** ONE branch `ws/native-app-stage1112` off `release/0.4`
`ca70fd81b`, one worktree, one `build/`. Task 0 records every contract
from today's code; each task then deletes a Python body and writes the
native one in the same commit (the branch may be red between tasks). Two
headless checkpoints (after A+B, after C) and the stage end gate it.
Tracks: A foundations, B held sim stages, C collisions / debris / ghosts,
D render half, E other per-frame feeds.

**Tech Stack:** C++20 with the CPython C API (`native/src/host`, new TUs;
the Python-free library `native/src/combat`), Python 3.11, pytest, gtest
(`host_tests`, `combat_tests`).

**Spec:** `docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md`
(draft: session scratchpad `s1112/drafts/`). Recon `s11/recon/r-11-12.md`;
its re-verification is spec §18. Rulings are spec §13 (cited as "ruling N").

## Global Constraints

- **Rules:** session scratchpad `rules-stage910.md`, all of it, with the
  branch name `ws/native-app-stage1112` and the base `ca70fd81b`:
  - ONE branch, ONE worktree, ONE `build/`; the branch may be red between
    tasks; your task's own focused tests and the tree guards are green at
    your commit; no switch, no fallback mode, no dual path;
  - **no launches** by any task agent (the rules file's launch list, plus
    anything under `tests/host/`); the golden A/B and vector replays at the
    checkpoints are the controller's;
  - banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`,
    `clean`, `reset --hard`, `add -A`, `add .`; stage explicit paths;
    commit with `git commit -F <file>`;
  - build: `cmake --build build -j 6 --target dauntless _dauntless_host host_tests combat_tests`
    (never reconfigure, never a bare `-j`, never change BUILD_TYPE);
  - pytest: `uv run pytest <named files> -p no:cacheprovider` (never a
    directory except `tests/docs`, never an empty list);
  - gtests: `ctest --test-dir build -R <Suite>`;
  - temporary mutation: `cp` backup, mutate, run, `cp` back, `diff` to
    prove byte-identical, `touch` a restored C++ file.
- **Commit trailers (exactly):**
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` /
  `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- **Vectors are the contract.** After Task 0 a vector (`tests/fixtures/*_vectors*`)
  or a golden that moves is BLOCKED: diagnose, report, never re-record.
  The ONE proposed exception is D4's `[shift-*]` re-pin, and only if Mark
  confirms spec §16 Q1.
- **Never baseline, skip or xfail.** Label every constraint SDK-forced, our
  design or platform.
- **Tree guards after every task:** `tests/docs/test_doc_consistency.py`,
  `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`,
  `tests/unit/test_gate_tiers.py`, `tests/unit/test_owned_field_guard.py`,
  `tests/unit/test_owned_field_guard_cxx.py`.
- **New native code goes in NEW `.cc` files** (one `install(m)` line, one
  CMake line); walk / arithmetic TUs join `DAUNTLESS_HOST_EXACT_FP_SOURCES`.
- **Every new native table** that holds objects or iids is emptied in
  `engine.host_loop.reset_mission_state` AND registered in
  `tests/helpers/in_flight.py` `IN_FLIGHT_RESETS`.
- **No per-call patch gate on any App method** (programme §3.2); the 9+10
  patch rule: EDGES / ACTIONS called by attribute, STATE READS from rows.
- **Launch-suspect check before any focused run:** grep the file for
  `combat_stress|dev_missions|k1_fight|golden_fight|_loop_setup|headless_mission`;
  a hit is a launch: report, do not run.
- **Line numbers** are from `ca70fd81b`; re-anchor by name.

## Review Focus

1. **A ship realized this frame must be tracked and drawn this frame:**
   the reconcile's realize list is realized and `xform_buf.track`ed before
   `_xform_buf.capture()` — test `test_render_reconcile_realize_before_capture`
   in **D3** (call-order spy on a fake renderer and buffer).
2. **A paused warp transit (frozen frame) keeps the scene hidden:** the
   warp bit survives `begin_frame` while frozen — test
   `test_hide_mask_frozen_frame_keeps_warp_bit` in **D2**.
3. **A mission swap leaves no stale entry in any new table** (roster, mask,
   chunks, ghosts, audio records, proximity table, store off-main queue):
   `tests/unit/test_stage1112_resets.py`, one test per table, each added by
   the task that makes the table (**A2, B3, C2, C3, D1, D2, E1**).
4. **A freed object whose row is recycled must not inherit anything:** an
   audio record, a roster entry or a ghost whose owner row was freed and
   reused by a new object reads as gone, never as the new object (handle
   generations) — tests `test_audio_record_owner_row_recycled_drops` (**E1**),
   `test_render_roster_recycled_row_is_a_new_entry` (**D1**),
   `test_ghost_peer_row_recycled_is_gone` (**C3**).
5. **A set renamed in place (QuickBattle) changes its frame:** after
   `SetName` the Set row's frame is the new name's (unmapped: its own) and
   every C reader sees it the same frame — test
   `test_set_rename_repushes_frame` in **A3**.

---

## Order, parallelism and sizes

| # | Task | Track | Size (sessions, guess) | Depends on |
|---|---|---|---|---|
| 0 | Record contracts R1-R9 + recorders + mutation proofs | — | 1.0-1.25 | — |
| A1 | Compute sites, timers, `gil_guard.h`, tripwires, source / CMake guards | A | 0.5 | 0 |
| A2 | Store off-main rule, P thread check, dead walk branches | A | 0.25 | A1 |
| A3 | Frames table on the Set row; viewed-set push | A | 0.5 | 0 |
| B1 | Release cloak, warp states, nebula, radiation, tractors | B | 0.25-0.5 | A1 |
| B2 | K4 released + native step scan | B | 0.25 | A1, A3 |
| B3 | Proximity table native, report released | B | 0.5 | A1 |
| B4 | AI walk `NoPythonScope` + ops counter; A+B pins | B | 0.25 | A1 |
| CP1 | Checkpoint 1 (controller) | — | 0.25 | B4 |
| C2 | Debris chunks native | C | 0.5 | A3 |
| C3 | Rock ghost pairs native | C | 0.25 | C2 |
| C1 | Collision inputs from rows + per-segment release | C | 0.25-0.5 | A1, A3, C2 |
| C4 | Impacts / grinds native with event callouts — CUT LINE | C | 0.5 | C1 |
| CP2 | Checkpoint 2 (controller) | — | 0.25 | C4 (or C1) |
| D1 | Render roster; items A-E iterate it | D | 0.75 | A3 |
| D2 | Hide mask, cloak list, running lights, warp hide | D | 0.5 | D1 |
| D3 | Native reconcile diff | D | 0.5-0.75 | D2 |
| D4 | Backdrop memo; K2 view offset (if §16 Q1 = unify) | D | 0.25 | D1 |
| E1 | Audio attached-source table and pump | E | 0.5 | A3 |
| E2 | Contact refresh native | E | 0.25 | 0 |
| E3 | Rating callbacks as C methods | E | 0.25 | 0 |
| P | D+E pins, exit-test edits, quiet pins | — | 0.25 | all |
| END | Stage end (controller; Mark) | — | 0.5 + Mark | P |

**Recommended sequence:** 0 → A1 → A2 → A3 → B1 → B2 → B3 → B4 → **CP1**
→ C2 → C3 → C1 → C4 → **CP2** → D1 → D2 → D3 → D4 → E1 → E2 → E3 → P →
END.

**Parallel agents:** none at the same time (one `build/`, shared
registration lines in `host_bindings.cc`, `native/src/host/CMakeLists.txt`,
`tests/conftest.py`, `tests/helpers/in_flight.py`, `engine/host_loop.py`).
Order-free pairs (may be handed to different agents back to back): E2 / E3
vs anything after Task 0; B1 vs B3; C3 vs C1. Strictly ordered: A1 → every
release; A3 → B2, C1, D1, E1; C2 → C3 → C1 → C4; D1 → D2 → D3.

**Reviews:** one per track — A+B after B4 (before CP1), C after C4, D+E
after P — on the track's diff, the reviewer given the code and spec
§4-§8, not these task summaries.

**Cut line:** C4 first (spec ruling 27); then D4's backdrop memo.

---

## Task 0: Record the contracts (before ANY code change)

**Why first:** decision 2. Nothing in `engine/` or `native/` changes in
this task.

**Files (new unless marked):**
- `tests/helpers/render_half_scenes.py` + `--record` →
  `tests/fixtures/render_half_vectors.json.gz` (R1): in-process sets and
  ships (`sdk_ai_world`), an owning `TrackedInstances`
  (`tests/helpers/fake_instances.py`), a fake renderer recording every
  call; scenes per spec §9 R1. Per frame: the ordered renderer calls,
  `native_render_feed.counts()` / `refusals()`, `session.scope_hidden`,
  `session.warp_hidden_iids`.
- `tests/helpers/collision_diff.py` (modify: `--record`) →
  `tests/fixtures/collision_vectors.json.gz` (R2): its scenes plus the spec
  §9 R2 directed ones; per frame the `_emit_*` posts (spied by name), each
  `apply_hit` call's normalised arguments, poses, chunk poses.
- `tests/helpers/debris_ghost_scenes.py` → `debris_ghost_vectors.json.gz`
  (R3); S2 scripted through a seeded `random.Random` passed as `rng`.
- `tests/helpers/audio_pump_scenes.py` → `audio_pump_vectors.json.gz`
  (R4): the null backend's call log (`native/src/audio` NullBackend
  `LoggedCall`s through its test readback).
- `tests/helpers/contact_refresh_scenes.py` →
  `contact_refresh_vectors.json.gz` (R5).
- `tests/helpers/proximity_build_scenes.py` →
  `proximity_build_vectors.json.gz` (R6): `_build`'s rows; the epoch
  trace across a scripted death (`ship_death` begin → retire → `_remove`).
- `tests/helpers/step_scan_scenes.py` → `step_scan_vectors.json.gz` (R7):
  `combat_step_dump()` after scans.
- `tests/helpers/frames_table_scenes.py` → `frames_table_vectors.json` (R8).
- `tests/helpers/subsystem_match_scenes.py` →
  `subsystem_match_vectors.json.gz` (R9).
- Replay tests, one per file, each with a completeness check:
  `tests/unit/test_render_half_vectors.py`, `test_collision_vectors.py`,
  `test_debris_ghost_vectors.py`, `test_audio_pump_vectors.py`,
  `test_contact_refresh_vectors.py`, `test_proximity_build_vectors.py`,
  `test_step_scan_vectors.py`, `test_frames_table_vectors.py`,
  `test_subsystem_match_vectors.py`; green on today's code.

**Recording rules:** labels by creation order, floats by `.hex()`, frame
ids never stored (only "same frame as label X" / "own"), gzip mtime 0 / no
name above ~200 KB, decompressed-text drift test while the recorder's
Python source exists (dropped by the task that deletes it).

**Mutation proofs (one each, recorded in the commit message; cp-backed,
diff-verified restore). Each must fail its replay:**
- R1: `hull_visibility.flush` pushes every frame, not on change;
  `within_draw_distance` ignores `shown`;
- R2: `_impact` posts the object collision before the planet one;
- R3: `debris_chunk.tick` releases masks before moving every chunk;
  `_advance_ghosts` checks expiry before peer-gone;
- R4: the discontinuity guard uses `>` for `>=`;
- R5: an absent ship's record dropped instead of kept;
- R6: `_build` uses the LAST trigger type of a doubly-listed object;
- R7: the scan skips rocks;
- R8: `frame_of` ignores `is_mapped`;
- R9: `StartGetSubsystemMatch` matches by exact class instead of isinstance.

**Focused runs:** the nine replay tests; every existing
`tests/unit/test_*_vectors.py` named in rules-stage910's exceptions plus
`test_proximity_pass_vectors.py`; the tree guards.

- [ ] Write the recorders and replays → record → replay green → mutation
  proofs → commit (vectors need Mark's commit approval: SDK-derived labels,
  as 9+10 §14 Q3).

---

## Track A — foundations

### Task A1: Compute sites, timers, the Debug GIL guard, tripwires, guards

**Files:**
- `native/src/host/host_bindings.cc` (`ComputeSite` `:4567`,
  `compute_kernel`, `kComputeKernels` `:4455`, `combat_compute_take`'s
  range; `released_compute` `:4655` opens a `NoPythonScope`).
- Create `native/src/host/gil_guard.h`.
- The macro's chokepoints: `native/src/host/aitree.cc` (`Ref`, each
  `HostBridge` op entry), the `rowobj` lookups, `combat_effect_queue.cc`
  (`append_objects`, `take`, `clear`, `Release`), `k1_launch_modules`,
  `K1Held`, `timer_bindings.cc`, `time_slice_bindings.cc`,
  `tick_queues.cc` entries, `native_roster.h` `Cursor::begin` / `clear`.
- The tripwire (`refuse_during_compute`) on `transform_alloc` / `_free` /
  `_set_position` / `_set_rotation` (`:22098-22130`) and
  `EffectQueue::append_objects`.
- `engine/core/frame_profiler.py` / the profiler row names: `cloak.compute`,
  `warp_states.compute`, `nebula.compute`, `radiation.compute`,
  `tractors.compute`, `collisions.compute`, `prox.compute`.
- Tests: `tests/unit/test_native_k1_holds_gil.py` (modify), create
  `tests/unit/test_combat_lib_no_python.py`, create gtest suite
  `GilGuard` in `native/tests/host/gil_guard_test.cc` (host_tests).

**Interfaces:**
- Produces: `enum class ComputeSite { K0, K1, K2, K3, K3Hits, Motion,
  Subsystems, K4, Cloak, WarpStates, Nebula, Radiation, Tractors,
  Collisions, ProxReport, kCount }`; timer indices K4 4, Cloak 7,
  WarpStates 8, Nebula 9, Radiation 10, Tractors 11, Collisions 12,
  ProxReport 13; `kComputeKernels = 14`.
- Produces (`gil_guard.h`, namespace `dauntless::host`):
  `DAUNTLESS_REQUIRE_GIL(where)` (Debug only: aborts with
  `"DAUNTLESS_REQUIRE_GIL: <where>: no GIL"` or `"...: inside NoPythonScope"`),
  `class NoPythonScope` (RAII, thread-local depth), `int no_python_depth()`,
  `class AllowPythonScope` (RAII: saves the depth, sets 0, restores; for
  bridge ops inside a scope).

- [ ] **Step 1: tests first.** `test_native_k1_holds_gil.py` gains
  `test_every_released_lambda_is_one_library_call` (parse every
  `released_compute(ComputeSite::X, [...] { ... })` body: exactly one
  statement, a call whose callee starts with `cb::` or
  `dauntless::transform_store()`, no `py::`, `Py`, `PyObject` token) and
  `test_sites_enum_matches_timer_rows` (the enum names ↔ the profiler
  rows). `test_combat_lib_no_python.py`: `native/src/combat/CMakeLists.txt`
  contains no `Python`, `pybind11` or `Py_` token. gtest `GilGuard`:
  `EXPECT_DEATH` on `DAUNTLESS_REQUIRE_GIL` inside a `NoPythonScope`
  (Debug), and no death after `AllowPythonScope`.
- [ ] **Step 2: run them; expect the enum test and the gtest to FAIL.**
- [ ] **Step 3: implement** the enum, timers, rows, `gil_guard.h`, the
  chokepoint macros, the tripwire calls.
- [ ] **Step 4: build; run** the three test targets, `ctest -R GilGuard`,
  `ctest -R combat_` (the library is untouched: green), the tree guards.
- [ ] **Step 5: commit.**

### Task A2: The store off-main rule, P's thread check, dead walk branches

**Files:** `native/src/host/host_bindings.cc` (the four store bindings);
create `native/src/host/store_offmain.{h,cc}` (the queue);
`engine/appc/native_combat.py` (`drain()` applies the store queue first,
in order); `native/src/host/presentation_rng.cc` (each draw binding
refuses off-main); `native/src/host/aitree.cc` (delete the walk-internal
off-main branches after `require_main_walk`, e.g. `:631`; keep the
forwarders' off-main bodies); `tests/helpers/in_flight.py`.
Tests: create `tests/unit/test_store_offmain.py`,
`tests/unit/test_stage1112_resets.py` (create), modify
`tests/unit/test_presentation_rng_native.py`.

**Interfaces:**
- Produces: off-main `transform_set_position` / `_set_rotation` queue a
  record; off-main `transform_free` is deferred; off-main
  `transform_alloc` raises `RuntimeError("transform_alloc: off the main
  thread (native_combat._MAIN_IDENT)")`; `_h.transform_offmain_pending()
  -> int` (tests); `_h.transform_offmain_drain() -> int` (called by
  `native_combat.drain()`); `_h.transform_offmain_clear()`.
- P: an off-main draw raises `RuntimeError("presentation_rng: main thread only")`.

- [ ] **Step 1: tests.** `test_store_offmain.py`:
  `test_offmain_set_position_is_queued_then_drained` (a thread writes;
  `transform_get_position` on main still reads the old value; after
  `native_combat.drain()` the new one), `test_offmain_writes_apply_in_order`,
  `test_offmain_free_is_deferred`, `test_offmain_alloc_raises`,
  `test_held_compute_never_sees_a_thread_write` (probe-held K0 compute
  while a thread writes: the compute's read equals the pre-write value;
  non-launch: an `sdk_ai_world` two-ship scene).
  `test_stage1112_resets.py::test_store_offmain_queue_cleared_by_reset`.
  `test_presentation_rng_native.py::test_draw_off_main_raises`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the three files, `tests/unit/test_transform_store_conformance.py`,
  `tests/unit/test_presentation_rng_native.py`, `tests/unit/test_ai_walk_vectors.py`,
  `ctest -R PresentationRng`, the tree guards.
- [ ] **Step 5: commit.**

### Task A3: The frames table on the Set row

**Files:** `native/src/combat/include/dauntless/combat/mirror.h` /
`mirror.cc` (Set row `set_frame_sys` int64 default -1,
`set_frame_anchor[3]`; field ids; drift test);
create `native/src/host/frames_rows.{h,cc}`
(`frame_of(handle)`, `offset_between(a, b) -> std::optional<Vec3>`, the
interned system ids, the viewed-set scalar); `engine/appc/native_combat.py`
(`push_set_frame:7983` writes both; `_beam_frames:10919` and
`_step_frames:11336` deleted; callers read rows); `engine/systems/resolve.py`
(`reset_cache` re-pushes every live set's frame); `engine/appc/native_collisions.py`
(`set_frames:112` deleted — its caller moves in C1; until C1 lands
`combat_coll_begin` builds its frames from rows); `host_bindings.cc`
(`frame_table_from_py:3186` deleted; the beam / torpedo / VFX feeds read
`frames_rows`); `engine/host_loop.py` (`_push_combat_render_data:1298`
drops `frames_table`; one `_h.frame_view_set(frames.viewing_set())` per
frame before the reconcile).
Tests: create `tests/unit/test_frames_rows.py`; R8 replay.

**Interfaces:**
- Produces: `_h.frame_of_set(set_handle) -> tuple[int, float, float, float]`
  (sys id or -1, anchor), `_h.frame_offset(a_handle, b_handle) -> tuple|None`
  (`frames.offset_between`'s rule: same set → zeros; both ids ≥ 0 and
  equal → `b.anchor - a.anchor`; else None), `_h.frame_view_set(set|None)`,
  `_h.frame_view_handle() -> int` (-1 none). C: `frames_rows::frame_of`,
  `frames_rows::offset_between`, `frames_rows::view_handle()`.

- [ ] **Step 1: tests.** `test_frames_rows.py`:
  `test_row_frame_equals_python_frame_of` (every set of R8's scenes: same
  sharing classes, same anchor hex), `test_offset_between_matches_python`,
  `test_mark_mapped_repushes`, **`test_set_rename_repushes_frame`** (Review
  Focus 5: rename a mapped set to an unmapped name → own frame; every
  `frame_offset` against its former siblings is None), `test_reset_cache_repushes`,
  `test_view_handle_tracks_push`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** `test_frames_rows.py`, R8 replay,
  `test_system_frames.py`, `test_render_feeds_by_frame.py`,
  `test_presentation_feed_vectors.py`, `test_k2_rest_vectors.py`, the tree
  guards.
- [ ] **Step 5: commit.**

---

## Track B — the held sim stages

### Task B1: Release the environment stages

**Files:** `host_bindings.cc` (`combat_defensive_cloak_step:24650`,
`combat_warp_states_step:24737`, `combat_nebula_step:25817`,
`combat_radiation_step:25890`, `combat_tractor_force_step:25961`);
`native/src/combat` (`warp_in_step.h/.cc`: `warp_in_step_all`); a comment
at `combat_motion_publish:24802` naming ruling 5.
Tests: create `tests/unit/test_stage1112_release_sites.py`.

**Interfaces:**
- Produces: `std::vector<WarpStepRefused> warp_in_step_all(Mirror&,
  TransformStore&, const std::vector<std::int64_t>& handles, double dt)`
  (`WarpStepRefused { std::int64_t handle; WarpRefusal why; std::int64_t
  not_stock; }`, in handle order); each binding = gather, ONE
  `released_compute(ComputeSite::<Site>, [&]{ return <one library call>; })`,
  apply.

- [ ] **Step 1: tests** (non-launch, `sdk_ai_world` scenes as
  `test_stage4d_*` build them): for each of Cloak, WarpStates, Nebula,
  Radiation, Tractors: `test_<site>_compute_is_released` (probe armed:
  `released[site] == calls[site] > 0`), `test_<site>_throw_abandons_cleanly`
  (probe throw at the site: `RuntimeError`, effect queue unchanged, the
  next call works). gtest `WarpInStepAll` (refusals in handle order equal
  the per-handle loop's).
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the new file, `test_stage4d_defensive_cloak.py`,
  `test_stage4d_warp_state_step.py`, `test_stage4d_nebula_tracker.py`,
  `test_stage4d_radiation_driver.py`, `test_defensive_cloak.py`,
  `test_warp_state.py`, `test_radiation.py`, `test_nebula.py`,
  `test_native_k1_holds_gil.py`, `ctest -R WarpInStepAll`, the tree guards.
- [ ] **Step 5: commit.**

### Task B2: K4 released, the native step scan

**Files:** `host_bindings.cc` (`combat_step_scan:27935` takes no list and
walks `native_roster::Ships`; `combat_step_frames` deleted (A3);
`combat_k4_eligible:27991` released); `engine/appc/native_combat.py`
(`step_scan()` no argument: `_StepScan.ships` read once with
`combat_roster_object_list("ships")`; `_current_scan()` keyed on the
serial; `step_scan(ships)` callers `:11400`, `:11533`, `:11535`, `:11726`
updated); `engine/host_loop.py:1227` (`step_scan()`).
Tests: R7 replay; `test_stage1112_release_sites.py` (K4 cases); every test
calling `step_scan(` with a list (grep) migrated to build the scene so the
roster is that list.

**Interfaces:** `native_combat.step_scan() -> _StepScan`;
`native_combat._current_scan() -> _StepScan`; `_h.combat_step_scan(obj_kind,
kind_shift) -> (sets, fresh_exclusions)`.

- [ ] **Step 1: tests:** `test_k4_compute_is_released`,
  `test_k4_throw_abandons_cleanly`, `test_step_scan_order_is_iter_ships`
  (scan dump ships == `[slot(s) for s in iter_ships()]` with a rock and a
  row-less double).
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** R7 replay, the new cases,
  `test_native_k4_eligibility.py`, the migrated files, the tree guards.
- [ ] **Step 5: commit.**

### Task B3: The proximity table native, the report released

**Files:** `native/src/host/proximity_pass.cc` / `proximity_pass_core.h`
(the BUILD in C: `_levels`, `_build`, `_want`, `location_is_stored` ported
over C-API reads in the same order; the table a C++ struct holding the
check and object references (GC-traversed: they can be in cycles, 8a
precedent) and plain arrays; the report released at
`ComputeSite::ProxReport`); `engine/appc/proximity_table.py` (`_Table`,
`_levels`, `_build`, `_rebuild`, `_build_pass` deleted; `install_pass`
registers RUN / FINISH only; `reusable_table()` a readback);
`host_bindings.cc` `transform_proximity_report:22345` (kept for its other
callers, if any (grep); else deleted);
`tests/unit/test_stage4_exit_no_python_ship_pass.py` (launch list: EDIT
ONLY — the proximity build growers leave `REMAINING`).
Tests: R6 replay, `test_proximity_pass_vectors.py`, `test_stage1112_resets.py`.

**Interfaces:** `_h.proximity_install(run, finish, observe=None)`;
`_h.proximity_table_rows() -> list[tuple]` (R6's row format);
`_h.proximity_table_clear()`.

- [ ] **Step 1: tests:** R6 replay against `proximity_table_rows()`;
  `test_prox_report_is_released`; `test_proximity_epoch_moves_on_death`
  (R6's trace: the tree release then the set removal, unchanged);
  `test_stage1112_resets.py::test_proximity_table_cleared_by_reset`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `test_proximity_table.py`,
  `test_proximity_doors.py`, `test_proximity_check_evaluator.py`,
  `test_native_proximity_pass_quiet.py`, `test_proximity_pass_differential.py`
  (grep first), `ctest -R ProximityPass`, the tree guards.
- [ ] **Step 5: commit.**

### Task B4: The AI walk guard and ops counter; A+B pins

**Files:** `native/src/host/aitree.cc` (`enter_core`: a `NoPythonScope`
around each core segment; every `HostBridge` op runs under
`AllowPythonScope`; `aitree_bridge_counts()` gains `ops_last_tick`,
`ops_max_tick`); `CLAUDE.md` untouched (END).
Tests: create `tests/unit/test_ai_walk_no_python_scope.py`.

**Interfaces:** `aitree_bridge_counts()["ops_last_tick"]: int`,
`["ops_max_tick"]: int`.

- [ ] **Step 1: tests:** `test_stock_trees_walk_under_the_guard` (the 33
  SDK AI scripts' smoke scenes from `test_ai_sdk_scripts_vectors.py`'s
  builder, Debug build: no abort, vectors unchanged),
  `test_ops_per_tick_counted` (a FedAttack walk: `ops_last_tick > 0`,
  `ops_max_tick >= ops_last_tick`).
- [ ] **Step 2: run; expect FAIL** (counter missing).
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the new file, `test_ai_walk_vectors.py`,
  `test_ai_sdk_scripts_vectors.py`, `test_ai_walk_nothing_due_no_python.py`,
  the tree guards.
- [ ] **Step 5: commit; then the Track A+B review.**

### Checkpoint 1 (controller; headless, no Mark)

- [ ] Golden A/B against `ca70fd81b`: identical.
- [ ] R6, R7, R8 and every pre-existing vector replay; the A+B focused set
  green. Red → stop, diagnose, report.

---

## Track C — collisions, debris, ghosts

### Task C2: Debris chunks native

**Files:** `native/src/combat` collision store (`ChunkRow` gains
`vel[3]`, `ang[3]`, `rot[9]`, `mass`, `radius`, `scale`, `centroid[3]`,
`set`, `iid`, `parent_masked`, `origin_obj_id`, the live order); create
`native/src/host/debris_chunks.{h,cc}` (exact-FP: the tick);
`engine/appc/debris_chunk.py` (`DebrisChunk` a thin class over the record:
getters read it (C getters); `spawn:126` keeps its parent reads and S2
draws, then `_h.chunk_spawn`; `tick:205`, `push_transform:236`,
`_integrate_rotation:191`, `_live`, `live()`, `clear:273` → the bindings);
`engine/appc/collision_state.py` (`push_chunk` / `register_chunk` /
`release_chunk` for chunks deleted: the record is the row);
`engine/host_loop.py:11308` (`_h.chunks_tick(dt)`); `tests/helpers/in_flight.py`.

**Interfaces:** `_h.chunk_spawn(chunk_obj, iid, origin_ship, cells, mass,
radius, scale, centroid, loc, rot9, vel, angular, obj_id, set) -> key`;
`_h.chunks_tick(dt) -> None` (eviction → renderer destroy, integration,
mask release, transform push, hide outside the viewed frame);
`_h.chunks_live() -> list` (objects, order); `_h.chunks_clear(destroy:
bool)`; `DebrisChunk.GetWorldLocation()` etc. read the record by key.

- [ ] **Step 1: tests:** R3 replay (chunk half);
  `test_stage1112_resets.py::test_chunks_cleared_by_reset`;
  `tests/unit/test_debris_chunk.py` migrated (same assertions, readbacks).
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** R3, `test_debris_chunk.py`,
  `test_collision_state.py`, `test_native_collision_pieces.py`,
  `test_collision_vectors.py` (R2: chunk scenes unchanged), the tree guards.
- [ ] **Step 5: commit.**

### Task C3: Rock ghost pairs native

**Files:** create `native/src/host/rock_ghosts.{h,cc}` (exact-FP);
`engine/rocks/death.py` (`_ghosts`, `_advance_ghosts:330`,
`_remove_entries` for ghosts deleted; `_ghost:321` masks then
`_h.ghosts_add(objs)`; `advance` calls `_h.ghosts_advance(dt)` then the
countdown); `engine/appc/collisions.py` (`ghost_peer_gone:165`,
`spheres_clear:185` kept for other callers only if grep finds one; else
deleted with their tests migrated); `tests/helpers/in_flight.py`.

**Interfaces:** `_h.ghosts_add(objs: list) -> None` (every pair, in
`_ghost`'s order, `time_left = breakup.kGhostMaxTime`);
`_h.ghosts_advance(dt) -> None`; `_h.ghosts_entries() -> list[dict]`
(`{"a", "b", "time_left"}`); `_h.ghosts_clear()`.

- [ ] **Step 1: tests:** R3 replay (ghost half);
  **`test_ghost_peer_row_recycled_is_gone`** (Review Focus 4: a peer
  freed and its row reused → gone);
  `test_stage1112_resets.py::test_ghosts_cleared_by_reset`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement** (the unmask calls `EnableCollisionsWith` by
  attribute both ways, skipping a class without it, per-pair swallow
  `"rock piece collision mask"`; the separation swallow
  `"rock ghost separation"` fails open).
- [ ] **Step 4: build; run** R3, the rocks tests that touch ghosts (grep
  `_ghosts|ghost`), the tree guards.
- [ ] **Step 5: commit.**

### Task C1: Collision inputs from rows, the walk released per segment

**Files:** `host_bindings.cc` (`combat_coll_begin:26296`: no `frames` /
`consts` arguments; frames from `frames_rows`; constants from a pushed
table; the chunk tail appended from C2's live order; `begin`'s snapshot
and each `next()` released at `ComputeSite::Collisions`);
`engine/appc/native_collisions.py` (`constants()` → `push_constants()`
called at import and by every setter of those constants (grep);
`tick:185` drops `sets`, `set_frames`, the chunk loop); create
`tests/unit/test_collision_inputs_native.py`.

**Interfaces:** `_h.combat_coll_begin(dt, resolve_pairs, npc_shields_off,
player) -> list[(index, why)]` (the roster read natively);
`_h.coll_push_constants(dict)`; `native_collisions.push_constants() -> None`.

- [ ] **Step 1: tests:** `test_coll_begin_reads_frames_from_rows`,
  `test_constants_pushed_once_not_per_frame` (a profiler-free counter:
  `push_constants` not called by `tick`), `test_collisions_compute_released`
  (probe), R2 replay.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** R2, the new file,
  `test_native_collision_inputs.py`, `test_native_collision_geometry.py`,
  `test_collisions.py`, `test_collision_event.py`, `test_planet_collision_event.py`,
  the tree guards.
- [ ] **Step 5: commit.**

### Task C4 (CUT LINE): Impacts and grinds native, event posts as callouts

**Files:** create `native/src/host/collision_stops.{h,cc}` (exact-FP);
`engine/appc/native_collisions.py` (`_impact:299`, `_grind:340`,
`_points`, `_tangents`, `_Ref` deleted; `tick` = setup + `_h.collisions_run`;
`_ask:381` kept, called by the C loop); `engine/appc/collisions.py`
(`_trace_own_hull:91` deleted if no other caller (grep), else kept);
retire `tests/helpers/collision_oracle.py` / `collision_diff.py` (ruling
24; R2 replays stay); `tests/integration/test_native_collisions_differential.py`
(launch list: deleted with the oracle).

**Interfaces:** `_h.collisions_run(dt, ship_instances) -> list[tuple]`
(the hits `(a, b, contact, v_rel)` as `tick` returns them); callouts by
name at each call (`importlib`-free: the module from `sys.modules`, the C3
precedent): `engine.appc.collisions._emit_planet_collision(a, b)`,
`_emit_cloaked_collision(a, b)`, `_emit_object_collision(a, b, contact,
force, b_offset)`, `engine.appc.combat._apply_hit(...)` on a native
refusal, `engine.appc.native_collisions._ask(r, a, b, ship_instances,
dt)`.

- [ ] **Step 1: tests:** R2 replay; `test_impact_callout_order`
  (planet → cloaked → object A, B, then A's hit, then B's; no events for a
  chunk); `test_handler_change_seen_by_next_pair` (a planet-collision
  handler zeroes B's shields; the next pair reads it); a quiet pin
  `tests/unit/test_collisions_quiet.py::test_impact_enters_only_the_event_callouts`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement** (hull trace on the SIM pose via `mesh_queries`;
  the native damage entry with `_impact`'s arguments; `check_gameplay` and
  `step_memo.forget()` around each hit as `combat.apply_hit` does).
- [ ] **Step 4: build; run** R2, the new tests, `test_collision_scuff.py`,
  `test_collision_hull_wear.py`, `test_collision_sustained_contact.py`,
  `test_rock_shield_collision.py`, the tree guards.
- [ ] **Step 5: commit; then the Track C review.**

### Checkpoint 2 (controller; headless, no Mark)

- [ ] Golden A/B against `ca70fd81b`: identical.
- [ ] R2, R3, R6-R8 and every pre-existing vector replay. Red → stop.

---

## Track D — the render half

### Task D1: The render roster

**Files:** create `native/src/host/render_roster.{h,cc}`;
`engine/core/tracked_instances.py` (`_write` / `_take_over` also call the
roster doors; a row-less key counted); `engine/appc/native_render_feed.py`
(`_split_rowed:154`, `_glow_split:521`, `_emit_split:754` deleted;
`note_path:63` and the counts read native; `ships:277`, `glow:459`,
`cloak:174`, `running_levels:205`, `emitter_lights:804` take no pairs);
`host_bindings.cc` (`render_feed_*` iterate the roster;
`render_feed_forget` / `glow_forget` / `emitters_forget` inside `_drop`);
`engine/host_loop.py` (`_sync_instance_transforms:9986`: no `_pairs`, no
four prunes, no `xform_buf.prune` set; the force-python iids pushed once;
the session dicts pruned in the door callback); `tests/helpers/in_flight.py`;
retire `tests/helpers/render_feed_oracle.py` / `render_feed_diff.py`
(ruling 24) and `tests/unit/test_render_feed_diff_labels.py`;
`tests/integration/test_native_render_feed_differential.py` (launch list:
deleted with the oracle).

**Interfaces:** `_h.render_roster_set(handle, code)`,
`_h.render_roster_drop(handle)`, `_h.render_roster_clear()`,
`_h.render_roster_entries() -> list[tuple[int, InstanceId]]`,
`_h.render_roster_unrowed() -> int`,
`_h.render_roster_force_python(iids: list) -> list[tuple[ship, iid]]`
(the entries handed back for their Python bodies);
`nrf.ships(player_iid, player_interpolated, hd_boost, model_scale,
reset_cb) -> tuple[int, list]`, `nrf.glow(controllers, player, now,
player_throttle, player_warp) -> list`, `nrf.cloak(player)`,
`nrf.running_levels(cloak_fracs, now)`, `nrf.emitter_lights(ship_emitters,
player)`.

- [ ] **Step 1: tests:** create `tests/unit/test_render_roster.py`:
  `test_roster_order_equals_owner_map` (insert, overwrite in place, pop
  and re-insert, clear, `update`, `setdefault`), `test_unrowed_keys_counted`,
  **`test_render_roster_recycled_row_is_a_new_entry`** (Review Focus 4),
  `test_roster_audit_after_scripted_frames`; R1 replay;
  `test_stage1112_resets.py::test_render_roster_cleared_by_reset`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `test_row_iid_door.py`,
  `test_native_render_feed_gate.py`, `test_render_feeds_by_frame.py`,
  `test_emitter_lights_follow_parts.py`, `test_running_lights_host_push.py`,
  `test_cloak_refraction_push.py`, the tree guards.
- [ ] **Step 5: commit.**

### Task D2: The hide mask

**Files:** `render_roster` (the mask bits, `begin_frame(frozen)`, `flush`,
the cloak list pushed natively, item D reading the mask);
`engine/hull_visibility.py` (thin forwarders: `hide`, `hidden_iids`,
`hidden_for`, `flush`, `begin_frame`, `clear`); `engine/host_loop.py`
(`_push_cloak_refraction:992`, `_push_running_lights:905` lose their
`by_iid` / `hidden` sets; the warp hide per ship in
`_sync_instance_transforms` → one `_h.hide_warp(active)` per frame; the
frozen-frame branch of `_run_frame_sim` calls `begin_frame(frozen=True)`
instead of re-recording `session.warp_hidden_iids`; `_set_scope_visible`
writes the scope bit).

**Interfaces:** `_h.hide_begin_frame(frozen: bool)`,
`_h.hide_set(iid, reason: str, on: bool)`, `_h.hide_warp(active: bool)`
(the player in the viewed frame exempt, A3), `_h.hide_flush()`,
`_h.hide_hidden_iids(exclude: tuple[str, ...]) -> frozenset`,
`_h.hide_hidden_for(reason) -> frozenset`, `_h.hide_clear()`.

- [ ] **Step 1: tests:** `tests/unit/test_hull_visibility.py` migrated
  (same assertions); **`test_hide_mask_frozen_frame_keeps_warp_bit`**
  (Review Focus 2); `test_running_lights_zero_for_every_reason_but_cloak_and_spv`;
  `test_set_visible_pushed_only_on_change`; R1 replay;
  `test_stage1112_resets.py::test_hide_mask_cleared_by_reset`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `test_running_lights.py`,
  `test_cloak_refraction_push.py`, `test_running_lights_host_push.py`, the
  tree guards.
- [ ] **Step 5: commit.**

### Task D3: The native reconcile diff

**Files:** create `native/src/host/render_reconcile.{h,cc}` (exact-FP: the
scope arithmetic, `SHIP_DRAW_DISTANCE_GU` / `SHIP_DRAW_HYSTERESIS` pushed
from `render_scope` at import); `engine/host_loop.py`
(`_reconcile_runtime_instances:6904`: the viewed-frame branch calls
`_h.render_reconcile(cur_player, centre)` and applies its lists with the
unchanged `realize_set_objects` and teardown body; the no-view branch
unchanged).

**Interfaces:** `_h.render_reconcile(player, centre: tuple|None) ->
tuple[list[tuple[set, list[ship]]], list[tuple[ship, InstanceId]]]`
(realize per set in today's order, teardown in roster order; scope-bit
flips applied natively).

- [ ] **Step 1: tests:** create `tests/unit/test_render_reconcile.py`:
  `test_steady_state_returns_empty_lists`, `test_hysteresis_band`
  (shown at 1.05× limit stays, hidden at 1.05× stays hidden),
  `test_player_off_frame_realized_hidden`, `test_no_centre_realizes_viewed_set_only`,
  `test_sim_pose_not_drawn_pose`, **`test_render_reconcile_realize_before_capture`**
  (Review Focus 1); R1 replay; `tests/unit/test_reconcile_runtime_ships.py`
  migrated.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, the tree guards.
- [ ] **Step 5: commit.**

### Task D4: Backdrop memo; K2's view offset

**Files:** `engine/host_loop.py` (`_aggregate_backdrops:6025` memo keyed
`(set handle, r.procedural_sky_enabled(), id(model))`; the `set_backdrops`
push skipped when the memo returned the same list object);
**only if spec §16 Q1 = unify:** `native/src/combat/src/k2_beams.cc`
(`queue_contact` takes the instance's `sim_view_offset` at presentation,
not the set's `frames.view_offset` at begin) and
`tests/unit/test_native_present_queue.py` `[shift-*]` re-pinned (launch
list: EDIT ONLY; the controller runs it), the ruling named in the commit.

**Interfaces:** `host_loop._backdrop_memo_clear()` (reset_mission_state).

- [ ] **Step 1: tests:** `tests/unit/test_aggregate_backdrops.py` gains
  `test_memo_hit_skips_projection`, `test_toggle_change_misses`,
  `test_set_change_misses`, `test_model_reload_misses`; K2: R11 replay
  (`test_k2_rest_vectors.py`) must stay green.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `test_appc_backdrops.py`,
  `test_k2_rest_vectors.py`, `test_presentation_feed_vectors.py`, the tree
  guards.
- [ ] **Step 5: commit.**

---

## Track E — other per-frame feeds

### Task E1: The audio attached-source table and pump

**Files:** create `native/src/host/audio_attach.{h,cc}` (exact-FP; calls
`AudioSystem::set_position` / `set_velocity` / `is_finished` through the
host's audio instance); `engine/audio/attached_sources.py` (`_attached`,
`_Entry`, `pump`'s body deleted; `attach` / `detach` / `owner_frame` /
`pump` / `reset_for_tests` forward; `node_world_position` kept for its
other callers (`TGSoundAction._node_position`, `TGSound.Play`));
`tests/helpers/in_flight.py`.

**Interfaces:** `_h.audio_attach(pid, owner)` (owner with an Object row),
`_h.audio_attach_node(pid, node)` (any other node: its `GetWorldLocation`
read through the C-API each pump, counted), `_h.audio_detach(pid)`,
`_h.audio_pump(dt)`, `_h.audio_attached() -> list[int]` (pids, order),
`_h.audio_attach_counts() -> dict` (`{"python_nodes": n}`),
`_h.audio_attach_clear()`.

- [ ] **Step 1: tests:** R4 replay; `tests/audio/test_attached_sources.py`
  migrated; **`test_audio_record_owner_row_recycled_drops`** (Review Focus
  4); `test_reattach_keeps_position`; `test_cross_frame_node_dropped`;
  `test_stage1112_resets.py::test_audio_records_cleared_by_reset`;
  `tests/unit/test_audio_pump_quiet.py` (a pump over row records enters no
  Python frame).
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `tests/audio/test_audio_frames.py`,
  `tests/audio/test_tg_sound.py`, `tests/audio/test_tg_sound_region.py`,
  `tests/audio/test_warp_sounds_attached.py`, the tree guards.
- [ ] **Step 5: commit.**

### Task E2: Contact refresh native

**Files:** create `native/src/host/contacts_refresh.{h,cc}` (exact-FP);
`engine/appc/perception.py` (`refresh_distances:288` forwards; `_surface_gu`
kept for `perceived_by` and `measure_surface_gu_to`).

**Interfaces:** `_h.contacts_refresh(contacts: tuple, observer) -> tuple`.

- [ ] **Step 1: tests:** R5 replay; create
  `tests/unit/test_contacts_refresh_native.py`:
  `test_contact_shape_allows_copy` (Contact is a frozen dataclass with no
  `__post_init__`, no `InitVar`, every field `init=True`),
  `test_absent_ship_keeps_same_record_object`, `test_planet_record_kept` (Corrected at END, ruling M1: a planet's contact record is kept, never re-measured),
  `test_records_equal_dataclasses_replace`; `tests/unit/test_contacts_refresh_quiet.py`.
- [ ] **Step 2: run; expect FAIL.**
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `test_contact_refresh.py`,
  `test_perceived_by.py`, `test_contact_index.py`, the tree guards.
- [ ] **Step 5: commit.**

### Task E3: The rating's App callbacks as C methods

**Files:** `engine/appc/subsystems.py` (`GetCombinedConditionPercentage:953`
→ a `c_getters` fixed entry); `engine/appc/ships.py`
(`StartGetSubsystemMatch:2133`, `GetNextSubsystemMatch`,
`EndGetSubsystemMatch` → C methods; the CT → class table from
`engine.appc.subsystem_types` pushed at import); `native/src/host/method_getters.cc`
or a new `native/src/host/subsystem_match.{h,cc}`; `engine/appc/c_getters.py`.

**Interfaces:** unchanged Python signatures; the iterator a C object
(`GetNextSubsystemMatch(it)` → next or None; `None` filter → empty).

- [ ] **Step 1: tests:** R9 replay; `tests/unit/test_subsystem_match_iteration.py`
  unchanged and green; `test_c_getters.py` (the new entries).
- [ ] **Step 2: run; expect FAIL** (R9's C-method assertion).
- [ ] **Step 3: implement.**
- [ ] **Step 4: build; run** the above, `test_ai_sdk_scripts_vectors.py`,
  `test_ai_walk_vectors.py`, the tree guards.
- [ ] **Step 5: commit.**

### Task P: D+E pins, exit-test edits

**Files:** create `tests/unit/test_render_half_quiet.py` (a steady frame:
no per-ship Python frame under `_reconcile_runtime_instances` (Corrected at END: "no per-ship Python frame", not "no Python frame"),
`_sync_instance_transforms`, `_push_cloak_refraction`,
`_push_running_lights` below their entries); `tests/unit/test_stage4_exit_no_python_ship_pass.py`
(launch list: EDIT ONLY: render-half and audio entries leave its
exclusions where the run now shows none); drift tests of recorders whose
Python source is now deleted (R1, R2, R3, R4, R5, R6, R7) removed, replays
kept (the 8 / 9+10 end precedent).

- [ ] Write → run the non-launch pins and the tree guards → commit; then
  the Track D+E review.

---

## END (controller; Mark)

- [ ] Docs: the spec's Outcome; the programme spec's stage list (Stage
  11+12 status); CLAUDE.md: a new "Stage 11+12" row (released sites, the
  guard, the store off-main rule, frames on the Set row, the render roster
  and hide mask, native reconcile, audio pump, contacts; contracts R1-R9;
  T inputs), the "Stage 9+10" row's "`release_tree` + proximity build stay
  Python (Stage 11)" corrected (`release_tree` stays; the build is native),
  the "Ship running lights" row's hide rule (by construction now), the
  "Frame profiler" doc's new compute rows; `perf-register.md` new SIG.
  Row budgets: `tests/docs/test_doc_consistency.py`.
- [ ] Golden A/B against `ca70fd81b`: identical.
- [ ] Every vector replays (R1-R9 and all pre-existing).
- [ ] The launch tier with Mark's consent (spec §11 list).
- [ ] Release captures with consent: `combat_stress` 128 profiler + py-spy
  (C-664..C-667's recipe), release points per tick, AI ops per tick, B2d
  py-spy (ruling 22).
- [ ] Mark's live check (spec §11 list).
- [ ] The merge gate when Mark says merge (`scripts/gate_merge.sh`, once).

---

## Self-review (done)

- **Spec coverage:** §4 A1-A3 → Tasks A1-A3; §5 B1-B4 → B1-B4; §6 C1-C4 →
  C1-C4; §7 D1-D4 (+ §7.5) → D1-D4; §8 E1-E3 → E1-E3; §9 → Task 0; §10 →
  CP1 / CP2; §11 → P and END; §12 → Global Constraints; §13 rulings 1-27
  are carried by the tasks that touch their areas (ruling 24's
  retirements in C4 and D1; 22 and 25 at END; 13 in D4 gated on §16).
- **Types:** `ComputeSite` names and indices (A1) used by B1-B3, C1;
  `frames_rows` (A3) by B2, C1, C2, D1, D3, E1; `render_roster` (D1) by D2,
  D3; `_h.frame_view_set` pushed in A3, read by D3 and E1.
- **Review Focus:** each of the five lines has its named test in its
  owning task (A3, D2, D3, C3 / D1 / E1, and the per-table reset tests).
- **Proportion:** signatures, test names and assertions only; no bodies.
