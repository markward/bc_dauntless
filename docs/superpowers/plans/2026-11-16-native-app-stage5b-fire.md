# Native App Stage 5b: FireScript fires natively — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A stock FireScript's update, from the walk's call to the K1 kernel and the target-subsystem sync, enters no engine Python frame. Python callers of `StartFiring` and every golden / A/B expectation are unchanged.

**Architecture:** Every port has three steps. First a frozen Python oracle under `tests/helpers/`: a verbatim copy, proven equal to the live code. Then the C++ body plus a seeded differential that compares effects (rows, `__dict__`s, deliveries, events, counters, RNG), since the native side no longer makes the Python calls. Then the Python body is deleted and its tests are repointed. The order follows the call chain from the bottom up: the K1 session, then start-firing, then `fire::update`'s callees, then the `Update` wrapper, then `subsystems_hidden`, then the sync. A synthetic pin closes 5b without a launch. The Stage 4 exit test loses exception (b) at Stage 5 integration.

**Tech Stack:** C++20 (`native/src/host/host_bindings.cc`, module `_dauntless_host`; `native/src/combat`, `-ffp-contract=off`), CPython 3.11 C API (3.12+ must compile and stay exact with the memos off), Python (`engine/appc`, `engine/rocks`), pytest, gtest/ctest.

**Spec:** `docs/superpowers/specs/2026-11-16-native-app-stage5b-fire-design.md` (rulings B1-B14). Also binding: 5a's R1-R10, read with `git show 203d1bf9b:docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md` (this branch holds the older 06288ad94 text). **Recon:** session scratchpad `s5-recon/A-glue-callbacks.md` (§2.3, §2.6, §6, §7) and `s5-recon/B-tests-contracts.md`.

## Global Constraints

- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-5b`, branch `ws/native-app-stage5b-fire`. Run everything from there. Task 9 is the exception: it runs on `ws/native-app-stage5-ai-glue` after 5a and 5b merge.
- Never launch the game: no `./build/dauntless`, `tools/golden_ab.py`, headless missions or perf runs. The launch tests (spec §4, listed in Task 10) are edited where a task says so, but they run ONLY in Task 10, and only with Mark's consent.
- `tests/unit/test_ai_walk_differential.py` holds three launch tests. Always run it with `-k "not k1_gameloop and not sdk_dumb_fire"`.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths only. Commit with `git commit -F <file>`, the file written in the session scratchpad. Every message ends `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never commit to main.
- To mutate a file temporarily: `cp f /tmp/bak`, mutate, run, `cp /tmp/bak f`, then `diff` to prove it is byte-identical. Never restore via git.
- Build: `cmake --build build -j 6` (optionally `--target dauntless _dauntless_host`, or `--target combat_tests`). Never reconfigure, never change BUILD_TYPE, never bare `-j`. ctest: `ctest --test-dir build -R <pattern>`.
- Tests: `uv run pytest <named files> -p no:cacheprovider`. Never a directory, never an empty file list, never `uv run --active`, never a gate script. Don't run Python from the scratchpad root.
- Tree guards, every task: `tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`.
- B12 / R5: no golden or A/B expectation moves. A task that would move one stops and reports BLOCKED. Never baseline, skip or xfail a failing test; fix it at the cause.
- Appc contract (programme §3.2, SIG-235): no switch, fallback or per-call gate that honours a Python override of an App method.
- B3 / R1: engine internals are not patchable. A test that steers the engine by patching an engine function is rewritten to set state.
- B13: every fallback increments a named counter, and the stock synthetic scenes assert every counter is 0. A fallback taken in stock play is a bug to fix, not a path to keep.
- Overlap with 5a (spec §3): no edit to `native/src/host/aitree.{h,cc}`, `engine/appc/ai.py`, `native/src/host/method_getters.cc` or `engine/appc/c_getters.py`.
  - In `engine/appc/ai_driver.py`, edit only :404-490.
  - In `engine/appc/ai_optimized.py`, edit only `_BINDINGS` (:461-472), `_fire_update` (:778-801) and the FireScript branch of `_non_lethal_class` (:818-849).
  - In `host_bindings.cc`, add new namespaces and registrations, and edit existing code only where a task names it (`startfire`, `fire`, the `rating` / `avoid` binding entries, the `start_firing` registration). Never reorder existing code.
- Exactness: floats as Python computes them.
  - The combat library compiles with `-ffp-contract=off`.
  - Keep Python's operand order. Use `py_min` / `py_max` in Python's argument order, and `py_pow` for every `**` (never rewrite `x ** 2` as `x * x`, or `** 0.5` as `sqrt`).
  - `math.sqrt` / `math.exp` become `std::sqrt` / `std::exp`.
- Oracle EVOLUTION RULE (as `tests/helpers/event_bus_oracle.py`):
  - A behaviour change changes the oracle in the same commit.
  - A port never edits an oracle body; it adds the body's key to the oracle's `PORTED` set.
- Label every constraint you add in code or docs: SDK-forced, our design, or platform.

## Rulings this plan adds (spec gaps; ours unless marked)

- **P1 (B9, the viewed set and the tiles are read in place).** `frames.viewing_set()`'s inputs (`App.g_kSetManager._sets` / `_rendered_set_name`, the current game's player, a set's `_background_model`) are not pushed. C reads them in place at the call, as B4 reads module state, with exact-type checks. Anything not exact is the counted fallback `hidden_view`.
  - Why: 271 test files mutate `g_kSetManager._sets` directly, and `test_stage4c_host_walks.py` assigns `_rendered_set_name`. A pushed copy would go silently stale, which is a wrong answer and not a detectable fallback.
  - `far_tier._tiles` is pushed as the spec says, but the push also keeps the pushed list object. If `far_tier._tiles` (read in place) is not that same object, the input is unanswerable: counted `hidden_source_stale`. `test_field_strength_early_out.py` assigns `_tiles` directly. The belt-cache list gets the same identity check.
- **P2 (B4, the clock replica vs patched clocks).** The C session reads the weapons clock as `float(App.g_kUtopiaModule.GetGameTime())`, so a patch of `weapon_subsystems._game_time` is no longer seen (B3).
  - These helpers patch it and reach a K1 session, so they drive the real clock instead: `tests/helpers/k0_fight.py:82`, `tests/unit/test_native_k1_dispatch.py:229`, the start-firing world (`tests/unit/test_native_start_firing.py:57`) and `tests/unit/test_native_fire_gates.py:81`.
  - New helper: `tests/helpers/game_clock.py`, which writes `App.g_kTimerManager._time` through `monkeypatch`.
- **P3 (B12 wording).** `_k1_compute_enter` takes `combat_compute_take(1)` only when `_k1_compute` is non-empty. `_k1_compute_exit` always takes it. The C replica does exactly that; "always" in B12 means "whether or not the profiler is on". `frame_profiler.open_scope()` is called only while `frame_profiler._enabled` is exactly True. Otherwise the C side appends `[None, 0.0, 0]`, which is what `open_scope()` returns while disabled.
- **P4 (B2, the torpedo kind).** For the torpedo kind, the prescan runs before the ammo gate, because the ammo gate is that kind's first gate.
  - The deleted Python preambles are replicated in C by every fallback, as the Python calls they made: `self.GetCurrentAmmoType()`, `getattr(ammo, "_unlimited", True)`, `ammo.GetAvailable()`, the tractor's `self.IsOn()`, and the held kind's `target is None` bail.
  - Then comes the existing gate-calling body (today's `startfire::start_firing`).
  - `_post_cant_fire` is always the function captured at install (B10), on both paths.
- **P5 (B2, which gates the prescan may run).** `weapon_system_offline` reads the children and the parent chain, which no data check can fully cover in advance. So the prescan evaluates the three gates that have no side effects (offline, cloak, dewarp) itself and keeps their answers. A `std::invalid_argument` from any of them is a prescan failure, counted `prescan_gate_row`; nothing has been written or latched at that point. The detect and engage inputs are checked by data, in the shape of K1's `gate_prescan` (k1_fire_control.cc:723; `set_ok` for phasers).
- **P6 (B7 / B8, foreign objects).** These are type tests, not override checks (5a P2's rule).
  - The `pCodeAI._ship` read applies when `pCodeAI` is an `engine.appc.ai.ArtificialIntelligence`; GetShip is the slot getter `_ship` (c_getters.py:100). Any other object has `GetShip()` called.
  - The sync's ship reads (`GetTarget` via the 4b owned-read replica, `_target_subsystem` from the dict) apply when the ship is an `engine.appc.ships.ShipClass`. Any other object has its methods called.
- **P7 (B1, where the install calls go).** The four `install_start_firing` calls sit in one block where `_start_firing` sat (weapon_subsystems.py:3184-3204). All four classes exist by then, and nothing at import calls `StartFiring` earlier.
- **P8 (5a overlap).** 5a's synthetic pin (`tests/unit/test_stage5a_glue_pin.py`, 5a plan Task 7) allows `_non_lethal_class.<locals>.Update` and `_sync_fire_script_target_subsystem` "for 5b". Task 9 removes both entries from its `ALLOWED` / `LATE_ALLOWED` once 5b has merged.

## Review Focus

1. **Call shapes of the C `StartFiring` descriptor.**
   - An unbound class call: `ws.WeaponSystem.StartFiring(phasers, target)` runs the base kind on a phaser system, as the Python call that skipped the override did.
   - Keywords `target=` / `offset=`.
   - A missing or extra argument raises `TypeError`.
   - An offset that is not a `TGPoint3` (None, a tuple) takes the setattr path.
   - Task 3, `test_descriptor_call_shapes_hold_their_recorded_effects`.
2. **Python other than 3.11 / memos off.** The C `Update` asks `ai_native.preprocessor_is_stock` and `_fire_surface_globals` on every call and still matches. Task 5, `test_update_with_memos_forced_off_matches`.
3. **An exception inside the native chain.**
   - An SDK torpedo script raising inside `fire::update`.
   - A K1 session body raising inside a `StartFiring` that `fire::update` called.
   - Either way: the same exception type and args propagate, the session is abandoned, session-end deliveries are made with the delivery note, the PS mapping is not applied, and `ai_native` counts the call `"native"` once.
   - Tasks 2 and 5: `test_exception_mid_session_matches`, `test_an_sdk_exception_inside_native_update_propagates_unchanged`.
4. **A target that is not a placed ship in the firer's set:**
   - a `PlacementObject`;
   - a `DamageableObject`;
   - a target an earlier `StartFiring` of the same `Update` removed from its set;
   - a target in another set.
   - Either the rows answer, or the prescan falls back (counted), and the effects equal the oracle's. Task 3, `test_non_ship_and_setless_targets_match`.
5. **A FireScript with a missing or broken link:**
   - `pCodeAI` is None;
   - its ship was deleted between ticks;
   - `idTargetedSubsystem` names a freed object (the weak-registry dead entry is popped).
   - TargetVisible writes 1 when there is no ship, and the sync clears or returns exactly as the oracle does.
   - Tasks 4 and 7: `test_target_visible_without_a_ship_writes_one`, `test_sync_with_missing_code_ai_or_freed_id_matches`.

## File map

| File | Tasks | What changes |
|---|---|---|
| `tests/helpers/start_firing_oracle.py` | 1, 2, 3 | the session + three preambles frozen; `PORTED` |
| `tests/helpers/fire_glue_oracle.py` (new) | 1, 5, 7 | `_fire_update`, wrapper, sync, `subsystems_hidden` chain, TargetVisible gate |
| `tests/helpers/fire_diff.py` (new) | 1-7 | world, scenarios, effect snapshot, two-sided runner |
| `tests/helpers/game_clock.py` (new) | 2 | P2 |
| `native/src/host/host_bindings.cc` | 2-7 | new `nativectx`, `k1session`, `fireupd`, `fieldstr`, `firesync` namespaces; `startfire` and `fire` edits; registrations |
| `native/src/combat/{include/dauntless/combat,src}/fire_gates.*` | 3 | `cloak_blocks_fire` |
| `native/src/combat/{include/dauntless/combat,src}/field_strength.*` (new) | 6 | double port of `field_strength_at` |
| `native/src/combat/include/dauntless/combat/mirror.h` | 6 | two `Global` dials |
| `engine/appc/native_combat.py` | 2, 3, 6 | K1 forwarders; `_REQUIRED_BINDINGS`; `counts()["fire_fallbacks"]`; `_SENSOR_DIALS` |
| `engine/appc/weapon_subsystems.py` | 3 | four `StartFiring` defs and `_start_firing` deleted; install block |
| `engine/appc/ai_optimized.py` | 5 | `_fire_update` deleted; C `Update` for FireScript; `_BINDINGS` 2-tuple |
| `engine/rocks/far_tier.py` | 6 | pushes at `_push_sources`, `reset`, the belt-cache fill |
| `engine/appc/ai_driver.py` | 7 | :404-490 → one binding line |
| `tests/helpers/native_ai_ab.py` | 5 | native draw count from C (B12) |

---

### Task 1: Frozen oracles and the effect differential (prep)

**Files:**
- Modify: `tests/helpers/start_firing_oracle.py`. Keep `start_firing_py` as is. Add verbatim copies, as of 06288ad94 (code identical at 3380656e5), of:
  - `WeaponSystem.StartFiring`, `TorpedoSystem.StartFiring` (weapon_subsystems.py:1627-1641), `_HeldFireWeaponSystem.StartFiring` (:2102-2114) and `TractorBeamSystem.StartFiring` (:2277-2289);
  - `native_combat.k1_system` (:7466), `k1_tractor_start` (:7483), `_k1_entry` (:7439), `_k1_system_ships` (:7654), `run_k1` (:7389), `_run_k1` (:7417);
  - `effect_queue.session` (:478) and `session_ended` (:519).
- Create: `tests/helpers/fire_glue_oracle.py`, with verbatim copies of:
  - `ai_optimized._fire_update` (:778), and the FireScript `Update` closure of `_non_lethal_class` (:825-847);
  - `ai_driver._subsystem_belongs_to` (:404) and `_sync_fire_script_target_subsystem` (:423);
  - `sensor_media.subsystems_hidden` / `medium_unknown`;
  - `far_tier.field_strength_at` (:434) / `source_strength` (:404);
  - `density.evaluate` (:82) / `table_a` (:61);
  - `ai_sensor_gate._gated_fire_script_target_visible` (:208).
  - The SDK stub is not copied. The oracle uses the SDK class's own function (`ai_sensor_gate._replaced` entry or `FireScript.__dict__`).
- Create: `tests/helpers/fire_diff.py`. It holds `_World`, `_SCENARIOS`, `_label` and `_writes`, moved from `tests/unit/test_native_start_firing.py:50-232` (that file imports them back).
- Create: `tests/unit/test_stage5b_oracles.py`.

**Interfaces:**
- Produces (both oracle modules):
  - `installed(mutations: dict | None = None)`, a context manager. It binds each body onto its live owner (class or module) with that module's `__dict__` as globals, so names are read at call time. It puts back exactly what was there.
  - Zero-arg `super()` in the three preambles gets a fresh `__class__` cell holding the REAL class (`types.CellType(cls)`).
  - `mutations` is `{key: [(old, new)]}`, applied as textual edits, used only to prove the harness bites.
  - `KEYS: tuple[str, ...]` (the keys below) and `PORTED: frozenset[str]`.
  - `compare_with_live() -> tuple[int, list[str]]`: AST equality against the live body for every key not PORTED. The `Update` closure is found by walking `_non_lethal_class`'s AST for the nested `FunctionDef` `Update`, so 5a's edits elsewhere in `_non_lethal_class` do not count.
- Keys:
  - `start_firing_oracle`: `"WeaponSystem.StartFiring"`, `"TorpedoSystem.StartFiring"`, `"_HeldFireWeaponSystem.StartFiring"`, `"TractorBeamSystem.StartFiring"`, `"native_combat.k1_system"`, `"native_combat.k1_tractor_start"`, `"native_combat._k1_entry"`, `"native_combat._k1_system_ships"`, `"native_combat.run_k1"`, `"native_combat._run_k1"`, `"effect_queue.session"`, `"effect_queue.session_ended"`.
  - `fire_glue_oracle`: `"ai_optimized._fire_update"`, `"ai_optimized._non_lethal_class.Update"`, `"ai_driver._subsystem_belongs_to"`, `"ai_driver._sync_fire_script_target_subsystem"`, `"sensor_media.subsystems_hidden"`, `"sensor_media.medium_unknown"`, `"far_tier.field_strength_at"`, `"far_tier.source_strength"`, `"density.evaluate"`, `"density.table_a"`, `"ai_sensor_gate._gated_fire_script_target_visible"`.
  - Also `fire_glue_oracle.make_update(base: type) -> function`, the wrapper closure over the oracle `_fire_update`.
- Produces (`fire_diff`):
  - `World(mp, kinds=("Galaxy", "Vorcha"), vorcha_at=(0.0, 230.0, 0.0))`.
  - `SCENARIOS: dict[str, Callable[[World, MonkeyPatch], None]]`.
  - `label(world, value)`.
  - `effects(world, objects: dict[str, object]) -> dict`:
    - per object, `_h.combat_dump` of its row with handles mapped to labels, plus its `__dict__` / `AttrView` fields, labelled;
    - `EventLog.events`;
    - `effect_queue._counts`, `nc.counts()`, `ai_native.stats()`;
    - `App.g_kSystemWrapper._rng.getstate()` and `random.getstate()`;
    - `_h.combat_latch_snapshot(row)` for each target.
  - `EventLog`, a context manager: one broadcast handler for every `App.ET_*` whose name contains `FIR`, `TRACTOR`, `TORPEDO` or `WEAPON`. It records `(type name, source label, destination label)` in delivery order.
  - `run(side: str, build, act, mutations: dict | None = None) -> dict`, where `side` is `"engine"` or `"oracle"` (`mutations` is passed to the oracles' `installed()`). The `"oracle"` side runs inside both `installed()` blocks. Each run is a fresh world with `random.seed` and the wrapper RNG seeded from the scene seed.

- [ ] **Step 1: Write the tests**

```python
def test_oracle_bodies_match_the_live_python():
    for oracle in (start_firing_oracle, fire_glue_oracle):
        checked, mismatched = oracle.compare_with_live()
        assert mismatched == [] and checked == len(set(oracle.KEYS) - oracle.PORTED)

@pytest.mark.parametrize("scenario", sorted(fire_diff.SCENARIOS))
@pytest.mark.parametrize("kind", ["phaser", "pulse", "torpedo", "tractor"])
def test_scenario_runs_hold_their_recorded_effects(scenario, kind):
    assert fire_diff.run("oracle", ...) == fire_diff.run("engine", ...)

@pytest.mark.parametrize("seed", range(64))
def test_seeded_fire_scene_holds_its_recorded_effects(seed): ...   # FireScript.Update over 40 steps

@pytest.mark.parametrize("mutation", [
    {"WeaponSystem.StartFiring": [("self._fire_held = True", "pass")]},
    {"native_combat._run_k1": [("_h.combat_k1_end()", "_h.combat_k1_abandon()")]},
    {"ai_driver._sync_fire_script_target_subsystem": [("chosen = None\n", "pass\n")]},
])
def test_the_differential_catches_a_mutated_body(mutation):
    assert fire_diff.run("oracle", ..., mutations=mutation) != fire_diff.run("engine", ...)
```

- [ ] **Step 2: Run, expect PASS.** Nothing is ported yet, so the oracle and the live code must agree. A failure is a copying or harness bug: fix it there.

```bash
uv run pytest tests/unit/test_stage5b_oracles.py tests/unit/test_native_start_firing.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
```

- [ ] **Step 3: Commit** `tests/helpers/start_firing_oracle.py tests/helpers/fire_glue_oracle.py tests/helpers/fire_diff.py tests/unit/test_stage5b_oracles.py tests/unit/test_native_start_firing.py`. Message: `test(stage5b): frozen fire-chain oracles and the effect differential`.

---

### Task 2: The K1 session in C (B4, B11 infra, B12)

**Files:**
- Modify `native/src/host/host_bindings.cc`:
  - New namespace `nativectx`, inserted before the `startfire` header (:7744).
  - New namespace `k1session`, after it.
  - Registrations next to `start_firing`'s (:16921).
- Modify `engine/appc/native_combat.py`:
  - `run_k1`, `_run_k1`, `_k1_entry`, `k1_system` and `k1_tractor_start` become one-statement forwarders.
  - Delete `_k1_system_ships`.
  - Add the four bindings below to `_REQUIRED_BINDINGS` (:174).
  - `k1_pump` (:7454) and the SDK routes keep calling the forwarders.
- Create `tests/helpers/game_clock.py` (P2). Modify `tests/helpers/k0_fight.py:82`, `tests/unit/test_native_k1_dispatch.py:229`, `tests/helpers/fire_diff.py` (the moved `_World`'s clock) and `tests/unit/test_native_fire_gates.py:81`.
- Modify `tests/helpers/start_firing_oracle.py`: add the six K1 keys to `PORTED`.
- Create `tests/unit/test_k1_session_native.py`.

**Interfaces:**
- Produces (C++):
  - `nativectx::Scope(const char* label)`: RAII push/pop on a `thread_local` stack.
  - `nativectx::kEngine = "engine"`, `nativectx::kStandIn = "stand-in"`.
  - `void k1session::system(PyObject* sys, double dt)`.
  - `void k1session::tractor_start(PyObject* sys, PyObject* target, PyObject* offset)`.
  - `PyObject* k1session::run(double dt, PyObject* system_or_null)`: a new reference to the session result.
  - `PyObject* k1session::entry(PyObject* ships)`: a new reference to `(t, use_memo, drift)`.
  - Each body pushes `kEngine`.
- Produces (Python):
  - `_dauntless_host.combat_k1_session_system(system, dt)`.
  - `combat_k1_session_tractor(system, target, offset)`.
  - `combat_k1_session_run(dt, system=None) -> int`.
  - `combat_k1_session_entry(ships) -> tuple`.
  - `native_context() -> str | None`: the top label, or None when the stack is empty.
  - `game_clock.pin(mp, value: float)` and `game_clock.set_time(value: float)`.

- [ ] **Step 1: Write the failing differential.** One test per spec §2 Task 2 scene. Each runs `fire_diff.run("oracle", ...)` against `run("engine", ...)` and asserts equal effects plus equal `effect_queue._sessions` / `_depth` / `_epoch` afterwards.
  - `test_idle_system_session_matches`
  - `test_pending_push_and_free_are_drained_first`
  - `test_stale_cannon_module_is_repushed`
  - `test_stale_part_slots_are_resolved`
  - `test_nested_session_from_a_delivery_matches`
  - `test_exception_mid_session_matches` (Review Focus 3: same exception, `combat_k1_depth()` back to 0, note text equal)
  - `test_reset_mid_session_matches`
  - `test_profiler_on_records_the_same_rows`
  - `test_no_row_system_is_a_logged_no_fire`
  - `test_first_call_before_configure_goes_live`
  - `test_tractor_start_writes_intent_before_the_session`
  - and:

```python
def test_session_enters_no_python_frame_when_idle():
    # sys.setprofile over k1_system(ph, 0.0) on a stock world: no frame whose
    # f_globals["__name__"] is engine.appc.native_combat or engine.appc.effect_queue
def test_native_context_is_engine_inside_and_none_outside():
    assert _h.native_context() is None   # a delivery handler records it as "engine"
```

- [ ] **Step 2: Run, expect FAIL** (the bindings are missing): `uv run pytest tests/unit/test_k1_session_native.py -p no:cacheprovider`.
- [ ] **Step 3: Implement the session in C**, statement for statement against the oracle, with B4's in-place state.
  - Read `_enabled`, `_pulse_stale`, `step_memo._depth`, `effect_queue._sessions` / `_depth` / `_draining` / `_epoch` and `frame_profiler._enabled` as exact bool/int. Any other value calls the Python predicate (`fire_control_native`, `_refresh_stale_launches`, `step_memo.active`, `effect_queue.deferring`).
  - Call `drain()` only if `_pending_frees` or `_pending_pushes` is non-empty.
  - Call `_refresh_stale_launches()` only if `_pulse_stale` is not exactly False, or some `ws._pulse_modules[script]` is not `sys.modules.get(script)`.
  - Call `resolve_stale_part_slots(ships)` only if `_part_polled` holds entries or `_part_swept != _part_gen` or `_part_pending` is non-empty. Read the WeakValueDictionary's size as `len(data) - len(_pending_removals)` when both are exact dict/list, else `bool()`. Build the ships list only then.
  - Clocks are replicas: the Utopia time, `use_memo`, and `native_combat.now()`'s getattr-default chain. Any exception calls the Python clock.
  - The applier is `(pins_dict, native_combat._registry)`, with the system pinned by its `_nslot`. Then `next` / `result` / `end`. On any C++ or Python exception: `abandon`, restore the previous applier, re-raise.
  - Call `_k1_log_kernel_no_fires(names)` only when the record names any.
  - `_k1_compute`, the takes and the record follow P3.
  - The `session()` / `session_ended()` replica: `flush(boundary=False)` only when `combat_effect_queue` holds an entry. A body error gets the delivery error as a note.
  - Replace the four clock patches with `game_clock`.
- [ ] **Step 4: Build and run, expect PASS.**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_k1_session_native.py tests/unit/test_stage5b_oracles.py tests/unit/test_native_k1_dispatch.py tests/unit/test_native_k1_no_fire.py tests/unit/test_native_fire_gates.py tests/unit/test_native_start_firing.py tests/unit/test_effect_queue.py tests/unit/test_damage_effect_queue.py tests/unit/test_start_firing_arms_tick.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
ctest --test-dir build -R k1
```

- [ ] **Step 5: Commit** `native/src/host/host_bindings.cc engine/appc/native_combat.py tests/helpers/game_clock.py tests/helpers/k0_fight.py tests/helpers/fire_diff.py tests/helpers/start_firing_oracle.py tests/unit/test_native_k1_dispatch.py tests/unit/test_native_fire_gates.py tests/unit/test_k1_session_native.py`. Message: `perf(stage5b): the K1 session opens and runs in C`.

---

### Task 3: Start-firing: one body, gates from rows (B1, B2, B5, B10, B13)

**Files:**
- Modify `native/src/combat/include/dauntless/combat/fire_gates.h` and `src/fire_gates.cc` (add `cloak_blocks_fire`), and `native/tests/combat/fire_gates_test.cc`.
- Modify `native/src/host/host_bindings.cc`, namespace `startfire` (:7744-8028):
  - add `Kind`, `kind_of`, the prescan, the native gates, the B5 owned-write replicas, `install_start_firing`, and the counters;
  - the body calls `k1session::system` / `tractor_start` directly;
  - the old gate-calling body stays as the fallback;
  - delete `start_firing_def` and its registration (:16921);
  - update the header comment.
- Modify `engine/appc/weapon_subsystems.py`:
  - delete the `StartFiring` defs at :1443-1455, :1627-1641, :2102-2114 and :2277-2289;
  - replace :3184-3204 with the install block (P7).
- Modify `engine/appc/native_combat.py`:
  - `counts()["fire_fallbacks"] = _h.fire_fallback_counts()`;
  - `reset()` calls `_h.fire_fallback_reset()`;
  - add `install_start_firing`, `fire_fallback_counts` and `fire_fallback_reset` to `_REQUIRED_BINDINGS`.
- Modify `tests/helpers/start_firing_oracle.py`: add the four `StartFiring` keys to `PORTED`.
- Modify `tests/unit/test_native_start_firing.py`, rewriting by B1 / B3:
  - :239 asserts a `method_descriptor` on each of the four classes;
  - :244 / :260 compare `fire_diff` effects, not leaf calls;
  - :431: Python attribute callers still see class and instance patches of `StartFiring`. Its gate-recording parts become effects;
  - :482 and :585: each patch scene runs on a row-less system or target (the fallback, where module-name gates are called and the patch is seen). With rows, it asserts the patch is NOT seen and the effects equal the unpatched oracle's;
  - :610: the stale-binary test asserts that `"install_start_firing"` is in `nc._REQUIRED_BINDINGS`, so `missing_bindings()` names it. The install block calls `_host_mod.install_start_firing` directly, so a stale module fails `weapon_subsystems`' import with `AttributeError` naming it.
- Modify `tests/helpers/fire_diff.py`. The scenarios `undetectable` and `can_detect_raises` patch `sensor_detection.can_detect`:
  - `undetectable` becomes state (the firing ship's sensors destroyed);
  - `can_detect_raises` becomes a row-less-target fallback scene.
- Create `tests/unit/test_start_firing_kinds_native.py`.

**Interfaces:**
- Consumes: `k1session::system`, `k1session::tractor_start`, `nativectx::Scope` (Task 2).
- Produces (C++):
  - `enum class startfire::Kind { Base, Held, Torpedo, Tractor }`.
  - `std::optional<Kind> startfire::kind_of(PyTypeObject*)`: isinstance in the order `TractorBeamSystem`, `TorpedoSystem`, `_HeldFireWeaponSystem`, `WeaponSystem`, memoised on the type version tag; `nullopt` for a type that is none of them.
  - `void startfire::start_firing(PyObject* sys, PyObject* target, PyObject* offset, Kind)`: pushes `kEngine`.
  - `bool dauntless::combat::cloak_blocks_fire(const Mirror&, int64_t ship)`: the ship row's `_cloaking_subsystem` → `_cloak_state` ∈ {CLOAKING, CLOAKED}.
- Produces (Python):
  - `_dauntless_host.install_start_firing(cls: type, kind: str) -> None`, kind ∈ `"base" | "held" | "torpedo" | "tractor"`. It sets `cls.StartFiring` to a C method descriptor with signature `(self, target=None, offset=None) -> None`.
  - `_dauntless_host.fire_fallback_counts() -> dict[str, int]`, always every key, zeros included: `prescan_disabled`, `prescan_pending`, `prescan_system_row`, `prescan_ship_row`, `prescan_target_row`, `prescan_probe_walk`, `prescan_audit`, `prescan_sets`, `prescan_kind`, `prescan_gate_row`, `target_visible_python`, `hidden_target_row`, `hidden_frame_row`, `hidden_view`, `hidden_belt_miss`, `hidden_source_stale`.
  - `_dauntless_host.fire_fallback_reset() -> None`.

- [ ] **Step 1: Write the failing tests** (`test_start_firing_kinds_native.py`).

```python
@pytest.mark.parametrize("kind", ["phaser", "pulse", "torpedo", "tractor"])
@pytest.mark.parametrize("scenario", sorted(fire_diff.SCENARIOS))
def test_kind_and_gate_hold_their_recorded_effects(kind, scenario): ...   # effects equal
@pytest.mark.parametrize("scene", ["rowless_system", "rowless_ship",
    "rowless_target", "pending_push", "probe_walk", "audit", "rowless_parent"])
def test_fallback_scenes_match_and_are_counted(scene):
    # effects equal; nc.counts()["fire_fallbacks"][<the prescan key>] == 1, the rest 0
def test_stock_scenes_count_no_fallback(): ...                  # every key 0
def test_torpedo_empty_finite_ammo_posts_cant_fire_and_writes_nothing(): ...
def test_descriptor_call_shapes_hold_their_recorded_effects(): ...          # Review Focus 1
def test_non_ship_and_setless_targets_match(): ...               # Review Focus 4
def test_owned_writes_equal_python_descriptor_writes(): ...      # B5: combat_dump + __dict__ after each write order per kind
def test_start_firing_enters_no_python_frame_on_a_stock_ship():
    # sys.setprofile: no engine.* frame during ph.StartFiring(vorcha, None)
```

  gtest: `FireGates.CloakBlocksFireOnlyWhileCloakingOrCloaked` (each of the four states, and a ship with no cloak).
- [ ] **Step 2: Run, expect FAIL:** `uv run pytest tests/unit/test_start_firing_kinds_native.py -p no:cacheprovider`.
- [ ] **Step 3: Implement.**
  - **Prescan** (B2, P4, P5). Pass only when all of these hold:
    - `_enabled is True`;
    - both pending deques are empty;
    - the system has a live Subsystem row of `weapon_kind` phaser / pulse / torpedo / tractor system;
    - the climbed ship row is live, damageable and `xform_ok`;
    - a non-None target has a live, placed Object row;
    - `sensor_detection._walking_probes is False` and `nc._audit is False`;
    - for phasers, both `_containing_set`s are answerable;
    - the three pure gates did not throw.
  - Otherwise count the matching key and run the fallback (P4).
  - **Native path:**
    - IsOn is `_is_on`;
    - offline is `weapon_system_offline`;
    - cloak is `cloak_blocks_fire`;
    - dewarp is the ship row's `arriving`;
    - detect is `cb::can_detect`, with `nc._counts` updated in place as `sensor_detection.can_detect` does. A `std::invalid_argument` calls `sensor_detection._py_can_detect`; any exception from that reads as detectable (the gate's `except Exception`);
    - engage is `_target_within_range_gu(m, ship, target, PHASER_MAX_RANGE_GU)` for phasers, nothing for pulse, none for torpedo.
  - **Writes** (B5), in the old order per kind. Tractor: `_add_target`, `_fire_held`, `_held_target`, `_held_offset` (native_combat.py:7493-7496). Each write goes to the row when its shape is exact, the holder has a row, and the thread is main. Otherwise `PyObject_SetAttr`.
  - `_add_target` compares handles. A row-less target uses `PySequence_Contains`.
  - Pass Review Focus 1 through `METH_FASTCALL | METH_KEYWORDS` argument parsing.
- [ ] **Step 4: Build and run, expect PASS.**

```bash
cmake --build build -j 6
ctest --test-dir build -R combat_FireGates
uv run pytest tests/unit/test_start_firing_kinds_native.py tests/unit/test_native_start_firing.py tests/unit/test_stage5b_oracles.py tests/unit/test_k1_session_native.py tests/unit/test_native_fire_gates.py tests/unit/test_native_k1_dispatch.py tests/unit/test_native_k1_no_fire.py tests/unit/test_start_firing_arms_tick.py tests/unit/test_torpedo_fire_gates.py tests/unit/test_weapons_disabled_blocks_fire.py tests/unit/test_phaser_cloaked_target_no_fire.py tests/unit/test_player_lock_sensor_gate.py tests/unit/test_effect_queue.py tests/unit/test_native_fire_script.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
```

  A file that steers a gate by patch is rewritten by B3 (state, or a row-less fallback scene), never skipped.
- [ ] **Step 5: Commit** every file listed above, by explicit path. Message: `perf(stage5b): StartFiring is one C body, gates from the rows`.

---

### Task 4: `fire::update` calls start-firing and TargetVisible natively (B1, B7, B11)

**Files:**
- Modify `native/src/host/host_bindings.cc`:
  - `fire::fire_system_at_target`: replace :10652-10653 with `kind_of` and then `startfire::start_firing`. A type with no kind keeps the attribute call.
  - `fire::update`: replace the `TargetVisible` call at :10719 with `fire::target_visible`.
  - Push `kStandIn` at the entries of `fire::update`, the `rating` binding (namespace :8469) and the `avoid` scan binding (namespace :7181).
  - Rewrite the `fire` header (:8742-8794) and the "ACCEPTED BLIND SPOTS" TargetVisible line (:10799-10801): the gate is reimplemented now. Change both together.
- Modify `tests/unit/test_native_fire_script.py`: drop the `StartFiring` stand-in (:385) and the `StartFiring` entries of the recorded-call sets (:90, :110, :857-882). Both sides run the real body and compare `fire_diff.effects` per step.
- Modify `tests/integration/test_disable_order_targets_child_subsystems.py:29` (not a launch: no mission or host; checked). If it fails because the `ai_sensor_gate.can_detect` patch is no longer seen, place the ships within sensor range and delete the patch (B3).
- Create `tests/unit/test_fire_update_native_calls.py`.

**Interfaces:**
- Consumes: `startfire::kind_of` / `start_firing` (Task 3); `nativectx` (Task 2).
- Produces (C++):
  - `enum class fire::TvKind { Gate, Stub, Call }`, decided per type and memoised on its tag:
    - `Gate` when `_PyType_Lookup(type, "TargetVisible")` is `ai_sensor_gate._gated_fire_script_target_visible` (captured at host init);
    - `Stub` when `ai_native.is_stock_sdk_function(fn, "FireScript.TargetVisible")` (a Python call on a miss only);
    - else `Call`.
  - `void fire::target_visible(const Ctx&, PyObject* target)`:
    - Gate: `ship` = P6's read of `pCodeAI` (missing attribute → None). `self.bTargetVisible = 1 if ship is None or can_detect(ship, target) else 0`, with can_detect native for a registered pair (sensor_detection.py:520's dispatch and counters). Otherwise count `target_visible_python` and call the Python gate.
    - Stub: write 1.
    - Call: call the method.

- [ ] **Step 1: Write the failing tests.**

```python
@pytest.mark.parametrize("gate", ["installed", "not_installed", "foreign_wrapper"])
@pytest.mark.parametrize("seed", range(32))
def test_seeded_update_effects_match(gate, seed): ...   # _force_python side vs native side, effects per step
def test_a_class_patch_of_start_firing_is_not_seen_by_native_update(): ...   # B1, programme §3.2
def test_a_patch_of_ai_sensor_gate_can_detect_is_not_seen_with_rows(): ...   # B3
def test_target_visible_without_a_ship_writes_one(): ...                     # Review Focus 5
def test_native_context_inside_update_callbacks_is_stand_in():
    # an SDK callback (UsingWeaponType hook) records _h.native_context() == "stand-in";
    # a Python fallback gate under start-firing records "engine"
def test_update_enters_no_engine_frame_on_a_stock_fight(): ...  # setprofile filter: engine.appc.weapon_subsystems / native_combat / ai_sensor_gate
```

- [ ] **Step 2: Run, expect FAIL:** `uv run pytest tests/unit/test_fire_update_native_calls.py -p no:cacheprovider`.
- [ ] **Step 3: Implement** as in the Interfaces block.
- [ ] **Step 4: Build and run, expect PASS.**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_fire_update_native_calls.py tests/unit/test_native_fire_script.py tests/unit/test_ai_sensor_gate.py tests/unit/test_player_lock_sensor_gate.py tests/integration/test_disable_order_targets_child_subsystems.py tests/unit/test_start_firing_kinds_native.py tests/unit/test_stage5b_oracles.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 5: Commit** `native/src/host/host_bindings.cc tests/unit/test_native_fire_script.py tests/integration/test_disable_order_targets_child_subsystems.py tests/unit/test_fire_update_native_calls.py`. Message: `perf(stage5b): FireScript's update starts firing and checks visibility natively`.

---

### Task 5: `_fire_update` and the wrapper in C (B6, B12, B14)

**Files:**
- Modify `native/src/host/host_bindings.cc`:
  - New namespace `fireupd`, holding the C type `FireUpdate`.
  - Registration `make_fire_update`.
  - A draw counter at the `GetRandomNumber` call in `fire::choose_target_subsystem` (:10241-10245), with registration `combat_ai_fire_rng_draws`.
- Modify `engine/appc/ai_optimized.py`:
  - delete `_fire_update` (:778-801);
  - `_BINDINGS` (:461-472) becomes `(avoid_scan, target_rating)`;
  - in `_non_lethal_class`, for `base.__name__ == "FireScript"`: `Update = _h.make_fire_update(base)`, then `functools.update_wrapper(Update, base.Update)`, then `Update._dauntless_native_entry = True`;
  - every other class keeps its Python closure;
  - `combat_ai_fire_update` stays (ai_memo_child.py:70).
- Modify `tests/helpers/native_ai_ab.py:294-343`. Native draws are `_h.combat_ai_fire_rng_draws()` deltas. SDK draws are still counted by the `ChooseTargetSubsystem` frame. The expectation is unchanged; this helper is exercised only in Task 10.
- Modify `tests/helpers/fire_glue_oracle.py`: add `"ai_optimized._fire_update"` and `"ai_optimized._non_lethal_class.Update"` to `PORTED`.
- Create `tests/unit/test_fire_update_callable.py`.

**Interfaces:**
- Consumes: `fire::update` (unchanged signature), the `stockmemo` and `surfacememo` lookups (host_bindings.cc :10803, :10956).
- Produces:
  - `_dauntless_host.make_fire_update(base: type) -> FireUpdate`. The object is vectorcall-callable.
    - `Py_TPFLAGS_METHOD_DESCRIPTOR`; `tp_descr_get` returns `PyMethod_New(self, obj)` for a non-None instance and itself otherwise.
    - It has a `__dict__` (so `functools.update_wrapper` stores `__wrapped__`, `__name__`, `__qualname__`, `__doc__`, `__module__`).
    - It pushes `kEngine` while running.
  - The body:
    1. Shape check: one positional argument, or exactly `dEndTime=`. Otherwise note `("fire", "python", "no_mirror")` and call `base.Update(self, *args, **kwargs)`.
    2. `ai_native._force_python` read in place.
    3. Stock verdict: the `stockmemo` check, else the Python `preprocessor_is_stock(self, "FireScript", _FIRE_METHODS)`.
    4. Surface: `surfacememo` keyed by `base`, else the Python `_fire_surface_globals(base)`.
    5. Not stock: note `"not_stock"`, then `base.Update`.
    6. Stock: note `"native"`, then `fire::update`.
    7. Map the result `== App.PreprocessingAI.PS_DONE` (App read from `ai_optimized`'s globals at call time) to `PS_NORMAL`.
  - Notes are written into `ai_native._counts["fire"]` in place when the entries are exact ints; otherwise `ai_native.note` is called.
  - `_dauntless_host.combat_ai_fire_rng_draws() -> int`: monotonic, never reset.

- [ ] **Step 1: Write the failing tests.**

```python
def test_update_is_the_c_callable_with_the_sdk_signature():
    upd = ai_optimized._non_lethal_class(pp.FireScript).Update
    assert type(upd).__name__ == "FireUpdate" and upd._dauntless_native_entry is True
    assert list(inspect.signature(upd).parameters) == ["self", "dEndTime"]
@pytest.mark.parametrize("shape", ["positional", "keyword", "none", "two", "bad_kw"])
def test_call_shapes_hold_their_recorded_effects(shape): ...
def test_force_python_and_mod_override_run_the_sdk_update(): ...
def test_memo_hit_miss_and_counters_match(): ...
def test_update_with_memos_forced_off_matches(): ...              # Review Focus 2: _h.ai_memo_force_off(True), finally False
def test_an_sdk_exception_inside_native_update_propagates_unchanged(): ...   # Review Focus 3
def test_rng_draw_counter_counts_native_subsystem_draws(): ...
def test_update_enters_no_python_frame_of_ours(): ...   # setprofile: no ai_optimized / ai_native frame on a memo hit
def test_fire_script_carries_no_5a_walk_flag():          # B14
    cls = ai_optimized._non_lethal_class(pp.FireScript)
    assert getattr(cls, "_dauntless_walk_kind", None) is None
    assert getattr(cls, "_dauntless_avoid_base", None) is None
```

  Also repoint `tests/unit/test_native_fire_script.py:987` to assert the same three facts on the C callable.
- [ ] **Step 2: Run, expect FAIL:** `uv run pytest tests/unit/test_fire_update_callable.py -p no:cacheprovider`.
- [ ] **Step 3: Implement** as in the Interfaces block.
- [ ] **Step 4: Build and run, expect PASS.** `test_ai_native_stock_memo.py` spawns `python -m pytest tests/helpers/ai_memo_child.py::<name>` (:420-428). It is not a launch, so it runs here.

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_fire_update_callable.py tests/unit/test_native_fire_script.py tests/unit/test_optimized_fire_script.py tests/unit/test_optimized_fire_script_identity.py tests/unit/test_preprocess_done_is_lethal.py tests/unit/test_fire_script_update.py tests/unit/test_ai_native_gate.py tests/unit/test_ai_native_stock_memo.py tests/unit/test_ai_driver_fire_script_init.py tests/unit/test_fire_update_native_calls.py tests/unit/test_stage5b_oracles.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 5: Commit** `native/src/host/host_bindings.cc engine/appc/ai_optimized.py tests/helpers/native_ai_ab.py tests/helpers/fire_glue_oracle.py tests/unit/test_fire_update_callable.py tests/unit/test_native_fire_script.py`. Message: `perf(stage5b): FireScript's Update is a C callable`.

---

### Task 6: Native `subsystems_hidden` (B9, P1)

**Files:**
- Create `native/src/combat/include/dauntless/combat/field_strength.h`, `native/src/combat/src/field_strength.cc` and `native/tests/combat/field_strength_test.cc`.
- Modify `native/src/combat/CMakeLists.txt` (add to `DAUNTLESS_COMBAT_SOURCES`) and `native/tests/combat/CMakeLists.txt`.
- Modify `native/src/combat/include/dauntless/combat/mirror.h`: `Global` gains `field_unknown_threshold` and `nebula_unknown_threshold`.
- Modify `engine/appc/native_combat.py`: add both to `_SENSOR_DIALS` (:5632).
- Modify `engine/rocks/far_tier.py`:
  - `_push_sources` (:297) and `reset` (:135) push the tiles;
  - every `_belt_cache[system] = ...` fill (:448, :467) and `reset` push the belt.
- Modify `native/src/host/host_bindings.cc`: new namespace `fieldstr` with the pushes, the stored identities, the native `subsystems_hidden`, and registrations.
- Create `tests/unit/test_subsystems_hidden_native.py`.

**Interfaces:**
- Produces (combat lib, doubles):

```cpp
struct FieldSource {            // density.DiscSource, as pushed
    bool sphere;
    double cx, cy, cz;                      // centre_gu
    double radius, edge_frac;               // sphere only (float() of the Python values)
    double nx, ny, nz, outer_fade_gu, scale_height_frac, scale_height_min_gu;
    std::vector<std::array<double, 2>> table;
};
double table_a(const FieldSource&, double rho);                      // density.py:61
double evaluate(const FieldSource&, const double p_sys[3]);           // density.py:82
double source_strength(const FieldSource&, const double p_view[3],
                       const double anchor[3]);                       // far_tier.py:404
double field_strength(std::span<const FieldSource> tiles,
                      std::span<const FieldSource> belt,
                      const double p_view[3], const double anchor[3]); // far_tier.py:456-469 loop
```

- Produces (Python):
  - `_dauntless_host.combat_field_push_tiles(tiles: list | None) -> None`. It keeps a reference to the list; None means `_UNSET`.
  - `combat_field_push_belt(system: str, profile_handle: int, sources: list) -> None`, where `profile_handle` is `native_combat._profiles[system][1]` when that key exists, else `REF_NONE`.
  - `combat_field_clear() -> None`.
  - `combat_subsystems_hidden(obj) -> bool`: the C entry Task 7 uses, with the counted fallback to `sensor_media.subsystems_hidden`.
  - `combat_subsystems_hidden_native(obj) -> bool | None`, test only: None where the fallback would be taken.
  - A source field that is not an exact int or float makes the push store "unanswerable". It is then counted `hidden_source_stale` at the call.
- The native order (fire_glue_oracle's copy, statement for statement):
  1. `is_hidden_by_cloak`.
  2. `field_strength_at`:
     - the view comes from P1's in-place read of `viewing_set()`: the explicit rendered set when it is a space scene, else the player's containing set;
     - the frame comes from the view set's row (`profile` / `anchor`);
     - the early-out with no tiles and no belt;
     - `offset_between` from set rows: same profile, or the same set;
     - tiles, then the belt.
  3. `>= field_unknown_threshold`.
  4. `concealment_at` (native for a registered target; any exception → 0.0, as `log_swallowed` does).
  5. `>= nebula_unknown_threshold`.
  - Fallback keys: `hidden_target_row`, `hidden_frame_row` (a mirror `ValueError` on a set row), `hidden_view`, `hidden_belt_miss` (the view's system has no pushed belt), `hidden_source_stale` (P1).

- [ ] **Step 1: Write the failing tests.**

```python
def test_pushed_tiles_equal_far_tier_after_every_writer(): ...   # _push_sources, reset, reconcile_with
def test_pushed_belt_equals_the_cache_after_every_fill(): ...
@pytest.mark.parametrize("scene", ["no_field", "sphere_inside", "sphere_ramp",
    "sphere_outside", "belt", "other_set_with_offset", "other_set_no_offset",
    "cutscene_view", "cloaked_target", "dial_min", "dial_max"])
def test_native_is_the_recorded_answer(scene):
    assert _h.combat_subsystems_hidden_native(t) == fire_glue_oracle.subsystems_hidden_py(t)
@pytest.mark.parametrize("seed", range(128))
def test_seeded_points_match_bit_for_bit(seed): ...              # float.hex of field_strength
@pytest.mark.parametrize("why", ["hidden_target_row", "hidden_view",
    "hidden_belt_miss", "hidden_source_stale", "hidden_frame_row"])
def test_each_fallback_is_counted_and_answers_like_python(why): ...
```

  The dial-bound scenes use `sensor_dials.py:42-51`'s `_MIN` / `_MAX`, set through `tests/helpers/native_push.setitem_pushed`.

  gtest `FieldStrength.*`: table rows (inward clamp, interpolation, zero span, fade), sphere edges (`d == R`, `d == inner`, `edge_frac` outside 0..1, `R <= 0`), evaluate `h` at its floor, all against literal values computed once from the Python and pasted as `float.hex`.
- [ ] **Step 2: Run, expect FAIL:** `uv run pytest tests/unit/test_subsystems_hidden_native.py -p no:cacheprovider`.
- [ ] **Step 3: Implement** the combat-lib port, then the pushes, then `fieldstr`. Before writing the viewed-set read, read every branch of `frames.viewing_set` / `is_space_scene` (frames.py:218-253), `ship_iter.active_set` (:32-59) and `game.Game_GetCurrentPlayer` (:557).
- [ ] **Step 4: Build and run, expect PASS.**

```bash
cmake --build build -j 6
ctest --test-dir build -R combat_FieldStrength
uv run pytest tests/unit/test_subsystems_hidden_native.py tests/unit/test_field_strength_early_out.py tests/unit/test_sensor_media.py tests/unit/test_sensor_dials.py tests/unit/test_stage5b_oracles.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
```

- [ ] **Step 5: Commit** every file listed above, by explicit path. Message: `perf(stage5b): subsystems_hidden answers natively for the AI's sync`.

---

### Task 7: The target-subsystem sync in C (B8)

**Files:**
- Modify `native/src/host/host_bindings.cc`: new namespace `firesync`, registration `fire_sync_target_subsystem`.
- Modify `engine/appc/ai_driver.py:404-490`: the two defs become `_sync_fire_script_target_subsystem = _h.fire_sync_target_subsystem`, with the host imported as the module already does for its `_aitree` lookups. The name stays (5a R7, R8 ii).
- Modify `tests/helpers/fire_glue_oracle.py`: add the two sync keys to `PORTED`.
- Modify `tests/unit/test_ai_driver_subsystem_target_sync.py:162-172`: count Object-row `_target_subsystem` pushes (`combat_dump` before and after) instead of patching `SetTargetSubsystem`.
- Modify `tests/unit/test_sensor_media.py:154-187`: put the target inside a real tile field, pushed through `far_tier._push_sources`, instead of patching `far_tier.field_strength_at`.
- Create `tests/unit/test_fire_sync_native.py`.

**Interfaces:**
- Consumes: `combat_subsystems_hidden`'s C entry (Task 6); `nativectx` (Task 2); B5's NativeRefField replica (Task 3).
- Produces: `_dauntless_host.fire_sync_target_subsystem(inst) -> None`. It pushes `kEngine`, and is the body at ai_driver.py:423-490 statement for statement:
  - the `lWeapons` / `idTargetedSubsystem` gate;
  - `pCodeAI` → ship (P6), then `hasattr(ship, "SetTargetSubsystem")`;
  - the id lookup from `ids._registry` / `_weak_registry`, popping a dead weak entry (B4);
  - `isinstance(resolved, ShipSubsystem)`;
  - `GetTarget` via the 4b replica;
  - `_subsystem_belongs_to`: the `_parent_ship` / `_parent_subsystem` climb, then the 12 `GetSubsystems` slots (ships.py:1441-1462) by dict read and identity, `try` → False;
  - `subsystems_hidden`;
  - write only on change (`is not`) through B5, so the NativeRefField write goes to `__dict__` plus the row.

- [ ] **Step 1: Write the failing tests.**

```python
@pytest.mark.parametrize("scene", ["chosen", "stale_id", "dead_id",
    "other_ships_subsystem", "no_back_link", "cloaked_target",
    "medium_hidden_target", "no_change", "not_a_firescript"])
def test_sync_effects_are_the_recorded_effects(scene): ...
def test_sync_with_missing_code_ai_or_freed_id_matches(): ...   # Review Focus 5
def test_sync_is_a_builtin_under_its_name():
    assert ai_driver._sync_fire_script_target_subsystem is _h.fire_sync_target_subsystem
def test_sync_enters_no_python_frame_on_a_stock_ship(): ...
```

- [ ] **Step 2: Run, expect FAIL:** `uv run pytest tests/unit/test_fire_sync_native.py -p no:cacheprovider`.
- [ ] **Step 3: Implement** as in the Interfaces block.
- [ ] **Step 4: Build and run, expect PASS.**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_fire_sync_native.py tests/unit/test_ai_driver_subsystem_target_sync.py tests/unit/test_sensor_media.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_subsystems_hidden_native.py tests/unit/test_stage5b_oracles.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 5: Commit** `native/src/host/host_bindings.cc engine/appc/ai_driver.py tests/helpers/fire_glue_oracle.py tests/unit/test_ai_driver_subsystem_target_sync.py tests/unit/test_sensor_media.py tests/unit/test_fire_sync_native.py`. Message: `perf(stage5b): the FireScript target-subsystem sync runs in C`.

---

### Task 8: The 5b pin (synthetic, no launch) and the B13 stock assertion

**Files:**
- Create `tests/unit/test_stage5b_fire_pin.py`.
  - Its world: `loadspacehelper.CreateShip` (as `tests/unit/test_native_fire_script.py:350-361`), N Galaxy ships with `AI.Compound.FedAttack.CreateAI(ship, "Target<i>")` facing N Vorcha targets, in one set.
  - It does NOT reuse 5a's `tests/helpers/sdk_ai_world.py`, which does not exist on this branch.
- Modify `tests/integration/test_stage3e_stock_counters.py`: add `assert not any(nc.counts()["fire_fallbacks"].values())`. This is a launch test; it runs in Task 10 only.

**Interfaces:**
- Consumes: every name Tasks 2-7 produce.
- Produces: `FIVE_B_NAMES`, a set of `(f_globals["__name__"], co_qualname)` pairs that must never be entered:
  - `weapon_subsystems`: `WeaponSystem.StartFiring`, `TorpedoSystem.StartFiring`, `_HeldFireWeaponSystem.StartFiring`, `TractorBeamSystem.StartFiring`, `_cloak_blocks_fire`, `_dewarp_blocks_fire`, `_target_undetectable`, `_HeldFireWeaponSystem._can_engage`, `PhaserSystem._can_engage`, `PhaserSystem._target_in_system_range`, `_target_within_range_gu`;
  - `subsystems._is_offline`;
  - `native_combat`: `k1_system`, `k1_tractor_start`, `_k1_entry`, `run_k1`, `_run_k1`, `_k1_clocks`, `now`, `fire_control_native`, `drain`, `_refresh_stale_launches`, `resolve_stale_part_slots`, `_k1_compute_enter`, `_k1_compute_exit`;
  - `effect_queue`: `session`, `session_ended`, `deferring`;
  - `ai_optimized._non_lethal_class.<locals>.Update`;
  - `ai_native`: `preprocessor_is_stock`, `note`;
  - `ai_sensor_gate._gated_fire_script_target_visible`;
  - `sensor_detection`: `can_detect`, `is_hidden_by_cloak`, `concealment_at`;
  - `sensor_media`: `subsystems_hidden`, `medium_unknown`;
  - `far_tier.field_strength_at`;
  - `ship_iter.active_set`;
  - `frames.viewing_set`;
  - `ids.get_object_by_id`.

- [ ] **Step 1: Write the test.**

```python
@pytest.mark.parametrize("n_ships", [4, 8])
def test_a_stock_fight_enters_none_of_5bs_python(n_ships):
    # 60 warm ticks, then sys.setprofile over 180 ticks of ai_driver.tick_all_ai(t)
    # plus host_loop._advance_weapons; a "call" event counts per (module, qualname)
    assert not (set(entered) & FIVE_B_NAMES), sorted(set(entered) & FIVE_B_NAMES)
    assert not any(nc.counts()["fire_fallbacks"].values()), nc.counts()["fire_fallbacks"]
    assert nc.counts()["k1_records"] > 0 and ai_native.stats()["fire"]["native"] > 0
def test_census_of_engine_frames_by_native_context(capsys):
    # same scene at N and 2N; every engine frame entered with no SDK frame above,
    # labelled by _h.native_context() at entry ("stand-in" / "engine" / None);
    # printed sorted by growth: Task 9's review input. Asserts only non-vacuity.
```

- [ ] **Step 2: Prove it bites, without rebuilding.** Back up the test with `cp`. Insert `_h.ai_memo_force_off(True)` before the traced ticks (and `_h.ai_memo_force_off(False)` in a `finally`). Every Update then asks Python's `preprocessor_is_stock`, so the first assertion must fail, naming it. Restore with `cp`, then `diff`.
- [ ] **Step 3: Run, expect PASS.**

```bash
uv run pytest tests/unit/test_stage5b_fire_pin.py tests/unit/test_stage5b_oracles.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider -s
```

  Save the census output in the session scratchpad as `5b-census.txt` for Task 9.
- [ ] **Step 4: Commit** `tests/unit/test_stage5b_fire_pin.py tests/integration/test_stage3e_stock_counters.py`. Message: `test(stage5b): pin the fire chain native without a launch`.

---

### Task 9: Stage 5 integration — runs at integration, on the Stage 5 line

Run this only after 5a and 5b have both merged onto `ws/native-app-stage5-ai-glue`, in that worktree (`.claude/worktrees/native-app-stage0`). It is the last code task. Its exit-test run belongs to Task 10, part B.

**Files:**
- Modify `tests/unit/test_stage4_exit_no_python_ship_pass.py`:
  - delete DRIVERS entry (b) (:118-130) and the docstring's "(b)" (:5-8);
  - keep `tick_all_ai` in `NATIVE_ENTRIES` (:144-150);
  - in `_origin` (:204-214), when the walk reaches the top with no SDK frame and no driver, return `"sdk"` if `_dauntless_host.native_context() == "stand-in"`, else `"plain"` (B11);
  - every plain grower the run shows is made native, or ruled into `REMAINING` with its reason. `_post_cant_fire` goes there if it grows per ship (B10).
- Modify `tests/unit/test_stage5a_glue_pin.py` (5a's): remove the `_non_lethal_class.<locals>.Update` and `_sync_fire_script_target_subsystem` entries from `ALLOWED` and `LATE_ALLOWED` (P8).
- Modify `CLAUDE.md`:
  - the "Native combat mirror + kernels K0-K4" row: StartFiring is one C body with gates from rows, and the counted fallbacks;
  - the "Native stock preprocessors" row: FireScript's Update is a C callable, and TargetVisible / the sync are native;
  - both rows stay within `tests/docs/test_doc_consistency.py`'s budget.
- Modify `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` item 5 (:308-310) status, and the 5b spec's §7 Outcome.
- Modify `native/src/host/host_bindings.cc`: the `fire` (:8742-8794) and `startfire` (:7744-7764) header comments, final pass.

- [ ] **Step 1: Hand-merge check.**
  - `_non_lethal_class` holds 5a's flags for the AvoidObstacles family and 5b's C `Update` for FireScript.
  - `ai_driver.py` :404-490 is one binding line next to 5a's deletions.
  - Run (non-launch):

```bash
cmake --build build -j 6
uv run pytest tests/unit/test_fire_update_callable.py tests/unit/test_stage5b_fire_pin.py tests/unit/test_stage5a_glue_pin.py tests/unit/test_stage5b_oracles.py tests/unit/test_fire_sync_native.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

  Expected: PASS, including B14's `test_fire_script_carries_no_5a_walk_flag`.
- [ ] **Step 2: Edit the exit test and the docs** as listed. Use Task 8's census (`5b-census.txt`) to list, in the commit message, every frame B11 attributes to "sdk".
- [ ] **Step 3: Run the cheap checks:** `uv run pytest tests/docs/test_doc_consistency.py tests/unit/test_stage5a_glue_pin.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider`.
- [ ] **Step 4: Commit** `tests/unit/test_stage4_exit_no_python_ship_pass.py tests/unit/test_stage5a_glue_pin.py CLAUDE.md docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md docs/superpowers/specs/2026-11-16-native-app-stage5b-fire-design.md native/src/host/host_bindings.cc`. Message: `test(stage5): exception (b) leaves the Stage 4 exit; docs`.

---

### Task 10: Mark's launch batch

The controller runs this only with Mark's consent, asked once.

**Part A**, on the 5b tip, before it merges onto the Stage 5 line:

```bash
uv run pytest tests/integration/test_native_ai_ab.py tests/integration/test_golden_fights.py tests/integration/test_stage3e_stock_counters.py tests/host/test_wings_tree.py tests/host/test_qb_km_targeting.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "k1_gameloop or sdk_dumb_fire" -p no:cacheprovider
```

**Part B**, on `ws/native-app-stage5-ai-glue` after Task 9: Part A again, then `uv run pytest tests/unit/test_stage4_exit_no_python_ship_pass.py -p no:cacheprovider`.

- [ ] **Step 1:** Run Part A. Expected: all pass, and no golden or A/B expectation moved. A moved expectation is BLOCKED (B12): report the diff, and change nothing.
- [ ] **Step 2:** After Task 9, run Part B. Expected: PASS. Any new plain grower goes back to Task 9 (native, or REMAINING with a reason).
- [ ] **Step 3:** Record each result in the 5b spec's §7 Outcome, with commit hash and date. Commit that file alone. Message: `docs(stage5b): launch batch results`.
