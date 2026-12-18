# Stage 9+10 (AI edges and construction, death and lifetime, combat presentation) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After this stage the AI walk, the combat step and its boundary
enter Python only to call SDK code or a named per-event body of ours:
- AI activation / focus / deactivation edges decided on rows, SDK hooks
  called only where a class defines them; per-row tree construction;
  the EvalFunc verdict, the root's end and the tree detach in C;
- the death and lifetime schedules walked in C at today's tick position,
  with the AI teardown on death;
- the effect-queue drain, HIT_PRESENT, the VFX tables, feeds and particle
  controllers native; P re-sequenced natively;
- K2's resting contacts presented with no Python.

**Architecture:** ONE branch `ws/native-app-stage910` off `release/0.4`
`1127a7a2d`, one worktree, one `build/`. Task 0 records every contract
from today's Python; the tasks then delete each Python body and write the
native one in the same commit (the branch may be red between tasks). Two
headless checkpoints (after A+B, after C) and the stage end gate it.

**Tech Stack:** C++20 with the CPython C API (`native/src/host`; the
Python-free AI core `native/src/combat/src/ai_walk.cc`; new host TUs),
Python 3.11, pytest, gtest (`host_tests`, `combat_tests`).

**Spec:** `docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md`
Recons `s9/recon/r-9.md`,
`s10/recon/r-10.md`; their errors are in spec §15.

## Global Constraints

- **Rules:** session scratchpad `rules-stage8.md`, all of it, with these
  changes for this stage (decision 4):
  - ONE branch and ONE worktree for the stage; the branch may be broken
    between tasks; no switch, no fallback, no dual path: delete the Python
    body and write the native one in the same commit;
  - **no launches** by any task agent. Launch-list files are edited, never
    run. The golden A/B and vector replay at the two checkpoints are run by
    the controller (headless, no Mark, decision 4); every other launch
    waits for the controller to say Mark consented;
  - the banned git commands stay banned; stage explicit paths only; commit
    with `git commit -F <file>`;
  - build with `cmake --build build -j 6 --target dauntless _dauntless_host host_tests combat_tests`
    only (never reconfigure, never a bare `-j`);
  - pytest runs named files only: `uv run pytest <files> -p no:cacheprovider`
    (never an empty list: that is the whole suite);
  - gtests: `ctest --test-dir build -R <Suite>`.
- **Commit trailers (exactly):**
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` /
  `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- **Vectors are the contract.** After Task 0 a vector or a golden scene that
  moves is BLOCKED: diagnose (for a golden, gen-2 GC pass ticks first), report,
  never re-record. The ONE exception is decision 3's P re-recording, done in
  Task D1 only, with the ruling named in the commit.
- **Never baseline, skip or xfail.** Label every constraint SDK-forced, our
  design or platform.
- **Tree guards, after every task:** `tests/docs/test_doc_consistency.py`,
  `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`,
  `tests/unit/test_gate_tiers.py`, `tests/unit/test_owned_field_guard.py`
  (+ the 7b ledger / in-place guards and the C++ ratchet the 7c plan named).
- **Launch-list / launch-suspect files (edit only, never run):**
  `tests/integration/test_golden_fights.py`, `tests/integration/test_native_ai_ab.py`,
  `tests/unit/test_ai_walk_vectors_launch.py`, `tests/unit/test_stage4_exit_no_python_ship_pass.py`,
  `tests/integration/test_presentation_rng_falsifier.py`,
  `tests/integration/test_native_damage_differential.py`,
  `tests/unit/test_ai_freed_after_scene.py`, `tests/unit/test_native_k2_dispatch.py`,
  `tests/unit/test_quickbattle_end_frees_battle.py`, everything under `tests/host/`,
  the render-golden tests (`tests/host/test_native_beam_feed.py`,
  `test_native_torpedo_feed.py`). Before any focused run, grep the file for
  `headless_mission.load|golden_fight|gameloop_harness|host_frame_fight|run_scene|posed_fight`
  and for a `k1_fight` / `k3_fight` SCENE run (an import of a helper
  function is fine): a hit is a launch-suspect, report it, do not run it.
- **New native code goes in NEW files** (`host_bindings.cc` is 28k lines):
  each new TU registers with one `install(m)` line and one CMake line; the
  walks' TUs join `DAUNTLESS_HOST_EXACT_FP_SOURCES`.
- **Line numbers** are from `1127a7a2d`; re-anchor by name.

## Review Focus (per track review)

1. **Order** (SDK-observable): every callout in today's relative position;
   `_active` before `Activate`; LostFocus before SetInactive; the drain's
   nesting / hold / epoch; deaths before K1 / K2.
2. **Re-entrancy:** each table's mid-walk quirk (live list, in-place
   compaction, snapshot, FIFO) reproduced; no raw pointer into a table held
   across a callout.
3. **GC:** C tables owning Python references traverse them; no non-GC
   record owns a Python object that can be in a cycle (8a precedent).
4. **Absent vs default** in the row-init template.
5. **The golden spies' retarget** (D5, E1): rows identical in shape and
   content to the base helpers'.

## Order, parallelism and sizes

| # | Task | Track | Size (sessions) | Depends on |
|---|---|---|---|---|
| 0 | Record the contracts (R1-R4, R6-R11) + recorders + mutation proofs | — | 1.0-1.5 | — |
| A1 | Object row fields: iid (TrackedInstances door), deleted, eligible; player-handle doors | A | 0.25 | 0 |
| A2 | AI / Condition row fields, `_method_flag`, owned `_script_instance` / `_active` / `_instance` | A | 0.5 | 0 |
| A3 | `init=` defaults, row plans, `ai_node_init` / `condition_init`, ctor rewrite | A | 0.75-1.0 | A2 |
| B1 | Activation edges + condition SetActive native; R1 filter goes live | B | 0.75 | A2 |
| B2 | Focus edges native | B | 0.5 | B1 |
| B3 | `_memoisable_evalfunc` in C, verdict in row | B | 0.25 | A2 |
| B4 | Root `US_DONE` + `aitree_deactivate_tree` | B | 0.5 | B2 |
| B5 | Mutators as single calls + `_activate_builder` in C | B | 0.5-0.75 | A3 |
| B6 | (conditional) native id registries | B | 0.5 | A3 + census |
| B7 | A+B pins and exit-test edits | B | 0.25 | all A, B |
| CP1 | **Checkpoint 1** (controller) | — | 0.25 | B7 |
| C1 | Ship death walk + `_mark_dead` + AI teardown + lock scan | C | 1.0 | CP1 |
| C2 | Lifetime, subsystem cascade, rock death countdowns | C | 0.5 | C1 |
| C3 | Damage-system queues (breach, visible, internal blast) — cut line | C | 0.75 | A1, D2* |
| CP2 | **Checkpoint 2** (controller) | — | 0.25 | C3 |
| D1 | Native P (re-sequenced) + the one P re-recording | D | 0.25 | 0 |
| D2 | VFX tables + feeds + readbacks | D | 0.75 | A1, D1 |
| D3 | Particle records + feed; tickables deleted | D | 0.75 | D2 |
| E1 | K2 rests native; golden spy retarget (beam contacts, VFX) | E | 0.5 | D2 |
| D4 | Native effect drain | D | 0.75 | A1 |
| D5 | HIT_PRESENT native + `hull_wear` native; golden spy retarget (hit_present) | D | 1.0-1.25 | D1, D2, D4, E1 |
| D6 | D+E pins, guards, exit-test edits | D | 0.25 | D5 |
| END | Stage end (controller; Mark) | — | 0.5 + Mark | all |

\* C3 spawns shockwaves into D2's table. Either run D1-D2 before C3 (the
recommended order below) or let C3 call the Python `shockwaves.spawn`
until D2 lands (it is a thin binding after D2 either way).

**Recommended sequence:** 0 → A1 → A2 → A3 → B1 → B2 → B3 → B4 → B5 →
(B6) → B7 → **CP1** → D1 → D2 → C1 → C2 → C3 → **CP2** → D3 → E1 → D4 → D5 →
D6 → END. (D1-D2 are pulled before C because C3 and C1's cascade lights
write their tables; they do not touch anything CP2 checks except through
the vectors, which are P-masked.)

**Parallel agents (same branch, same worktree):** there is ONE `build/`
and shared registration lines (`host_bindings.cc` install lines,
`native/src/host/CMakeLists.txt`, `tests/conftest.py`,
`tests/unit/test_stage4_exit_no_python_ship_pass.py`,
`engine/host_loop.py`'s combat step), so **no two agents ever work at the
same time**. Agents can be swapped between tasks; what matters is which
tasks are order-free:

| Relationship | Tasks |
|---|---|
| Order-free (may be handed to different agents back to back, either order) | B3 vs B1/B2/B4; B5 vs B1-B4 (after A3); D1 vs A1-A3 (after Task 0); D3 vs E1; D4 vs D2/D3/E1 |
| Strictly ordered (same core functions; hand over only at a commit) | A2 → A3 → B5; B1 → B2 → B4 (`ai_walk.cc`'s root end); C1 → C2; D2 → E1 → D5; D4 → D5 |
| Never concurrently, never on another branch | any two tasks (one build tree, decision 4: no parallel branches) |

Reviews: one per track (A+B after B7, C after C3, D+E after D6), on the
track's diff, the reviewer given the code and the spec's §5-§8, not these
task summaries.

**Estimate:** the task sizes sum to ≈ 12-14 "recon sessions" (r-9 said
3.5-4.5 for Stage 9, r-10 7.5-9 for Stage 10 with a bit-exact P and per
sub-stage oracles; this plan drops the bit-exact P, the debris chunks and
the per-sub-stage freeze/retire cycles, and adds the AI teardown on death,
the golden spy retarget and the combined Task 0). Stages 7b-7e and 8 were
recon-sized at several sessions each and were built in about a day each,
so the working estimate is **≈ 6-8 sessions**, the risk concentrated in
A3 (GC timing on the golden), D5 (the callouts and the spy retarget) and
any checkpoint diagnosis.

---

## Task 0: Record the contracts (before ANY code change) (L)

**Why first:** decision 4. Every Python body this stage deletes is the
reference for a vector recorded here; nothing in `engine/` or `native/`
changes in this task.

**Files (new unless marked):**
- `tests/helpers/ai_walk_vectors.py` (modify): `check()` applies the
  fixed filter (drop `call` / `ret` / `raise` entries whose name is
  `cond.SetActive` or `cond.SetInactive`) to both the stored vector and
  the live log; a module constant `FILTERED_NAMES` with the ruling's
  reference. The recorder's wrappers stay until B1.
- `tests/helpers/fake_instances.py`: a `TrackedInstances` factory for
  tests (A1 later gives it `owns_rows=True`; here it is the plain class).
- `tests/helpers/ai_edge_scenes.py` + `tools/record_ai_edge_vectors.py`
  → `tests/fixtures/ai_edge_vectors.json.gz` (R2: the spec §9 list of
  directed scenes, recorded with the `ai_walk_vectors` recorder).
- `tests/helpers/ai_row_dump.py` + `tools/record_ai_row_init_vectors.py`
  → `tests/fixtures/ai_row_init_vectors.json.gz` (R3).
- `tools/record_evalfunc_verdicts.py` →
  `tests/fixtures/evalfunc_memoisable_vectors.json` (R4).
- `tests/helpers/death_schedule_diff.py` (+ `--record`) →
  `tests/fixtures/death_schedule_vectors.json.gz` (R6).
- `tests/helpers/damage_queue_diff.py` →
  `tests/fixtures/damage_queue_vectors.json.gz` (R7).
- `tests/helpers/effect_drain_diff.py` →
  `tests/fixtures/effect_drain_vectors.json.gz` (R8).
- `tests/helpers/hit_present_corpus.py` →
  `tests/fixtures/hit_present_vectors.json.gz` (R9), P scripted by
  monkeypatching `presentation_rng._rng` with a scripted generator that
  maps a fixed value list into each method's range (the same mapping D1's
  test-only `script()` implements).
- `tests/helpers/presentation_feed_scenes.py` →
  `tests/fixtures/presentation_feed_vectors.json.gz` (R10).
- `tests/helpers/k2_rest_scenes.py` →
  `tests/fixtures/k2_rest_vectors.json.gz` (R11).
- Replay tests, one per file, each with its completeness check:
  `tests/unit/test_ai_edge_vectors.py`, `test_ai_row_init_vectors.py`,
  `test_evalfunc_verdict_vectors.py`, `test_death_schedule_vectors.py`,
  `test_damage_queue_vectors.py`, `test_effect_drain_vectors.py`,
  `test_hit_present_vectors.py`, `test_presentation_feed_vectors.py`,
  `test_k2_rest_vectors.py`. Each replays against TODAY's code and is
  green at the end of Task 0.

**Recording rules:** labels by creation order, floats by `.hex()`,
automatic gc off except the gc-mode cases, P values never stored (events
or scripted), gzip mtime 0 / no name above ~200 KB, decompressed-text
drift test while the recorder's Python source still exists (dropped by
the task that deletes that source).

**Mutation proofs (one-off, recorded in the commit message):** cp-backed,
diff-verified restore. Each must fail its replay:
- R1 filter: drop one `cond.Activate` line from a live log;
- R2: `_on_activated` loops conditions in reverse; LostFocus clears
  `_has_focus` before the call; Kahn uses `queue.pop()`;
- R3: one template default flipped (`_interruptable = False`);
- R4: `_memoisable_evalfunc` skips nested code objects;
- R6: `ship_death.advance` iterates a snapshot; `_sound_due` `<` for `<=`;
  `object_lifetime` writes before subtracting;
- R7: the breach FIFO pops from the end;
- R8: a nested flush delivers the whole queue; `reset()` inside a
  delivery does not end the outer drain;
- R9: audio before smoke; the smoke throttle after the roll;
- R10: explosion-light birth at the first sighting's position;
- R11: the rock flag ignored.

**Focused runs:** the nine new replay tests; `tests/unit/test_ai_walk_vectors.py`,
`tests/unit/test_ai_sdk_scripts_vectors.py`; the tree guards.

**Controller, with Mark's consent (launch):** R5 (Release FedAttack
construction census) and R12 (B2d Release death-scene capture) into the
perf register as "before" signals. Also asks Mark the spec's §14
questions before A starts.

- [ ] Recorders → record → replay green on today → mutation proofs →
  commit (vectors need Mark's commit approval, spec §14 Q3).

---

## Track A — foundations

### Task A1: Object row fields iid / deleted / eligible (S)

**Files:**
- `native/src/combat/include/dauntless/combat/mirror.h`, `mirror.cc`:
  ObjectRow `obj_iid` (default -1), `obj_deleted`, `obj_eligible`; Field ids;
  the field-id table and its drift test.
- `engine/core/tracked_instances.py`: `TrackedInstances(owns_rows=False)`;
  an owning map writes `_h.combat_set_i(h, obj_iid, iid|-1)` on every
  mutating door for keys with a row; a new owner clears the previous
  owner's iids.
- `engine/host_loop.py` (`MissionSession.ship_instances` default factory
  at `:6515`): the owning map.
- `engine/appc/objects.py`: `_mark_deleted(obj)` used at `:1663` and `:1700`.
- `native_combat.k4_update` (K4's binding): writes `obj_eligible` with its
  verdict.
- `engine/appc/native_combat.py`: verify every `Game.GetPlayer()` change
  reaches `combat_set_player` (grep `SetPlayer`); add the missing door.
- `tests/helpers/fake_instances.py`: owning maps for tests.

**Interfaces:** `TrackedInstances(owns_rows: bool = False)`;
`objects._mark_deleted(obj) -> None`; row fields readable through
`_h.combat_get_i`.

**Tests (non-launch, new):** `tests/unit/test_row_iid_door.py` (every door,
the owner takeover, the audit owner == rows after a scripted realise /
teardown / removal sweep / clear), `tests/unit/test_row_deleted_flag.py`
(both writers, a row-less object keeps the `__dict__` key only),
`tests/unit/test_row_eligible.py`.

**Focused runs:** the three new files; `tests/unit/test_object_lifetime.py`;
`tests/unit/test_c_getters.py`; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task A2: AI / Condition row fields and the method flag (M)

**Files:**
- `mirror.h` / `mirror.cc`: AiNode `ain_hook`, `ain_script_inst_set`,
  `ain_script_inst_addr`, `ain_focus_got`, `ain_focus_lost`,
  `ain_done_fired`, `ain_done_fired_set`, `ain_memo_verdict_fn_addr`,
  `ain_memo_verdict`; Condition `cond_hook`, `cond_active`,
  `cond_inst_set`, `cond_inst_addr`, `cond_inst_activate`,
  `cond_inst_deactivate`; field-id table; drift test.
- `engine/appc/native_combat.py`: `_method_flag(value, name)` (from
  `_damage_event_flag:3825`, plus ASK for a class defining `__bool__` /
  `__len__`); `OwnedKeptInstance` gains a `flags=(names...)` argument that
  writes the per-name flags on each write; the focus flags recomputed when
  either `_script_instance` or `_preprocessing_instance` is written.
- `engine/appc/ai.py`: `PlainAI._script_instance = OwnedKeptInstance(...,
  flags=("GotFocus", "LostFocus"))`; `TGCondition._active =
  OwnedScalar(bool, key="cond_active")`; `ConditionScript._instance =
  OwnedKeptInstance(..., flags=("Activate", "Deactivate"))`; `Reset:656`
  reads the attribute (keeping its `or`).
- `engine/appc/ai_teardown.py:64,106-116`, `engine/systems/shuttle_service.py:1580`,
  `tests/helpers/ai_walk_vectors.py:438,444`: the attribute, never
  `__dict__`.
- `native/src/host/aitree.cc` `focus_instance_of_impl` (~2161): reads the
  owned field.

**Interfaces:** `native_combat._method_flag(value, name) -> 0|1|2`
(`METHOD_NONE` / `METHOD_CLASS` / `METHOD_ASK`).

**Tests (non-launch, new):** `tests/unit/test_stage910_method_flags.py`:
for every class in SDK `AI/PlainAI`, `AI/Preprocessors.py`, `Conditions/`
(found through `tools/dev_sdk.py`), the flag equals
`callable(getattr(instance_of_class, name, None))` on an instance-free
class check; `_AIScriptInstance` is ASK; a `__bool__` class is ASK.

**Focused runs:** the new file; `tests/unit/test_ai_node_owned_fields.py`,
`tests/unit/test_ai_node_rows.py`, `tests/unit/test_condition_activate.py`,
`tests/unit/test_ai_tree_release_on_replace.py`; R1/R2/R3 replays; the tree
guards.

- [ ] Implement → build → focused runs → commit.

### Task A3: Row plans and one init call per row (M-L)

**Files:**
- `engine/appc/native_combat.py`: `init=` on `OwnedScalar`, `OwnedRef`,
  `OwnedRefList`, `OwnedChildList`, `OwnedKept*`; `row_plan(cls, kind)`
  (kind, isa, hook kind, hidden-field check, template); plan cache cleared
  in `tests/conftest.py` with `_DISPATCH_BY_TYPE`.
- new `native/src/host/ai_row_init.{h,cc}`: `ai_node_init(obj, ship)`,
  `condition_init(obj)`, the C plan cache.
- `engine/appc/ai.py`: every constructor (`:127`, `:265`, `:527`, `:844`,
  `:908`, `:951`, `:1033`, `:1090`, `:1240`, `:1411`) starts with the init
  call and drops its owned-field assignments; `_allocate_id` stays last in
  `ArtificialIntelligence.__init__`.
- `tests/unit/test_ai_tree_construction_calls.py` (re-pinned from the new
  code; the commit message cites R3 as the exactness argument).

**Interfaces:** `_h.ai_node_init(obj, ship) -> int`,
`_h.condition_init(obj) -> int`; `native_combat.row_plan(cls, kind)`.

**Tests:** R3 replay (exact rows, `__dict__` keys and types, id sequences);
`tests/unit/test_native_row_cost_census.py` (tracked objects per row, not
higher); a new `tests/unit/test_row_plan.py` (a hidden-field class raises at
every construction; a subclass with an extra plain attribute; a type whose
`__init__` never runs reads defaults).

**Focused runs:** R3 / R1 / R2 replays; `tests/unit/test_ai_node_rows.py`,
`test_ai_node_owned_fields.py`, `test_ai_tree_construction_calls.py`,
`test_native_row_cost_census.py`, `test_builder_ai_activation.py`,
`test_ai_script_prewarm.py`, `test_gc_refreeze_ai_trees.py`,
`test_ai_tree_release_on_replace.py`; the tree guards.

- [ ] Implement → build → focused runs → commit. **If the controller's
  Release census (consent) after A3 still shows the id registries'
  weakrefs, B6 runs; otherwise B6 is dropped and recorded.**

---

## Track B — the AI tree

### Task B1: Activation edges native (M)

**Files:** `native/src/combat/src/ai_walk.cc` (`activation():370`:
`ain_hook` 0 / 1 / 2; a conditions snapshot); `ai_walk.h` (new bridge
calls `condition_activate`, `condition_hook`); `native/src/host/aitree.cc`
(the ops; `activation_hook` only for hook 2); a host binding
`_h.condition_set_active(cond, on)`; `engine/appc/ai.py`
(`TGCondition.SetActive:217` / `SetInactive:221`,
`ConditionScript.SetActive:321` / `SetInactive:330` → forwarders;
`ArtificialIntelligence._on_activated:792` / `ConditionalAI._on_activated:1298`
bodies deleted; `IsActive` a C getter); `engine/appc/c_getters.py`;
`tests/helpers/ai_walk_vectors.py` (remove the two `cond.SetActive` /
`SetInactive` instance wrappers, `:461-463`); the gtest fake bridge.

**Interfaces:** `_h.condition_set_active(cond, on: bool) -> None`; ops
`condition_activate`, `condition_hook`.

**Tests:** gtest `AiWalk` with the fake bridge: hook 0 edge → no op; hook
1 with NONE-flag conditions → no op; CLASS flags → one `condition_hook`
per flagged condition in order; hook 2 → one `activation_hook`. pytest:
`tests/unit/test_ai_activation_lifecycle.py` (the foreign `_Probe` still
called once per transition; ConditionTimer re-arm), new
`tests/unit/test_stage910_edges.py` (`_active` before Activate; a shared
condition gets Activate twice; a condition whose Activate adds a condition
to the node: the loop runs over the old list).

**Focused runs:** the above; R1 (now through its filter) and R2 replays;
`tests/unit/test_condition_activate.py`, `test_ai_scheduler_invariants.py`,
`test_ai_no_python_walker.py`; `ctest -R AiWalk`; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task B2: Focus edges native (M)

**Files:** `ai_walk.cc` (`queue_got_focus:497`, `reconcile_focus:341`,
the root end's flush ~1569, `root_reset` and the rollback's truncate:
core-local vectors); `aitree.cc` (`g_pending:1488` and the
`queue_got_focus` / `flush_got_focus` / `pending_truncate` ops deleted; a
`focus_hook` op; `dispatch_lost_focus_impl:2397` reads the flags; a
host-side vector of kept instance references for flagged entries);
`engine/appc/ai_driver.py:794` (`_dispatch_lost_focus` stays a forwarder).

**Interfaces:** op `focus_hook(node, Got|Lost)`.

**Tests:** gtest: NONE flags → no op; flagged → one each; a rollback
truncates natively; a mid-walk rebind flushes the captured instance.
pytest: `tests/unit/test_ai_driver_focus_handover.py`; R2's focus scenes.

**Focused runs:** the above; R1 / R2 replays; `ctest -R AiWalk`; the tree
guards.

- [ ] Implement → build → focused runs → commit.

### Task B3: The EvalFunc verdict in C (S)

**Files:** `aitree.cc` (`eval_impl`'s miss body ~1381: the verdict in the
row, no `__dict__["_evalfn_memoisable"]`); new `native/src/host/
evalfunc_verdict.{h,cc}` (`aitree_memoisable(fn)`, attribute reads only);
`engine/appc/ai_driver.py:277` (`_memoisable_evalfunc` → forwarder; its
Python body deleted).

**Interfaces:** `_h.aitree_memoisable(fn) -> bool`.

**Tests:** R4 replay (every verdict); `tests/unit/test_conditional_eval_memo.py`;
an `_EvalWrap`-style wrapper gives the same verdict.

**Focused runs:** the above; R1 replay; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task B4: Root `US_DONE` and the tree detach (S-M)

**Files:** `aitree.cc` `root_done:4098` (`ain_done_fired`; "still
installed" from the ship row's `ai_root`; `getattr(ship, "ClearAI")`
kept; `fire_ai_done` by global name); new binding
`_h.aitree_deactivate_tree(root)` (rows, `GetAllAIsInTree` order, E4 then
E3 per node, the root's lists cleared); `engine/appc/ships.py:399`
(`_deactivate_ai_tree` → forwarder).

**Interfaces:** `_h.aitree_deactivate_tree(root) -> None`.

**Tests:** new cases in `tests/unit/test_stage910_edges.py`: the graft
idiom (`ClearAI(0, old)`, re-activation re-fires Activate and GotFocus);
a Warp leaf's LostFocus through `ClearAI` re-enables collisions; a root
`US_DONE` installed / replaced / without `ClearAI`. R2's US_DONE scenes.

**Focused runs:** the above; `tests/unit/test_ai_activation_lifecycle.py`,
`test_ai_tree_release_on_replace.py`, `test_ai_driver_focus_handover.py`;
R1 / R2 replays; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task B5: Mutators as single calls, `_activate_builder` in C (M)

**Files:** new `native/src/host/ai_mutators.{h,cc}`; `engine/appc/ai.py`
(`PriorityListAI.AddAI:915`, `SequenceAI.AddAI:965`, `RandomAI.AddAI`,
`ConditionalAI.AddCondition:1258`'s list write, `SetContainedAI:1101` /
`:1246`, `SetPreprocessingMethod:1107`'s field writes,
`SetScriptModule:853`'s instance write: one call each; every SDK-visible
statement kept Python and in order); `engine/appc/ai_driver.py:487`
(`_activate_builder` → forwarder; body deleted); `aitree.cc`'s
`activate_builder` op calls the C body.

**Interfaces:** `_h.ai_add_child(node, child, priority=None)`,
`_h.ai_set_contained(node, child)`, `_h.ai_add_condition(node, cond)`,
`_h.aitree_activate_builder(ai)`.

**Tests:** R2's builder scenes (diamond, cycle, missing function, None
root); R3 (rows after a build); `tests/unit/test_builder_ai_activation.py`;
`tests/unit/test_ai_tree_construction_calls.py` (re-pinned again: fewer
`combat_set_ids`).

**Focused runs:** the above; R1 replay; `test_ai_script_prewarm.py`; the
tree guards.

- [ ] Implement → build → focused runs → commit.

### Task B6 (conditional): native id registries (M)

Only if A3's census shows the weakrefs (ruling 5). **Files:**
`engine/appc/ai.py` (`_allocate_id:580`, `ArtificialIntelligence_GetAIByID`,
`ConditionScript._registry`, `ConditionScript_GetByID`), `engine/core/ids.py`
(conditions' `register_weak`), `ai_row_init.cc` (the id → handle map,
counters read and advanced with C-API calls). **Tests:** R3's id
sequences; `GetAIByID` / `ConditionScript_GetByID` of a dead object →
None; `tests/unit/test_native_row_cost_census.py` (lower).

- [ ] Implement → build → focused runs → commit (or record "dropped: the
  census showed ..." in B7's commit).

### Task B7: A+B pins (S)

**Files:** `tests/unit/test_stage5a_glue_pin.py` (`PER_SHIP` loses
`_ACTIVATED`, `_COND_ACTIVATED`, `_MEMO`; `ALLOWED` shrinks);
`tests/unit/test_ai_walk_nothing_due_no_python.py` (edge-only walks make
no CPython call); `tests/unit/test_stage4_exit_no_python_ship_pass.py`
(launch-list, edit only: the eight `_EDGE` entries and the two
`_memoisable_evalfunc` entries leave `REMAINING`).

**Focused runs:** the two non-launch files; the tree guards.

- [ ] Implement → focused runs → commit → **Track A+B review.**

### Checkpoint 1 (controller; headless, no Mark)

- [ ] `uv run python tools/golden_ab.py --base 1127a7a2d`: every scene
  identical.
- [ ] R1 (non-launch cases), R2, R3, R4 replay; the A/B focused set green.
- [ ] Red → stop; diagnose (gen-2 GC timing first for a golden move);
  report to Mark.

---

## Track D (first part) — P and the VFX tables

### Task D1: Native P, re-sequenced (S)

**Files:** new `native/src/host/presentation_rng.{h,cc}` (xoshiro256**,
splitmix64 seeding; `rand`, `random`, `uniform`, `gauss` with its cache,
`randrange` with Python's argument rules, `reset`, `state`, test-only
`script`); `engine/appc/presentation_rng.py` (the functions forward;
`_rng` deleted; `scope()` / `in_scope()` / `check_gameplay` unchanged);
the tests that read `prng._rng.getstate()` move to `state()`.
**The one P re-recording (decision 3):** `tests/unit/test_presentation_rng.py`
pins, and every test pinning a P-drawn value (grep `presentation_rng` in
`tests/`: `test_death_cascade.py`, `test_hull_hit_smoke.py`,
`test_bridge_idle_gestures.py`, `test_rock_death.py`, `test_fx_api_*`,
`test_damage_preview_impulse_steps.py`, ...), and the render goldens whose
frames hold P-sized items (recorded by the controller with
`UPDATE_RENDER_GOLDEN=native RENDER_GOLDEN_RULING="decision 3, 2026-11-18"`:
a launch, consent) — each commit names the ruling.

**Interfaces:** `_h.presrng_{reset,rand,random,uniform,gauss,randrange,state,script}`.

**Tests:** gtest `PresentationRng` (range, bias bound, `randrange` errors,
reset reproducibility, script mapping); pytest: the re-recorded P tests;
R6 / R9 / R10 replays unchanged (P-masked); `tests/unit/test_presentation_source_guard.py`.

**Focused runs:** the above; the tree guards.

- [ ] Implement → build → focused runs → commit (ruling named).

### Task D2: VFX tables, feeds, readbacks (M)

**Files:** new `native/src/host/vfx_tables.{h,cc}` (+ exact-FP list);
`engine/appc/{hit_vfx,shockwaves,warp_in_flash,explosion_lights,camera_shake}.py`
→ thin bindings (names kept: `spawn`, `register`, `register_at`,
`advance`, `update_ages`, `update`, `apply_kick`, `perturb`, `snapshot`,
`render_data`, `active`, `spawned_count`, `reset`, `WarpFlash_Create*`);
`engine/host_loop.py` (`_build_shockwave_render_data:1816`,
`_build_warp_in_flash_render_data:1835`, `_warp_in_flash_params:1862`,
`_build_hit_vfx_render_data:1877`, `_build_explosion_light_render_data:1574`
deleted; `_push_combat_render_data:1349` calls the native feeds);
`native_combat.torpedo_feed` (`:10652`: explosion lights from the table);
`reset_mission_state` hooks; new readbacks `hit_vfx_debug`,
`shockwaves_debug`, `warp_in_flashes_debug`; the dials push on change.

**Tests:** gtest `VfxTables` (ageing / pruning boundaries, the 1e-9
slack, birth catch-up); R10 replay (tables and feeds); migrate the ~22
tests reading `_active` / `_sequences` / `snapshot` to readbacks
(`test_hit_vfx_lifecycle.py`, `test_hit_vfx_flash_anchor.py`,
`test_shockwaves.py`, `test_explosion_lights.py`, `test_warp_in_flash.py`,
`test_warp_in_flash_feed.py`, `test_camera_shake_decay.py`,
`test_set_hit_vfx_instance_id.py`, ...). New
`tests/unit/test_native_vfx_quiet.py`.

**Focused runs:** the above; the tree guards.

- [ ] Implement → build → focused runs → commit.

---

## Track C — death and lifetime, in place

### Task C1: The ship death walk, `_mark_dead`, the AI teardown, the lock scan (L)

**Files:** new `native/src/host/death_walk.{h,cc}` (+ exact-FP list);
`engine/appc/ship_death.py` (`_active:55`, `advance:153`,
`_evict_excess_hulks:189`, `forget:276` → the table;
`_mark_dead:203` → the native sequence; `_clear_target_locks:131` → the
native scan; `begin:74` keeps its draws, death script, exploding
broadcast and SPLASH, then `_h.death_begin`); `engine/appc/death_cascade.py`
(`advance:215`, `_sound_due:235` → C; `_fire:245` becomes
`_fire_blast(ship, sound_ok, rand)`, same body; `begin:199` returns the
plan for `_h.death_begin`); `engine/host_loop.py` (`cb.death`'s
`death.ship` line unchanged in position); the callout installer.

**Interfaces:** `_h.death_begin(ship, duration, blasts, rand)`,
`_h.death_advance(dt)`, `_h.death_forget(ship)`,
`_h.death_entries()` (readback), `_h.death_mark_dead(ship)` (used by
`retire`), `_h.death_install(fire_blast, fire_final, release_tree,
broadcast_destroyed, remove, log_swallowed)`.

**Tests:** R6 replay (every handler-mutation case, the AI teardown trace,
the lock-scan order); gtest `DeathWalk` (the live-list walk with an
append and an in-place compaction mid-walk); new
`tests/unit/test_native_death_walk_quiet.py`; migrate
`tests/unit/test_ship_death.py`, `test_death_cascade.py` (their `_active`
reads → readback).

**Focused runs:** the above; R1 / R2 replays (the teardown's LostFocus);
`tests/unit/test_ai_tree_release_on_replace.py`; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task C2: Lifetime, subsystem cascade, rock death (M)

**Files:** `death_walk.cc` (three more tables); `engine/appc/object_lifetime.py`
(`register:25`, `advance:35` → C; `_expire:54` the callout);
`engine/appc/subsystem_cascade.py` (`schedule:36`, `advance:48` → C;
`_fire:62` the callout); `engine/rocks/death.py` (`_dying`, `advance:351`'s
countdown → C with snapshot + identity removal; `_advance_ghosts:322`
stays Python).

**Interfaces:** `_h.lifetime_register/advance/reset`,
`_h.subsys_cascade_schedule/advance/reset`, `_h.rock_death_begin/advance/reset`.

**Tests:** R6 replay; `tests/unit/test_object_lifetime.py`,
`test_subsystem_cascade.py`, `test_rock_death.py` migrated to readbacks.

**Focused runs:** the above; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task C3: Damage-system queues (M) — the cut line

**Files:** new `native/src/host/damage_queues.{h,cc}`;
`engine/appc/warp_core_breach.py` (`arm:51`, `advance:61`, `_grow:110`,
`_emit_due:128`, `detonate:77`'s shockwave into D2's table),
`engine/appc/visible_damage.py` (`queue_*`, `clear_for`, `advance:170`,
`_advance_one:199`, `_resolve:282`, `_mesh_probe:311`),
`engine/appc/internal_blast.py` (`queue:61`, `advance:81`, `_blast:151`,
`find_exits:123`); plating dials pushed on change; the budget per spec §14
Q1; callout `hull_breakup.after_wear`.

**Tests:** R7 replay; `tests/unit/test_warp_core_breach.py`,
`test_warp_core_breach_visual.py`, `test_visible_damage.py`,
`test_visible_damage_budget.py`, `test_internal_blast.py` migrated.

**Focused runs:** the above; the tree guards. Commit, then **Track C
review**.

- [ ] Implement → build → focused runs → commit. (If cut: record the
  move to Stage 12 in the commit and in the spec's Outcome.)

### Checkpoint 2 (controller; headless, no Mark)

- [ ] Golden A/B against `1127a7a2d`: identical.
- [ ] R1-R4, R6, R7, R10 replay; the A/B/C focused sets green.
- [ ] Red → stop, diagnose, report.

---

## Track D (second part) and Track E

### Task D3: Particle records and feed (M)

**Files:** new `native/src/host/particle_records.{h,cc}`;
`engine/appc/particles.py` (`AnimTSParticleController:22` setters → C fixed
methods through `method_getters.cc` `kFixed` and `c_getters`; key lists in
the record; `_seed:66` a C P draw; `register` / `deregister` / `advance:233`
/ `_descriptor_for:260` / `snapshot_descriptors` → C; `active:207` a
readback of the objects; `_tickables:194` / `register_tickable:215`
deleted); `engine/host_loop.py` (`_build_particle_render_data:1920`
deleted).

**Interfaces:** `ParticleRecord`; `_h.particles_advance(dt)`,
`_h.particles_feed(frames)`, `_h.particles_active()`, `particle_emitters_debug`.

**Tests:** `tests/unit/test_stock_particle_output_unchanged.py` (unchanged
golden); R10 replay; `test_particles_registry.py`, `test_particles_controller.py`,
`test_particles_spark.py`, `test_particles_sequence.py`,
`test_particles_explosion_fields.py`, `test_particles_sdk_unmodified.py`,
`test_particle_playback_descriptors.py`, `test_fx_api_controller.py`
migrated.

**Focused runs:** the above; `test_c_getters.py`; the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task E1: K2 resting contacts native (M)

**Files:** `native/src/host/host_bindings.cc` `k2_present_rest:4461` →
moved to a new `native/src/host/k2_present.{h,cc}` presenting unshielded
rests (damage-for-tick × scale, spark params, rock flag, `world_to_body`,
D2's hit-VFX append); `engine/appc/native_combat.py`
(`_k2_present_batch:10206`, `_k2_present_rest:10236`, `_k2_points`
deleted; `_k2_send_present_constants` gains the spark thresholds and the
intensity scale); `engine/host_loop.py` (`_phaser_contact:1178` deleted;
`k2_snapshot_stock` no longer snapshots it); `hit_feedback.beam_contact:611`
deleted; `tests/helpers/oracle_k2.py` (its rest presentation cut);
**`tests/helpers/k3_fight.py` `spy_presentation:371`** reads the test-only
observer `_h.presentation_set_observer` for VFX appends, shield hits and
K2 rests, producing the SAME rows (`("vfx", ...)`, `("beam_contact", ...)`
with `sorted(kw)` keys as constants per row kind).

**Interfaces:** `_h.presentation_set_observer(fn | None)` (test-only);
`k2_present_python` stays as a counter pinned at 0.

**Tests:** R11 replay; `tests/unit/test_native_present_queue.py`,
`test_native_k2_refusals.py`, `test_phaser_impact_at_beam_on.py`,
`test_beam_feed_blocker.py`, `test_rock_shield_collision.py` migrated; a new
`tests/unit/test_presentation_observer_rows.py` (the observer's rows equal
the base helpers' shapes on a scripted contact).

**Focused runs:** the above (not `test_native_k2_dispatch.py`: launch);
the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task D4: The native effect drain (M)

**Files:** new `native/src/host/effect_drain.{h,cc}`;
`engine/appc/effect_queue.py` (`_PyQueue:267` deleted; state `:417-424`,
`deferring:427`, `flush:650`, `_drain:690`, `_resolve:735`,
`_subject_gone:762`, `boundary:532`, `session_ended:523`, `reset:626`,
`counts:619` → C; `scope:435` / `session:482` thin context managers over
C enter / exit; `_DELIVER:994` kept for the Python kinds);
`tests/unit/test_stage4_exit_no_python_ship_pass.py` (launch-list, edit
only: `effect_queue._drain` leaves `DRIVERS`, the drain's deliveries run
under `"delivery"`, `effect_queue.flush` leaves `REMAINING`).

**Interfaces:** `_h.effect_drain(boundary)`, `_h.effect_deferring()`,
`_h.effect_scope_enter() -> epoch`, `_h.effect_scope_exit(epoch) -> bool`,
`_h.effect_session_enter/exit`, `_h.effect_reset()`, `_h.effect_counts()`.

**Tests:** R8 replay (every nesting / hold / epoch / error case); gtest
`EffectDrain` over a fake delivery table; `tests/unit/test_effect_queue.py`
migrated; new `tests/unit/test_native_effect_drain_quiet.py`.

**Focused runs:** the above (`test_damage_effect_queue.py` only if its
grep shows no scene run); the tree guards.

- [ ] Implement → build → focused runs → commit.

### Task D5: HIT_PRESENT native (L)

**Files:** new `native/src/host/hit_present.{h,cc}` (the body, spec §7.2
D5 steps 1-7) and `hull_wear_table` (pending per ship row, the per-frame
drain); `engine/appc/hit_feedback.py` (`dispatch:258`, `present:248`,
`_hull_impact_visual:549`, `_audio_should_play:192`, `use_instances` /
`delivery_instances` deleted; `classify` / `spark_params` /
`shield_impact_intensity` kept only if a Python caller remains, else their
constants are pushed; `_play_audio:487` kept as a callout);
`engine/appc/hull_hit_smoke.py` (`maybe_emit`'s gates → C; `_emit_smoke`
the callout); `engine/appc/hull_wear.py` (`_pending`, `accumulate_phaser`,
`flush`, `send`, `drain` → C; `_after_wear` → the callout);
`engine/appc/effect_queue.py` (`_hit_present:952` deleted: the drain calls
the native body); `engine/appc/combat.py:922` unchanged (the emit);
`engine/host_loop.py:11557` (`hull_wear.drain` → the native drain);
**`tests/helpers/k3_fight.py` `spy_hits:282`** reads the observer's
HIT_PRESENT rows (same tuple, same `sorted(kw)` key list);
`tests/unit/test_presentation_source_guard.py` → the native check.

**Interfaces:** `_h.hit_present_install(play_audio, emit_smoke,
after_wear, record_hit, log_swallowed)`; `_h.hull_wear_drain(now)`.

**Tests:** R9 replay (P scripted through `_h.presrng_script`); R11 / R8 /
R10 replays; `tests/unit/test_hit_feedback_dispatch.py`,
`test_hit_feedback_classify.py`, `test_hit_feedback_hull_smoke.py`,
`test_hull_hit_smoke.py`, `test_collision_scuff.py` migrated; the quiet
drain pin extended (a HIT_PRESENT with no callout gate open enters no
Python).

**Focused runs:** the above; `test_presentation_observer_rows.py`; the tree
guards.

- [ ] Implement → build → focused runs → commit.

### Task D6: D+E pins and guards (S)

**Files:** `tests/unit/test_presentation_source_guard.py` (final module
list); `tests/unit/test_stage4_exit_no_python_ship_pass.py` (launch-list,
edit only: a death window added to the scene, spec §11);
`tests/gate_tiers/` untouched (generated). Drift tests of recorders whose
Python source is now deleted are removed (as 8.end did).

**Focused runs:** the guard; the tree guards. Commit, then **Track D+E
review**.

- [ ] Implement → focused runs → commit.

---

## END (controller; Mark)

- [ ] Docs: the spec's Outcome; programme spec items 5 / 6 (+ the Stage
  9+10 status line); CLAUDE.md "Native AI tree engine" row (edges and
  construction native; contract = vectors incl. R2-R4) and a new "Stage
  9+10" row (death walk in place, effect drain native, P native and
  re-sequenced, presentation observer, cut items); `perf-register.md` new
  SIG once captured.
- [ ] Golden A/B against `1127a7a2d`: identical.
- [ ] Every vector replays (R1-R4, R6-R11, the 7c launch digests).
- [ ] The launch tier (the controller's list; spec §11 suggestion), with
  Mark's consent.
- [ ] Release captures (consent): construction census and the 128-ship
  dip vs R5 / SIG-243/248; B2d vs R12; `combat_stress` 128 vs SIG-248.
- [ ] Mark's live check (spec §11 list).
- [ ] The merge gate when Mark says merge (`scripts/gate_merge.sh`, once).
