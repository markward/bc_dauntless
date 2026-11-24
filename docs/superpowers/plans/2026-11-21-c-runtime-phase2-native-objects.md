# C runtime phase 2: native objects — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every object family (properties, ObjectClass, subsystems, weapons, projectiles, debris, rocks, ShipClass, AI nodes) becomes a native-first C++ object whose App methods are C, behind a generated per-class method table, with the systems that write their internals moved to C too and the `native_combat.py` bridge deleted.

**Architecture:** A C base type carries each App object's native handle and owns its record; one C declaration per family generates the method table that `install(cls)` reads; behaviour is pinned by contracts recorded before anything moves, and the golden A/B (re-based once on the C RNG) must stay identical at the end. Tracks run in dependency order on one branch that may be broken between tasks.

**Tech Stack:** C++17 (`native/src/host`, `native/src/combat`), CPython 3.11 C API, Python 3.11, pytest, gtest/ctest, `tests/helpers/contract_vectors.py`, `tools/golden_ab.py`.

**Spec:** `docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md` (§5 design, §5.5 rulings, §6 RNG, §8 consents, **§10 plan-time decisions bind and override §5.3's numbering**). Recon appendices with every file:line, inventory and test list: `docs/superpowers/plans/2026-11-21-c-runtime-phase2-recon/` — `r0-machinery.md` (base, method table, properties, RNG, recording), `r1-object-ship.md` (ObjectClass family, ShipClass, non-family subclasses, RockClass), `r2-subsystems-weapons.md` (subsystems, weapons, projectiles, debris, damage, §7 deletions), `r3-ai.md` (AI nodes), `r4-travel-sweep.md` + `r4-sweep-rows.txt` (travel, articulation, helm, the outside-writers sweep: every row is assigned to a track). **Each task's inventory IS the matching recon section; the implementer reads it first.**

## Global Constraints

- Branch `ws/native-objects`, worktree `.claude/worktrees/native-app-stage0`; the branch MAY be broken between tasks; everything must work at the END (Mark 2026-11-21). No dual Python/C scaffolding: delete the Python path, write the native one.
- Like-for-like: no stock behaviour change except the one RNG re-sequence (Task 4). SDK surface identical: names, signatures, return types, `is` identity, event order.
- Anti-goals (spec §3): no new descriptor kind, no per-field binding, no Python accessor layer over native fields, no Python copy of moved logic left in `engine/` (a frozen oracle may live in `tests/helpers/` while a differential needs it).
- SDK-forced Python stays and is called out to: SDK scripts, handlers, AI script instances, conditions, preprocessors, EvalFuncs, death scripts, projectile modules, mission change, TGSequence / action chains. Synchronous SDK posts inside a native walk stop the walk and call out (spec §10).
- A patch or subclass override of an App method changes Python callers only; native code calls the C function (programme spec §3.2).
- Threading rules from Stage 11+12 hold: `gil_guard.h` / `NoPythonScope` / `released_compute`; off-main writes queued or refused per AB-2; the combat library (`native/src/combat`) never includes Python.
- Contracts: new vectors use `tests/helpers/contract_vectors.py` (`DAUNTLESS_CONTRACT_RECORD`), gzip, compared on text, each recorder shown to catch a planted mutation (cp-backed, diff-proved restore) before its fixture is committed. A recorded vector moves ONLY under spec §10's consent (the Task 4 RNG commit; representation-only vectors retired with a named behaviour replacement); any other move is BLOCKED and goes to Mark.
- Build only `cmake --build build -j 6` in this worktree; never reconfigure or change BUILD_TYPE (Debug). Release trees for A/B: `perf-s6-fix` (base) and `perf-s910-tip` (tip), detached, `-j 6`.
- Tests: focused files by literal path only (never a directory, never an empty list) plus `tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`; never `uv run --active`; implementers never run either gate (the controller runs the full gate, consented).
- Git: commit with `git commit -F <file>`, explicit pathspecs; trailers `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`. Banned: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Never commit `.superpowers/`.
- Never launch the game interactively; headless launches are the consented A/B and launch tier (controller).
- Docs: each task updates the CLAUDE.md rows and `docs/reference/engine/` pages naming what it moves or deletes (CLAUDE.md row budget enforced by `tests/docs`).

## Review Focus

1. A stale SDK reference to a deleted or dead object (a ship removed from its set, a retired AI tree, a property after `ClearLocalTemplates`) must keep answering as today (`IsDead()`, `GetName()`), never crash: Task 5 adds `test_stale_shadow_answers_after_free`.
2. Reference cycles through SDK script instances (node → instance → `pCodeAI` → node) and property templates held only by the manager must be collected after a mission swap: Task 5 adds `test_cycle_through_python_slot_is_collected` and keeps `test_ships_freed_on_mission_swap`, `test_ai_tree_teardown_collect`, `test_gc_refreeze_ai_trees` green at END.
3. A mod hardpoint calling an unknown `SetFoo(...)` / indexed `SetGlowRegionShape(i, v)` and reading it back must behave exactly as the catch-all does today: Task 7's P-d contract covers it.
4. An SDK handler that, mid-walk, removes the object the walk is on (ET_TORPEDO_ENTERED_SET handler deletes the torpedo; ET_IN_SYSTEM_WARP handler retargets the ship) must not touch freed memory: Tasks 11 and 15 add a re-entrancy case to their stop-and-callout tests.
5. A test or mod that monkeypatches an App method on a class must still see Python callers use the patch while native stages ignore it: Task 6 adds `test_patched_method_reaches_python_callers_only`.

---

## Track 0 — recording, RNG, machinery, properties

### Task 1: State probe for the golden harness and oracles

**Files:** Create `tests/helpers/state_probe.py`; Modify `tests/helpers/golden_fight.py` (:153-250 private reads), `tests/helpers/motion_fight.py` (:98-116), the oracles' private reads named in r2 risk 1 and r4 risk 2; Test `tests/unit/test_state_probe.py`.

**Interfaces:** Produces `state_probe.read(obj, name: str) -> object` and `state_probe.REGISTRY: dict[str, Callable]` — the single place later tasks repoint when a field moves (each track updates its entries in the same task that moves the field).

- [ ] Step 1: `test_state_probe.py`: for every name the golden harness and motion recorder read today, `read(obj, name)` equals the old private read on a stock scene (`k1_fight` world).
- [ ] Step 2: repoint `golden_fight.py` / `motion_fight.py` / oracles to the probe; controller runs golden A/B base phase-1 tip `c4eaf874d` vs this commit: 11/11 identical.
- [ ] Step 3: commit `test(probe): one state probe for the golden harness and oracles`.

### Task 2: Record contracts for Tracks 0-3

**Files:** Create recorders/scenes under `tests/helpers/` and fixtures under `tests/fixtures/` named `p2_<name>_vectors.json.gz`; Test `tests/unit/test_p2_contracts_a.py` (replay).

**Interfaces:** Produces fixtures `p2_property_surface` (r0 F P-a), `p2_property_rows` (P-c), `p2_property_bag` (P-d), `p2_setup_properties` (P-b: every subsystem after SetupProperties, per stock ship), `p2_subsystem_surface`, `p2_weapon_surface`, `p2_k0_per_weapon`, `p2_launch_trace` (Create → set join → ET_TORPEDO_ENTERED_SET handlers → sound → ET_TORPEDO_FIRED order), `p2_splash`, `p2_hull_breakup`, `p2_rocks` (breakup/death, rock flag behaviours SetAI/ClearAI/SetAngularVelocity), `p2_chunk_impact` (HIT_PRESENT + ET_WEAPON_HIT for a struck chunk), `p2_collision_behaviour` (the behaviour the retired ASK fake-shield cases stood for, without a planted shield) — content per r0 §F and r2 "Recording plan".

- [ ] Step 1: write each recorder; record; replay test passes.
- [ ] Step 2: for each recorder, plant one mutation in the code it pins (cp-backed), show the replay fails, restore (diff-proved).
- [ ] Step 3: commit `test(contracts): record phase 2 contracts for properties, subsystems, weapons, damage`.

### Task 3: Record contracts for Tracks 4-6

**Files:** as Task 2; Test `tests/unit/test_p2_contracts_b.py`.

**Interfaces:** Produces `p2_ship_motion_api` (SetImpulse/SetSpeed/TurnToward*/TurnDirectionsToDirections: returned ETAs, setpoints, per-tick poses), `p2_warp_path` (T6-P), `p2_warp_flight` (T6-F, incl. event order), `p2_dash` (T6-D), `p2_helm` (T6-H, per-frame `_player_dt`), `p2_articulation_queries` (T6-A), `p2_nebula_sensor` (T6-N), `p2_tunnel_pose` (T6-W), `p2_ai_node_behaviour` (replaces `ai_row_init_vectors`: activation edges, statuses, external functions, handlers — behaviour, not `__dict__`), `p2_group_membership` (single-group delivery; multi-group in creation order recorded AFTER Task 8 as the new rule — this file covers single-group only), `p2_set_doors_behaviour` (replaces the `__class__`-swap ops of `set_doors_vectors`), `p2_small_systems` (sensor contact manager known set, shuttle legs, `sim_restore` ammo, rock promotion, radiation shields). Content per r1 §Task 0 candidates, r3 recording section, r4 T6-* list.

- [ ] Steps as Task 2 (record, mutation-prove, commit `test(contracts): record phase 2 contracts for motion, travel, AI and the small systems`).

### Task 4: One C random generator

**Files:** Create `native/src/host/game_rng.{h,cc}`; Modify `App.py` `_SystemWrapper` (:1021-1050), `engine/appc/presentation_rng.py` (scope depth to C), every draw in r0 §D.2 (`death_cascade.py`, `objects.py` GetRandomPointOnModel/RandomOrientation, `debris_chunk.py` spawn, `aitree.cc` random_draw, `host_bindings.cc` FireScript pick), the 16 `_rng.getstate()` test sites (r0 §D.3), `tests/helpers/death_schedule_diff.py` (digest on the C state; recorder rebuilt), the consented fixtures; Test `tests/unit/test_game_rng.py`.

**Interfaces:** Produces `_h.rng_randrange(n: int) -> int`, `_h.rng_seed(seed: int) -> None`, `_h.rng_state() -> bytes`, `_h.rng_setstate(b: bytes) -> None`, `_h.rng_uniform(a, b) -> float`, `_h.rng_gauss(mu, sigma) -> float`, `_h.rng_choice_index(n) -> int`; C++ `dauntless::rng::Stream& game_stream()`; `presentation_rng.scope()` writes the C depth.

- [ ] Step 1: `test_game_rng.py`: for seeds {0, 1, 12345, 2**40+7} and n in {1, 2, 7, 100, 2**31+3}, 1000 `GetRandomNumber(n)` draws equal `random.Random(seed).randrange(n)`; `n<=0` → 0; float n truncates as today; in P scope the answer comes from P.
- [ ] Step 2: implement (CPython MT19937 + `init_by_array` seeding + `_randbelow` + `randrange`/`uniform`/`gauss`/`choice` as 3.11); every draw in r0 §D.2 joins the stream in THIS commit.
- [ ] Step 3: re-record the consented fixtures (spec §10) and list each in the ledger; controller re-bases golden A/B to this commit.
- [ ] Step 4: commit `feat(rng): one C game generator behind GetRandomNumber; every moving draw joins it`.

### Task 5: Native base type, widened handle, lifetime

**Files:** Create `native/src/host/native_base.{h,cc}`; Modify `native/src/combat/include/dauntless/combat/mirror.h:28-55` (handle: kind field widened), `mirror.cc`, `combat_write_apply.h` rowobj, every `nslot_name()` / `_nslot` reader (r0 A.1), `engine/core/ids.py:293` (TGObject derives the base), `engine/appc/properties.py:8` (TGModelProperty derives TGObject), `engine/appc/native_combat.py` registration/token code, `tests/conftest.py:1113-1135`; Delete `RowToken` (`host_bindings.cc:9497-9670`); Test `tests/unit/test_native_base_lifetime.py`.

**Interfaces:** Produces `_h.NativeBase` (C type: handle, `__dict__`, `__weakref__`, GC traverse of the dict); C++ `native_base::handle_of(PyObject*) -> int64`, `native_base::shadow_of(int64) -> PyObject* (borrowed, null if freed)`; kinds enum extended with `Torpedo, Chunk` and the per-kind subsystem/property kinds the later tasks name.

- [ ] Step 1: tests `test_canonical_shadow_returned_by_c`, `test_stale_shadow_answers_after_free`, `test_cycle_through_python_slot_is_collected`, `test_free_deferred_to_drain`, `test_no_nslot_or_nrow_left` (AST over engine/), plus existing `test_ships_freed_on_mission_swap`, `test_native_row_cost_census.py` updated to the new census.
- [ ] Step 2: implement; every row-owning class works on the base.
- [ ] Step 3: run the touched tests and the mirror/row tests named in r0 C.7; commit `feat(native): a C base type owns each App object's native record`.

### Task 6: Generated method tables

**Files:** Create `native/src/host/method_table.{h,cc}` and one `native/src/host/methods/<family>.def` X-macro per family (`object`, `property`, `subsystem`, `weapon`, `projectile`, `ship`, `ai`, `set`, `event`, `timer`, `time_slice`, `particle`, `debris`); Modify `engine/appc/c_getters.py` (install from `_h.method_table(cls_name)`; the Python tables go), `method_getters.cc` (kFixed folded into the `.def`s), `engine/core/app_surface.py` (a C method counts as real); Test `tests/unit/test_method_table.py`.

**Interfaces:** Produces `_h.method_table(class_name: str) -> tuple[tuple[str, int], ...]` (name, fixed id) and the `.def` entry form `METHOD(Class, Name, c_function, flags)`; every later task adds its methods only through its family's `.def`.

- [ ] Step 1: tests: the 136 existing entries resolve identically; `test_method_table_matches_surface` (every entry's name is in `surface_of(cls)` or the `.def` marks it `ENGINE` with a removal track — must be empty at END); `test_patched_method_reaches_python_callers_only`; `test_subclass_method_wins`.
- [ ] Step 2: implement; commit `feat(native): per-family method tables generated from one C declaration`.

### Task 7: Properties native (the proof family)

**Files:** Create `native/src/host/properties_native.{h,cc}`, `methods/property.def`; Modify `engine/appc/properties.py` (29 classes → shadows; manager and set stay as owning Python containers), `native/src/combat` PropertyRow readers (10 sites, r0 C.4) to read native property objects, `getters_rows.cc:541-700` (GetMaxCondition gate), `subsystems.py:589-724` reads, `subsystem_glow.py:388`, `light_emitters.py:131`, `hardpoint_override_writer.py:143`; Delete `push_property` and the Property row push (`native_combat.py:7730-7956`); Test the P-a..P-d replays.

**Interfaces:** Produces native property kinds per class with typed members for every BC-surface setter (typed and the 46 bag names) and the C catch-all for indexed/unknown names (values in an instance-dict mapping, spec §10); `read_indexed_setter_args(prop, name)` keeps its signature (C-backed).

- [ ] Step 1: P-a..P-d replay (Task 2) is the RED/GREEN contract; plus the behaviour tests in r0 C.7 "keep" list unchanged; rewrite the `_data`-reading tests to the surface.
- [ ] Step 2: implement; commit `feat(properties): property templates are native objects`.

## Track 1 — ObjectClass family

### Task 8: ObjectClass, PhysicsObjectClass, DamageableObject, ObjectGroup, ids

**Files:** `methods/object.def`, `native/src/host/objects_native.{h,cc}`; Modify `engine/appc/objects.py`, `engine/core/ids.py`, the outside writers in `r4-sweep-rows.txt` assigned T1 (`characters.py`, `App.py` GridClass, `placement.py`, `lights` `_hidden`/`_targetable`/`_containing_set`); the r1 Track 1 test list.

**Interfaces:** Produces C methods for every App method in r1's Track 1 inventory (names, flags, event-posting setters via the callout helper, deletion bookkeeping, `RandomOrientation`, `GetRandomPointOnModel` on the C stream); the 24 non-family subclasses (r1) get the native ObjectClass part with members; ObjectGroup membership delivery in creation order.

- [ ] Step 1: replays `p2_group_membership`, `set_doors` behaviour vectors, `p2_*` that touch objects; record the multi-group creation-order contract now (`p2_group_membership_multi`).
- [ ] Step 2: implement; delete the family's descriptors and Object mirror field ids; update `state_probe`; commit `feat(objects): the ObjectClass family is native`.

## Track 2 — subsystems

### Task 9: Subsystem state, SetProperty, App surface

**Files:** `methods/subsystem.def`, `native/src/host/subsystems_native.{h,cc}`; Modify `engine/appc/subsystems.py`, `native_subsystems.py`, `subsystem_types.py`, `native/src/combat` `subsystem_step.cc` and SubsystemRow (`mirror.h:832`) → per-kind classes (power, shields, sensors, engines, repair, cloak, tractors); `objects.write_condition:943`; Delete the condition-setter fallbacks (`subsystems.py:845-856,890-894`, `_condition_changed`) and native_combat `_set_condition_py` / `_damage_system_py` / reasons `class`, `reentrant`, `by_design` (r2 §7).

- [ ] Step 1: replays `p2_subsystem_surface`, `p2_setup_properties` (subsystem half), `p2_property_rows`; existing subsystem-stage tests.
- [ ] Step 2: implement; commit `feat(subsystems): subsystems are native per-kind objects`.

### Task 10: Subsystem deliveries, repair, cascade, defensive cloak, tractor

**Files:** `subsystem_cascade.py`, `defensive_cloak.py`, `tractor.py`, `effect_queue.py` (the 25 `_DELIVER` kinds calling subsystem privates, r2), repair queue; Test replays of the deliveries' contracts + `damage_queue_vectors`.

- [ ] Steps: replay RED/GREEN, implement, commit `feat(subsystems): deliveries, repair and cascade in C`.

## Track 3 — weapons, projectiles, debris, rocks, damage, SetupProperties

### Task 11: Weapons and torpedoes

**Files:** `methods/weapon.def`, `methods/projectile.def`, `native/src/host/weapons_native.{h,cc}`; Modify `weapon_subsystems.py` (114 App methods; `UpdateCharge` = the C K0 step after `tests/helpers/oracle_k0.py` takes frozen copies of `:904,:2592,:2646`), `weapon_config.py`, `projectiles.py` (Torpedo native kind; launch path stop-and-callout; registry and set join), `torpedo_scan.py`; Test replays `p2_weapon_surface`, `p2_k0_per_weapon`, `p2_launch_trace` + re-entrancy case (handler deletes the torpedo mid-launch), K1-K4 vectors.

- [ ] Steps: freeze oracle copies first; replay; implement; commit `feat(weapons): weapons and torpedoes are native`.

### Task 12: Debris, damage and death, rocks

**Files:** `debris_chunk.py` + `debris_chunks.cc` (ownership flips to shadow-owns-native), `combat.py` (`_apply_hit:653-938` deleted; the native damage entry handles a chunk target first), `ShieldSubsystem.ApplyDamage` (deleted with it), `collision_stops.cc:478`, `death_cascade.py`, `ship_death.py`, `splash_damage.py`, `hull_breakup.py`, `internal_blast.py`, `warp_core_breach.py`, `part_severance.py`, `visible_damage.py`, `engine/rocks/{rock,death,breakup}.py` (RockClass shadow and `__class__` swap gone; rock flag set in SetupProperties; its SetAI/ClearAI/SetAngularVelocity behaviour in C; crc32 private generators → C private generators, same seeding); the ~25 `isinstance(..., RockClass)` sites (r1) read the flag.

- [ ] Steps: replay `p2_splash`, `p2_hull_breakup`, `p2_rocks`, `p2_chunk_impact`, `death_schedule_vectors` (Task 4 re-record), `debris_ghost_vectors`; implement; commit `feat(damage): debris, death, breakup and rocks are native`.

### Task 13: SetupProperties and ShipClass's non-motion surface

**Files:** `methods/ship.def`, `native/src/host/ships_native.{h,cc}`; Modify `ships.py` (SetupProperties `:1518-1906`, SetTarget and targets, SetAI/ClearAI, death surface, names/identity, display names, player); r1's Track 2 non-motion inventory.

- [ ] Steps: replay `p2_setup_properties`, `subsystem_match_vectors`, `ai_walk_vectors` SDK-script scenes; implement; commit `feat(ships): SetupProperties and the ship surface in C`.

**CHECKPOINT A** (controller): build, golden A/B vs the Task 4 base, every vector replays, the focused launch files for Tracks 0-3, one interleaved Release perf pair vs phase-1 tip (spec §5.4 bar). **CHECKPOINT B** after Task 16 and **CHECKPOINT C** after Task 19: the same.

## Track 4 — ship motion, travel, articulation, helm

### Task 14: Ship motion API and the helm law

**Files:** `ships.py` motion methods (`_frame_rotation`, `_turn_rotation`, `_steer_turn_goal`, `_begin_turn_goal`, SetImpulse/SetSpeed/TurnToward*/TurnDirectionsToDirections) → C on kernel M (`motion_step.cc:29-367`; a steer entry returning primary and roll angles for the ETA); `ship_motion.py` → `tests/helpers/ship_motion_oracle.py` frozen (and `oracle_motion.py:192` takes its own frozen `_steer_turn_goal`); `host_loop.py` `_PlayerControl` (:2318-2862) integrates through the C law (key reading stays host-loop); Test replays `p2_ship_motion_api`, `p2_helm`, the motion differential.

- [ ] Steps: freeze oracle copies; replay; implement; commit `feat(motion): ship turns and the helm run on kernel M's C law`.

### Task 15: In-system warp flight, path planner, dash, warp states

**Files:** `warp_flight.py`, `engine/systems/warp_path.py` (bit-exact port), `dash.py`, `dash_helm.py`, `warp_state.py`, `warp_in_*.py`, `warp.py` ship-state logic (SDK sequences, handler chains and mission change stay Python), `warp_gates.py`, `warp_button.py`; `native_motion.py:287` (kernel M stops calling Python for WARP_ROW; ET_IN_SYSTEM_WARP via stop-and-callout); Test replays `p2_warp_path`, `p2_warp_flight` (+ re-entrancy: handler retargets the ship), `p2_dash`, `p2_tunnel_pose`, golden `motion_branches`.

- [ ] Steps: replay; implement; commit `feat(travel): in-system warp, the dash and warp states in C`.

### Task 16: Articulation and nebula sensor fields

**Files:** `articulation.py`, `articulated_part.py`, `part_pose.py`, `physical_parents.py` (a per-leaf attribution table pushed at realize from `host_io.model_nearest_part`; C reads it), `nebula_runtime.py` (`_nebula_sensor_*` save/restore in C); Test replays `p2_articulation_queries`, `p2_nebula_sensor`.

- [ ] Steps: replay; implement; commit `feat(articulation): articulation queries and nebula sensor state in C`.

## Track 5 — AI nodes

### Task 17: AI containers and conditions

**Files:** `methods/ai.def`, `native/src/host/ai_native_objects.{h,cc}`; Modify `engine/appc/ai.py` (32 Owned fields + `_untried`, `_external_functions`, `_handlers`, BuilderAI lists, `_paused`, `_name` → members, r3; the 5 `OwnedKept*` → Python-object slots in `__dict__`), `aitree.cc:3363-4240` bridge ops (descriptor-only ops deleted, r3), `ai_teardown.py`, `ai_driver.py` (`_ensure_select_target_initialized`, `fire_ai_done` → C), `ai_row_init.cc`; implement `ConditionScript.GetConditionScript` and `PlainAI.SetScriptInstance` (spec §10); outside readers `shuttle_service.py:1580`, `orbit_altitude.py:60`, `ai_inspector_model.py` (dev); Test replays `ai_walk_vectors` (Task 4 state), `ai_sdk_scripts` vectors, `p2_ai_node_behaviour`; new `test_defend_get_condition_script`.

- [ ] Steps: replay; implement; commit `feat(ai): AI nodes and conditions are native`.

### Task 18: Preprocessor objects

**Files:** `ai_optimized.py` (`GetTargetRating`, `TestCourseOverride` wrappers → C callables as `make_fire_update`), `ai_sensor_gate.py`, `ai_native.py` (the stock-identity gate stays: SDK-forced); Test `test_native_ai_ab.py`, the preprocessor tests.

- [ ] Steps: replay; implement; commit `feat(ai): stock preprocessor wrappers are C callables`.

## Track 6 — the pulled-in small systems

### Task 19: Sensor contact manager, shuttles, QB restore, rock promotion, radiation

**Files:** `engine/appc/sensor_contacts.py` (the manager and its known-set writes; `perception.py` verdicts it calls), `engine/systems/shuttle_service.py` (state machine; SDK AI script calls at leg start stay callouts), `engine/quickbattle/sim_restore.py:128`, `engine/rocks/promotion.py`, `engine/appc/radiation.py` (driver + `SetCurrentShields`); Test replay `p2_small_systems` and their existing tests.

**Note (found while doing this task):** nothing in `sim_restore.py` moves here. Its one call into a moved family, `kind.SetAvailable(value)` (`:135` today), already reached the C `ammo::set_available` (`methods/weapon.def:412`) since Task 11; `apply_condition` stays a Python caller, pinned by `tests/unit/test_sim_restore_condition.py`. The `SetCurrentShields` above is the radiation driver's (the radiation part of this task), not the Quick Battle restore's.

- [ ] Steps: replay; implement; commit `feat: sensor contacts, shuttles, QB restore, rock promotion and radiation in C`.

## Track 7 — bridge deletion

### Task 20: Delete the bridge and the §5.5 paths

**Files:** `engine/appc/native_combat.py` (descriptor machinery, row plans, registration, pushes, off-main queue, audit, generic `combat_get_*` / `combat_set_*`; stage drivers reduced to single native calls), `engine/appc/collisions.py` fallback + `native_collisions.py:224-236` + `_ask:263` + `collision_stops.cc:589` + the 6 `ask()` sites in `collision_step.cc` (→ counted refusal), `owned_descr.cc`, the mirror field-id tables for moved families; keep `scenery_contact.py`'s helpers (spec §10); Test `tests/unit/test_p2_exit.py`: no `Owned*`/`NativeField` class left in engine/, no `combat_get_`/`combat_set_` binding, `sensor_detection.counts()["python_rowless"] == 0` across a stock fight, `test_method_table_matches_surface` has no `ENGINE` entry left.

- [ ] Steps: exit test RED; delete; run every vector replay and the launch files; commit `refactor: delete the native_combat bridge layer`.

### Task 21: Docs and records

**Files:** CLAUDE.md rows (Native combat mirror, Owned fields, Native ship motion, Native AI tree engine, Native stock preprocessors, Rock class, In-system warp, Beam blocking, Layered hull damage, Sensor tiers as touched), `docs/reference/engine/` pages naming moved code, `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` status line, the phase 2 spec's outcome section.

- [ ] Steps: update; `tests/docs` green; commit `docs: phase 2 outcome`.

**END** (controller): build Debug + Release trees, golden A/B identical vs the Task 4 base, every vector replays, the launch tier, full gate (regenerate tier lists if tests moved), merge gate once, Release perf pair vs phase-1 tip (spec §5.4 bar), then Mark's live check + py-spy (phase 1 and 2 together), then the merge on his go.
