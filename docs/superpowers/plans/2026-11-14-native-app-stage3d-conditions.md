# Stage 3d: Subsystem Conditions Owned by C++ — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** C++ owns the subsystem condition family, so the damage chain copies nothing back into Python and the subsystem stage runs without the GIL.

**Architecture:** The condition fields become 3c's validating `OwnedScalar` descriptors (row-owned, getters forward, a bad write raises `TypeError`). The condition watchers' `_value` is adopted by the subsystem's row like 3a's shield and power watchers. With nothing left to log, the write half of `combat_write_apply` goes (its handle→object resolver stays), the instance-patch gate goes, refused non-kernel calls are counted by reason, and `combat_subsys_run` runs its walk in `released_compute`.

**Tech Stack:** Python 3.11 (`engine/appc/`), C++20 (`native/src/combat/`, `native/src/host/host_bindings.cc`, pybind11), pytest, gtest/ctest.

**Spec:** `docs/superpowers/specs/2026-11-14-native-app-stage3d-conditions-design.md`

## Global Constraints

- Worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage3d-state`. Never commit to main.
- Build: `cmake --build build -j 6` (never bare `-j`, never reconfigure cmake, never `cmake` from `native/`).
- ⛔ Never launch the game, headless included: no `tests/host/*`, no `./build/dauntless`, no `tools/golden_ab.py`, no headless missions. Those are Task 7 (Mark).
- Run only focused test files plus the tree guards: `uv run pytest tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`. Never a whole suite, never either gate, never pytest with an empty file list, never `uv run --active`. C++: `ctest --test-dir build -R combat_`.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths; commit with `git commit -F <file>`; every message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- To prove a test catches a bug: back up with `cp`, mutate, watch it fail, restore with `cp`, `diff` to prove byte-identical.
- Like for like (spec §1): no golden or A/B expectation may move. If one does: STOP, BLOCKED, with the diff.
- Appc contract (spec §1): never add a gate that honours a Python override or patch of an engine method.
- Labels in comments and docstrings: **SDK-forced**, **our design**, **platform**.
- Never write `_condition`, `_threshold_state` or a watcher `_value` into a `__dict__` from C++ again (spec §8).

## Review Focus

1. A condition written before the mirror is configured (the first mission load, spec §4.4) must reach the row when the subsystem registers, and read back the same after. → Task 1 and Task 2 tests `test_preconfigure_value_moves_into_row`.
2. A subsystem whose row was dropped mid-fight still takes `SetCondition` / `DamageSystem` through the Python body, with the value kept (hand-back), counted `no_row`. → Task 4 test `test_row_less_subsystem_condition_write_runs_python_and_counts`.
3. An SDK `ConditionSystemBelow` watcher reads the value native damage committed (`GetWatchedVariable` after a K2-style native hit). → Task 3 test `test_condition_watcher_reads_row_after_native_damage`.
4. Repair across a threshold back to operational still posts `ET_SUBSYSTEM_OPERATIONAL` in the same order. → Task 2 and Task 5 run `tests/integration/test_repair_oracle_galaxy.py`.
5. `_threshold_state` written as a bool or an integral float by a Python body. → Task 1 test `test_owned_int_accepts_bool_and_integral_float`.

---

### Task 1: `OwnedScalar(int)` and the condition scalars that are never written back

**Files:**
- Modify: `engine/appc/native_combat.py` (`OwnedScalar`, ~1119-1150)
- Modify: `engine/appc/subsystems.py:365-370, 421-427`; `engine/appc/ships.py:95, 100`
- Test: `tests/unit/test_stage3d_owned_conditions.py` (create)
- Rewrite as needed: any test reading these names from `__dict__` (grep `__dict__\[["']_(max_condition|disabled_percentage|repair_complexity|destroyed|invincible|critical|in_repair_queue|radiation_out|hurtable)` in `tests/`).

**Interfaces:**
- Produces: `OwnedScalar(int)` (accepts `int`, `bool` as its int value, an integral `float`; raises `TypeError` otherwise, the message naming the field).
- Produces: owned `ShipSubsystem._max_condition`, `_disabled_percentage`, `_repair_complexity` (`OwnedScalar(float)`), `_destroyed`, `_invincible`, `_critical`, `_in_repair_queue`, `_radiation_out` (`OwnedScalar(bool)`); `ShipClass._hurtable`, `_invincible` (`OwnedScalar(bool, key="Object._invincible")`). Same row field ids as today's `NativeField`s.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_stage3d_owned_conditions.py`, using the fixtures `tests/unit/test_native_owned_fields.py` uses for a registered ship and subsystem:
  - `test_owned_int_accepts_bool_and_integral_float`: on a class with `x = OwnedScalar(int)`, `obj.x = True` reads `1`; `obj.x = 2.0` reads `2`; `obj.x = 2.5`, `"1"`, `None` each raise `TypeError` and leave the old value.
  - `test_condition_scalars_are_owned` (parametrised over the ten fields): the class attribute is an `OwnedScalar`; after a write on a registered object the name is not in `obj.__dict__` and the getter returns the row's value (`combat_get_*` with the field id).
  - `test_bad_write_raises_and_keeps_row` (parametrised): writing `"x"` raises `TypeError`, the object keeps its `_nslot`, the old value reads back.
  - `test_preconfigure_value_moves_into_row`: with the mirror unconfigured, write `_max_condition = 750.0`; configure and register; `__dict__` no longer holds it and the getter reads `750.0`.
  - `test_hand_back_at_drop`: `native_combat._drop(sub)` puts each field's value back in `__dict__`.
- [ ] **Step 2:** `uv run pytest tests/unit/test_stage3d_owned_conditions.py -q` → FAIL (not owned).
- [ ] **Step 3:** Extend `OwnedScalar.__init__` to allow `int` and `_validate` to accept an int as above; store the int value (`int(value)`). Swap the ten declarations. Keep the `IS_TRUE` semantics of `_radiation_out` (a truthy value reads as stored today: check what `IS_TRUE` encodes and keep reads identical).
- [ ] **Step 4:** Run the new file, `tests/unit/test_native_owned_fields.py`, `tests/unit/test_owned_field_guard.py`, `tests/unit/test_native_damage_mirror.py`, `tests/unit/test_native_damage_fast_path.py`, `tests/integration/test_native_damage_differential.py`, `tests/integration/test_repair_oracle_galaxy.py`, every test file the grep above found, and the tree guards → PASS.
- [ ] **Step 5:** Commit `feat(stage3d): C++ owns the condition scalars Python alone writes`.

### Task 2: own `_condition` and `_threshold_state`; stop logging them

**Files:**
- Modify: `engine/appc/subsystems.py:365, 422`
- Modify: `native/src/combat/src/damage.cc` (`Session::put_f` / `put_i`, `kCondition`, `kThreshold`, call sites ~231, ~254): keep the mirror write and the undo record; stop pushing to `out_.writes` for these two fields.
- Modify: `native/src/combat/tests/` damage tests that assert on `out.writes` for these fields.
- Test: extend `tests/unit/test_stage3d_owned_conditions.py`
- Rewrite: `tests/helpers/golden_fight.py:234`, `tests/unit/test_native_combat_mirror.py:381,394`, `tests/unit/test_native_write_apply.py` cases on `_condition` / `_threshold_state`, `tests/integration/test_native_damage_differential.py` reads of these names via `__dict__` (read through the getter instead).

**Interfaces:**
- Consumes: `OwnedScalar(int)` (Task 1).
- Produces: `_condition = OwnedScalar(float)`, `_threshold_state = OwnedScalar(int)`; damage `out.writes` carries watcher writes only (Task 3 removes those).

- [ ] **Step 1: Failing tests:** `test_condition_and_threshold_are_owned` (as Task 1's parametrised test, both fields); `test_native_damage_writes_no_condition_into_dict`: after `native_combat.set_condition(sub, 10.0)` on a registered subsystem, `"_condition" not in sub.__dict__`, `"_threshold_state" not in sub.__dict__`, `sub.GetCondition() == 10.0`, and a crossing to disabled still posts the SUBSYS_EVENT entry; `test_preconfigure_value_moves_into_row` extended to `_condition`. gtest in the damage test file: a condition write leaves `out.writes` empty and `out.undo` holding the old value.
- [ ] **Step 2:** Run them → FAIL.
- [ ] **Step 3:** Swap the declarations; drop the two `writes` pushes in `damage.cc` (a FALLBACK still restores from `undo`). Rebuild (`cmake --build build -j 6`).
- [ ] **Step 4:** Run: the Task 1 list, `tests/unit/test_native_write_apply.py`, `tests/unit/test_native_combat_mirror.py`, `tests/integration/test_golden_fights.py`, `tests/integration/test_native_damage_kernel_guard.py`, `tests/integration/test_native_damage_missions.py`, `tests/integration/test_damage_queue_order.py`, `tests/unit/test_damage_entry_contract.py`, `tests/unit/test_damage_effect_queue.py`, the K2/K3 differentials (grep `tests/` for `oracle_k2` / `oracle_k3`), `ctest --test-dir build -R combat_`, tree guards → PASS, goldens unchanged.
- [ ] **Step 5:** Commit `feat(stage3d): C++ owns _condition and _threshold_state; no copy-back`.

### Task 3: condition watcher values owned; the write half of `combat_write_apply` deleted

**Files:**
- Modify: `engine/appc/float_range_watcher.py:82-114` (`_WatchedValue`: third branch)
- Modify: `engine/appc/native_combat.py` (`CondWatcherField` ~2494, `push_cond_watch_value`, `_hand_back_watchers` ~3203; add `cond_watch_row_value(w) -> float` and `set_cond_watch_row_value(w, value: float) -> bool`, modelled on `watcher_row_value` / `set_watcher_row_value` ~3144-3200)
- Modify: `native/src/combat/src/damage.cc` (`WatcherWrite` logging, `kCombinedWatcher` / `kConditionWatcher`), `native/src/combat/include/...` (`DamageOut::writes` and its write type), `native/src/host/combat_write_apply.cc` (delete `store`, `watcher_store`, the `APPLY_PYTHON` kind, the apply loop), `native/src/host/host_bindings.cc` (the post-walk apply calls at ~21080-21088, ~21733-21744, ~19676-19696, ~4963-4965; the counters `k2_damage_batches`/`k2_damage_batch_writes`/`k3_damage_batch_writes`/`c_applied_writes`; their Python readers)
- Delete: `tests/helpers/apply_hook.py` and its users' write-apply cases
- Rewrite: `tests/unit/test_native_write_apply.py` → resolver tests only (`WriteApplier::live`, pins, registry)
- Test: extend `tests/unit/test_stage3d_owned_conditions.py`

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: an adopted condition watcher (`_cond_owner` set) reads and writes its `_value` through the subsystem's row (`cond_watch_value` / `comb_watch_value` by `_cond_which`); `DamageOut` has no `writes`; `WriteApplier` keeps `live(h)` and its context only.

- [ ] **Step 1: Failing tests:** `test_adopted_condition_watcher_value_is_row_owned`: assign a plain `FloatRangeWatcher` as `sub._condition_watcher` on a registered subsystem; `"_value" not in w.__dict__`; `w._value` equals the row's `cond_watch_value`; a write to `w._value` lands in the row. `test_condition_watcher_reads_row_after_native_damage`: `native_combat.set_condition(sub, 5.0)` then `w._value == 5.0 / max` as the watcher defines it today (read the expected from the Python body on a twin, as `test_native_damage_differential.py` does) with nothing in `w.__dict__`. `test_foreign_watcher_still_refused`: a non-`FloatRangeWatcher` watcher keeps `COND_WATCH_FOREIGN` and the write takes the Python body. `test_hand_back_restores_watcher_value` at `_drop`. A source guard: `combat_write_apply.cc` contains no `PyObject_SetAttr`, `PyDict_SetItem` or `__dict__`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement the branch (read: `_native().cond_watch_row_value(obj)`; write: `set_cond_watch_row_value` then pop the dict copy, as the existing branches do); adopt at `CondWatcherField.__set__` and at `register` (pop the dict copy once the row holds it). Delete the C++ write logging and the write half of the applier; keep `live()` and the context install `_dmg_call` / `dmg_fast_run` use. Rebuild.
- [ ] **Step 4:** Run: the Task 2 list, `tests/unit/test_native_damage_dispatch.py`, every file that imported `apply_hook` (rewritten), the float_range_watcher tests (grep `tests/` for `FloatRangeWatcher`), `ctest --test-dir build -R combat_`, tree guards → PASS.
- [ ] **Step 5:** Commit (two commits: `feat(stage3d): condition watcher values owned by the subsystem row`, `refactor(stage3d): delete combat_write_apply's write half`).

### Task 4: instance-patch gate deleted; native `SetMaxCondition`; refused calls counted

**Files:**
- Modify: `engine/appc/native_combat.py` (`_DMG_SUB_PATCHES` ~8538-8543/8779, `_dmg_patched` ~8645-8649 and uses ~8800, ~8841; `_dmg_counts` ~8610; `apply_hit` ~8700, `set_condition` ~8783, `damage_system` ~8819; add `set_max_condition(sub, value: float) -> bool` and `damage_python_calls() -> dict`)
- Modify: `native/src/host/host_bindings.cc` (`dmg_fast_patched` ~5514-5526 and its calls ~5615, ~5670; add `combat_dmg_set_max_condition`, beside `combat_dmg_set_condition` ~5598), `native/src/combat/src/damage.cc` (a `set_max_condition_in` writing both values then running `condition_changed`, as `SetMaxCondition` does at `subsystems.py:887-894`)
- Modify: `engine/appc/subsystems.py:887-894` (`SetMaxCondition` tries `native_combat.set_max_condition` first; body kept as fallback)
- Flip: `tests/unit/test_native_damage_patches_not_honoured.py`, `tests/unit/test_native_damage_dispatch.py` (patch "honoured" → "not honoured")
- Test: `tests/unit/test_stage3d_damage_fallbacks.py` (create)

**Interfaces:**
- Produces: `native_combat.damage_python_calls() -> dict[str, int]` with exactly the keys `no_row`, `class`, `unrepresentable`, `reentrant` (spec §4.4), reset with the other mission-scoped counts; a call while the mirror is not configured (`not _enabled`, the first mission load) still runs the Python body and is NOT counted. `native_combat.set_max_condition(sub, value) -> bool` (True = done natively).

- [ ] **Step 1: Failing tests:** `test_instance_patch_not_honoured`: an instance-level `sub._set_condition = spy` / `sub.DamageSystem = spy` is not called by `native_combat.set_condition` / `damage_system`; the row changes. `test_set_max_condition_native`: on a registered subsystem `SetMaxCondition(500.0)` sets both values in the row, emits what the Python body emits (compare to a twin with the native entry stubbed `False`, as `test_native_damage_differential.py` does), and the Python body did not run. `test_row_less_subsystem_condition_write_runs_python_and_counts`: after `_drop(sub)`, `SetCondition(3.0)` reads back 3.0 and `damage_python_calls()["no_row"] == 1`. One test per remaining reason (`class`: a hit on a non-ship Object; `unrepresentable`: `hit_point=None`; `reentrant`: a call while the context is in use) asserting exactly that key moved; `test_unconfigured_call_runs_python_uncounted`: with the mirror unconfigured, `SetCondition(3.0)` reads back 3.0 and every key stays 0.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Delete the gate on both sides; add the counter at each fallback site (one key per site, as the spec's table maps them); add the native `SetMaxCondition` path. Rebuild.
- [ ] **Step 4:** Run: the new file, the flipped files, the Task 2 list, `ctest --test-dir build -R combat_`, tree guards → PASS.
- [ ] **Step 5:** Commit `feat(stage3d): no instance-patch gate on damage; native SetMaxCondition; refused calls counted`.

### Task 5: the subsystem stage walk releases the GIL

**Files:**
- Modify: `native/src/host/host_bindings.cc` (`ComputeSite` ~4494: add `Subsystems`; `compute_kernel`; the timer index list; `combat_subsys_run` ~19663: wrap `cb::subsystems::run` alone in `released_compute(ComputeSite::Subsystems, ...)`, everything after it keeps the GIL)
- Modify: the Python reader of compute timers / probe counters, if it enumerates sites (`native_combat._compute_record` ~6566; grep `ComputeSite` / site names in `engine/` and `tests/`)
- Test: `tests/unit/test_native_gil_release.py` (extend), `tests/unit/test_native_k1_holds_gil.py`'s source guard if it lists sites

**Interfaces:**
- Consumes: Tasks 2-3 (the walk logs no Python writes).
- Produces: `ComputeSite::Subsystems`, reported by the GIL probe like the K sites.

- [ ] **Step 1: Failing test** `test_subsystem_walk_runs_without_gil` in `tests/unit/test_native_gil_release.py`, in that file's style: arm the probe, run one subsystem stage on a scene with a repairing subsystem, assert the `Subsystems` site's `calls >= 1` and `released == calls`.
- [ ] **Step 2:** Run → FAIL (no such site).
- [ ] **Step 3:** Before wrapping, read `cb::subsystems::run` and everything it calls; confirm it touches no `PyObject` and no Python API (it must not: 3a and Tasks 2-3). If it does, STOP: BLOCKED, naming the call. Then add the site and wrap. Rebuild.
- [ ] **Step 4:** Run: the test file, `tests/integration/test_native_subsystems_scene.py`, `tests/integration/test_repair_oracle_galaxy.py`, `tests/integration/test_native_off_lock_stress.py` (if it does not launch the game: it must not touch `tests/host`), `tests/integration/test_golden_fights.py`, `ctest --test-dir build -R combat_`, tree guards → PASS.
- [ ] **Step 5:** Commit `perf(stage3d): the subsystem stage walk runs without the GIL`.

### Task 6: stock counters, docs

**Files:**
- Create: `tests/integration/test_stage3d_stock_counters.py` (modelled on `tests/integration/test_stage3c_stock_counters.py`: same stock scenes)
- Modify: `CLAUDE.md` (the **Native combat mirror + kernels K0-K4** row: one clause that conditions are C++-owned and nothing is copied back; keep the row's length), `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §4 item 3 (3d status sentence; the 3e list gains the roster handle-at-add item and the `damage_python_calls` `no_row` path), spec status line ("built (Tasks 1-6), live check owed")
- Modify: `docs/reference/engine/perf-cadences-and-latency.md` only if a cadence statement there names the condition write-back (grep first; else no change)

- [ ] **Step 1: Failing test** `test_stock_scenes_take_no_python_damage_path`: in each scene, every `damage_python_calls()` key is 0, and every 3b/3c refusal counter the 3c test reads stays 0.
- [ ] **Step 2:** Run → FAIL only if a reason fires in stock (then that is a bug to fix in this task, not to baseline); otherwise PASS on first run is acceptable since Tasks 1-5 built the counters — say so in the report.
- [ ] **Step 3:** Docs edits.
- [ ] **Step 4:** Run the new file, `tests/docs`, tree guards → PASS.
- [ ] **Step 5:** Commit `test(stage3d): stock scenes take no Python damage path; docs`.

### Task 7: Mark's checks (launches — ask first)

Not dispatched. Owed to Mark, with his go-ahead (spec §8): the `tests/host` files touched (`git diff --stat <base>..HEAD -- tests/host`), a headless stock fight printing `damage_python_calls()` and the refusal counters, `tools/golden_ab.py` base `9539829ea` vs HEAD, one Release measurement at 128 ships pricing the owned getter reads (spec §6), and his live check (spec §8 list).
