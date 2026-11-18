# Stage 8 (native timers, TimeSlice, proximity loop, tick queues) Implementation Plan — DRAFT

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn four Python per-tick walks into C walks over C++-owned
state, with every SDK-visible order and quirk kept:
- the SDK timer walk (this closes Stage 4 exit exception (a));
- the TimeSlice scheduler;
- the proximity pass loop (P1);
- the three boundary lists (D2).

After the stage, a quiet tick of these stages enters no Python of ours.

**Architecture:**
- **8.0** (prelude) moves the native context stack into a header and adds
  a `"delivery"` label, which the Stage 4 exit check maps to an allowed
  driver.
- **The four sub-stages run in parallel worktrees.** Each starts with a
  frozen oracle and a seeded differential that is green on today's code,
  then adds a Python-free core with gtests, then the CPython bindings
  (deleting the Python bodies in the same commit; no dual path), then
  migrates the callers and tests and records vectors:
  - 8a timers, 8b TimeSlice and 8d tick queues branch off the 8.0 tip;
  - 8c proximity branches off the 7d tip.
- **8.end** integrates the branches, retires the oracles and documents the
  stage.

**Tech Stack:** C++20 with the CPython C API (`native/src/host`; the
Python-free cores in `dauntless_host_core`, gtests in `host_tests`), Python
3.11, pytest.

**Spec:** `docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md`
(draft: session scratchpad `s8/drafts/`). Recon: `s8/recon/r-8.md`; its
errors are in spec §10.

## Global Constraints

- **Rules:** session scratchpad `rules-stage7.md`, all of it, with ONE
  change: **the stage-7 standing consent does not apply.** Every launch
  (golden A/B, launch-tier tests, perf) waits for the controller to say
  that Mark consented, for that sub-stage. In practice:
  - no launches;
  - launch-list files are edited but never run;
  - the banned git commands stay banned, and only explicit paths are
    staged;
  - commit with `git commit -F <file>`;
  - build with `cmake --build build -j 6 --target dauntless _dauntless_host host_tests`
    only (never reconfigure, never a bare `-j`);
  - pytest runs named files only:
    `uv run pytest <files> -p no:cacheprovider`;
  - gtests run with `ctest --test-dir build -R <Suite>`.
- **Commit trailers (exactly):**
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` /
  `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- **Each worktree has its own `build/`** (never symlinked). Line numbers
  are from the 7e tip; re-anchor them by name. 8c's are from the 7d tip.
- **No golden or A/B expectation may move.** If one would, stop and report
  BLOCKED. Each sub-stage's differential stays green after every task.
- **Never baseline, skip or xfail.** Appc contract: no switch, no fallback,
  no per-call gate honouring a Python override of an App method. An
  ordinary attribute call such as `_event_manager.AddEvent` is not a gate.
- **Label every constraint** SDK-forced, our design or platform.
- **Tree guards, run after every task:**
  - `tests/docs/test_doc_consistency.py`
  - `tests/unit/test_path_indirection.py`
  - `tests/unit/test_install_write_guard.py`
  - `tests/unit/test_gate_tiers.py`
- **Launch-suspects found in planning:** treat these as launch and never
  run them as focused runs:
  - `tests/integration/test_gameloop_harness.py`;
  - `tests/unit/test_time_slice_owner_lifetime.py` (~196 loads missions);
  - `tests/integration/test_enemy_group_change_reaches_conditions.py`;
  - `tests/integration/test_e6m3_shuttle_landing.py`;
  - `tests/integration/test_e6m5_shuttle_landing.py`;
  - `tests/integration/test_sensor_probe_launch.py`;
  - `tests/unit/test_set_index.py` (one grep hit; check it).

## Review Focus

1. **Snapshot semantics.** Check timers T4 (deleted still fires; re-armed
   at its old slot; pop by id) and TimeSlice S10 (removed still runs).
2. **Exceptions in handlers.** What is left stepped, queued, restamped or
   popped (T9, S11, Q1-Q3).
3. **GC.** No Python object held by a non-GC record, so the event stays in
   `__dict__`. Every C table that owns references traverses them. No
   allocation during a snapshot or a compaction.
4. **8c doors.** `_SetDict` writes, the `_sets` setter, a manager swap,
   lazy creation **outside** the build. The build must not invalidate
   itself.
5. **The exit check's attribution** under the `"delivery"` label: an engine
   handler reached from a C walk must not read as a plain per-ship grower.

## Worktrees and shared registration lines

| Worktree | Branch (suggested) | Base | Parallel with |
|---|---|---|---|
| 8.0 | `ws/native-app-stage8-prelude` | 7e tip `a8d708976` | — (S; the others fork from it) |
| A | `ws/native-app-stage8a-timers` | 8.0 tip | B, C, D |
| B | `ws/native-app-stage8b-timeslice` | 8.0 tip | A, C, D |
| D | `ws/native-app-stage8d-tick-queues` | 8.0 tip | A, B, C |
| C | `ws/native-app-stage8c-proximity` | **7d tip** (once 7d is built) | A, B, D |
| end | `ws/native-app-stage8` | 7d tip, then merge 8.0, A, B, D, C | serial |

Each sub-stage puts its code in NEW files. The only lines two branches
share are registrations; resolve them at merge by keeping both:
- `native/src/host/CMakeLists.txt`: `dauntless_host_core` sources,
  `HOST_BINDINGS_SOURCES` and `DAUNTLESS_HOST_EXACT_FP_SOURCES`, one line
  each;
- `native/tests/host/CMakeLists.txt`: `host_tests` sources;
- `native/src/host/host_bindings.cc` module init: one `<ns>::install(m)`
  call each;
- `native/src/host/method_getters.cc` `kFixed`: an 8a block and an 8b
  block;
- `engine/appc/c_getters.py`: one table function plus one aggregator line
  each (8a, 8b);
- `engine/core/loop.py`: 8d only (three calls become one);
- `tests/unit/test_stage4_exit_no_python_ship_pass.py`: 8.0 adds the
  label; 8a and 8b each delete one `DRIVERS` entry;
- `tests/conftest.py`: 8c and 8d reset lines.

The docs (the spec's Outcome, programme item 4, CLAUDE.md if needed) are
written ONLY at 8.end. The golden A/B, launch tiers and perf capture run
**one at a time** across worktrees, because the machine is shared and used
for perf.

---

## 8.0 Prelude

### Task 8.0.1: The `"delivery"` native context (S)

**Files:**
- new `native/src/host/native_context.h`: `nativectx` moved verbatim from
  `host_bindings.cc` ~7197-7243, plus `kDelivery = "delivery"`;
- `host_bindings.cc`: `#include` it, with no behaviour change;
- `tests/unit/test_stage4_exit_no_python_ship_pass.py` (launch-list: edit
  only):
  - `_origin` returns `("<native>", "delivery")` when
    `_h.native_context() == "delivery"` and no SDK or driver frame is
    above;
  - `DRIVERS[("<native>", "delivery")] = (True, <reason: exception (c)'s
    family, per due timer or process, into handlers>)`.

**Interface:** `native_context.h` exports `nativectx::Scope(label)` and the
three labels. `_h.native_context()` is unchanged.

**Tests (non-launch):** a new `tests/unit/test_native_context_labels.py`:
`native_context()` is None outside every body; the known labels are
`"engine"`, `"stand-in"` and `"delivery"`. A test-only binding pushes the
label, if one exists; if not, cover the label through 8a's quiet-walk test
instead.

**Focused runs:**
- `tests/unit/test_native_context_labels.py`
- `tests/unit/test_stage5b_fire_pin.py`
- `tests/unit/test_stage5a_glue_pin.py`
- the tree guards

- [ ] Implement → build → focused runs → commit. The worktrees A, B and D
  fork from this commit.

---

## 8a Timers (worktree A)

### Task 8a.1: Freeze the timer oracle; seeded differential, green on today (S)

**Files (new):**
- `tests/helpers/timer_oracle.py`: a verbatim copy of `timers.py:9-121`
  and `host_loop._reset_timers`. It imports no engine module it replaces.
- `tests/helpers/timer_diff.py`, in `event_bus_diff.py`'s style:
  - `run(seed, impl)`, with `impl` either `"live"` or `"oracle"`;
  - `first_difference`;
  - a `--record` mode (unused until 8a.4).
- `tests/unit/test_timer_differential.py`.

**The differential's ops (also run from inside handlers):**
- add, overwrite, Remove (by int or by object), Delete (int, float, None),
  re-add;
- `SetTimerStart` / `SetDelay` / `SetDuration` / `SetEvent`, on self and on
  a later timer;
- the same timer in both managers;
- `Exception` and `BaseException` raises;
- `gc.collect()` with a `_GCDeleter` whose `__del__` calls `DeleteTimer`;
- `_reset_timers(keep)`;
- `_time` writes;
- multi-period jumps.

**What it compares:** the trace `(tick, mgr, label, event type, dest
label)`, then after each op: the ids in order, each timer's
`(start, delay, duration, next_fire, done)`, both clocks, and the
weak-registry membership of the stepped timers once the traceback is
cleared.

- [ ] Write the oracle and the differential; run them live vs oracle
  (both today's Python): green.
- [ ] Plant each mutation by backup and restore by copy: deleted timer
  skipped; due-time order; `AddTimer` resets `_done`; duration measured
  from `_start`. Each must fail. Restore, and `diff` to prove the file is
  byte-identical.
- [ ] Focused runs: `tests/unit/test_timer_differential.py`,
  `tests/unit/test_timers.py` and the tree guards. Commit.

### Task 8a.2: Python-free `TimerTable` core + gtest (M)

**Files (new):**
- `native/src/host/timer_table.{h,cc}`, added to `dauntless_host_core`;
- `native/tests/host/timer_table_test.cc`, added to `host_tests`.

**Interface:**
- `struct TimerState { double start, delay, duration, next_fire; bool done; }`
  and `bool advance(TimerState&, double abs)`, which returns whether it
  fired and follows T6 / T7 / T8 exactly;
- `class OrderedIds`, with dict semantics:
  - `insert_or_keep(id) -> slot`;
  - `erase(id)`;
  - `snapshot() -> std::vector<Entry>`;
  - tombstones, compacted outside a walk;
- a template `walk(snapshot, step_fn)`. An error from `step_fn` stops it.

**gtests:**
- an overwrite keeps its slot; erase then insert appends;
- a snapshot is not affected by an insert or erase during the walk;
- an erase by id during the walk removes a re-inserted entry;
- multi-period collapse;
- `delay <= 0` gives a one-shot;
- duration against absolute time;
- done sticky;
- an abort leaves the rest unstepped;
- double sums bit-equal to reference values.

- [ ] Write failing gtests → implement → build → `ctest --test-dir build -R TimerTable`
  → commit.

### Task 8a.3: Bindings: `TimerRecord`, `TimerTable`, the C walk; delete the Python bodies (M)

**Files:**
- new `native/src/host/timer_bindings.cc` (+ `.h`), in
  `HOST_BINDINGS_SOURCES` and `DAUNTLESS_HOST_EXACT_FP_SOURCES`;
- `host_bindings.cc` (one `timers::install(m)`);
- `method_getters.cc` `kFixed` (the timer block);
- `engine/appc/c_getters.py` (`_timers()`, plus `install(TGTimer)`);
- `engine/appc/timers.py`.

**Interface (spec §3.1):**
- **`_h.timer_record()`** makes the non-GC record. `TGTimer.__init__`
  stores it, under a name chosen here.
- **`TGTimer` C methods:** `SetTimerStart` / `GetTimerStart` /
  `SetDelay` / `GetDelay` / `SetDuration` / `GetDuration`, with `float()`
  coercion.
- **`TGTimer` Python:** test-only properties `_start` / `_delay` /
  `_duration` / `_next_fire` / `_done`; `__reduce_ex__` raises
  `TypeError`.
- **`TGTimerManager.__init__`** stores `_timer_table` (GC-tracked, with
  traverse and clear).
- **`TGTimerManager` C methods:** `AddTimer`, `RemoveTimer`,
  `DeleteTimer` (dict-key semantics), `tick` and `get_time`. `get_time`
  becomes a FIXED getter, and its slot-getter entry is removed from
  `_table()`.
- **`_time`** becomes a property over the table.
- **`_timers`** becomes a live view (spec §3.1), whose `clear()` clears the
  table.
- **The walk pushes `nativectx::Scope(kDelivery)`** around each `AddEvent`.
- **Deleted:** `_advance`, `_fire_pending`, the Python `tick` / `AddTimer`
  / `RemoveTimer` / `DeleteTimer` and setter and getter bodies, and the
  `gc` guard.

**Tests (non-launch, new):**
- `tests/unit/test_native_timer_walk_quiet.py`: 300 timers, none due, so
  the trace of engine frames during `tick` is empty; the label is seen
  under a due delivery.
- `tests/unit/test_native_timer_records.py`:
  - a TGTimer → event → wrapper → condition → timer cycle is collected by
    `gc.collect()` (the leak guard);
  - copy and pickle raise;
  - `_timers.clear()` clears the table, and other mutations raise;
  - `DeleteTimer(None)` / `(5.0)` / `([])`;
  - `get_time` is the fixed getter (`c_getters.INSTALLED`).

**Focused runs:**
- `tests/unit/test_timer_differential.py` (live = native now, vs the
  oracle: green)
- `tests/unit/test_native_timer_walk_quiet.py`
- `tests/unit/test_native_timer_records.py`
- `tests/unit/test_c_getters.py`
- `tests/unit/test_add_timer_returns_id.py`
- `tests/unit/test_timer_registry_release.py`
- `tests/unit/test_event_bus_differential.py`
- the tree guards

- [ ] Write failing tests → implement → build → focused runs → commit.

### Task 8a.4: Callers, tests, exit check, vectors (S-M)

**Files:**
- `engine/host_loop.py`: `_reset_timers` over the view plus `DeleteTimer`,
  keeping its "keys copied, gone ones skipped" rule; the `_time` writes
  stay.
- `tools/mission_harness.py` and `tests/conftest.py`: no change expected
  (`.clear()` and `_time`); check them.
- `tests/unit/test_timers.py`: the per-instance `_advance` patches (~230)
  and the GC tests move onto the differential's `_GCDeleter` cases. The
  pins they made are kept.
- Each other test that reads `._timers` (grep): adjust only where it uses
  more than the view offers.
- `tests/unit/test_stage4_exit_no_python_ship_pass.py` (launch-list, edit
  only): delete the `TGTimerManager.tick` DRIVER; update the docstring
  (exception (a) closed).
- `tests/fixtures/timer_vectors.json` comes from
  `timer_diff.py --record` against the oracle, plus a drift test in
  `test_timer_differential.py`. Show that the vectors catch the four
  planted mutations (backup and restore by copy).

**Focused runs (non-launch, grep-checked):**
- `tests/unit/test_timers.py`
- `tests/unit/test_timer_differential.py`
- `tests/unit/test_add_timer_returns_id.py`
- `tests/unit/test_timer_registry_release.py`
- `tests/unit/test_loop.py`
- `tests/unit/test_mission_change.py`
- `tests/unit/test_ai_teardown_on_death.py`
- `tests/unit/test_ai_tree_release_on_replace.py`
- `tests/unit/test_optimized_fire_script_identity.py`
- `tests/unit/test_particles_sequence.py`
- `tests/unit/test_condition_timer_end_to_end.py`
- `tests/integration/test_missionlib_timer.py`
- `tests/integration/tutorial/test_m2objects.py`
- `tests/integration/tutorial/test_m3gameflow.py`
- `tests/integration/test_ai_goforward_smoke.py`
- `tests/integration/test_ai_intercept_smoke.py`
- `tests/integration/test_ai_stay_smoke.py`
- `tests/integration/test_ai_turn_to_orientation_smoke.py`
- `tests/integration/test_maneuver_loop_smoke.py`
- `tests/integration/test_quickbattle_setup_e2e.py`
- `tests/integration/test_warp_clears_target_on_arrival.py`
- `tests/unit/test_c_getters.py`
- the tree guards

- [ ] Implement → focused runs → commit. Report the list of test files
  changed and why.

### End of 8a (controller; ask Mark first)

- the headless golden A/B against the 8.0 tip;
- `tests/integration/test_native_ai_ab.py`;
- `tests/unit/test_stage4_exit_no_python_ship_pass.py`;
- `tests/integration/test_gameloop_harness.py`;
- `tests/integration/test_whole_ticks.py`;
- `tests/integration/test_host_frame_sim.py`;
- `tests/host/test_qb_battle_end.py`;
- `tests/host/test_qb_late_arrivals.py`;
- `tests/host/test_mission_session.py`;
- `tests/host/test_quickbattle_boot.py`.

A moved scene stops and goes to Mark.

---

## 8b TimeSlice (worktree B)

### Task 8b.1: Freeze the TimeSlice oracle; differential, green on today (S)

**Files (new):**
- `tests/helpers/time_slice_oracle.py`: `time_slice.py:30-220`, verbatim;
- `tests/helpers/time_slice_diff.py`;
- `tests/unit/test_time_slice_differential.py`.

**The ops:**
- construct (with a default or an explicit manager), drop the last
  reference, `Remove`, `clear`, re-Add;
- two managers;
- `SetDelay` / `SetPriority` / `SetDelayUsesGameTime`, inside `Update`
  and between ticks;
- a `PythonMethodProcess` whose owner dies, and one with an owner that
  cannot be weakly referenced;
- `delay <= 0` one-shots;
- equal priorities;
- raises.

**What it compares:** the trace `(tick, mgr, label, dTimeAvailable)`, then
after each op: each manager's `_live()` labels in order, and each process's
`(priority, delay, uses, next_fire, mark)`.

- [ ] Green live vs oracle.
- [ ] Planted mutations must each fail: an unstable sort, a restamp from
  the grid, a removed process skipped, `_next_fire` reset on re-Add.
- [ ] Focused runs: `tests/unit/test_time_slice_differential.py`,
  `tests/unit/test_time_slice.py` and the tree guards. Commit.

### Task 8b.2: Python-free `ProcessTable` core + gtest (S-M)

**Files (new):**
- `native/src/host/time_slice_table.{h,cc}`, in `dauntless_host_core`;
- `native/tests/host/time_slice_table_test.cc`, in `host_tests`.

**Interface:**
- `struct ProcState { int64_t priority; double delay; bool game; double next; uint64_t mgr_serial, epoch; }`;
- `bool due(double t, double next)`: `t > next + 1e-6`;
- `restamp(t, delay)`;
- `stable_order(due_entries)`;
- compaction over a liveness callback.

**gtests:**
- the 1e-6 rule at exact multiples of 1/60;
- NaN means unscheduled, +inf means spent;
- ties keep registration order;
- compaction keeps the relative order.

- [ ] Write failing gtests → implement → build →
  `ctest --test-dir build -R ProcessTable` → commit.

### Task 8b.3: Bindings: `ProcessRecord`, the C tick, `PythonMethodProcess.Update`; delete the Python bodies (M)

**Files:**
- new `native/src/host/time_slice_bindings.cc` (+ `.h`), in both source
  lists;
- `host_bindings.cc` (one `timeslice::install(m)`);
- `method_getters.cc` `kFixed` (the TimeSlice block);
- `engine/appc/c_getters.py` (`_time_slice()`);
- `engine/appc/time_slice.py`.

**Interface (spec §3.2):**
- **The process record.** `TimeSliceProcess.__init__` creates it, then
  `Add`s the process.
- **C method descriptors:**
  - `Set/GetPriority` (`int()` semantics), `Set/GetDelay` (`float()`) and
    `Set/GetDelayUsesGameTime`;
  - `TimeSliceProcess.Update`, a no-op;
  - `PythonMethodProcess.Update`.
- **Properties** `_priority` / `_delay` / `_delay_uses_game_time` /
  `_next_fire`.
- **The manager:** `_process_table`, GC-tracked, whose entries own a
  weakref each. Its C methods are `Add`, `Remove`, `clear`, `_live`,
  `count` and `tick`. `tick` pushes `kDelivery` around each `Update`.
- **Deleted:** `_procs`, `_epoch`, `_manager`, and the Python `tick` /
  `_live` / `Add` / `Remove` / `clear` / `count` and field bodies.
- **Kept Python:** `SetFunction`, `SetInstance`, `_set_instance` and
  `_resolve_instance`.
- **Platform:** a weakref read through `PyWeakref_GetRef` where available,
  else `PyWeakref_GetObject` + INCREF.

**Tests (non-launch, new):**
- `tests/unit/test_native_time_slice_quiet.py`: 200 processes, none due;
  no engine frame during `tick`.
- `tests/unit/test_native_time_slice_records.py`:
  - a process freed by refcount and by a collection is gone at the next
    tick;
  - a `Remove`d one still runs when it is in the due list;
  - `_next_fire` survives `clear` + re-Add.

**Focused runs:**
- `tests/unit/test_time_slice_differential.py`
- `tests/unit/test_native_time_slice_quiet.py`
- `tests/unit/test_native_time_slice_records.py`
- `tests/unit/test_time_slice.py`
- `tests/unit/test_time_slice_self_register.py`
- `tests/unit/test_c_getters.py`
- the tree guards

**Once, after the build:** run
`PYTHONMALLOC=debug uv run pytest tests/unit/test_time_slice_differential.py -p no:cacheprovider`.
The debug allocator turns a use-after-free (an over-DECREF in the table or
the tick) into a deterministic crash; the refcount rows catch the rest.

**The harness reads these private names** (`tests/helpers/time_slice_diff.py`):
- manager `_live()`, which every state row reads;
- manager `_epoch`, in three places: the run's per-manager baseline
  (`_World.__init__`), `mark_of`, and the `add` action's coverage note;
- process `_next_fire`, in state rows and the `boundary` op;
- process `_manager`, the mark. `_World.mark_of` is its only reader.

Processes are otherwise read only through their getters.

Deleting `_epoch` and `_manager` (above) means those readers change in
this same task. `mark_of` must read the mark from the record and keep the
`(manager, epoch since the run began)` form. The C manager needs a
readable epoch, or the baseline moves into the record API.

- [ ] Write failing tests → implement → build → focused runs → commit.

### Task 8b.4: Callers, tests, exit check, vectors (S)

**Files:**
- `engine/appc/ai_teardown.py`: check ~253-256 still works (`_live()`,
  `_resolve_instance`, `Remove`).
- `tests/unit/test_time_slice.py` (~269 counts `_procs`): rewrite it onto
  the differential, or onto `count()`.
- `tests/conftest.py`: `g_kAIManager.clear()` stays.
- `tests/unit/test_stage4_exit_no_python_ship_pass.py` (edit only): delete
  the `TimeSliceProcessManager.tick` DRIVER.
- `tests/fixtures/time_slice_vectors.json`, plus a drift test. Show that
  the vectors catch the planted mutations.

**Focused runs:**
- `tests/unit/test_time_slice.py`
- `tests/unit/test_time_slice_self_register.py`
- `tests/unit/test_time_slice_differential.py`
- `tests/unit/test_loop.py`
- `tests/unit/test_ai_teardown_on_death.py`
- `tests/unit/test_ai_event_creator_children_release.py`
- `tests/unit/test_gc_refreeze_ai_trees.py`
- `tests/unit/test_ai_walk_nothing_due_no_python.py`
- `tests/unit/test_stage5a_glue_pin.py`
- `tests/unit/test_stage5b_fire_pin.py`
- `tests/unit/test_ai_node_mirror_pushes.py`
- `tests/unit/test_ai_sdk_scripts_differential.py`
- `tests/integration/test_ai_stay_smoke.py`
- the tree guards

- [ ] Implement → focused runs → commit.

### End of 8b (controller; ask Mark first)

- the golden A/B against the 8.0 tip;
- `tests/integration/test_native_ai_ab.py`;
- `tests/unit/test_stage4_exit_no_python_ship_pass.py`;
- `tests/unit/test_time_slice_owner_lifetime.py`;
- `tests/integration/test_whole_ticks.py`;
- `tests/integration/test_host_frame_sim.py`.

---

## 8c Proximity P1 (worktree C, on the 7d tip)

### Task 8c.1: Freeze the pass oracle; differential with door seeds, green on the 7d tip (S)

**Files (new):**
- `tests/helpers/proximity_pass_oracle.py`. Today's
  `proximity_table.{_Table, _levels, _key, _build, _run, _finish_old_way,
  evaluate, touch, retrigger, location_is_stored}` with their OWN epoch and
  table, plus `_reference_pass`. It is not the existing
  `proximity_oracle.py`.
- `tests/helpers/proximity_pass_diff.py`.
- `tests/unit/test_proximity_pass_differential.py`.

**The ops:**
- set create and delete;
- `_sets` assignment;
- a `g_kSetManager` swap;
- the first `GetProximityManager`;
- `AddObject` / `AddProximityCheck`;
- `AddObjectToCheckList` / `RemoveObjectFromCheckList` / `SetRadius` /
  anchor changes / `SetTriggerType` re-arms;
- `RemoveAndDelete`;
- `forget_deleted`;
- moves;
- `_ALWAYS` rows (an object that answers `GetWorldLocation` itself);
- raises inside handlers.

**Audit:** every pass also computes the frozen `_key` and fails if the
table is fresh by the epoch while the key changed.

**Also in this task:** grep `tests/` for an `App.g_kSetManager` replaced by
a non-`SetManager`; list them.

- [ ] Green live vs oracle.
- [ ] Planted mutations must each fail: one door's touch deleted; finish
  from k + 1.
- [ ] Focused runs: `tests/unit/test_proximity_pass_differential.py`,
  `tests/unit/test_proximity_table.py` and the tree guards. Commit.

### Task 8c.2: Epoch in C; the doors; build-safe creation (S-M)

**Files:**
- new `native/src/host/proximity_pass.cc` (+ `.h`; the epoch part), in
  both source lists, and `proxpass::install(m)` in `host_bindings.cc`;
- `engine/appc/proximity_table.py`: `touch` → `_h.proximity_touch()`, and
  the build records `_h.proximity_epoch()` AFTER `_levels`;
- `engine/appc/sets.py`: the `_SetDict` methods and the `_sets` setter
  touch; `GetProximityManager`'s creation touches.

**Interface:** `_h.proximity_touch()` and `_h.proximity_epoch()`.

**Tests (non-launch):** in `tests/unit/test_proximity_table.py` or a new
`test_proximity_doors.py`:
- each door bumps the epoch;
- a build that creates managers leaves its table fresh, so the next tick
  does not rebuild (count the builds).

**Focused runs:**
- `tests/unit/test_proximity_pass_differential.py`
- `tests/unit/test_proximity_table.py`
- `tests/unit/test_proximity_doors.py`
- `tests/unit/test_proximity_manager_iteration.py`
- `tests/unit/test_proximity_manager_forgets_departed.py`
- `tests/unit/test_proximity_cache_generation.py`
- `tests/unit/test_proximity_cached_candidates.py`
- the tree guards

- [ ] Implement → build → focused runs → commit.

### Task 8c.3: The C pass loop (M)

**Files:**
- `native/src/host/proximity_pass.{h,cc}`: the pass;
- new `native/src/host/proximity_pass_core.h`: the loop as a template over
  `report / run / epoch / finish`;
- `native/tests/host/proximity_pass_core_test.cc`;
- `engine/appc/proximity_table.py`: `_build` hands its buffers to C;
  `evaluate`, `_levels` and `_key` are deleted from the per-tick path;
- `engine/appc/planet.py`: `evaluate_proximity_checks` is bound to the C
  entry, so the `loop.py` line is unchanged.

**Interface:**
- `_h.proximity_set_table(table, set_dict, epoch, anchors, objects, r2,
  want, n)`;
- `_h.proximity_install(build, run, finish)`;
- `_h.proximity_pass()`;
- the counter `proximity_always_rows`.

The pass reads `App.g_kSetManager.__dict__['_set_dict']`, and raises
`TypeError` when there is none. It calls
`dauntless::transform_store().proximity_report` on the buffers through the
buffer protocol, per call.

**gtests:** re-report from k + 1 after a run; finish on an epoch move;
nothing reported means no callback.

**Tests (non-launch, new):**
`tests/unit/test_native_proximity_pass_quiet.py`: 300 quiet pairs, no
engine frame.

**Focused runs:**
- `ctest --test-dir build -R ProximityPass`
- `tests/unit/test_proximity_pass_differential.py`
- `tests/unit/test_native_proximity_pass_quiet.py`
- `tests/unit/test_proximity_table.py`
- `tests/unit/test_proximity_check_evaluator.py`
- `tests/unit/test_proximity_excludes_checks.py`
- `tests/unit/test_proximity_manager_distance.py`
- `tests/unit/test_proximity_size_rule.py`
- `tests/unit/test_proximity_skips_torpedoes.py`
- `tests/unit/test_transform_proximity_report.py`
- `tests/unit/test_condition_in_range.py`
- `tests/integration/test_e1m2_orbit_haven.py`
- `tests/integration/test_orbit_planet_ai.py`
- the tree guards

- [ ] Write failing tests → implement → build → focused runs → commit.

### Task 8c.4: Tests, vectors (S)

- Rewrite the tests that called `proximity_table.evaluate()` directly onto
  the pass (grep).
- Convert the 8c.1 grep hits to `SetManager`.
- `tests/fixtures/proximity_pass_vectors.json`, plus a drift test. Show
  that the vectors catch the planted mutations.
- Focused runs: the 8c.3 list, plus the tree guards. Commit.

### End of 8c (controller; ask Mark first)

- the golden A/B against the 7d tip;
- `tests/integration/test_native_ai_ab.py`;
- `tests/unit/test_stage4_exit_no_python_ship_pass.py`;
- `tests/integration/test_enemy_group_change_reaches_conditions.py`;
- `tests/integration/test_e6m3_shuttle_landing.py`;
- `tests/integration/test_e6m5_shuttle_landing.py`;
- `tests/integration/test_sensor_probe_launch.py`;
- `tests/host/test_qb_spawn.py`;
- `tests/host/test_quickbattle_group_edit_music.py`;
- `tests/host/test_quickbattle_late_enemy_music.py`;
- `tests/integration/test_whole_ticks.py`.

---

## 8d Tick queues, D2 (worktree D)

### Task 8d.1: Freeze the queue oracle; differential, green on today (S)

**Files (new):**
- `tests/helpers/tick_queue_oracle.py`: `apply_pending_alert_levels`,
  `ObjectGroup._mark_changed`'s queue tail and `deliver_changes`,
  `ConditionEventCreator.ConditionChanged`'s append and
  `deliver_condition_events`, and `effect_queue.boundary`'s condition
  drain, all verbatim;
- `tests/helpers/tick_queue_diff.py`;
- `tests/unit/test_tick_queue_differential.py`.

**The ops:**
- posts of each kind, from outside and from inside each kind's handlers;
- a duplicate group mark;
- `Exception` and `BaseException` in `SetAlertLevel`, in a group handler
  and in a condition handler;
- a boundary drain in the middle of a tick;
- the mission-swap clears.

**What it compares:** the trace `(kind, label, event type, dest)` and each
queue's contents after every op.

- [ ] Green live vs oracle.
- [ ] Planted mutations must each fail: groups not swapped first;
  conditions drained once; alerts taken without the copy.
- [ ] Focused runs: `tests/unit/test_tick_queue_differential.py` and the
  tree guards. Commit.

### Task 8d.2: The native `TickQueues`; switch the posts and drains (M)

**Files:**
- new `native/src/host/tick_queues.{h,cc}`, in both source lists, and
  `tickq::install(m)`;
- `engine/appc/ships.py` (~1300 post; delete `_pending_alert_levels` and
  `apply_pending_alert_levels`);
- `engine/appc/objects.py`: `_mark_changed` posts; new Python
  `ObjectGroup._post_changed(group)` (today's per-group body); delete
  `_changed` and `deliver_changes`;
- `engine/appc/ai.py`: `ConditionChanged` posts; new
  `_log_condition_event_failure(e)`; delete `_pending_condition_events`
  and `deliver_condition_events`;
- `engine/appc/effect_queue.py` (~543): `_h.tickq_drain_conditions()`;
- `engine/core/loop.py` (~69-80): one `_h.tickq_drain()`;
- `engine/host_loop.py` (~4465, ~7801-7807): `_h.tickq_clear(kind)`;
- `tests/conftest.py`: the queue clears in the per-test reset, if the old
  lists were reset there (grep).

**Interface:**
- `_h.tickq_post_alert(ship, level)`;
- `_h.tickq_post_group(group)`;
- `_h.tickq_post_condition(evt)`;
- `_h.tickq_drain()`;
- `_h.tickq_drain_conditions()`;
- `_h.tickq_clear(kind)`;
- `_h.tickq_snapshot(kind)`;
- `_h.tickq_install(post_group_body, log_condition_failure)`.

**Tests (non-launch, new):**
`tests/unit/test_native_tick_queues_quiet.py`: empty queues, no engine
frame during `tickq_drain()`.

**Focused runs:**
- `tests/unit/test_tick_queue_differential.py`
- `tests/unit/test_native_tick_queues_quiet.py`
- `tests/unit/test_ship_alert_event.py`
- `tests/unit/test_ship_alert_level.py`
- `tests/unit/test_condition_event_creator_deferred.py`
- `tests/unit/test_object_group_membership_events.py`
- the tree guards

- [ ] Write failing tests → implement → build → focused runs → commit.

### Task 8d.3: Tests, vectors (S)

- Rewrite the readers of the deleted lists onto `_h.tickq_snapshot` /
  `tickq_clear`:
  - `test_ai_primitives.py`
  - `test_condition_event_creator_deferred.py`
  - `test_condition_in_range.py`
  - `test_fresh_world_releases.py` (its grep hit is a docstring;
    non-launch)
  - `test_mission_swap_drops_queued_group_and_condition_events.py`
  - `test_object_group_membership_events.py`
  - `test_ship_alert_event.py`
  - `test_tgcondition_cast_and_ids.py`
  - `tests/host/test_alert_keys.py` (launch: edit only)
- `tests/fixtures/tick_queue_vectors.json`, plus a drift test. Show that
  the vectors catch the planted mutations.

**Focused runs:**
- the 8d.2 list
- `tests/unit/test_ai_primitives.py`
- `tests/unit/test_condition_in_range.py`
- `tests/unit/test_fresh_world_releases.py`
- `tests/unit/test_mission_swap_drops_queued_group_and_condition_events.py`
- `tests/unit/test_tgcondition_cast_and_ids.py`
- `tests/unit/test_ship_alert_powers_shields.py`
- `tests/unit/test_ship_alert_powers_weapons.py`
- `tests/unit/test_shield_alert_cycle_does_not_recharge.py`
- `tests/unit/test_damage_queue_mission_swap.py`
- `tests/unit/test_set_condition_percentage.py`
- `tests/unit/test_subsystem_threshold_events.py`
- `tests/unit/test_loop.py`
- the tree guards

- [ ] Implement → focused runs → commit.

### End of 8d (controller; ask Mark first)

- the golden A/B against the 8.0 tip;
- `tests/unit/test_stage4_exit_no_python_ship_pass.py`;
- `tests/host/test_alert_keys.py`;
- `tests/host/test_quickbattle_group_edit_music.py`;
- `tests/host/test_quickbattle_late_enemy_music.py`;
- `tests/integration/test_enemy_group_change_reaches_conditions.py`;
- `tests/unit/test_damage_effect_queue.py`;
- `tests/integration/test_whole_ticks.py`;
- `tests/integration/test_host_frame_sim.py`.

---

## 8.end Integration (serial)

### Task 8.end.1: Merge, retire the oracles, docs (S)

**Merge:** on `ws/native-app-stage8` (off the 7d tip), merge 8.0, A, B, D
and C. Resolve the registration lines by keeping both sides.

**Retire:** delete `timer_oracle.py`, `time_slice_oracle.py`,
`proximity_pass_oracle.py` and `tick_queue_oracle.py`. The four
differentials replay their vectors (the `"oracle"` impl is removed).

**Docs:**
- the spec's §11 Outcome;
- programme item 4: exception (a) closed; a Stage 8 status line;
- the exit test's module docstring;
- the `timers.py` / `time_slice.py` / `proximity_table.py` docstrings;
- CLAUDE.md only if a row describes these walks (none found in planning).

**Focused runs:**
- the four differentials
- the four quiet-tick pins
- `tests/unit/test_c_getters.py`
- `tests/unit/test_loop.py`
- `ctest --test-dir build -R "TimerTable|ProcessTable|ProximityPass"`
- the tree guards

- [ ] Implement → build → focused runs → commit.

### End of Stage 8 (controller; Mark)

- the integrated golden A/B against the 7d tip;
- the union of the four launch lists above;
- a Release perf capture of `combat_stress` at 128 ships against SIG-248's
  rows (a new SIG):
  - `gl.timers.game` / `gl.timers.real` / `gl.timeslice` /
    `gl.proximity` should approach 0;
  - `sim.gameloop` must not get worse;
  - record `proximity_always_rows` and `g_kAIManager.count()`;
- Mark's live checks (spec §8): E1M1, E1M2, a Quick Battle, a warp tunnel,
  the PowerDisplay refresh and the collision alert;
- the merge gate only when Mark says to merge.
