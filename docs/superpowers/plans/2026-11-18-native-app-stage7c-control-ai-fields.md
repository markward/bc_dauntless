# Stage 7c (control inputs and AI fields) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the last 26 mirrored fields C++-owned: the 9 ship control inputs, `ShipClass._ai`, and the 16 AI node fields, with `_ais` owned under a row version. First, retire the AI walker oracle by recording its cases.

**Architecture:**
- Task 1 freezes, records and retires the walker oracle while it still agrees with native. It converts no field.
- Task 2 converts the control inputs: a new `ship_target` row field, the speed and turn-goal views, the kept transit, and startfire's store.
- Task 3 converts `_ai` and the AI node fields. That includes `_ais` with the version and the rebind stash, the kept preprocessor fields, aitree's dict reads, and the `current_child` store.
- Task 4 deletes the dead kinds and closes the stage.

**Tech Stack:** Python 3.11, C++ (CPython C API in `native/src/host`; `dauntless_combat` core with no Python), pytest, gtest.

**Spec:** `docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md`. Recon: session scratchpad `s7/recon-next/r-7bc.md` §1 (7c), §2.3, §3, §4. Line numbers: the spec's (7e tip `2cf0533de`).

## Global Constraints

- **Rules:** session scratchpad `rules-stage7.md`:
  - no launches; launch-list files are edited, never run as focused runs;
  - banned git; stage explicit paths; `git commit -F`;
  - build only `cmake --build build -j 6 --target dauntless _dauntless_host`;
  - `test_ai_walk_differential.py` only with `-k "not k1_gameloop and not sdk_dumb_fire"`, until Task 1 splits that file.
- **Commit trailers (exactly):** `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` / `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- **Base.** Branch off the 7b tip. Reuse 7b's names: `setter_refusals()`, `_cannot_hold`, `OwnedRef`'s keep, the ledger, the in-place guard, the C++ ratchet, and the read path 7b chose (A: `OwnedDescr`; B: `kRef`).
- **Refusals.** A refused value raises `TypeError` and is counted. No engine writer may reach a refusal (spec §8.3).
- **No expectation moves.** No golden, A/B or **recorded vector** expectation may move. Once Task 1 has recorded the vectors, a moved vector is BLOCKED (spec §10.1).
- **Appc contract:** no gate honouring a Python override.
- **Temporary C++ mutations** (Task 1's M-table): `cp` backup, edit, rebuild, run, `cp` restore, then `diff` to prove the file is byte-identical. Never restore through git.
- **Do not delete `NativeRefField`.** `_containing_set` (7d) uses it.

## Review Focus

1. **R7 under the version (spec §5).**
   - An edit is seen mid-loop.
   - A rebind is not seen, and the loop goes on over the stash.
   - The stash is released where the pin is released.
   - Nested walks share a pin.
   - A rebind with no open loop.
2. **A kept field read from `__dict__` anywhere** (Python or C++). This is a silent None. Watch `Reset`, `focus_instance_of`, `capture_visits` and `method_is_current`.
3. **The two C store replicas** (startfire, `current_child`):
   - the exact-type check;
   - the order: row, then name pop, then keep;
   - the fallbacks: -2, stale, off-main, row-less.
4. **Vectors that agree vacuously.** Either a field reads `_ABSENT` on both sides, or the normaliser erased the difference a test is meant to catch.
5. **An engine writer that now reaches a refusal**: `_turn_goal` "dirs", `AddAI` priorities, `SetStatus`.

---

### Task 1: Record and retire the AI walker oracle (L)

Converts no field. Every step below runs while `ai_walker_oracle.py` and native still agree.

**Files:**
- `tests/helpers/ai_walk_diff.py`:
  - the snapshot reads every 7c name by attribute;
  - the canonical normaliser (id offsets from `_bases()`, unified list/tuple tags, truth fields as bool, the condition status as an int);
  - `run_walk_diff` returns both records.

  The file is deleted at the end of this task.
- New `tests/helpers/ai_walk_vectors.py`. The native-side recorder moves here from `ai_walk_diff.py`: `_Recorder`, `_norm`, `Scene`, `synthetic_scene`, `recorder_for`, `glue_gate`, `current`, `release_walk_state`, `walked_ticks`. It also gets `check(case, scene, ticks)` (spec §10.2) and the native-entry invariants.
- New `tools/record_ai_walk_vectors.py` (`--write`, `--case`).
- New fixtures: `tests/fixtures/ai_walk_vectors/**.json.gz`.
- `tests/unit/test_ai_walk_differential.py`:
  - renamed to `test_ai_walk_vectors.py`;
  - spec §5.5's R7 scenes are added before recording;
  - the two launch cases move to new `tests/unit/test_ai_walk_vectors_launch.py`.
- `tests/unit/test_ai_sdk_scripts_differential.py` → `test_ai_sdk_scripts_vectors.py`.
- Users whose python arm is removed: `test_ai_due_time_walking.py`, `test_ai_node_memos.py` (its two comparisons become vectors), `test_ai_scheduler_invariants.py`, `test_conditional_eval_memo.py`, `test_priority_list_refreshes_conditional.py`, `test_stage5a_walk_seams.py`, `test_ai_walk_core.py` (~719-735).
- Users that switch import: `test_ai_node_owned_fields.py`, `test_stage5a_glue_gates.py`, `test_stage5a_preprocessor_kinds.py`.
- `tests/helpers/ai_walk_spy.py`: the oracle-roster signal goes.
- Docstrings: `tests/helpers/ai_rows.py`, `tests/helpers/event_bus_oracle.py:24`, `engine/appc/ai_driver.py` (23, 150, 344, 649, 720), `tests/integration/test_presentation_rng_falsifier.py:154` (comment only).
- `tests/gate_tiers/deep_pytest.txt`: entries renamed or removed in place (spec §9 trap 9).
- CLAUDE.md "Native AI tree engine" row: the vectors, and the new BLOCKED rule.
- Deleted: `tests/helpers/ai_walker_oracle.py`, `tests/helpers/ai_walk_diff.py`.

**Interfaces:**
- `ai_walk_vectors.check(case: str, scene, ticks, warm_ticks=0) -> Record`
- `ai_walk_vectors.record(case, scene, ticks)`, used by the tool only
- `ai_walk_vectors.load(case)` / `perturb(vector, how)`, for the perturbation tests

**Tests (non-launch):**
- `tests/unit/test_ai_walk_vectors.py`.
- `tests/unit/test_ai_sdk_scripts_vectors.py`.
- New `tests/unit/test_ai_walk_vectors_catch.py`:
  - the six perturbations per recorded case;
  - the seven former `test_harness_catches_*` intents;
  - every class's snapshot fields read non-absent (spec §9 trap 3).
- New `tests/tools/test_ai_walk_vectors_complete.py`: every vector has a case, and every case has a vector.
- The converted users above.
- `test_ai_no_python_walker.py`.

`tests/unit/test_ai_walk_vectors_launch.py` is launch: not run here.

**Steps:**
- [ ] **Pre-flight (no code).** Re-read 7b as built:
  - which read path (A or B);
  - the final kind names;
  - the ledger count (expect 34);
  - the line numbers this plan and the spec cite.

  Amend the spec where 7b differs. Commit (docs only).
- [ ] **The harness change** (no behaviour change):
  - attribute reads;
  - the normaliser;
  - both records returned.

  Run `test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire"`, `test_ai_sdk_scripts_differential.py` and `test_stage5a_preprocessor_kinds.py`: green. Commit.
- [ ] **Add the R7 scenes** (spec §5.5) to the live differential. Run them. A disagreement is **BLOCKED** (report it; do not record). Commit.
- [ ] **Record** with `tools/record_ai_walk_vectors.py --write` (non-launch cases).
  - Report the total size; over 8 MB goes to the controller.
  - The controller asks Mark about recording `k1_gameloop` / `sdk_dumb_fire` (a launch). If he declines, they are dropped, with the reason in the commit (spec §10.3 step 3).
  - Commit the vectors.
- [ ] **The M1-M8 mutation table** (spec §10.3 step 4b), with the backup/restore rule. For each mutation: rebuild, run the live differential and the vector checks, and record the failing sets. Each must satisfy vectors ⊇ oracle; a gap is BLOCKED. Write the table into the spec Outcome. Commit (spec only).
- [ ] **Delete the oracle; convert the users:**
  - perturbation tests;
  - the completeness test;
  - deep-tier renames;
  - docstrings;
  - CLAUDE.md row.

  Run the non-launch list and the tree guards. Commit.

### Task 2: Ship control inputs (9 fields; M)

**Files:**
- `engine/appc/ships.py`:
  - declarations `:89-91, :141-143, :163, :181-182`;
  - `__init__` `:231-320`;
  - `SetTarget` `:1972-2040` (one write; the identity compare kept);
  - `GetTargetOffsetTG` (reads the offset once);
  - `IsStationary` / `SetStationary`, `SetAlertLevel`;
  - `_steer_turn_goal` (reads the goal once).
- `engine/appc/native_combat.py`:
  - new `OwnedTargetRef` (writes `ship_target` and `has_target`);
  - new `OwnedSpeedSetpoint` and `OwnedTurnGoal` (it clears `_turn_goal_owns_setpoint`);
  - the `OwnedKept` base and `OwnedKeptPresence`.
  - `TruthField`, `PresenceField`, `SpeedSetpointField` and `TurnGoalField` are left in place until Task 4.
- C++ row field:
  - `native/src/combat/include/dauntless/combat/mirror.h`: ObjectRow `ship_target` (Ref, -1 default), plus the Field enum entry;
  - `native/src/combat/src/mirror.cc`: `kInfo` and the field switch.
- `native/src/combat/src/motion_step.cc`: delete the speed-setpoint size arm (`:513-515`), `goal_representable` and `MotionReason::TurnGoal` (~685), with the reason's name in the count table.
- `native/src/host/getters_rows.cc`: `g_transit` → `owned_truth` on the presence row field.
- `native/src/host/host_bindings.cc` `firesync`:
  - `Host::NativeRefField` → `Host::OwnedRef`;
  - `stock_descr` checks the exact `OwnedRef` (`_name`, `_key`, `_target`, `_keep`; `lazy` if 7b has it);
  - `set_target_subsystem` → the new `owned::ref_store` (declared in `host_bindings.h`).
- Dict readers → attribute reads:
  - `engine/appc/ship_death.py:241`;
  - `engine/ui/ai_inspector_model.py:492`.
- Checked, not changed: `engine/appc/dash.py`, `engine/host_loop.py:2872, 2877, 2970`, `engine/systems/handoff.py:101`, `engine/appc/warp_flight.py:333`, `engine/manual_aim.py`.
- `tests/unit/test_owned_field_guard.py`: the new names, plus the `_ship` / `_status` / `_conditions` escapes (spec §9 trap 2). Done here for the control names, and in Task 3 for the AI names.
- The ledger: 34 → 25.

**Interfaces:**
- Row field `Field::ship_target`.
- `owned::ref_store(PyObject* obj, PyObject* descr, cb::Field f, cb::Kind k, PyObject* value) -> bool`. It returns true when it stored; false means the caller falls back to `setattr`.

**Tests (non-launch):**
- New `tests/unit/test_stage7c_control_fields.py`:
  - each of the 9 fields is owned, with no name in `__dict__` while the row lives;
  - `SetTarget`:
    - a registered target writes `ship_target` and `has_target` 1;
    - None writes -1 and 0;
    - an unnameable object reads back as itself (keep, -2), and `has_target` is its truth;
    - `ET_TARGET_WAS_CHANGED` fires only on a resolved change;
  - the spec §10.4 values each raise `TypeError`, count in `setter_refusals()`, and leave the row unchanged;
  - `SetSpeed` / `TurnTowardLocation` / `TurnDirectionsToDirections` never refuse;
  - the views' shapes `(float, TGPoint3, int)` and `[spec, None]`;
  - a turn-goal write clears the owns bit;
  - kept transit: identity read, None pops the keep, `IsDoingInSystemWarp` from the row;
  - `IsStationary()` returns an int;
  - `hand_back_owned` / re-registration round trip for each new kind;
  - an off-main write is queued with its value.
- Existing:
  - `test_native_motion_kernel.py` (`test_unrepresentable_goal_is_refused` deleted, spec §10.4);
  - `test_native_start_firing.py`, `test_fire_sync_native.py` (the no-Python-frame pin), `test_start_firing_kinds_native.py` (the stock-descriptor test rewritten for `OwnedRef`), `test_k1_session_native.py`, `test_stage5b_oracles.py`;
  - `test_set_index_targeting.py` (its dict access rewritten);
  - `test_manual_aim*.py`: grep each for launch markers first;
  - `test_c_getters.py`, `test_stage4b_row_getters.py` (`IsDoingInSystemWarp` injections rewritten to the setter);
  - the 7b guards and the ledger.
- Edit, don't run (launch-tier):
  - `test_native_motion_driver.py`: the `_ODD` cases dropped; the speed half of `test_odd_value_encodings`; `test_a_string_speed_is_refused`; `test_a_refusal_says_so_once` switches to DroppedRef;
  - `test_native_motion_differential.py:321`;
  - `test_native_k2_dispatch.py`;
  - `tests/host/test_native_beam_feed.py`, `tests/host/test_native_k2_differential.py` (their `_target_subsystem` dict accesses);
  - `tests/helpers/motion_fight.py` (3 dict accesses).

**Steps:**
- [ ] Write the failing tests.
- [ ] Implement the Python kinds and declarations.
- [ ] Implement the C++ row field, the motion arms, `g_transit` and the startfire store, then build.
- [ ] Run the focused tests and the tree guards. Commit. Two commits are fine: Python first, then C++.

### Task 3: `_ai` and the AI node fields, `_ais` owned with a version (17 fields; L)

**Files:**
- `engine/appc/ai.py`:
  - declarations `:116, :512-513, :890, :930-931, :1009-1010, :1062-1064, :1210-1212, :1387-1388`;
  - `GetAllAIsInTree` `:597` (`(list, tuple)`);
  - `Reset` `:641` (attribute read);
  - every `_ais` mutator → `edit` or rebind (spec §5.2), and the four `push_field` calls go;
  - `AddCondition` `:1239-1240` → a whole write;
  - `_row_state` (checked: kept kinds, `*_unnamed`, token).
- `engine/appc/ships.py:172`: `_ai` → `OwnedAiRoot`.
- `engine/appc/native_combat.py`:
  - `OwnedAiRoot`;
  - `OwnedChildList(priority)` with `edit()`;
  - `OwnedKeptInstance` (damage-event flag, clears `ain_select_latched`);
  - `OwnedKeptMethod`;
  - `OwnedKeptCallable`.
- `engine/appc/ai_driver.py:94`, `engine/appc/ship_death.py:223`, `engine/appc/ai_teardown.py:28`: attribute reads.
- `engine/ui/ai_inspector_model.py:171, :181, :201`.
- C++ row:
  - `mirror.h` / `mirror.cc`: `ain_ais_version` replaces `ain_ais_list_id`; new `ain_pre_method_set`; delete `ain_ais_shape_ok` and `cond_status_exact`;
  - a process-global version counter in the mirror.
- C++ core, `native/src/combat/src/ai_walk.cc` and `include/dauntless/combat/ai_walk.h`:
  - `Loop` / `hold_list` / `PinRef` carry the version;
  - `loop_next`, `subscript` and `retain_subtree_focus` rows_follow send a -2 entry to the bridge;
  - delete `exact_list`, the `shape_ok` arms, the P14 arms (~854, ~882) and the `condition_status` op.
- C++ host, `native/src/host/aitree.{h,cc}`:
  - new binding `aitree_set_children` with the rebind stash;
  - `Pin` carries a stash;
  - `pin_object` checks the version;
  - `release_pin` releases the stash;
  - `child_entry`: a diverged loop reads the stash; no `PyList_Check`;
  - `bad_ref`'s `_ais` arm is deleted;
  - `capture_visits`, `method_is_current` and `focus_instance_of_impl` read the keeps, gated by row presence;
  - `retain_subtree_focus_impl` reads attributes;
  - `current_child_set` → `owned::ref_store`;
  - the `condition_status` op body is deleted;
  - `aitree_list_counts()`;
  - the KNOWN, ACCEPTED DIVERGENCES block is updated (spec §11.4).
- `native/src/host/getters_rows.cc`: `ai_is_interruptable` → `owned_truth`.
- `tests/unit/test_owned_field_guard.py`: the AI names (including 5c's owned scalars) and their escapes.
- The ledger: 25 → 8.

**Interfaces:**
- `_h.aitree_set_children(h, ids, prios, rebind: bool, old_keep, old_unnamed) -> None`.
- `OwnedChildList.edit(obj, entries)`.
- `_h.aitree_list_counts() -> {"stashed": int}`.
- Row fields `ain_ais_version`, `ain_pre_method_set`.

**Tests (non-launch):**
- `test_ai_node_mirror_pushes.py`, rewritten as owned writes:
  - every App mutator's row effect;
  - rebind vs edit versions: AddAI, Sequence RemoveAI and RemoveAIByIndex keep the version; PriorityList RemoveAI, RemoveAIByPriority and assignment take a new one;
  - malformed values refused and counted.
- New `tests/unit/test_stage7c_ai_fields.py`:
  - kept-field identity and presence, with no name in `__dict__`;
  - `_preprocessing_method` "" vs None vs a non-str;
  - the select latch is cleared on an instance write;
  - `_ais` reads a tuple, with -2 members from the side list;
  - `GetAllAIsInTree` and the inspector over tuples;
  - `Reset` reaches the preprocessor instance's `Reset`;
  - a pickle round trip with a -2 child and each kept kind;
  - `hand_back_owned` round trip;
  - the stash: a rebind inside a bridge op while a loop is open stashes once, and the members stay alive until the pin is released (a weakref probe); a rebind with no loop stashes nothing.
- Existing:
  - `test_ai_node_owned_fields.py`, `test_ai_node_rows.py`, `test_ai_tree_construction_calls.py` (its call sequences rewritten);
  - `test_stage5a_node_getters.py` (dict injections rewritten);
  - `test_ai_tree_release_on_replace.py` (`__dict__` reads rewritten);
  - `test_ai_walk_core.py` (the `current_child` store, ~939);
  - `test_ai_walk_nothing_due_no_python.py` (the exit pin must stay green);
  - `test_ai_walk_core_is_python_free.py`;
  - `test_stage5a_glue_pin.py`, `test_ai_inspector_model.py`;
  - `tests/integration/test_dormant_priority_child_recovers.py`, `tests/integration/test_fed_attack_survives_power_management.py` (dict accesses; grep each for launch markers first);
  - **the Task 1 vectors**: `test_ai_walk_vectors.py`, `test_ai_sdk_scripts_vectors.py`, `test_ai_walk_vectors_catch.py`, `test_stage5a_preprocessor_kinds.py`, unchanged and green;
  - ctest `-R ai_walk` / `-R aitree` (the gtest `AiWalk` fake bridge gains a `set_children`-with-rebind case);
  - the 7b guards, the C++ ratchet and the ledger.
- Edit, don't run (launch-tier): `tests/host/test_wings_tree.py` (checked: tuple reads serve it), `test_stage3e_roster_handles.py`, `test_ai_freed_after_scene.py`.

**Steps:**
- [ ] Write the failing tests: Python first, then the gtest cases.
- [ ] Implement in this order, building after the C++ steps:
  1. the row fields and the core;
  2. the host bridge and binding;
  3. the Python kinds;
  4. the `ai.py` mutators;
  5. the dict readers.
- [ ] Run the focused tests, the vectors, ctest and the tree guards. A moved vector is BLOCKED. Commit. Splitting the commits (C++ rows and core, host, Python) is fine if each one keeps the vectors green.

### Task 4: Close 7c (S)

**Files:**
- `engine/appc/native_combat.py`: delete `TruthField`, `PresenceField`, `SpeedSetpointField`, `TurnGoalField`, `AiRootField`, `_MirroredMulti`, `AiChildList`, `ScriptInstanceField`, `MethodNameField`, `CallableAddressField`, `ConditionStatusField` and `NativeRefList`. Also delete `push_field` / `push_ids` if a grep finds no caller.
- `audit_mirror`: keeps `_containing_set` only.
- `tests/helpers/fire_diff.py:418` (`_REF_DESCRIPTORS`).
- The ledger expects exactly 8.
- Docs:
  - the `native_combat` module docstring;
  - `aitree.h` and `ai_walk.h` headers (the version, the stash, the deleted P14);
  - programme spec item 7 (7c built);
  - CLAUDE.md "Native combat mirror" and "Native AI tree engine" rows, within budget;
  - the 5c spec's §7.3 pointer to 7c;
  - the spec Outcome.

**Tests:** the ledger, the guards, `test_native_configure.py`, and every non-launch file that imports a deleted name (grep first).

**Steps:**
- [ ] Implement, run the focused tests and the tree guards, commit.

### Parallelism

None. Every task runs in order, alone:
- Task 1 must finish before any field moves: it records while the oracle agrees, and Tasks 2-3 would make the oracle vacuous.
- Tasks 1, 2 and 3 all rebuild the one `build/` tree. Task 1 rebuilds for the M-table.
- Tasks 2 and 3 share `native_combat.py`, `mirror.{h,cc}`, `host_bindings.cc` (`owned::ref_store`, built in Task 2 and used by Task 3), and the guard and ledger files.
- Task 4 deletes what Tasks 2-3 stop using.

Inside Task 1, writing the docstring and CLAUDE.md edits may overlap the M-table rebuilds: they are text only and touch no file the mutations touch.

### Final (controller)

1. Whole-branch review.
2. Standing consent (the headless golden A/B and 7c's own launch-tier tests):
   - golden A/B against the 7b tip: zero diff;
   - `test_native_ai_ab.py`: identical.
3. 7c's own launch-tier tests:
   - `test_ai_walk_vectors_launch.py` (if recorded);
   - `test_golden_fights.py`;
   - `test_native_motion_driver.py`, `test_native_motion_differential.py`, `test_native_k2_dispatch.py`;
   - `tests/host/test_wings_tree.py`, `test_qb_km_targeting.py`, `test_native_beam_feed.py`, `test_native_k2_differential.py`, `test_native_combat_scene_audit.py`;
   - `test_stage3e_roster_handles.py`, `test_stage4_exit_no_python_ship_pass.py`, `test_ai_freed_after_scene.py`;
   - `test_quickbattle_end_frees_battle.py` (if launch-listed);
   - `test_presentation_rng_falsifier.py`;
   - stock counters 3c/3d/3e, with `setter_refusals` at 0.
4. Add `tests/unit/test_ai_walk_vectors_launch.py` to `rules-stage7.md`'s launch list, and drop the `-k` exception.
5. Waits for the end of stage 7: the census (including `GetAllAIsInTree`'s rate), the SIG-237-style sampler, Release perf at 128, the merge gate, and Mark's live check (spec §13).
