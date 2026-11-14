# Stage 3e: Close Stage 3 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** No mirrored object can lose its row: every `_drop` cause is made impossible, `_drop` and every row-less Python fallback are deleted, and the native rosters carry handles instead of Python objects.

**Architecture:** Validate at every setter (raise, never drop); let stale handles raise; turn per-class override flags into isinstance facts computed at registration; then delete `_drop`, its hand-back machinery and the row-less fallbacks (collisions, render feed, motion, articulation, damage), replacing each with a counted refusal. The set index records each member's handle so rosters touch no PyObject.

**Tech Stack:** Python 3.11 (`engine/appc/`), C++20 (`native/src/combat/`, `native/src/host/`), pybind11, pytest, gtest/ctest.

**Spec:** `docs/superpowers/specs/2026-11-14-native-app-stage3e-close-design.md`

## Global Constraints

- Worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage3e-close`. Never commit to main or to `project/native-app-layer` directly.
- Build: `cmake --build build -j 6 --target dauntless _dauntless_host` (+ combat gtest target; `ctest -R combat_ --output-on-failure` from `build/`). Never bare `-j`, never reconfigure cmake.
- ⛔ Never launch the game, headless included (no `tests/host`, no `./build/dauntless`, no `tools/golden_ab.py`).
- Focused test files plus tree guards only (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`). Never a whole suite or gate, never pytest with an empty file list, never `uv run --active`. Before committing, grep `tests/` for every renamed or deleted name and run those files.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Explicit paths; `git commit -F <file>`; message ends `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Temporary mutation: cp backup, cp restore, diff byte-identical.
- Like for like: a moved golden or A/B expectation → STOP, BLOCKED, with the diff. Spec §8 lists the only behaviour changes.
- Appc contract: no gate honouring a Python override of an engine method.
- Refusals: counted, logged once (`_log_once`), smallest unit, read 0 in the stock scenes.
- Labels: SDK-forced / our design / platform.

## Review Focus

1. An SDK setter given a numeric string or None (e.g. `SetMaxCondition("5")`) still behaves as before 3e: the SDK-facing setters normalise before the descriptor (recon: objects.py:316 etc.), so the new descriptor validation must never see a value the setter accepted. → Task 1 test `test_sdk_setters_normalise_before_validation`.
2. A torpedo (the one row-less class) still flies, homes and hits after the fallbacks go. → Task 6 runs the K3 differentials and golden fights.
3. A ship spawned mid-mission (warp-in arrival, Quick Battle late group) appears in every roster the same tick as before. → Task 7 test `test_roster_admits_a_ship_added_mid_mission`.
4. A test that leaks an object across `forget_rows` meets a counted refusal, not a crash in a kernel. → Task 6 test `test_forgotten_ship_is_refused_everywhere`.
5. A mod hardpoint with a non-numeric `MaxCondition` loads and the ship flies; damage to that subsystem goes through the Python body. → Task 3 test `test_bad_max_condition_property_is_refused_not_dropped`.

---

### Task 1: validate at every setter

**Files:** `engine/appc/native_combat.py` (OwnedField→OwnedScalar declarations live in `subsystems.py`, `weapon_subsystems.py`, `ships.py`, `objects.py`; descriptor classes `NativeField`, `_OwnedAggregate` and subclasses, `NativeRefList`, `NativeSlotMap`, `NativeFloatList`, `OwnedFloatList.set_at`, `OwnedRampField.set_at`, `RampField`); test `tests/unit/test_stage3e_setter_validation.py` (create); rewrite tests that relied on a bad write dropping the row (grep `tests/` for `_drop(` and for assertions on a row vanishing after a bad assignment).

**Interfaces:** Produces: every mirrored descriptor raises `TypeError` on a value its row cannot hold, before any write, with or without a row; `RampField` gone (`OwnedRampField` owns `_encode`). No descriptor's `__set__` calls `_drop` any more.

- [ ] Step 1: Failing tests: per descriptor kind (parametrised: a scalar NativeField, an INDEX/VEC3/SPHERES/ids NativeField, each `_OwnedAggregate` subclass, NativeRefList with a non-iterable, NativeSlotMap with a non-dict, NativeFloatList with a tuple and with a string element, both `set_at`s with `"x"`): the write raises `TypeError`, `_nslot` is unchanged, the old value reads back. Every former `OwnedField(` declaration is an `OwnedScalar` (introspect the classes). `test_sdk_setters_normalise_before_validation`: `SetMaxCondition("5")`, `SetRadius("2")`, a weapon `SetPowerLevel(1.0)` behave as on the base commit (compare to what the setter did before: run on HEAD first and record).
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement validation (reuse `OwnedScalar._validate` / `_OwnedValue`'s pattern; a NativeFloatList accepts a list or tuple only if the row encodes it the same, else raise — keep today's accepted inputs accepted). Swap the 37 declarations. Move `float()` before the `set_at` tries. Delete `RampField`.
- [ ] Step 4: Run the new file, `tests/unit/test_native_owned_fields.py`, `tests/unit/test_owned_field_guard.py`, `tests/unit/test_native_combat_mirror.py`, every file the grep found, tree guards → PASS.
- [ ] Step 5: Commit `feat(stage3e): every mirrored setter validates; a bad write raises, never drops`.

### Task 2: class facts; native `has_shields`; foreign watchers and hidden fields raise

**Files:** `engine/appc/native_combat.py` (`_flags` ~3946-3986, `push_has_shields` ~3091, `register` ~3565 incl. `_hidden_fields`, `CondWatcherField` ~2452-2505, `_cond_watch_state`), `native/src/combat/` readers of the deleted flags (`sensor_detect.cc`, `beam_geometry.cc`, `beam_feed.cc`, `beam_block.cc`, `k1_fire_control.cc`, `k2_beams.cc`, `projectile_geometry.cc`, `fire_gates.cc`, `weapon_geometry.cc`, `step_scan.cc`, `render_feed.cc`, `impulse.cc`, `damage.cc`, `mirror.h/.cc`), `native/src/host/host_bindings.cc`; test `tests/unit/test_stage3e_class_facts.py` (create); gtests beside the touched kernels.

**Interfaces:** Produces: row flags `is_ship_class`, `is_damageable` (isinstance `DamageableObject`, at register), `has_shields` computed in C++ from `_max_shields` (sum > 0) whenever `_max_shields` changes; deleted flags `has_sensor_getter`, `has_cloak_getter`, `has_real_get_shields`, `has_real_is_dead`, `has_parent_ship_getter`, `dmg_ship`, `DMG_PYTHON`, `COND_WATCH_FOREIGN`, `push_has_shields`. `register` raises `TypeError` for a "Subsystem" row whose class is not a `ShipSubsystem`, and for a class other than `projectiles.Torpedo` with hidden mirrored fields.

- [ ] Step 1: Failing tests: for ShipClass, RockClass, DamageableObject, Planet, Sun, Waypoint and a subsystem of each kind, the row's facts equal the old flags' stock values (recon §2 table: e.g. Planet `is_ship_class=0, is_damageable=0`); `has_shields` row value equals `HasShields()` after `_max_shields` writes (incl. all-zero); an instance-patched `HasShields` does not change it; assigning a non-`FloatRangeWatcher` to `_condition_watcher` raises `TypeError`; a dummy class hiding `_radius` raises at register while `Torpedo` registers row-less. Kernel gtests: the behaviour each deleted flag gated is unchanged for the stock classes (a Planet target still reads dead in K1/K2/K3; a non-ship never blocks a beam by shields).
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement; delete the unreachable "non-ShipClass with a real getter" branches the recon names. Rebuild.
- [ ] Step 4: Run the new file, the K1/K2/K3/K4 refusal and dispatch tests (grep `tests/unit` for `test_native_k*`), `tests/unit/test_native_k2_blocker.py`, `tests/integration/test_golden_fights.py`, `tests/integration/test_native_damage_differential.py`, the render-feed tests (grep `render_feed`), `ctest -R combat_`, tree guards → PASS.
- [ ] Step 5: Commit `refactor(stage3e): class flags are isinstance facts; has_shields native; foreign watchers and hidden fields raise`.

### Task 3: Property ok flags

**Files:** `engine/appc/native_combat.py` (`push_property` ~4928, `_property_values` ~4815), `native/src/combat/` Property row + `damage.cc` `max_condition` (~141-150), host bindings; test `tests/unit/test_stage3e_property_ok.py` (create).

**Interfaces:** Produces: Property row fields `max_condition_ok`, `groups_ok`, `chains_ok` (0/1); `push_property` never drops; a subsystem whose Property has `max_condition_ok == 0` makes the damage chain refuse (`unrepresentable`, the Python body runs); groups/chains not ok → the consumers that read them refuse as `power_props_ok=0` does today (name each in the report).

- [ ] Step 1: Failing tests: `test_bad_max_condition_property_is_refused_not_dropped` (a Property with `MaxCondition = "abc"`: the subsystem keeps its row, `damage_python_calls()["unrepresentable"]` moves on a `SetCondition`, the value lands via the Python body); same shape for groups and a firing chain; a good Property sets all three ok flags to 1.
- [ ] Step 2-5: FAIL → implement → run the new file, `tests/unit/test_stage3d_damage_fallbacks.py`, `tests/unit/test_native_damage_dispatch.py`, property tests (grep `push_property`), `ctest -R combat_`, tree guards → PASS → commit `feat(stage3e): Property rows refuse bad hardpoint values with ok flags`.

### Task 4: stale handles raise; off-main safety

**Files:** `engine/appc/native_combat.py` (`_call` ~863, every `except ValueError: _drop`, `register`, the push functions listed in spec §2.6), `native/src/host/host_bindings.cc` (`released_compute`, THE GIL RELEASE checklist ~4449-4481), `native/src/combat/src/mirror.cc` (`register_row`/`unregister_row`); tests `tests/unit/test_stage3e_offmain.py` (create), `tests/unit/test_native_gil_release.py` (extend).

**Interfaces:** Produces: `_call` re-raises the binding's `ValueError`; `register` raises `RuntimeError` off the main thread; decorator `_main_or_queue(label)` applied to `push_mount_order`, `push_arriving`, `push_set_members`, `push_set_frame`, `push_property`, `push_ids`, `push_field`, `reclassify`, `push_posed_parts`, `push_pulse_params`, `resolve_part_slots`, `push_globals`; C++ `compute_depth` atomic incremented/decremented by `released_compute`, and `register_row`/`unregister_row` throw `std::logic_error` while it is > 0.

- [ ] Step 1: Failing tests: a push after `combat_clear` without `forget_rows` raises `ValueError` (no drop; `_nslot` kept); `register` on a thread raises `RuntimeError`; each decorated push called on a thread queues (nothing written until `drain()`, then the same row state as a main-thread call); a gtest or probe test: `register_row` while the probe holds a released compute throws.
- [ ] Step 2-5: FAIL → implement (correct the checklist text) → run the new file, `tests/unit/test_native_gil_release.py`, `tests/unit/test_native_k1_holds_gil.py`, `tests/integration/test_native_off_lock_stress.py`, `tests/unit/test_native_deferred_frees.py`, `tests/unit/test_native_combat_mirror.py`, `ctest -R combat_`, tree guards → PASS → commit `feat(stage3e): stale handles raise; off-main register raises; off-main pushes queue`.

### Task 5: delete `_drop` and its machinery

**Files:** `engine/appc/native_combat.py` (`_drop`, `_drop_queued`, `_hand_latch_to_python`, `_hand_collision_state_to_python`, `_repush_referrers`, `_unname_owned_referrers`, the `_unname` methods, `_k2_drop_epoch`, `push_player`'s row-less -1, `k1_no_fire["dropped"]`), `engine/appc/sensor_detection.py` (`_py_set_latched`), `engine/appc/collision_state.py` (keyless dict names), `native/src/host/host_bindings.cc` (`combat_effect_rebind`); the ~33 test files calling `_drop` directly.

**Interfaces:** Consumes Tasks 1-4 (no caller of `_drop` remains). Produces: `_drop` gone; `hand_back_owned` kept (`forget_rows`).

- [ ] Step 1: Rewrite every test that calls `_drop` to the new contract (spec §7): a bad write → assert `TypeError`; a stale handle → `ValueError`; a row-less object → `forget_rows` (or an unregistered fake) meeting today's fallback (Task 6 changes those to refusals). Add `test_drop_is_gone`: `not hasattr(native_combat, "_drop")` and the deleted helpers likewise.
- [ ] Step 2: Run → FAIL (only `test_drop_is_gone`).
- [ ] Step 3: Delete. Rebuild.
- [ ] Step 4: Run every rewritten file, `tests/integration/test_golden_fights.py`, the stock-counter tests (`tests/integration/test_stage3c_stock_counters.py`, `test_stage3d_stock_counters.py`), `ctest -R combat_`, tree guards → PASS.
- [ ] Step 5: Commit `refactor(stage3e): delete native_combat._drop and its hand-back machinery`.

### Task 6: delete the row-less Python fallbacks

**Files:** `engine/appc/native_collisions.py` (no-key branch ~162-173), `engine/appc/collisions.py` (`_tick_python` ~1215 — keep per-pair helpers), `engine/appc/native_render_feed.py` (`_split_rowed` ~121-133 and callers; keep `force_python`, `_live()`), `engine/appc/native_motion.py` (PYTHON_ROW NoRow/DroppedRef ~36-46, 79-86, 236-241, drift row-less ~275-278), `native/src/combat/src/motion_step.cc` (~458-480, 739, 823-842), `engine/appc/native_subsystems.py` (`_after_walk` row-less → refusal), `native/src/host/aitree.cc` (`walk_due_of`/`set_walk_due`/`has_ai == -1` ~460-545, 682), `engine/appc/ai_driver.py`, damage `no_row` paths (nc `apply_hit`/`set_condition`/`damage_system`/`set_max_condition`; hb `dmg_reason_no_row` ~5656, 5708, 5752); tests: extend `tests/integration/test_stage3c_stock_counters.py` / `test_stage3d_stock_counters.py`; create `tests/unit/test_stage3e_rowless_refusals.py`.

**Interfaces:** Produces refusal counters: `native_motion.counts()["motion_refusals"]["no_row"]` and `["dropped_ref"]` (ship holds still); `articulation_refusals["no_row"]`; `ai_driver.roster_refusals()["no_row"]` (tree not walked); `native_combat.damage_refusals()` → `{"no_row": n}` (call does nothing); deleted: `motion_python_rows`, `articulation_python_ticks`, `python_frames`'s no-row source, `damage_python_calls()["no_row"]`, the render feed's row-less split.

- [ ] Step 1: Pin first: the stock-counter tests assert `native_collisions` `python_frames == 0` and the render feed's Python-ship count == 0 on their scenes (PASS today — commit the pin before deleting). Then failing tests: `test_forgotten_ship_is_refused_everywhere`: after `forget_rows` (re-registering only the other ships), the forgotten ship meets each refusal above exactly once per stage, runs no Python body (spy on `_step_ship_motion`, `drift.step`, `tick_ship`, `collisions._tick_python`, the render per-ship bodies, `combat._apply_hit`), and nothing raises.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Delete each fallback, add each refusal (`_log_once`). Rebuild.
- [ ] Step 4: Run the new file, the stock-counter tests, `tests/unit/test_native_motion_driver.py`, `tests/unit/test_native_motion_differential.py`, `tests/unit/test_native_rock_drift.py`, `tests/unit/test_native_articulation_differential.py`, collision differential + tests (grep `collision_oracle`), render-feed differential (grep `render_feed_oracle`), `tests/integration/test_native_ai_ab.py`, `tests/unit/test_ai_walk_differential.py`, `tests/integration/test_golden_fights.py`, K3 differentials (grep `oracle_k3`), `ctest -R combat_`, tree guards → PASS.
- [ ] Step 5: Commit (one per area is fine) `refactor(stage3e): row-less objects meet counted refusals, not Python fallbacks`.

### Task 7: rosters carry handles

**Files:** `native/src/host/set_index.{h,cc}` (`si::ObjInfo.handle`, `SetIndex::add`, `set_handle`, `clear_handles`), `native/src/host/host_bindings.cc` (`roster::` ~6309-6527: `Member`, `snapshot`, `rows_from`, `rescan_after`, `nslot`, `handles_of`; motion/drift/tractor/publish callers; bindings `set_index_set_handle`, `set_index_clear_handles`), `engine/appc/set_index.py` (`on_added`), `native_combat.register`/`forget_rows`, `native_motion` (resolve a stop by handle via `native_combat._registry`), `native/src/host/aitree.cc` (`ship_row` callers); tests `tests/unit/test_stage3e_roster_handles.py` (create), plus `tests/unit/test_set_index.py`, `test_native_motion_driver.py`, `test_native_rock_drift.py`, `test_tractor_in_motion_stage.py`, `test_native_target_rating.py`.

**Interfaces:** Produces: rosters hold `{key, handle, ship, rock}` with no INCREF; `set_index_set_handle(obj, h)`, `set_index_clear_handles()`; the AI roster INCREFs admitted rows lazily in `next()`.

- [ ] Step 1: Failing tests: `sys.getrefcount` of every member is unchanged across a motion/drift/tractor/publish walk; roster order (handles) equals today's on the stock scenes, multiplicity and a mid-walk stop + rescan included (record today's order on HEAD first); `test_roster_admits_a_ship_added_mid_mission`; a ship registered after joining a set gets its handle via `set_index_set_handle`; `forget_rows` clears handles; `DAUNTLESS_SET_INDEX_AUDIT=1` asserts index handle == `_nslot`.
- [ ] Step 2-5: FAIL → implement → run the new file and the listed files, `tests/integration/test_native_ai_ab.py`, `tests/integration/test_golden_fights.py`, `ctest -R combat_`, tree guards → PASS → commit `perf(stage3e): native rosters carry handles, not Python objects`.

### Task 8: the subsystem stage's roster goes native

**Files:** `engine/appc/native_subsystems.py` (`iter_non_rock_ship_sets` + `_handle` ~211-238, `_roster_is_stock` ~104-120), `engine/appc/ship_iter.py` (keep for other users), `native/src/host/host_bindings.cc` (`combat_subsys_run` takes the native roster); tests: extend `tests/integration/test_native_subsystems_scene.py`, `tests/unit/test_subsystem_stage_events.py`.

**Interfaces:** Consumes Task 7's handle roster. Produces: the subsystem stage builds its ship list natively (NonRockShips kind), `_roster_is_stock` deleted (Appc contract), `_after_walk` maps handles back through `native_combat._registry`.

- [ ] Step 1: Failing tests: the stage's ship order equals the Python roster's on the stock scenes (record on HEAD first); patching `ship_iter.iter_non_rock_ship_sets` changes nothing (gate gone).
- [ ] Step 2-5: FAIL → implement → run the listed tests, `tests/integration/test_repair_oracle_galaxy.py`, `tests/unit/test_native_articulation_differential.py`, `tests/unit/test_native_gil_release.py`, `ctest -R combat_`, tree guards → PASS → commit `refactor(stage3e): the subsystem stage walks the native roster`.

### Task 9: stock counters, docs, Stage 3 closed

**Files:** create `tests/integration/test_stage3e_stock_counters.py` (every 3e refusal key reads 0 on the 3c/3d scenes; reuse their helpers); `CLAUDE.md` (Native combat mirror / Owned fields / Native ship motion rows: no `_drop`, no row-less Python; keep row lengths under the tests/docs budget); programme spec §4 item 3 (Stage 3 closed pending live checks; the exit-criterion paragraphs marked done; Stage 4 next); spec status line; `docs/reference/engine/perf-cadences-and-latency.md` and `motion-law.md` where they mention `motion_python_rows` / row-less Python; 3d's parked doc minors (`native_subsystems.py` docstring lines ~25-27 and ~342 "repair batch"; hb ~19727 comment).

- [ ] Steps: test (PASS on first run is acceptable, say so) → docs → run the new file, `tests/docs`, tree guards → commit `docs(stage3e): Stage 3 closed; stock refusal counters pinned`.

### Task 10: Mark's checks (launches — ask first)

Not dispatched. Spec §9: `tests/host` files touched, headless stock fight with counters, `tools/golden_ab.py` base 6958afe53 vs head, one Release measurement at 128 ships against SIG-230, his live check of 3a-3e.
