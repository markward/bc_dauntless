# Stage 7b (config fields) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the 104 mirrored config fields C++-owned (row the only copy), with C read paths in place first so no hot read gets slower.

**Architecture:** Task 1 builds the read path (C base descriptor or per-getter replicas, chosen by its microbenchmark), every new owned kind, the refusal counter and the guards; it converts no engine field. Tasks 2-5 swap declarations group by group and rewrite readers and in-place writers. Task 6 deletes the dead kinds and closes.

**Tech Stack:** Python 3.11, C++ (CPython C API in `native/src/host`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md`. Recon: session scratchpad `s7/recon-next/r-7bc.md` (file:line for every field, writer and reader), `xref.txt` (W/M/R per name).

## Global Constraints

- Rules: session scratchpad `rules-stage7.md` (worktree, no launches, launch-list files are edited but not run, banned git, explicit staging, `git commit -F`, build only `cmake --build build -j 6 --target dauntless _dauntless_host`).
- Commit trailers (exactly): `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` / `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- Branch off the 7e tip; `_nslot` is the int; refs resolve through 7e's native weak table.
- A refused value raises `TypeError` and is counted in `setter_refusals()`. No engine writer may reach one at load (spec §5.3).
- No golden or A/B expectation may move. Appc contract: no gate honouring a Python override.
- Do not change `NativeRefField` or `ShipClass._target_subsystem`: startfire's `stock_descr` checks the exact type (spec §6.8).
- Tasks 2-5 do not edit `native_combat.py`, except Task 5's torpedo section. A kind they lack goes back to Task 1's file, in its own commit, serially.

## Review Focus

1. The C get vs `_get_slow`: stale handle, -2, never set, row-less, a read right after a queued off-main write.
2. Side effects on queued writes: mount order, arriving, part generation, `_children_gen`, the `_max_ready` resize with the written value.
3. A missed in-place mutation: a silent no-op, worse inside `except Exception`.
4. A mod hardpoint value reaching a refusal during ship build.
5. A C++ fast path keyed on `tp_descr_get == NULL` that silently became the generic read.

---

### Task 1: Read path, new kinds, guards (L)

**Files:**
- `native/src/host/owned_descr.cc`: new, plus its CMake entry. The `OwnedDescr` type with a C `tp_descr_get` for scalar / point / ref, falling back to `_get_slow`.
- `host_bindings.cc` gets these bindings:
  - the type's registration;
  - `combat_get_vec` and `combat_get_spheres`;
  - `combat_ids_contains`;
  - the test-only `_bench_getattr` and `_descr_get_is_c`.
- `engine/appc/native_combat.py`:
  - `OwnedField` gets the base and `_get_slow`;
  - `_cannot_hold` counts into `setter_refusals()`, and the validating kinds raise through it;
  - `OwnedRef` gets `lazy=` and keeps its -2 referent in `<name>_keep`;
  - the new kinds of spec §4: `OwnedVecTuple`, `OwnedMountRef`, `OwnedIds`, `OwnedClassDefault`, `OwnedSlotMap` (`_lookup`), `OwnedHullBox`, `OwnedSpheres`, and the `OwnedRefList` `_children_gen` hook.
- `engine/appc/ai.py` `_row_state`: drops `*_unnamed`.
- `tools/bench/owned_read_bench.py`.
- If the rule picks B: `getters_internal.h` / `getters_owned.cc` (`kRef`) instead of `owned_descr.cc`.

**Interfaces:**
- `_h.OwnedDescr`.
- `OwnedField._get_slow(obj)`.
- `native_combat.setter_refusals() -> dict`.
- `_h.combat_ids_contains(h, fid, id) -> bool`.
- `OwnedSlotMap._lookup(obj, slot)`.
- `OwnedIds.contains(obj, id)`.

**Tests (new, non-launch):**
- `tests/unit/test_owned_descr_base.py`:
  - the C get equals `_get_slow` for scalar / point / ref in each state (row, row-less, never set, optional unset, stale, -2);
  - a subclass without `__get__` has the C slot; one with a Python `__get__` keeps it;
  - `NativeField` has no `tp_descr_get`.
- `tests/unit/test_owned_kinds_7b.py`, per new kind on a test-only registered class:
  - a refusal raises, counts, and writes nothing;
  - the read shape;
  - `forget_rows` hand-back and re-registration round trip;
  - an off-main write is queued with its value and side effect;
  - `OwnedClassDefault`'s class read, instance write and `del`;
  - `contains` and `_lookup`;
  - the invariant "no owned name in `__dict__` while the row lives" (OwnedRef -2 included);
  - `_row_state` drops `*_unnamed`.
- `tests/unit/test_mirrored_field_ledger.py`: every non-owned NativeField-family descriptor in `engine.appc` equals an explicit list (138 today). Each later task deletes its rows.
- `tests/unit/test_owned_container_inplace_guard.py`:
  - flags in-place mutator calls and subscript stores on the 7b container names;
  - scope: `engine/appc/{subsystems,weapon_subsystems,ships,nebula,sensor_contacts,bridge_set}.py` and `tests/helpers/`. The blind spots are stated: these names collide with UI and speech classes elsewhere;
  - starts with no names, and Tasks 2-5 add theirs.
- `tests/unit/test_owned_field_guard_cxx.py`: every string literal of an owned name in `native/src/host/*.cc` is in an allowlist with a reason; a new one fails.

**Exactness set:** these existing non-launch tests must pass with no edit. They are spec §3.2's criterion 4:
- `test_owned_field_guard.py`, `test_owned_point_inplace_guard.py`;
- `test_getter_fast_paths.py`, `test_native_owned_points.py`;
- `test_stage4b_row_getters.py`, `test_stage4b_condition_getters.py`, `test_stage3d_owned_conditions.py`;
- `test_c_getters.py`;
- `test_native_configure.py`, `test_native_entries_require_configure.py`;
- `test_ai_node_owned_fields.py`, `test_stage5a_node_getters.py`;
- `test_native_deferred_frees.py`.

**Steps:**
- [ ] Prototype the scalar and ref paths of `OwnedDescr`, plus the bench script. Build. The controller runs the bench once (it boots nothing) and applies spec §3.2's rule. Record the numbers and the choice in the spec Outcome. Commit.
- [ ] Write the failing tests, implement the chosen read path and every kind, then build. Run the new tests, the exactness set and the tree guards. Commit.

### Task 2: Subsystem geometry, visuals and structure, B1 + B2 (31 fields, M)

**Files:**
- `engine/appc/subsystems.py`:
  - declarations `:363-406`;
  - `SetProperty` `:579-700`: the colour gate catches the refusal and counts it;
  - getters `:960-1140`: `GetPositionTG` and the emit-direction body read once;
  - `:1250-1275`: `AddChildSubsystem` makes a whole write.
- `engine/appc/weapon_subsystems.py`:
  - delete the `_damage_radius_factor` copies at `:2470` and `:2717`;
  - `:488` becomes an attribute read;
  - `:1413-1440` reads `_children` once.
- C fixed getters `GetNumChildSubsystems` / `GetChildSubsystem` (`method_getters.cc`, 4b `install_fixed_getter`): the int path in C, any other argument through the Python body.
- `getters_rows.cc` `g_property`: the `kRef` replica. **Ruled (Task 2 review L2):** no `kGeneric`. Ref getters use `kRef` (`g_property` here; `g_cloaking_subsystem` in Task 3) and scalar getters use `kScalar` (`g_radius`, `g_scale`, `g_hidden` in Task 3). This keeps the 4b "the getters run no Python" pin (spec §3.3).
- ~~`hb` startfire / beam glue: only under B.~~ Dropped: A serves them (their `attr()` reads reach the C get).

**Tests (non-launch):**
- New `tests/unit/test_stage7b_subsystem_fields.py`:
  - the 31 fields are owned on every subclass;
  - one `_damage_radius_factor` descriptor for ShipSubsystem, PulseWeapon and TorpedoTube;
  - a malformed property colour keeps the default and counts 1;
  - `_position` and `_property` writes bump the part generation, on and off the main thread;
  - an added child bumps `_children_gen`;
  - the C child getters equal the Python body: in range, out of range, by name, row-less.
- Existing: `test_native_combat_mirror.py`, `test_native_part_slots.py`, `test_stage4b_condition_getters.py` (its `_property` injections rewritten to the setter), `test_fire_sync_native.py` (`:182`), `test_impulse_fractions_fused.py`, `test_native_impulse_fractions.py`, `test_pulse_weapon_fire.py`, the Task 1 guards and the ledger.
- Edit, don't run (launch-tier):
  - `test_native_damage_dispatch.py:427`;
  - `tests/host/test_native_k2_differential.py:338`;
  - every dict access the guard names.

**Steps:**
- [ ] Write the failing tests, implement, build, run the focused tests and tree guards, commit.

### Task 3: Ship mounts and object core, B3 + B4 (21 fields, M)

**Files:**
- `engine/appc/ships.py`:
  - declarations `:62-93`;
  - `__init__` `:203-229`;
  - `_powered_consumers` whole write `:1355-1362`;
  - Pass 3 `:1745-1757` (unchanged, checked).
- `engine/appc/objects.py` `:108-276, 650-760, 955-1062`: setters coerce as the row did.
- `engine/rocks/rock.py:159`.
- `hb` `fast_radius` (~10450-10480) and the avoidance read (~7475): read the Object row's radius and scale through `_nslot`.
- `getters_rows.cc` (`g_radius`, `g_scale`, `g_cloaking_subsystem`) and `getters_rosters.cc` (`g_hidden`): `kScalar` for the scalars, `kRef` for `g_cloaking_subsystem`. No `kGeneric` (ruled at the Task 2 review, spec §3.3).
- ~~Under B only: `c_getters.py` slot kinds and a C `GetSubsystems`.~~ Dropped: A serves them (Q5 ruled A).

**Tests (non-launch):**
- New `tests/unit/test_stage7b_ship_object_fields.py`:
  - a slot identity change pushes the mount order once, a same-object write none;
  - the warp slot pushes `arriving`;
  - the hull box accepts None or the exact shape, refuses anything else (counted), and `del` reads None;
  - `SetHidden(1)` reads True;
  - an int radius through `SetRadius` reads a float;
  - Torpedo stays row-less by design.
- Extend `test_native_near_objects.py`: the row-read `fast_radius` equals `GetRadius` for scale 0, negative, NaN, inf, 1 and 3.
- Existing: `test_stage4b_row_getters.py` (int-radius injections rewritten), `test_native_projectile_geometry.py:329`, `test_native_deferred_frees.py:204`, `test_stage3e_class_facts.py`, `test_c_getters.py`, `test_proximity_skips_torpedoes.py`, `test_native_combat_mirror.py`, the guards and the ledger.

**Steps:**
- [ ] Write the failing tests, implement, build, run the focused tests and tree guards, commit.

### Task 4: Power, sensor, impulse, shield, repair, cloak and weapon config, B5 + B6 (40 fields, L)

**Files:**
- `engine/appc/subsystems.py`:
  - B5 declarations;
  - `TurnOn`/`TurnOff`;
  - `AddProbe` and `probes()`: write only on a change;
  - `IsObjectKnown`: `contains`;
  - `Add`/`RemoveKnownObject`: whole writes; leave no mutation inside the swallow;
  - shield `set_at` at `:2272` and `:2407`;
  - repair queue `:2765, 2951, 3013, 3015, 3499`.
- `engine/appc/weapon_subsystems.py`:
  - B6 declarations;
  - `AddAmmoType` `:1824`: a whole write;
  - `GetAmmoType` / `GetCurrentAmmoType`: `_lookup`;
  - `_max_ready`: the resize uses the written value;
  - SDK-facing int setters coerce with `int()`.
- `engine/appc/sensor_contacts.py:506`, `engine/appc/bridge_set.py:95-130`, `engine/appc/float_range_watcher.py:206,217` (checked).
- `tests/helpers/golden_fight.py:238`: an attribute read.
- ~~`hb` K0 glue: only under B.~~ Dropped: A serves it (Q5 ruled A).

**Tests (non-launch):**
- New `tests/unit/test_stage7b_power_weapon_fields.py`:
  - every §5.4 site is a whole write (the row shows the change);
  - `IsObjectKnown` equals membership;
  - `probes()` does not write when nothing changed;
  - the class defaults (class read, instance override, `del`);
  - an off-main `_max_ready` write resizes both lists to the written length at the drain;
  - `_lookup` equals the dict's `.get`;
  - each SDK int setter takes `2.0` and stores 2.
- Existing: `test_native_k0_mirror.py` (`:236, 240, 374`), `test_native_combat_mirror.py:372-386`, `test_power_consumer_draws.py`, `test_cloak_reserve_depletion.py`, `test_cloak_power_starvation.py`, `test_sensor_probes.py`, `test_sensor_contacts.py`, `test_repair_subsystem.py`, `test_power_repair_subsystems.py`, `test_repair_app_surface.py`, `test_native_start_firing.py:257`, `test_app_torpedo_economy.py`, `test_player_torpedo_type_changed_event.py`, `test_native_k0_override_guard.py`, the guards and the ledger. Grep each one for a mission boot before running it.
- Edit, don't run (launch-tier): `test_native_k2_dispatch.py:1308`, `test_native_combat_weapons_mirror.py:148,172`, `test_native_off_lock_stress.py:318`.

**Steps:**
- [ ] Write the failing tests, implement, build if needed, run the focused tests and tree guards, commit. Two commits (B5, B6) is fine.

### Task 5: Torpedo and MetaNebula, B7 + B8 (12 fields, S-M)

**Files:**
- `engine/appc/projectiles.py:105-275`: declarations; SDK setters coerce.
- `native_combat.py`, torpedo section only (~6880-7300):
  - `OwnedTorpRef` and `OwnedTorpOffset`, which keep an unnameable value (spec §5.1);
  - the B7 floats become `OwnedTorpFloat`;
  - update `_TORP_OWNED` / `_TORP_FIELDS` and `_torp_hand_back`.
- `engine/appc/nebula.py`:
  - `AddNebulaSphere` makes a whole write;
  - `_fbm` / `_seed` are `OwnedVecTuple(3)`;
  - `_damage` is `OwnedOptTuple(2)`;
  - `GetSeed` derives and writes once.
- `engine/appc/nebula_runtime.py`, checked.
- `hb`: a torpedo ref read binding, only if missing.

**Tests (non-launch):**
- New `tests/unit/test_stage7b_torpedo_nebula_fields.py`:
  - the B7 fields are row-owned with and without `_k3_row`;
  - a non-registered `SetTarget` object reads back as itself (SDK-forced);
  - a non-TGPoint3 offset is kept;
  - hand-back on row drop;
  - `GetNebulaSpheres` returns a list equal to the spheres added;
  - `_seed` is None until derived, and `GetSeed() == seed_for(first centre)`;
  - one-argument `SetupDamage` reads `(0.0, 0.0)`.
- Existing: `test_native_combat_k3_mirror.py` (`:400` rewritten), `test_owned_field_guard.py` (`_TORPEDO_OWNED` grows), `test_nebula.py`, `test_nebula_fbm_parity.py`, `test_stage4d_nebula_tracker.py`, `test_nebula_concealment.py`, `test_proximity_skips_torpedoes.py`, `test_app_torpedo_economy.py`, the ledger.
- Edit, don't run (launch-tier): `test_native_k3_dispatch.py`, `tests/integration/test_native_k3_differential.py`.

**Steps:**
- [ ] Write the failing tests, implement, run the focused tests and tree guards, commit.

### Task 6: Close 7b (S)

**Files:**
- `native_combat.py`: delete `MaxReadyField`, `HullBoxField`, `NebulaDamageField`, `NativeSlotMap`, `PartKeyField`, `PartKeyRefField`, `NativeMountRefField`, `WarpSlotField`, `MountSlotField`, `TorpedoField`, `NativeFloatList`, `NativeClassDefault` and the `push_field` / `push_ids` arms nothing calls. Keep `NativeRefField`.
- Trim `audit_mirror`.
- The ledger expects exactly 34.
- Docs:
  - `native_combat` module docstring;
  - programme spec item 7 (7b built);
  - CLAUDE.md "Native combat mirror" row, within budget;
  - the spec Outcome.

**Tests:** the ledger, the guards, `test_native_configure.py`, and every non-launch file that imports a deleted name (grep first).

**Steps:**
- [ ] Implement, run the focused tests and tree guards, commit.

### Parallelism

- Task 1 runs first and alone.
- Task 5 may run beside Task 4 only if neither needs a C++ build (one shared build tree). Their files are disjoint: Task 5 has projectiles, nebula and native_combat's torpedo section; Task 4 has subsystems, weapon_subsystems, sensor_contacts, bridge_set and the golden_fight helper. Each stages explicit paths.
- Tasks 2 and 3 are serial with each other and with any C++ task: `hb` and the getters files are shared.
- Task 6 runs last.

### Final (controller)

1. Whole-branch review.
2. Standing consent (headless golden A/B and launch-tier tests): golden A/B against the 7e tip, zero diff.
3. 7b's own launch-tier tests:
   - `test_native_owned_fields.py`, `test_native_combat_weapons_mirror.py`, `test_native_combat_k2_mirror.py`;
   - `test_native_damage_dispatch.py`, `test_native_k2_dispatch.py`, `test_native_k3_dispatch.py`;
   - `test_native_subsystems_power.py`, `test_native_subsystems_shields.py`, `test_native_subsystems_cloak_repair.py`;
   - `test_native_off_lock_stress.py`;
   - `tests/host/test_native_k2_differential.py`, `tests/host/test_native_beam_feed.py`, `tests/host/test_native_combat_scene_audit.py`;
   - `tests/integration/test_native_k0_differential.py`, `tests/integration/test_native_k3_differential.py`;
   - `test_stage3c_stock_counters.py`, `test_stage3d_stock_counters.py`, `test_stage3e_stock_counters.py` (with `setter_refusals` 0);
   - `test_native_damage_missions.py`, `test_whole_ticks.py`, `test_host_frame_sim.py`, `test_golden_fights.py`.
4. The bench re-run with `--fields` over the real hot names.
5. The census, Release perf, merge gate and Mark's live check wait for the end of stage 7.
