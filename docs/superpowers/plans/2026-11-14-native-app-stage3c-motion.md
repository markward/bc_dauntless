# Native App layer Stage 3c: motion, torpedo fields, AI scheduling, articulation — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kernel M, K3's torpedo step, the AI roster and a new native articulation step run with no C++ write into a Python `__dict__` and no Python call in their walks. The one exception is in-system warp rows, deferred to the warp stage. C++ owns the motion, torpedo, AI-due and articulation fields; the motion switch and override gates are gone; the Python copies survive as frozen oracles.

**Architecture:** The work comes in five parts, in order:
1. **Torpedo fields (Tasks 2-3).** Owned descriptors get a torpedo-table flavour. Reshaping the table reorders its rows instead of rebuilding them from Python. `_k3_apply` is deleted.
2. **Motion ownership and gates (Tasks 4-6).** New owned kinds (point, optional point, optional tuple) are added. The motion write-back, the switch and every override gate are deleted. Row-less ships keep the Python row until 3e.
3. **Native rosters (Tasks 7-8).** Motion, tractors and publish read the native set index. Rocks drift in kernel M.
4. **AI scheduling (Tasks 9-10).** The due stamp is owned. The roster is native, with rock, defensive and no-AI skips.
5. **Articulation (Tasks 11-13).** Inputs and rig are pushed by value. A native step is added. The pose state is owned. The render push and hull sync happen after the walk.

Docs and guards are Task 14. Mark's checks are Task 15.

**Tech Stack:**
- C++17 combat lib (`native/src/combat/`).
- Host bindings (`native/src/host/`).
- Python 3.11.
- pytest, plus gtest via `ctest -R combat_`.

**Spec:** `docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-design.md` (8c3495d7b). Pattern: the 3a and 3b specs and plans (`docs/superpowers/plans/2026-11-13-native-app-stage3b-weapons.md`). Programme: `2026-11-11-native-app-layer-programme-design.md` §4 item 3. Recon (file:line for every claim): the plan workspace's `recon/{motion,torpedoes,ai,articulation}.md`.

## Global Constraints

**Where to work, and git**
- Work in worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage3c-motion`, which builds on 3b's tip 2299ac296. Never touch the main checkout. Never commit to main.
- ⛔ Banned git commands: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`.
- Stage explicit paths only. Commit with `git commit -F <file>`. End every message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- To change a file temporarily, back it up with `cp`, restore it with `cp`, and `diff` to prove the restore is byte-identical.

**Build**
- Build with `cmake --build build -j 6 --target dauntless _dauntless_host`.
- When C++ tests change, add the combat gtest target and run `ctest -R combat_ --output-on-failure` from `build/`.
- Never a bare `-j`. Never reconfigure cmake or change BUILD_TYPE. Don't edit sources while a build runs.

**Tests**
- Run only the focused files a task names, the files you touch, and the tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`).
- Never run a whole suite or a gate script. Never run pytest with an empty file list. Never use `uv run --active`.
- Before committing, grep `tests/` for every name you renamed or deleted, and run the files that use it. In 3b a task's focused runs missed 11 reds.

**Launches and goldens**
- **Never launch the game, headless included.** Files under `tests/host` boot the headless binary, so they wait for Task 15 too.
- **If a recorded golden or A/B expectation would change, stop and report BLOCKED with the diff.** The only exceptions are the expected differences listed in spec §8.

**Rules for the code**
- **The Appc contract:** never add a gate or fallback that honours a Python override or patch of an engine method.
- **The refusal rule:** a case a native step cannot decide is a counted refusal with a stated do-nothing outcome. It is logged once through `_log_once`, at the smallest unit, and never handed to Python.
  - **The only exceptions:**
    - row-less ships and rocks keep the Python motion row and articulation tick until 3e (spec §4.3), counted as `motion_python_rows` and `articulation_python_ticks`;
    - in-system warp rows keep the Python stop, counted as `motion_warp_rows` (spec §4.4).
  - **Every new counter reads 0 in the stock test scenes.**
- **Owned fields** follow 3a/3b:
  - the value lives in the C++ row;
  - the getter builds a fresh value;
  - a row-less object keeps the value in `__dict__` until it gets a row;
  - `hand_back_owned` runs at drop.
  - An unrepresentable write **raises `TypeError` at the setter**; it never drops the row (spec §4.1).
- **Bit-exact differentials.** C++ ports use `#pragma clang fp contract(off)`, and floats are compared with `float.hex`.
- **Labels.** Label every constraint you write into comments or docs as **SDK-forced**, **our design**, or **platform**.

## Review Focus

1. **Turning in place under the manual helm.** The player turns and the HUD's angular velocity readout follows. The helm's former in-place `cav.x =` writes now land. Pinned in Task 5 by a helm test that reads `GetAngularVelocityTG` after `_PlayerControl.apply`.
2. **An NPC ship that reaches an in-system warp mid-set.** It warps, and every ship after it in the same set still moves exactly as before. The native roster resumes after the Python warp row with today's tail re-scan. Pinned in Task 7 by a differential scene with a warp row in the middle of a set.
3. **A Bird of Prey that gains and loses a target every few seconds.** The wings swing on the same frames as before, and its hull pieces follow the flag flips. Pinned in Task 13 by the `posed_fight` differential plus a hull-pieces assertion.
4. **A ship whose mirror row was dropped.** It keeps flying and steering, with `motion_python_rows` counting it, and it never freezes. Pinned in Task 6.
5. **Native FireScript leading a target that is accelerating.** Torpedoes still lead by the target's acceleration, read from the row and not from `__dict__`. Pinned in Task 5 by a test that sets `_acceleration` through the descriptor and reads it via `read_acceleration`'s binding.

---

### Task 1: Pin today's stock counters

**Files:**
- Create: `tests/integration/test_stage3c_stock_counters.py`
- Read only: `tests/helpers/{motion_fight,k3_fight,posed_fight,golden_fight,subsystems_scene}.py`, `engine/appc/native_motion.py:counts`, `engine/appc/native_combat.py:counts`

**Interfaces:**
- Produces: `assert_stock_counters(motion: dict, combat: dict) -> None`. It asserts these counters are 0 in stock scenes:
  - from motion: `python_rows` empty, `patched_stages == 0`, `raised == 0`;
  - from combat: `k3_refusals` empty.

  Later tasks rename keys inside this helper as they add counters: `motion_refusals`, `motion_python_rows`, `articulation_refusals`, `articulation_python_ticks`, `ai_roster_refusals`.

- [ ] **Step 1:** Write `test_motion_fight_hands_nothing_to_python`, `test_k3_fight_refuses_nothing` and `test_posed_fight_counts`. The last asserts today's `counts["articulation"]` value in `posed_fight` and records the number (Task 12 changes it). Each test runs its helper scene once, as `tests/integration/test_golden_fights.py` does.
- [ ] **Step 2:** Run `uv run pytest tests/integration/test_stage3c_stock_counters.py -v`. Expected: PASS (a pin of today's behaviour). If one fails, report it as a finding. Do not "fix" it.
- [ ] **Step 3:** Commit: `test(stage3c): pin stock motion, K3 and articulation counters`.

### Task 2: Torpedo-table owned fields, and a reshape that keeps rows

**Files:**
- Modify: `engine/appc/native_combat.py`:
  - `TorpedoField` (4993);
  - `torpedo_table_mark_dirty` / `torpedo_table_rebuild` (5189-5231);
  - `_k3_table_current` (7478);
  - `forget_rows` (3143);
  - `_torp_put` / `_torp_value`;
  - `_k3_apply` (7613), deleting its writes of the fields this task owns;
  - `_audit_torpedoes`.
- Modify: `engine/appc/projectiles.py`: the `_vel` / `_velocity` property (72, 274-283), `_age` (88), the guide points (95-96).
- Modify: `native/src/host/host_bindings.cc` (the torpedo bindings, 17596-17652) and `native/src/combat/{include/dauntless/combat/torpedo_table.h,src/torpedo_table.cc}`.
- Test: `tests/unit/test_native_combat_k3_mirror.py`, `tests/unit/test_native_k3_dispatch.py`, plus a new `tests/unit/test_torpedo_owned_fields.py`.

**Interfaces:**
- Produces:
  - bindings `combat_torp_get_f(h: int, fid: int) -> float` and `combat_torp_get_v(h: int, fid: int) -> tuple[float, float, float] | None`;
  - binding `combat_torp_reorder(handles: list) -> None`, which keeps existing rows' data, adds new handles and drops absent ones;
  - descriptors `OwnedTorpFloat`, `OwnedTorpPoint(optional: bool)` in `native_combat.py`, keyed on `_k3_row`.
- Owned fields: `Torpedo._age` (float), `_velocity` (always a point), `_last_seen_target_pos` and `_last_target_vel` (optional point; a non-None non-`TGPoint3` raises `TypeError`).
- The `_velocity` setter keeps its scan side effect (projectiles.py:279-283) until Task 3.

- [ ] **Step 1: Failing tests in `test_torpedo_owned_fields.py`.**
  - `test_age_reads_row`: a launched torpedo after one K3 step has `_age == dt` and `"_age" not in t.__dict__`.
  - `test_guide_points_fresh_copies`: two reads of `_last_seen_target_pos` are equal and are not the same object.
  - `test_reshape_keeps_owned_values`: remove one torpedo from `_active` mid-flight; the survivors' `_age`/`_velocity` are unchanged after the next `_k3_table_current()`.
  - `test_forget_rows_hands_back`: after `forget_rows()`, `t.__dict__["_age"]` holds the row's last value.
  - `test_unrepresentable_guide_point_raises`: `t._last_seen_target_pos = 3` raises `TypeError`.
- [ ] **Step 2:** Run the new file. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The descriptors and getters.
  - `torpedo_table_rebuild` becomes a `combat_torp_reorder` call plus `_torp_put` for new torpedoes only. Go-live `resync` and `reset` keep a full clear, since no owned values exist before go-live.
  - `forget_rows` hands torpedo-owned values back before `combat_clear`.
  - Delete the owned names from `_k3_apply` and `_audit_torpedoes`.
- [ ] **Step 4:** Build, then run:
  - the new file;
  - `test_native_combat_k3_mirror.py`, `test_native_k3_dispatch.py`, `test_native_k3_refusals.py`, `test_native_k3_bindings.py`;
  - `tests/integration/test_native_k3_differential.py`, `tests/integration/test_stage3c_stock_counters.py`;
  - every file `grep -l "_age\|_last_seen_target_pos\|_last_target_vel" tests/` names that imports `projectiles` or `oracle_k3`.

  Expected: PASS. Tests that read these through `__dict__` move to the attribute.
- [ ] **Step 5:** Commit: `feat(k3): torpedo age, velocity and guide points owned by C++; reshape keeps rows`.

### Task 3: `_mount_key` owned, scan velocity native, `_k3_apply` gone

**Files:**
- Modify: `engine/appc/native_combat.py`:
  - `_enc_mount`, `_torp_push` (4873-4884, 4967-4970);
  - `_k3_walk` (7572-7605), deleting `out` and `_bubble_entry`;
  - delete `_k3_apply`;
  - `_k3_apply_hits` loses its `hits` parameter.
- Modify: `engine/appc/projectiles.py`:
  - the `_bubble_entry` slot (74, 136-138) and its stale comment;
  - `_mount_key` (97);
  - `_scan_*` sync;
  - delete `_walk_incoming_ids`'s plain-list fallback use (758-760, 784).
- Modify: `native/src/combat/src/k3_projectiles.cc` `finish()` (474-526), the torpedo row (scan key, scan generation, mount target handle), and `native/src/transforms/src/torpedo_scan.cc` (a native velocity write).
- Modify: `tests/helpers/oracle_k3.py`. It drops `_bubble_entry`; its other writes go through the owned setters unchanged.
- Test: `tests/unit/test_native_k3_dispatch.py`, `tests/unit/test_torpedo_scan_conformance.py`, `tests/integration/test_native_k3_differential.py`, `tests/unit/test_torpedo_owned_fields.py`.

**Interfaces:**
- Produces:
  - `OwnedMountKey`, which reads `(target_obj, x, y, z, sub_obj) | None` and keeps its refs alive with 3b's `_keep` side key;
  - in C++, the row's `mount_attributed` is recomputed against the row's target handle when `_target_ship` is pushed.

- [ ] **Step 1: Failing tests.**
  - `test_mount_key_owned`: after a guided torpedo's first attributed step, `t._mount_key[0] is target` and `"_mount_key" not in t.__dict__`.
  - `test_retarget_clears_attribution`: writing `_target_ship` to a different ship makes the next step re-attribute.
  - `test_scan_velocity_written_natively`: `AIScriptAssist_GetIncomingTorpIDsInSet` sees a torpedo's new heading the tick after K3 steers it, with `set_velocity` never called from Python (spy).
  - `test_no_bubble_entry`: `not hasattr(Torpedo, "_bubble_entry")`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. `test_native_k3_dispatch` reads a hit's shield point from the queued HIT_PRESENT entry instead of `_bubble_entry` (3b §4.2 precedent).
- [ ] **Step 4:** Build. Run the Task 2 list, plus `test_torpedo_scan_conformance.py` and every test file that greps for `_bubble_entry`, `_k3_apply` or `_walk_incoming_ids`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(k3): mount key owned, scan velocity native, _k3_apply deleted`.

### Task 4: Owned point and optional-tuple kinds

**Files:**
- Modify: `engine/appc/native_combat.py`, next to `OwnedOffset` (1598).
- Modify: `native/src/host/host_bindings.cc`, if a getter binding is needed: reuse `combat_get_offset`'s shape for a VEC3 and add `combat_get_vec(h, field) -> tuple | None` if none fits.
- Test: create `tests/unit/test_native_owned_points.py`, using a test class registered on an Object row, as 3a Task 1 did.

**Interfaces:**
- Produces:
  - `OwnedPoint(key=None, optional=False, absent_ok=False)`: the getter returns a fresh `TGPoint3`, or None when optional and unset. A missing attribute raises `AttributeError` when `absent_ok` is set and the value was never written, matching today's `_drift_velocity` "absent" state. The setter takes a `TGPoint3` (or None when optional) and raises `TypeError` otherwise.
  - `OwnedOptTuple(n: int)`: reads None or an n-tuple of floats; the setter takes None or an n-sequence of numbers and raises `TypeError` otherwise.
  - Both hand values back at drop and are row-less-safe (`__dict__`), like `OwnedField`.

- [ ] **Step 1: Failing tests.**
  - Round trip, fresh copies (`a is not b`), and None for optional.
  - `TypeError` on a bad write.
  - Hand-back at `_drop`.
  - Row-less storage.
  - An off-main write queues (copy 3a's OwnedField off-main test).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/unit/test_native_owned_points.py` and `tests/unit/test_native_owned_fields.py`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(native-combat): owned point and optional tuple kinds`.

### Task 5: Motion fields owned; readers moved; write-back deleted

**Files:**
- Modify: `engine/appc/ships.py`:
  - the motion descriptors (120-139): `_current_speed`, `_current_angular_velocity`, `_drift_velocity`, `_motion_vel`, `_acceleration`, `_target_angular_velocity_setpoint`, `_target_angular_velocity_fraction`, and the turn goal's "owns the setpoint" bit;
  - readers 462, 472, 507, 513, 777, 783, 810.
- Modify: `engine/appc/objects.py`: `_velocity` (753), `GetAccelerationTG` (803).
- Modify: `engine/appc/native_combat.py`: delete `VelocityField`, `MotionVelField`, `AccelerationField` once replaced; change `TurnGoalField`.
- Modify `native/src/host/`:
  - delete `motion_write_apply.cc`;
  - `host_bindings.cc` `read_acceleration` (8972-9004) reads the mirror row;
  - `combat_motion_step` no longer applies writes.
- Modify `native/src/combat/src/motion_step.cc`: the kernel commits the owned fields to the row and keeps no write log for Python.
- Modify: `engine/appc/native_motion.py` (delete `_store_*`, `_apply_writes_py`), `engine/appc/collisions.py:303`, `engine/host_loop.py:2584, 2744-2750, 2813-2819, 2835`, `engine/appc/ship_motion.py:204, 434, 439`, `engine/appc/warp.py:864`, `engine/rocks/drift.py:60`.
- Create: `tests/unit/test_owned_point_inplace_guard.py`.
- Test: `test_native_motion_{kernel,mirror,publish,differential,apply}.py`, `test_native_velocity.py`, `test_player_control_velocity.py`, `test_native_fire_script.py`, `test_motion_acceleration.py`, `test_turn_goal_matches_original.py`, `test_motion_vector_reseed.py`, `tests/integration/test_golden_fights.py::test_motion_branches`.

**Interfaces:**
- Consumes: Task 4's kinds.
- Produces:
  - the turn goal row bit `turn_goal_owns_setpoint` (C++ sets it when it writes the setpoint for the goal; Python's `_steer_turn_goal` sets it through the descriptor), replacing `goal[1] is av`;
  - every listed reader goes through the descriptor or the row.

- [ ] **Step 1: Failing tests.**
  - `test_motion_fields_never_in_dict`: after 10 motion ticks of a moving ship, none of the owned names is in `ship.__dict__`.
  - `test_helm_turn_updates_angular_velocity`: `_PlayerControl.apply` with yaw input changes `GetAngularVelocityTG()` (Review Focus 1).
  - `test_fire_script_reads_row_acceleration`: set `ship._acceleration = (1.0, 2.0, 3.0)`; the native FireScript path's acceleration read returns it (Review Focus 5).
  - `test_owned_point_inplace_guard`: an AST scan of `engine/` fails on `<expr>._current_angular_velocity.x =` (and `.y`/`.z`, and the other owned point names), and on `__dict__` reads of any owned motion name.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. The in-place helm writers become whole-value writes. The motion differential compares row values against the frozen reference (which Task 6 moves to the oracle; until then the reference applier writes through the descriptors).
- [ ] **Step 4:** Build. Run the test list above, plus every test file that greps for the owned names through `__dict__`. Expected: PASS, with the differentials bit-exact and the golden fight unchanged.
- [ ] **Step 5:** Commit: `feat(motion): motion fields owned by C++, write-back deleted`.

### Task 6: The switch, gates and Python rows go; the motion oracle

**Files:**
- Modify: `engine/appc/native_motion.py`. Delete:
  - `configure`, `enabled`, `_SURFACE`, `_SNAPSHOT`, `_stock_holds`, `_patched_name`, `_note_patched`;
  - `_watch_classes`, `_repush_motion_flags`, `_overridden`, `_python_rest`, `_resync`;
  - the `INSTANCE` reason.
- Modify: `engine/appc/native_combat.py` (`_MOTION_*_NAMES`, `_stock_surface`, the `motion_stock*` flags), `engine/appc/ship_motion.py` (`tick_all_ship_motion`), `native/src/combat/src/motion_step.cc` (`NotStock`; refusals), `tests/conftest.py:1074-1078`, `tests/helpers/golden_fight.py:100-103`, `tests/helpers/native_ai_ab.py:287`.
- Create: `tests/helpers/oracle_motion.py`.
- Test: `test_native_motion_driver.py` (rewritten: the override and patch cases are deleted, row-less and refusal cases are added), `test_native_motion_differential.py` (the reference arm is `oracle_motion.install`), `test_native_motion_test_default.py` (delete), `test_switch_deleted.py` (drop the `native_motion._switch` whitelist), `test_stage3c_stock_counters.py`.

**Interfaces:**
- Produces:
  - `native_motion.counts()` keys: `native_calls`, `motion_warp_rows`, `motion_python_rows` (`{"no_row": n}`), and `motion_refusals` (`{"fall_back"|"bad_transform"|"turn_goal"|"unrepresentable": n}`). `patched_stages` and `raised` are removed.
  - `oracle_motion.install(mp)`: a frozen copy of `_step_ship_motion`, `_step_after_warp`, `_integrate_rotation`, the reference row's applier, and `drift.step`, with the stage driven entirely in Python.
- The live `ship_motion.py` keeps:
  - the helm laws (`step_vector_velocity`, `law_step_vector`, `_effective_motion`, `_cap_keep`, `_no_thrust`, `_ramp_toward`);
  - `_step_ship_motion` and `_step_after_warp`, for the row-less path only.

- [ ] **Step 1: Failing tests.**
  - `test_row_less_ship_keeps_flying` (Review Focus 4): drop a moving NPC's row with `native_combat._drop`; after 30 ticks it has moved and steered, `motion_python_rows["no_row"] == 30`, and its fields are in `__dict__`.
  - `test_fallback_refused`: a ship with a zero spin rate and a turn goal is counted under `motion_refusals["fall_back"]`, and its pose is unchanged that tick.
  - `test_patched_motion_method_ignored`: patching `ShipClass.GetWorldRotation` does not change the native step's output.
  - `test_no_switch`: `not hasattr(native_motion, "configure")`, and `DAUNTLESS_NATIVE_MOTION` appears nowhere in `engine/`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The kernel's NoRow reason returns the row to Python for the live `_step_ship_motion`; every other reason is a refusal.
  - The golden fight's `python_motion` arm becomes `oracle_motion.install`. Its recorded invariants must not move.
- [ ] **Step 4:** Build. Run:
  - the test list;
  - `tests/integration/test_golden_fights.py::test_motion_branches` and `::test_motion_branches_rows_are_the_recorded_rows`;
  - `test_tractor_in_motion_stage.py`, `test_native_gil_release.py`, `test_native_off_lock_stress.py`;
  - every test file that greps for `DAUNTLESS_NATIVE_MOTION`, `patched_stages`, `_stock_holds` or `motion_stock`.

  Expected: PASS.
- [ ] **Step 5:** Commit: `feat(motion): switch and override gates deleted; refusals; frozen motion oracle`.

### Task 7: Native rosters for motion, tractors and publish

**Files:**
- Modify: `native/src/combat/{include/dauntless/combat/set_index.h,src/set_index.cc}`. Add the set order (a list pushed from `engine/appc/sets.py:720-729`'s `_sets` writers) and per-object `is_rock`, pushed by `native_combat.reclassify` next to `is_ship`.
- Modify: `native/src/host/host_bindings.cc` (`combat_motion_step` takes no ship list), `engine/appc/native_motion.py` (`_step_set`, `_sets_now`, `_set_objects`, `_ships_of`, `_handle`, `publish_stage`), `engine/appc/native_combat.py` `tractor_force_step` (6089-6119, the HOLD velocity becomes a row write in `combat_tractor_force_step`).
- Test: `test_native_motion_driver.py`, `test_native_motion_differential.py` (a new warp-mid-set seed), `test_tractor_in_motion_stage.py`, `test_native_set_index*.py`, `test_native_motion_publish.py`.

**Interfaces:**
- Produces:
  - binding `combat_roster(kind: str) -> list[tuple[object, int]]`, or a C++-internal roster iterator: the builder picks one. If it is Python-visible, it is called once per stage and never per ship.
  - Order: `g_kSetManager._sets` order, then each set's `_objects` slot order with multiplicity. Each set's members are snapshotted when that set is reached.
  - After a warp row's Python step, the rest of that set is re-scanned exactly as `_step_set` does today (read `native_motion.py:591-655` before changing it).
- The roster must not hold a set-index key across any call that can run Python (`set_index.h` header contract).

- [ ] **Step 1: Failing tests.**
  - `test_roster_matches_python_order`: in a scene with 3 sets, an object under two identifiers and a rock, the native motion roster equals the old Python roster.
  - `test_warp_row_mid_set` (Review Focus 2): ship 2 of 4 in a set is in an in-system warp transit; ships 3-4's poses are bit-equal to the oracle arm.
  - `test_tractor_hold_zeroes_velocity_natively`: no Python `SetVelocity` call (spy) and `GetVelocityTG()` is zero.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Build. Run the test list and `tests/integration/test_golden_fights.py::test_motion_branches`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(motion): native rosters for motion, tractors and publish`.

### Task 8: Rocks drift in kernel M

**Files:**
- Modify: `engine/rocks/motion.py` (`tick_all`), `engine/core/loop.py:128-133` (`gl.rock_motion` calls a native rock drift step), `native/src/combat/src/motion_step.cc` (`drift_step` over the rock roster), `native/src/host/host_bindings.cc`.
- Test: `tests/unit/test_rock_motion*.py` (grep `tests/` for `rocks.motion` and `drift.step`), `test_native_motion_kernel.py`.

**Interfaces:**
- Produces: binding `combat_rock_drift_step(dt: float) -> None` (roster from Task 7, rocks only, set order). A row-less rock runs the live `drift.step`, counted in `motion_python_rows["no_row"]`. `gl.rock_motion` keeps its place in the tick, after the publish.

- [ ] **Step 1:** Failing test `test_rock_drift_native`: 3 drifting rocks (one scaled, one spinning) after 60 ticks equal the oracle's `drift.step` bit for bit, with no Python `drift.step` call (spy).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Build. Run the test list plus `tests/integration/test_e1m2_target_zoom_fit.py` (rocks scaled ×3). Expected: PASS.
- [ ] **Step 5:** Commit: `feat(rocks): rock drift steps in kernel M`.

### Task 9: The AI due stamp, owned

**Files:**
- Modify: `engine/appc/ships.py` (`_ai_next_walk_due = OwnedField(float)`), `native/src/combat/include/dauntless/combat/mirror.h` (an Object field), `native/src/host/aitree.cc:493-505, 588-608, 642-665` (read and write the row), `engine/ui/ai_inspector_model.py:607`, `tests/helpers/ai_walker_oracle.py:1195, 1216` (via the descriptor), `tests/helpers/ai_walk_diff.py:430`.
- Test: `tests/unit/test_ai_due_time_walking.py`, `test_ai_scheduler_invariants.py`, `test_ai_walk_differential.py` (the int-stamp case at :887 now expects a float, spec §8 item 3), `test_ai_sdk_scripts_differential.py`, `test_force_update_reschedule.py`, `test_ai_no_python_walker.py`.

**Interfaces:**
- Produces:
  - the row field `ai_next_walk_due` (double; unset = NaN or a flag; the builder decides);
  - a row-less ship stores no stamp and is walked every tick, counted `ai_roster_refusals["no_row"]`.
- The stale-epoch clamp stays on the read.

- [ ] **Step 1:** Failing test `test_due_stamp_owned`: after a walk, `"_ai_next_walk_due" not in ship.__dict__` and `ship._ai_next_walk_due` equals the slot minimum.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Build. Run the test list. Expected: PASS, with the AI differentials bit-exact apart from the stamp-type case.
- [ ] **Step 5:** Commit: `feat(ai): AI due stamp owned by C++`.

### Task 10: The native AI roster

**Files:**
- Modify: `native/src/host/aitree.cc:532-724` (`tick_all_impl`: no `iter_non_rock_ships` or `is_defensive` import or call; it takes its roster from the set index).
- Modify: `engine/appc/defensive_cloak.py`. Push a per-ship `defensive` row flag wherever `_defensive` changes.
- Modify: `engine/appc/ships.py` (`SetAI`, `ClearAI`, every `_ai` writer, `ai_teardown`). Push a `has_ai` row flag.
- Modify: `tests/helpers/ai_walker_oracle.py`. The oracle roster keeps Python `iter_non_rock_ships` and `is_defensive`; it is the reference.
- Test: `test_ai_walk_differential.py` (new roster cases), `test_defensive_cloak_suppression.py`, `test_ai_due_time_walking.py`, `test_ai_scheduler_invariants.py`, `test_gameloop_harness.py` (grep for patched forwarders).

**Interfaces:**
- Produces: the roster order is `iter_non_rock_ships`' order, including its lazy per-set snapshot (Task 7's roster rules; spec §5.2).
- Skips decided in C++:
  - rock (index flag);
  - defensive (row flag);
  - no AI (row flag; an overridden `GetAI` is ignored);
  - asleep (owned due).
- A row-less ship is walked (Task 9's counter).

- [ ] **Step 1: Failing tests.**
  - `test_sleeping_ship_costs_no_python`: under `sys.setprofile`, a roster tick where every ship sleeps makes no Python call (copy 3b's setprofile pattern).
  - `test_ship_added_mid_roster_ticked_this_tick`: an AI tick that adds a ship to a not-yet-reached set gets that ship ticked the same tick, as the oracle does.
  - `test_ai_less_ship_skipped_natively`: no Python call for the player ship with no AI.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Build. Run the test list plus `tests/integration/test_native_ai_ab.py`. Expected: PASS, bit-exact.
- [ ] **Step 5:** Commit: `feat(ai): native AI roster with rock, defensive and no-AI skips`.

### Task 11: Articulation inputs and rig, pushed by value

**Files:**
- Modify: `engine/appc/articulated_part.py` (`snapshot_for_leaf`, `restore`, `reset`, template setters 36-70: push the leaf's rig on every change), `engine/appc/ships.py` (`SetTarget` 1884-1945 and every `_target` writer push a has-target bit; `SetAlertLevel` / `_alert_level` writers 1197, 1242 push the alert level; the leaf is resolved at the edge where the ship's script becomes known), `engine/appc/game.py` or wherever `SetPlayer` lives (push the player handle; also on mission swap), `engine/appc/articulation.py` (`_dev_override` pushes a global), `engine/appc/part_severance.py` (push detached parts).
- Modify: `native/src/combat/` (a rig store keyed by leaf; Object row fields `has_target`, `alert_level`, `art_leaf`; globals `player_handle`, `art_dev_override`), `native/src/host/host_bindings.cc`.
- Create: `tests/unit/test_articulation_inputs_pushed.py`.

**Interfaces:**
- Produces:
  - bindings `combat_set_rig(leaf: str, parts: list[tuple]) -> None`, where each part is `(name, anchor_xyz | None, transition_seconds, {state: (R9, t3)}, spreads)`, `state ∈ {"cruise","yellow","red","warp"}`, and an unset pose is identity;
  - `combat_set_player(h: int)`;
  - `combat_set_art_dev_override(state: str | None)`.
  - The detached-part push reuses `part_severance`'s existing row push if the row already carries detached bits (check `mirror.h`).
- The leaf edge: read where `ShipClass` learns its script (`SetScript`, `SetupProperties` at `ships.py:1850`). If the script is known before the first subsystem stage, resolve there. Otherwise rule in the report and use a once-per-ship resolution in `native_subsystems._step_set` before `combat_subsys_run` (spec §6.2).

- [ ] **Step 1: Failing tests.**
  - The BoP's rig reaches C++ equal to its templates.
  - A template setter after the snapshot re-pushes.
  - `SetTarget(x)` / `SetTarget(None)` flip the row bit.
  - `SetAlertLevel` pushes.
  - `SetPlayer` pushes the handle.
  - A BoP's leaf is resolved before its first subsystem stage.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. No behaviour change yet: Python `tick_ship` still runs.
- [ ] **Step 4:** Build. Run the new file plus `test_articulation_{states,fresh_part,rigless_cache}.py`, `test_native_posed_flag.py`, `test_native_part_slots.py`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(articulation): rig, state inputs and player pushed to C++`.

### Task 12: The native articulation step, against a frozen oracle

**Files:**
- Create: `tests/helpers/oracle_articulation.py`. Freeze `tick_ship`, `state_for`, `_poses_equal`, `_transition_duration`, `_swing_spreads`, `_rot_angle`, `_dist`, `target_pose`, and the `part_pose` math they use (`interpolate`, `_slerp`, `_to_quat`, `_from_quat`, `euler_to_matrix`, `pose_from6`, `hinge_pose`, `_axis_angle_matrix`, `is_identity`, `_mat_mul`). Every `sum()` becomes a left-to-right loop from `0.0` (spec §6.5). Add `install(mp)`.
- Create: `native/src/combat/src/articulation_step.cc`, with a header beside it, plus a gtest `native/tests/combat/articulation_step_test.cc`.
- Modify: `native/src/combat/src/subsystem_step.cc` (run articulation as the last piece per ship in roster order; delete `articulation_runs` and the `s.articulation` list), `mirror.h` (per-part state: current pose and transition `(pose0, state, u, duration)`, kept apart from `part_poses`, which the step derives along with `has_posed_parts`).
- Create: `tests/integration/test_native_articulation_differential.py`, on `tests/helpers/posed_fight.py`.

**Interfaces:**
- Consumes: Task 11's pushed inputs.
- Produces: the native step writes per-part state, `part_poses` and `has_posed_parts`, and returns the per-set lists `pose_changed: list[int]` and `flag_flipped: list[int]` (row handles) from the session for Task 13.
- In this task Python `tick_ship` no longer runs for ships with a row; Task 13 moves the readers. Until then a temporary Python read of the native state may serve `pose_for_part`, as long as it is deleted in Task 13.

- [ ] **Step 1: Failing test `test_articulation_bit_exact`.** Run `posed_fight` for 600 ticks: a BoP toggling target every `TOGGLE_EVERY` ticks, a BoP settled in cruise, a ship at red alert as the player, and a dev override applied mid-run. Every part's pose `float.hex` must equal the oracle's at every tick.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Include gtests for: slerp at u=0/0.5/1, relabel of an in-flight transition with an equal target pose, the drop when the pose already equals the target, and snap at u ≥ 1.
- [ ] **Step 4:** Build with the combat gtest target. Run `ctest -R combat_`, the differential, `test_stage3c_stock_counters.py` (update the articulation count to its new meaning), and `test_native_subsystems_{articulation,scene,driver}.py`, rewritten without `rig_all_ships` forcing Python ticks. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(articulation): native articulation step, bit-exact against a frozen oracle`.

### Task 13: Pose state owned; readers; render push and hull sync after the walk

**Files:**
- Modify: `engine/appc/native_combat.py` (`PosedPartsField` → `OwnedPoseMap`; `_posed_flag`, `_pose_names`, `_pose_table`, `push_posed_parts` serve only the SPV and severance writes), `engine/appc/articulation.py` (`tick_ship` remains only for row-less ships; `pose_for_part`, `posed_part_names`, `time_to_reach` read native state; `_rigless_key` and the rigless memo are deleted; `_store_forced` writes whole values), `engine/appc/ships.py:93` (delete `_rigless_gen`), `engine/appc/native_subsystems.py` (after each set's walk, in roster order: `pose_sink.notify(ship)` for `pose_changed`, `hull_bounds.sync_native_pieces` for `flag_flipped`), `engine/host_loop.py` (`_sync_ship_articulation` unchanged in rules).
- Modify tests that write `_articulation_poses` in place (≈61 sites; `grep -rn "_articulation_poses\[" tests/`) to use whole-value writes. SPV fake ships with a plain attribute keep it.
- Test: `test_articulation_{transitions,states,time_to_reach,fresh_part,render_push}.py`, `test_spv_anchor_pose.py`, `test_native_posed_flag.py`, `test_in_system_warp_parts_hold.py`, `test_dash_*.py`, `test_warp_vfx_sequence.py`, `tests/integration/test_native_posed_differential.py`, `tests/helpers/golden_rows.py` (A/B rows read via the getter).

**Interfaces:**
- Produces: `OwnedPoseMap`. Its getter returns a fresh read-only mapping `{name: (R_rows, t)}`; whole-value writes are accepted for any name; an in-place item write raises `TypeError`. `_articulation_transitions` is read via `articulation.transitions_of(ship) -> dict` (fresh).
- Counters: `articulation_refusals` (`{"no_leaf": n}`) and `articulation_python_ticks` (row-less).

- [ ] **Step 1: Failing tests.**
  - `test_pose_state_never_in_dict`: no articulation key is in a BoP's `__dict__` after 120 ticks.
  - `test_render_push_after_walk`: the node overrides for a swinging BoP are set by the end of `step_all`, and none are set mid-walk.
  - `test_flag_flip_resyncs_hull_pieces` (Review Focus 3): when a BoP gains a target, its hull pieces are re-pushed in the same stage.
  - `test_spawn_does_not_tick_every_ship_in_python`: after a ship spawn bumps `ARTICULATION_GEN`, no Python `tick_ship` runs for ships with a row.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Build. Run the test list, the Task 12 differential and `test_stage3c_stock_counters.py`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(articulation): pose state owned by C++; render push and hull sync after the walk`.

### Task 14: Guards and docs

**Files:**
- Modify: the 3b guard test (owned names never read via `__dict__`; find it with `grep -rl "never read through __dict__\|_OWNED_NAMES" tests/`), adding every 3c owned name.
- Modify: `CLAUDE.md` (Native ship motion row, Native AI tree engine row: switch gone, owned fields, refusals, in-system warp rows, oracles), `docs/reference/engine/motion-law.md`, `docs/reference/engine/perf-cadences-and-latency.md` (the AI-sleep section names the owned due and the native roster; `tick_defensive_cloak` still Python), and `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §4 item 3 (3c status line, and add the row-less motion/articulation Python paths to the 3e debt paragraph).
- Test: the guard, `tests/docs`, `tests/unit/test_gate_tiers.py` (rename deleted or renamed tests one for one in `tests/gate_tiers/deep_pytest.txt`, in generator order).

- [ ] **Step 1:** Extend the guard. Run it. Expected: PASS. If it fails, a reader was missed: fix it.
- [ ] **Step 2:** Write the docs, labelled. Run `tests/docs`, `test_gate_tiers.py`, `test_path_indirection.py`, `test_install_write_guard.py`. Expected: PASS.
- [ ] **Step 3:** Commit: `docs(stage3c): motion, torpedo, AI-due and articulation ownership`.

### Task 15: Mark's checks (controller, with Mark)

Ask Mark, then on his OK run:
- the `tests/host` files the tasks edited (list them from `git diff --stat 2299ac296..HEAD -- tests/host`);
- a headless stock fight with the counters printed;
- `tools/golden_ab.py`, base 2299ac296 vs HEAD; expected differences are in spec §8 only;
- one Release measurement at 128 ships;
- his live check (spec §9).

Merge only when Mark says, into `project/native-app-layer`, after 3a and 3b.
