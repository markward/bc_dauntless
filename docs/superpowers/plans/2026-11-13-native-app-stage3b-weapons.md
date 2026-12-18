# Native App layer Stage 3b: weapons owned by C++, no Python mid-kernel — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The weapon kernels (K0 charging, K1 fire control, K2 beams, K3 torpedoes, K4 eligibility) run start to finish with no Python call and no weapon `__dict__` write. Every weapon field they write is owned by C++. `DAUNTLESS_NATIVE_COMBAT=0` and weapon sleep are gone, and the Python copies survive only as test oracles.

**Architecture:** This happens in four moves, in order:
1. **Refusals (Tasks 1-4).** Every mid-kernel hand-back becomes a counted refusal with a do-nothing outcome, or a native answer. Python overrides get no gate (the Appc contract). This follows the `k1_no_fire` pattern.
2. **Switch, oracles and sleep (Tasks 5-6).** The Python walks move to `tests/helpers/` as frozen oracles. The switch and weapon sleep are deleted.
3. **Ownership (Tasks 7-8).** 3a's `OwnedField` family gains refs, ref lists and offsets. The weapon fields become owned, and the weapon write-back is deleted. The applier survives for damage writes only.
4. **Guard and docs (Task 9).**

**Tech Stack:**
- C++17 combat lib (`native/src/combat/`).
- pybind11 plus raw METH_FASTCALL bindings (`native/src/host/host_bindings.cc`).
- Python 3.11.
- pytest, and gtest via `ctest -R combat_`.

**Spec:** `docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md`, approved by Mark 2026-11-13. Pattern: `docs/superpowers/specs/2026-11-13-native-app-stage3a-power-shields-design.md`. Programme: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §4 item 3.

## Global Constraints

**Where to work, and git**
- Work in worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage3b-weapons`, which builds on 3a's tip 40168cc02. Never touch the main checkout. Never commit to main.
- ⛔ Banned git commands: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`.
- Stage explicit paths only. Commit with `git commit -F <file>`. End every commit message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- To change a file temporarily (to prove a test fails): back it up with `cp`, restore it with `cp`, then `diff` to prove the restore is byte-identical.

**Build**
- Build with `cmake --build build -j 6 --target dauntless _dauntless_host`. Add the combat gtest target when C++ tests change.
- **Never a bare `-j`. Never reconfigure cmake or change BUILD_TYPE.**

**Tests**
- Run only the focused files a task names, plus the tree guards: `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`.
- **No whole suites (`tests`, `tests/unit`, ...) and no gate scripts.** Never run pytest with an empty file list. Never `uv run --active`.

**Launches and goldens**
- **Never launch the game, headless included.** The live check, the headless stock fight, the A/B and measurements belong to Task 10, with Mark.
- **Ask Mark before re-recording any golden or A/B expectation.** If a recorded expectation changes, stop and report BLOCKED with the diff.

**Rules for the code**
- **The Appc contract** (Mark, 2026-11-13): the original Appc is what we abide by. A Python override or patch of an engine method was never seen by BC's engine. Never add a gate or fallback to honour one.
- **The refusal rule** (spec §4.1): a case a kernel cannot decide is a **counted refusal** with a **stated native outcome**, logged once per reason through `_log_once`, as `_k1_no_fire` is. It never hands work to Python. Counters are renamed `*_refusals`:
  - `k0_python_reasons` becomes `k0_refusals`;
  - `k2_ask_queries` and `k2_python_reasons` become `k2_refusals`;
  - `k3_asks` and `k3_python_reasons` become `k3_refusals`;
  - `k4_python_reasons` becomes `k4_refusals`.

  The profiler report's readers of these keys change in the same task.
- **Refusal granularity** (plan ruling, our design; spec §4.6's principle): a refusal applies to the smallest unit that names its cause, whether a weapon, a bank, a ship or a torpedo. It never applies to a whole step. This also covers K3 `begin`'s whole-step reasons (`table`, `unrepresentable`, `stale_ref`, `torpedo_xform`, `ship_cache`):
  - a torpedo the kernel cannot represent is not stepped this tick (counted);
  - a cause that names a ship leaves that ship out of the scan (counted).
- Label every constraint you write into code comments or docs as **SDK-forced**, **our design**, or **platform**.

**Plan correction to spec §5** (SDK-forced, found in recon)
- `EnergyWeapon.UpdateCharge`, `PhaserBank.UpdateCharge` and `TorpedoTube.ReloadTorpedo` are bound in the SDK's `App.py` (lines 6440, 6510, 6029). They are Appc surface, and `ReloadTorpedo` also has an engine caller (`weapon_subsystems.py:1881`). So both **stay on the weapon classes**: the per-tick walk stops calling them, and the oracle calls them.
- Only `TorpedoTube.UpdateReload` (not in `App.py`) moves to the oracle.

**The owned weapon fields** (spec §3.1; Task 8 re-derives the list from the kernels' write logs and adds any it missed):

| Class | Fields |
|---|---|
| `_EnergyWeaponFireMixin` (PhaserBank, PulseWeapon, TractorBeam) | `_charge_level`, `_beam_on_countdown`, `_depleted`, `_firing`, `_dwell` |
| `Weapon` and `WeaponSystem` leaves | `_fire_timer`, `_target`, `_target_offset` |
| PulseWeapon | `_cooldown_remaining`, its charge watcher's value |
| TorpedoTube | `_reload_timers`, `_reload_advanced_at`, `_num_ready`, `_last_fire_time` |
| TorpedoSystem | `_last_system_fire_time` |
| TorpedoAmmoType | `_available` |
| WeaponSystem | `_target_list`, `_held_target`, `_held_offset`, `_fire_held`, `_force_update`, `_group_fire_mode`, `_last_weapon_idx`, `_last_group_fired` |
| TractorBeamSystem | `_next_emitter_index`, `_was_firing`, `_engage_state` |

## Review Focus

1. **A script changes a tube's capacity mid-fight** (`SetMaxReady`): the slot lists resize in the setter, the kernel never meets a mismatched list, and the `slot_heal` refusal stays 0. Pinned in Task 7.
2. **A target the mirror cannot name** (a script-made object with no row, set by `SetTarget` or added to the target list): `GetTarget`, `IsInTargetList` and `GetNumTargets` return the same objects as before 3b. Pinned in Task 7.
3. **A planet as a script-set phaser target**: K2 answers "dead" natively, so the bank stops as K1 rules, with no Python ask and no refusal counted. Pinned in Task 3.
4. **A torpedo whose target is in another region set of the same system**: it homes and hits as before. Hit resolution uses the view offset sent for every scan set, and `guide` reads the target's row. Pinned in Task 4.
5. **One ship the step scan cannot represent**, in a scene with other torpedoes in flight: the other torpedoes still step and hit, and only that ship is left out (counted). Pinned in Task 4.

---

### Task 1: Pin today's stock refusal counts at zero

**Files:**
- Create: `tests/integration/test_weapon_kernel_refusals.py`
- Read only: `tests/helpers/{k0_fight,k1_fight,k3_fight,posed_fight,golden_fight}.py`, `engine/appc/native_combat.py:counts` (456)

**Interfaces:**
- Produces: `assert_no_handbacks(c: dict) -> None` in the new test file. It checks the hand-back counters of `native_combat.counts()`. Tasks 2-4 rename the keys it reads to `*_refusals`.

- [ ] **Step 1: Write the test.** Run each existing stock fight helper scene, then assert every hand-back counter is 0:
  - K0: `k0_python_reasons`.
  - K2: `k2_python_reasons`, `k2_ask_queries` (all eight queries, `blocker` included), CONTACT records, `k2_python_step_reasons` except `off`.
  - K3: `k3_asks`, `k3_python_reasons`.
  - K4: `k4_python_reasons`.

  Also include one scene where a stock ship sits on a phaser's line between firer and target, so the blocker path runs. Reuse the beam-blocking scene behind the `beam_scene` golden if a helper builds it; otherwise build one from stock ships with the existing fight helpers.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_weapon_kernel_refusals.py -q`. Expected: PASS. **If any counter is non-zero (above all `blocker`), stop: BLOCKED, with the scene and the counts, for Mark** (spec §6).
- [ ] **Step 3: Commit** `test(native-combat): stock fights reach no weapon-kernel hand-back`.

### Task 2: K0, refusals instead of RUN_PYTHON

**Files:**
- Modify: `native/src/combat/include/dauntless/combat/k0_charging.h` (`K0Kind` 134, `K0Reason` 168) and `native/src/combat/src/k0_charging.cc`
- Modify: `native/src/host/host_bindings.cc` (the `combat_k0_*` bindings)
- Modify: `engine/appc/native_combat.py` (`_K0_STEP_REASONS` 5901, `k0_weapons` 5921, `_k0_weapon`, `_k0_ship_python`, `run_k0`, `_run_k0` 5994, `counts`)
- Modify: `native/tests/combat/` K0 tests; `tests/unit/test_native_k0_dispatch.py`, `test_native_k0_mirror.py`, `test_native_k0_patches_not_honoured.py`, `test_native_k0_override_guard.py`
- Test: `tests/unit/test_native_k0_refusals.py` (create)

**Interfaces:**
- Produces:
  - `K0Kind::RUN_PYTHON` deleted. The K0 session returns only DONE.
  - `K0Reason::Override` and `K0Reason::Audit` deleted. The other nine reasons become refusals, with this outcome: the weapon (or the ship, for a ship-level reason) is not charged or reloaded this tick.
  - `counts()["k0_refusals"]` is `{reason: n}`.
  - `_K0_STEP_REASONS` becomes `("off",)`: `nested` and `audit` are deleted, and `off` goes in Task 6.
  - `_k0_weapon` and `_k0_ship_python` are deleted.

- [ ] **Step 1: Write the failing tests:**

```python
def test_row_less_weapon_is_refused_not_stepped_in_python(): ...
    # a bank whose row was dropped: after k0_weapons, its charge is unchanged,
    # k0_refusals["no_row"] == 1, and a spy on UpdateCharge saw no call
def test_other_weapons_still_charge_beside_a_refusal(): ...
def test_refusal_is_logged_once_per_reason(caplog): ...   # two ticks -> one log line
def test_audit_does_not_stand_k0_down(monkeypatch): ...   # DAUNTLESS_NATIVE_AUDIT=1 -> k0_weapons returns True
def test_k0_session_returns_only_done(): ...              # combat_k0_kinds() has no "RUN_PYTHON"
```

- [ ] **Step 2: Run** the file. Expected: FAIL.
- [ ] **Step 3: Implement.** Rewrite the existing K0 tests that assert a RUN_PYTHON hand-back so they assert the refusal and its outcome. Update Task 1's `assert_no_handbacks` to read `k0_refusals`.
- [ ] **Step 4: Build.** Run `ctest -R combat_ --output-on-failure` from `build/`. Then run the new file, the four K0 files above, `tests/integration/test_native_k0_differential.py` and `tests/integration/test_weapon_kernel_refusals.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(native-combat): K0 refuses what it cannot step; no Python mid-kernel`.

### Task 3: K2, native answers, refusals, damage batched after the walk

**Files:**
- Modify: `native/src/combat/include/dauntless/combat/k2_beams.h` (`K2Kind` 455, `K2Why`, `K2Query`, `K2PulseWhy`), `native/src/combat/src/k2_beams.cc`, `beam_block.cc`, `damage.cc` (the pulse's writes)
- Modify: `native/src/host/host_bindings.cc` (`combat_k2_*`; the mid-walk applier call for the pulse's writes)
- Modify: `engine/appc/native_combat.py`:
  - delete: `_k2_python_ship` 6291, `_k2_python_candidates` 6598, `_k2_answer` 6705, `_k2_blocker_answer` 6753, `_k2_run_contact` 6680, `_k2_step_fallback` 6859, the `not_ok` pulse gate (`_kdmg_apply_hit_stock` 8123), the `dmg_ship == 0` / `DMG_PYTHON` / `_dmg_class_of` override fallbacks;
  - modify: `_run_k2` 6807, `k2_phasers` 6899.
- Modify: `native/tests/combat/` K2 tests; `tests/unit/test_native_k2_dispatch.py`, `test_native_k2_bindings.py`, `test_native_k2_blocker.py`, `test_native_k2_override_guard.py`, `test_native_combat_k2_mirror.py`, `test_native_damage_patches_not_honoured.py`, `test_native_damage_dispatch.py`; the tests that spy `combat.apply_hit` on a kernel pulse (grep `apply_hit` in `tests/` beside `k2`)
- Test: `tests/unit/test_native_k2_refusals.py` (create)

**Interfaces:**
- Produces:
  - **The session.** `K2Kind` keeps only `DONE`. CONTACT, RUN_PYTHON, ASK, SYSTEM_STOP and BANK_STOP are deleted. The whole-step stand-downs `nested`, `instances` and `audit` are deleted; `off` goes in Task 6.
  - **Native answers** (spec §4.3), counted as nothing:
    - `is_dead` on an object with no real `IsDead` answers dead.
    - `shields_block` on a non-ship answers false.
  - **Refusals** (spec §4.4), into `counts()["k2_refusals"]` as `{reason: n}`:

    | Case | Outcome |
    |---|---|
    | `can_detect` | not detected: the bank stops as for a lost target |
    | `aim_point` | the bank does not fire this tick |
    | `bubble`, `resolve_hit` | the pulse misses |
    | `blocker` | unblocked |
    | a pulse the damage path refuses | not applied |
    | `bank_step`, a ship's or bank's structural reasons (`K2Why`) | that bank's or ship's step is skipped this tick |

  - **Damage batched after the walk** (spec §3.2, rule F5). A pulse's damage writes are collected and applied in one batch after DONE, then their queue entries are appended. No `__dict__` write happens before DONE.
  - **Override gates deleted** (spec §4.2): ctx `python_ships` and `python_candidates`, the `not_ok` pulse gate, and the damage chain's non-stock ship-name and subsystem-class fallbacks.

- [ ] **Step 1: Write the failing tests:**

```python
def test_planet_target_is_dead_natively(): ...         # a bank targeting a planet stops; k2_refusals empty; no Python IsDead call
def test_non_ship_target_has_no_shields_natively(): ...
def test_row_less_blocker_is_unblocked_and_counted(): ...  # the target takes the pulse; k2_refusals["blocker"] == 1
def test_overridden_bank_class_is_not_honoured(): ...  # a subclass overriding IsFiring: the kernel steps it as stock
def test_walk_writes_no_python_object_before_done(): ... # a __setattr__ spy on every ship/subsystem sees no write during combat_k2_next
def test_pulse_damage_lands_after_the_walk(): ...       # condition equals the expected value after k2_phasers; the HIT_PRESENT / WEAPON_HIT entries are queued
def test_apply_hit_spy_does_not_gate_the_pulse(monkeypatch): ...  # patched combat.apply_hit: the pulse still lands natively
```

- [ ] **Step 2: Run** the file. Expected: FAIL.
- [ ] **Step 3: Implement.** Tests that relied on spying `combat.apply_hit` for a kernel pulse change to observe the queued entries instead (spec §4.2). Update `assert_no_handbacks` to read `k2_refusals`.
- [ ] **Step 4: Build; run** `ctest -R combat_ --output-on-failure`. Then run the new file and every K2 and damage file named above, plus `tests/host/test_native_k2_differential.py`, `tests/integration/test_native_damage_differential.py`, `tests/unit/test_native_beam_feed.py`, `tests/unit/test_beam_feed_blocker.py`, `tests/integration/test_weapon_kernel_refusals.py` and `tests/integration/test_golden_fights.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(native-combat): K2 answers or refuses natively; pulse damage applied after the walk`.

### Task 4: K3, K4 and the step scan, native answers and per-unit refusals

**Files:**
- Modify: `native/src/combat/include/dauntless/combat/{k3_projectiles,k4_eligibility,step_scan}.h` and their `.cc` files
- Modify: `native/src/host/host_bindings.cc` (`combat_k3_*`, `combat_k4_*`, `combat_step_scan*`)
- Modify: `engine/appc/native_combat.py`:
  - delete: `_k3_fallback` 7534, `_k3_answer` 7676, `_k3_python`, `_k4_python` 7412;
  - modify: `run_k3` 7561, `_k3_walk` 7601, `_k3_apply_hits` 8202, `k4_update` 7444, `step_scan` 7299, `_StepScan`; the scan's override reasons and `_STEP_SHIP_PATCHES` are deleted.
- Modify: `engine/appc/projectiles.py:update_all` 879 (the `None` return is no longer possible)
- Modify: `engine/appc/damage_eligibility.py:update` 103-113
- Modify: K3, K4 and scan tests: `tests/unit/test_native_k3_dispatch.py`, `test_native_k3_bindings.py`, `test_native_k3_override_guard.py`, `test_native_combat_k3_mirror.py`, `test_native_k4_eligibility.py`, `native/tests/combat/` K3, K4 and scan tests
- Test: `tests/unit/test_native_k3_refusals.py` (create)

**Interfaces:**
- Produces:
  - **The session.** `K3Kind` keeps only `DONE`, and ASK is deleted. `run_k3` always returns the hits list.
  - **Native answers** (spec §4.3):
    - K3 `resolve_hit` uses a view offset the context sends for **every** scan set, as `_K2PhaserContext` does at `native_combat.py:6543-6547`.
    - K3 `guide` for a target outside the scan reads that target's row (transform, dead flag, velocity, `has_real_is_dead`), with no class check.
  - **K3 refusals** into `counts()["k3_refusals"]`, with these outcomes:
    - `frame`, `steer_point`, `guide`, `shields_block` or `bubble` unanswerable: the torpedo flies on its current velocity this tick, with no hit test.
    - A hit the native damage path refuses: not applied, and the torpedo is spent.
    - `begin`'s reasons become per-unit (Global Constraints ruling).
  - **K3 damage batched after DONE**, as in Task 3. Torpedo write-back stays post-kernel, as today (spec §4.7; it moves in 3c).
  - **The step scan.**
    - `unseen` and `instance_patch` are deleted.
    - A ship with `no_row`, `stale`, `is_dead`, `not_ship`, `duplicate` or `set` is **left out of the scan, counted per ship** in `counts()["scan_excluded"]`, as `{why: n}`. The scan itself is always usable.
    - The whole-step stand-downs `plain_active`, `instances`, `scan`, `row` and `patched` are deleted; `off` goes in Task 6.
  - **K4.** `k4_update` always decides. Its refusals (`player`, `nonfinite`, `frame`, `set`) mean **no subsystem eligible for that hit** (hull only), counted in `counts()["k4_refusals"]`. K4 reads the scan's excluded ships as ineligible. `damage_eligibility.update` no longer calls `select_eligible` while the switch is on.

- [ ] **Step 1: Write the failing tests:**

```python
def test_torpedo_homes_on_a_target_in_another_region_set(): ...   # Review Focus 4: hits as before, k3_refusals empty
def test_one_unrepresentable_ship_does_not_stop_other_torpedoes(): ...  # Review Focus 5: the others hit; scan_excluded == {"no_row": 1}
def test_torpedo_at_an_excluded_ship_flies_on(): ...             # position advanced by velocity*dt; no hit
def test_refused_hit_spends_the_torpedo(): ...
def test_k3_walk_writes_no_python_object_before_done(): ...
def test_k4_refusal_means_hull_only(): ...                        # eligible set empty; k4_refusals["player"] == 1
def test_k3_session_has_no_ask(): ...                              # combat_k3_kinds() has no "ASK"
```

- [ ] **Step 2: Run** the file. Expected: FAIL.
- [ ] **Step 3: Implement.** Update `assert_no_handbacks` (`k3_refusals`, `k4_refusals`, `scan_excluded`).
- [ ] **Step 4: Build; run** `ctest -R combat_ --output-on-failure`. Then run the new file, the K3, K4 and scan files above, `tests/integration/test_native_k3_differential.py`, `tests/host/test_native_k3_differential.py`, `tests/host/test_native_torpedo_feed.py`, `tests/unit/test_torpedo_guidance_fidelity.py`, `tests/unit/test_damage_eligibility.py`, `tests/integration/test_weapon_kernel_refusals.py` and `tests/integration/test_golden_fights.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(native-combat): K3 and K4 decide alone; the step scan leaves out a ship, not the step`.

### Task 5: The frozen oracles; differentials compare against them

**Files:**
- Create: `tests/helpers/oracle_k0.py`, which holds:
  - the per-tick walk of `engine/appc/passive_weapons.py:step_every_weapon` and its group list (`_groups`);
  - `TorpedoTube.UpdateReload` as a function `update_reload(tube, dt)`;
  - calls to the classes' `UpdateCharge` and `ReloadTorpedo`, which stay (Global Constraints).
- Create: `tests/helpers/oracle_k2.py` (`host_loop._phaser_step_ship`, `_phaser_step_bank`, `_phaser_contact`, `_phaser_aim_point`, `_phaser_level`, `_phaser_damage_for_tick`, copied as they are now)
- Create: `tests/helpers/oracle_k3.py` (the Python body of `projectiles.update_all` after the native branch, with `_broadphase`, `_steer_point`, `_guide`, `_target_visible`)
- Create: `tests/helpers/oracle_k4.py` (`damage_eligibility.select_eligible` and its helpers)
- Modify: the differential tests that set the switch to 0 so they call the oracle instead of a second run with `=0`:
  - `tests/integration/test_native_k0_differential.py`, `test_passive_weapons_differential.py`, `test_native_combat_step_differential.py`, `test_native_k3_differential.py`, `test_native_damage_differential.py`, `test_native_damage_missions.py`;
  - `tests/host/test_native_k2_differential.py`, `test_native_k3_differential.py`, `test_native_torpedo_feed.py`;
  - `tests/helpers/{k1_fight,posed_fight}.py`.
- Test: `tests/unit/test_oracles_frozen.py` (create)

**Interfaces:**
- Produces: `oracle_k0.step_weapons(ships, dt)`, `oracle_k2.step_phasers(ships, dt, ship_instances)`, `oracle_k3.update_all(dt, ships, ship_instances=None) -> list`, `oracle_k4.select_eligible(player, ships)`. Each takes the same arguments as the engine function it freezes and writes through the objects' public attributes. The engine copies stay live until Task 6.
- Rule: the oracles import nothing from the engine's step bodies they replace. They call only SDK-surface methods and plain attribute access.

- [ ] **Step 1: Write `tests/unit/test_oracles_frozen.py`.** Each oracle equals the engine copy it froze, compared on one scene per kernel. This test is deleted in Task 6 with the engine copies; after that, the differentials are the check.
- [ ] **Step 2: Create the oracles.** Rewrite the differentials listed above to compare the kernel against the oracle on a twin scene, instead of against `DAUNTLESS_NATIVE_COMBAT=0`.
- [ ] **Step 3: Run** the new file and every file listed above. Expected: PASS. A differential that now differs is a real divergence: stop, BLOCKED, with the diff.
- [ ] **Step 4: Commit** `test(native-combat): frozen Python oracles for K0, K2, K3 and K4`.

### Task 6: Delete the switch, weapon sleep and the in-engine Python copies

**Files:**
- Modify: `engine/appc/native_combat.py`:
  - delete `_switch`, `enabled()` and the `"off"` stand-down reasons;
  - in `configure` 260, delete the switch read (keep the audit read);
  - delete `NativeWakeField` 1711, the `APPLY_WAKE` kind and the `_passive_state` uses.
- Modify: `engine/host_loop.py`:
  - `_advance_weapons` 1083: K0 only;
  - `_combat_effect_scope` and `_combat_tick_boundary`: the switch-on arm only;
  - 1516 and 1593: unconditional;
  - delete `_phaser_step_ship`, `_phaser_step_bank`, `_phaser_contact`, `_phaser_aim_point`, `_phaser_level` and `_phaser_damage_for_tick`, unless a non-oracle caller remains: grep first, and keep `PHASER_INTENSITY_SCALE` if the kernel's constant push reads it.
- Modify: `engine/appc/projectiles.py:update_all` (native only; the Python body deleted)
- Modify: `engine/appc/damage_eligibility.py` (`select_eligible` deleted if it has no caller left)
- Modify: `engine/appc/{combat,subsystems,objects}.py`: delete the `native_combat._switch and` guards at `combat.py:633`, `subsystems.py:832`, `objects.py:1291`. The Python bodies stay for a call the native chain refuses (spec §4.5).
- Modify: `engine/appc/sensor_detection.py` (175, 291, 374, 419) and `engine/appc/sensor_occlusion.py:153`: native whenever both objects have rows. The `_py_*` rules stay for row-less objects.
- Delete: `engine/appc/passive_weapons.py`, `engine/appc/passive_state.py`.
- Modify: `engine/core/loop.py:3,31`, `engine/appc/ships.py:4,1282,1699`, `engine/appc/subsystems.py:25,1302`, `engine/appc/weapon_subsystems.py`:
  - drop the imports and `invalidate` calls;
  - `NativeWakeField` becomes `NativeField`;
  - delete `_passive_at_rest`, `_passive_on_sleep`, `_passive_on_wake` and `_passive_audit_children`;
  - move `TorpedoTube.UpdateReload` to the oracle (Task 5).
- Delete: `tests/unit/test_passive_state.py`, `test_passive_weapons.py`, `tests/host/test_passive_state_scene_audit.py`, `tests/unit/test_native_switch_default.py`, `tests/unit/test_native_k0_lean_apply.py` (if it tests only the lean apply), `tests/unit/test_oracles_frozen.py`, and `tests/helpers/native_off.py`.
- Modify: every remaining test that sets `DAUNTLESS_NATIVE_COMBAT`, `DAUNTLESS_PASSIVE_STATE` or `DAUNTLESS_PASSIVE_AUDIT`, or uses `native_switch_zero`. Get the list with `grep -rlE 'DAUNTLESS_NATIVE_COMBAT|DAUNTLESS_PASSIVE_|native_switch_zero|passive_weapons|passive_state|WakeField' tests` (about 40 files).
- Modify: `tests/conftest.py` (the switch read at 1073 and the passive resets), `tests/gate_tiers/deep_pytest.txt` (the lists are generated from a full-gate run, which is Mark's; plan ruling: if `test_gate_tiers.py` fails only because a deleted file is still listed, delete just those lines and say so in the commit message; anything else, BLOCKED), `tools/golden_ab*` (`tests/tools/test_golden_ab_*.py` name the switch)

**Interfaces:**
- Produces:
  - `native_combat.enabled` is gone, and nothing reads `_switch`.
  - `fire_control_native()` stays and is always true.
  - `DAUNTLESS_NATIVE_AUDIT=1` keeps auditing mirror fields that have a Python copy, and stands down no kernel.

- [ ] **Step 1: Write the failing test** `tests/unit/test_switch_deleted.py`:

```python
def test_switch_env_is_ignored(monkeypatch): ...     # DAUNTLESS_NATIVE_COMBAT=0 then configure(): k0_weapons runs; no attribute "_switch"
def test_passive_modules_are_gone(): ...            # importlib.util.find_spec("engine.appc.passive_weapons") is None, same for passive_state
def test_no_engine_reference_to_the_switch(): ...   # ast scan of engine/: no Name/Attribute "_switch", no "DAUNTLESS_NATIVE_COMBAT" / "DAUNTLESS_PASSIVE_" string
def test_sdk_surface_methods_stay(): ...            # PhaserBank.UpdateCharge, PulseWeapon.UpdateCharge, TorpedoTube.ReloadTorpedo exist; TorpedoTube has no UpdateReload
```

- [ ] **Step 2: Run** it. Expected: FAIL.
- [ ] **Step 3: Implement the engine deletions.**
- [ ] **Step 4: Rewrite the tests from the grep.** For each file, choose one:
  - a sensor or cloak test whose doubles only Python sees (a fake object, a monkeypatched dial dict): keep it if its objects are row-less (the `_py_*` rule still answers); else set the dial through its setter (which pushes) and keep the assertion;
  - a test of the switch itself: delete it;
  - a test of a Python kernel arm: point it at the oracle.
- [ ] **Step 5: Build; run** the new file, every file Step 4 touched, the oracle differentials from Task 5, `tests/integration/test_weapon_kernel_refusals.py`, `tests/integration/test_golden_fights.py`, `tests/tools/test_golden_ab_build.py`, `test_golden_ab_compare.py`, `test_golden_ab_side.py` and the tree guards. Expected: PASS.
- [ ] **Step 6: Commit** `feat(native-combat): delete DAUNTLESS_NATIVE_COMBAT, weapon sleep and the in-engine Python kernel copies`.

### Task 7: Owned refs, ref lists, offsets and resizing slot lists

**Files:**
- Modify: `native/src/host/host_bindings.cc` (read bindings beside `combat_get_scalar` / `combat_get_ids`)
- Modify: `engine/appc/native_combat.py`: new descriptors beside `OwnedField` (981) and `_OwnedAggregate` (1065); `NativeRefField` 1243 and `NativeRefList` 1300 for the shared -2 encoding; `hand_back_owned` 1046
- Test: `tests/unit/test_native_owned_fields.py` (extend)

**Interfaces:**
- Consumes: 3a's `OwnedField`, `_OwnedAggregate`, `OwnedFloatList`, `hand_back_owned`, `_owned_fields_of`, `combat_get_scalar`, `combat_get_ids`.
- Produces:
  - **`OwnedRef(kind)`** (kind `"Object"` or `"Subsystem"`). Read: the row's handle → `_registry` object; -1 → `None`; -2 → `obj.__dict__[name]`. Write: push the handle; a referent with no handle pushes -2 and keeps the object in `__dict__` (spec §3.3, SDK-forced).
  - **`OwnedRefList(kind)`**: reads a **tuple** of objects, with unnameable members kept in a `__dict__` side list. The C++ row holds -2 at their positions, and the getter fills them from that list in order.
  - **`OwnedOffset()`** (the `native_combat.OFFSET` encoding): reads a fresh `TGPoint3` built at the getter, or `None`.
  - **`OwnedFloatList(resizable=True)`**: assigning a list of a new length resizes the row.
  - **Slot resize**: `TorpedoTube.SetMaxReady` resizes `_reload_timers` and `_reload_advanced_at` through this list.
  - All of these hand back on drop: a tuple becomes a list, a ref becomes its object, an offset becomes a `TGPoint3`.
  - A read binding for a ref and an offset, beside `combat_get_scalar`; the names are the implementer's, and they are added to `_REQUIRED_BINDINGS`.

- [ ] **Step 1: Write the failing tests** (a test-only class registered on an existing weapon row kind, as 3a's tests do):

```python
def test_owned_ref_reads_the_registry_object(): ...
def test_unnameable_ref_survives_in_dict(): ...         # Review Focus 2: obj.t = plain_object(); obj.t is that object; row holds -2
def test_owned_ref_list_reads_a_tuple_of_objects(): ...  # with one unnameable member at index 1: order kept
def test_owned_offset_reads_a_fresh_point(): ...         # two reads -> equal values, distinct objects; None round-trips
def test_resizable_list_resizes_the_row(): ...            # Review Focus 1: 3 -> 5 slots; kernel-visible length 5
def test_drop_hands_back_refs_lists_offsets(): ...
def test_forget_rows_before_clear_keeps_refs(): ...
```

- [ ] **Step 2: Run** the file. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Build; run** the file plus `tests/unit/test_native_combat_mirror.py` and `tests/unit/test_native_combat_weapons_mirror.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(native-combat): owned refs, ref lists, offsets and resizable slot lists`.

### Task 8: Own the weapon fields; delete the weapon write-back

**Files:**
- Modify: `engine/appc/weapon_subsystems.py` (declarations at 743-755, 1132-1135, 1243-1256, 1523-1525, 1614, 2232-2235, 2460-2468, 2707-2720; in-place writers of the slot lists and the target list, found by grep)
- Modify: `engine/appc/native_combat.py`:
  - `ChargeWatcherField` 1761: adopt the pulse watcher, its value owned by the weapon's row, as 3a's shield watchers are;
  - `EngageStateField` 2115: owned;
  - `_K1Walk.materialise` and the `walk_offset` marker: deleted;
  - `_quiet_setter` 5376, `apply_writes` 5414, `_apply_write`, `_apply_rest`, `_ApplyKinds` 5522, `_applier_context` 5559: reduced to the damage writes' kinds (plain, ref, watcher, python) or deleted where damage does not use them;
  - `audit_mirror` 4896 and `_resync`: skip owned fields.
- Modify: `native/src/combat/src/{k0_charging,k1_fire_control,k2_beams}.cc`, `native/src/combat/include/dauntless/combat/write_log.h`: K0, K1 and K2 log no weapon write. Their mirror writes and queue entries are unchanged.
- Modify: `native/src/host/combat_write_apply.{h,cc}`: damage writes only (the spec §3.2 exception, until 3d).
- Modify: `engine/appc/ships.py:1715-1742` (property copies go through the descriptors)
- Modify: `tests/unit/test_native_write_apply.py` (damage writes only), `tests/unit/test_native_k1_dispatch.py`, `test_native_start_firing.py`, `test_native_sdk_weapon_routes.py`, `test_native_tractor.py`, `test_native_fast_push.py`, `test_native_present_queue.py`, `test_tractor_in_motion_stage.py`, `tests/helpers/{k0_fight,k1_fight,k3_fight}.py`, and any test the grep in Step 4 finds reading an owned weapon name from `__dict__`
- Test: `tests/unit/test_native_owned_fields.py`, `tests/unit/test_owned_field_guard.py`

**Interfaces:**
- Consumes: Task 7's descriptors.
- Produces:
  - Every field in Global Constraints' table, plus any the write-log re-derivation finds, is declared owned.
  - After registration (the mirror enabled), no weapon's `__dict__` holds one, except -2 referents (spec §3.3).
  - K0, K1 and K2 deliver no write to Python.
  - `combat_write_apply` is reached only from the damage paths (`_dmg_call` and the Task 3 and 4 batches).

- [ ] **Step 1: Re-derive the field list.** List every field name K0, K1 and K2 log today: `k0_field`, the K1 and K2 write names in `write_log.h`, and the `combat_write_apply.cc` field table. Add any not in Global Constraints' table to the commit message, and declare them owned too.
- [ ] **Step 2: Write the failing tests:**

```python
OWNED_WEAPON = {...}   # the re-derived list, by class
def test_weapon_fields_are_owned(): ...                 # each class attribute is an owned descriptor
def test_registered_weapon_dict_has_no_owned_keys(): ...  # a k1_fight scene after 10 ticks of firing
def test_charge_drains_and_refills_through_the_row(): ...  # GetChargeLevel() follows the row across a fire
def test_target_list_and_held_target_read_back(): ...      # StartFiring at a target: IsInTargetList(t), GetNumTargets() == 1
def test_kernels_log_no_weapon_write(): ...             # combat_write_apply counters see no weapon field over a fight
def test_dropped_weapon_does_not_fire_until_its_row_returns(): ...  # spec §3.3: k1_no_fire stale_row; last values readable
def test_pulse_watcher_value_reads_the_row(): ...
```

- [ ] **Step 3: Run.** Expected: FAIL.
- [ ] **Step 4: Implement.** Extend 3a's guard name list (`tests/unit/test_owned_field_guard.py`) with the owned weapon names. Grep `tests/` and `engine/` for these names beside `__dict__`, fix every hit, and run every file the grep finds.
- [ ] **Step 5: Build.** Run `ctest -R combat_ --output-on-failure`. Then run every file in **Files**, Task 5's differentials, `tests/integration/test_weapon_kernel_refusals.py`, `tests/integration/test_golden_fights.py`, `tests/integration/test_native_render_feed_differential.py`, `tests/unit/test_native_beam_feed.py` and `tests/host/test_native_torpedo_feed.py`. Expected: PASS. If a recorded expectation moves: BLOCKED.
- [ ] **Step 6: Commit** `feat(weapons): weapon fields owned by C++; the weapon write-back deleted`.

### Task 9: Docs

**Files:**
- Modify: `CLAUDE.md`:
  - the "Native combat mirror + kernels K0-K4" row: no switch; refusals are counted, not handed back; weapon fields owned; the oracles live in `tests/helpers/oracle_k*.py`.
  - the "Passive subsystem state" row: removed, or rewritten to what remains.
  - the "Perf cadences" row, if it names weapon sleep.

  Keep each row under its character budget; `tests/docs` checks it.
- Modify: `docs/reference/engine/perf-cadences-and-latency.md` (weapon sleep gone; K2 and K3 damage land after the walk)
- Modify: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §4 item 3 (3b's status)
- Modify: the header comments in `k0_charging.h`, `k2_beams.h`, `k3_projectiles.h`, `step_scan.h` and the `native_combat.py` section comments (the K0 block at 5880, the K2 block at 6045), so they describe refusals, not hand-backs

- [ ] **Step 1: Update the docs and comments.**
- [ ] **Step 2: Run** `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py` and `tests/unit/test_owned_field_guard.py`. Expected: PASS.
- [ ] **Step 3: Commit** `docs(native-combat): stage 3b, refusals, owned weapon fields, no switch`.

### Task 10 (controller, with Mark): live check, record, close

- [ ] Ask Mark for the live check (spec §7 list), giving the worktree build command.
- [ ] After his OK, ask before:
  - the headless stock fight with the refusal counters printed (all should be 0);
  - the golden A/B;
  - one Release measurement at 128 ships, for the record.
- [ ] Close:
  - update memory and show the progress table;
  - merge `--no-ff` into `project/native-app-layer` after 3a, when Mark says.
