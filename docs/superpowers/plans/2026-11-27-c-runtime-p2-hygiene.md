# C runtime phase 2: hygiene — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pay down what C runtime phase 2 left behind, without changing behaviour. In order: every UNCHECKED off-main writer checked or classified; every frozen oracle replaced by a recorded vector in one format, then deleted; `native/src/host/host_bindings.cc` split into per-system translation units; the test-only API trimmed; and the parked HYGIENE minors closed.

**Architecture:** Nothing new is designed. Thread checks follow CPA-53 and the T20-48 source-order guard. Vectors use `tests/helpers/contract_vectors.py`, extended with one oracle-retirement entry point, following the precedent of "freeze -> record -> retire" (ruling 24: `collision_diff.py`, `timer_diff.py`, `damage_queue_diff.py`). The split follows the existing `dauntless::host::<family>::install(m)` pattern (`kernel_drivers`, `render_feeds`, `set_frames`, ...). Every slice leaves the branch green and mergeable on its own.

**Tech Stack:** C++17/20 (`native/src/host`), CPython 3.11 C API, pybind11, Python 3.11, pytest, gtest, `tests/helpers/contract_vectors.py`, `tools/golden_ab.py`.

**Inputs (read-only; D = `.superpowers/sdd/2026-11-21-c-runtime-phase2-native-objects/`):** `D/minors-triage.md` (the 38 HYGIENE rows, buckets H1-H7), `D/final-review.md` (I1 context, "Fine to defer"), `D/final-fix-wave-report.md` (Concerns 1 and 6), `D/final-fix-wave-rereview.md` + `D/final-fix-wave-recheck.md` ("out of scope, for the ledger"), `D/cpa-review-20-Z2-X.md` (m-8, m-9, m-10), `D/cpa-review-20-M.md` (m-2, m-3), `D/progress.md` (Rulings T20-41..49, "dict-swap" :1237), `D/t20-Z2-report.md` (B6 "not mechanical"). The new workspace is **H** = `.superpowers/sdd/2026-11-27-c-runtime-p2-hygiene/` (the controller creates it). Briefs, reports, scratch inventories and the END behaviour list (`H/end-behaviour-list.txt`) go there, never in the tree.

**Pacing.** The phase stops when usage reaches about 85% of the weekly budget, so it may not finish. Tasks are ordered by value, and every slice is a complete, mergeable unit. Session estimates are per implementer session, before review. The total is about 42. If the cap is near after Task 2's slice 2.9, the controller may jump to Task 3: the split is Mark's first-named item, and its slices are cheap to stop between.

## Global Constraints

- **Branch and tree.** Branch `ws/p2-hygiene` (off `release/0.4` at `e67a5073d`), worktree `.claude/worktrees/native-app-stage0`, Debug build in `build/`. Unlike phase 2, the branch is **never broken**: every slice ends green on its focused tests and is mergeable by itself.
- **Behaviour.** No stock behaviour change. The only allowed differences are listed here, and each one is added to `H/end-behaviour-list.txt` as it lands:
  - the off-main refusals Task 1 adds (under the T20-41 precedent);
  - deleted TEST-ONLY surface (Task 4);
  - the minors Task 5 names one by one.
  On the main thread, the SDK surface (names, signatures, return values, `is` identity, event order) is unchanged.
- **Vectors.** New vectors are recorded from the frozen oracle at the slice's starting HEAD, so a vector equals today's behaviour. If a vector disagrees with the C path when it is recorded, that is a **STOP**: a behaviour difference, which goes to Mark through the controller. Never re-record an existing vector (any file already under `tests/fixtures/`, the `k1_dispatch/` set and `ai_walk_vectors/` included). If one moves, STOP, diagnose and report. No golden moves.
- **Programme rules that still apply.**
  - **CPA-53, thread first.** A writer checks the main thread before any arity check, conversion or write. pybind argument conversion before the lambda body is accepted (D1149).
  - **CPA-66, copy first.** Never hold a pointer into a row or C table across Python or an allocation. Any new C read that builds Python objects gets a gc-callback test with the read called bare.
  - **CC-2.** While an oracle exists, a binding it names is rebound in the oracle's own globals in the same commit.
  - **CC-5.** Every fact is computed before the first write, and statement order is binding when code moves.
  - **CC-6.** A recorder or counter keeps its keys: deleting dead code never changes a recorded dict's shape.
  - **Mutation harness.** `cp` the file to a backup, make the edit, `sleep 1.5`, rebuild with `cmake --build build -j 6`, check the build log shows the object recompiled, run, `cp` the backup back, `touch`, rebuild, and `diff` to prove the restore is byte-identical.
  - **No doc-text pins.** A test never pins a docstring or comment: fix the doc and drop the pin.
  - **Lookup-guard floors only go down.** A per-file floor moves with its code; the total never rises.
- **Build.** Only `cmake --build build -j 6` in this worktree. A CMake reconfigure is allowed (a new source file needs one); never change `CMAKE_BUILD_TYPE`. Never use a bare `-j`.
- **Tests.**
  - Run focused files by literal path. Never a directory except `tests/docs`, and never an empty file list, which runs the whole suite.
  - Every slice also runs the cheap guards: `tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py tests/unit/test_isinstance_guard.py tests/unit/test_state_probe.py tests/unit/test_offmain_ratchet.py tests/unit/test_native_lookup_guard.py tests/unit/test_raw_entry_guard.py tests/unit/test_engine_imports_no_oracles.py tests/unit/test_p2_exit.py tests/unit/test_method_table.py`.
  - Run with `-W error::pytest.PytestUnraisableExceptionWarning`. Never `uv run --active`.
  - No gate runs before the phase END; implementers never run either gate.
  - A deleted or renamed test has its entries removed from `tests/gate_tiers/deep_pytest.txt` (deletions only, order kept). The lists are regenerated only at END, from a consented full gate.
  - Convert tests **in place**, keeping file and function names where possible, so the deep-tier entries stay valid and the merge tier does not grow.
- **Git.**
  - Commit with `git commit -F <file>`, staging with explicit pathspecs. Every message ends with:
    `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
    `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`
  - **Banned** (CLAUDE.md "Shared checkout"): `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Also never `git show X:path > path`: restore by `cp` from your own backup.
  - Never commit `.superpowers/`. Tell every subagent the same.
- **Never launch the game.** No interactive run. A headless run (perf pair, the launch tier's game runs) happens only at END, and only with Mark's consent.
- **Docs.** A slice updates every CLAUDE.md row and `docs/reference/engine/` page that names what it moves or deletes. CLAUDE.md is at 1197 of 1200 lines (`tests/docs` enforces this), so an edit may not grow it net. Line-number references to moved code are dropped, not renumbered.

## Review Focus

1. **Off-main checks (Task 1).** A check placed after a conversion, an arity test or the first write is CPA-53's defect. Each new REFUSES door needs either an armed pin that sees the write or a source-order entry, and the mutants must be killed.
2. **Vectors (Task 2).** A vector must come from the oracle, agree with C at record time, and cover every case kind the deleted differential covered. A unit test retired with its oracle must name the vector case or the C pin that now carries its claim. Watch for coverage silently shrinking: a fuzz loop replaced by a handful of fixed cases is a stated decision, never a quiet one.
3. **The split (Task 3).**
   - Registration order must be preserved: each `install(m)` call sits exactly where its block was. Check overloads, pybind docstrings and `dir()`.
   - Compile flags: a moved file is never put on `DAUNTLESS_HOST_EXACT_FP_SOURCES` (`host_bindings.cc` is not on it, so FMA contraction and Debug optimisation must not change).
   - Static-initialisation order: a moved namespace-scope object with a dynamic initialiser that reads another translation unit's object is a STOP.
   - A helper that changes from anonymous to external linkage is the only declaration change allowed.
4. **Deletions (Tasks 4-5).** Nothing in `engine/`, `App.py` or `tools/` may lose a name it still uses: run the import sweep and `rg` the name. A deleted seam must also leave `in_flight.TEST_SEAMS` / `HELPER_SEAMS` and the ratchet.

---

## Task 1: The UNCHECKED writers, checked or classified (CPA-53)

**Why first:** these are threading-readiness holes the merge accepted as debt (Ruling T20-46). Two of them, `rng_get_random_number` and `rng_seed`, are bound straight into `App.py` (`:1051`, `:1054`), so a mod thread reaches them. The work is small, per-door, and leaves `test_offmain_ratchet.py` with two lists.

**Rule per door.** Read the body first.
- **Check it** if it writes state a released compute, a kernel or a roster reads, or a runtime counter or once table. Put `store_offmain::require_main("<name>")` first (in a raw `PyMethodDef` function, `main_first`, before arity and conversion), and move it to `REFUSES` with an argument shape.
- **Classify it** in `ALLOWLIST` with a reason category (`READ`, `TIERC`, `SEAM`, `ANYTHREAD`, `QUEUED`, ...) only if a written reason holds, with `file:line` evidence beside the entry. TIERC needs an `rg` of the container's readers showing no released compute reads it.
- **STOP** for any door with a production caller that legitimately runs off the main thread. engine/ starts only log_tee's follower; check the CEF, audio and worker callbacks anyway.
- **Pin it.** Each new REFUSES door gets an armed `OFF_MAIN` pin in `tests/unit/test_kernel_drivers_native.py` (`_armed_writers` / `_writers_read`, with a distinct pre-value the first write would change) where the write is observable. Otherwise it gets an entry in the source-order guard (`tests/unit/test_native_k1_holds_gil.py` `_MAIN_FIRST_LAMBDAS` / `_MAIN_FIRST_FUNCTIONS`).
- **Shrink the floor.** Each slice lowers `len(UNCHECKED) <= N` to its new count. `_UNCHECKED_AT_MERGE` stays as it is.
- **Record behaviour changes.** Each SDK-reachable door that newly refuses goes on `H/end-behaviour-list.txt`.

### Slice 1.1: the game RNG, P, and the kernel session doors (~1 session)

**Files:**
- Modify `native/src/host/game_rng.cc` (`rng_get_random_number`, `rng_seed`, `rng_setstate`, `rng_randrange`, `rng_uniform`, `rng_gauss`, `rng_choice_index`).
- Modify `native/src/host/presentation_rng.cc` (`presrng_reset`, `presrng_scope_enter`, `presrng_scope_exit`, `presrng_set_log`, `presrng_test_hooks`).
- Modify `native/src/host/host_bindings.cc`:
  - `combat_k1_session_tractor`: an explicit `main_first` as `tractor_fn`'s first statement (the re-check's item);
  - `combat_k0_begin`, `_k0_end`, `_k0_abandon`;
  - `combat_k1_begin_dumb`, `_begin_fire`, `_begin_pump`, `_begin_system`, `_begin_tractor`, `_k1_end`, `_k1_abandon`;
  - `combat_k2_begin`, `_k2_end`, `_k2_abandon`, `_k2_drain`, `_k2_take_hits`;
  - `combat_k3_end`, `_k3_abandon`.
- Modify `tests/unit/test_offmain_ratchet.py`, `tests/unit/test_kernel_drivers_native.py`, `tests/unit/test_native_k1_holds_gil.py`.

That is 30 names.

- [ ] **Step 1: generalise the source-order guard.** Turn `_MAIN_FIRST_LAMBDAS` into `(file, name)` pairs: the `source` fixture reads the named file. That lets `game_rng.cc`'s and `presentation_rng.cc`'s doors be listed. Run the file and confirm it is green with no new entry yet.
- [ ] **Step 2: the RNG doors, `rng_get_random_number` and `rng_seed` first.**
  - Precedent: T20-41, "a mod firing from a thread now raises (it was unsafe before)".
  - Reason: by AB-2 a mod thread is a real off-main caller, and an off-main draw silently desyncs the seeded, vector-bound stream. Refusing makes that loud.
  - Callers first: `rg -n "rng_|GetRandomNumber|SetRandomSeed" engine App.py tools tests`. A test that draws from a thread on purpose is updated and named in the report.
  - Pins: an armed pin where the state is observable (`rng_state()` unchanged after the refused call), and source-order entries for every raw function.
- [ ] **Step 3: P.** Read `presentation_rng.cc` first. The scope depth is **per thread** (`test_the_scope_depth_is_per_thread_in_c`), so `presrng_scope_enter` / `_exit` may be honestly `ALLOWLIST` (thread-local state). `presrng_set_log` / `_test_hooks` may be `SEAM`. Write the evidence beside each entry.
- [ ] **Step 4: the kernel session doors and the tractor.** Check all of them. For a begin, arm the session depth; for an end or abandon, an open session's records; for `_take_hits`, the hits list.
- [ ] **Step 5: mutants.** Kill both mutants (check removed, then check after the first write) for `rng_get_random_number`, `rng_seed`, `combat_k1_session_tractor`, `combat_k2_begin` and `combat_k0_end`.
- [ ] **Step 6: test and commit.**
  - Focused: `tests/unit/test_game_rng.py tests/unit/test_presentation_rng_native.py tests/unit/test_k1_session_native.py tests/unit/test_native_tractor.py tests/unit/test_kernel_drivers_native.py tests/unit/test_native_k1_holds_gil.py tests/unit/test_death_cascade.py`, plus the cheap guards.
  - Vectors that draw the game RNG: `tests/unit/test_ai_walk_vectors.py tests/unit/test_p2_contracts_a.py tests/unit/test_p2_contracts_b.py`. **None may move.**
  - Commit `fix(native): the game RNG, P and the kernel session doors check the main thread first (CPA-53)`.

**Exit:**
- `UNCHECKED` has 98 entries or fewer.
- No vector moved.
- The END list names GetRandomNumber / SetRandomSeed (`App.py`) refusing off the main thread.

### Slice 1.2: the rest of host_bindings.cc (~1.5 sessions)

**Names (52).** All in `host_bindings.cc`, except `combat_k2_present_constants`, which is in `k2_present.cc`:
- **Collision store (10):** `combat_coll_add_overlay`, `_clear`, `_end`, `_forget`, `_reset_frame_skips`, `_roster`, `_set_disabled`, `_set_on`, `_set_overlay`, `_set_pieces`.
- **Compute and damage (4):** `combat_compute_take`; `combat_dmg_damage_system`, `_set_condition`, `_set_max_condition`.
- **Effect queue (5):** `combat_effect_clear`, `_post`, `_post_native`, `_post_typed`, `_take`.
- **Counter resets (10):** `combat_field_reset_counts`; `combat_k0_reset_counts`, `_k1_reset_counts`, `_k2_reset_counts`, `_k3_reset_counts`, `_k4_reset_counts`; `combat_sensor_reset_skip_counts`, `combat_step_reset_counts`, `combat_subsys_skip_counts_reset`, `combat_memo_clear`.
- **K2 presentation (1):** `combat_k2_present_constants`.
- **Motion publish (4):** `combat_motion_publish`, `_published_clear`, `_published_close`, `_published_open`.
- **Registration and rows (4):** `combat_register`, `combat_unregister`, `combat_row_bind`, `combat_subsys_roster`.
- **Torpedoes (5):** `combat_torp_add`, `_clear`, `_drop`, `_reorder`, `_set_visual`.
- **Fire sync (1):** `fire_sync_target_subsystem`.
- **Sensor kernel (4):** `sensor_kernel_can_detect`, `_latch_restore`, `_occ_blocked`, `_set_latched`.
- **Set index (4):** `set_index_forget_set`, `_reset`, `_set_delete_me`, `_write_contacts`.

**Files:** `native/src/host/host_bindings.cc`, `native/src/host/k2_present.cc`, and the three test files of 1.1.

- [ ] **Step 1: classify before editing.**
  - The `combat_coll_*` writers are guarded today by the compute tripwire only, the `transform_offmain_clear` class: check them.
  - `combat_dmg_*` may be QUEUED (deferred off the main thread by design, like `subsystem_set_condition`). Probe it: if an off-main call queues and leaves the record untouched, it is `QUEUED` with that probe as evidence. Otherwise check it.
  - `sensor_kernel_can_detect` / `_occ_blocked` write memos and caches: check them.
  - Write each decision with its evidence in `H/u2-classification.md`.
- [ ] **Step 2:** implement the checks. Add each to `REFUSES` with a shape, plus armed pins or source-order entries. Lower the floor.
- [ ] **Step 3: mutants.** Two mutants each for one door per group: `combat_coll_set_on`, `combat_effect_post`, `combat_k2_reset_counts`, `combat_register`, `combat_torp_add`, `sensor_kernel_occ_blocked`, `set_index_write_contacts`.
- [ ] **Step 4: test and commit.**
  - Focused: the 1.1 test files plus `tests/unit/test_collision_doors_native.py tests/unit/test_collision_vectors.py tests/unit/test_native_can_detect.py tests/unit/test_set_index.py tests/unit/test_combat_drain_native.py tests/unit/test_native_damage_queues.py tests/unit/test_fire_sync_native.py tests/unit/test_torpedo_scan_conformance.py tests/unit/test_seam_clear_drift.py`.
  - Also every file `rg -l` finds for the 52 names in `tests/`.
  - Commit `fix(native): the collision, effect, counter, registration, sensor-kernel and set-index writers check the main thread first`.

**Exit:** `UNCHECKED` has 46 entries or fewer; `H/u2-classification.md` written.

### Slice 1.3: the other files, the mislabels, and the list's end (~1.5 sessions)

**Names (46), by file:**
- `articulation_native.cc`: `art_attribution_forget`, `art_set_mount_part`.
- `debris_chunks.cc` / `breakup_native.cc`: `chunk_spawn`, `chunk_spawn_from_parent`.
- `collision_stops.cc`: `collisions_reset_stop_counts`.
- `combat_drain.cc`: `combat_unregister_handle`.
- `contacts_refresh.cc`: `contacts_refresh`, `contacts_refresh_reset_counts`.
- `countdown_walks.cc`: `lifetime_advance`, `lifetime_register`, `lifetime_reset`, `rock_death_advance`, `rock_death_begin`, `subsys_cascade_advance`, `subsys_cascade_reset`, `subsys_cascade_schedule`.
- `damage_queues.cc`: `dq_vd_queue_scuff`.
- `death_walk.cc`: `death_begin`.
- `dev_log.cc`: `dev_reset_swallowed` (dev_log.h says "Main thread or not", so this is likely `ANYTHREAD`).
- `native_base.cc`: `native_own_xform`, `native_release`, `native_set_handle`. A free is recorded under the GIL on any thread by design, so `native_release` is likely `QUEUED` or `ANYTHREAD`: read `native_base.cc` first.
- `objects_native.cc`: `object_delete_me`, `object_forget_deleted_all`, `object_forget_deleted_with_sets`.
- `properties_native.cc`: `property_set_slot0`.
- `proximity_pass.cc`: `proximity_touch`.
- `rock_ghosts.cc`: `ghosts_add`, `ghosts_advance`, `ghosts_clear`.
- `rocks_native.cc`: `ship_maybe_become_rock`.
- `ship_motion_native.cc`: `helm_fly`, `helm_seed_ship`.
- `tick_queues.cc`: `tickq_clear`, `tickq_drain_conditions`.
- `torpedoes_native.cc` (+ `weapons_native.cc`): `torpedo_init`, `torpedo_park`, `torpedo_register`, `torpedo_set_members`, `torpedo_unpark`.
- `travel_native.cc`: `dash_start_set_course`, `warp_set_system_bodies`, `warp_silence_ship_weapons`.
- `watcher_native.cc`: `watcher_set_members`. Its docstring says main thread first, but no shape reached the check: find a shape that does, or fix the order.
- `class_facts.cc`: `weapon_kind_of_class`.
- `weapons_native.cc`: `weapon_tractor_sync`.

**Also:**
- **The re-review's mislabels.** `aitree_tick_all` refuses only after its arity check: move the check first and put it in `REFUSES`. `cloak_ships_current` (RENDER) and the `bench_*` entries (PURE / RENDER) that only read are relabelled `READ`.
- **Close the list.** With `UNCHECKED` empty, delete `UNCHECKED`, `_UNCHECKED_AT_MERGE` and the floor. `test_every_binding_is_proven_allowlisted_or_unchecked` becomes "every binding is in `REFUSES` or `ALLOWLIST`" (rename it in place and drop its old deep-tier entry if it has one). Update the module docstring.

- [ ] **Steps:**
  - Classify, then check, pin and run mutants as in 1.2. Mutants: one door per file group, at least eight.
  - Focused: the files `rg -l` finds for the 46 names in `tests/`, plus `tests/unit/test_ai_walk_nothing_due_no_python.py`, which pins `aitree_tick_all`.
  - Commit `fix(native): the last UNCHECKED writers check the main thread first or are classified; the ratchet has two lists`.

**Exit:**
- Every callable is in `REFUSES` or `ALLOWLIST`.
- The END list has every new SDK-reachable refusal.
- The hygiene ledger closes final-review Concerns 1 and the re-check's `combat_k1_session_tractor` item.

---

## Task 2: Frozen oracles to recorded vectors, then deleted

**Why second:** this is the biggest maintenance win.
- Several oracles are **text** coupled to live engine code. `start_firing_oracle.py` / `oracle_bodies.py` recompile bodies against live module globals; `event_bus_oracle.py` compares itself with `events.py`. Others read `host_bindings.cc`'s source.
- So every engine edit, and the Task 3 split, has to keep them in sync. Retiring them first also frees TEST-ONLY bindings for Task 4.

**Inventory** (`ls tests/helpers`; `tests/unit/test_state_probe.py` `_ORACLE_FILES` = every `oracle_*.py` + `cloak_warp_oracle.py` + `nebula_radiation_oracle.py`):
- the 34 `oracle_*.py`;
- `beam_blockers_oracle.py`, `cloak_warp_oracle.py`, `debris_spawn_oracle.py`, `event_bus_oracle.py`, `fire_glue_oracle.py`, `impulse_oracle.py`, `method_flag_oracle.py`, `nebula_radiation_oracle.py`, `preprocessor_glue_oracle.py`, `proximity_oracle.py`, `rock_breakup_oracle.py`, `rock_death_oracle.py`, `ship_motion_oracle.py`, `start_firing_oracle.py`, `transform_buffer_oracle.py`, `warp_path_oracle.py`, `k1_reference.py`;
- two Python copies still in `engine/`: `engine/appc/subsystems.py:37-100` (`target_offset_world`, `_is_own_mount`, `body_point_world`) and `engine/appc/ai_optimized.py` (`_phase_key`, `_phase_factor`, `Phased.GetNextUpdateTime`: H5 row A41).

That is 51 oracle files plus the two engine copies. The AI walker is already a vector (`tests/helpers/ai_walk_vectors.py`, `tests/fixtures/ai_walk_vectors/`); `glue_observers.py` and `ai_walk_spy.py` are observers, not oracles. Both stay.

**Not an oracle (stays):**
- `tests/helpers/game_rng_ref.py`: a 25-line reference to CPython's own `random` module, which is the spec the C RNG matches, not a frozen copy of deleted engine code.
- The py15 lifter's `test_py15_stock_oracle.py`, which is unrelated.

Both are named in 2.14's exception list.

**ONE format, ONE harness.** Generalise `contract_vectors.py`. A vector file is `tests/fixtures/<family>_vectors.json.gz` holding `{"format": "<family>/1", "cases": {<case>: <canonical trace>}}`: the per-case document `record_case` already writes, with floats by hex, labels in first-seen order, gzip mtime 0. A case is the trace the deleted differential compared, so the C arm's canonical output is held to it.

**Conversion rule for each user of an oracle:**
- **(a) Differential:** oracle arm vs C arm on the same inputs. Replay the C arm against the recorded case. The recording run runs both arms and asserts they are equal.
- **(b) Reference in an assertion:** `want` from the oracle, `got` from C. `want` comes from the vector case.
- **(c) Subject:** the test exercises the oracle's own behaviour. If a C entry exists, retarget the same assertion to it; it must pass unchanged. Otherwise delete the test, naming the vector case or C pin that carries its claim in the commit message. If none carries it, add a C-side test that reaches the behaviour naturally, or report the gap: never delete silently.
- **(d) Driver:** oracle code drives a scene, e.g. `k2_rest_scenes.py`'s `oracle_k0.step_every_weapon`, `golden_fight.py:472`'s `_owg._emitter_in_arc`. Replace it with the C entry. Any existing vector or golden that then moves is a STOP.
- **(e) Text-sync test:** the oracle compares itself with live engine text. Delete it with the oracle; its purpose ends.

**Cases and size.**
- Record exactly the cases and seeds the test runs today. A test that draws fresh seeds per run records a fixed set; name its size in the module docstring.
- Long fights: store full rows when the file stays at or under 1 MB. Past that, store a per-tick sha256 of the canonical row text, plus full rows every 60th tick and on the first and last tick, so a difference still names its window.
- Trim cases, never case kinds, to keep a file under 1 MB. If it is still over 1 MB, commit it and flag its size in the hand-back for Mark (Mark 2026-11-27: "measure per oracle; flag >1 MB").

**Per slice:**
- Record first, mutation-proving each new file: plant one mutation in the C code it pins, show the replay FAILS, restore and prove the restore. Then delete each oracle whose last importer is gone (`rg -lw <module> tests tools`), removing it from `test_state_probe.py` (`_ORACLE_FILES`' explicit names, `_ALLOWED` rows) and from 2.0's `_ORACLES_LEFT`.
- The recording commit names the HEAD it recorded at.
- After deletion the recorder is REPLAY ONLY: recording mode without a reference raises "REPLAY ONLY: a re-record needs Mark's consent".

### Slice 2.0: the harness, the shrink-only oracle list, and the engine copies out (~1 session)

**Files:**
- Modify `tests/helpers/contract_vectors.py`.
- Create `tests/unit/test_contract_vectors_oracle_case.py` and `tests/unit/test_no_frozen_oracles.py`.
- Modify `engine/appc/subsystems.py` (delete `:31-100`'s `_RESOLVE`, `target_offset_world`, `_is_own_mount`, `body_point_world`, and any import only they used), `tests/helpers/oracle_subsystem_mount.py` (receives them verbatim; CC-2: it binds their names), `tests/helpers/oracle_k2.py:103`, `tests/helpers/oracle_k3.py:399`, `tests/helpers/k1_reference.py:126`.
- Modify the test users of the engine copy:
  - `tests/unit/test_manual_aim.py`, `test_part_for_mount.py`, `test_physical_parent_consumers.py`, `test_native_k3_dispatch.py` (`:536` patch list, `:1286`), `test_native_weapon_geometry.py`, `test_torpedo_picked_offset.py`, `test_native_projectile_geometry.py`, `test_native_k2_dispatch.py` (`:996`), `test_target_offset_articulation.py`, `test_native_posed_flag.py`.
  - Where a C entry answers (`_h.combat_test_target_offset_world`), use it; where the test is the oracle's subject, use the moved oracle copy.
- Modify the comments in `engine/manual_aim.py:203` and `engine/appc/part_severance.py:140`.
- Modify `engine/appc/ai_optimized.py` (A41) and its readers (`rg -n "_phase_key|_phase_factor|Phased" tests engine`).

**Interfaces** (produced):

```python
# tests/helpers/contract_vectors.py
class VectorStop(AssertionError): ...      # a record-time disagreement: STOP -> Mark
def oracle_case(target: Path, name: str, fmt: str, live, reference=None) -> None:
    """live(): today's C run, canonical (norm/hexify'd). reference(): the frozen
    oracle's run (present only while the oracle exists).
    Recording (RECORD_ENV names target): both run; canon(reference()) != canon(live())
    raises VectorStop naming first_difference; else record_case(target, name, ref, fmt).
    Recording with reference=None raises 'REPLAY ONLY: a re-record needs Mark's consent'.
    Replay: the stored case's text must equal dumps(canon(live())) (compare's message);
    a missing file or case FAILS (never skips); a format mismatch FAILS."""
def load_cases(target: Path) -> dict: ...   # per-process cache of {"format", "cases"}
```

`run_recorder(test_file, file_name)` is unchanged; it is the recorder tool body for every new file.

- [ ] **Step 1.** `test_contract_vectors_oracle_case.py` (RED first). Recording with an agreeing reference writes the case; a disagreeing reference raises `VectorStop` naming the path; replay passes, then fails on a planted one-ulp change; a missing case fails, never skips; `reference=None` while recording raises REPLAY ONLY; the bytes are deterministic, so two records give identical bytes. Then implement.
- [ ] **Step 2.** `test_no_frozen_oracles.py`: `_ORACLES_LEFT = frozenset({...the 51 files...})`. It asserts that the set of oracle files on disk is a subset of `_ORACLES_LEFT`, that no listed file is missing (a stale entry), and that no `engine/**/*.py` defines `target_offset_world`, `body_point_world`, `_phase_key` or `_phase_factor` (AST, not grep). Each later slice removes its names; 2.14 empties the set.
- [ ] **Step 3: move the mount copy.** Move it into `oracle_subsystem_mount.py` verbatim, repoint every user above, and keep each test's assertions. The users run green.
- [ ] **Step 4: A41.**
  - STOP if any production or SDK path reaches `Phased.GetNextUpdateTime`. Check `rg` over engine/ and the SDK via `tools/dev_sdk.py`.
  - Otherwise the Python copy leaves engine/. Its test readers (`test_avoid_obstacles_sdk_cadence`, `k1_fight.py:~844`, `in_flight.py`, `test_avoid_obstacles_engine_node.py`) take the C value, retargeting under (c). The oracle-only cadence claims become a small vector, `tests/fixtures/ai_phase_vectors.json.gz`, recorded from the copy first. Mutation-prove it on the C phase walk.
- [ ] **Step 5: test and commit.**
  - Focused: the files named above plus `tests/unit/test_native_weapon_geometry.py tests/unit/test_native_part_pose_geometry.py tests/host/test_native_torpedo_feed.py tests/host/test_native_posed_differential.py tests/integration/test_native_damage_differential.py` and the cheap guards.
  - Two commits:
    - `test(vectors): one oracle-retirement entry point and a shrink-only oracle list`;
    - `refactor: the Python mount transform and the avoid phase copy leave engine/ (final review triage, A41)`.

**Exit:** no Python copy of moved logic is left in engine/ (the plan anti-goal); the harness is pinned.

### Slice 2.1: the text oracles (fire glue, StartFiring, K1 glue, preprocessor glue) (~1.5 sessions)

**Oracles:** `start_firing_oracle.py`, `oracle_bodies.py`, `fire_glue_oracle.py`, `oracle_k1_glue.py`, `preprocessor_glue_oracle.py`, and `fire_diff.py`'s oracle arm. Several of these read `host_bindings.cc`'s source, which Task 3 would otherwise have to keep working.

**Test users:**
- `tests/unit/test_k1_session_native.py`, `test_launch_cache_native.py`, `test_native_start_firing.py`, `test_start_firing_kinds_native.py`, `test_stage5b_oracles.py`, `test_subsystems_hidden_native.py`;
- `test_fire_update_callable.py`, `test_fire_sync_native.py`, `test_combat_drain_native.py`, `test_native_tractor.py`, `test_native_deferred_frees.py`, `test_stage5b_fire_pin.py`, `test_preprocessor_entries.py`;
- and `fire_diff.py`'s users (`rg -lw fire_diff tests`).

**Fixtures:** `tests/fixtures/fire_effect_vectors.json.gz` (fire_diff's effect traces) and `tests/fixtures/fire_glue_vectors.json.gz` (the K1, fire and preprocessor glue cases).

- [ ] **Steps:**
  - Convert per rule (a)-(e). `test_stage5b_oracles.py` (the oracle-body text checks) is (e).
  - Record, then mutation-prove. Suggested C mutants: `startfire` in `host_bindings.cc`, and the FireScript Update `fire` namespace.
  - Delete the five oracle files and `fire_diff.py`'s oracle install path. Close H5 rows A56, B756 and B802c in the ledger.
  - Focused: the files above, plus every file that `rg -l` finds naming the deleted modules.
  - Commit `test(vectors): the fire, StartFiring and glue oracles become vectors; the text oracles are deleted`.

### Slice 2.2: the event bus oracle (~0.5 session)

**Oracle:** `event_bus_oracle.py` (1012 lines; `event_bus_diff.py`'s `"oracle"` impl).

**Users:** `tests/unit/test_event_bus_differential.py`, `tests/helpers/event_bus_diff.py`.

**Fixture:** `tests/fixtures/event_bus_vectors.json.gz` (every `CASES` entry and the seeded runs the test uses).

- [ ] **Steps:**
  - `test_oracle_bodies_match_the_python_still_in_events` is (e).
  - Mutation-prove on `native/src/host/event_bus.cc`.
  - Delete the oracle and `event_bus_diff`'s oracle impl entry.
  - Focused: the two files, plus `rg -l event_bus_diff tests`.
  - Commit `test(vectors): the event bus differential replays vectors; its oracle is deleted`.

### Slice 2.3: the two-arm fights (the ORACLE arm) (~2 sessions)

**What goes:**
- `tests/helpers/k1_fight.py`'s `ORACLE` arm: `install_oracles` (oracle_k0/k2/k3/k4) and `refuse_native_damage` (oracle_apply_hit).
- The ORACLE-arm halves of `k0_fight.py`, `k3_fight.py`, `posed_fight.py` and `motion_fight.py` where they mirror it.

**Users** (`rg -lw "ORACLE" tests/unit tests/integration tests/host`; confirm each means `k1_fight.ORACLE`):
- `tests/integration/test_native_k0_differential.py`, `test_native_k3_differential.py`, `test_native_articulation_differential.py`, `test_native_posed_differential.py`, `test_native_combat_step_differential.py`, `test_native_damage_differential.py`, `test_passive_weapons_differential.py`, `test_part_slots_oracle_differential.py`;
- `tests/host/test_native_k2_differential.py`, `tests/host/test_native_k3_differential.py`, `tests/host/test_native_posed_differential.py`;
- `test_native_can_detect_differential.py` if it uses the arm.

**Fixtures:** one per fight family, `tests/fixtures/fight_<k0|k2|k3|posed|articulation|combat_step|damage|passive|part_slots>_vectors.json.gz`. Per-tick rows or digests follow the size rule.

- [ ] **Steps:**
  - Record each two-arm test's ORACLE arm with the ON arm asserted equal.
  - Each test then runs the ON arm only (about half its time) against the vector, and keeps its other invariants (counts, "K1 ran", `k1_no_fire` zero).
  - Mutation-prove each fixture on its kernel: `k0_charging.cc`, `k2_beams.cc`, `k3_projectiles.cc`, `damage.cc` / `collision_stops.cc`, `articulation_step.cc`, `part_pose.cc`.
  - Delete `ORACLE`, `install_oracles`, `refuse_native_damage` and the arm plumbing. The oracle files stay for 2.4-2.7.
  - Run the golden fights' invariants: `tests/integration/test_golden_fights.py`. The controller notes that `k1_fight.py` / `posed_fight.py` changed for the post-Task-2 golden A/B checkpoint.
  - Focused: the files above plus `tests/integration/test_golden_fights.py tests/unit/test_native_k1_dispatch.py`. The 36 `k1_dispatch` fixtures must not move.
  - Commit per fight family, or two commits: `test(vectors): the <family> differential replays the oracle arm's recording; the ORACLE arm is deleted`.

### Slice 2.4: K0 (~1 session)

**Oracle:** `oracle_k0.py`.

**Users:**
- `tests/unit/test_native_k0_patches_not_honoured.py`, `test_torpedo_tube_reload.py`, `test_torpedo_fired_event.py`, `test_torpedo_tube_invariants.py`, `test_native_k0_dispatch.py`, `test_weapon_power_factor.py`, `test_torpedo_reload_event.py`;
- `test_native_k2_dispatch.py`, `test_native_k0_mirror.py`, `test_switch_deleted.py`, `test_torpedo_reload_power_banking.py`, `test_native_k1_dispatch.py`, `test_weapons_native.py`;
- helpers `k0_fight.py`, `k2_rest_scenes.py` (driver, d: `k2_rest_vectors.json.gz` must not move), `state_probe.py`, `k1_fight.py`.

**Fixture:** `tests/fixtures/k0_kernel_vectors.json.gz`. Mutant: `native/src/combat/src/k0_charging.cc`.

- [ ] **Steps:**
  - Convert per the rule and record. Replace `k2_rest_scenes`' driver with the C K0 step; STOP if `k2_rest_vectors` moves.
  - Delete `oracle_k0.py`.
  - Focused: the users above plus `tests/unit/test_k2_rest_vectors.py`.
  - Commit `test(vectors): K0's oracle becomes vectors and is deleted`.

### Slice 2.5: K2, the beam blockers, and the weapon and strip geometry (~1.5 sessions)

**Oracles:** `oracle_k2.py`, `beam_blockers_oracle.py`, `oracle_strip_geometry.py`, `oracle_weapon_geometry.py`. `oracle_subsystem_mount.py` stays until its last importer goes (expected 2.9).

**Users:**
- K2: `tests/unit/test_manual_aim.py`, `test_beam_feed_blocker.py`, `test_native_beam_geometry.py`, `test_native_k2_dispatch.py`, `test_phaser_impact_at_beam_on.py`, `test_target_offset_articulation.py`, `test_native_present_queue.py`, `test_presentation_observer_rows.py`, `tests/host/test_native_beam_feed.py`, `tests/host/test_native_torpedo_feed.py`, `tests/integration/test_phaser_damage_applied_through_apply_hit.py`, `tests/integration/test_beam_blocking_python.py`.
- Blockers: `tests/unit/test_beam_blockers.py`, `test_native_k2_refusals.py`, `test_native_k2_blocker.py` (the CLAUDE.md "bit-exact differential"), `tests/integration/test_weapon_kernel_refusals.py`.
- Geometry: `tests/unit/test_property_set_orientation.py`, `test_native_weapon_geometry.py`, `test_native_k2_bindings.py`, `test_native_tractor.py`, `test_arc_gate.py`, `test_bank_aim_world.py`, `test_strip_geometry_native.py`.
- Helpers: `golden_fight.py:86,472` (driver, d), `posed_fight.py`, `k2_rest_scenes.py:63`, `k3_fight.py`, `k1_fight.py`.

**Fixtures:** `k2_kernel_vectors.json.gz`, `beam_blocker_vectors.json.gz`, `weapon_geometry_vectors.json.gz`.

**Mutants:** `k2_beams.cc`, `beam_block.cc`, `weapon_geometry.cc`.

- [ ] **Steps:**
  - Convert, record, mutation-prove, delete the four oracles.
  - `golden_fight.py`'s arc check moves to the C geometry. The golden invariants must stay green; the controller lists it for the A/B checkpoint.
  - Focused: the users above.
  - Commit `test(vectors): K2, the blockers and the weapon geometry oracles become vectors and are deleted`.

### Slice 2.6: K3, K4, incoming torpedoes, target-dead, k1_reference (~1.5 sessions)

**Oracles:** `oracle_k3.py`, `oracle_k4.py`, `oracle_incoming.py`, `oracle_target_dead.py`, `k1_reference.py`.

**Users:**
- K3: `tests/unit/test_collision_radius_scale.py`, `test_native_k3_dispatch.py`, `test_torpedo_picked_offset.py`, `test_cross_set_interaction_gate.py`, `test_projectiles_hit_point_shape.py`, `test_native_projectile_geometry.py`, `test_torpedo_advance.py` (subject, c), `test_torpedo_broadphase.py`, `test_torpedo_subsystem_homing.py`, `test_torpedo_guidance_fidelity.py`, `test_torpedo_shield_impact_vfx.py`, `test_torpedo_decal_emission.py`, `tests/integration/test_torpedo_hit_point_on_mesh.py`.
- K4: `tests/unit/test_damage_eligibility.py`, `test_native_k4_eligibility.py`, `test_native_k3_refusals.py`, `tests/integration/test_frame_tripwire.py`.
- Incoming torpedoes: `tests/unit/test_torpedo_scan_conformance.py`, `test_incoming_torps.py`.
- k1_reference: `tests/unit/test_native_weapon_geometry.py`.

**Fixtures:** `k3_kernel_vectors.json.gz`, `k4_eligibility_vectors.json.gz`, `incoming_torpedo_vectors.json.gz`.

**Mutants:** `k3_projectiles.cc`, `k4_eligibility.cc`, `torpedo_table.cc`.

- [ ] **Steps:** convert, record, mutation-prove, delete. Commit `test(vectors): K3, K4 and the torpedo references become vectors and are deleted`.

### Slice 2.7: damage (apply_hit, death) (~1 session)

**Oracles:** `oracle_apply_hit.py`, `oracle_death.py`.

**Users:**
- `tests/unit/test_combat_primary_for_dispatch.py`, `test_apply_hit_splash_radius_override.py`, `test_native_k3_dispatch.py`, `test_apply_hit_intensity.py`, `test_apply_hit_state_diff.py`, `test_native_k2_dispatch.py`, `test_apply_hit_articulated_splash.py`, `test_torpedo_decal_emission.py`, `test_apply_hit_splash.py`, `test_subsystem_takes_full_residual.py`, `test_apply_hit_routing.py` (subject, c), `test_native_death_throes.py`;
- `tests/integration/test_damage_severity_sequence.py`, `test_splash_attribution_galaxy.py`, `test_native_damage_differential.py`, `test_combat_routes_through_host_io.py`;
- helpers `k1_fight.py`, `oracle_subsystem_mount.py`.

**Fixture:** `apply_hit_vectors.json.gz` (hits, splash, routing and death throes).

**Mutants:** `collision_stops.cc` `native_hit`, `death_native.cc`.

- [ ] **Steps:** convert, record, mutation-prove, delete. Commit `test(vectors): the damage oracles become vectors and are deleted`.

### Slice 2.8: motion (~1.5 sessions)

**Oracles:** `oracle_motion.py`, `ship_motion_oracle.py`, `impulse_oracle.py`. Also `golden_fight.py`'s `python_motion` arm (`ARMS`, `ORACLES`) and `motion_fight.py`'s oracle path.

**Users:**
- `tests/unit/test_set_velocity_reseeds_law.py`, `test_native_motion_publish.py`, `test_native_motion_kernel.py`, `test_stage7c_control_fields.py`, `test_native_motion_driver.py`, `test_motion_acceleration.py`, `test_ship_motion_api_native.py`, `test_native_rock_drift.py`, `test_motion_vector_reseed.py`, `test_tractor_in_motion_stage.py`, `test_stage4d_angular_ownership.py`, `test_native_motion_differential.py`, `test_impulse_degradation_motion.py`, `test_ship_motion_drift.py`;
- `test_native_impulse_fractions.py`, `test_checkpoint_a_c_lookups_a8b.py`, `test_impulse_online_fraction.py`, `test_impulse_fractions_fused.py`, `test_motion_power_factor.py`;
- `tests/host/test_player_control_hardpoints.py`, `tests/integration/test_e1m2_station_drift.py`, `tests/integration/test_golden_fights.py`;
- helpers `motion_stage.py`, `motion_fight.py`, `golden_fight.py`.

**Fixtures:**
- `motion_kernel_vectors.json.gz`;
- `impulse_vectors.json.gz`;
- `golden_motion_branches_vectors.json.gz`. This is the `python_motion` arm's rows for `motion_branches`, a new fixture, not a golden. `test_motion_branches_rows_are_the_recorded_rows` becomes the native arm replayed against it. The golden A/B (native arm only) is untouched.

**Mutants:** `motion_step.cc`, `impulse.cc`.

- [ ] **Steps:**
  - Convert, record, mutation-prove, delete.
  - `test_golden_arm_is_native_only` becomes `ARMS == {"native": ON}`, in place.
  - Commit `test(vectors): the motion oracles and the golden python_motion arm become vectors and are deleted`.

### Slice 2.9: articulation and posed parts (~1 session)

**Oracles:** `oracle_articulation.py`, `oracle_push_all.py`, `oracle_part_pose.py`, `oracle_part_slots.py`, then `oracle_subsystem_mount.py` (its last importer, `posed_fight.py`, goes here).

**Users:**
- `tests/unit/test_in_system_warp_parts_hold.py`, `test_articulation_states.py`, `test_articulation_inputs_pushed.py`, `test_ai_tree_construction_calls.py`, `test_subsystem_stage_events.py`, `test_part_pose_native.py`, `test_part_slots_native.py`;
- `test_native_weapon_geometry.py`, `test_damage_queues_posed_mount.py`, `test_native_posed_flag.py`, `test_native_part_pose_geometry.py`;
- `tests/host/test_native_torpedo_feed.py`, `tests/integration/test_native_articulation_differential.py`, `tests/integration/test_part_slots_oracle_differential.py`;
- helpers `posed_fight.py`, `articulation_stage.py`.

**Fixtures:** `articulation_vectors.json.gz`, `part_pose_vectors.json.gz`, `subsystem_mount_vectors.json.gz`.

**Mutants:** `articulation_step.cc`, `part_pose.cc`, `part_slots.cc`, `weapons_native.cc` THE MOUNT.

- [ ] **Steps:** convert, record, mutation-prove, delete. Close C36 and E10 in the ledger (the Object differential's hand list; `effect_split`'s lost-observer guard, whose five users retire here or earlier). Commit `test(vectors): the articulation and mount oracles become vectors and are deleted`.

### Slice 2.10: sensors (~1 session)

**Oracles:** `oracle_sensor_detection.py`, `oracle_sensor_contacts.py`, `oracle_sensor_bands.py`, `oracle_sensor_occlusion.py`, `oracle_perception.py`.

**Users:** `tests/unit/test_native_can_detect.py`, `test_sensor_rowless_counter.py`, `test_sensor_sweep_native.py`, `test_sensor_band_methods_native.py`, `test_native_combat_math.py`, `test_perception_native.py`, `test_contacts_refresh_native.py`, `tests/integration/test_native_can_detect_differential.py`.

**Fixture:** `sensor_vectors.json.gz`.

**Mutants:** `sensor_detect.cc`, `perception_native.cc`, `sensor_contacts_native.cc`.

- [ ] **Steps:** convert, record, mutation-prove, delete. Commit `test(vectors): the sensor oracles become vectors and are deleted`.

### Slice 2.11: getters, facts and routes (~1 session)

**Oracles:** `oracle_app_getters.py`, `oracle_slot_getters.py`, `oracle_class_facts.py`, `method_flag_oracle.py`, `oracle_globals.py`, `oracle_host_walks.py`, `oracle_sdk_routes.py`, `oracle_torpedo_visual.py`.

**Users:**
- `tests/unit/test_stage7b_torpedo_c_reads.py`, `test_stage5a_node_getters.py`, `test_native_avoid_scan.py`, `test_stage4b_row_getters.py`, `test_stage4b_death_family.py`, `test_stage4b_condition_getters.py`, `test_stage4b_relative_position.py`, `test_stage4b_store_getters.py`, `test_stage4a_getter_differential.py`;
- `test_class_facts_native.py`, `test_isinstance_guard.py`, `test_row_plan.py`, `test_ai_method_names_native.py`, `test_stage910_method_flags.py`, `test_mirror_globals_native.py`, `test_stage4c_host_walks.py`, `test_k1_sdk_routes_native.py`, `test_dewarp_drive.py`;
- `test_native_combat_k3_mirror.py`, `test_torpedo_visual_record_native.py`, `test_torpedo_render_marshal.py`, `test_dynamic_light_render_marshal.py`, `tests/host/test_native_torpedo_feed.py`;
- helper `state_probe.py`.

**Fixtures:** `getter_vectors.json.gz`, `class_fact_vectors.json.gz`, `sdk_route_vectors.json.gz`, `torpedo_visual_vectors.json.gz`.

- [ ] **Steps:** convert, record, mutation-prove (one C mutant per fixture, e.g. `getters_rows.cc`, `class_facts.cc`, the `k1_sdk_routes` C API, `launch_cache.cc` / the torpedo visual record), delete. Commit `test(vectors): the getter, fact and route oracles become vectors and are deleted`.

### Slice 2.12: the world singletons (~1 session)

**Oracles:** `oracle_collisions.py`, `oracle_rocks.py`, `rock_breakup_oracle.py`, `rock_death_oracle.py`, `debris_spawn_oracle.py`, `proximity_oracle.py`, `transform_buffer_oracle.py`, `cloak_warp_oracle.py`, `nebula_radiation_oracle.py`.

**Users:**
- `tests/unit/test_native_collision_geometry.py`, `test_native_rock_plan.py`, `test_rock_breakup_native.py`, `test_rock_death_native.py`, `test_debris_spawn_native.py`, `test_proximity_cached_candidates.py`;
- `test_transform_buffer.py`, `test_interpolate.py`, `tests/host/test_native_interp_twin.py`, `tests/host/test_sim_pose_consumers.py`;
- `test_stage4d_warp_state_step.py`, `test_stage4d_defensive_cloak.py`, `test_nebula.py`, `test_stage4d_nebula_tracker.py`, `test_stage4d_radiation_driver.py`;
- helper `handover_smoother.py`.

**Fixtures:** `collision_geometry_vectors.json.gz` (not `collision_vectors`, which exists), `rock_plan_vectors.json.gz`, `debris_spawn_vectors.json.gz`, `proximity_candidates_vectors.json.gz`, `transform_buffer_vectors.json.gz`, `environment_step_vectors.json.gz` (cloak, warp states, nebula, radiation).

- [ ] **Steps:** convert, record, mutation-prove (one C mutant per fixture), delete. Commit `test(vectors): the world oracles become vectors and are deleted`.

### Slice 2.13: the warp path planner (~1 session)

**Oracle:** `warp_path_oracle.py` (1042 lines).

**Users:** `tests/unit/test_warp_path.py` (largely subject, c: its `_smooth_curve` monkeypatches reach only the oracle), `tests/unit/test_warp_path_native.py`, helpers `p2_travel_scenes.py` and `warp_planner_native.py`.

**Fixture:** `warp_path_vectors.json.gz`. **`p2_warp_path_vectors.json.gz` must not move.**

**Mutant:** `native/src/combat/src/warp_path.cc`.

- [ ] **Steps:**
  - Each fallback test that patches oracle internals is retired only if a C pin reaches the same fallback (`test_warp_path_native.py` "the C's fallbacks are pinned"). Name it; else add a C-side scene that reaches the fallback, or report the gap.
  - `p2_travel_scenes.py`'s use is a driver (d).
  - Delete the oracle. Commit `test(vectors): the warp path oracle becomes vectors and is deleted`.

### Slice 2.14: close-out (~0.5 session)

- [ ] **Step 1:**
  - `_ORACLES_LEFT` is empty. `test_no_frozen_oracles.py` now asserts that no `tests/helpers/*oracle*.py` exists except the named exceptions, each with its reason (`game_rng_ref.py`: CPython's stdlib, the spec; `test_py15_stock_oracle.py`: the py15 lifter).
  - `test_state_probe.py`'s `_ORACLE_FILES` and `_ALLOWED` are trimmed to nothing (or deleted, if the guard's oracle half has no subject left).
  - The `contract_vectors.py` module docstring states the one format.
- [ ] **Step 2: docs.**
  - CLAUDE.md rows that name oracles or Python references: "Native AI tree engine" (the "frozen oracle" and the "changes the oracle in the same commit" rule), "Beam blocking" ("Python reference and C++ port change together": now the vector), "Native ship motion" ("ship_motion.py stays the reference"), "Native combat mirror" ("keep Python copies").
  - The `docs/reference/engine/` pages that `rg -l "oracle"` finds.
  - CLAUDE.md must not grow.
- [ ] **Step 3:** run `tests/docs` and the cheap guards. Commit `docs: frozen oracles are retired; vectors are the reference`.

**Task 2 exit / CHECKPOINT H1 (controller):**
- every new vector replays;
- every existing vector replays unmoved (all `tests/fixtures/*_vectors*`, `p2_*`, the 36 `k1_dispatch` files, `ai_walk_vectors/`);
- the launch tier's pytest list;
- the golden A/B against `e67a5073d`, exactly as `D/end-run-brief.md` step 2, with Release trees, under Mark's standing A/B consent (if that consent does not cover this phase, ask before running);
- fixture growth reported: `du -sh tests/fixtures`, against 5.0 MB at the start.

---

## Task 3: Split host_bindings.cc into per-system translation units

**Why third:** this is mechanical and stops well between slices. Task 2 removed the oracles that read the file's source.

**The file today** (28,346 lines at `e67a5073d`):
- `:1-3069` is the renderer host: the anonymous-namespace renderer state, `init`, `shutdown` and `frame()`.
- `:3069-16927` holds the helper families.
- `:16927-28346` is `PYBIND11_MODULE`. Within it, `:16927-22553` are the renderer, window and CEF bindings; `:22553-28346` are the runtime bindings, which already call `<family>::install(m)` for 20 families at `:22630-22672`.

The split moves the **runtime** half. The renderer half stays as `host_bindings.cc`, the renderer host plus the module skeleton, unless the optional slice 3.13 is mechanical.

**The file map** (by the code's own banners; the line numbers are at `e67a5073d` and drift as slices land, so re-find them by banner):

| Slice | New file (namespace kept as-is) | Helper sections moved | Module-body block moved |
|---|---|---|---|
| 3.1 | `compute_release.{h,cc}` + `kernel_bindings.cc` | THE COMPUTE TIMERS (:4421), THE GIL RELEASE (:4482), THE GIL PROBE (:4642), THE COMPUTE TRIPWIRE count (:4700); THE KERNEL BINDINGS' BODIES `kbind` (:15977-16896) incl. step scan / K3 bindings | the `kbind` callers' m.defs that sit contiguously |
| 3.2 | `damage_bindings.cc` | Native damage (:5037), THE FROZEN ENTRY CONTRACT, THE FAST DAMAGE ENTRIES (:5368), THE REUSED CONTEXT, THE DAMAGE ENTRY (:5623) | their m.defs |
| 3.3 | `geometry_type_bindings.cc` | TGPoint3 (:5707) and TGMatrix3 (:5832) constructors; IsTypeOf `istype` (:8100-8379) | "Python-exact math (test bindings)" (:23039) + constructors' m.defs |
| 3.4 | `set_index_bindings.cc` | native set index (:6057), membership doors (:6278), rosters (:6643), `native_roster` (:7104), rock flag index copy (:7211), `set_iteration` (:7220), `cset` (:14467) | :23107-23339 (set index, membership doors, proximity epoch, rosters' handles, set order, host per-frame walks) |
| 3.5 | `ai_memo_bindings.cc` | AI memos (:7322), type layout facts (:7477), AvoidObstacles scan (:7572-8100), `rating` (:10378), `stockmemo` + `surfacememo` (:13039-13373) | :23339-23368 and the `avoid` block (:23507-23627); two installs if not contiguous |
| 3.6 | `fire_script_bindings.cc` | `fire` (:10710-13036), `fireupd` (:13375-13842), `firesync` (:15422-15721) | FireScript blocks (:23477-23507 and firesync's) |
| 3.7 | `preprocessor_entry_bindings.cc` | `ppentry` (:13844-14465) | its m.defs |
| 3.8 | `k1_session_bindings.cc` | fire fallbacks (:8465), StartFiring writes (:8577), K1 session (:8685-9331) incl. THE SDK ROUTES and `k1_sdk_routes` C API, `startfire` (:9342-9981) | the `combat_k1_*` / StartFiring m.defs |
| 3.9 | `proximity_query_bindings.cc` | `proxnear` GetNearObjects (:9983-10376); THE PROXIMITY REPORT (:4728) | their m.defs |
| 3.10 | `field_strength_bindings.cc` | `fieldstr` (:14529-15420): subsystems_hidden, far_tier inputs, the view, frames, belt, profile table, target, field_strength_at | its m.defs |
| 3.11 | `mesh_queries.cc`, `instance_ops.cc` | the bodies (:15740-15975); only if they compile with declarations of things already external, else they stay with the renderer half and the slice says why | none |
| 3.12a/b/c | `combat_mirror_bindings.cc`, `combat_session_bindings.cc`, `sensor_collision_bindings.cc` | K2 scan rows / step scan / post-walk delivery / K2 presentation (:4206-4421), collision step inputs (:4274), collision segment + coll.snapshot fault point (:4758-5037); K0 session begin (:5317); instance-dict reads (:5305) | :23627-28346 split at its family seams (mirror store and rows; K0-K4, tractor, motion and environment stages; sensor kernel, collisions, torpedo scan) |
| 3.13 (optional) | `render_bindings.cc` + `render_state.h` | renderer conversions (:3796-4206) | :16927-22553 — **only if** the anonymous renderer state becomes a named namespace with `extern` declarations and nothing else; else skip and say why |

**Rules for every split slice:**
- **One family per slice.** Each slice is one commit, or two if a shared-helper extraction comes first.
- **Moves only.** Code is moved, not edited. The only allowed changes are: an anonymous-namespace helper the moved code and the remaining code both use becomes a named namespace with a declaration in a header (put shared helpers in `host_bindings_shared.h` / `.cc` the first time one is needed); `#include`s; and one `void install(py::module_& m);` per block.
- **Keep namespace names** (`fire::`, `ppentry::`, `kbind::`), so the lookup guard's keys keep their qualified names and only the file part changes.
- **Registration order.** `<family>::install(m)` is called at the exact place its block was in `PYBIND11_MODULE`. A family whose m.defs are not contiguous gets one install per contiguous block (`install_memos(m)`, `install_avoid(m)`). Never reorder registrations: overload resolution and `m.attr` overwrites depend on the order.
- **CMake.** Add the file to `HOST_BINDINGS_SOURCES` in `native/src/host/CMakeLists.txt` (both targets compile that list). **Never** put it on `DAUNTLESS_HOST_EXACT_FP_SOURCES`: `host_bindings.cc` is not on it, so moving onto it would change FMA contraction and Debug optimisation and could move floats. Never name a file `getters_*.cc` (`tests/tools/test_exact_fp_sources.py` requires those on the list).
- **Static-initialisation order.** A moved namespace-scope object with a dynamic initialiser that reads another translation unit's object is a STOP.
- **The scanners.** Repoint every guard key to the new file in the same commit. That covers `tests/unit/test_native_lookup_guard.py`'s `(_HB + "<file>", "<ns>::<fn>")` rows and per-file floors (moved, never raised), `tests/helpers/isinstance_sites.py` / `test_isinstance_guard.py` ALLOW rows, `test_owned_field_guard_cxx.py`, `test_raw_entry_guard.py` and `test_native_k1_holds_gil.py`'s `_MAIN_FIRST_FUNCTIONS` files.
- **The snapshot.** Each slice compares `H/split-snapshot.json` before and after. This is a scratch tool in H, never committed: `python -c` importing `build/python/_dauntless_host` and dumping `sorted(dir(_h))` with each attribute's type name and `__doc__` (pybind docstrings carry signatures and overload order). The two must be identical. `test_offmain_ratchet.py` must pass unchanged, which proves `dir()` from the other side.
- **Docs and comments.** Repoint the references that name the moved section (`rg -n "host_bindings.cc" native/src engine docs/reference CLAUDE.md`), dropping line numbers. CLAUDE.md names it twice ("Native stock preprocessors" `stockmemo`; the CMake `/bigobj` comment's "~15k lines" is in CMakeLists.txt).
- **Tests per slice.**
  - The build, then the gtest binaries in process and whole, from the project root: `build/native/tests/host/host_tests`, `build/native/tests/combat/combat_tests`.
  - The cheap guards, `tests/tools/test_exact_fp_sources.py`, and the family's focused tests (`rg -l "<the family's binding names>" tests`).
  - The family's vectors. None may move.

### Slice 3.0: one source helper for the scanners (~0.5 session; tests only)

**Files:**
- Create `tests/helpers/host_sources.py`: `SPLIT` (an ordered tuple of `native/src/host` file names, starting `("host_bindings.cc",)`), `paths()`, and `text()` (the files concatenated in `SPLIT` order, each preceded by a `// FILE: <name>` marker line).
- Modify the 49 files `rg -l host_bindings tests tools` names: those that read the source go through `host_sources`. Some only mention it in a comment; leave those.

- [ ] **Steps:**
  - Repoint; every repointed file passes unchanged, with no code moved.
  - A scanner that depends on order or line position (for example "defined before the module") states the file it reads explicitly.
  - Each split slice appends its new file to `SPLIT`.
  - Commit `test(guards): the host-source scanners read through one helper`.

### Slices 3.1-3.12c (~0.5-1 session each; ~9 sessions)

- [ ] For each, in the table's order:
  1. snapshot;
  2. move, add CMake, reconfigure if needed, build;
  3. repoint scanners and docs;
  4. snapshot compare (identical);
  5. gtests, guards and focused tests;
  6. commit `refactor(host): <family> bindings move to <file> (no statement change)`.
- [ ] After 3.12c: record `wc -l native/src/host/host_bindings.cc` in the ledger, and the Debug rebuild time of one touched family file against the old monolith (one measurement each, `time cmake --build build -j 6` after a `touch`). H7 row A08 (`shuttle_native.cc` split) is judged here: split it only if it is over 3k lines and has two families; else close it with the reason.

### Slice 3.13 (optional): the renderer bindings (~2 sessions)

- [ ] **Precheck:** count the anonymous-namespace renderer globals the bindings at `:16927-22553` touch. Proceed only if the change is "anonymous namespace → `namespace dauntless::host::render_state` + `extern` declarations in `render_state.h`", with no statement edits. Else close with the count and the reason.

**Task 3 exit:**
- `host_bindings.cc` is the renderer host plus the module skeleton.
- Every runtime family is in its own file.
- The snapshot is identical to the `e67a5073d` one.
- `test_exact_fp_sources.py` is green.

---

## Task 4: The test-only API, trimmed

**Inventory first:**
- 219 `TEST-ONLY` markers in `native/src/host` (`rg -c TEST-ONLY native/src/host`). The largest counts: `host_bindings.cc` 19, `ai_native_objects.cc` 13, `rocks_native.cc` 10, `effect_drain.cc` 9, `damage_queues.cc` 9, `aitree.cc` 9.
- The ratchet's 42 `SEAM` entries, and `tests/helpers/in_flight.py` `TEST_SEAMS` (33) / `HELPER_SEAMS` (5).
- The 29 `TEST-FACING` aliases in `tests/unit/test_p2_exit.py`'s native_combat survivor dict.
- The 16 test-only top-level engine defs from the final review: re-run `/private/tmp/claude-501/final-review/testonlypy.py` if it still exists, else re-derive with an AST scan for engine defs with no engine/, App.py or tools/ reference.

### Slice 4.0: the inventory (~0.5 session; no code change)

- [ ] Write `H/test-api-inventory.md`. Each row: name, file, kind (binding / seam / alias / engine def), its users (`rg -lw` in tests, tools, engine, App.py), and a class:
  - **UNUSED:** no user left; Task 2 freed many.
  - **DUP→keeper:** two seams for one need.
  - **KEEP:** one seam per need, with the need named.
  - **ENGINE:** a production user exists, so it is not test-only. Its marker is wrong: fix the marker.
- [ ] No commit (H is never committed). The controller reviews the classes before 4.1.

### Slice 4.1: delete the UNUSED bindings and seams (~1 session)

- [ ] Delete the bindings and any C helper only they used, with their ratchet entries (`REFUSES` / `ALLOWLIST`), `TEST_SEAMS` / `HELPER_SEAMS` entries, `_REQUIRED_BINDINGS` rows (`rg -n _REQUIRED_BINDINGS`) and markers.
- [ ] Run the import sweep (as at END) and the cheap guards, plus `tests/unit/test_seam_clear_drift.py` and every test file the inventory lists for neighbouring KEEP rows.
- [ ] Commit `refactor(host): delete the test-only bindings and seams nothing uses`.

### Slice 4.2: fold the duplicate seams (~1 session)

- [ ] Repoint each DUP's users to its keeper, then delete the DUP (as in 4.1). Assertions are unchanged; a test whose claim changes shape is a STOP for that row.
- [ ] Commit `refactor(host): one test seam per need`.

### Slice 4.3: the aliases and the engine test-only wrappers (~1 session)

- [ ] Fold each `TEST-FACING` alias in `engine/appc/native_combat.py`: tests call `_h.<binding>` directly (or through one `tests/helpers` accessor when 5+ files use it). Delete the alias and its `test_p2_exit.py` survivor entry.
  - An alias that production calls by attribute (`host_loop` calling `nc.drain`) is not test-facing: it stays.
  - An alias a test patches to intercept a production call through it is not foldable: name it and keep it.
- [ ] Move or delete the 16 engine test-only wrappers. Moving one into `tests/helpers` is allowed only if it holds no logic the engine also runs.
- [ ] Commit `refactor: the test-facing aliases and engine test-only wrappers are folded into the tests`.

### Slice 4.4: one off-main helper (~0.5 session; tests only; H6 row A61)

- [ ] The 25 test files that define their own `_off_main` (`rg -l "def _off_main" tests`) use `tests/helpers/main_thread.off_main`. The assertions are unchanged.
- [ ] Commit `test: one off-main helper`.

**Task 4 exit:**
- Every remaining TEST-ONLY binding is KEEP with its need.
- The ratchet and the seam lists match `dir(_dauntless_host)`.
- The import sweep matches the baseline.

---

## Task 5: The remaining minors

Ordered by value: correctness first, lint last. Each item names its source row. A row closed with no tree change is recorded in the ledger with its reason.

### Slice 5.1: lifetime and ownership correctness (~1 session)

- [ ] **20-M m-3 + the M3 dict-swap residue** (`D/cpa-review-20-M.md` m-3; `D/progress.md:1237` Ruling T20-42).
  - Move `park_refs_body` (`ships_native.cc`, re-find it) onto `Ref`s for `side` and `kept` before the list allocations.
  - After each store that can run Python (a keep's old value's dealloc), re-read `d = exact_dict(o)`, as `unpark_refs_body` does, so later stores land in the live dict.
  - Test: an old keep whose `__del__` reassigns `ship.__dict__` mid-park; the later parked fields land in the new dict. This one is mutation-provable (the re-read removed).
- [ ] **Off-main Create leak** (`D/final-review.md` "Fine to defer"). A failed off-main `ShipClass_Create` / `SetClass_Create` leaves a half-built object in the ids strong table. Put the main-thread check first in the Create path, before any ids entry. Pin: 20 off-main creates give +0 strong entries. Add it to the END list.
- [ ] **20-M m-2:** pin `stale_owner` and `invalid` (`weapons_native.cc` `stale_reason`) if a reachable scene exists. `D/xb-revY-probes.py`'s P1 scene is the candidate. Else close with the reason.
- [ ] **CPA-40, the GC finaliser risk** (final review; re-review's log-thread note): no change; it stays a recorded END-review risk. Say so in the ledger.
- [ ] Focused: `rg -l "park_refs|unpark" tests/unit`, `tests/unit/test_native_weapon_geometry.py`, the ships create tests (`rg -l "ShipClass_Create" tests/unit | head` — pick the off-main ones), plus `tests/unit/test_p2_contracts_a.py tests/unit/test_p2_contracts_b.py` and the death_schedule replay (the parking vectors). Commit per item.

### Slice 5.2: dead code (H2 + the final review's dead C list) (~1 session)

- [ ] **H2 rows:**
  - A01: two unread interned `GetObjID` names (`objects_native.cc`, `host_bindings.cc` or its split file).
  - A11: `g_loc_verdicts` (`getters_relpos.cc`, `getters_internal.h`).
  - A43: `effect_drain.cc` `getattr_or_none`.
  - C37-C42: the six 20-G5b dead branches (`ArtShipState::unrepresentable` + the articulation 'state' refusal; `TorpedoTable::set_unrepresentable` + K3's flagged-field rule; the motion-point states + readers' refusals; Property `chains_ok` 0; `set_launch_module`'s dead-handle guard; a non-ship Object row's ship_target / manual-aim fields).
  - CC-6: recorders and counters keep their keys (an always-0 key stays).
- [ ] **The final review's list** (confirm each with `rg` across `native/` before deleting; the list came from a heuristic):
  - `native_base::shadow_of`;
  - `travel::start_flight`, `live_flight`, `ship_obstacles`, `ship_set_warp_state`;
  - `subsystems::get_condition`;
  - `ai_ids::clear_all`;
  - `ai_native_objects::node_record`, `condition_record`;
  - `condition_edges::own_dict_has`;
  - `cxx_errors::unraisable_from_current`;
  - `death_walk_core::evict_excess_hulks`;
  - `dev_log::log_once_text`;
  - `focus_edges::capture_count`;
  - `kernel_drivers::iids_stage`;
  - `presrng::draw_uniform`, `draw_gauss`;
  - `render_roster::item_name`;
  - `sensor_contacts::is_ship_object`.
- [ ] Tests: gtests, guards, and the vectors whose kernels lost a branch (K3, motion, articulation). Commit `refactor(native): delete dead C code`.

### Slice 5.3: helper dedupe (H3) (~1 session)

- [ ] **The H3 rows:**
  - A09: one `chain_exceptions` (three copies: `aitree.cc`, `event_bus.cc`, `shuttle_native.cc`).
  - A19: `frames_rows` and `world_location_doubles`.
  - A21: `torpedoes_native.cc`'s refusal copy goes to `refusals.h`.
  - A40: the three `ncall` helpers.
  - B754a: the fourth `log_swallowed` and the `main_only` copy are hoisted into `dev_log`.
  - B809b: the `rocks_native.cc` / `debris_chunks.cc` point, matrix and call helpers.
- [ ] **Rules:**
  - Each fold is behaviour-identical, CC-5 order kept.
  - Lookup-guard rows move with the code, and the floors do not rise.
  - FP-exact files stay exact: a helper folded into one file must be compiled with the flags of every file that used it. If they differ, keep two copies and say why.
- [ ] Commit per fold.

### Slice 5.4: the refusal wording, one shape (~1 session)

- [ ] **The three wordings** (`D/final-review.md` "Fine to defer"):
  - `"<door>: off the main thread (the main thread only); nothing was written"`;
  - `"<Type>.<method>: a … record is written on the main thread only (the main thread); nothing was written"`;
  - `"native_combat.register(…) off the main thread: mirror objects are built on the main thread"` and `"transform_alloc: off the main thread (the main thread)"`.
  They become one shape with the door first, so the ratchet and `OFF_MAIN` use a single regex. That folds the twin `test_sub_members_refusals.py` list into `OFF_MAIN` (20-M review M2).
- [ ] The only tests that change are message tests (B693's ten "main thread" pins and the regexes). No vector records these texts: check with `rg` over `tests/fixtures`, decompressed. STOP if one does.
- [ ] Commit `refactor(native): one off-main refusal message`.

### Slice 5.5: Python-out callouts (H4) and the call_global / callout fold (B6) (~1.5 sessions)

- [ ] **H4 rows:**
  - A10: the tickq log wrapper (`ai.py:331`, `:364`; `tick_queues.cc:360`), done in C.
  - A37: `getters_store.cc:102-118`'s rotation fallback through the Python `NativeTransformStore`. A malformed `_xform` is refused in C.
  - B687b: `ai_mutators.cc`'s by-name reads of `US_DONE` / `gc_freeze.note_growth`. Read the constant once; call `gc_freeze`'s C entry if one exists, else keep it as a named callout and say so.
  - B778: `sensor_identification.py` ScanAllObjects' `GetObjectList` goes to the C list read.
  - Each one: CC-5 order kept, the lookup-guard floor down, the vectors unmoved.
- [ ] **B6 (`D/t20-Z2-report.md`: "not mechanical").**
  - Census first. List every `call_global` caller (`kernel_session.{h,cc}`, `kernel_drivers.cc`, `render_feeds.cc`, `step_drivers.cc`, `launch_cache.cc`, the k1 session code) and the module it reads. Then list every test, vector or production path that observes the difference between a HELD globals dict and `callout.h`'s sys.modules lookup at each call: a module replaced or re-imported, a patched module.
  - If none observes it, fold `call_global` onto `callout.h`'s rule. Its RULE is "a module replaced in sys.modules is the one found".
  - If any does, **STOP this item**. Report the observers, and leave the fold for Mark's ruling: the fold changes which module object a caller reaches.
- [ ] Commit per item.

### Slice 5.6: the small leftovers (~1 session)

- [ ] **X m-8** (`D/cpa-review-20-Z2-X.md`): extend `tests/unit/test_p2_exit.py` clause 8's `_bound_names` to For / With / comprehension targets (one line each). List the forms it still does not see (`match` captures, `globals()[...] =`, `setattr(mod, ...)`, `types.new_class`) in the clause's docstring. Mutant: a planted `for _K3Context in ...` in a scratch module is seen.
- [ ] **X m-9:**
  - Drop `sdk_can_fire`'s redundant `PyErr_Clear()` after a caught `error_already_set`; its constructor already fetched the error.
  - `ss_strip_emit_position`'s unpack texts: leave the text ([TEXT], unreachable with C `GetArcWidthAngles`) and add a one-line comment.
  - **X m-10** is report text in D/ only: close it with no tree change.
- [ ] **Fix-wave Concerns 6:**
  - the `art_dev_override_code` docstring (it returns the C global);
  - the stale `native_combat.push_slot0_launch` mentions in `methods/property.def` SetTorpedoScript DOC, `engine/appc/properties.py:203`, `k1_fire_control.cc:1260` and `launch_cache.{h,cc}`;
  - the pyflakes-unused imports in `tests/unit/test_stage7b_power_weapon_fields.py` and `tests/unit/test_stage4b_death_family.py`;
  - 20-I1b Y #7 FEED_DOORS (read it; fix if it is a real test-logic gap, else close with the reason);
  - `tests/unit/test_stage3e_offmain.py:321`'s skip on an empty parameter set (a real parameter, or delete the empty parametrisation);
  - `tests/unit/test_radiation_chunk_native.py:127`'s unhandled thread exception: catch it in the thread and assert on it, so no `PytestUnhandledThreadExceptionWarning` fires.
- [ ] **H7 A08:** spell shuttle_native.cc's LOST phase `kLost`, not `kPhases` (`:2577`, `:2665`, `:2806`, `:2836`; re-find them).
- [ ] **H1, the lint pass, last:** A06, A23, A26, A67, B683, B721d, B754e, B801c, B813, B814e, B824. These are unused imports, re-imports, over-long lines, blank lines, unused variables and a shadowed local. Run `ruff` / pyflakes on the named Python files only, and fix the named C++ sites by reading (the tree builds without `-Wshadow`). Do not widen it into a tree-wide lint.
- [ ] Commit per group. Run the touched files' tests.

**Task 5 exit:** every one of the 38 HYGIENE rows (H1-H7, with H5 closed by Task 2 and H6 by 4.4), B6, X m-8/9/10, 20-M m-2/m-3, the dict-swap residue, the "Fine to defer" list, Concerns 6 and the re-review / re-check ledger items is fixed or closed in the ledger with a reason.

---

## END (controller)

Run in this order. Report into `H/end-run-report.md`.

1. **Build.** `cmake --build build -j 6` (nothing to compile). Run `build/native/tests/host/host_tests` and `build/native/tests/combat/combat_tests`, each in process and whole, from the project root. Expect no SKIPPED or DISABLED.
2. **Focused list.** Every file a slice touched, plus its `rg` callers, with `-W error::pytest.PytestUnraisableExceptionWarning`, in batches by literal path.
3. **Every vector.** Every `tests/fixtures/*_vectors*` replay, the `p2_*` contracts (`tests/unit/test_p2_contracts_a.py tests/unit/test_p2_contracts_b.py`), the 36 `k1_dispatch` fixtures (`tests/unit/test_native_k1_dispatch.py` and its SDK-route twins) and `ai_walk_vectors/`. **None moved.**
4. **The launch tier's pytest list**, as `D/end-run-brief.md`'s (222 at phase 2 END, golden fights included).
5. **Golden A/B**, as `D/end-run-brief.md` step 2: base is a Release tree at `e67a5073d`, tip is a Release tree at HEAD_END. Expect 11/11 identical. Any difference is BLOCKED; never re-record.
6. **Import sweep.** Import every `engine/**/*.py` in one process. Baseline: the `engine.dev_missions` "No module named MissionLib" set plus wing_library's SDK `AI` import. Report the count and every failure outside the baseline.
7. **With Mark's consent only:**
   - the full gate (`scripts/gate_full.sh`, `GATE_ARTEFACT_DIR` under `/private/tmp/claude-501/`), then the tier lists regenerated if tests moved (`tools/gate_tiers.py generate`; commit only `tests/gate_tiers/*`);
   - the Release perf pair (base `e67a5073d`, tip HEAD_END, the `D/end-run-brief.md` step 6 shape). This matters for Task 3: a helper that moved out of a translation unit may no longer inline.
8. **The merge gate, once,** before any merge (`scripts/gate_merge.sh --no-build` after a no-op build). **The merge is Mark's decision.**
9. **Records:**
   - `H/end-behaviour-list.txt`: every off-main refusal Task 1 added, the Create change, and any minor's change;
   - the ledger's closure of every input row;
   - the fixture growth;
   - `wc -l` of `host_bindings.cc` before and after.
