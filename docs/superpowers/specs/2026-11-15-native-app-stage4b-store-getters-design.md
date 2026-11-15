# Native App layer Stage 4b: store, row and computed getters in C; the death family owned; the reader contracts deleted

**Status:** design, 2026-11-15. Programme: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` item 4. Branch `ws/native-app-stage4b-store-getters`, from the Stage 4a tip `2c34fa31e`. Recon: `.superpowers/sdd/2026-11-15-native-app-stage4b-store-getters/recon/report.md` (file:line at `2c34fa31e`; "recon §N" below). Like-for-like: no approval round (Mark's standing rule for native stages). Mark, 2026-11-15: no full gate on 4a; the full gate runs after Stage 4 (4a-4d), asked first.

## 1. Why

4a gave the mechanism: a C method descriptor installed at class definition, no Python frame for the method, exactly `PyObject_GetAttr`. Its own saving was small (SIG-237: the 4a getters, excluding the `GetShip`/`GetAI` sampler artefact, were about 0.6% of the main thread). 4b applies the mechanism to the getters that cost more: the ones that read the transform store, a C++ row, or compute. At 64 ships our own code calls `GetWorldLocation` 183 times a tick, `IsDead`/`IsDying` about 110 each, `IsDisabled`, `GetRadius`, `GetMaxCondition` and `GetConditionPercentage` 70-80 each (recon §9). With callees, `GetConditionPercentage` alone is 1.74% of the main thread in the 128-ship sampler.

4b also deletes the engine's own App-surface patch checks (the "reader contracts" and the store checks), which exist only to honour a Python override of an App method in native readers. Programme §3.2 and Mark's ruling (2026-11-01) say the engine does not do that; SIG-235 showed what per-call gates cost.

## 2. Scope

### 2.1 Plumbing
- The no-Python row helpers now file-local to `host_bindings.cc` (`k0_dict_of`, `k0_handle`, `dmg_fast_handle`; recon §2) move to a host header so `method_getters.cc` can use them.
- `matrix_register` / `make_matrix` for `TGMatrix3`, the twin of `point_register` / `make_point` (recon §3): 9 fresh floats, row-major, bit-identical to `TGMatrix3()` + `set_from_tuple`.
- `method_getters.cc` gains fixed-function getters (one C function per getter, METH_NOARGS, or METH_O for `GetRelativePositionInfo`), installed by the 4a installer and listed in `c_getters.py`'s table, verified by `install_all()`.
- `method_getters.cc` builds with `-ffp-contract=off` (bit-exactness against Python's float ops).
- **Reading `native_combat._enabled` from C** [ours]: hold `native_combat`'s module dict and do one exact-str dict lookup per call (recon §4 option a). Runs no Python, stays exact under the two tests that monkeypatch it. No C copy of the flag.

### 2.2 The exactness rule (all 4b getters)
A 4b C getter returns exactly what its deleted Python body returned, for every class that inherits it, in every mode (configured; pre-configure, where rows exist but hold zeros; row-less; mirror off with a live row; recon §0, §4). Concretely:
- **Fast path** only where the type's MRO resolves the backing field name to the expected engine descriptor (or to nothing, for a dict field), decided per type version (the 4a mechanism; a class-layout fact, not a per-call Python-override check). Then the getter replicates that descriptor's `__get__` in C (including the `_enabled` / `_nslot` / stale-handle / `_off_row` order, nc:965-1025) and reads the row or dict.
- **Otherwise** the generic path: `PyObject_GetAttr` for each backing field, then the body's arithmetic in C.
- Floats: the same IEEE operations in the same order as the body; `py_min`/`py_max` where the body uses `min`/`max`; results built with `PyFloat_FromDouble`, or the dict object returned as-is where the body returned it unconverted (e.g. `GetRadius`'s `return r` keeps an int an int).
- Errors: the same exception type where the body raised (AttributeError on a missing field, TypeError on an unset-state point, `StaleHandleError` from the store).
- Never copy the existing C readers that skip `_enabled` (`avoid::read_velocity` hb:7251, `fire::read_acceleration` hb:9516). (Final fix wave: both now read through the shared owned-read helper, so they test `_enabled` first too.)
- **Held capture** [ours; the one rule for 4b-4d getters]: engine-module callees and stdlib functions are held, never followed. Where a class body must be captured before anything could patch it, the module registers it at import: `TGModelProperty` (`condition_register_property`), `TGPoint3`/`TGMatrix3` (`point_register`, `matrix_register`, `relpos_register_vectors`), `subsystem_class_for_ct` (`subsystem_class_for_ct_register`, istype). Everything else is captured at the first call and then frozen: the `FieldRef` descriptors, the store and row callees (`engine.appc.math.TGPoint3`, `math.isfinite`), relpos's `math.acos`, the held module dicts. Read per call: the receiver's MRO (per type version) and instance dict, and the module globals a body names at call time (`native_combat._enabled`, `objects.DYING_THRESHOLD`, ships' `TGPoint3`).

### 2.3 The getters
| Group | Getters | Notes |
|---|---|---|
| Store | `ObjectClass.GetWorldLocation`, `GetTranslate`, `GetWorldForwardTG` / `Backward` / `Up` / `Down` / `Right` / `Left`, `GetWorldRotation`, `GetRotation` | Read the transform store by `_xform`; build with `make_point` / `make_matrix`. **The Python-store branch is deleted** [ours]: unreachable in the game since 4a made the host import mandatory; `PythonTransformStore` stays as the conformance reference. |
| Row and dict | `PhysicsObjectClass.GetVelocityTG` / `GetVelocity` (one allocation, not two), `GetAccelerationTG`, `ShipClass.IsDoingInSystemWarp`, `CloakingSubsystem.IsCloaked`, `ShipClass.IsCloaked`, `ObjectClass.GetRadius` | `ShipClass.IsCloaked` calls the cloak's `IsCloaked` through the normal method call (a subclass may override). `GetRadius` template: proxnear's `fast_radius` (hb:8158-8227). |
| Death family | `DamageableObject.IsDead`, `IsDying`, `GetLifeTime` | After §2.4. |
| Condition | `ShipSubsystem.GetMaxCondition`, `GetConditionPercentage`, `IsDisabled` | Reuse the existing ports (`sensor_detect.h:70-85`, `damage.cc:136-160`) where the row is representable; else the generic C replica (`float(pm)` outside the try, as the body). `GetConditionPercentage` calls `GetMaxCondition` through the method (a subclass may override). |
| Computed | `ShipClass.GetRelativePositionInfo` (METH_O) | Frozen oracle + `float.hex` differential, including the `< 1e-9` branch and the acos clamp edges. |

Not converted [ours]: `GetAngularVelocityTG` (0 calls a tick, recon §9); `WeaponSystem.IsDisabled` (a subclass override; stays Python and keeps winning); the non-ObjectClass classes that define the same names (recon §1).

### 2.4 The death family becomes C++-owned
`_dead`, `_dying`, `_life_time` (objects.py:1040-1042) become `OwnedScalar(bool)`, `OwnedScalar(bool)`, `OwnedScalar(float)`: the 3d `_condition` pattern (3d ruling 4, "death family, Stage 4 readers first"). Writers are unchanged (attribute writes, recon §5). Accepted consequences [ours]: `_dead` reads back as a `bool`; `OwnedScalar(float)` rejects a non-number; a Python read of the field gains a descriptor frame (the hot readers become C getters in the same change).

### 2.5 The reader contracts and App-surface gates are deleted
Recon §6 lists them, split by who they protect:
- **Delete [ours: they check App code]:** `ai_native._READER_BODIES` / `_take_reader_bodies` / `reader_contract` / `object_reads_are_stock` and their surface counters; the store checks (`_native_store_ok`, `_select_store_ok`, `_fire_store_ok`, `_decide_store`, `_store_watched`, `_STORE_KEYS`); the C `readers` namespace and every use of it; `ai_optimized._native_scan_applies`; `weapon_subsystems._START_FIRING_SURFACE` and the C startfire gate; the App/engine halves of `_decide_avoid_surface`, `_decide_select_surface`, `_decide_fire_surface` and `_fire_helpers_stock`.
- **Keep [SDK: they check SDK code or the SDK module's globals]:** `preprocessor_is_stock`, `stockmemo`; the SDK-environment halves of the three `_decide_*_surface` functions (`g["App"] is App`, the SDK module's `math` / builtins), with `surfacememo` for them.
- *Superseded by §6 (Deviations): no class facts were added; the `radius_rule` row fact was dropped.* **Replace with class facts (recon §6.3):** today the contracts also route the engine's own overrides to Python. Each must become a row fact set at registration (the 3e `nc._flags` pattern), never a per-call check: `ProximityCheck`'s radius (`GetRadius` returns `_proximity_radius`), whatever routes `RockClass` (`test_native_avoid_scan.py:325-341`; establish the cause first), `Torpedo` (already `_rowless_by_design`). A native reader must give each of these the same value the Python override gives.
- **Accepted behaviour change [programme §3.2]:** a test or mod patching an App getter no longer steers the native stand-ins for SDK Python. 3d ruling 5 is unaffected.

### 2.6 Carries from 4a
- `load_global` / `global_call` (method_getters.cc:366-406): take owned references to `globals`, `builtins`, `global`, `call` at entry (recon §7a), with a test whose builtins mapping re-installs the slot mid-lookup.
- Delete the dead `_host_mod is None` fallbacks (subsystems.py:335-360, weapon_subsystems.py:3203-3217) and the then-unreachable `_subsystem_is_type_of_py`; delete the uncalled `_is_type_of_py` / `_ISTYPEOF_GEN` (objects.py:110-136). The other ~15 host ImportError fallbacks are a separate sweep, not 4b.

## 3. Tests
- One frozen oracle module, `tests/helpers/oracle_app_getters.py`: the deleted Python bodies verbatim, used only by the differentials.
- Differentials per group, over every engine class inheriting each getter, in the four modes of §2.2, with the edge cases recon §1 names (Torpedo, ProximityCheck, NaN / zero / negative scale, int radius, unset and state-2 velocity, stale handles, `MaxCondition_ok` 0, a fake property, NaN condition, condition > max). Results compared by `is` for objects and `float.hex` for floats.
- Patching still works for Python callers (`Class.M = f` steers `obj.M()`).
- The contract deletions: the eight test files recon §6 lists are rewritten to the new rule. `tests/integration/test_native_ai_ab.py` must stay byte-identical (no expectation moves); `tests/integration/test_golden_fights.py` unchanged. Moving either is a BLOCKED, asked of Mark.
- Focused files only; never a whole suite, a gate, or `tests/host`.

## 4. Exit
- Every §2.3 getter a C descriptor; differentials green; stock counters unchanged; no golden or A/B expectation moved.
- The death family owned; the contracts and store gates gone; the class facts in (*superseded by §6: none were needed*).
- The re-measure (census + sampler, like 4a's SIG-237) and Mark's live check are **owed**, not run: both launch the game, so both wait for Mark's go.

## 5. Rulings (recorded, not asked)
- `_enabled` read from the module dict, not a C flag (§2.1).
- The ObjectClass Python-store path is deleted; `PythonTransformStore` stays as the reference.
- Fast-path decisions are per type version (class layout), never per call (SIG-235).
- `GetAngularVelocityTG` and `WeaponSystem.IsDisabled` stay Python.
- The pre-configure mode stays (3e §6): every owned read tests `_enabled` first.
- Getters read live state; SDK Python runs between native stages (unchanged from 4a).

## 6. Outcome

Built on `ws/native-app-stage4b-store-getters` (from the 4a tip `2c34fa31e`), not merged, not live-checked, **not measured**.

### What was built, per task
1. `fe1ca944c` plumbing: `app_rows.h` (row helpers moved out of `host_bindings.cc`), `make_point`/`make_matrix`, `_enabled` read from C, the 4a carries.
2. `6bb568fdc`, fix `e50094aee`: store getters (`GetWorldLocation`/`Rotation`, `GetTranslate`/`GetRotation`, six `GetWorld*TG`). Fix: getters identified by `PyMethodDef`, not address (MSVC ICF folds identical code).
3. `7cc3def0b`: row and dict getters, with the shared owned-read helper family (`FieldRef`, kinds scalar/point/opt-tuple/dict/getset).
4. `f43fdaebb`: the death family. `_dying`, `_dead`, `_life_time` are `OwnedScalar`, so C++ owns them; `IsDead`/`IsDying`/`GetLifeTime` in C (`SetLifeTime` stays Python).
5. `85f48dbcf`, fix `7c67f4a54`: condition getters. Fix: a patched `TGModelProperty.__getattr__` is called, never a `SystemError`.
6. `a2efc4b37`, fix `03b275a08`: `GetRelativePositionInfo` in C. Fix: coordinates read where the body reads them (after the calls that can run Python).
7. `50929b4f9`, fix `0900481bf`: reader contracts and App-surface/store gates deleted. Engine overrides of a reader name are pinned by the class-scan guard (`test_stage3e_class_facts.py`); ProximityCheck never reaches a native reader (GetNearObjects never yields one).
8. Final fix wave (after the whole-branch review): the docs corrected; the held-capture rule stated once (§2.2) and `subsystem_class_for_ct` registered at import; `avoid::read_velocity` / `fire::read_acceleration` read through the owned-read helper (`_enabled` first; a pre-4b gap); a death-family go-live push test; retry-safe interned names (`init_names` at module init); `math.py` registers with no `hasattr` / ImportError guard (a stale or missing host fails its import).

### Deviations from the plan, and why
- `GetMaxCondition` does not read the Property row or the `sensor_detect` ports: the row can be stale after a mirror-off `SetMaxCondition`. It reads the stock property's `_data` bag in C under type-version and instance checks, else calls Python.
- `_velocity` is not a point-or-none field (unset reads 0,0,0; `_velocity_state` is unread), so the brief's unset/state-2 velocity cases are pinned on `_drift_velocity` / `_current_angular_velocity`.
- `SetLifeTime("x")` silently returns (its own try/float/except is unchanged); both behaviours are pinned.
- The `radius_rule` row fact was dropped, including its mirror-off `-1` branch: `GetNearObjects` never yields a `ProximityCheck`, so it was insurance for a ruled-out case. A test pins that invariant instead. `read_radius`/`fast_radius` are rule-free.
- Two more App-internal gates went: `planet.py`'s `near_indices_sized` check and the per-call `class_for_ct` check in `istype` (captured at first use). `ship_forecast` uses `PyObject_TypeCheck`, so it no longer depends on the mirror mode.
- FireScript's native `GetPredictedPosition` runs only for `is_ship_class=1` rows (a class fact); a test pins that a physics-object non-ShipClass target equals the Python path.
- Six test-only `_test_owned_*` fixed entries pin the shared read helper per descriptor kind.

### Deleted
`_READER_BODIES`, `_take_reader_bodies`, `reader_contract`, `object_reads_are_stock` and their counters; `_native_store_ok`, `_select_store_ok`, `_fire_store_ok`, `_decide_store`, `_store_watched`, `_STORE_KEYS`; the C `readers` namespace; `ai_optimized._native_scan_applies`; the startfire surface gate; the App/engine halves of the `_decide_*_surface` functions; the ObjectClass Python-store getter path; the dead `_host_mod is None` fallbacks and `_is_type_of_py`. The `VisitBucket` gtest went with `SetIndex::visit_bucket`. `test_native_ai_ab.py` and the golden fights are unchanged.

### Owed
- Measurement (census + sampler) and the live check launch the game, so they wait for Mark. Mark measures Stages 3+4 as a whole, after 4c/4d and the post-4d full gate; he live-tests at the tip.
- Found gap (pre-existing, for the final wave): `test_stage4a_getter_differential.py::test_stock_scene_objects_agree[motion_branches]` fails after `test_native_motion_driver.py`, `test_native_k3_differential.py` and other integration files in one process (a leftover `ArtificialIntelligence` is reachable). The full gate runs pytest in one process.
- Split `method_getters.cc` (~3260 lines) and fold its duplicated helpers: a pure move at the 4d tip (ruled), every new file `-ffp-contract=off`.
