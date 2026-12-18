# Native App layer Stage 3a: power and shields owned by C++ — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The subsystem stage's walk runs start to finish with no Python call and no `__dict__` write: its events are queued and delivered after the walk, and the power, shield, cloak and repair fields it writes are owned by C++.

**Architecture:** A new `OwnedField` descriptor family in `engine/appc/native_combat.py` reads values back from the C++ mirror row through new raw fast-call bindings, so the write log and its applier (`native/src/host/subsystem_write_apply.{h,cc}`) are deleted. The stage's ten mid-walk EVENT records become seven new combat effect-queue kinds, delivered by one non-boundary flush at the end of `native_subsystems.step_all`; one native call per ship set runs the whole walk.

**Tech Stack:** C++17 combat lib (`native/src/combat/`), pybind11 + raw METH_FASTCALL bindings (`native/src/host/host_bindings.cc`), Python 3.11, pytest, gtest (`ctest -R combat_`).

**Spec:** `docs/superpowers/specs/2026-11-13-native-app-stage3a-power-shields-design.md` (approved by Mark 2026-11-13). Programme: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §4 item 3.

## Global Constraints

- Work in worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage3a-power`. Never touch the main checkout; never commit to main.
- ⛔ Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths. Commit with `git commit -F <file>`, message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- To mutate a file temporarily (proving a test fails), back up with `cp`, restore with `cp`, then `diff` to prove it byte-identical.
- Build: `cmake --build build -j 6 --target dauntless _dauntless_host` (plus the combat gtest target when C++ tests change). **Never a bare `-j`. Never reconfigure cmake or change BUILD_TYPE.**
- Tests: only the focused files a task names, plus the tree guards: `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`. **No whole suites (`tests`, `tests/unit`, ...), no gate scripts.** Never run pytest with an empty file list.
- **Never launch the game, headless included.** Live checks and measurements are Mark's, after asking.
- **Ask Mark before re-recording any golden or A/B expectation.** If a test's recorded expectation changes because of the event timing change (spec §2.3), stop and report BLOCKED with the diff.
- The Appc contract (Mark, 2026-11-13): the original Appc is what we abide by. A Python override or patch of an engine method was never seen by BC's engine; do not add gates or fallbacks to honour one.
- Label every constraint you write into code comments or docs as **SDK-forced**, **our design**, or **platform**.
- The owned fields (spec §3.1), exactly: PoweredSubsystem `_power_wanted`, `_power_received`, `_efficiency`, `_power_factor`; ShieldSubsystem `_current_shields`, `_ramp_fraction`, `_charge_accum`, the seven shield watchers' values; PowerSubsystem `_available_power`, `_main_battery_power`, `_backup_battery_power`, `_main_conduit_current`, `_backup_conduit_current`, `_interval_elapsed`, `_power_dispensed`, `_power_wanted_total`, `_breach_fired`, the two battery watchers' values; CloakingSubsystem `_cloak_state`, `_transition_elapsed`, `_backup_reserve`; RepairSubsystem `_cannot_complete_notified`.
- The new queue kinds, in this order, placed after `TRACTOR_STOPPED` and before `COND_WATCH` in both `EffectKind` (`native/src/host/combat_effect_queue.h`) and `KIND_NAMES` (`engine/appc/effect_queue.py`): `SHIELD_CROSS` (RIDD: generator, index 0-6, old, new), `BATTERY_CROSS` (RIDD: plant, 0 main / 1 backup, old, new), `BREACH` (R: plant), `DECLOAK` (RB: cloak, was cloaked), `CLOAK_DONE` (RB: cloak, 1 cloaked / 0 decloaked), `REPAIR_CANNOT` (RR: bay, member), `REPAIR_DONE` (RR: bay, item).

## Review Focus

1. **Test isolation after `combat_clear()`** (`tests/conftest.py:1056-1066`): objects that outlive a test lose their rows; reading an owned field on one must return its last value, not raise. Pinned in Task 1 (`forget_rows` hands values back, called before `combat_clear`).
2. **A script writing a non-number to an owned field** (e.g. `SetMainBatteryPower("x")`): today the push drops the row; after, the object must keep its other owned values (handed back on drop). Pinned in Task 1.
3. **The mirror disabled** (`DAUNTLESS_NATIVE_COMBAT=0`, `native_combat._enabled` False): owned fields must behave as plain attributes. Pinned in Task 1.
4. **A ship deleted by an earlier handler in the same flush**: its queued stage events are skipped and counted, not delivered to a dead ship. Pinned in Task 4.
5. **A range check added between the crossing and its delivery** (e.g. a handler of an earlier crossing calls `AddRangeCheck`): the crossing is judged against the checks registered at delivery. Pinned in Task 4.

---

### Task 1: Owned scalar fields — the read binding and `OwnedField`

**Files:**
- Modify: `native/src/host/host_bindings.cc` (new raw fast-call binding beside `combat_push_scalar`, ~5071-5195)
- Modify: `engine/appc/native_combat.py` (descriptors ~826; `register` 2280; `_push_all` 3661; `_drop` 663; `forget_rows` 2313)
- Modify: `tests/conftest.py:1056-1066` (call order)
- Test: `tests/unit/test_native_owned_fields.py` (create)

**Interfaces:**
- Produces: `_h.combat_get_scalar(h: int, fid: int, code: int) -> float | int | bool` (raw METH_FASTCALL, same field-id and push-code numbering as `combat_push_scalar`; `ValueError` on a stale handle or a field id of another kind).
- Produces: `native_combat.OwnedField(type_=float, key=None)`, a `NativeField` subclass with `__get__`. Read: `_enabled` and `_nslot` present → `combat_get_scalar`; else `obj.__dict__[name]` (`AttributeError` if absent). Write: with a row and `_enabled`, push only (no `__dict__` store); else store in `__dict__`. Off the main thread: queue the push as `NativeField` does today; the main thread sees the new value after the next drain (our design).
- Produces: `native_combat._owned_fields_of(cls) -> tuple[(name, field), ...]`.
- Produces: `native_combat.hand_back_owned(obj) -> None`: reads every owned field of `obj` from its row into `obj.__dict__`. Called by `_drop` before the row is freed, and by `forget_rows`.
- Changes: `register` → after `_push_all`, pops each owned field's key from `__dict__` (only when `_enabled`). `forget_rows` → calls `hand_back_owned` for every registry object first; its docstring and `tests/conftest.py` change so it runs **before** `_host.combat_clear()`.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_native_owned_fields.py`, against a test-only class registered as a `"Subsystem"` row with `x = OwnedField(float, key="_charge_accum")` (an existing Subsystem float field id):

```python
def test_owned_scalar_reads_the_row_not_the_dict(): ...
    # register; obj.x = 2.5; assert "x" not in obj.__dict__; assert obj.x == 2.5
    # _h.combat_push_scalar(h, fid, code, 7.0)  (C++ writes) -> assert obj.x == 7.0
def test_value_set_before_registration_survives_it(): ...
    # obj.x = 1.25 before register -> after register: obj.x == 1.25, "x" not in __dict__
def test_drop_hands_owned_values_back(): ...
    # register, obj.x = 3.0, native_combat._drop(obj) -> "_nslot" gone, obj.__dict__["x"] == 3.0, obj.x == 3.0
def test_non_number_write_drops_and_keeps_last_value(): ...
    # obj.x = 4.0; obj.x = "bad" -> row dropped; obj.x == 4.0
def test_forget_rows_before_clear_keeps_values(): ...
    # obj.x = 5.0; native_combat.forget_rows(); _h.combat_clear() -> obj.x == 5.0
def test_mirror_disabled_is_a_plain_attribute(monkeypatch): ...
    # monkeypatch native_combat._enabled False -> obj.x = 6.0; obj.__dict__["x"] == 6.0; obj.x == 6.0
def test_get_scalar_raises_on_a_stale_handle(): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_native_owned_fields.py -q`. Expected: FAIL (`OwnedField` / `combat_get_scalar` missing).
- [ ] **Step 3: Implement** the binding (mirror `combat_push_scalar`'s argument checking; return by push code: float, int, bool) and the Python pieces in the Interfaces block. Swap the conftest order.
- [ ] **Step 4: Build** (`cmake --build build -j 6 --target dauntless _dauntless_host`) and **run** the test file plus `tests/unit/test_native_combat_mirror.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(native-combat): OwnedField, C++-owned scalars read back from the row`.

### Task 2: Owned lists, sets and watcher values

**Files:**
- Modify: `native/src/host/host_bindings.cc`
- Modify: `engine/appc/native_combat.py` (`NativeFloatList` ~1084, `RampField` 1647, `NotifiedSetField` 1068, `ShieldWatchersField` 2171, `PowerWatcherField` 2121, `push_owned_watch` 2107, `push_shield_watch_values` 2017)
- Modify: `engine/appc/float_range_watcher.py` (`_value` reads and writes)
- Test: `tests/unit/test_native_owned_fields.py`

**Interfaces:**
- Consumes: Task 1's `OwnedField`, `hand_back_owned`, `_owned_fields_of`.
- Produces: bindings `combat_get_floats(h, fid) -> tuple[float, ...]`, `combat_push_float_at(h, fid, i, v) -> None`, `combat_get_ids(h, fid) -> tuple[int, ...]`, and a watcher-value read/write pair for an owner row (shield watcher index 0-6, battery watcher 0 main / 1 backup), names the implementer's.
- Produces: `OwnedFloatList` (reads a tuple; whole-value writes push; `set_at(obj, i, v)` pushes one index), `OwnedRampField` (as `RampField`, owned; keeps pushing `_ramp_set`), `OwnedNotifiedSet` (reads a `frozenset` of handles). All hand back on drop (tuple → list, as the field held before).
- Produces: an adopted watcher's (`_watch_owner` set) `_value` reads from and writes to its owner's row; an unadopted watcher keeps `__dict__["_value"]`. `GetWatchedVariable()` unchanged outside.

- [ ] **Step 1: Write the failing tests:**

```python
def test_owned_float_list_reads_a_tuple(): ...          # isinstance(obj.faces, tuple)
def test_in_place_list_write_raises(): ...               # with pytest.raises(TypeError): obj.faces[0] = 1.0
def test_set_at_pushes_one_index(): ...                   # set_at(obj, 2, 9.0) -> obj.faces[2] == 9.0, others unchanged
def test_adopted_watcher_value_reads_owner_row(): ...    # a real ShieldSubsystem: C++ writes the watch value -> GetShieldWatcher(1).GetWatchedVariable() == that value
def test_unadopted_watcher_keeps_its_own_value(): ...    # a FloatRangeWatcher with no owner: _update(0.3) -> GetWatchedVariable() == 0.3
def test_watcher_shared_by_two_owners_reads_the_first(): ...  # the second owner's row reads not-ok (adoption rules unchanged)
def test_notified_set_reads_a_frozenset(): ...
```

- [ ] **Step 2: Run** the file. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the bindings and descriptors.
- [ ] **Step 4: Build and run** the file plus `tests/unit/test_native_subsystems_shields.py` and `tests/unit/test_native_subsystems_power.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(native-combat): owned float lists, notified sets and watcher values`.

### Task 3: Own the stage's fields; delete the copy-back

**Files:**
- Modify: `engine/appc/subsystems.py` (declarations 1443-1446, 2156-2165, 2468-2479, 2855, 3034-3065; in-place writers `SetMaxShields` 2234, `SetCurrentShields` 2246, `ApplyDamage` 2423-2442)
- Modify: `engine/appc/native_combat.py` (`audit_mirror` 4524: skip owned fields; `_audit_shield_watch` / `_audit_power_watch`)
- Modify: `engine/appc/native_subsystems.py` (`_resync` 432: skip owned fields; `write_stats` 142 deleted)
- Delete: `native/src/host/subsystem_write_apply.{h,cc}` (and its CMake entry)
- Modify: `native/src/combat/include/dauntless/combat/subsystem_step.h`, `native/src/combat/src/subsystem_step.cc` (delete `SubsystemWrite`, `SubsystemWriteKind`, `log()`, the identical-write skip, `writes`; the pieces keep writing the mirror)
- Modify: `native/src/host/host_bindings.cc` (`combat_subsys_next` no longer applies a write log; delete `combat_subsys_write_stats*`)
- Modify: `native/tests/combat/subsystem_step_test.cc` (write-log assertions become mirror-value assertions)
- Modify: `tests/helpers/subsystems_scene.py` (`_fields` 302-303, 337-354), `tests/helpers/golden_fight.py:220-240`: attribute reads, not `__dict__`
- Modify: in-place test writes: `tests/unit/test_ai_sdk_scripts_differential.py:177`, `tests/integration/test_native_subsystems_scene.py:110-111`, `tests/integration/test_intelligent_circle_object_smoke.py:40`; any other test the run below shows reading these names from `__dict__`
- Test: `tests/unit/test_native_owned_fields.py`

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: every field in Global Constraints' list declared with an owned descriptor; no Python object's `__dict__` holds one after registration (mirror enabled).

- [ ] **Step 1: Write the failing test:**

```python
OWNED = {"PoweredSubsystem": [...], "ShieldSubsystem": [...], "PowerSubsystem": [...],
         "CloakingSubsystem": [...], "RepairSubsystem": ["_cannot_complete_notified"]}  # the spec list, verbatim
def test_stage_fields_are_owned(): ...            # each name's class attribute is an owned descriptor
def test_registered_subsystem_dict_has_no_owned_keys(): ...  # a ship built by the scene helper, after one stage
def test_stage_writes_are_read_back(): ...        # one stage tick: GetMainBatteryPower() equals the row value, and differs from before the tick
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement**: switch the declarations; convert the three in-place writers to `set_at` or whole writes; delete the write log and applier in C++; update audit, `_resync`, the helpers and the in-place tests.
- [ ] **Step 4: Build; run** `ctest -R combat_ --output-on-failure` from `build/`, then `uv run pytest tests/unit/test_native_owned_fields.py tests/unit/test_native_subsystems_shields.py tests/unit/test_native_subsystems_power.py tests/unit/test_native_subsystems_cloak_repair.py tests/unit/test_native_subsystems_driver.py tests/unit/test_native_subsystems_articulation.py tests/integration/test_native_subsystems_scene.py tests/unit/test_native_combat_mirror.py tests/unit/test_weapon_power_factor.py tests/unit/test_power_subsystem_conduits.py tests/unit/test_shield_charge_accum_state.py tests/integration/test_native_render_feed_differential.py -q`. Then grep `tests/` for the owned names next to `__dict__` and run every file it finds. Expected: PASS. Event timing has not changed yet, so no golden should move; if one does, stop (BLOCKED).
- [ ] **Step 5: Commit** `feat(subsystems): power, shield, cloak and repair fields owned by C++; copy-back deleted`.

### Task 4: The stage's queue kinds and their delivery

**Files:**
- Modify: `native/src/host/combat_effect_queue.{h,cc}` (`EffectKind`, `effect_kind_name`, `effect_kind_operands`)
- Modify: `engine/appc/effect_queue.py` (`KIND_NAMES` 225, `OPERANDS` 292, `_drain` 576-610, `_subject_gone` 635-645, `_DELIVER` 791)
- Test: `tests/unit/test_subsystem_stage_events.py` (create)

**Interfaces:**
- Produces: the seven kinds of Global Constraints, with those layouts. Delivery (spec §2.2): `SHIELD_CROSS` → `generator._shield_watchers[i]._fire_crossed(old, new)`; `BATTERY_CROSS` → that battery watcher's `_fire_crossed(old, new)`; `BREACH` → `plant._trigger_breach()`; `DECLOAK` → the dev log line, `contact_refresh.mark_dirty("cloak")`, and `ET_DECLOAK_COMPLETED` if was-cloaked (no state write: Task 5 does it natively); `CLOAK_DONE` → `cloak._fire("ET_CLOAK_COMPLETED" if flag else "ET_DECLOAK_COMPLETED")`; `REPAIR_CANNOT` → `bay._fire_repair_event("ET_REPAIR_CANNOT_BE_COMPLETED", member)`; `REPAIR_DONE` → `bay._queue.discard(item)` then `bay._fire_repair_event("ET_REPAIR_COMPLETED", item)`.
- Produces: kind classes in `effect_queue.py` named, not inferred from ranges: weapon kinds, **stage kinds** (the seven: delivered on any flush, like weapon kinds; never held), damage kinds (unchanged). The ship-gone rule (`_subject_gone`) applies to stage kinds and damage kinds; a skipped stage entry is counted under `skipped_gone`.
- Produces: a test hook to post one native-shaped entry from Python (reuse `combat_effect_post` if it can carry handles; otherwise a test-only binding `combat_effect_post_native(kind, operands)`).

- [ ] **Step 1: Write the failing tests:**

```python
def test_kind_tables_agree(): ...          # C++ combat_effect_kinds() == effect_queue.KIND_NAMES order; the 7 sit between TRACTOR_STOPPED and COND_WATCH
def test_shield_cross_fires_crossed_check(): ...     # a check at 0.5 FRW_BELOW; post (gen, 2, 0.6, 0.4); flush(boundary=False) -> handler called once with GetFloat() == 0.4
def test_check_added_before_delivery_is_judged(): ... # post first, then AddRangeCheck, then flush -> the new check fires (ruling E3)
def test_stage_kinds_delivered_on_non_boundary_flush(): ...  # damage kinds still held
def test_entry_for_a_deleted_ship_is_skipped(): ...  # an earlier entry's handler deletes the ship -> later entry not delivered; skipped_gone == 1
def test_operands_ints_are_not_resolved_as_handles(): ...  # SHIELD_CROSS index 3 reaches the deliverer as int 3
def test_repair_done_discards_then_fires(): ...
def test_decloak_fires_only_when_was_cloaked(): ...
```

- [ ] **Step 2: Run** the file. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Build; run** the file plus `tests/unit/test_effect_queue.py`, `tests/unit/test_damage_effect_queue.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(effect-queue): the subsystem stage's seven event kinds`.

### Task 5: The walk without Python — one call per set, events queued

**Files:**
- Modify: `native/src/combat/include/dauntless/combat/subsystem_step.h`, `native/src/combat/src/subsystem_step.cc`
- Modify: `native/src/host/host_bindings.cc` (`combat_subsys_begin` / `_next` → one run binding; `combat_subsys_repair_state` / `_repair_complete` deleted)
- Modify: `engine/appc/native_subsystems.py` (`step_all`, `_step_set`; delete the EVENT handlers 220-332, `_EVENT_HANDLERS`, `_EVENT_NAMES`, `RUN_PYTHON` handling)
- Modify: `engine/appc/subsystems.py` (`CloakingSubsystem._force_decloak` 3173 keeps its Python callers; its writes go through the owned fields)
- Modify: `native/tests/combat/subsystem_step_test.cc`
- Modify: `tests/unit/test_native_subsystems_driver.py`, `test_native_subsystems_cloak_repair.py`, `test_native_subsystems_shields.py`, `test_native_subsystems_power.py`, `test_native_subsystems_articulation.py`, `tests/integration/test_native_subsystems_scene.py`, `tests/helpers/subsystem_stage.py`
- Test: `tests/unit/test_subsystem_stage_events.py`

**Interfaces:**
- Consumes: Task 4's kinds; Task 3's owned fields.
- Produces: `_h.combat_subsys_run(ships: list[int], dt: float, dmg_ctx) -> session`: runs the whole walk (shield, power, cloak, repair per ship), appends the seven kinds to the effect queue in walk order, then applies the session's damage writes in one batch and appends their entries (spec §3.4, rule F5). `_h.combat_subsys_articulation(session) -> list[int]` (positions of ships whose articulation runs in Python, roster order). `combat_subsys_skips(session)` unchanged.
- Produces: native forced decloak: the cloak piece writes `_cloak_state = DECLOAKED` and `_transition_elapsed = 0.0` to the row, then appends `DECLOAK(cloak, was_cloaked)`.
- Produces: the skip `REPAIR_ITEM` (an item the native chain cannot finish: its writes undone, passed over, counted; replaces `REPAIR_SET`). `SHIELD_WATCHER_TAIL`, `POWER_TAIL`, `REPAIR_SET`, the `EVENT` and `RUN_PYTHON` record types and `SubsystemEvent` are deleted.
- Produces: `step_all(dt)` = per set: `combat_subsys_run`, then `articulation.tick_ship` for each listed position; after every set, once: `effect_queue.flush(boundary=False)`.

- [ ] **Step 1: Confirm the two spec assumptions** (read-only; record the result in the commit message): (a) no native piece in `subsystem_step.cc` reads part poses or articulation state; (b) no SDK handler of `ET_REPAIR_CANNOT_BE_COMPLETED` / `ET_REPAIR_COMPLETED` edits a repair queue (`tools/dev_sdk.py` gives the SDK root; grep its scripts for those event names and read each handler). If either is false, stop: BLOCKED with the evidence.
- [ ] **Step 2: Write the failing tests** (in `tests/unit/test_subsystem_stage_events.py`):

```python
def test_walk_makes_no_python_call(): ...       # a sys.setprofile hook during combat_subsys_run sees no Python frame
def test_events_delivered_after_the_walk_in_order(): ...  # two ships cross shield checks; handler log order == walk order; both after the walk returns
def test_handler_change_does_not_reach_a_later_ship_this_stage(): ...  # ship A's crossing handler sets ship B's power slider; B's power piece this stage used the old slider
def test_forced_decloak_state_is_native(): ...   # power out while cloaked: after combat_subsys_run, before flush, IsCloaked() is False; ET_DECLOAK_COMPLETED arrives at flush
def test_unfinishable_repair_item_is_skipped(): ...  # the existing FloatRangeWatcher-subclass case: REPAIR_ITEM counted, the walk goes on
def test_articulation_runs_after_the_walk(): ...
def test_breach_event_queued_once(): ...
```

- [ ] **Step 3: Run.** Expected: FAIL.
- [ ] **Step 4: Implement**, and rewrite the existing stage tests that assert mid-walk handler order to the queued order (spec §2.3).
- [ ] **Step 5: Build; run** `ctest -R combat_ --output-on-failure`, then the Task 3 pytest list plus `tests/unit/test_subsystem_stage_events.py`, `tests/integration/test_golden_fights.py`, `tests/unit/test_power_subsystem_breach.py`, `tests/unit/test_cloak_detection_contest.py`. Expected: PASS. **A recorded golden or A/B expectation that changes: stop, BLOCKED with the diff, for Mark.**
- [ ] **Step 6: Commit** `feat(subsystems): the walk runs without Python; its events queue and deliver after it`.

### Task 6: Guard and docs

**Files:**
- Create: `tests/unit/test_owned_field_guard.py`
- Modify: `native/src/combat/include/dauntless/combat/subsystem_step.h` (header comments: THE RECORDS, THE WRITE LOG, R3 references describe the new shape)
- Modify: `docs/reference/engine/perf-cadences-and-latency.md` (a section: subsystem-stage events now deliver after the whole stage; a handler's change reaches other ships from then on; how to recognise it in play)
- Modify: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §4 item 3 (Stage 3 split 3a-3e; 3a's status)
- Modify: `CLAUDE.md` "Native combat mirror + kernels" or "Passive subsystem state" row: one clause, owned fields + queued stage events (keep each row under its 1200-character budget; `tests/docs` checks)

**Interfaces:**
- Consumes: Task 3's owned field list.

- [ ] **Step 1: Write the guard** (parses with `ast`, like `test_path_indirection.py`): no `__dict__` subscript, `.get`, `.pop` or `in` test naming an owned field outside `engine/appc/native_combat.py`, in `engine/` and `tests/` (`tests/unit/test_native_owned_fields.py` exempt by a `# owned-guard: <reason>` marker). Prove it fails on a planted `obj.__dict__["_main_battery_power"]` (cp backup/restore/diff), then passes.
- [ ] **Step 2: Update the docs** listed above.
- [ ] **Step 3: Run** the guard, `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`. Expected: PASS.
- [ ] **Step 4: Commit** `test(native-combat): guard owned fields against __dict__ access; docs for stage 3a`.

### Task 7 (controller, with Mark): live check, record, close

- [ ] Ask Mark for the live check (spec §6 list) with the worktree build command.
- [ ] After his OK, ask before one Release measurement at 128 ships (record, not gate), as Stage 2's method.
- [ ] Close: memory, progress table, merge `--no-ff` into `project/native-app-layer` when Mark says.
