# Native App Stage 4b: store, row and computed getters in C — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The store-, row- and compute-backed App getters become C method descriptors that return exactly what their Python bodies did; the death family becomes C++-owned; the engine's App-surface patch checks are deleted.

**Architecture:** Fixed-function C getters in `native/src/host/method_getters.cc`, installed by the 4a installer from `engine/appc/c_getters.py`'s table. Each replicates its backing descriptor's `__get__` on a fast path decided per type version, else `PyObject_GetAttr` + C arithmetic. A frozen oracle of the deleted bodies drives `is`/`float.hex` differentials.

**Tech Stack:** C++ (`native/src/host/`, `_dauntless_host`), CPython 3.11 C API, Python engine (`engine/appc`), pytest, ctest/gtest.

**Spec:** `docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-design.md`. **Recon** (file:line at `2c34fa31e`): `.superpowers/sdd/2026-11-15-native-app-stage4b-store-getters/recon/report.md`.

## Global Constraints

- Never launch the game, headless included: no `./build/dauntless`, `tools/golden_ab.py`, headless missions, perf or census runs, and never `tests/host`.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths; `git commit -F <file>`; every message ends `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. To mutate a file temporarily: `cp` to a backup, mutate, restore by `cp`, `diff` to prove it.
- Build `cmake --build build -j 6 --target dauntless _dauntless_host` (add the gtest target when C++ tests change); never reconfigure; never a bare `-j`.
- Tests: focused files only plus tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate script, an empty file list, or `uv run --active`. Do not run Python from the session scratchpad root.
- Exactness (spec §2.2): every C getter returns what the deleted body returned, in all four modes (configured; pre-configure, rows of zeros; row-less; mirror off with a live row). Fast-path decisions per type version, never per call (SIG-235). Never copy `avoid::read_velocity` / `fire::read_acceleration`, which skip `_enabled`.
- Appc contract: no switch, fallback or per-call gate honouring a Python override of an App method.
- `tests/integration/test_native_ai_ab.py` and `tests/integration/test_golden_fights.py` expectations never move; if one must, stop BLOCKED.
- Never baseline or skip a failing test. A gap found outside the task: report it, don't fix it.
- Label constraints SDK-forced / our design / platform in comments and docs.

## Review Focus

1. **Pre-configure:** an owned field read while `native_combat._enabled` is False must come from the dict, never the zero row (every owned-getter differential runs this mode).
2. **Subclass field overrides:** Torpedo's `_radius` property and any class redefining a backing field must take the generic path (differential includes Torpedo for `GetRadius`).
3. **Type preservation:** `GetRadius` returns the dict object unchanged when `s` fails the test (an int `_radius` stays an int; `is` comparison).
4. **Stale handles:** a stale `_xform` raises `StaleHandleError`; a stale `_nslot` falls through to the dict as `__get__` does.
5. **ProximityCheck in native readers after the contracts go:** the native avoid / proximity readers must see its `_proximity_radius`, not `_radius*_scale` (Task 7 test).

---

### Task 1: plumbing and the 4a carries

**Files:** create `native/src/host/app_rows.h` (or extend `instance_dict.h`; your call, one header); modify `native/src/host/host_bindings.cc` (move `k0_dict_of`, `k0_handle`, `dmg_fast_handle` and a `raise_stale` helper out of the anonymous namespace into the header; add `matrix_register` / `make_matrix`), `native/src/host/method_getters.{h,cc}` (fixed-function getter installer; the `_enabled` reader; carry 7a), `native/src/host/CMakeLists.txt` (`-ffp-contract=off` on `method_getters.cc` only), `engine/appc/math.py` (register `TGMatrix3` after the class), `engine/appc/c_getters.py` (a table for fixed-function getters, verified by `install_all`), `engine/appc/subsystems.py` and `engine/appc/weapon_subsystems.py` (carry 7b), `engine/appc/objects.py` (carry 7c). Tests: `tests/unit/test_matrix_register.py`, extend `tests/unit/test_c_getters.py`.

**Interfaces — Produces:**
- C++: `PyObject* make_matrix(const double m[9])` (row-major m00..m22), `bool combat_enabled()` (exact-str lookup of `"_enabled"` in `native_combat`'s held module dict; no Python run), the moved row helpers, a fixed-function install entry `_dauntless_host.install_fixed_getter(cls, method_name: str, getter_id: str, doc: str)`.
- Python: `c_getters` fixed table rows `(cls, method_name, getter_id)`; `install_all()` checks each is a `method_descriptor` bound to the right C function.

- [ ] Failing tests: `make_matrix` result `type is TGMatrix3` and every slot `float.hex`-equal to `TGMatrix3()`+`set_from_tuple` for ordinary, ±0.0, NaN, inf inputs; registering a class with the wrong slots raises; `combat_enabled()` follows `monkeypatch.setattr(native_combat, "_enabled", False)`; a builtins mapping whose `__getitem__` re-installs the slot mid-lookup in `global_call` neither crashes nor pairs the old target with the new name (7a); `install_all` raises for a fixed row whose descriptor is a Python function.
- [ ] Implement; carry 7b: delete `subsystems.py:335-360` fallback and `_subsystem_is_type_of_py`, `weapon_subsystems.py:3203-3217` fallback; 7c: delete `objects.py:110-136` `_is_type_of_py` and `_ISTYPEOF_GEN` (keep `_ISTYPEOF_CACHE`). Grep tests for the deleted names and fix any reference.
- [ ] Build; run `tests/unit/test_matrix_register.py`, `tests/unit/test_c_getters.py`, `tests/unit/test_stage4a_getter_differential.py`, any test file the 7b/7c grep names, tree guards → commit `feat(stage4b): getter plumbing, make_matrix, _enabled from C; 4a carries`.

### Task 2: store getters

**Files:** `method_getters.cc`, `engine/appc/objects.py` (delete bodies of `GetWorldLocation`, `GetTranslate`, the six `GetWorld*TG`, `GetWorldRotation`, `GetRotation`), `c_getters.py`; create `tests/helpers/oracle_app_getters.py` (verbatim deleted bodies; this task's section), `tests/unit/test_stage4b_store_getters.py`; rewrite `tests/unit/test_native_world_location.py`, trim `tests/unit/test_transform_store_conformance.py:209-240`, fix `test_native_avoid_scan.py:428` and `test_ai_native_stock_memo.py:482` only if they break here (otherwise Task 7).

**Interfaces — Consumes:** Task 1 `make_point`/`make_matrix`, the installer. **Produces:** the ten store getters as C descriptors.

- [ ] Failing differential: for objects of every ObjectClass subclass the engine defines that has `_xform` (ships, planets, a rock, a ProximityCheck, a waypoint/placement), after arbitrary set translate/rotate, each getter's result equals the oracle's slot-for-slot by `float.hex` and has the same type; a stale `_xform` raises `StaleHandleError` with the oracle's message; an object with no `_xform` raises the oracle's exception type; `Class.GetWorldLocation = f` steers `obj.GetWorldLocation()`.
- [ ] Implement in C against `dauntless::transform_store()`; delete the Python bodies and the Python-store branch (spec §2.3 ruling).
- [ ] Build; run the new file, `test_native_world_location.py`, `test_transform_store_conformance.py`, `test_native_target_rating.py`, `test_native_motion_driver.py`, `test_ai_native_gate.py`, ctest `-R combat_`, tree guards → commit `perf(stage4b): store getters are C descriptors`.

### Task 3: row and dict getters

**Files:** `method_getters.cc`, `engine/appc/objects.py` (`GetVelocityTG`, `GetVelocity`, `GetAccelerationTG`, `GetRadius`), `engine/appc/ships.py` (`IsDoingInSystemWarp`, `IsCloaked`), `engine/appc/subsystems.py` (`CloakingSubsystem.IsCloaked`), `c_getters.py`, oracle module (this task's section); create `tests/unit/test_stage4b_row_getters.py`.

**Interfaces — Produces:** an internal C helper replicating `OwnedScalar` / `OwnedPoint` / `OwnedOptTuple` `__get__` (nc:965-1025, 1148-1161, 1754) that Tasks 4-5 reuse; the seven getters.

- [ ] Failing differential, each in the four modes (configured; `monkeypatch.setattr(native_combat, "_enabled", False)` with rows present; row-less via the existing forget-row helper; mirror off with a live row): `GetVelocityTG` (set, unset → AttributeError, state 2 → TypeError, stale `_nslot` → dict), one allocation (the returned point is not the object a second call returns, and `sys.getrefcount` shows no extra copy kept); `GetAccelerationTG` (class `None`, ShipClass tuple, ShipClass None); `GetRadius` (float, int `_radius` with scale 0 → `is` the dict int, NaN / inf / negative / zero scale, Torpedo's property, a ProximityCheck still returning its own override); `IsDoingInSystemWarp` (transit set; `_doing_in_system_warp` in the dict only); both `IsCloaked` (no cloak, cloak in each state). Torpedo's own `GetVelocityTG` still wins.
- [ ] Implement per spec §2.2; delete the bodies.
- [ ] Build; run the new file, `test_collision_radius_scale.py`, `test_proximity_skips_torpedoes.py`, `test_engine_class_guard.py`, `test_realize_set.py`, `test_native_near_objects.py`, `test_native_k3_dispatch.py`, `test_native_owned_fields.py`, `test_ai_due_time_walking.py`, the cloak test files that name `IsCloaked` (grep), ctest `-R combat_`, tree guards → commit `perf(stage4b): row and dict getters are C descriptors`.

### Task 4: the death family

**Files:** `engine/appc/objects.py` (`_dead`, `_dying`, `_life_time` → `OwnedScalar(bool)`, `OwnedScalar(bool)`, `OwnedScalar(float)`; delete `IsDead`, `IsDying`, `GetLifeTime` bodies), `engine/appc/native_combat.py` (register/resync/release/hand-back for the three, the 3d `_condition` pattern), `method_getters.cc`, `c_getters.py`, oracle section; create `tests/unit/test_stage4b_death_family.py`.

- [ ] Failing tests: after `configure()` the three names are absent from `obj.__dict__` and readable through the row; a write updates the row and the C++ readers (`fire_gates` `ship_dead`, render feed `IsDying`) see it the same tick; `forget_rows`/hand-back restores dict values exactly; `SetLifeTime("x")` raises as `OwnedScalar(float)` does; differential of `IsDead`/`IsDying`/`GetLifeTime` against the oracle in the four modes, including `_life_time` at, just below and just above `DYING_THRESHOLD` and NaN.
- [ ] Implement.
- [ ] Build; run the new file, `test_native_combat_mirror.py`, `test_native_owned_fields.py`, every test file the grep `_dead\b|_dying\b|_life_time\b|SetDead|SetDying|SetLifeTime` finds under `tests/unit` and `tests/integration` (not `tests/host`), ctest `-R combat_`, tree guards → commit `feat(stage4b): the death family is C++-owned; IsDead/IsDying C getters`.

### Task 5: condition getters

**Files:** `method_getters.cc` (reuse `sensor_detect.h` / `damage.cc` ports when the row is representable), `engine/appc/subsystems.py` (delete `GetMaxCondition`, `GetConditionPercentage`, `ShipSubsystem.IsDisabled` bodies), `c_getters.py`, oracle section; create `tests/unit/test_stage4b_condition_getters.py`.

- [ ] Failing differential in the four modes: property with `MaxCondition` set > 0, = 0, unset, NaN, non-numeric (raises like `float(pm)`), a fake property whose `GetMaxCondition` raises (→ `_max_condition`), `MaxCondition_ok` 0 on the row, no property; `condition > max`, `condition` NaN, `max` 0 / negative; `GetConditionPercentage` on a subclass overriding `GetMaxCondition` uses the override; `WeaponSystem.IsDisabled` still the Python override.
- [ ] Implement; delete the bodies.
- [ ] Build; run the new file, `test_native_damage_dispatch.py`, `test_native_start_firing.py`, the 3d condition test files (grep `GetConditionPercentage|IsDisabled` under tests/unit), ctest `-R combat_`, tree guards → commit `perf(stage4b): condition getters are C descriptors`.

### Task 6: `GetRelativePositionInfo`

**Files:** `method_getters.cc` (METH_O), `engine/appc/ships.py` (delete body), `c_getters.py`, oracle section; create `tests/unit/test_stage4b_relative_position.py`.

- [ ] Failing differential by `float.hex` on every tuple element and type: random poses and targets (fixed seed), target at the ship (`distance < 1e-9` branch: same `diff`, `0.0`, `TGPoint3(0)`, `0.0`), target straight ahead and behind (dot ±1 clamp), a non-point argument raises the oracle's exception type.
- [ ] Implement (it calls `GetWorldLocation` / `GetWorldRotation` through the method, as the body does); delete the body.
- [ ] Build; run the new file and the AI test files that name `GetRelativePositionInfo` (grep), tree guards → commit `perf(stage4b): GetRelativePositionInfo in C`.

### Task 7: delete the reader contracts and App-surface gates; class facts in their place

**Files:** `engine/appc/ai_native.py`, `engine/appc/ai_optimized.py`, `engine/appc/weapon_subsystems.py`, `engine/appc/native_combat.py` (class facts), `native/src/host/host_bindings.cc` (`readers` namespace and its uses, startfire gate), `native/src/combat/` row field if needed; tests listed in spec §2.5 / recon §6.

- [ ] First establish (no code): for each engine override the contracts route to Python today (ProximityCheck `GetRadius`, RockClass — find what, Torpedo), what value the native reader must give; write it in the report.
- [ ] Failing tests: a ProximityCheck in the native avoid scan and native proximity reader gives its `_proximity_radius`; the RockClass case gives what Python gives; patching `ShipClass.GetRadius` / `GetWorldLocation` no longer changes a native reader's result (the new rule); the SDK-environment halves still refuse a module whose `App` / `math` / builtins are not stock.
- [ ] Delete per spec §2.5 (delete list), keep the SDK halves, add the class facts at registration.
- [ ] Rewrite `test_ai_native_gate.py`, `test_native_avoid_scan.py`, `test_native_target_rating.py:480-570`, `test_native_fire_script.py`, `test_native_world_location.py` (leftovers), `test_native_near_objects.py:283-293,352`, `test_ai_native_stock_memo.py`, `test_stage4a_getter_differential.py:387` to the new rule.
- [ ] Build; run those files, `tests/integration/test_native_ai_ab.py` (byte-identical), `tests/integration/test_golden_fights.py`, `tests/unit/test_ai_walk_differential.py`, `tests/unit/test_ai_sdk_scripts_differential.py`, ctest `-R combat_`, tree guards → commit `refactor(stage4b): delete the reader contracts and App-surface gates`.

### Task 8: docs

- [ ] CLAUDE.md: extend the 4a "C method getters" row with the 4b groups and the exactness rule; fix the "Native stock preprocessors" row (no reader contracts; what still gates: `preprocessor_is_stock`, SDK-env halves); keep within the tests/docs budget. Programme spec item 4 status; this spec's §6 Outcome (what was built, measured nothing, re-measure + live check owed). Run `tests/docs` → commit `docs(stage4b): store, row and computed getters`.
