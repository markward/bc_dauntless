# Native App Stage 5c: the AI node table — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AI node and condition scheduling state lives in C++ mirror rows, and the walk's core moves into the Python-free `dauntless_combat` library, so a walk in which nothing is due and no focus or activation edge happens makes no CPython call.

**Architecture:** Two new mirror kinds (`AiNode`, `Condition`). A field the walk writes is OWNED by the row. A field only Python writes but the walk reads is MIRRORED, pushed on every write. The walk core (`native/src/combat/src/ai_walk.cc`) holds handles only. Every arm that needs Python is one `Bridge` method implemented in `native/src/host/aitree.cc` with the GIL held, and most of today's per-kind code survives there. The frozen oracle keeps its walk bodies; only its storage reads change (R16). The differential harness changes in the same commit as each port.

**Tech Stack:** C++20 (`native/src/combat`, no Python include path; `native/src/host`, CPython 3.11 C API), Python engine (`engine/appc`), pytest, gtest/ctest.

**Spec:** `docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md` (commit 1ce9f9ada; rulings R1-R16). It builds on 5a as built: spec `2026-11-16-native-app-stage5a-walk-glue-design.md` (R1-R10), plan `docs/superpowers/plans/2026-11-16-native-app-stage5a-walk-glue.md` (P1-P9), ledger `.superpowers/sdd/2026-11-16-native-app-stage5a-walk-glue/progress.md` (PF1-PF8, carries). 5b (`.claude/worktrees/native-app-5b`, spec `2026-11-16-native-app-stage5b-fire-design.md`) merges onto this branch BEFORE Task 1 starts.

## Global Constraints

- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage5-ai-glue`, at the 5a + 5b merge tip. Run everything from there.
- **Never launch.** No `./build/dauntless`, `tools/golden_ab.py`, headless missions, perf runs, or any test that boots a mission, the host or `engine.dev_missions.combat_stress`. Task 11 runs them, and only with Mark's consent. Editing a launch test in an earlier task is allowed; running it is not. Each task's report names every launch test it edited.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths. Commit with `git commit -F <file>`, the message file in the session scratchpad, each message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never commit to main.
- Temporary mutation: `cp f /tmp/bak`, mutate, run, `cp /tmp/bak f`, `diff` (byte-identical). Never restore through git.
- Build: `cmake --build build -j 6 --target dauntless _dauntless_host` for host-only changes, `cmake --build build -j 6` when `native/src/combat` or `native/tests` changes (it builds `combat_tests`). Never reconfigure, never change BUILD_TYPE, never bare `-j`.
- ctest: `ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure` (names are `combat_<Suite>.<Case>`, `native/tests/combat/CMakeLists.txt` `TEST_PREFIX`).
- pytest: `uv run pytest <named files> -p no:cacheprovider`. Never a directory, never an empty file list, never `uv run --active`, never a gate script. Don't run Python from the scratchpad root.
- `tests/unit/test_ai_walk_differential.py` holds launch cases: always run it with `-k "not k1_gameloop and not sdk_dumb_fire"`. `tests/unit/test_stage3e_roster_handles.py` holds one: run it with `-k "not head_on_stock_scenes"`.
- **The AI regression set**, run by every task after its own tests:
  ```
  uv run pytest tests/unit/test_ai_sdk_scripts_differential.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_inspector_model.py tests/unit/test_conditional_eval_memo.py tests/unit/test_stage5a_glue_pin.py tests/unit/test_stage5a_walk_state.py tests/unit/test_stage5a_preprocessor_kinds.py tests/unit/test_stage5a_glue_gates.py tests/unit/test_stage5a_node_getters.py tests/unit/test_stage5a_walk_seams.py tests/unit/test_stage5a_gates_gone.py tests/unit/test_out_of_action_slot.py tests/unit/test_ai_due_time_walking.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
  uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
  ```
- R16 / 5a R5: no golden or A/B expectation moves. A task that would move one stops and reports BLOCKED. Never baseline, skip or xfail a failing test; fix it at the cause.
- R16 / 5a R6: the oracle (`tests/helpers/ai_walker_oracle.py`) keeps every walk body and statement order. Only the storage edits this plan names may change it, each in the commit that moves the field. The harness (`tests/helpers/ai_walk_diff.py`) changes in the same commit as the port that needs it.
- Appc contract (SIG-235): no switch, fallback or per-call gate honouring a Python override of an App method. The test-only hooks (`aitree_set_phase_key_fn`, `aitree_set_walk_observer`) are test seams, not override gates. The conftest per-test reset clears both.
- A test renamed or deleted also loses its `tests/gate_tiers/deep_pytest.txt` / `deep_gtest.txt` line in the same commit (5a precedent; `test_gate_tiers.py` fails on stale entries). Never regenerate the tier lists.
- Each task updates the `aitree.h` paragraph its change invalidates, divergence list included. Task 10 does the final pass.
- Label every constraint you add in code or docs: **SDK-forced**, **our design** or **platform**.
- Keep 5c's footprint off 5b's code: `host_bindings.cc` `fire::` / `startfire::` / `k1session` / native context, `weapon_subsystems.py`, `native_combat.py`'s K1 entry, `ai_optimized._non_lethal_class`, `ai_driver._sync_fire_script_target_subsystem`. The overlaps this plan cannot avoid are in the 5b table below.

## Rulings this plan adds (the spec's Task 0, folded in: where 5a as built differs, the code wins)

Each ruling is our design unless marked.
- **P1. Nested root walks adopt; there is no save/restore stack.** 5a R10 built one current walk-state record: a root walk started inside another replaces it, and the outer root's remaining root-end steps read the inner lists. Spec §0 and §3 item 5 assumed a save/restore stack. The core keeps 5a's rule; `test_a_nested_root_walk_from_the_root_end` stays green unchanged.
- **P2. Walk-state shape.** 5a holds the reached, reached-all and pending lists and the ids set as owned Python collections in C. Task 5 turns reached, reached-all and the id set into core handle vectors plus a handle set. Pending GotFocus stays bridge-side, as an owned Python list in `aitree.cc`, because only a bridge op appends to it (an arrival is an edge). The core keeps only a "pending non-empty" bit. A root walk's start allocates nothing.
- **P3. Pins cover the walk state too** (R6 extended). Every bridge op first pins, through the R4 table, every handle the core holds unpinned: live frames' locals, the reached vectors and the out-of-action slot. A pinned item is released at the statement where Python released it: frame exit, root-start rebinding, the roster-end drop, `aitree_release_walk_state()`. The release runs inside a bridge op (`unpin`). A walk that never entered the bridge pins nothing and releases nothing.
- **P4. Kind bits.** A handle's kind is 3 bits masked `& 7` (`mirror.cc` :865, :873, :960; bit 63 is the sign), not the spec's 4. Kinds 0-5 are used. `AiNode = 6` and `Condition = 7` fill the space; a ninth kind needs a wider field (say so in `mirror.h`).
- **P5. The row records its kind at registration.** 5a already has the per-type kind cache (`kind_of`, `aitree_kind_cache_clear`, 5a P5). Registration stores `kind_of(type)` and the isinstance bitmask of the seven stock classes in the row. A `__class__` reassignment after registration is not seen (accepted, like 5a's once-per-type decision).
- **P6. Walk markers without Python.** The 5a walk calls `ai.GetShip()` at every dispatch and the roster calls `ship.GetAI()`. The harness's `root.GetShip` marker (5a P7) and `tests/helpers/ai_walk_spy.py` (5a P8) depend on those calls, and the core makes neither. New TEST-ONLY hook `aitree_set_walk_observer(fn | None)` (precedent `aitree_set_phase_key_fn`): when set, the core calls `fn(root)` at the point where `_dispatch_ai` calls the root's `GetShip`. The harness logs `("mark", "root.walk", <ship>)` on both sides: the oracle from its root `GetShip` wrapper, natively from the observer. Task 5 moves the harness to it, Task 8 the spy.
- **P7. R3 governs over 5a P2.** 5a kept duck-typed doubles walking through type tests: a non-`TGCondition` condition has `GetStatus()` called, a non-AI node has `SetActive()` called. 5c's R3 rules otherwise: the walk raises TypeError naming the type when it reaches a row-less object. 5a's type-test arms are deleted. The doubles become real subclasses: node doubles in Task 5 (`_Node` in `test_out_of_action_slot.py` and `test_ai_due_time_walking.py`; the differential's `_Node`, `_Foreign`, `_ProbeRoot`), condition doubles in Task 7 (`_Cond` in `test_conditional_eval_memo.py`; the differential's `_Cond`, `_StubCond`). A row-holding type that subclasses no stock class (kind NotStock) still dispatches through `_DISPATCH_BY_TYPE` by the `foreign` bridge op.
- **P8. One death rule, R12.** The spec says no test rebinds `DYING_THRESHOLD` for a walk. One does: `test_out_of_action_slot.py::test_a_life_time_below_the_threshold_is_dying`, written by 5a Task 1. R12 stands. Task 5 rewrites that test against the constexpr twin. `_ship` −1 is None. `_ship` −2 (an object with no Object row, so no `DamageableObject`, since every one registers in `ObjectClass.__init__`) reads alive, empties the slot, and is counted.
- **P9. Owned rows hold only their type.** An owned bool row cannot hold a custom truth object, and a `__dict__` write never reaches an owned row. Task 2 therefore:
  - deletes the differential scene that stores `_Truth` in `_is_active_in_tree` (~:2368);
  - moves every test `__dict__` read or write of `_got_focus_called` to the attribute: differential ~:2258, `test_ai_detach_clears_focus.py:125`, `test_ai_driver_leaf_focus.py:57`, `test_ai_driver_focus_loss.py:70, :105`.
- **P10. One write, two fields.** `ShipClass._ai`'s `has_ai` is also read by the defensive-cloak step (`_STOCK_DEFENSIVE_SHIP`, `defensive_cloak.cc`). The new `AiRootField` pushes `ai_root` and `has_ai` in one write.
- **P11. A due step is one bridge op.** A due PlainAI step (`GetScriptInstance`, `Update`, `int(status)`, `GetNextUpdateTime`, the reschedule) and a due PreprocessingAI step each run in the bridge, as `aitree.cc` runs them today. The due PreprocessingAI step is 5a's due arm: the script call under the script-step policy, the ManagePower and phased-avoidance kinds, `aitree_set_phase_key_fn`, the FireScript sync gate and call, `GetNextUpdateTime`, the reschedule and `_note_due`. The core does the not-due arms, the PS mapping and everything around them. So 5a Tasks 3-5 and 5b's call sites stay where they are.
- **P12. Clocks become C doubles.** The min-due slot is a C double (today a Python float, `g_min_due`). `game_time` is taken as a double at each entry (`PyFloat_AsDouble`; an int is exact below 2^53). `aitree_walk_min_due()` returns a float, and `aitree_note_due(when)` takes `float(when)`.
- **P13. `_require_live` is free when live.** The walk entries read `native_combat.__dict__["_enabled"]` and call `_require_live()` only when it is not exactly `True` (getters_owned `enabled_exact` precedent).
- **P14. Condition statuses are exact.** `TGCondition._status` pushes its value and an exact-int flag (type exactly `int`, within int64). A condition whose flag is clear is read through the bridge (`condition_status`), so R8's int64 key is always an exact copy. A memo-view write whose key is not all exact ints stores no entry. Both walkers write through the view (R16), so they agree.
- **P15. IsActive stays Python.** 5a R4 kept it. It reads `_status` through the descriptor; nothing to do.
- **P16. Task layout.** The spec's Task 5 is split: the skeleton becomes Task 5 and the leaf kinds Task 6. Containers are Task 7. The roster's switch to `ai_root` moves from spec Task 3 to Task 8 with R10 and R11, because it needs P6's spy and the held slots. Task 3 only pushes `ai_root`.
- **P17. R9 lives in the descriptor.** `PreprocessStatusField` coerces on write: an exact int is stored; any other value is stored as the first `PS_*` constant it `==`, else `PS_INVALID`. It counts `last_status_coerced` and logs once. Both walkers write through it, so they store the same int.
- **P18. Line numbers.** The spec cites `06288ad94`. `aitree.cc` is now 4,602 lines. This plan names functions; take line numbers from the code.

## Overlap with 5b (merged before Task 1; every hunk named here, each adjacent to 5b's, not inside it)

| File | 5b | 5c | Task |
|---|---|---|---|
| `native/src/host/host_bindings.cc` | `fire::`, `startfire::`, `k1session`, field-strength binding, native context stack | `combat_kinds` list (+`"AiNode"`, `"Condition"`); `NonRockShips::next_handle` beside `next` | 1, 8 |
| `native/src/combat/include/dauntless/combat/mirror.h`, `src/mirror.cc` | B9 dial globals / far-tier inputs (if added there) | `Kind`, two row tables, AI fields, Object `ai_root` | 1-4, 8 |
| `native/src/combat/CMakeLists.txt`, `native/tests/combat/CMakeLists.txt` | B9's density port + its gtest | `src/ai_walk.cc`, `ai_walk_test.cc` | 5 |
| `engine/appc/native_combat.py` | K1 entry forwarders, `_SENSOR_DIALS` | `register` kinds, `forget_rows`, new descriptor classes, `ai_row_counts` | 1-4, 8 |
| `engine/appc/ai_driver.py` | the sync body becomes a binding | none planned. The bridge still loads `_sync_fire_script_target_subsystem` by name (5a R8 ii) | — |
| `tests/unit/test_stage5a_glue_pin.py` | Task 9 updates `PER_SHIP` / `ALLOWED` | none planned (Task 9 here is a new file) | — |
| `tests/unit/test_stage4_exit_no_python_ship_pass.py` | Task 9 deletes DRIVERS (b) | none; run in Task 11 | 11 |
| `tests/conftest.py` | possible resets | observer reset, `aitree_rows_clear` | 1, 5 |
| `CLAUDE.md`, programme spec item 5 | its two rows; item 5 status | "Native AI tree engine" row; item 5 status (same paragraph: merge), item 7 list | 10 |

## Review Focus

1. **A script edits a tree in the middle of a walk** (an SDK `AddAI` appends and sorts in place; `RemoveAI` rebinds), inside a due step that runs inside a container loop. Expected: an in-place edit is seen at the next index, exactly as Python's list iterator sees it; after a rebind, the loop goes on over the old list. Pinned in Task 7 by the differential scene `_mid_loop_edit_scene` and gtest `AiWalk.RebindingInsideALoopContinuesOverTheOldList`.
2. **A script drops a condition that has a `__del__`, mid-walk.** Expected: its finaliser runs at the same call-log point as under the oracle (P3 pins). Pinned in Task 5 by the differential scene `_finaliser_drop_scene`.
3. **An AI node or condition is built off the main thread** (a worker thread). Expected: `RuntimeError` naming the class at construction, from `register`'s rule, not a row-less node that fails later. Pinned in Task 1 by `test_a_node_built_off_the_main_thread_raises`.
4. **A tree is walked after `forget_rows`, or reaches an object with no row.** Expected: `TypeError` naming the type, raised before any row write for that node. Never a crash, never a silent skip. Pinned in Task 5 by `test_a_rowless_node_raises_naming_its_type` and `test_a_tree_walked_after_forget_rows_raises`.
5. **A script returns something other than an int.** A preprocessor returns `1.0`, `"x"` or `None`; a condition's `_status` is set to `True` or `2.0`. Expected: the same US decision and the same stored values as the oracle, and the coercion counted. Pinned in Task 2 (`test_last_preprocess_status_coerces_like_the_three_tests`) and Task 7 (`test_a_non_exact_condition_status_is_read_through_the_bridge`).

## File map

| File | Tasks | What |
|---|---|---|
| `native/src/combat/include/dauntless/combat/mirror.h`, `src/mirror.cc` | 1-4, 8 | kinds, rows, fields |
| `native/src/combat/include/dauntless/combat/ai_walk.h`, `src/ai_walk.cc` | 5-8 | the core + `Bridge` (new) |
| `native/tests/combat/mirror_test.cc`, `ai_walk_test.cc` | 1, 5-8 | gtest |
| `native/src/host/aitree.{h,cc}` | 1-8, 10 | bindings, R4 table, the Bridge implementation, deletions |
| `native/src/host/host_bindings.cc` | 1, 8 | kind names; roster handle cursor |
| `native/src/host/getters_rows.cc` / `method_getters.cc` | 2 | `HasFocus` owned read |
| `engine/appc/native_combat.py` | 1-4, 8 | register, descriptors, counts |
| `engine/appc/ai.py`, `engine/appc/ships.py`, `engine/appc/ai_teardown.py`, `engine/ui/ai_inspector_model.py` | 1-4, 8 | descriptors, pushes, readers |
| `tests/helpers/ai_walker_oracle.py`, `ai_walk_diff.py`, `ai_walk_spy.py`, `sdk_ai_world.py` | 2, 4, 5, 8, 9 | R16 storage edits, harness, spy |
| `tests/unit/test_ai_node_rows.py`, `test_ai_node_owned_fields.py`, `test_ai_node_mirror_pushes.py`, `test_ai_node_memos.py`, `test_ai_walk_core.py`, `test_ai_walk_nothing_due_no_python.py`, `test_ai_walk_core_is_python_free.py` | 1-9 | new |

---

### Task 1: Rows exist; nothing moves

**Files:**
- Modify: `mirror.h` / `mirror.cc`:
  - `Kind::AiNode = 6`, `Kind::Condition = 7` (P4 note);
  - `struct AiNodeRow { int64_t node_kind = 0, node_isa = 0; }` and an empty `struct ConditionRow {}`, both grown by later tasks;
  - two `Table`s; `ai_node(h)` / `condition(h)`;
  - the `register_row` / `unregister_row` / `clear` / `visit` / `ref_live` cases;
  - `Field::ain_kind`, `Field::ain_isa` (Kind::AiNode, I).
  AI mirror keys carry the prefix `ain_` (node) and `cond_` (condition), because a field name maps to one kind.
- Modify: `host_bindings.cc` `combat_kinds` (:18271): append `"AiNode", "Condition"`.
- Modify: `aitree.cc`:
  - the R4 table: a vector indexed by row index holding (handle, weakref), filled by `aitree_bind_row`, read only inside bridge code;
  - bindings `aitree_kind_of(type) -> int` (the existing `kind_of`), `aitree_bind_row(handle, obj)`, `aitree_object_of(handle) -> object` (test), `aitree_rows_clear()`;
  - P13 at `tick_all` and `tick`.
- Modify: `native_combat.py`:
  - `register` accepts `"AiNode"` / `"Condition"`. For them it skips the Object-only steps (`_part_registered`, `_k2_seen`), pushes `ain_kind` / `ain_isa` (nodes), and calls `_h.aitree_bind_row(h, obj)`;
  - `forget_rows` calls `_h.aitree_rows_clear()` at its end (it already runs before `combat_clear`).
- Modify: `ai.py`:
  - the first statement of `ArtificialIntelligence.__init__` is `native_combat.register(self, "AiNode")`; of `TGCondition.__init__`, `native_combat.register(self, "Condition")`;
  - `__reduce_ex__` on both (R13): the state is `__dict__` minus `_nslot` and minus any `*_keep` key, plus each `_owned_fields_of(cls)` value read through its descriptor. Rebuilding calls `cls.__new__`, registers a fresh row, then writes the state through `setattr`. This is generic, so Tasks 2-4 add fields without touching it.
- Modify: `tests/conftest.py`: nothing new, because `forget_rows` already clears the table.
- Create: `tests/unit/test_ai_node_rows.py`. Modify: `native/tests/combat/mirror_test.cc`.

**Interfaces:**
- Produces: `Kind::AiNode`, `Kind::Condition`; `const AiNodeRow* Mirror::ai_node(int64_t) const`; `const ConditionRow* Mirror::condition(int64_t) const` (nullptr when stale or of another kind).
- Produces: `_dauntless_host.aitree_kind_of(type) -> int`, in `aitree.cc`'s `Kind` order: 0 NotStock, 1 Plain, 2 PriorityList, 3 Sequence, 4 Random, 5 Conditional, 6 Preprocessing, 7 Builder. `ain_isa` bit `k-1` is set when the type subclasses the stock class of kind `k`.
- Produces: `aitree_object_of(h)` returns the live object. It raises `ValueError` for a stale or unknown handle, and `RuntimeError("aitree: row <h> is live but its object is gone")` for a live row whose weakref is dead (R4).

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_rows.py
@pytest.mark.parametrize("cls", [PlainAI, PriorityListAI, SequenceAI, RandomAI,
                                 ConditionalAI, PreprocessingAI, BuilderAI])
def test_every_node_has_an_ainode_row_with_its_kind(cls):
    n = cls(); h = n.__dict__["_nslot"]
    assert h >> 60 == native_combat._kind("AiNode")
    assert _h.aitree_object_of(h) is n
def test_builder_isa_carries_the_preprocessing_bit(): ...      # kind 7, bit 5 set
def test_conditions_have_a_condition_row(): ...                # TGCondition() and ConditionScript()
def test_a_row_is_freed_at_the_drain_after_its_object_dies(): ...
def test_a_cyclic_tree_frees_its_rows_at_the_next_drain():
    # PreprocessingAI whose instance holds pCodeAI = the node; del; gc.collect();
    # rows still live (pending) until native_combat.drain(); then stale
def test_a_freed_slot_is_reused_with_a_new_generation(): ...
def test_forget_rows_drops_every_ai_row_and_the_object_table():
    h = PlainAI().__dict__["_nslot"]...; native_combat.forget_rows(); combat_clear()
    with pytest.raises(ValueError): _h.aitree_object_of(h)
def test_a_node_built_before_configure_is_live_after_it(): ...  # reset(); build; configure(); row valid
def test_the_walk_entries_make_the_mirror_live():
    native_combat.reset(); ai_driver.tick_ai(PlainAI(), 0.0)
    assert native_combat._enabled is True
def test_a_node_built_off_the_main_thread_raises():           # Review Focus 3
    # threading.Thread building PlainAI(): captured RuntimeError names "PlainAI"
def test_pickle_round_trip_registers_a_fresh_row():
    n2 = pickle.loads(pickle.dumps(n)); assert n2.__dict__["_nslot"] != n.__dict__["_nslot"]
    assert {k: v for k, v in n2.__dict__.items() if k != "_nslot"} == expected_state
```
gtest (`mirror_test.cc`): `combat_Mirror.AiNodeAndConditionRowsRegisterFreeAndClear` and `combat_Mirror.ConditionIsTheLastKindThatFits` (`Kind::Condition` is 7, and its handle is positive).

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_ai_node_rows.py -p no:cacheprovider` (`_nslot` missing, `aitree_object_of` missing).

- [ ] **Step 3: Implement** as listed in **Files**. If a test counts `native_combat._registry` or the kind names (`grep -rn "combat_kinds\|len(native_combat._registry" tests`), update it in this commit. If a test node subclass now trips `_hidden_fields`, rewrite the subclass.

- [ ] **Step 4: Build, run, expect PASS**

```bash
cmake --build build -j 6
ctest --test-dir build -R "combat_Mirror" --output-on-failure
uv run pytest tests/unit/test_ai_node_rows.py tests/unit/test_native_combat_mirror_store.py tests/unit/test_preprocess_done_is_lethal.py -p no:cacheprovider
```
Then the AI regression set. Both differentials must give the same verdicts as before.

- [ ] **Step 5: Commit** `feat(stage5c): AI nodes and conditions get mirror rows`.

---

### Task 2: Owned scalars

**Files:**
- Modify: `mirror.h` / `mirror.cc`: AiNodeRow `ain_status`, `ain_has_focus`, `ain_got_focus_called`, `ain_is_active_in_tree`, `ain_last_preprocess_status`, `ain_current_index`, `ain_loops_remaining` (I) and `ain_next_update_time` (F).
- Modify: `ai.py`, class-level descriptors:
  - on `ArtificialIntelligence`: `_status = OwnedScalar(int, key="ain_status")`, `_has_focus` (bool), `_got_focus_called` (bool), `_next_update_time` (float), `_is_active_in_tree` (bool);
  - on `PreprocessingAI`: `_last_preprocess_status = native_combat.PreprocessStatusField()` (P17);
  - on `SequenceAI`: `_current_index` (int), `_loops_remaining` (int);
  - `__init__` sets `_got_focus_called = False` and `_current_index = 0`.
- Modify: `native_combat.py`: `class PreprocessStatusField(OwnedScalar)` (P17) and `ai_row_counts() -> dict` (`{"last_status_coerced": n}`).
- Modify: `aitree.cc`. Each read or write of the eight fields goes by handle: `__dict__["_nslot"]`, then `mirror().get_i/get_f/set_i/set_f`; risk 6 accepted. A Python value C cannot hold exactly (an int past int64, a non-int status) is written with `PyObject_SetAttr`, so the descriptor raises its own error.
- Modify: `getters_rows.cc` / `method_getters.cc`: `HasFocus` reads `_has_focus` with `owned_truth` (as `is_dead`).
- Modify: `tests/helpers/ai_walker_oracle.py` (R16), attribute instead of `__dict__`:
  - `_retain_subtree_focus`'s `_has_focus` read;
  - `_dispatch_lost_focus`, `_queue_got_focus`, `_flush_pending_got_focus` and `_dispatch_priority_child`'s `_got_focus_called` reads and writes.
- Modify: `tests/helpers/ai_walk_diff.py`: the snapshot reads every field with `getattr(node, f, _ABSENT)` (risk 1).
- Modify: `engine/ui/ai_inspector_model.py:152`: an attribute read.
- Modify: the P9 tests (the differential's `_Truth` scene deleted; the `_got_focus_called` reads and writes moved).
- Create: `tests/unit/test_ai_node_owned_fields.py`.

**Interfaces:**
- Consumes: Task 1's rows.
- Produces: the eight fields readable through their descriptors with the row as the only copy while it lives; `native_combat.PreprocessStatusField`; `native_combat.ai_row_counts()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_owned_fields.py
OWNED = [("ArtificialIntelligence", "_status", 0), ("...", "_has_focus", False),
         ("...", "_got_focus_called", False), ("...", "_next_update_time", 0.0),
         ("...", "_is_active_in_tree", False), ("PreprocessingAI", "_last_preprocess_status", 0),
         ("SequenceAI", "_current_index", 0), ("SequenceAI", "_loops_remaining", 1)]
@pytest.mark.parametrize("cls,attr,initial", OWNED)
def test_the_row_is_the_only_copy(cls, attr, initial):
    n = make(cls); assert getattr(n, attr) == initial and attr not in n.__dict__
def test_a_row_write_is_what_python_reads(): ...   # _h.combat_set_i(h, fid, 2) -> n._status == 2
@pytest.mark.parametrize("value,stored", [(1, 1), (1.0, 1), (True, 1), ("x", 4),
                                          (None, 4), (2**70, 4), (3, 3)])
def test_last_preprocess_status_coerces_like_the_three_tests(value, stored):  # Review Focus 5
    pre._last_preprocess_status = value; assert pre._last_preprocess_status == stored
def test_coercion_is_counted(): ...
def test_forget_rows_hands_owned_values_back(): ...
def test_pickle_carries_owned_values(): ...
def test_has_focus_getter_reads_the_row(): ...
def test_the_harness_snapshot_sees_a_row_change():          # risk 1, the negative test
    snap0 = rec.snapshot(); _h.combat_set_i(h, fid("ain_status"), 2)
    assert rec.snapshot() != snap0
```

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_ai_node_owned_fields.py -p no:cacheprovider`

- [ ] **Step 3: Implement** as listed. `PreprocessStatusField._validate` never raises; `__set__` maps the value per P17. `OwnedScalar(int)` keeps its own validation for the other int fields: the oracle writes through the same descriptors, so an error is the same on both sides.

- [ ] **Step 4: Harness, oracle and readers (R16, same commit)**, as listed in **Files**.

- [ ] **Step 5: Build, run, expect PASS.**
  ```bash
  cmake --build build -j 6
  ```
  Then `test_ai_node_owned_fields.py`, `test_ai_node_rows.py`, `test_ai_detach_clears_focus.py`, `test_ai_driver_leaf_focus.py`, `test_ai_driver_focus_loss.py`, `test_ai_reset_and_status_values.py`, `test_c_getters.py`, `test_ai_activation_lifecycle.py`, `test_ai_driver_focus_handover.py`, then the AI regression set.

- [ ] **Step 6: Commit** `perf(stage5c): AI node scheduling scalars live in their rows`.

---

### Task 3: Mirrored scalars and references

**Files:**
- Modify: `mirror.h` / `mirror.cc`.
  - AiNodeRow:
    - `ain_interruptable`, `ain_skip_dormant` (= `int(value)`), `ain_activated`, `ain_activation_failed`;
    - `ain_ship` (Ref Object), `ain_contained` (Ref AiNode), `ain_current_child` (Ref AiNode);
    - `ain_ais` (Ids: child handles), `ain_ais_priority` (Ids), `ain_ais_shape_ok` (I: every entry is a node for Sequence and Random, or an exact `(int, node)` 2-tuple for PriorityList), `ain_ais_list_id` (I: `id()` of the list object);
    - `ain_conditions` (Ids of Condition);
    - `ain_pre_inst_set`, `ain_pre_inst_addr`, `ain_pre_inst_damage_event` (I: `callable(getattr(type(inst), "DamageEvent", None))`);
    - `ain_pre_method_truth`, `ain_pre_method_id` (I: interned, an append-only table);
    - `ain_eval_fn_set`, `ain_eval_fn_addr` (I).
  - ConditionRow: `cond_status`, `cond_status_exact` (P14).
  - ObjectRow: `ai_root` (Ref AiNode). `has_ai` stays.
- Modify: `native_combat.py`. New classes:
  - `AiChildList(NativeField)` (`_ais`);
  - `ScriptInstanceField` (`_preprocessing_instance`);
  - `MethodNameField` (`_preprocessing_method`);
  - `CallableAddressField` (`_evaluation_function`);
  - `ConditionStatusField` (P14);
  - `AiRootField(NativeRefField)` (P10).
  Reuse `TruthField` (the bools), `NativeField(int)` (`_skip_dormant`), `NativeRefField("Object" | "AiNode")`, `NativeRefList("Condition")`. Each class has its `_matches` for the audit.
- Modify: `ai.py`:
  - the descriptors;
  - every in-place mutator calls `native_combat.push_field(self, "<field>")` after the edit: `PriorityListAI.AddAI` (after the sort), `SequenceAI.AddAI` / `RemoveAI` / `RemoveAIByIndex`, `RandomAI.AddAI`, `ConditionalAI.AddCondition` and any other `_conditions` in-place edit;
  - rebinding mutators push through the descriptor.
- Modify: `ships.py:170`: `_ai = native_combat.AiRootField()`.
- Modify: `ai_teardown.py`: the `_preprocessing_instance` write becomes `setattr(node, key, None)`. `_script_instance` is plain, so its dict write may stay.
- Modify: `tests/unit/test_stage5a_node_getters.py:259`. Its `del child_ai.__dict__["_interruptable"]` bypasses the mirror. Rewrite the case to `child_ai._interruptable = <value>` with the getter's answer asserted. The walk no longer reads the attribute, so the AttributeError leg goes.
- Create: `tests/unit/test_ai_node_mirror_pushes.py`.

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: row fields above, kept equal to `__dict__` (the truth) on every write. Later tasks read only rows. Note that `_script_instance`, `_untried`, `_evalfn_memoisable`, `_external_functions`, `_last_script_error`, `_done_event_fired`, `_paused`, `_name`, `_id` and the builder blocks stay plain (spec §1).

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_mirror_pushes.py
def test_priority_add_ai_pushes_handles_in_sorted_order_and_keeps_list_identity(): ...
def test_priority_remove_ai_rebinds_and_pushes_a_new_list_id(): ...
def test_sequence_add_remove_and_remove_by_index_push(): ...
def test_random_add_ai_pushes(): ...
def test_a_malformed_priority_entry_clears_shape_ok(): ...      # ("x", node) or a 3-tuple
def test_add_condition_pushes_condition_handles(): ...
def test_set_contained_and_current_child_push(): ...
def test_preprocessing_instance_records_presence_address_and_damage_event(): ...
def test_preprocessing_method_records_truth_and_a_stable_id(): ...
def test_evaluation_function_records_presence_and_address(): ...
def test_condition_status_exact_flag():                           # P14
    c.SetStatus(1) -> exact; c._status = True -> not exact; c._status = 2.0 -> not exact
def test_set_ai_and_clear_ai_push_ai_root_and_has_ai(): ...     # handle, -1, -2 for a non-node
def test_the_audit_is_clean_over_the_33_sdk_trees():
    # sdk_ai_world.world(n_ships=2); every CASES builder from
    # test_ai_sdk_scripts_differential; configure({"DAUNTLESS_NATIVE_AUDIT": "1"});
    # 60 native ticks; native_combat.audit_mirror(); audit_failures() == []
```

- [ ] **Step 2: Run, expect FAIL.**

- [ ] **Step 3: Implement** as listed. The walk logic is unchanged in this task: `aitree.cc` still reads these fields through Python.

- [ ] **Step 4: Build, run, expect PASS.** Run `test_ai_node_mirror_pushes.py`, `test_ai_node_rows.py`, `test_ai_node_owned_fields.py`, `test_stage5a_node_getters.py`, `test_ai_teardown_on_death.py`, `test_ai_tree_teardown_collect.py`, `test_ai_reparent_activation.py`, `test_defensive_cloak_suppression.py`, then the AI regression set.

- [ ] **Step 5: Commit** `feat(stage5c): the AI tree's links and flags are mirrored into rows`.

---

### Task 4: Native memos and the SelectTarget latch (R8, R14)

**Files:**
- Modify: `mirror.h` / `mirror.cc`, AiNodeRow fields:
  - the EvalFunc memo: `ain_memo_set`, `ain_memo_fn_addr`, `ain_memo_key` (Ids), `ain_memo_status`;
  - the arity cache: `ain_arity_set`, `ain_arity_inst_addr`, `ain_arity_method_id`, `ain_arity`;
  - the SelectTarget latch: `ain_select_latched`, which the `_preprocessing_instance` push clears.
- Modify: `native_combat.py`: `EvalMemoField` (`_evalfn_cache`) and `ArityCacheField` (`_preprocess_arity_cache`). Both are get/set data descriptors.
  - A write takes the full tuple. The object part (the function, or the instance) is held strongly in a side slot (`__dict__["_evalfn_cache_keep"]`, `__dict__["_preprocess_arity_cache_keep"]`) and its address goes to the row.
  - A key that is not all exact ints stores no entry (P14).
  - A read returns `(fn, key tuple, status)` / `(inst, method str, arity)`, or raises AttributeError when unset.
- Modify: `ai.py`: the two descriptors.
- Modify: `aitree.cc`:
  - `eval_impl` tests and writes the row memo. A hit is address-equal plus key-equal, done in C with no tuple built.
  - `preprocessing_impl`'s arity test reads the row.
  - The SelectTarget gate (R14): when `ain_pre_inst_damage_event` is 0, nothing is read. When it is set and the latch is clear, run 5a's gate. Set the latch once `_dauntless_codeaiset_done` reads true.
- Modify: oracle (R16): `_eval_conditional_python`'s read and write of `_evalfn_cache`, and `_tick_preprocessing`'s read of `_preprocess_arity_cache`, become attribute access (`getattr(ai, "...", None)`).
- Modify: harness :555 (`_evalfn_cache`), an attribute read.
- Modify: `tests/unit/test_conditional_eval_memo.py`. The :560 read becomes an attribute read. The injecting tests (:577, :580, the `(1.0,)` key) are rewritten to reach the same states through EvalFunc calls; the float-key case now asserts "no entry stored" (P14).
- Create: `tests/unit/test_ai_node_memos.py`.

**Interfaces:**
- Produces: `_evalfn_cache` / `_preprocess_arity_cache` as views. The native memo hit costs no Python. `ain_select_latched` exists.

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_memos.py
def test_a_memo_hit_calls_no_python(): ...        # wrapped EvalFunc counted: 1 call over 5 polls
def test_a_new_evalfunc_misses(): ...              # SetEvaluationFunction(g): next poll calls g
def test_the_view_reads_back_fn_key_status(): ...
def test_a_non_int_key_stores_no_entry(): ...      # P14
def test_the_memo_keeps_its_function_alive(): ...  # weakref to fn alive while the entry lives
def test_arity_hit_after_one_probe(): ...          # inspect.signature called once (monkeypatched counter)
def test_arity_misses_on_a_new_instance_or_method(): ...
def test_select_target_is_never_asked_without_damage_event(): ...
def test_select_target_latches_after_init_and_clears_on_a_new_instance(): ...
def test_an_instance_level_damage_event_is_not_seen():   # accepted divergence (R14)
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. Add the R14 divergence to `aitree.h`.
- [ ] **Step 4: Build, run, expect PASS.** Run `test_ai_node_memos.py`, `test_conditional_eval_memo.py`, `test_ai_driver_fire_script_init.py`, `test_stage5a_glue_gates.py`, then the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): EvalFunc memo, arity cache and SelectTarget latch live in rows`.

---

### Task 5: The walk core, skeleton

**Files:**
- Create: `native/src/combat/include/dauntless/combat/ai_walk.h`, `native/src/combat/src/ai_walk.cc`. Add `src/ai_walk.cc` to `DAUNTLESS_COMBAT_SOURCES`.
- Create: `native/tests/combat/ai_walk_test.cc`. Add it to `combat_tests`.
- Modify: `aitree.cc`:
  - `class HostBridge : public ai_walk::Bridge` (GIL held; every op starts with the P3 pin step);
  - `tick_impl` / `dispatch_impl` / the three reconcilers / `flush_pending_impl` are replaced by core calls;
  - the per-kind handlers stay, reached through `run_kind`, and their walk-state appends and rollbacks call the core's walk-state API;
  - `ws_*` and `WalkState` are deleted; pending GotFocus stays here (P2);
  - `death_check` is deleted (R12; `g_damageable` goes);
  - bindings `aitree_bridge_counts()` and `aitree_set_walk_observer(fn | None)`;
  - the 5a P2 type-test arms are deleted (P7).
- Modify: `tests/conftest.py`: the per-test reset calls `aitree_set_walk_observer(None)` beside the phase-key reset.
- Modify: `tests/helpers/ai_walk_diff.py` (P6): the root `GetShip` wrapper logs `("mark", "root.walk", ship)` instead of a call pair, the native side installs the observer, and `walked_ticks` reads the mark.
- Modify: `tests/unit/test_ai_walk_differential.py`:
  - P6 markers;
  - P7 node doubles as subclasses (with their `_DISPATCH_BY_TYPE` handlers kept);
  - the new `_finaliser_drop_scene` (Review Focus 2).
- Modify: `tests/unit/test_out_of_action_slot.py`, `tests/unit/test_ai_due_time_walking.py`: `_Node` subclasses `ArtificialIntelligence` (P7). The threshold test is rewritten per P8: life time 5.0 is dying, 2e6 is alive, no rebinding.
- Create: `tests/unit/test_ai_walk_core.py`.

**Interfaces:**

```cpp
// ai_walk.h (dauntless_combat: no Python include, no PyObject)
namespace dauntless::combat::ai_walk {
inline constexpr int64_t kUsActive = 0, kUsDone = 1, kUsDormant = 2;            // R15: ai.py's
inline constexpr int64_t kPsNormal = 0, kPsSkipActive = 1, kPsSkipDormant = 2,
                         kPsDone = 3, kPsInvalid = 4;
inline constexpr double kDyingThreshold = 1.0e6;                               // R12
enum class NodeKind : int64_t { NotStock, Plain, PriorityList, Sequence, Random,
                                Conditional, Preprocessing, Builder };
enum class Op : int { RunKind, Foreign, Timed, LostFocus, FlushGotFocus, ActivationHook,
                      ObserveRoot, Unpin, /* Task 6: */ QueueGotFocus, PlainStep,
                      PreprocessStep, SelectTargetInit, ArityProbe, ActivateBuilder,
                      /* Task 7: */ EvalConditional, ConditionStatus, RandomDraw, ChildEntry,
                      /* Task 8: */ StoreRootList, GetAI, RootDone, kCount };
// Each op: 0, or -1 with a Python error pending (the core unwinds at that statement).
class Bridge {
public:
    virtual ~Bridge() = default;
    virtual int run_kind(int64_t node, NodeKind kind, double gt, int64_t* status) = 0;  // gone in Task 7
    virtual int foreign(int64_t node, double gt, int64_t* status) = 0;   // NotStock row: _DISPATCH_BY_TYPE
    virtual int timed(int64_t node, NodeKind kind, double gt, int64_t* status) = 0; // _AI_BREAKDOWN
    virtual int lost_focus(int64_t node) = 0;            // _dispatch_lost_focus's body
    virtual int flush_got_focus() = 0;                   // _flush_pending_got_focus's body
    virtual int activation_hook(int64_t node, bool activated) = 0;  // _on_activated / _on_deactivated
    virtual int observe_root(int64_t root) = 0;          // TEST-ONLY observer (P6)
    virtual int unpin(std::span<const int64_t> handles) = 0;        // P3
    virtual bool pending_got_focus() const = 0;          // P2's bit
    virtual bool breakdown() const = 0;                  // _AI_BREAKDOWN read in the roster prologue (R15)
};
struct Counts { uint64_t walks = 0, bridge_free_walks = 0, death_checks = 0;
                std::array<uint64_t, size_t(Op::kCount)> ops{};
                std::array<uint64_t, 8> kind_runs{}; };
int tick(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status);  // tick_ai's body
void note_due(double when); double min_due(); void min_due_reset();
long depth();
int release_walk_state(Bridge& b);        // 1 dropped, 0 not, -1 error (5a's release_walk_state)
// The walk-state API the transitional handlers use (deleted with them in Task 7):
void reached_push(int64_t node); size_t reached_len(); size_t reached_all_len();
void reached_truncate(size_t focus_n, size_t all_n);   // rebuilds the handle set, as the rollback
const Counts& counts();
}
```

- Produces: `_dauntless_host.aitree_bridge_counts() -> dict`, with keys `walks`, `bridge_free_walks` and one per `Op` name in snake case. `aitree_walk_counts()`, `aitree_death_checks()`, `aitree_reconcile_counts()` and `aitree_focus_depth()` keep their shapes, read from `Counts`.
- Produces: `aitree_set_walk_observer(fn | None)`; `fn(root_node)` is called once per root dispatch.
- The core never holds a row pointer across a bridge op: it re-reads by handle after every op, because a script may grow the tables.

- [ ] **Step 1: Write the failing tests.** gtest `ai_walk_test.cc` uses a `FakeBridge` that records ops in order, and a Mirror with rows set by its setters:

```cpp
TEST(AiWalk, DyingShipEndsTheNodeWithNoBridgeCall)      // _dying=1 -> kUsDone, ops empty
TEST(AiWalk, LifeTimeBelowTheThresholdIsDying)
TEST(AiWalk, NonDamageableShipIsAlive)                   // is_damageable 0
TEST(AiWalk, OneDeathCheckPerShipPerRoot)                // slot keyed by handle
TEST(AiWalk, ReachedAllIsDeduplicatedByHandle)
TEST(AiWalk, NotStockGoesToForeign)
TEST(AiWalk, RootEndWithNoChangeMakesNoBridgeCall)       // same reached, nothing pending
TEST(AiWalk, LostFocusThenFlushThenActivationInPythonsOrder)
TEST(AiWalk, NoBridgeCallNoPins_FirstCallPinsEverythingHeldOnce)
TEST(AiWalk, PinsReleaseAtTheNextRootStart)
TEST(AiWalk, NodeCreatedInsideABridgeCallIsWalked)       // table grows mid-walk
TEST(AiWalk, NestedRootAdoptsTheInnerState)              // P1
```
```python
# tests/unit/test_ai_walk_core.py
def test_us_and_ps_constants_match_ai_py(): ...          # R15 pin via a binding returning the C values
def test_the_dying_threshold_twin_matches_objects(): ... # R12 (beside test_native_can_detect's)
def test_a_rowless_node_raises_naming_its_type(): ...    # Review Focus 4; no row written
def test_a_tree_walked_after_forget_rows_raises(): ...   # Review Focus 4
def test_a_rowless_ship_reads_alive_and_is_counted(): ...   # P8
def test_the_walk_observer_sees_each_root_once_and_is_cleared(): ...
def test_get_ship_is_not_called_by_the_walk(monkeypatch): ...  # instance GetShip raising: walk fine
```

- [ ] **Step 2: Run, expect FAIL** (`ai_walk.h` missing; the bindings missing).

- [ ] **Step 3: Implement the core skeleton.**
  - **Dispatch:** `_ship` from the row; the death check from the Object row's `is_damageable`, `_dead`, `_dying`, `_life_time` against `kDyingThreshold`; the reached-all dedup; the kind from `ain_kind`; the breakdown goes to `timed`, NotStock to `foreign`, everything else to `run_kind`.
  - **Root:** reset at the start, then the reconcilers on handle vectors:
    - focus: a departure calls `lost_focus`;
    - `flush_got_focus` only when `pending_got_focus()`;
    - activation: the `_is_active_in_tree` row is tested and stored, and `activation_hook` is called on an edge only.
  - The root's `_focused_preprocessors` / `_active_nodes` are still written through a bridge op that stores Python lists, until Task 8.
  - **Pins:** frames register held handles with the core. Every `HostBridge` op entry pins every unpinned one through the R4 table (a dead weakref raises the R4 RuntimeError); releases go through `unpin` (P3).
  - Label every rule in the header comment.

- [ ] **Step 4: Harness and tests (R6, same commit)**, as listed in **Files**. Add `_finaliser_drop_scene`: a due PlainAI step's script removes a ConditionalAI from its PriorityList, and that ConditionalAI holds a condition whose `__del__` calls `awd.mark`. The scene asserts that the mark lands at the same log index on both sides.

- [ ] **Step 5: Build, run, expect PASS.**
  ```bash
  cmake --build build -j 6
  ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure
  ```
  Then `test_ai_walk_core.py`, `test_out_of_action_slot.py`, `test_ai_due_time_walking.py`, `test_stage3e_roster_handles.py -k "not head_on_stock_scenes"`, `test_defensive_cloak_suppression.py`, `test_stage3e_rowless_refusals.py`, `test_ai_dispatch_cache.py`, then the AI regression set.

- [ ] **Step 6: Commit** `perf(stage5c): the AI walk's dispatch and root end run in the Python-free core`.

---

### Task 6: The walk core, leaf kinds (Plain, Preprocessing, Builder)

**Files:**
- Modify: `ai_walk.{h,cc}`: the three kinds in the core; ops `queue_got_focus`, `plain_step`, `preprocess_step`, `select_target_init`, `arity_probe`, `activate_builder`.
- Modify: `aitree.cc`:
  - `plain_impl`, `preprocessing_impl` and `builder_impl` keep only their bridge-op bodies (P11: the due arms). Their not-due arms, the bypass, the arity hit and the latch test are deleted;
  - `queue_got_focus_impl` becomes the op;
  - `run_kind` no longer serves these three kinds.
- Modify: `ai_walk_test.cc`, `test_ai_walk_core.py`.

**Interfaces:**
- Consumes: Task 5's `Bridge` and `Counts`.
- Op signatures:

  ```cpp
  int queue_got_focus(int64_t node);                       // only when ain_got_focus_called == 0
  int plain_step(int64_t node, double gt);                 // writes ain_status / ain_next_update_time; calls note_due
  int preprocess_step(int64_t node, double gt, int64_t* result);  // P11; *result = the stored (P17) status
  int select_target_init(int64_t node);                    // sets ain_select_latched when the sentinel reads true
  int arity_probe(int64_t node);                           // writes the arity row (R8 miss)
  int activate_builder(int64_t node);
  ```
- The core keeps, in Python's order:
  - Plain's status gate, `_has_focus`, the reached push, the queue test, the not-due `note_due`;
  - Preprocessing's bare-node path, the latch test, the arity hit, the `_interruptable` bypass read from the row (a contained −2 raises per P7), the not-due arm, the PS mapping (`retain_subtree_focus` included), the fold;
  - Builder's two flags.

- [ ] **Step 1: Write the failing tests**

```cpp
TEST(AiWalk, NothingDueLeafTreeMakesNoBridgeCall)        // Preprocessing over Plain, both due later
TEST(AiWalk, DueLeafIsExactlyOneBridgeCall)
TEST(AiWalk, QueueGotFocusOnlyWhileTheLatchIsClear)
TEST(AiWalk, SelectTargetAskedUntilLatched)
TEST(AiWalk, ArityHitMakesNoCall_MissProbesOnce)
TEST(AiWalk, NonInterruptableActiveChildBypassesThePreprocessor)
TEST(AiWalk, SkipActiveRetainsTheSubtreesFocus)
TEST(AiWalk, BuilderActivatesOnceThenRunsAsPreprocessing)
```
```python
def test_a_settled_leaf_tree_walk_is_bridge_free(): ...   # aitree_bridge_counts delta: walks == bridge_free_walks
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. The harness is unchanged: each op makes the Python calls in the oracle's order, so the call logs are unchanged.
- [ ] **Step 4: Build, run, expect PASS.** Run the ctest pattern, `test_ai_walk_core.py`, `test_stage5a_preprocessor_kinds.py`, `test_interruptable_bypass.py`, `test_ai_driver_got_focus.py`, `test_ai_driver_fire_script_init.py`, `test_ai_script_exception_guard.py`, `test_preprocess_done_is_lethal.py`, then the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): leaf AI nodes walk natively; only due steps call Python`.

---

### Task 7: The walk core, containers (PriorityList, Sequence, Random, Conditional)

**Files:**
- Modify: `ai_walk.{h,cc}`: the four kinds, `refresh_conditional`, `_dispatch_priority_child` with its rollback, and R7 live iteration. Ops `eval_conditional`, `condition_status`, `random_draw`, `child_entry`.
- Modify: `aitree.cc`:
  - `run_kind` and the old container handlers are deleted;
  - `aitree_refresh_conditional`, `aitree_eval_conditional` and `aitree_run` route to the core (each name `aitree_run` serves today keeps working for its Python callers);
  - `eval_impl` keeps only the miss body (the `eval_conditional` op).
- Modify: `test_conditional_eval_memo.py` (`_Cond` becomes a `TGCondition` subclass driven by `SetStatus`; P7) and the differential's `_Cond` / `_StubCond`. Add the new `_mid_loop_edit_scene` (Review Focus 1).
- Modify: `ai_walk_test.cc`, `test_ai_walk_core.py`.

**Interfaces:**
- Op signatures:

  ```cpp
  int eval_conditional(int64_t node, std::span<const int64_t> statuses, int64_t* pre_fold); // memo miss; writes the memo row via the view
  int condition_status(int64_t cond, int64_t* status);       // P14: cond_status_exact == 0
  int random_draw(int64_t node, int64_t* child);              // _untried refill, random.choice, remove, re-arm, _current_child
  int child_entry(int64_t node, int64_t list_id, size_t index, int64_t* child, bool* end); // R7 old list / shape_ok == 0
  ```
- **R7 in the core.**
  - A `for` loop records `ain_ais_list_id` at its start and reads `ain_ais[i]` by index each step, so an in-place edit is seen.
  - After a bridge op, if the row's list id differs from the recorded one, the rest of the loop calls `child_entry` with the recorded id; the bridge iterates the pinned old list object.
  - A loop whose list has `shape_ok == 0` steps through `child_entry` from its start, so the bridge unpacks exactly as Python does and raises the same error.
  - Every other read of `ai._ais` in the oracle (the Sequence's `ai._ais[idx]`, `len`, `_wrap_or_finish`) is a fresh row read.

- [ ] **Step 1: Write the failing tests**

```cpp
TEST(AiWalk, NothingDueContainerTreeMakesNoBridgeCall)   // PriorityList > Conditional(memo hit) > Sequence > Plain
TEST(AiWalk, DormantPreprocessingChildIsProbedOnlyWhenDue)
TEST(AiWalk, RejectedProbeRollsBackFocusAndPending)
TEST(AiWalk, SequenceWrapsAndRearmsOnAForeverLoop)
TEST(AiWalk, SequenceHoldsOnADormantChildUnlessSkipDormant)
TEST(AiWalk, RandomDrawsOnlyWhenTheChildFinished)
TEST(AiWalk, InPlaceAppendInsideALoopIsSeen)
TEST(AiWalk, RebindingInsideALoopContinuesOverTheOldList)   // Review Focus 1
TEST(AiWalk, MemoHitNoCall_MissCallsEvalConditional)
TEST(AiWalk, ContainedDoneFoldIsOutsideTheMemo)
```
```python
def test_a_non_exact_condition_status_is_read_through_the_bridge(): ...   # Review Focus 5
def test_a_rowless_condition_raises_naming_its_type(): ...                 # P7
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. Each container body follows its oracle function statement for statement (the `_tick_priority_list`, `_tick_sequence`, `_tick_random`, `_tick_conditional` and `_refresh_conditional_status_python` bodies).
- [ ] **Step 4: Build, run, expect PASS.** Run the ctest pattern, `test_ai_walk_core.py`, `test_conditional_eval_memo.py`, `test_ai_dispatch_cache.py`, `test_ai_activation_lifecycle.py`, `test_ai_reparent_activation.py`, `test_ai_done_event.py`, then the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): container AI nodes walk natively; the transitional op is gone`.

---

### Task 8: Root lists owned (R10) and the roster by handle (R11, R15)

**Files:**
- Modify: `mirror.h` / `mirror.cc`: AiNodeRow `ain_focused`, `ain_active` (Ids) and their `_set` flags.
- Modify: `native_combat.py`: `RootNodeList(OwnedField)`. A read returns a fresh `list` of the members, through `aitree_object_of`. A write stores handles and replaces `__dict__["<name>_keep"]` with a tuple of the members, at the write's own statement.
- Modify: `ai.py`: `_focused_preprocessors` / `_active_nodes` descriptors on `ArtificialIntelligence`.
- Modify: `ai_walk.cc`: the root end rewrites the vectors, and asks `store_root_list` for the keep only when content or order changed (R10).
- Modify: `host_bindings.cc`: `NonRockShips::next_handle(int64_t* handle) -> bool`. It yields the handle with no owned reference; the object is fetched only through the bridge.
- Modify: `aitree.cc`, the roster:
  - the prologue reads `AI_MAX_SLEEP_TICKS`, `_TICK_SECONDS` and `_AI_BREAKDOWN` once (R15);
  - each ship is a row (`ai_root`: −1 skip; −2 the `get_ai` op);
  - the observer is called;
  - the stamp is a double;
  - US_DONE goes to the `root_done` op (`_done_event_fired`, the still-installed `GetAI`, `ClearAI` or `fire_ai_done`);
  - the frame's `ship` / `ai` slots are filled only when that ship's walk entered the bridge, and released where the oracle rebinds them (R11).
- Modify: `tests/helpers/ai_walk_spy.py` (P6). The native roster no longer calls `GetAI`, so `watch_roster_walks` installs the walk observer on the native side and keeps its `GetAI` wrapper for the oracle roster. Same API, same callers.
- Modify: harness snapshot root lists, read as attributes.
- Modify: `ai_walk_test.cc`, `test_ai_walk_core.py`.

**Interfaces:**
- Op signatures:

  ```cpp
  int store_root_list(int64_t root, int which);   // 0 focused, 1 active: the keep rewrite
  int get_ai(int64_t ship, int64_t* root);         // ai_root == -2
  int root_done(int64_t ship, int64_t root);       // the oracle's US_DONE tail
  ```
- Produces: `aitree_bridge_counts()["get_ai" | "root_done" | "store_root_list"]`.

- [ ] **Step 1: Write the failing tests**

```cpp
TEST(AiWalk, UnchangedRootListsAskForNoKeep)
TEST(AiWalk, AnArrivalRewritesTheKeepOnce)
```
```python
def test_root_lists_read_back_as_fresh_lists_and_deactivate_resets_them(): ...  # ships._deactivate_ai_tree
def test_the_keep_holds_departed_members_until_the_rewrite(): ...
def test_the_roster_reads_ai_root_and_never_calls_get_ai(monkeypatch): ...
def test_a_non_node_ai_slot_asks_get_ai_then_raises_on_walk(): ...  # R11 -2, then P7
def test_the_spy_still_sees_each_walk_once(): ...
def test_prologue_globals_are_read_once_per_roster(monkeypatch): ... # patched AI_MAX_SLEEP_TICKS honoured next tick
def test_a_settled_roster_tick_holds_no_ship_reference(): ...       # sys.getrefcount on a ship unchanged across the tick
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. The roster stays in `aitree.cc`, because it is per-tick orchestration. On a ship whose walk made no bridge call, its path makes no CPython call.
- [ ] **Step 4: Build, run, expect PASS.** Run the ctest pattern, `test_ai_walk_core.py`, `test_ai_detach_clears_focus.py`, `test_ai_inspector_model.py`, `test_stage3e_roster_handles.py -k "not head_on_stock_scenes"`, `test_defensive_cloak_suppression.py`, `test_stage3e_rowless_refusals.py`, `test_ai_done_event.py`, then the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): root focus lists live in rows; the roster walks by handle`.

---

### Task 9: The exit pin (non-launching)

**Files:**
- Create: `tests/unit/test_ai_walk_nothing_due_no_python.py`.
- Create: `tests/unit/test_ai_walk_core_is_python_free.py` (the tree guard).
- Modify: `tests/helpers/sdk_ai_world.py`, only if the 33-case table must move there to be shared (then `test_ai_sdk_scripts_differential.py` imports it from there).

**Interfaces:**
- Consumes: `aitree_bridge_counts()`, `sdk_ai_world.world(...)`, `retire_previous_side()`, and the SDK differential's `CASES`.

- [ ] **Step 1: Write the tests** (they should PASS on Task 8's tip; if one fails, that is a 5c bug to fix in this task, not a test to bend).

```python
# test_ai_walk_nothing_due_no_python.py
# Scene: sdk_ai_world.world(n_ships=N), one CASES tree per ship (round-robin
# over every case; drop a tree only if it contains a ConditionalAI whose
# _evalfn_memoisable verdict is False, or a NotStock node, named in a list).
# monkeypatch ai_driver.AI_MAX_SLEEP_TICKS = 0; warm-up 240 ticks; then 240 measured ticks.
# A tick QUALIFIES when (A) before it every node in each root's _active_nodes has
# _next_update_time > game_time, and (B) after it the full-tree row snapshot
# (every owned and mirrored node field, the memo and arity rows, the root lists)
# is unchanged.
@pytest.mark.parametrize("n", [8, 16])
def test_a_nothing_due_tick_makes_no_bridge_call(n):
    assert qualifying >= 20 and len(scripts_contributing) >= 5
    for each qualifying tick: delta["walks"] == n_walked and every op delta == 0
    and delta["bridge_free_walks"] == delta["walks"]
def test_a_nothing_due_tick_enters_no_python_frame(n):
    # sys.setprofile across ai_driver.tick_all_ai on qualifying ticks: no "call"
    # event (no Python frame) between aitree_tick_all's c_call and c_return
def test_bridge_free_walks_scale_with_ships(): ...   # 16-ship count == 2 x 8-ship count on qualifying ticks
```
```python
# test_ai_walk_core_is_python_free.py (tree guard)
def test_ai_walk_is_a_combat_library_source(): ...  # "src/ai_walk.cc" inside set(DAUNTLESS_COMBAT_SOURCES ...)
def test_the_core_includes_no_python(): ...         # ai_walk.h / ai_walk.cc: no "Python.h", no "PyObject"
def test_the_combat_library_has_no_python_include_path(): ...  # CMakeLists: no Python3 target or include dir
```

- [ ] **Step 2: Run, expect PASS.**
  ```bash
  uv run pytest tests/unit/test_ai_walk_nothing_due_no_python.py tests/unit/test_ai_walk_core_is_python_free.py tests/unit/test_gate_tiers.py -p no:cacheprovider
  ```
  Then the AI regression set. Prove the pin bites:
  1. `cp native/src/combat/src/ai_walk.cc /tmp/bak`.
  2. Make the not-due Plain arm call `b.unpin({})`.
  3. Build; run the test and watch it FAIL.
  4. `cp /tmp/bak native/src/combat/src/ai_walk.cc`, then `diff` (byte-identical).
  5. Rebuild.
- [ ] **Step 3: Commit** `test(stage5c): a nothing-due AI walk makes no CPython call`.

---

### Task 10: Docs

**Files:**
- `CLAUDE.md`, the "Native AI tree engine" row: the core/bridge split, the rows, the exit pin, the two test hooks.
- `native/src/host/aitree.h` header: the core in `ai_walk.cc`; every Python touch a bridge op; the pin rule (P3); the divergences added by Tasks 1-8 (R14, P7, P8, the kind-at-registration rule of P5, GetShip/GetAI not called).
- `native/src/combat/include/dauntless/combat/ai_walk.h` header: the same split, from the core's side.
- `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md`: item 5 status (5c built; merge with 5b's line), and item 7's list (the mirrored fields of Task 3, the views of Task 4).
- The 5c spec §7 Outcome. `perf-register.md`: no row (no measured run).

- [ ] **Step 1: Edit**, labelling every rule SDK-forced, our design or platform.
- [ ] **Step 2: Run** `uv run pytest tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider`.
- [ ] **Step 3: Commit** `docs(stage5c): the AI node table and the Python-free walk core`.

---

### Task 11: Mark's launch batch (only with Mark's consent, asked once)

Run each, read every failure, and fix it at the cause in a follow-up commit. No expectation may move (R16); a move is BLOCKED.

```bash
uv run pytest tests/integration/test_native_ai_ab.py -p no:cacheprovider
uv run pytest tests/integration/test_golden_fights.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "k1_gameloop or sdk_dumb_fire" -p no:cacheprovider
uv run pytest tests/unit/test_stage3e_roster_handles.py -k "head_on_stock_scenes" -p no:cacheprovider
uv run pytest tests/host/test_wings_tree.py tests/host/test_qb_km_targeting.py -p no:cacheprovider
uv run pytest tests/integration/test_stage3e_stock_counters.py tests/unit/test_stage4_exit_no_python_ship_pass.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_freed_after_scene.py tests/integration/test_defensive_cloak_cadence.py -p no:cacheprovider
```
Also run every launch test a task report named as edited. Report each result.

- [ ] **Step 1: Ask Mark** for consent. List these commands.
- [ ] **Step 2: Run** them on his yes. Fix, commit, re-run only what failed.
