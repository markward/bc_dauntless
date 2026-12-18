# Native App Stage 5a: the AI walk's glue goes native — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The native AI walk (`native/src/host/aitree.{h,cc}`) stops calling our engine Python per AI ship per tick: the death check, the node getters, the SelectTarget / FireScript call sites, the script-step wrapper, our avoidance and ManagePower wrappers, the walk state and our patch-honouring gates all go native, with the frozen oracle and the A/B unmoved.

**Architecture:** Each callback becomes C in the walk (a row getter, an attribute read, a C-side gate, a direct call), in spec §2 order. The frozen Python oracle (`tests/helpers/ai_walker_oracle.py`) keeps its bodies; the differential harness (`tests/helpers/ai_walk_diff.py`) changes in the same commit as each port, logging a glue call only where both sides still make it and comparing the rest by effect. Task 6 is split in three reviewer gates: the seams (6a), the walk state (6b), the two App-ish gates (6c).

**Tech Stack:** C++ (`native/src/host/`, module `_dauntless_host`), CPython 3.11 C API, Python engine (`engine/appc`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md` (rulings R1-R10). **Recon:** session scratchpad `s5-recon/{A-glue-callbacks,B-tests-contracts,C-builder-check}.md`.

## Global Constraints

- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage5-ai-glue`. Run everything from there.
- Never launch the game: no `./build/dauntless`, `tools/golden_ab.py`, headless missions, perf runs, `tests/host/*`, golden fights, or any test that loads `engine.dev_missions.combat_stress` / an SDK mission through the host. Every such test is run ONLY in Task 9, with Mark's consent. Edits to launch tests are allowed in earlier tasks; running them is not.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths; commit with `git commit -F <file>` (message file in the session scratchpad); every message ends `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never commit to main.
- Temporary mutation: `cp f /tmp/bak` → mutate → run → `cp /tmp/bak f` → `diff` (byte-identical). Never restore via git.
- Build: `cmake --build build -j 6 --target dauntless _dauntless_host`. Never reconfigure, never change BUILD_TYPE, never bare `-j`.
- Tests: `uv run pytest <named files> -p no:cacheprovider`. Never a directory, never an empty file list, never `uv run --active`, never a gate script. Tree guards every task: `tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`. Don't run Python from the scratchpad root.
- `tests/unit/test_ai_walk_differential.py` holds three launch tests: always run it with `-k "not k1_gameloop and not sdk_dumb_fire"`. `tests/unit/test_stage3e_roster_handles.py` holds one: run it with `-k "not head_on_stock_scenes"`.
- R5: no golden or A/B expectation moves. A task that would move one stops and reports BLOCKED. Never baseline, skip or xfail a failing test.
- R6: the oracle's walker BODIES never change. Only its `install` helper may change (which globals it restores). The harness changes in the same commit as the port that needs it.
- Appc contract (SIG-235): no switch, fallback or per-call gate honouring a Python override of an App method. Kept (SDK-forced): `ai_native.preprocessor_is_stock` and the EvalFunc / condition / SDK script calls.
- 5b runs in parallel in another worktree. Do NOT touch: `host_bindings.cc` `fire::update`, `engine/appc/weapon_subsystems.py`, `native_combat.py`'s K1 entry, `ai_optimized._fire_update`, the BODY of `ai_driver._sync_fire_script_target_subsystem`. (`ai_driver.py` and `ai_optimized.py` are shared files: edit only the regions named here.)
- Each task updates the `aitree.h` paragraph its change invalidates (divergence list included); Task 8 does the final pass.
- Label every constraint you add in code or docs: SDK-forced, our design, or platform.

## Rulings this plan adds (spec gaps; each is ours unless marked)

- **P1 (timing).** The walk stops calling `IsInterruptable` in Task 2, so the scenes that depend on that call (the instance-level `IsInterruptable` override in `_escape_scene`, :524-535; the `IsInterruptable` markers in `_injected_scene`) change in Task 2, not Task 6 as spec §2.6 lists.
- **P2 (foreign objects).** The native `_status` read (6c) applies to `TGCondition` instances, and the native `SetActive`/`SetInactive` edge applies to `ArtificialIntelligence` instances. Any other object in a condition list or a reached list (test doubles only, the same set R9 keeps for dispatch: `_Node`, `_Foreign`, `_ProbeRoot`, `_Cond`, `_StubCond`) has its `GetStatus()` / `SetActive()` / `SetInactive()` called, as today. This is a type test, not an override check: an override on a `TGCondition` or `ArtificialIntelligence` subclass is NOT honoured.
- **P3 (walk-state lifetime).** Spec §2.6 says the C state "holds none past a root's end". Python's globals hold a root's lists until the NEXT root walk rebinds them, and the differential pins those finaliser points (`_lifetime_scene`, R10). So the C state is reset field by field at each root walk's start, in Python's order. It is dropped (a) when `aitree_tick_all` returns (where `loop.py` called `release_root_scratch()`) and (b) by `aitree_release_walk_state()` (the test reset). The harness drops the oracle's globals at the same point on the Python side.
- **P4.** `_focus_depth` becomes one process-wide C counter (`aitree_focus_depth()`). The oracle's walk globals (`_focus_depth`, `_ooa_cache`, the four lists, and `ship_death` from Task 1) are restored by `oracle.install`, fresh objects each install.
- **P5.** R9's per-type kind cache holds strong references to the types. It is cleared by `aitree_kind_cache_clear()`, which the conftest reset calls next to `_DISPATCH_BY_TYPE.clear()`.
- **P6.** R1 also deletes every test that pins a `GetStatus` override being honoured, not only `FlakyCond`: `_custom_status_scene` (:1465) and six `test_conditional_eval_memo.py` tests. The harness's default instance wrappers on `GetStatus` / node `SetActive` / `SetInactive` would be bypassed, so they go too, with the `wrap_condition_status` / `wrap_node_activation` flags.
- **P7.** The `_out_of_action` log entries were the differential's "this ship was walked" marker. From Task 1 the marker is the root node's `GetShip` call, which both walkers make first at every dispatch. The harness wraps it on every ship's current root as `"root.GetShip"`, with `who` = the ship.
- **P8.** Tests outside the differential that patched `tick_ai` to see the roster's walks observe the roster's `GetAI` call instead. The native roster calls `ship.GetAI()` exactly once before each root walk, and the nearest Python frame of that call is `tick_all_ai`'s (helper `tests/helpers/ai_walk_spy.py`, Task 6a).
- **P9.** Spec §2.6 is split into 6a (seams and dispatch), 6b (walk state) and 6c (the GetStatus and activation gates). The seams go FIRST, because a patched reconciler reads the module-global lists.

## Review Focus

1. A node whose `_ship` is not a `DamageableObject` (a Waypoint, a Planet, a test fake that defines `IsDying`): the walk treats it as alive. Pinned in Task 1 (`test_a_non_damageable_ship_is_walked_as_alive`).
2. A grafted subtree whose nodes drive another ship (`HelmMenuHandlers.OverrideAIInternal`'s `AddAI(pOldAI)`): each ship gets its own death verdict within one root walk. Task 1 (`test_a_grafted_subtree_of_another_ship_uses_its_own_verdict`).
3. A mod or test that replaces the SDK's `AvoidObstacles.Update`, or shadows `Update` on an instance: that replacement still runs, because only our wrapper frames are skipped. Task 5 (`test_a_patched_sdk_avoid_update_is_what_runs`, `test_an_instance_level_update_is_still_called`).
4. An exception raised by the reporter itself (a node whose `GetName` raises), and a `BaseException` from a script: each propagates exactly as Python's `except Exception` block would let it. The reporter's own error also carries the script error as `__context__`. Task 4.
5. Objects in the tree that are neither `ArtificialIntelligence` nor `TGCondition` (P2): their own `SetActive` / `GetStatus` are still called. A walk-state lifetime that is not the oracle's (a finaliser at a different point) is caught by the differential's lifetime scenes. Tasks 6b and 6c.

## File map

| File | Tasks | What changes |
|---|---|---|
| `native/src/host/aitree.cc` / `aitree.h` | 1-6c, 8 | every port; header divergences |
| `native/src/host/method_getters.cc`, `getters_rows.cc`, `getters_internal.h` | 2 | three node getters in `kFixed` |
| `engine/appc/c_getters.py`, `engine/appc/ai.py` | 2, 4 | getter table rows; bodies deleted; a comment |
| `engine/appc/ai_driver.py` | 4, 6a, 6b, 6c | `_report_script_error`; forwarders/gates/globals deleted |
| `engine/appc/ai_optimized.py` | 5 | class flags on the phased avoidance class and ManagePower |
| `engine/core/loop.py`, `tests/conftest.py` | 6a, 6b | release and cache-clear calls |
| `tests/helpers/ai_walk_diff.py` | 1-6c | harness (R6) |
| `tests/helpers/ai_walker_oracle.py` | 1, 6b | `install` restores globals; frozen `release_root_scratch` |
| `tests/helpers/oracle_app_getters.py` | 2 | `NODE_GETTERS` frozen bodies |
| `tests/helpers/ai_walk_spy.py` | 6a | roster-walk spy (P8) |
| `tests/helpers/sdk_ai_world.py` | 7 | `_world` moved from the SDK differential |
| `tests/unit/test_stage5a_*.py` | 2, 3, 5, 6b, 6c, 7 | new tests |

---

### Task 1: the death check in C

**Files:**
- Modify: `native/src/host/aitree.cc` — `dispatch_impl` (:3670-3750) replaces `ship_death._out_of_action(ship)` (:3726-3733); `Names` drops `ship_death` / `out_of_action` (:106-107, :242-243); new counter + binding.
- Modify: `native/src/host/aitree.h` — Python surface list; divergence note.
- Modify: `tests/helpers/ai_walker_oracle.py` — `install` also restores `ship_death` (the module) on ai_driver.
- Modify: `engine/appc/ai_driver.py` — drop `from engine.appc import ship_death` (:34-38, its comment included); nothing else in the module uses it.
- Modify: `tests/helpers/ai_walk_diff.py` — delete `_DeathProxy` and its binding (:385-399); add the `root.GetShip` walk marker (P7); add `walked_ticks(rec, ship_name)`; docstring (:45-51, :79-87).
- Modify: `tests/unit/test_ai_walk_differential.py` — markers; `_escape_scene` case 4 deleted; `_ooa_scene` rewritten.
- Rewrite: `tests/unit/test_out_of_action_slot.py` (real ships; its `_Ship` fake is not a `DamageableObject`).
- Untouched: `tests/unit/test_native_start_firing.py:512`. It reaches `_out_of_action` through `subsystems._is_offline` on the StartFiring path, not through the walk. `ship_death._out_of_action` keeps its Python body for its other callers (R2).

**Interfaces:**
- Produces: `_dauntless_host.aitree_death_checks() -> int`, process-lifetime count of native death computations (cache misses).
- Produces: the harness entry `("call", "root.GetShip", ("obj", "ShipClass", name), ...)` and `awd.walked_ticks(rec, name) -> list[int]` (ticks whose log has that entry for ship `name`). Later tasks use both.
- The `_ooa_cache` module global stays in this task (spec §2.1). Its slot 1 now holds `True` / `False`.

- [ ] **Step 1: Write the failing tests** (rewrite `tests/unit/test_out_of_action_slot.py`, keeping its `_Node` foreign type and handler fixture; ships are `ShipClass()` set dying with `SetDying(1)`, dead with `SetDead()`)

```python
def test_a_live_ship_ticks_and_a_dying_one_does_not(): ...   # US_ACTIVE / US_DONE, ticks 1 / 0
def test_a_dead_ship_is_out_of_action(): ...                  # SetDead() -> US_DONE
def test_a_life_time_below_the_threshold_is_dying(monkeypatch):
    ship.SetLifeTime(5.0); assert tick_ai(node, 0.0) == US_DONE
    monkeypatch.setattr(objects, "DYING_THRESHOLD", 1.0)       # read at call time
    assert tick_ai(node, 0.0) == US_ACTIVE
def test_two_ships_in_the_same_tick_do_not_share_the_slot(): ...
def test_a_ship_that_dies_between_root_ticks_is_seen_on_the_next_one(): ...
def test_a_ship_that_revives_between_root_ticks_is_also_seen(): ...   # SetDying(0)
def test_one_death_check_per_ship_per_root_tick():
    before = _h.aitree_death_checks(); tick_ai(parent, 0.0)   # parent + child, same ship
    assert _h.aitree_death_checks() - before == 1
def test_a_grafted_subtree_of_another_ship_uses_its_own_verdict():
    # parent on live A contains a node on dying B: B's node is US_DONE (never ticked), A's runs
    assert parent.ticks == 1 and grafted.ticks == 0
def test_a_non_damageable_ship_is_walked_as_alive():
    # a Waypoint as _ship, and a plain class whose IsDying() returns True: both tick
def test_the_walk_never_calls_out_of_action(monkeypatch):
    monkeypatch.setattr(ship_death, "_out_of_action", _raise)
    assert tick_ai(node, 0.0) == US_ACTIVE
```

- [ ] **Step 2: Run them, expect FAIL** (`aitree_death_checks` missing; the fakes and the patched `_out_of_action` still reach Python).

Run: `uv run pytest tests/unit/test_out_of_action_slot.py -p no:cacheprovider`

- [ ] **Step 3: Implement the native death check in `dispatch_impl`**

Write `int death_check(PyObject* ship)` returning 1 / 0 / -1. If `PyObject_TypeCheck(ship, DamageableObject)` fails, the answer is 0 (take `DamageableObject` once from `engine.appc.objects` and hold it). Otherwise call `is_dying(ship, nullptr)`, then `is_dead(ship, nullptr)` (`getters_internal.h`). Evaluate both, in that order, each truth-tested once. The answer is `dying || dead`. `IsDying` keeps reading `DYING_THRESHOLD` at call time, because the getter already does. Store `Py_True` / `Py_False` in `_ooa_cache[1]` at the same statement positions as today. Increment the counter on each computation. Add the binding `aitree_death_checks`. Label: our design. The SDK cannot see the call.

- [ ] **Step 4: Harness and oracle (R6, same commit)**

1. `ai_walk_diff.install_glue`: delete `_DeathProxy`. The oracle side now calls the real `ship_death._out_of_action`, unlogged, through the `ship_death` that `oracle.install` restores.
2. `_Recorder.instrument()` and `_instrument_new`: wrap `GetShip` on each ship's current root (P7).
3. `test_ai_walk_differential.py`: replace every `("call", "_out_of_action")` match with `("call", "root.GetShip")` (:569, :635, :692-694 → `awd.walked_ticks`, :1071, :1103, :1245, :1976, :2584).
4. `_escape_scene`: delete case 4 (`flaky_ooa`, :539-552). The expected escapes become `["ValueError", "_Boom", "_Boom"]`, with `_Boom` from `["GetNextUpdateTime", "IsInterruptable"]`.
5. `_ooa_scene` (:1937-1972): drop the patched `ooa` and its `_Status` probes, and kill X with `x.SetDying(1)` at tick 40 in `step`. Keep the nested Y walk and the `_ooa_cache[0] = None` poke.
6. `test_the_out_of_action_slot`: assert X's walked ticks cover 0..39 and that `ship.ClearAI` happens once. Drop the `del status` assertion: those probes existed only through the patched function.

- [ ] **Step 5: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_out_of_action_slot.py tests/unit/test_ship_death.py tests/unit/test_ai_sdk_scripts_differential.py tests/unit/test_ai_due_time_walking.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `git add` the files above explicitly. Message: `perf(stage5a): the AI walk decides out-of-action in C`.

---

### Task 2: node getters as C descriptors; the walk reads `_interruptable` and `_script_instance`

**Files:**
- Modify: `native/src/host/getters_rows.cc` (or a new section beside the death family) and `getters_internal.h` — three getter functions.
- Modify: `native/src/host/method_getters.cc` — `kFixed` rows `ArtificialIntelligence.IsInterruptable`, `.HasFocus`, `.IsPaused`.
- Modify: `engine/appc/c_getters.py` — `_node_getters()` appended to `_fixed()`.
- Modify: `engine/appc/ai.py` — delete the bodies at :519 (`HasFocus`), :522 (`IsPaused`), :544 (`IsInterruptable`). `IsActive` (:518) stays Python. `install(ArtificialIntelligence)` at :717 already runs.
- Modify: `native/src/host/aitree.cc` — `preprocessing_impl` :3483-3500 reads `contained._interruptable`; `plain_impl` :2425-2430 reads `ai._script_instance`, calling `GetScriptInstance()` only when it is None.
- Modify: `tests/helpers/oracle_app_getters.py` — `NODE_GETTERS`: the three deleted bodies, verbatim.
- Modify: `tests/helpers/ai_walk_diff.py` — `_NODE_METHODS` drops `IsInterruptable`. `GetScriptInstance` is logged only when `node.__dict__.get("_script_instance") is None` at entry (a `gate` argument on `_wrapper`).
- Modify: `tests/unit/test_ai_walk_differential.py` — P1: delete `_escape_scene` case 3 (:524-536), so escapes are `["ValueError", "_Boom"]` and `_Boom` from `["GetNextUpdateTime"]`. In `_injected_scene`, both handlers mark with `awd.mark(owner, "gate")` instead of calling `ai.IsInterruptable()`, and the test counts marks.
- Create: `tests/unit/test_stage5a_node_getters.py`.

**Interfaces:**
- Produces: `ArtificialIntelligence.IsInterruptable` / `HasFocus` / `IsPaused` as fixed C descriptors (`type(...).__name__ == "method_descriptor"`). Each returns `int` 1 or 0, as `1 if self.<_attr> else 0` would.
- Produces: the harness `_wrapper(name, who, fn, after=None, gate=None)`. When `gate(args)` is false at entry, it calls through without logging. Task 3 reuses it.

- [ ] **Step 1: Write the failing tests** (`test_stage5a_node_getters.py`, in the style of `test_stage4b_row_getters.py`)

```python
@pytest.mark.parametrize("method,attr", [("IsInterruptable", "_interruptable"),
                                         ("HasFocus", "_has_focus"), ("IsPaused", "_paused")])
def test_each_is_a_fixed_c_descriptor_and_its_body_is_gone(method, attr): ...
@pytest.mark.parametrize("value", [True, False, 0, 1, 2, "", "x", None, 0.0])
def test_each_is_the_recorded_answer(method, attr, value):
    node.__dict__[attr] = value
    got = getattr(node, method)(); assert got == NODE_GETTERS[method](node) and type(got) is int
def test_a_missing_attribute_raises_like_the_body(): ...        # AttributeError text equal
def test_a_raising_truth_test_propagates(): ...                 # __bool__ raising
def test_a_subclass_override_wins(): ...
def test_the_walk_reads_interruptable_without_the_method(monkeypatch):
    monkeypatch.setattr(ArtificialIntelligence, "IsInterruptable", _raise)
    # active non-interruptable contained child still bypasses; interruptable one does not
def test_the_walk_reads_the_script_instance_without_the_method(monkeypatch):
    monkeypatch.setattr(PlainAI, "GetScriptInstance", _counting)
    # instance set: 0 calls over 5 ticks; _script_instance None: called once, then 0
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_stage5a_node_getters.py -p no:cacheprovider`

- [ ] **Step 3: Implement.**
  - The getters: `PyObject_GetAttr(self, "<attr>")`, then `PyObject_IsTrue`, then `PyLong_FromLong`. Errors propagate, and nothing checks for overrides (R4).
  - The walk's bypass: `PyObject_GetAttr(contained, "_interruptable")`, truth-tested once.
  - `plain_impl`: `inst = PyObject_GetAttr(ai, "_script_instance")`. If it is `None`, then `inst = ai.GetScriptInstance()`.
  - Update the `aitree.h` note: the walk no longer calls `IsInterruptable`, so an override is not seen (Appc contract).

- [ ] **Step 4: Harness (R6, same commit)** as listed in **Files**. The oracle stays unchanged: it calls `contained.IsInterruptable()`, which is now the C getter with the same answer.

- [ ] **Step 5: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_stage5a_node_getters.py tests/unit/test_c_getters.py tests/unit/test_ai_primitives.py tests/unit/test_interruptable_bypass.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `perf(stage5a): node getters in C; the walk reads _interruptable and _script_instance`.

---

### Task 3: the SelectTarget and FireScript call sites gate in C

**Files:**
- Modify: `native/src/host/aitree.cc` — `preprocessing_impl` :3406-3426: after the existing DamageEvent / pCodeAI guard, `getattr_or(inst, "_dauntless_codeaiset_done", Py_False)`, truth-tested; skip the call when true. :3542-3548: call `_sync_fire_script_target_subsystem` only when `lookup_attr(inst, "lWeapons")` finds it and `"idTargetedSubsystem"` is a key of `getattr(inst, "__dict__", {})`. The order and semantics are exactly the first two statements of `ai_driver.py:438-441`, and `hasattr` swallows only AttributeError. Both names are still called by module-global name when the gate passes (R8 class ii).
- Modify: `tests/helpers/ai_walk_diff.py` — `glue_gate(name, args) -> bool` (module function); `install_glue` logs these two only when `glue_gate` is true at entry.
- Modify: `tests/unit/test_ai_walk_differential.py`:
  - `_SelectLike` (:2692) starts uninitialised.
  - `_glue_escape_scene`: the flaky `_ensure` counts and raises only when `glue_gate` holds and never calls the original, so the sentinel stays unset and both sides call it every visit. Its `Pre` instance gets `lWeapons = []` and `__dict__["idTargetedSubsystem"] = None`, so `_sync` is called on both sides.
  - `_sink_scene`: `through` marks only when `awd.glue_gate(name, a)`, and the SelectTarget-shaped instance (:2110-2113) starts with the sentinel unset.
- Create: `tests/unit/test_stage5a_glue_gates.py`.

**Interfaces:**
- Produces: `awd.glue_gate(name: str, args: tuple) -> bool`.
  - `"_ensure_select_target_initialized"`: `not getattr(args[0], "_dauntless_codeaiset_done", False)`.
  - `"_sync_fire_script_target_subsystem"`: the `lWeapons` / `idTargetedSubsystem` test.
  - Any other name: `True`.

- [ ] **Step 1: Write the failing tests** (`test_stage5a_glue_gates.py`; count calls by monkeypatching the two ai_driver names, which stay patchable under R8 class ii)

```python
def test_an_initialised_select_target_is_not_called(): ...      # 10 ticks -> 1 call (the real one sets the sentinel)
def test_an_uninitialised_one_is_called_every_visit(): ...      # stub that never sets it -> 10 calls
def test_the_sentinel_is_read_with_getattr_semantics(): ...     # class __getattr__ answering it True -> 0 calls
def test_sync_is_called_only_for_a_firescript_shaped_instance(): ...
    # lWeapons as a class attr + idTargetedSubsystem in __dict__ -> called; id only as class attr -> not
def test_an_attribute_error_from_lweapons_reads_as_absent(): ... # property raising AttributeError -> not called
def test_another_error_from_lweapons_escapes(): ...              # property raising RuntimeError -> escapes tick_ai
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_stage5a_glue_gates.py -p no:cacheprovider`
- [ ] **Step 3: Implement** in `aitree.cc` as listed. The `_sync` body is untouched (5b).
- [ ] **Step 4: Harness and differential edits (R6, same commit)** as listed.
- [ ] **Step 5: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_stage5a_glue_gates.py tests/unit/test_ai_driver_fire_script_init.py tests/unit/test_select_target_forceupdate_drops_cloaked.py tests/unit/test_set_index_targeting.py tests/unit/test_ai_driver_subsystem_target_sync.py tests/unit/test_sensor_media.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `perf(stage5a): SelectTarget init and FireScript sync gated in the walk`.

---

### Task 4: the script step is a direct call; Python only reports

**Files:**
- Modify: `engine/appc/ai_driver.py` — new `_report_script_error`; `_run_script_step` (:123-152) reimplemented on it.
- Modify: `native/src/host/aitree.cc`:
  - `run_script_step` (:1673-1680) calls `call` directly.
  - `preprocessing_impl` :3517-3530 calls `bound(gt + 1.0)` or `bound()` directly. The addition sits inside the guarded region, as it did inside the lambda.
  - Delete the `EndTimeCall` type (:1544-1625).
  - The focus hooks (:2030, :2178) already go through the helper.
  - Drop `Names::run_script_step`.
- Modify: `engine/appc/ai.py:452` (comment) and `aitree.h` (the `_run_script_step` paragraph and a divergence: the printed traceback has no `_run_script_step` frame).
- Modify: `tests/unit/test_ai_walk_differential.py` — `_PATCHABLE` drops `"_run_script_step"`, because the walk no longer calls it.
- Modify: `tests/unit/test_ai_script_exception_guard.py` — new tests.

**Interfaces:**
- Produces: `ai_driver._report_script_error(ai, exc_type, exc, tb) -> None`. It keeps today's policy exactly: it records `ai._last_script_error = (exc_type.__name__, str(exc))`, dedups on `(ai.GetID(), exc_type.__name__)`, prints the header line unchanged, then calls `traceback.print_exception(exc_type, exc, tb, file=sys.stderr)`. The walk calls it by module-global name (R8 class ii).
- The native error path, when the step raises: if the error matches `Exception`, fetch (type, value, tb). Set the value as the thread's handled exception (`PyErr_GetHandledException` / `PyErr_SetHandledException`, restored after), call the reporter, and return None. An error that is a `BaseException` but not an `Exception` propagates. This handled-exception arrangement means `sys.exc_info()` and the implicit `__context__` are what Python's `except` block gives.

- [ ] **Step 1: Write the failing tests** (append to `test_ai_script_exception_guard.py`)

```python
def test_the_traceback_shows_the_script_frame(capfd):
    ...; assert "in Update" in err and 'raise RuntimeError("scripted failure")' in err
def test_the_walk_does_not_enter_run_script_step(monkeypatch):
    monkeypatch.setattr(ai_driver, "_run_script_step", _raise)  # raising + normal leaves still tick
def test_a_base_exception_escapes_unrecorded():
    class _Stop(BaseException): ...
    with pytest.raises(_Stop): tick_ai(plain, 0.0)
    assert "_last_script_error" not in plain.__dict__
def test_a_dendtime_preprocessor_gets_game_time_plus_one(): ...  # arg == 2.0 at game_time 1.0, a float
def test_an_error_in_the_reporter_chains_the_script_error(monkeypatch):
    # node whose GetName raises KeyError: tick_ai raises KeyError, __context__ is the RuntimeError
def test_a_raising_got_focus_is_reported_once(capfd): ...
def test_run_script_step_keeps_the_policy_for_python_callers(capfd): ...  # direct call: None, recorded, printed
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_ai_script_exception_guard.py -p no:cacheprovider`
- [ ] **Step 3: Implement** as listed. The oracle stays unchanged: it calls `_run_script_step`, which is now built on the same reporter.
- [ ] **Step 4: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_ai_script_exception_guard.py tests/unit/test_ai_driver_got_focus.py tests/unit/test_ai_driver_focus_loss.py tests/integration/test_ai_driver_preprocess_arg.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 5: Commit** — `perf(stage5a): script steps run without a Python wrapper frame`.

---

### Task 5: our avoidance and ManagePower wrappers leave the step

**Files:**
- Modify: `engine/appc/ai_optimized.py`:
  - `_phased_avoidance_class` (:537-592) sets class attributes `_dauntless_avoid_base = base` (the SDK class) and `_dauntless_avoid_next = base_next_update` (the SDK `GetNextUpdateTime` captured at class build, possibly None).
  - `ManagePower` (:116) gets `_dauntless_walk_kind = "manage_power"`.
  - No other edit. Class identities, `functools.wraps` and the `globals()` registration stay. `_fire_update` is not touched.
- Modify: `native/src/host/aitree.cc` — `preprocessing_impl`'s due branch (:3511-3560), for `method == "Update"`:
  - **ManagePower** (`_PyType_Lookup(Py_TYPE(inst), "_dauntless_walk_kind")` is the str `"manage_power"`, and neither `"Update"` nor `"GetNextUpdateTime"` is a key of `inst.__dict__`): result `PS_NORMAL`, interval `3.0`, no Python call.
  - **Phased avoidance** (`_PyType_Lookup(Py_TYPE(inst), "_dauntless_avoid_base")` non-NULL, no `"Update"` key in `inst.__dict__`), inside the Task 4 guarded region:
    1. Read `engine.core.frame_profiler._enabled` at call time. When it is true, wrap the next two steps in `frame_profiler.scope("ai.avoid")`'s `__enter__` / `__exit__`, passing the exception info to `__exit__`. When it is false, do nothing extra. (Our design: the off path's generator had no effect.)
    2. Look up `PyObject_GetAttr(base, "Update")` at call time and call it with `(inst, gt + 1.0)` when the arity is at least 1, else `(inst,)`.
    3. If `result == PS_DONE` (`PyObject_RichCompare`, truth-tested), the result is `PS_NORMAL`.
  - **Phased `GetNextUpdateTime`** (no `"GetNextUpdateTime"` key in `inst.__dict__`):
    1. `delay = _dauntless_avoid_next(inst)` if it is not None, else `0.0`.
    2. If `inst.__dict__.get("_avoid_phase_applied")` is truthy, the interval is `delay`.
    3. Otherwise set `inst.__dict__["_avoid_phase_applied"] = True`, then the interval is `delay * factor` (`PyNumber_Multiply`), where `factor` is `_phase_factor` in C.
  - **`_phase_factor` in C:**
    1. Find the key: `pCodeAI` from `inst.__dict__`, then `getattr(..., "GetShip", None)`. If that is callable, call it; any `Exception` reads as None. Then call `GetObjID()`; any `Exception` reads as None. The key is `abs(id)` only for an exact `int` that is not a `bool`. Otherwise increment `ai_optimized._PHASE_FALLBACK[0]`, read at call time, and use the new value.
    2. Hash: `PyLong_AsUnsignedLongLongMask(key)` masked to 32 bits, then the avalanche of `ai_optimized.py:251-255`.
    3. The factor is `((h % 16) + 1) / 16.0`.
  - The arity probe and `_preprocess_arity_cache` are unchanged. Instances without a flag take today's path.
- Modify: `tests/helpers/ai_walk_diff.py`:
  - `_instrument_node` wraps neither `Update` nor `GetNextUpdateTime` on a flagged instance.
  - For a phased one, it wraps `base.Update` at class level once per run (`mp.setattr`), as `"sdk.AvoidObstacles.Update"`, so both sides log the SDK call.
  - Docstring updated.
- Create: `tests/unit/test_stage5a_preprocessor_kinds.py`.

**Interfaces:**
- Consumes: Task 4's guarded direct call.
- Produces: the class flags above. 5b and 5c read nothing of this.

- [ ] **Step 1: Write the failing tests**

```python
def test_phased_avoidance_runs_the_sdk_update_with_no_wrapper_frame(): ...
    # sys.setprofile: Phased.Update and non_lethal.Update code objects never entered; SDK Update entered
def test_a_patched_sdk_avoid_update_is_what_runs(monkeypatch): ...      # Review Focus 3
def test_an_instance_level_update_is_still_called(): ...                 # Review Focus 3
def test_ps_done_maps_to_normal_without_python(): ...                     # node stays ACTIVE, _last_preprocess_status == PS_NORMAL
@pytest.mark.parametrize("obj_id", [0, 1, 7, 37, 2**31 - 1, 2**31, 2**40, -5])
def test_the_native_phase_factor_is_the_recorded_factor(obj_id): ...             # first interval == delay * ai_optimized._phase_factor(twin)
def test_the_fallback_counter_advances_as_recorded(): ...                 # no pCodeAI / bool id / raising GetShip
def test_only_the_first_reschedule_is_phased(): ...
def test_manage_power_makes_no_python_call(): ...                         # setprofile: 0 entries; due += 3.0; PS_NORMAL
def test_the_ai_avoid_scope_is_recorded_when_profiling(monkeypatch): ...  # frame_profiler._enabled True -> "ai.avoid" counted
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_stage5a_preprocessor_kinds.py -p no:cacheprovider`
- [ ] **Step 3: Implement** as listed. Update the `aitree.h` divergence notes: our wrapper frames are not entered, a patch of `Phased*.Update` / `*_NonLethal.Update` / `ManagePower.*` is not seen, and an SDK patch or an instance shadow is still seen.
- [ ] **Step 4: Harness (R6, same commit)** as listed.
- [ ] **Step 5: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_stage5a_preprocessor_kinds.py tests/unit/test_avoid_obstacles_sdk_cadence.py tests/unit/test_avoid_obstacles_engine_node.py tests/unit/test_preprocess_done_is_lethal.py tests/unit/test_ai_driver.py tests/unit/test_native_avoid_scan.py tests/integration/test_avoid_cadence_still_clears.py tests/integration/test_fed_attack_survives_power_management.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `perf(stage5a): avoidance and ManagePower steps skip our wrapper frames`.

---

### Task 6a: the walk's seams go: forwarders run native, dispatch by type (R1, R8, R9)

**Files:**
- Modify: `native/src/host/aitree.cc`:
  - Every class (i) call runs its native body directly, with no `load_global` and no stock check:
    - `tick_ai`: roster :728-735, `tick_stmt`, `tick_attr_stmt`, `run_tick`.
    - `_dispatch_ai`: `tick_impl` → `dispatch_impl`.
    - The S2 names: :1907-1955.
    - The three reconcilers and `_dispatch_lost_focus` / `_focus_instance_of` inside them: `reconcile_stmt`, `flush_stmt`.
    - `_queue_got_focus`, `_retain_subtree_focus`, `_dispatch_priority_child`.
    - `_note_due`: `note_due_attr_stmt`, `note_due_value`.
    - `_note_due_ret`: `note_due_ret_test`, its body inlined.
  - Delete `stock_fn`, `handler_kind`, `routes_native` and the `_STOCK_WALK` / `_STOCK_HANDLERS` names. Keep the helper names `note_due_attr_stmt`, `note_due_value` and `note_due_ret_test`: `test_ai_scheduler_invariants.py` scans for them.
  - `dispatch_impl` (R9):
    1. The kind is the first of BuilderAI, PreprocessingAI, ConditionalAI, PriorityListAI, SequenceAI, RandomAI, PlainAI that `type(ai)` subclasses (`_resolve_dispatch`'s order). Cache it per type, holding strong references (P5).
    2. Only for kind 0 is `_DISPATCH_BY_TYPE` / `_resolve_dispatch` consulted, as today.
    3. With `_AI_BREAKDOWN` set, `_timed_dispatch` receives the ai_driver global `_tick_<kind>` looked up by name (or the foreign handler).
  - New binding `aitree_kind_cache_clear()`.
  - `aitree_run`'s table (:4179-4196) keeps only the seven `_tick_*` and `_dispatch_lost_focus`.
- Modify: `engine/appc/ai_driver.py`:
  - Delete `_stock`, `_STOCK_WALK`, `_STOCK_HANDLERS` (:1007-1025).
  - Delete the forwarders `_dispatch_ai`, `_dispatch_priority_child`, `_queue_got_focus`, `_focus_instance_of`, `_retain_subtree_focus`, `_reconcile_focus`, `_flush_pending_got_focus`, `_reconcile_active`, `_condition_statuses`, `_any_condition`. No engine or tool code calls them (verified: `grep -rlw` over engine/ tools/ App.py finds only `_dispatch_lost_focus`, from `ships.py:402`). Delete the bindings `aitree_condition_statuses` / `aitree_any_condition` if, after that, nothing but `ai_driver` names them (grep tests/ first; keep a binding a test calls directly).
  - Keep `tick_all_ai`, `tick_ai`, the seven `_tick_*`, `_dispatch_lost_focus`, `_refresh_conditional_status`, `_eval_conditional`, `_note_due`, `_note_due_ret`, `_resolve_dispatch`, `_DISPATCH_BY_TYPE`, `_timed_dispatch` (R7, R9).
  - Rewrite the section comments (:806-830, :985-1006).
- Modify: `tests/conftest.py` — call `_dauntless_host.aitree_kind_cache_clear()` beside `_DISPATCH_BY_TYPE.clear()` (:1734-1745).
- Create: `tests/helpers/ai_walk_spy.py` (P8).
- Modify: `tests/unit/test_ai_no_python_walker.py`:
  - `FORWARDERS` = the kept forwarders.
  - `test_the_native_gate_names_survive` drops the deleted names and `_STOCK_WALK` / `_STOCK_HANDLERS`.
  - New `GONE` entries for every deleted name.
- Modify: `tests/unit/test_ai_scheduler_invariants.py`:
  - :311-332: walks are counted with `ai_walk_spy` instead of a patched stock handler.
  - :414-435: also assert that the reset clears the native kind cache. Install a foreign type's handler, run `conftest._reset_leakable_engine_globals()`, then check that a fresh walk of that type consults `_resolve_dispatch` again (count via a monkeypatched `_resolve_dispatch`).
- Modify: `tests/unit/test_conditional_eval_memo.py` — delete `test_a_patched_eval_conditional_is_called_by_the_refresh` (:655-668).
- Modify (R8 rewrites to an observed effect, through `ai_walk_spy.watch_roster_walks`):
  - `tests/unit/test_stage3e_roster_handles.py` (:225 inside `_trace`, :350, :567, :594, :645).
  - `tests/unit/test_defensive_cloak_suppression.py:38`.
  - `tests/unit/test_stage3e_rowless_refusals.py:146`.
- Modify: `tests/unit/test_ai_walk_differential.py`:
  - **Delete:**
    - `test_a_swapped_s2_forwarder_body_is_honoured` with `_S2_SWAPS` / `_swapped_s2_scene` (:2897-2956).
    - `_midwalk_patch_scene` and its test (:2958-2994).
    - `test_harness_catches_a_native_side_that_runs_the_python_reconciliation` (:2594-2608); no seam can replace the native reconciliation now.
    - The patched stock `PlainAI` handler in `_injected_scene`; the foreign `Gate` type stays.
  - **`_PATCHABLE`** becomes `("_activate_builder", "_ensure_select_target_initialized", "_memoisable_evalfunc")`.
  - **`test_a_stock_walk_never_enters_a_forwarder`:** assert over the kept forwarders, with the count updated.
  - **Rewrite:** `test_harness_catches_a_native_side_that_runs_the_python_walk` and `..._python_s2`. Each step calls `drv.tick_all_ai(t)` and then, on the native side, runs `oracle.clone("_tick_ai_python")` / `oracle.clone("_refresh_conditional_status_python")` on the ship's tree. The same assertion message is expected.
  - **Rewrite:** `_root_lifetime_scene` and `_ai_less_lifetime_scene` (:1251-1345) route `_ProbeRoot` through a `_DISPATCH_BY_TYPE` handler (as `_lifetime_scene` does) instead of a patched `tick_ai`. Re-derive each asserted order from the Python side's log; the oracle is the authority. If the release point now shows the walk-state release rather than the roster's `ai` local, say so in the docstring.

**Interfaces:**
- Produces: `_dauntless_host.aitree_kind_cache_clear() -> None`.
- Produces: `tests/helpers/ai_walk_spy.watch_roster_walks(monkeypatch, ships, on_walk) -> None`.
  - It wraps `GetAI` at instance level on each ship. The wrapper holds only a `weakref.ref` to its ship, so it never keeps a ship alive.
  - It calls `on_walk(ship)` only when `sys._getframe(1).f_code is _ROSTER_CODE`, where `_ROSTER_CODE` is `ai_driver.__dict__["tick_all_ai"].__code__` captured at import.
  - Callers needing roster order install it on each roster's ships before calling `tick_all_ai` (the `_trace` rewrite does this in `all_spy`).

- [ ] **Step 1: Write the failing tests** (`tests/unit/test_stage5a_walk_seams.py`)

```python
def test_a_patched_tick_ai_is_not_called_by_the_roster(monkeypatch): ...    # roster still walks; patch never entered
def test_a_handler_for_a_stock_type_in_dispatch_by_type_is_ignored(monkeypatch): ...
def test_a_foreign_type_still_dispatches_through_dispatch_by_type(): ...
@pytest.mark.parametrize("cls", [the seven, a subclass of each, class Both(BuilderAI, PreprocessingAI)])
def test_the_native_kind_follows_resolve_dispatch(cls): ...   # aitree_walk_counts() kind delta == _resolve_dispatch(cls)'s kind
def test_the_breakdown_hands_timed_dispatch_the_tick_forwarder(monkeypatch): ...
def test_the_roster_spy_sees_each_roster_walk_once_and_no_script_getai(): ...
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_stage5a_walk_seams.py -p no:cacheprovider`
- [ ] **Step 3: Implement** the C and Python changes above. Rewrite the `aitree.h` "S4, THE WALK" and "S3, THE ROOT END" gate paragraphs. A patch of a class (i) name is not seen by the walk (R1, R8); class (ii) names are still looked up per call.
- [ ] **Step 4: Test rewrites (same commit)** as listed.
- [ ] **Step 5: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_stage5a_walk_seams.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_ai_dispatch_cache.py tests/unit/test_ai_due_time_walking.py tests/unit/test_out_of_action_slot.py tests/unit/test_conditional_eval_memo.py tests/unit/test_defensive_cloak_suppression.py tests/unit/test_stage3e_rowless_refusals.py tests/unit/test_ai_detach_clears_focus.py tests/unit/test_ai_driver_focus_handover.py tests/unit/test_ai_driver_leaf_focus.py tests/unit/test_priority_list_refreshes_conditional.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_stage3e_roster_handles.py -k "not head_on_stock_scenes" -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `perf(stage5a): the AI walk's seams are native; dispatch by type`.

---

### Task 6b: the walk state is C++ (R10)

**Files:**
- Modify: `native/src/host/aitree.cc`:
  - **The state.** One process-wide `WalkState`:
    - `depth` (a C long);
    - `ooa_ship`, `ooa_dead`;
    - `reached`, `reached_all`, `reached_all_ids`, `pending` (owned Python list / set objects, as today, so the live-iteration and identity rules of `aitree.h` hold unchanged).
  - **Every read** of the six module globals reads the field instead, at the statement where Python reads the global (each root-end step loads the field when it starts).
  - **Root start** (`tick_impl` :3879-3913): set `ooa_ship = None`, then fresh `reached`, `reached_all`, `reached_all_ids`, `pending`, in that order. Each new object is stored before the old one is released (STORE_GLOBAL's order). A nested root walk therefore replaces the state and the outer root adopts it (R10).
  - **`bump_depth`** (:3849-3859) updates `depth`.
  - **Release.** `tick_all` drops the state (every field to None / empty, `depth` untouched) when the roster returns, normally or with an error (P3).
  - The root's `_focused_preprocessors` / `_active_nodes` stay Python lists stored on the root, as `list(reached)`. `ships._deactivate_ai_tree` and the AI inspector read them.
  - **New bindings:** `aitree_focus_depth() -> int`, and `aitree_release_walk_state() -> bool` (False and no change inside a walk, `depth != 0`; else True when it dropped something).
  - Remove the six names from `Names`.
- Modify: `engine/appc/ai_driver.py` — delete the globals (:66-70), `_ooa_cache` (:199) and `release_root_scratch` (:860-890), with their comments.
- Modify: `engine/core/loop.py` (:55, :67) — drop the `release_root_scratch` import and call.
- Modify: `tests/conftest.py` (:1010-1037) — `dropped = _dauntless_host.aitree_release_walk_state()`. Delete the `_focus_depth = 0` write and update the docstring.
- Modify: `tests/helpers/ai_walker_oracle.py`:
  - `install` restores, fresh per call: `_focus_depth = 0`, `_ooa_cache = [None, False]`, `_reached_this_tick = []`, `_reached_this_tick_all = []`, `_reached_this_tick_all_ids = set()`, `_pending_got_focus = []`, plus Task 1's `ship_death`.
  - Add `release_root_scratch` to `WALKER_NAMES`: the body deleted from ai_driver, verbatim, frozen.
- Modify: `tests/helpers/ai_walk_diff.py`:
  - `_fresh_state` stops setting `_ooa_cache` / `_focus_depth`.
  - The snapshot's `focus_depth` is `ai_driver._focus_depth` on the Python side and `aitree_focus_depth()` on the native side.
  - On the Python side, `counted_entry` calls `ai_driver.release_root_scratch()` (the oracle's) after the roster returns, to match P3.
  - Docstring :79-87.
- Modify: `tests/unit/test_ai_sdk_scripts_differential.py` (`_retire_previous_side`, :97-104) — `_dauntless_host.aitree_release_walk_state()`.
- Modify: `tests/unit/test_ai_tree_teardown_collect.py`:
  - :47-55: native release. A direct `tick_ai` root walk leaves state, so the release returns True, then False.
  - Delete :58-68: the depth can no longer be written from Python.
- Modify: `tests/unit/test_out_of_action_slot.py` and `tests/unit/test_ai_walk_differential.py` (:1954) — drop the `_ooa_cache[0] = None` pokes.
- Modify (launch; edit only): `tests/integration/test_quickbattle_end_frees_battle.py:41` — `_dauntless_host.aitree_release_walk_state()`.
- Modify: `tests/unit/test_ai_no_python_walker.py` — the walk-state names and `release_root_scratch` move to `GONE`.
- Create: `tests/unit/test_stage5a_walk_state.py`.

**Interfaces:**
- Produces: `_dauntless_host.aitree_focus_depth() -> int` and `_dauntless_host.aitree_release_walk_state() -> bool`. Task 7 and the conftest reset use them.

- [ ] **Step 1: Write the failing tests** (`test_stage5a_walk_state.py`; finaliser probes are objects with `__del__` appending to a list)

```python
def test_the_walk_state_is_not_a_module_global(): ...      # none of the six names on ai_driver
def test_focus_depth_is_zero_between_walks_and_after_an_escape(): ...
def test_a_direct_root_walk_keeps_its_state_until_the_next_root_walk(): ...
    # a node dropped from its tree after a direct tick_ai is finalised only when the next root walk starts
def test_the_roster_drops_the_state_when_it_returns(): ...  # the same probe, last ship of tick_all_ai: finalised before it returns
def test_release_walk_state_refuses_inside_a_walk(): ...    # a script Update calling it gets False
def test_release_walk_state_reports_what_it_dropped(): ...
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_stage5a_walk_state.py -p no:cacheprovider`
- [ ] **Step 3: Implement** as listed. Rewrite `aitree.h`'s "The walk state is ai_driver's MODULE GLOBALS" paragraph to describe the C state, its R10 adoption rule and its P3 lifetime.
- [ ] **Step 4: Oracle install, harness and test edits (R6, same commit)** as listed. The oracle's walker bodies are not touched.
- [ ] **Step 5: Build, run, expect PASS.** The differential's `test_a_nested_root_walk_from_the_root_end` and the three lifetime tests must pass unchanged in meaning.

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_stage5a_walk_state.py tests/unit/test_ai_tree_teardown_collect.py tests/unit/test_ai_no_python_walker.py tests/unit/test_out_of_action_slot.py tests/unit/test_loop.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_ai_due_time_walking.py tests/unit/test_conditional_eval_memo.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `perf(stage5a): the AI walk state lives in C++`.

---

### Task 6c: the GetStatus and SetActive/SetInactive gates go (R1, P2, P6)

**Files:**
- Modify: `native/src/host/aitree.cc`:
  - **S2 status read** (the `_STOCK_CONDITION_GETSTATUS` gate, :874-930): a `TGCondition` instance gives `PyObject_GetAttr(c, "_status")`; any other object gets `c.GetStatus()`.
  - **`activation_stmt`** (:2237-2275) on an `ArtificialIntelligence` instance runs the stock body natively. For SetActive:
    1. `v = node._is_active_in_tree` (`PyObject_GetAttr`), truth-tested once; true → done.
    2. Else `node._is_active_in_tree = True` (`PyObject_SetAttr`).
    3. `node._on_activated()` (method call).

    SetInactive mirrors it with `False` and `_on_deactivated`. Any other object gets `node.SetActive()` / `SetInactive()` called (P2).
  - Delete `stock_method_of`, `is_stock_method`, `edge_unchanged` and the three `_STOCK_*` names.
  - The reconcile counter's fourth slot now counts edge tests that found no edge (`test_stock_no_edge_activation_calls_are_skipped_natively` keeps its meaning).
- Modify: `engine/appc/ai_driver.py` — delete `_stock_get_status_shape`, `_same_body`, `_capture_stock`, `_capture_stock_get_status`, `_STOCK_CONDITION_GETSTATUS` (:338-401), the two `_stock_set_*_shape` and `_STOCK_SET_ACTIVE` / `_STOCK_SET_INACTIVE` (:1027-1060), and `import dis` (:23). Keep `import inspect`: the arity probe loads it from these globals.
- Modify: `tests/helpers/ai_walk_diff.py`:
  - Never wrap `GetStatus` on conditions, nor `SetActive` / `SetInactive` on nodes.
  - Delete `wrap_condition_status` / `wrap_node_activation` from `Scene`, `synthetic_scene`, `_wrap_status` and `_wrap_activation`.
  - Docstring :24-43.
- Modify: `tests/unit/test_ai_walk_differential.py`:
  - **Delete:**
    - `_custom_status_scene` with its test (:1465-1526).
    - The `FlakyCond` ship of `_glue_escape_scene` and the `wrap_status` parametrisation; `escaped` becomes `["_ensure_select", "_sync_fire"]`.
    - `test_the_stock_activation_capture_checks_its_shape` (:2321-2354) and `test_without_a_stock_capture_nothing_is_skipped` (:2356-2365).
    - `test_k1_gameloop_ai_trees_with_direct_condition_reads` (a launch, now identical to `test_k1_gameloop_ai_trees`).
    - The `wrap_status` / `wrap_activation` parameters of `_k1_scene` and `_handover_scene`.
  - **Rewrite:**
    - `_patched_activation_scene` keeps only the `Described` data-descriptor and `_Truth` non-bool cases. The subclass override, instance shadow, class patch and `__code__` swap go.
    - `test_the_root_end_runs_its_four_phases_natively_in_order` checks `cond.SetInactive` / `cond.SetActive` positions instead of `node.SetInactive` / `node.SetActive`.
  - Drop the `wrap_condition_status=` / `wrap_node_activation=` / `wrap_status=` keyword everywhere else it is passed.
- Modify: `tests/unit/test_conditional_eval_memo.py` — delete the six override-honouring tests (P6):
  - `test_a_condition_class_with_its_own_get_status_is_called` (:470)
  - `test_an_instance_shadowing_get_status_is_called` (:504)
  - `test_a_class_level_patch_of_get_status_is_called` (:516)
  - `test_a_reassigned_get_status_code_is_called` (~:705)
  - `test_the_stock_get_status_capture_checks_its_shape` (~:727)
  - `test_with_no_stock_get_status_every_get_status_is_called` (~:761)

  The `_Cond` / `_StubCond` / `Probe` doubles are not `TGCondition`s, so their `GetStatus` is still called (P2) and their tests stay.
- Modify: `tests/unit/test_ai_no_python_walker.py` — the deleted names move to `GONE`.
- Create: `tests/unit/test_stage5a_gates_gone.py`.

**Interfaces:**
- Consumes: 6a's native reconcilers and 6b's state. Produces nothing new.

- [ ] **Step 1: Write the failing tests** (`test_stage5a_gates_gone.py`)

```python
def test_an_overriding_get_status_on_a_tgcondition_is_not_called(): ...    # override raises; the refresh reads _status
def test_a_class_patch_of_get_status_is_not_called_by_the_walk(monkeypatch): ...
def test_a_condition_that_is_not_a_tgcondition_has_get_status_called(): ...  # Review Focus 5
def test_an_edge_runs_on_activated_once(): ...      # ConditionalAI: each condition SetActive once in, SetInactive once out
def test_an_overriding_set_active_on_an_ai_node_is_not_called(): ...
def test_a_foreign_non_ai_node_has_its_set_active_called(): ...             # Review Focus 5
def test_is_active_in_tree_goes_through_a_data_descriptor(): ...            # property getter/setter both run
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_stage5a_gates_gone.py -p no:cacheprovider`
- [ ] **Step 3: Implement** as listed. Rewrite `aitree.h`'s `SetActive` skip paragraph, its S2 `GetStatus` paragraph and its divergence entries.
- [ ] **Step 4: Harness and test edits (R6, same commit)** as listed.
- [ ] **Step 5: Build, run, expect PASS**

```bash
cmake --build build -j 6 --target dauntless _dauntless_host
uv run pytest tests/unit/test_stage5a_gates_gone.py tests/unit/test_conditional_eval_memo.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_activation_lifecycle.py tests/unit/test_ai_reparent_activation.py tests/unit/test_ai_detach_clears_focus.py tests/unit/test_priority_list_refreshes_conditional.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
```

- [ ] **Step 6: Commit** — `perf(stage5a): the walk reads condition status and activation edges natively`.

---

### Task 7: the non-launching pin for 5a

**Files:**
- Create: `tests/helpers/sdk_ai_world.py` — `world(target_y=400.0, torpedo=False, n_ships=1) -> (list[ShipClass], ShipClass)`. This is `_world` from `tests/unit/test_ai_sdk_scripts_differential.py:145-210`, moved, with `n_ships` equipped ships (`Ours0..`) around one `Target`.
- Modify: `tests/unit/test_ai_sdk_scripts_differential.py` — import `world` from the helper (its scenes unchanged: `n_ships=1`, names kept `Ours` / `Target`).
- Create: `tests/unit/test_stage5a_glue_pin.py`.

**Interfaces:**
- Consumes: `aitree_release_walk_state()` (6b) between runs; `ai_driver.tick_all_ai`.

- [ ] **Step 1: Write the test.** It passes on this tip; prove it bites by mutation in Step 2.

```python
#: Engine Python the native walk may call DIRECTLY after 5a, keyed
#: (f_globals["__name__"], co_qualname), each with its reason: our glue still
#: called by name behind its C gate, SDK-forced edge hooks on engine classes,
#: and 5b's chain.
ALLOWED = {
    ("engine.appc.ai_driver", "_ensure_select_target_initialized"): "gated: first visit",
    ("engine.appc.ai_driver", "_sync_fire_script_target_subsystem"): "gated: FireScript; body 5b",
    ("engine.appc.ai_driver", "_report_script_error"): "a script raised",
    ("engine.appc.ai_driver", "_activate_builder"): "once per BuilderAI",
    ("engine.appc.ai_driver", "_memoisable_evalfunc"): "once per (node, EvalFunc)",
    ("engine.appc.ai_driver", "fire_ai_done"): "root done",
    ("engine.appc.ships", "ShipClass.ClearAI"): "root done",
    ("engine.appc.ai", "PlainAI.GetScriptInstance"): "_script_instance is None",
    ("engine.appc.ai", "ArtificialIntelligence._on_activated"): "edge",
    ("engine.appc.ai", "ArtificialIntelligence._on_deactivated"): "edge",
    ("engine.appc.ai", "ConditionalAI._on_activated"): "edge",
    ("engine.appc.ai", "ConditionalAI._on_deactivated"): "edge",
    ("engine.appc.ai_optimized", "_non_lethal_class.<locals>.Update"): "FireScript, 5b",
}
LATE_ALLOWED = {("engine.appc.ai_optimized", "_non_lethal_class.<locals>.Update"),
                ("engine.appc.ai_driver", "_sync_fire_script_target_subsystem")}

@pytest.mark.parametrize("n_ships", [4, 8])
def test_a_stock_attack_walk_calls_only_allowed_engine_python(n_ships):
    # n_ships FedAttack trees (AI.Compound.FedAttack.CreateAI(ship, "Target")) via sdk_ai_world;
    # sys.setprofile over 240 ticks of ai_driver.tick_all_ai, plus each ship's motion step;
    # a "call" whose frame.f_back.f_code is tick_all_ai's code and whose f_globals["__name__"]
    # starts "engine." or is "App" is a direct engine callee, keyed as ALLOWED.
    assert set(direct) <= set(ALLOWED), sorted(set(direct) - set(ALLOWED))
    assert direct[("engine.appc.ai_driver", "_ensure_select_target_initialized")] \
        <= n_select_target_nodes
    assert all(_firescript_shaped(a) for a in sync_args)
    late = direct_in_ticks(120, 240)    # the trees are settled: only 5b's chain remains
    assert set(late) <= LATE_ALLOWED, late
```

- [ ] **Step 2: Prove it bites, without rebuilding.** Back up the test file with `cp`, then make two temporary mutations and watch each fail:
  1. Remove `ManagePower`'s flag inside the test (`monkeypatch.delattr(ai_optimized.ManagePower, "_dauntless_walk_kind")`). The walk then calls `ManagePower.Update` / `GetNextUpdateTime` directly, which is not allowed, so the first assertion fails.
  2. Remove the FireScript entry from `LATE_ALLOWED`, so the late assertion fails. This proves the profile sees direct calls.

  Restore with `cp` and prove it with `diff`.
- [ ] **Step 3: Run, expect PASS**

```bash
uv run pytest tests/unit/test_stage5a_glue_pin.py tests/unit/test_ai_sdk_scripts_differential.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
```

- [ ] **Step 4: Commit** — `test(stage5a): pin the walk's direct engine callees without a launch`.

---

### Task 8: docs

**Files:**
- Modify: `CLAUDE.md`, the "Native AI tree engine" row: the seams are deleted (R1); class (ii) names are still looked up per call; dispatch is by type (R9); the walk state is C++ (R10, P3); the oracle stays frozen with the harness changed per port. Keep within `tests/docs/test_doc_consistency.py`'s row budget.
- Modify: `native/src/host/aitree.h`, a final consistency pass over the header comment and the surface list (`aitree_death_checks`, `aitree_kind_cache_clear`, `aitree_focus_depth`, `aitree_release_walk_state`; trimmed `aitree_run`).
- Modify: `engine/appc/ai_driver.py`, the module docstring (:1-21).
- Modify: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md`:
  - §3.2 (:73-76): the AI tree's stock-identity gate was our test seam, not SDK-forced; R1 deleted it. `ai_native.preprocessor_is_stock` stays (SDK-forced).
  - Item 5 status (:307-309): 5a done, then 5b and 5c.
- Modify: `docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md`, §6 Outcome: commits, P1-P9 rulings, the tests deleted with their seams.
- Modify (launch; edit only): `tests/unit/test_stage4_exit_no_python_ship_pass.py`, the DRIVERS reason text for `tick_all_ai` (:118-130). Drop `ship_death._out_of_action` and `_ensure_select_target_initialized` from the list of per-ship glue; it is still exception (b) until 5b.
- `docs/reference/engine/perf-register.md`: no row (spec §5).

- [ ] **Step 1: Edit** the files above.
- [ ] **Step 2: Run, expect PASS**

```bash
uv run pytest tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py tests/unit/test_ai_no_python_walker.py -p no:cacheprovider
```

- [ ] **Step 3: Commit** — `docs(stage5a): the AI walk's glue is native`.

---

### Task 9: Mark's launch batch (controller only, with Mark's consent)

Nothing here runs without Mark's explicit consent for this batch. The controller asks once, then runs the whole batch. A failure is reported; nothing is re-recorded (R5: a moved A/B or golden expectation is BLOCKED).

- [ ] **Step 1: Ask Mark** for consent to run the batch below. It is one question, naming the files.
- [ ] **Step 2: Build** `cmake --build build -j 6 --target dauntless _dauntless_host`.
- [ ] **Step 3: Run each, in this order**

```bash
uv run pytest tests/integration/test_native_ai_ab.py -p no:cacheprovider
uv run pytest tests/integration/test_golden_fights.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "k1_gameloop or sdk_dumb_fire" -p no:cacheprovider
uv run pytest tests/unit/test_stage3e_roster_handles.py -k "head_on_stock_scenes" -p no:cacheprovider
uv run pytest tests/host/test_wings_tree.py tests/host/test_qb_km_targeting.py -p no:cacheprovider
uv run pytest tests/unit/test_stage4_exit_no_python_ship_pass.py -p no:cacheprovider
uv run pytest tests/integration/test_quickbattle_end_frees_battle.py tests/integration/test_avoidance_does_not_suppress_combat.py tests/unit/test_combat_stress_avoidance_default.py -p no:cacheprovider
```

- [ ] **Step 4: Report** pass/fail per file. On any failure, record it as BLOCKED with the first difference. Do not commit a fix in this task.
