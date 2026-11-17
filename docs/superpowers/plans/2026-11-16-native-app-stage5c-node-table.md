# Native App Stage 5c: the AI node table — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AI node and condition scheduling state lives in C++ mirror rows, and the walk's core moves into the Python-free `dauntless_combat` library, so a walk in which nothing is due and no focus or activation edge happens makes no CPython call.

**Architecture:** Two new mirror kinds, `AiNode` and `Condition`.
- A field the walk writes is OWNED by the row.
- A field only Python writes but the walk reads is MIRRORED, pushed on every write.
- The walk core (`native/src/combat/src/ai_walk.cc`) holds handles only.
- Every arm that needs Python is one `Bridge` method, implemented in `native/src/host/aitree.cc` with the GIL held. Most of today's per-kind code survives there.
- The frozen oracle keeps its walk bodies; only its storage reads change (R16).
- The differential harness changes in the same commit as each port.

**Tech Stack:** C++20 (`native/src/combat` with no Python include path; `native/src/host` on the CPython 3.11 C API), the Python engine (`engine/appc`), pytest, gtest/ctest.

**Spec:** `docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md` (commit 1ce9f9ada; rulings R1-R16). It builds on 5a as built:
- spec `2026-11-16-native-app-stage5a-walk-glue-design.md` (R1-R10);
- plan `docs/superpowers/plans/2026-11-16-native-app-stage5a-walk-glue.md` (P1-P9);
- ledger `.superpowers/sdd/2026-11-16-native-app-stage5a-walk-glue/progress.md`.

This plan's own ledger is `.superpowers/sdd/2026-11-16-native-app-stage5c-node-table/progress.md`, with the pre-flight rulings PF1-PF10 folded in below. 5b (`.claude/worktrees/native-app-5b`) runs in parallel and merges onto this line at its Task 9. 5c hunks sit beside 5b's, never inside them.

## Global Constraints

- **Where to work.** Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage5-ai-glue`. Run everything from there.
- **Never launch.** No `./build/dauntless`, no `tools/golden_ab.py`, no headless missions, no perf runs, and no test that boots a mission, the host or `engine.dev_missions.combat_stress`.
  - Task 11 runs those tests, and only with Mark's consent.
  - Editing a launch test in an earlier task is allowed; running it is not.
  - Each task's report names every launch test it edited.
- **Git.**
  - Banned: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`.
  - Stage explicit paths. Commit with `git commit -F <file>`, the message file in the session scratchpad, each message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Never commit to main.
- **Temporary mutation:** `cp f /tmp/bak`, mutate, run, `cp /tmp/bak f`, then `diff` to prove it byte-identical. Never restore through git.
- **Build.**
  - `cmake --build build -j 6 --target dauntless _dauntless_host` for host-only changes.
  - `cmake --build build -j 6` when `native/src/combat` or `native/tests` changes (it builds `combat_tests`).
  - Never reconfigure, never change BUILD_TYPE, never bare `-j`.
- **ctest:** `ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure`. Test names are `combat_<Suite>.<Case>` (`TEST_PREFIX` in `native/tests/combat/CMakeLists.txt`).
- **pytest:** `uv run pytest <named files> -p no:cacheprovider`. Never a directory, never an empty file list, never `uv run --active`, never a gate script. Don't run Python from the scratchpad root.
- **Launch cases inside unit files.**
  - Run `tests/unit/test_ai_walk_differential.py` with `-k "not k1_gameloop and not sdk_dumb_fire"` (`test_k1_gameloop_ai_trees` :2691 and `test_sdk_dumb_fire_trees` :2716 launch).
  - Run `tests/unit/test_stage3e_roster_handles.py` with `-k "not head_on_stock_scenes"`.
- **The AI regression set**, run by every task after its own tests:
  ```
  uv run pytest tests/unit/test_ai_sdk_scripts_differential.py tests/unit/test_ai_scheduler_invariants.py tests/unit/test_ai_no_python_walker.py tests/unit/test_ai_inspector_model.py tests/unit/test_conditional_eval_memo.py tests/unit/test_stage5a_glue_pin.py tests/unit/test_stage5a_walk_state.py tests/unit/test_stage5a_preprocessor_kinds.py tests/unit/test_stage5a_glue_gates.py tests/unit/test_stage5a_node_getters.py tests/unit/test_stage5a_walk_seams.py tests/unit/test_stage5a_gates_gone.py tests/unit/test_out_of_action_slot.py tests/unit/test_ai_due_time_walking.py tests/unit/test_ai_tree_teardown_collect.py tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider
  uv run pytest tests/unit/test_ai_walk_differential.py -k "not k1_gameloop and not sdk_dumb_fire" -p no:cacheprovider
  ```
- **Expectations never move.** Under R16 and 5a's R5, no golden or A/B expectation moves. A task that would move one stops and reports BLOCKED. Never baseline, skip or xfail a failing test; fix it at the cause.
- **The oracle is frozen** (R16, 5a R6). `tests/helpers/ai_walker_oracle.py` keeps every walk body and statement order. Only the storage edits this plan names may change it, each in the commit that moves the field. The harness (`tests/helpers/ai_walk_diff.py`) changes in the same commit as the port that needs it.
- **Appc contract (SIG-235).** No switch, fallback or per-call gate may honour a Python override of an App method.
  - The test-only hooks `aitree_set_phase_key_fn` and `aitree_set_walk_observer` are test seams, not override gates. The conftest per-test reset clears both.
  - A subclass that redefines an owned or mirrored node field as its own attribute raises TypeError at construction (`native_combat.register` → `_hidden_fields`, the Stage 3e rule). The walk is therefore never asked to honour one (PF2).
- **Test doubles.** A test double that becomes an `ArtificialIntelligence` or `TGCondition` subclass carries no class-level `_status`, `_has_focus`, `_contained_ai`, `_ais`, `_focused_preprocessors` or `_active_nodes`: those would hide a mirrored field. It sets them in `__init__` after `super().__init__()` (PF1).
- **Gate tiers.** A test renamed or deleted loses its `tests/gate_tiers/deep_pytest.txt` / `deep_gtest.txt` line in the same commit (5a precedent; `test_gate_tiers.py` fails on stale entries). Never regenerate the tier lists.
- **Headers.** Each task updates the `aitree.h` paragraph its change invalidates, the divergence list included. Task 10 does the final pass.
- **Labels.** Label every constraint you add in code or docs: **SDK-forced**, **our design** or **platform**.
- **Keep off 5b's code:** `host_bindings.cc` `fire::` / `startfire::` / `k1session` / the native context; `weapon_subsystems.py`; `native_combat.py`'s K1 entry; `ai_optimized._non_lethal_class`; `ai_driver._sync_fire_script_target_subsystem`. The overlaps that cannot be avoided are in the 5b table below.

## Rulings this plan adds (the spec's Task 0, folded in: where 5a as built differs, the code wins)

Each ruling is our design unless marked.

- **P1. Nested root walks adopt the inner state.**
  - 5a R10 built ONE current walk-state record (`WalkState`, `aitree.cc` ~:1317). A root walk started inside another replaces it, and the outer root's remaining root-end steps read the inner lists.
  - The spec's §0 and §3 item 5 assume a save/restore stack. The core keeps 5a's rule.
  - `test_a_nested_root_walk_from_the_root_end` stays green unchanged.
- **P2. Walk-state shape.**
  - 5a holds the reached, reached-all and pending lists and the ids set as owned Python collections. Task 5 turns reached, reached-all and the ids into core handle vectors plus a handle set.
  - Pending GotFocus stays bridge-side, as an owned Python list in `aitree.cc`, because only a bridge op appends to it (an arrival is an edge). The core reads only its length, a C count the host keeps beside the list.
  - The rollback truncates it through the `pending_truncate` op (PF4).
  - A root walk's start allocates nothing.
- **P3. Pins cover the walk state too** (R6, extended).
  - Every bridge op first pins, through the R4 table, every handle the core holds unpinned: live frames' locals, the reached vectors and the out-of-action slot.
  - A pinned item is released at the statement where Python released it: frame exit, root-start rebinding, the roster-end drop, or `aitree_release_walk_state()`. The release runs inside a bridge op (`unpin`).
  - A walk that never entered the bridge pins nothing and releases nothing.
- **P4. Kind bits.**
  - A handle's kind is 3 bits, masked `& 7` (`mirror.cc` :865, :873, :960; bit 63 is the sign), not the 4 bits of spec R1. Kinds 0-5 are used.
  - `AiNode = 6` and `Condition = 7` fill the space. A ninth kind needs a wider field: say so in `mirror.h`.
- **P5. The row records its kind.**
  - 5a already has the per-type kind cache (`kind_of`, `aitree_kind_cache_clear`, 5a P5).
  - The row stores `kind_of(type)` and the isinstance bitmask in `native_combat._flags`. `_push_extras` pushes it both at registration and in `resync()`, so a node built before `configure()` gets it too (PF5).
  - A `__class__` reassignment after registration is not seen. This is accepted, like 5a's once-per-type rule.
- **P6. Walk markers without Python.**
  - The 5a walk calls `ai.GetShip()` at every dispatch, and the roster calls `ship.GetAI()`. The harness's `root.GetShip` marker (5a P7) and `tests/helpers/ai_walk_spy.py` (5a P8) depend on those calls.
  - New TEST-ONLY hook `aitree_set_walk_observer(fn | None)` (precedent: `aitree_set_phase_key_fn`). When it is set, the core calls `fn(root)` where `_dispatch_ai` calls the root's `GetShip`.
  - The harness logs `("mark", "root.walk", <ship>)` on both sides: from the oracle's root `GetShip` wrapper, and natively from the observer.
  - Task 5 moves the harness to it; Task 8 moves the spy.
- **P7. R3 governs over 5a P2** (PF1).
  - A row-less object reached by the walk raises TypeError naming its type. 5a's type-test arms go:
    - Task 5: the node arms (foreign `SetActive` / `SetInactive`);
    - Task 6: the contained `IsInterruptable` arm;
    - Task 7: the condition `GetStatus` arm.
  - Every row-less double becomes a subclass. A test whose only point was a 5a duck-type arm is replaced by a test of R3's TypeError. The full list is in Tasks 5-7 **Files**.
  - A row-holding type that subclasses no stock class (kind NotStock) still dispatches through `_DISPATCH_BY_TYPE`, via the `foreign` op.
- **P8. One death rule, R12.**
  - The spec says no test rebinds `DYING_THRESHOLD` for a walk. One does: `test_out_of_action_slot.py::test_a_life_time_below_the_threshold_is_dying` (:106). R12 stands, and Task 5 rewrites that test.
  - `_ship` −1 reads as None.
  - `_ship` −2 (an object with no Object row, so not a `DamageableObject`: every one registers in `ObjectClass.__init__`) reads alive, empties the slot, and is counted.
- **P9. Owned rows hold only their type** (PF2).
  - An owned bool row cannot hold a custom truth object, and a `__dict__` write never reaches an owned row.
  - Task 2 rewrites every test that stores a probe object in, or writes `__dict__` for, an owned field. The list is in Task 2 **Files**.
- **P10. `ShipClass._ai` pushes two fields.** Its `has_ai` is also read by the defensive-cloak step (`_STOCK_DEFENSIVE_SHIP`, `defensive_cloak.cc`). The new `AiRootField` pushes `ai_root` and `has_ai` in one write.
- **P11. A due step is one bridge op** (the STEP op; corrected after Task 6). A due leaf under a wrapper (a PreprocessingAI over it) also makes the wrapper's exit `unpin` of its `contained`, which the step op pinned: a permanent P3 release, not P21's transitional op. So a settled walk makes no `unpin` (Task 8 on), and a due step makes its step op plus those P3 unpins.
  - A due PlainAI step runs in the bridge as `aitree.cc` runs it today: `GetScriptInstance`, `Update`, `int(status)`, `GetNextUpdateTime`, the reschedule.
  - A due PreprocessingAI step is 5a's due arm, also in the bridge: the script call under the script-step policy, the ManagePower and phased kinds, `aitree_set_phase_key_fn`, the FireScript sync gate and call, `GetNextUpdateTime`, the reschedule, `_note_due`.
  - The core does the not-due arms, the PS mapping and everything around them. 5a Tasks 3-5 and 5b's call sites stay where they are.
- **P12. Clocks as doubles.**
  - The min-due slot is a C double; today it is a Python float (`g_min_due`).
  - `game_time` is taken as a double at each entry (`PyFloat_AsDouble`; an int is exact below 2^53).
  - `aitree_walk_min_due()` returns a float, and `aitree_note_due(when)` takes `float(when)`.
- **P13. `_require_live` at every entry into the walk** (PF7). `aitree_tick_all`, `aitree_tick`, `aitree_run`, `aitree_refresh_conditional` and `aitree_eval_conditional` read `native_combat.__dict__["_enabled"]`. They call `_require_live()` only when it is not exactly `True` (the getters_owned `enabled_exact` precedent).
- **P14. Condition statuses are exact.**
  - `TGCondition._status` pushes its value and an exact-int flag: the type is exactly `int` and within int64.
  - A condition whose flag is clear is read through the bridge (`condition_status`), so R8's int64 key is always an exact copy.
  - A memo-view write whose key is not all exact ints stores no entry. Both walkers write through the view (R16).
- **P15. IsActive stays Python** (5a R4). It reads `_status` through the descriptor; nothing to do.
- **P16. Task layout.**
  - The spec's Task 5 is split: skeleton (Task 5) and leaf kinds (Task 6). Containers are Task 7.
  - The roster's switch to `ai_root` moves from spec Task 3 to Task 8, together with R10/R11, because it needs P6's spy and the held slots. Task 3 only pushes `ai_root`.
- **P17. R9 lives in the descriptor** (PF8).
  - `PreprocessStatusField` stores an exact int (a Python `int`, not `bool`) that is one of `PS_NORMAL..PS_INVALID` (0-4) as is.
  - Any other value is mapped by R9 LITERALLY, in the live arm's order (corrected after Task 2; the earlier "the first `PS_*` constant it `==`" wording was wrong): `PS_SKIP_ACTIVE` if it `==` 1, elif `PS_SKIP_DORMANT` if it `==` 2, elif `PS_NORMAL` if `not (value != PS_NORMAL)`, elif `PS_DONE` if it `==` 3, else `PS_INVALID`. That covers an int outside 0-4 (`7`, `2**70`), a bool, a float, a string and `None`.
  - A comparison (or its truth test) that raises raises at the store, as the live arm's comparison raised; nothing is stored or counted.
  - Each coercion counts `last_status_coerced` and logs once.
  - The US decision is unchanged: every value outside 0-4 already took the "not NORMAL → DONE" arm.
  - Both walkers write through the descriptor, so they store the same int.
- **P18. Line numbers.** The spec cites `06288ad94`; this plan cites the code as it is at `cd6787591`.
  - `aitree.cc` is 4,602 lines.
  - The harness snapshot is `ai_walk_diff.py` :552, not :433.
  - The memo injections are `test_conditional_eval_memo.py` :577/:580, not :636/:639.
  - `ships._deactivate_ai_tree` writes the root lists at `ships.py` :418-419, not :416-417.
- **P19. A foreign handler returns an exact int.** The `foreign` op converts a NotStock handler's result to int64. A result that is not an exact int within int64 raises TypeError naming the handler. Foreign types are test types only (5a R9).
- **P20. A root list holds no reference to its own root.** `RootNodeList`'s keep tuple (Task 8) leaves the root itself out. A root lists itself in `_active_nodes`, and that self-reference would only hand the root's death to the cyclic collector, at a nondeterministic point. Both walkers write through the descriptor, so they agree.
- **P21. Transitional root-list op** (PF4). Until Task 8, the root lists stay Python attributes.
  - The core reads and writes them through the `root_list` op at the four statements where the oracle reads or rebinds them.
  - The bridge-free assertions of Tasks 6-7 therefore exclude that op's count. Task 8 deletes the op.

## Overlap with 5b (every hunk named here sits beside 5b's, none inside)

| File | 5b | 5c | Task |
|---|---|---|---|
| `native/src/host/host_bindings.cc` | `fire::`, `startfire::`, `k1session`, field-strength binding, native context stack | `combat_kinds` (:18271, +`"AiNode"`, `"Condition"`); `combat_dump` AiNode / Condition branches (:18297); `NonRockShips::next_handle` beside `next` (:6918) | 1-4, 8 |
| `native/src/host/native_roster.h` | none | declare `next_handle` beside `next` (:53) | 8 |
| `native/src/combat/include/dauntless/combat/mirror.h`, `src/mirror.cc` | B9 inputs, if 5b adds them there | `Kind`, two row tables, AI fields, Object `ai_root` | 1-4, 8 |
| `native/src/combat/CMakeLists.txt`, `native/tests/combat/CMakeLists.txt` | B9's density port and its gtest | `src/ai_walk.cc`, `ai_walk_test.cc` | 5 |
| `engine/appc/native_combat.py` | K1 entry forwarders, `_SENSOR_DIALS` | `register` kinds, `_flags`, `forget_rows`, new descriptor classes, `ai_row_counts` | 1-4, 8 |
| `engine/appc/ai_driver.py` | sync body → binding | none (the bridge loads `_sync_fire_script_target_subsystem` by name, 5a R8 ii) | — |
| `tests/unit/test_stage5a_glue_pin.py` | Task 9 updates `PER_SHIP` / `ALLOWED` | none | — |
| `tests/unit/test_stage4_exit_no_python_ship_pass.py` | Task 9 deletes DRIVERS (b) | none; run in Task 11 | 11 |
| `tests/conftest.py` | possible resets | observer reset beside the phase-key reset (:1757) | 5 |
| `CLAUDE.md`, programme spec item 5 | its two rows; item 5 status | "Native AI tree engine" row; item 5 status (same paragraph: merge); item 7 list | 10 |

## Review Focus

1. **Scripts edit the tree mid-walk.** A script that edits a tree inside a due step that runs inside a container loop: SDK `AddAI` appends and sorts in place, while `RemoveAI` rebinds. Expected: an in-place edit is seen at the next index, as Python's list iterator sees it; after a rebind, the loop goes on over the old list. Pinned in Task 7 by the scene `_mid_loop_edit_scene` and the gtest `AiWalk.RebindingInsideALoopContinuesOverTheOldList`.
2. **Finalisers mid-walk.** A script drops a condition that has a `__del__`, mid-walk. Expected: its finaliser runs at the same call-log point as under the oracle (P3). Pinned in Task 5 by `_finaliser_drop_scene`.
3. **Off-thread construction.** An AI node or condition is built off the main thread. Expected: `RuntimeError` naming the class at construction, not a row-less node that fails later. Pinned in Task 1 by `test_a_node_built_off_the_main_thread_raises`.
4. **Missing rows.** A tree walked after `forget_rows`, or one that reaches an object with no row. Expected: `TypeError` naming the type, with no row write for that node; no crash and no silent skip. Pinned in Task 5 by `test_a_rowless_node_raises_naming_its_type` and `test_a_tree_walked_after_forget_rows_raises`.
5. **Non-int statuses.** A preprocessor returns `7`, `1.0`, `"x"` or `None`, or a condition's `_status` is `True` or `2.0`. Expected: the same US decision and the same stored values as the oracle, with each coercion counted. Pinned in Task 2 by `test_last_preprocess_status_coerces` and in Task 7 by `test_a_non_exact_condition_status_is_read_through_the_bridge`.

## File map

| File | Tasks | What |
|---|---|---|
| `native/src/combat/include/dauntless/combat/mirror.h`, `src/mirror.cc` | 1-4, 8 | kinds, rows, fields |
| `native/src/combat/include/dauntless/combat/ai_walk.h`, `src/ai_walk.cc` | 5-8 | the core + `Bridge` (new) |
| `native/tests/combat/mirror_test.cc`, `ai_walk_test.cc` | 1, 5-8 | gtest |
| `native/src/host/aitree.{h,cc}` | 1-10 | bindings, R4 table, `HostBridge`, deletions |
| `native/src/host/host_bindings.cc`, `native_roster.h` | 1, 8 | kind names; roster handle cursor |
| `native/src/host/getters_rows.cc` / `method_getters.cc` | 2 | `HasFocus` owned read |
| `engine/appc/native_combat.py` | 1-4, 8 | register, `_flags`, descriptors, counts |
| `engine/appc/ai.py`, `ships.py`, `ai_teardown.py`, `engine/ui/ai_inspector_model.py` | 1-4, 8 | descriptors, pushes, readers |
| `tests/helpers/ai_walker_oracle.py`, `ai_walk_diff.py`, `ai_walk_spy.py` | 2, 4, 5, 8 | R16 storage edits, harness, spy |
| `tests/conftest.py` | 5 | observer reset |
| `tests/unit/test_ai_node_rows.py`, `test_ai_node_owned_fields.py`, `test_ai_node_mirror_pushes.py`, `test_ai_node_memos.py`, `test_ai_walk_core.py`, `test_ai_walk_nothing_due_no_python.py`, `test_ai_walk_core_is_python_free.py` | 1-9 | new |

---

### Task 1: Rows exist; nothing moves

**Files:**
- Modify: `mirror.h` / `mirror.cc`:
  - `Kind::AiNode = 6`, `Kind::Condition = 7`, with the P4 note;
  - `struct AiNodeRow { int64_t ain_kind = 0, ain_isa = 0; }` and an empty `struct ConditionRow {}` (later tasks add fields);
  - two `Table`s, plus `ai_node(h)` / `condition(h)`;
  - the cases in `register_row` / `unregister_row` / `clear` / `visit` / `ref_live`;
  - `Field::ain_kind`, `Field::ain_isa` (Kind::AiNode, I).

  AI mirror keys are prefixed `ain_` (node) and `cond_` (condition), because one field name maps to one kind.
- Modify: `host_bindings.cc` :18271 `combat_kinds`: append `"AiNode", "Condition"`. `combat_dump` (:18297) gains an AiNode and a Condition branch returning every field of the row by its key (Tasks 2-4 and 8 add their fields to these branches); a stale handle still raises ValueError.
- Modify: `aitree.cc`:
  - the R4 table: a vector indexed by row index of (handle, weakref), filled by `aitree_bind_row` and read only by bridge code;
  - bindings `aitree_kind_of(type) -> int` (the existing `kind_of`), `aitree_bind_row(handle, obj)`, `aitree_object_of(handle) -> object` and `aitree_rows_clear()`;
  - P13 at all five entries: `tick_all`, `tick`, `run`, `refresh_conditional`, `eval_conditional`.
- Modify: `native_combat.py`:
  - `register` accepts `"AiNode"` / `"Condition"`. For them it skips the Object-only steps (`_part_registered`, `_k2_seen`) and calls `_h.aitree_bind_row(h, obj)`.
  - `_flags(obj, h)` gains an AiNode branch returning `{"ain_kind": _h.aitree_kind_of(type(obj)), "ain_isa": <bitmask>}`, so `_push_extras` pushes both at registration when live and in `resync()` (PF5).
  - `forget_rows` calls `_h.aitree_rows_clear()` at its end.
- Modify: `ai.py`:
  - the first statement of `ArtificialIntelligence.__init__` is `native_combat.register(self, "AiNode")`; the first statement of `TGCondition.__init__` is `native_combat.register(self, "Condition")`;
  - `__reduce_ex__` on both (R13). The state is `__dict__` minus `_nslot` and minus every `*_keep` key, plus each `_owned_fields_of(cls)` value read through its descriptor. Rebuilding calls `cls.__new__`, registers a fresh row, then writes the state through `setattr`. This is generic, so Tasks 2-4 need no edit here.
- Modify: `native/tests/combat/mirror_test.cc`. Create: `tests/unit/test_ai_node_rows.py`.

**Interfaces:**
- Produces: `Kind::AiNode`, `Kind::Condition`; `const AiNodeRow* Mirror::ai_node(int64_t) const` and `const ConditionRow* Mirror::condition(int64_t) const` (nullptr when stale or of another kind).
- Produces: `_dauntless_host.aitree_kind_of(type) -> int`, in `aitree.cc`'s `Kind` order: 0 NotStock, 1 Plain, 2 PriorityList, 3 Sequence, 4 Random, 5 Conditional, 6 Preprocessing, 7 Builder. `ain_isa` bit `k-1` is set when the type subclasses the stock class of kind `k`.
- Produces: `aitree_object_of(h)` returns the live object. It raises ValueError for a stale or unknown handle, and `RuntimeError("aitree: row <h> is live but its object is gone")` for a live row whose weakref is dead (R4).

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_rows.py
# Helpers (in the file): slot(o) = o.__dict__["_nslot"]; read(o, key) = _h.combat_dump(slot(o))[key];
# live(h) = native_combat._live(h); fid = native_combat._fid. Tasks 2-8 reuse them
# (and ids(o, key) = read(o, key) for an Ids field).
CLASSES = [(PlainAI, 1), (PriorityListAI, 2), (SequenceAI, 3), (RandomAI, 4),
           (ConditionalAI, 5), (PreprocessingAI, 6), (BuilderAI, 7)]
@pytest.mark.parametrize("cls,kind", CLASSES)
def test_every_node_has_an_ainode_row_with_its_kind(cls, kind):
    n = cls(); h = n.__dict__["_nslot"]
    assert h >> 60 == native_combat._kind("AiNode")
    assert read(n, "ain_kind") == kind
    assert _h.aitree_object_of(h) is n
def test_builder_isa_carries_the_preprocessing_bit():
    isa = read(BuilderAI(), "ain_isa"); assert isa & (1 << 5) and isa & (1 << 6)
def test_conditions_have_a_condition_row():
    for c in (TGCondition(), ConditionScript()):
        assert c.__dict__["_nslot"] >> 60 == native_combat._kind("Condition")
def test_a_row_is_freed_at_the_drain_after_its_object_dies():
    n = PlainAI(); h = n.__dict__["_nslot"]; del n; gc.collect()
    assert h in native_combat.pending_frees()
    native_combat.drain(); assert not live(h)
def test_a_cyclic_tree_frees_its_rows_at_the_next_drain():
    pre = PreprocessingAI(); inst = _Inst(); inst.pCodeAI = pre
    pre.SetPreprocessingMethod(inst, "Update"); h = pre.__dict__["_nslot"]
    del pre, inst; gc.collect(); assert h in native_combat.pending_frees()
    native_combat.drain(); assert not live(h)
def test_a_freed_slot_is_reused_with_a_new_generation():
    h1 = slot_of_freed_node(); h2 = PlainAI().__dict__["_nslot"]
    assert (h2 & 0xFFFFFFFF) == (h1 & 0xFFFFFFFF) and h2 != h1
    with pytest.raises(ValueError): _h.aitree_object_of(h1)
def test_forget_rows_drops_every_ai_row_and_the_object_table():
    n = PlainAI(); h = n.__dict__["_nslot"]
    native_combat.forget_rows(); _h.combat_clear()
    assert "_nslot" not in n.__dict__
    with pytest.raises(ValueError): _h.aitree_object_of(h)
def test_a_node_built_before_configure_has_its_kind_after_it():       # PF5
    native_combat.reset(); n = SequenceAI(); native_combat.configure({})
    assert read(n, "ain_kind") == 3
@pytest.mark.parametrize("entry", ["tick", "tick_all", "run", "refresh", "eval"])
def test_every_walk_entry_makes_the_mirror_live(entry):              # P13 / PF7
    native_combat.reset(); call_entry(entry); assert native_combat._enabled is True
def test_a_node_built_off_the_main_thread_raises():                  # Review Focus 3
    err = run_in_thread(PlainAI); assert type(err) is RuntimeError and "PlainAI" in str(err)
def test_pickle_round_trip_registers_a_fresh_row():
    n = PlainAI(None, "N"); n2 = pickle.loads(pickle.dumps(n))
    assert n2.__dict__["_nslot"] != n.__dict__["_nslot"]
    assert n2.GetName() == "N" and n2._status == n._status
    assert not any(k.endswith("_keep") for k in n2.__dict__)
```
gtest (`mirror_test.cc`):
- `combat_Mirror.AiNodeAndConditionRowsRegisterFreeAndClear`: register, set `ain_kind`, read it back, unregister to a stale handle, `clear()` frees both tables.
- `combat_Mirror.ConditionIsTheLastKindThatFits`: `static_cast<int>(Kind::Condition) == 7` and a Condition handle is `> 0`.

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_ai_node_rows.py -p no:cacheprovider` fails: `_nslot` and `aitree_object_of` are missing.

- [ ] **Step 3: Implement** as listed in **Files**. Update in this commit any test that counts the kind names or `native_combat._registry` (`grep -rn "combat_kinds\|len(native_combat._registry" tests`).

- [ ] **Step 4: Build, run, expect PASS.**
```bash
cmake --build build -j 6
ctest --test-dir build -R "combat_Mirror" --output-on-failure
uv run pytest tests/unit/test_ai_node_rows.py tests/unit/test_native_combat_mirror_store.py tests/unit/test_preprocess_done_is_lethal.py -p no:cacheprovider
```
Then run the AI regression set. Both differentials must give the same verdicts as before.

- [ ] **Step 5: Commit** `feat(stage5c): AI nodes and conditions get mirror rows`.

---

### Task 2: Owned scalars

**Files:**
- Modify: `mirror.h` / `mirror.cc` and the `combat_dump` AiNode branch: AiNodeRow `ain_status`, `ain_has_focus`, `ain_got_focus_called`, `ain_is_active_in_tree`, `ain_last_preprocess_status`, `ain_current_index`, `ain_loops_remaining` (I) and `ain_next_update_time` (F).
- Modify: `ai.py`, class-level descriptors:
  - `ArtificialIntelligence`: `_status = native_combat.OwnedScalar(int, key="ain_status")`, `_has_focus` (bool), `_got_focus_called` (bool), `_next_update_time` (float), `_is_active_in_tree` (bool);
  - `PreprocessingAI`: `_last_preprocess_status = native_combat.PreprocessStatusField()` (P17);
  - `SequenceAI`: `_current_index` (int), `_loops_remaining` (int);
  - `__init__` sets `_got_focus_called = False` and `_current_index = 0`.
- Modify: `native_combat.py`: `class PreprocessStatusField(OwnedScalar)` (P17) and `ai_row_counts() -> dict` returning `{"last_status_coerced": n}`.
- Modify: `aitree.cc`. Each read or write of the eight fields goes by handle: `__dict__["_nslot"]`, then `mirror().get_i/get_f/set_i/set_f` (risk 6 accepted). A Python value C cannot hold exactly is written with `PyObject_SetAttr`, so the descriptor raises its own error.
- Modify: `getters_rows.cc` / `method_getters.cc`: `HasFocus` reads `_has_focus` through `owned_truth`, as `is_dead` does.
- Modify: `tests/helpers/ai_walker_oracle.py` (R16). These reads and writes use the attribute instead of `__dict__`:
  - `_retain_subtree_focus`'s `_has_focus` read;
  - the `_got_focus_called` reads and writes in `_dispatch_lost_focus`, `_queue_got_focus`, `_flush_pending_got_focus` and `_dispatch_priority_child`.
- Modify: `tests/helpers/ai_walk_diff.py` :552: the snapshot reads every field with `getattr(node, f, _ABSENT)` (risk 1).
- Modify: `engine/ui/ai_inspector_model.py:152`: an attribute read.
- Modify, the P9 / PF2 rewrites:
  - `tests/unit/test_ai_walk_differential.py`:
    - :2258 `a_leaf.__dict__["_got_focus_called"] = True` becomes an attribute write.
    - `_patched_activation_scene` (:2328) and `test_the_activation_edge_reads_and_writes_like_the_stock_body` (:2380) are rewritten. Delete the `Described` property subclass and the `_Truth` class (:2317). The scene keeps its plain/truthy/falsy sequence and its `cond` gate, so edges happen on both sides.
    - `_walk_lifetime_scene` (:1989) and `test_walk_locals_are_released_where_python_releases_them` are rewritten. The `had_focus` / `idx` probes are no longer held by any walk local, because the owned rows store ints. The test asserts they are released AT the write, before that tick's first script call, on both sides. The `plain` / `pre` legs are unchanged.
  - `tests/unit/test_stage5a_gates_gone.py::test_is_active_in_tree_goes_through_a_data_descriptor` (:285) becomes `test_a_subclass_shadowing_is_active_in_tree_raises_at_construction`.
  - `tests/unit/test_stage5a_node_getters.py`: for `_has_focus`, the `__dict__` writes and deletes at :110, :119, :134 and :152 become attribute writes. The `WithProperty` / `WithClassAttr` cases (:140-155) for `_has_focus` assert TypeError at construction. `_interruptable` and `_paused` keep their cases until Task 3.
  - `tests/unit/test_ai_detach_clears_focus.py:125`, `tests/unit/test_ai_driver_leaf_focus.py:57`, `tests/unit/test_ai_driver_focus_loss.py:70, :105`: the `_got_focus_called` reads become attribute reads.
- Create: `tests/unit/test_ai_node_owned_fields.py`.

**Interfaces:**
- Consumes: Task 1's rows.
- Produces: the eight fields readable through their descriptors, with the row as the only copy while it lives; `native_combat.PreprocessStatusField`; `native_combat.ai_row_counts()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_owned_fields.py
OWNED = [(PlainAI, "_status", 0), (PlainAI, "_has_focus", False),
         (PlainAI, "_got_focus_called", False), (PlainAI, "_next_update_time", 0.0),
         (PlainAI, "_is_active_in_tree", False), (PreprocessingAI, "_last_preprocess_status", 0),
         (SequenceAI, "_current_index", 0), (SequenceAI, "_loops_remaining", 1)]
@pytest.mark.parametrize("cls,attr,initial", OWNED)
def test_the_row_is_the_only_copy(cls, attr, initial):
    n = cls(); assert getattr(n, attr) == initial and attr not in n.__dict__
def test_a_row_write_is_what_python_reads():
    n = PlainAI(); _h.combat_set_i(n.__dict__["_nslot"], fid("ain_status"), 2)
    assert n._status == 2 and n.IsActive() == 0
@pytest.mark.parametrize("value,stored", [(0, 0), (3, 3), (4, 4), (7, 4), (2**70, 4),
                                          (True, 1), (1.0, 1), (2.0, 2), ("x", 4), (None, 4)])
def test_last_preprocess_status_coerces(value, stored):                 # P17, Review Focus 5
    pre = PreprocessingAI(); before = native_combat.ai_row_counts()["last_status_coerced"]
    pre._last_preprocess_status = value
    assert pre._last_preprocess_status == stored and type(pre._last_preprocess_status) is int
    coerced = not (type(value) is int and 0 <= value <= 4)
    assert native_combat.ai_row_counts()["last_status_coerced"] - before == int(coerced)
def test_forget_rows_hands_owned_values_back():
    n = PlainAI(); n._status = 2; native_combat.forget_rows(); _h.combat_clear()
    assert n.__dict__["_status"] == 2
def test_pickle_carries_owned_values():
    s = SequenceAI(); s._current_index = 1; s._loops_remaining = -1
    s2 = pickle.loads(pickle.dumps(s))
    assert (s2._current_index, s2._loops_remaining) == (1, -1)
def test_has_focus_getter_reads_the_row():
    n = PlainAI(); _h.combat_set_i(n.__dict__["_nslot"], fid("ain_has_focus"), 1)
    assert n.HasFocus() == 1
def test_an_owned_field_rejects_what_its_row_cannot_hold():
    with pytest.raises(TypeError): PlainAI()._status = 2**70
    with pytest.raises(ZeroDivisionError): PlainAI()._has_focus = _BadBool()
def test_a_subclass_shadowing_an_owned_field_raises_at_construction():   # PF2
    class P(PlainAI):
        _status = property(lambda self: 0)
    with pytest.raises(TypeError, match="_status"): P()
def test_the_harness_snapshot_sees_a_row_change():                       # risk 1
    rec = awd.recorder_for(scene_with_one_plain())
    snap0 = rec.snapshot(); _h.combat_set_i(h_of_the_plain, fid("ain_status"), 2)
    assert rec.snapshot() != snap0
```
(`recorder_for` is the small `_Recorder` constructor the harness tests already use. If none exists, add it to `ai_walk_diff.py` in this task.)

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/unit/test_ai_node_owned_fields.py -p no:cacheprovider`

- [ ] **Step 3: Implement** as listed.
  - `PreprocessStatusField._validate` never raises; `__set__` maps the value per P17 (a raising comparison propagates from the mapping).
  - The other int fields keep `OwnedScalar(int)`'s validation. The oracle writes through the same descriptors, so any error is the same on both sides.

- [ ] **Step 4: Harness, oracle, readers and rewritten tests (R16, PF2; same commit)**, as listed in **Files**.

- [ ] **Step 5: Build, run, expect PASS.**
```bash
cmake --build build -j 6
uv run pytest tests/unit/test_ai_node_owned_fields.py tests/unit/test_ai_node_rows.py tests/unit/test_ai_detach_clears_focus.py tests/unit/test_ai_driver_leaf_focus.py tests/unit/test_ai_driver_focus_loss.py tests/unit/test_ai_reset_and_status_values.py tests/unit/test_c_getters.py tests/unit/test_ai_activation_lifecycle.py tests/unit/test_ai_driver_focus_handover.py -p no:cacheprovider
```
Then run the AI regression set.

- [ ] **Step 6: Commit** `perf(stage5c): AI node scheduling scalars live in their rows`.

---

### Task 3: Mirrored scalars and references

**Files:**
- Modify: `mirror.h` / `mirror.cc`.
  - AiNodeRow:
    - `ain_interruptable`; `ain_skip_dormant` (= `int(value)`); `ain_activated`; `ain_activation_failed`;
    - `ain_ship` (Ref Object); `ain_contained` (Ref AiNode); `ain_current_child` (Ref AiNode);
    - the child list: `ain_ais` (Ids, the child handles); `ain_ais_priority` (Ids); `ain_ais_shape_ok` (I: every entry is a node for Sequence/Random, or an exact `(int, node)` 2-tuple for PriorityList); `ain_ais_list_id` (I: `id()` of the list object);
    - `ain_conditions` (Ids of Condition);
    - the preprocessing instance: `ain_pre_inst_set`; `ain_pre_inst_addr`; `ain_pre_inst_damage_event` (I: `callable(getattr(type(inst), "DamageEvent", None))`);
    - the preprocessing method: `ain_pre_method_truth`; `ain_pre_method_id` (I, interned in an append-only table);
    - the EvalFunc: `ain_eval_fn_set`; `ain_eval_fn_addr` (I).
  - ConditionRow: `cond_status`, `cond_status_exact` (P14).
  - ObjectRow: `ai_root` (Ref AiNode). `has_ai` stays.
- Modify: `native_combat.py`:
  - new classes, each with its `_matches` for the audit: `AiChildList(NativeField)` (`_ais`), `ScriptInstanceField` (`_preprocessing_instance`), `MethodNameField` (`_preprocessing_method`), `CallableAddressField` (`_evaluation_function`), `ConditionStatusField` (P14), and `AiRootField(NativeRefField)` (P10);
  - reused classes: `TruthField` for the bools, `NativeField(int)` for `_skip_dormant`, `NativeRefField("Object" | "AiNode")`, `NativeRefList("Condition")`.
- Modify: `ai.py`:
  - the descriptors;
  - every in-place mutator calls `native_combat.push_field(self, "<field>")` after the edit: `PriorityListAI.AddAI` (after the sort), `SequenceAI.AddAI` / `RemoveAI` / `RemoveAIByIndex`, `RandomAI.AddAI`, `ConditionalAI.AddCondition` and every other `_conditions` in-place edit;
  - rebinding mutators push through the descriptor.
- Modify: `ships.py:170`: `_ai = native_combat.AiRootField()`.
- Modify: `ai_teardown.py`: the `_preprocessing_instance` write becomes `setattr(node, key, None)`. `_script_instance` is plain, so its dict write stays.
- Modify: `tests/unit/test_stage5a_node_getters.py`, for `_interruptable` (now mirrored):
  - :259 `test_a_missing_interruptable_escapes_the_walk` becomes `test_deleting_interruptable_is_refused` (`del child_ai._interruptable` raises AttributeError; the row keeps its value);
  - the :110 / :119 / :134 / :152 `__dict__` forms become attribute writes, as Task 2 did for `_has_focus`;
  - `WithProperty` (:140) asserts TypeError at construction.
- Create: `tests/unit/test_ai_node_mirror_pushes.py`.

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: the row fields above, equal to `__dict__` (the truth) after every write. Later tasks read only rows.
- Stays plain (spec §1): `_script_instance`, `_untried`, `_evalfn_memoisable`, `_external_functions`, `_last_script_error`, `_done_event_fired`, `_paused`, `_name`, `_id` and the builder blocks.

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_mirror_pushes.py  (slot / read / ids as in test_ai_node_rows.py)
def test_priority_add_ai_pushes_sorted_handles_and_keeps_list_identity():
    p = PriorityListAI(); a, b = PlainAI(), PlainAI(); lst = p._ais
    p.AddAI(a, 2); p.AddAI(b, 1)
    assert ids(p, "ain_ais") == [slot(b), slot(a)] and ids(p, "ain_ais_priority") == [1, 2]
    assert read(p, "ain_ais_list_id") == id(lst) and p._ais is lst
def test_priority_remove_ai_rebinds_and_pushes_a_new_list_id():
    p.RemoveAI(a); assert ids(p, "ain_ais") == [slot(b)] and read(p, "ain_ais_list_id") == id(p._ais) != id(lst)
def test_sequence_add_remove_and_remove_by_index_push():
    s.AddAI(a); s.AddAI(b); s.RemoveAI(a); assert ids(s, "ain_ais") == [slot(b)]
    s.RemoveAIByIndex(0); assert ids(s, "ain_ais") == []
def test_random_add_ai_pushes():
    r.AddAI(a); assert ids(r, "ain_ais") == [slot(a)]
def test_a_malformed_priority_entry_clears_shape_ok():
    p._ais = [("x", a)]; assert read(p, "ain_ais_shape_ok") == 0
    p._ais = [(1, a)];   assert read(p, "ain_ais_shape_ok") == 1
def test_add_condition_pushes_condition_handles():
    c.AddCondition(t); assert ids(c, "ain_conditions") == [slot(t)]
def test_set_contained_and_current_child_push():
    pre.SetContainedAI(a); assert read(pre, "ain_contained") == slot(a)
    pre.SetContainedAI(None); assert read(pre, "ain_contained") == -1
def test_preprocessing_instance_records_presence_address_and_damage_event():
    pre.SetPreprocessingMethod(_WithDamageEvent(), "Update")
    assert read(pre, "ain_pre_inst_set") == 1 and read(pre, "ain_pre_inst_damage_event") == 1
    assert read(pre, "ain_pre_inst_addr") == id(pre._preprocessing_instance)
def test_preprocessing_method_records_truth_and_a_stable_id():
    pre._preprocessing_method = "Update"; i1 = read(pre, "ain_pre_method_id")
    q._preprocessing_method = "Update"; assert read(q, "ain_pre_method_id") == i1
    pre._preprocessing_method = ""; assert read(pre, "ain_pre_method_truth") == 0
def test_evaluation_function_records_presence_and_address():
    c.SetEvaluationFunction(f); assert read(c, "ain_eval_fn_addr") == id(f)
@pytest.mark.parametrize("value,exact", [(1, 1), (True, 0), (2.0, 0), (2**70, 0)])
def test_condition_status_exact_flag(value, exact):                       # P14
    t = TGCondition(); t._status = value; assert read(t, "cond_status_exact") == exact
def test_set_ai_and_clear_ai_push_ai_root_and_has_ai():
    ship.SetAI(a);  assert (read(ship, "ai_root"), read(ship, "has_ai")) == (slot(a), 1)
    ship._ai = object(); assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-2, 1)
    ship.ClearAI(); assert (read(ship, "ai_root"), read(ship, "has_ai")) == (-1, 0)
def test_the_audit_is_clean_over_the_33_sdk_trees():
    # sdk_ai_world.world(n_ships=2); one ship per CASES builder from test_ai_sdk_scripts_differential;
    # native_combat.configure({"DAUNTLESS_NATIVE_AUDIT": "1"}); 60 native ticks; audit_mirror()
    assert native_combat.audit_failures() == []
```

- [ ] **Step 2: Run, expect FAIL.**

- [ ] **Step 3: Implement** as listed. The walk logic is unchanged in this task: `aitree.cc` still reads these fields through Python.

- [ ] **Step 4: Build, run, expect PASS.**
```bash
cmake --build build -j 6
uv run pytest tests/unit/test_ai_node_mirror_pushes.py tests/unit/test_ai_node_rows.py tests/unit/test_ai_node_owned_fields.py tests/unit/test_ai_teardown_on_death.py tests/unit/test_ai_reparent_activation.py tests/unit/test_defensive_cloak_suppression.py -p no:cacheprovider
```
Then run the AI regression set.

- [ ] **Step 5: Commit** `feat(stage5c): the AI tree's links and flags are mirrored into rows`.

---

### Task 4: Native memos and the SelectTarget latch (R8, R14)

**Files:**
- Modify: `mirror.h` / `mirror.cc`, AiNodeRow:
  - the EvalFunc memo: `ain_memo_set`, `ain_memo_fn_addr`, `ain_memo_key` (Ids), `ain_memo_status`;
  - the arity cache: `ain_arity_set`, `ain_arity_inst_addr`, `ain_arity_method_id`, `ain_arity`;
  - the latch: `ain_select_latched`.
- Modify: `native_combat.py`:
  - `EvalMemoField` (`_evalfn_cache`) and `ArityCacheField` (`_preprocess_arity_cache`), both get/set data descriptors.
    - A write takes the full tuple. The object part goes to a side slot (`__dict__["_evalfn_cache_keep"]` / `__dict__["_preprocess_arity_cache_keep"]`) and its address to the row.
    - A key that is not all exact ints stores no entry (P14).
    - A read returns `(fn, key tuple, status)` / `(inst, method str, arity)`, or raises AttributeError when unset.
  - `ScriptInstanceField` (Task 3): its push also clears `ain_select_latched` (PF10).
- Modify: `ai.py`: the two descriptors.
- Modify: `aitree.cc`:
  - `eval_impl` tests and writes the row memo. A hit is address-equal plus key-equal, in C, with no tuple built.
  - `preprocessing_impl`'s arity test reads the row.
  - The SelectTarget gate (R14): `ain_pre_inst_damage_event == 0` means nothing is read. Set and unlatched means 5a's gate runs; the latch is set once `_dauntless_codeaiset_done` reads true.
- Modify: the oracle (R16). `_eval_conditional_python`'s read and write of `_evalfn_cache`, and `_tick_preprocessing`'s read of `_preprocess_arity_cache`, become attribute access (`getattr(ai, "_evalfn_cache", None)` and `getattr(ai, "_preprocess_arity_cache", None)` for the reads).
- Modify: harness :555: the `_evalfn_cache` read becomes an attribute read.
- Modify: `tests/unit/test_conditional_eval_memo.py` (PF3):
  - :373 (`test_a_stub_condition_status_is_never_written_into_the_memo_key`) and :459 (`test_an_evalfunc_raising_a_base_exception_propagates`) assert on the row memo: `with pytest.raises(AttributeError): ai._evalfn_cache` and `read(ai, "ain_memo_set") == 0`.
  - :560 becomes an attribute read.
  - :577/:580 (injections) are rewritten. `test_a_cached_answer_for_other_args_is_not_reused` reaches its state through two EvalFunc calls with different condition statuses. The `(1.0,)` float-key leg becomes "a non-int key stores no entry".
- Create: `tests/unit/test_ai_node_memos.py`.

**Interfaces:**
- Produces: `_evalfn_cache` / `_preprocess_arity_cache` as views; a native memo hit costs no Python; `ain_select_latched`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/unit/test_ai_node_memos.py  (_Counted wraps an EvalFunc, counting calls; memoisable)
def test_a_memo_hit_calls_no_python():
    f = _Counted(); c = conditional([cond(1)], f)
    for _ in range(5): ai_driver._refresh_conditional_status(c)
    assert f.calls == 1
def test_a_new_evalfunc_misses():
    c.SetEvaluationFunction(g); ai_driver._refresh_conditional_status(c); assert g.calls == 1
def test_the_view_reads_back_fn_key_status():
    assert c._evalfn_cache == (f, (1,), US_ACTIVE)
def test_a_non_int_key_stores_no_entry():                                  # P14
    with pytest.raises(AttributeError): conditional_with_key((True,))._evalfn_cache
def test_the_memo_keeps_its_function_alive():
    r = weakref.ref(f); del f; gc.collect(); assert r() is not None
    c.SetEvaluationFunction(other); ai_driver._refresh_conditional_status(c); gc.collect()
    assert r() is None
def test_arity_hit_after_one_probe(monkeypatch):
    n = counting(monkeypatch, inspect, "signature")
    for t in range(5): tick_ai(pre, float(t))
    assert n.calls == 1
def test_arity_misses_on_a_new_instance_or_method(monkeypatch):
    pre.SetPreprocessingMethod(_Inst(), "Update"); tick_ai(pre, 9.0); assert n.calls == 2
def test_select_target_is_never_asked_without_damage_event(monkeypatch):
    calls = spy(monkeypatch, ai_driver, "_ensure_select_target_initialized")
    for t in range(5): tick_ai(pre_without_damage_event, float(t))
    assert calls == []
def test_select_target_latches_after_init_and_clears_on_a_new_instance(monkeypatch):
    for t in range(5): tick_ai(select_pre, float(t))
    assert len(calls) == 1 and read(select_pre, "ain_select_latched") == 1
    select_pre.SetPreprocessingMethod(_SelectLike(), "Update"); tick_ai(select_pre, 9.0)
    assert len(calls) == 2
def test_an_instance_level_damage_event_is_not_seen(monkeypatch):           # R14 accepted divergence
    inst = _Inst(); inst.DamageEvent = lambda *a: None; pre.SetPreprocessingMethod(inst, "Update")
    tick_ai(pre, 0.0); assert calls == []
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. Add the R14 divergence to `aitree.h`.
- [ ] **Step 4: Build, run, expect PASS.**
```bash
cmake --build build -j 6
uv run pytest tests/unit/test_ai_node_memos.py tests/unit/test_conditional_eval_memo.py tests/unit/test_ai_driver_fire_script_init.py tests/unit/test_stage5a_glue_gates.py -p no:cacheprovider
```
Then run the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): EvalFunc memo, arity cache and SelectTarget latch live in rows`.

---

### Task 5: The walk core, skeleton

**Files:**
- Create: `native/src/combat/include/dauntless/combat/ai_walk.h` and `native/src/combat/src/ai_walk.cc`, and add `src/ai_walk.cc` to `DAUNTLESS_COMBAT_SOURCES`.
- Create: `native/tests/combat/ai_walk_test.cc`, and add it to `combat_tests`.
- Modify: `aitree.cc`:
  - `class HostBridge : public ai_walk::Bridge`, with the GIL held; every op starts with the P3 pin step;
  - replace `tick_impl`, `dispatch_impl`, the three reconcilers and `flush_pending_impl` with core calls;
  - the per-kind handlers stay, reached through `run_kind`; their walk-state appends and rollbacks call the core's walk-state API;
  - delete `ws_*` and `WalkState`; pending GotFocus stays here (P2);
  - delete `death_check` and `g_damageable` (R12);
  - new bindings `aitree_bridge_counts()` and `aitree_set_walk_observer(fn | None)`;
  - delete the node type-test arms (P7).
- Modify: `tests/conftest.py` :1757 (beside the phase-key reset): call `aitree_set_walk_observer(None)`.
- Modify: `tests/helpers/ai_walk_diff.py` (P6): the root `GetShip` wrapper logs `("mark", "root.walk", ship)` instead of a call pair, the native side installs the observer, and `walked_ticks` reads the mark.
- Modify, the PF1 node doubles: each becomes an `ArtificialIntelligence` subclass (NotStock) that keeps its `_DISPATCH_BY_TYPE` handler, with its class-level node fields moved into `__init__`:
  - `tests/unit/test_out_of_action_slot.py` `_Node` (:39);
  - `tests/unit/test_ai_due_time_walking.py` `_Node` (:39);
  - `tests/unit/test_stage5a_walk_seams.py` `_Foreign` (:116);
  - `tests/unit/test_ai_scheduler_invariants.py` `_Foreign` (:355, inside `test_a_node_type_matching_no_handler_is_resolved_only_once`);
  - `tests/unit/test_ai_tree_teardown_collect.py` `_Node` (:53);
  - `tests/unit/test_stage5a_walk_state.py` `_Probe` (:36). It keeps its root-list properties until Task 8 (P21 writes them by `setattr`);
  - `tests/unit/test_conditional_eval_memo.py` `_Child` (:603);
  - the differential's `_ProbeRoot` (:1118). Its `__setattr__` keeps dropping callables and `_active_nodes`; it calls `super().__init__()`, then sets `_id`.
- Modify, the PF1 deletions:
  - `tests/unit/test_stage5a_gates_gone.py` `test_a_foreign_non_ai_node_has_its_set_active_called` (:267) and its `_Foreign` (:248) are replaced by `test_a_rowless_reached_node_raises_type_error`.
- Modify, P8: in `test_out_of_action_slot.py`, `test_a_life_time_below_the_threshold_is_dying` (:106) becomes `test_life_time_against_the_native_threshold`: life time 5.0 is dying, 2e6 is alive, no rebinding.
- Modify, P19: the differential's `_lifetime_scene` (:1151) and `test_roster_locals_are_released_where_python_releases_them` (:1199). The foreign handler's `status(...)` probes become plain ints. The test keeps `("del root", "PA")` / `("del root", "PB")` in the marks, and its tick-0 order assertion moves from `del status B0` to `del root PB` after B's replacement walk. `marks` is `{"del root"}`.
- Modify, Review Focus 2: add `_finaliser_drop_scene` and its test to the differential.
- Create: `tests/unit/test_ai_walk_core.py`.

**Interfaces:**

```cpp
// ai_walk.h (dauntless_combat: no Python include, no PyObject)
namespace dauntless::combat::ai_walk {
inline constexpr int64_t kUsActive = 0, kUsDone = 1, kUsDormant = 2;            // R15: ai.py's
inline constexpr int64_t kPsNormal = 0, kPsSkipActive = 1, kPsSkipDormant = 2,
                         kPsDone = 3, kPsInvalid = 4;
inline constexpr double kDyingThreshold = 1.0e6;                               // R12, objects.py:42
enum class NodeKind : int64_t { NotStock, Plain, PriorityList, Sequence, Random,
                                Conditional, Preprocessing, Builder };
enum class RootList : int { Focused = 0, Active = 1 };
enum class Op : int { RunKind, Foreign, Timed, LostFocus, FlushGotFocus, PendingTruncate,
                      ActivationHook, RootList, ObserveRoot, Unpin,
                      /* Task 6 */ QueueGotFocus, PlainStep, PreprocessStep,
                      SelectTargetInit, ArityProbe, ActivateBuilder,
                      /* Task 7 */ EvalConditional, ConditionStatus, RandomDraw, ChildEntry,
                      /* Task 8 */ StoreRootKeep, GetAI, RootDone, kCount };
// Each op: 0, or -1 with a Python error pending (the core unwinds at that statement).
class Bridge {
public:
    virtual ~Bridge() = default;
    virtual int run_kind(int64_t node, NodeKind kind, double gt, int64_t* status) = 0;   // gone in Task 7
    virtual int foreign(int64_t node, double gt, int64_t* status) = 0;   // NotStock: _DISPATCH_BY_TYPE (P19)
    virtual int timed(int64_t node, NodeKind kind, double gt, int64_t* status) = 0;  // _AI_BREAKDOWN
    virtual int lost_focus(int64_t node) = 0;                // _dispatch_lost_focus's body
    virtual int flush_got_focus() = 0;                       // _flush_pending_got_focus's body
    virtual size_t pending_len() const = 0;                  // P2: no Python
    virtual int pending_truncate(size_t n) = 0;              // PF4: del _pending_got_focus[n:]
    virtual int activation_hook(int64_t node, bool activated) = 0;  // _on_activated / _on_deactivated
    // P21 (gone in Task 8): load = getattr(root, name, ()) into *handles (each a node's _nslot;
    // a row-less member raises R3's TypeError); store = setattr(root, name, list(handles)).
    virtual int root_list(int64_t root, RootList which, bool store,
                          std::vector<int64_t>* handles) = 0;
    virtual int observe_root(int64_t root) = 0;              // TEST-ONLY observer (P6)
    virtual int unpin(std::span<const int64_t> handles) = 0; // P3
    virtual bool breakdown() const = 0;                      // _AI_BREAKDOWN, read once per entry (R15)
};
struct Counts { uint64_t walks = 0, bridge_free_walks = 0, death_checks = 0;
                std::array<uint64_t, size_t(Op::kCount)> ops{};
                std::array<uint64_t, 8> kind_runs{}; };
int tick(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status);  // tick_ai's body
void note_due(double when); double min_due(); void min_due_reset();
long depth();
int release_walk_state(Bridge& b);     // 1 dropped, 0 not, -1 error (5a's release_walk_state)
// Walk-state API for the transitional handlers (deleted with them in Task 7):
void reached_push(int64_t node); size_t reached_len(); size_t reached_all_len();
// del reached[focus_n:], reached_all[all_n:] and, through b.pending_truncate, pending[pending_n:];
// then the handle set rebuilt from reached_all (the rollback's statements, in its order).
int reached_truncate(Bridge& b, size_t focus_n, size_t all_n, size_t pending_n);
const Counts& counts();
}
```

- Produces: `_dauntless_host.aitree_bridge_counts() -> dict` with keys `walks`, `bridge_free_walks` and one per `Op` in snake case. A walk is bridge-free when no op ran during it.
- Produces: `aitree_walk_counts()`, `aitree_death_checks()`, `aitree_reconcile_counts()` and `aitree_focus_depth()`, with their shapes unchanged, read from `Counts`.
- Produces: `aitree_set_walk_observer(fn | None)`; `fn(root_node)` is called once per root dispatch.
- The core never holds a row pointer across a bridge op: a script may grow the tables, so it re-reads by handle.

- [ ] **Step 1: Write the failing tests.** gtest `ai_walk_test.cc` uses a `FakeBridge` that records ops in order, and a Mirror whose rows are set by its setters:

| Test | Asserts |
|---|---|
| `AiWalk.DyingShipEndsTheNodeWithNoBridgeCall` | ship `_dying=1`: status `kUsDone`, `ops.empty()` |
| `AiWalk.LifeTimeBelowTheThresholdIsDying` | `_life_time = 5.0` gives `kUsDone`; `2e6` runs the node |
| `AiWalk.NonDamageableShipIsAlive` | `is_damageable = 0` with `_dead = 1`: the node runs |
| `AiWalk.OneDeathCheckPerShipPerRoot` | parent and child on one ship: `counts().death_checks` delta is 1 |
| `AiWalk.ReachedAllIsDeduplicatedByHandle` | a node dispatched twice is reached once |
| `AiWalk.NotStockGoesToForeign` | the op log is `{Foreign}` with that node's handle |
| `AiWalk.RootEndWithNoChangeMakesNoBridgeCall` | a second walk with the same reached set and nothing pending has no `LostFocus`, `FlushGotFocus`, `ActivationHook` or `Unpin` in the op log |
| `AiWalk.LostFocusThenFlushThenActivationInPythonsOrder` | the op log order is `LostFocus`, `FlushGotFocus`, `ActivationHook(false)`, `ActivationHook(true)` |
| `AiWalk.NoBridgeCallNoPins` | `FakeBridge.pinned.empty()` after a bridge-free walk |
| `AiWalk.FirstBridgeCallPinsEverythingHeldOnce` | each held handle is pinned exactly once |
| `AiWalk.PinsReleaseAtTheNextRootStart` | the `Unpin` op carries the previous walk's handles, at the next root start |
| `AiWalk.NodeCreatedInsideABridgeCallIsWalked` | the fake's `run_kind` registers a row and links it: it is dispatched |
| `AiWalk.NestedRootAdoptsTheInnerState` | P1: after an inner root walk from `activation_hook`, the outer stores the inner reached set |
| `AiWalk.ReachedTruncateCutsPendingThroughTheBridge` | `PendingTruncate(n)` is called only when `pending_len() > n` |

```python
# tests/unit/test_ai_walk_core.py
def test_us_and_ps_constants_match_ai_py():                       # R15
    assert _h.aitree_constants() == {"US_ACTIVE": 0, "US_DONE": 1, "US_DORMANT": 2,
        "PS_NORMAL": 0, "PS_SKIP_ACTIVE": 1, "PS_SKIP_DORMANT": 2, "PS_DONE": 3, "PS_INVALID": 4}
    assert all(getattr(ArtificialIntelligence, k, getattr(PreprocessingAI, k, None)) == v
               for k, v in _h.aitree_constants().items())
def test_the_dying_threshold_twin_matches_objects():               # R12
    assert _h.aitree_constants()["DYING_THRESHOLD"] == objects.DYING_THRESHOLD == 1.0e6
def test_a_rowless_node_raises_naming_its_type():                   # Review Focus 4
    p = PriorityListAI(); p._ais = [(1, _Duck())]
    with pytest.raises(TypeError, match="_Duck"): tick_ai(p, 0.0)
    assert p._status == US_ACTIVE                                    # nothing written after the raise
def test_a_tree_walked_after_forget_rows_raises():                  # Review Focus 4
    n = PlainAI(); native_combat.forget_rows(); _h.combat_clear()
    with pytest.raises(TypeError, match="PlainAI"): tick_ai(n, 0.0)
def test_a_rowless_ship_reads_alive_and_is_counted():               # P8
    n = _CountingNode(); n._ship = object(); d = _h.aitree_death_checks()
    tick_ai(n, 0.0); assert n.runs == 1 and _h.aitree_death_checks() - d == 1
def test_the_walk_observer_sees_each_root_once_and_is_cleared():
    seen = []; _h.aitree_set_walk_observer(seen.append)
    tick_ai(root, 0.0); assert seen == [root]
    _h.aitree_set_walk_observer(None); tick_ai(root, 1.0); assert seen == [root]
def test_get_ship_is_not_called_by_the_walk():
    root.GetShip = _raise; assert tick_ai(root, 0.0) == US_ACTIVE
def test_a_rowless_reached_node_raises_type_error():                # PF1, replaces gates_gone :267
    with pytest.raises(TypeError, match="_Foreign"): tick_ai(_Foreign(), 0.0)
```
(`aitree_constants()` is a new test binding returning the C values; it is added in this task.)

- [ ] **Step 2: Run, expect FAIL.** `ai_walk.h` and the bindings are missing.

- [ ] **Step 3: Implement the core skeleton.**
  - **Dispatch:**
    - `_ship` comes from the row.
    - The death check reads the Object row's `is_damageable`, `_dead`, `_dying` and `_life_time` against `kDyingThreshold`.
    - Then the reached-all dedup and the kind from `ain_kind`.
    - Routing: the breakdown → `timed`; NotStock → `foreign`; every other kind → `run_kind`.
  - **Root:**
    - Reset at the start.
    - The focus reconcile: previous from `root_list(Focused, load)`; a departure → `lost_focus`; then `root_list(Focused, store)`.
    - `flush_got_focus` only when `pending_len() > 0`.
    - The activation reconcile: previous from `root_list(Active, load)`. The `_is_active_in_tree` row is tested and stored, and `activation_hook` runs on an edge only. Then `root_list(Active, store)`.
  - **Pins:** frames register held handles with the core. Each `HostBridge` op entry pins every unpinned one through the R4 table; a dead weakref raises the R4 RuntimeError. Releases go through `unpin` (P3).
  - Label every rule in the header comment.

- [ ] **Step 4: Harness and tests (R6, PF1, same commit)**, as listed in **Files**.

  `_finaliser_drop_scene` works like this:
  - A due PlainAI step's script calls `root.RemoveAI(gated)` on the ship's PriorityList.
  - `gated` is a ConditionalAI holding the scene's only reference to a TGCondition subclass whose `__del__` calls `awd.mark(owner, "cond del")`.
  - The test asserts `rec.ticks[t][0].index(("mark", "cond del"))` is the same index on both sides (`run_walk_diff` compares the logs). The mark lands after the removing script's `("ret", "script.Update", ...)` entry and before the root end's first `cond.SetInactive` call.

- [ ] **Step 5: Build, run, expect PASS.**
```bash
cmake --build build -j 6
ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure
uv run pytest tests/unit/test_ai_walk_core.py tests/unit/test_out_of_action_slot.py tests/unit/test_ai_due_time_walking.py tests/unit/test_defensive_cloak_suppression.py tests/unit/test_stage3e_rowless_refusals.py tests/unit/test_ai_dispatch_cache.py -p no:cacheprovider
uv run pytest tests/unit/test_stage3e_roster_handles.py -k "not head_on_stock_scenes" -p no:cacheprovider
```
Then run the AI regression set.

- [ ] **Step 6: Commit** `perf(stage5c): the AI walk's dispatch and root end run in the Python-free core`.

---

### Task 6: The walk core, leaf kinds (Plain, Preprocessing, Builder)

**Files:**
- Modify: `ai_walk.{h,cc}`: the three kinds move into the core, with the ops below.
- Modify: `aitree.cc`:
  - `plain_impl`, `preprocessing_impl` and `builder_impl` keep only their bridge-op bodies, the P11 due arms. Their not-due arms, the bypass, the arity hit and the latch test are deleted;
  - `queue_got_focus_impl` becomes the op;
  - `run_kind` stops serving these three kinds;
  - the contained `IsInterruptable` type-test arm is deleted (P7).
- Modify, PF1: `tests/unit/test_stage5a_node_getters.py` `test_a_foreign_contained_object_has_its_method_called` (:291) and its `_Foreign` (:264) are replaced by `test_a_rowless_contained_object_raises_type_error`.
- Modify: `ai_walk_test.cc`, `test_ai_walk_core.py`.

**Interfaces:**
- Consumes: Task 5's `Bridge`, `Counts` and `RootList`.
- Bridge methods added:

  ```cpp
  virtual int queue_got_focus(int64_t node) = 0;                 // only while ain_got_focus_called == 0
  virtual int plain_step(int64_t node, double gt) = 0;           // writes ain_status / ain_next_update_time, calls note_due
  virtual int preprocess_step(int64_t node, double gt, int64_t* result) = 0;  // P11; *result = the stored (P17) status
  virtual int select_target_init(int64_t node) = 0;              // sets ain_select_latched when the sentinel reads true
  virtual int arity_probe(int64_t node) = 0;                     // writes the arity row (R8 miss)
  virtual int activate_builder(int64_t node) = 0;
  ```
- The core keeps, in Python's order:
  - Plain: the status gate, `_has_focus`, the reached push, the queue test and the not-due `note_due`.
  - Preprocessing: the bare-node path, the latch test, the arity hit, and the `_interruptable` bypass read from the row (a −2 contained raises, P7). Then the not-due arm, the PS mapping (with `retain_subtree_focus`) and the fold.
  - Builder: its two flags.

- [ ] **Step 1: Write the failing tests**

| gtest | Asserts |
|---|---|
| `AiWalk.NothingDueLeafTreeMakesNoBridgeCall` | Preprocessing over Plain, both due later: every op count is 0 except `RootList` (P21) |
| `AiWalk.DueLeafIsExactlyOneBridgeCall` | due Plain: the ops other than `RootList` are exactly `{PlainStep}` |
| `AiWalk.QueueGotFocusOnlyWhileTheLatchIsClear` | latch 0: one `QueueGotFocus`; latch 1: none |
| `AiWalk.SelectTargetAskedUntilLatched` | `damage_event = 1`: `SelectTargetInit` on each walk until the fake sets the latch, then none |
| `AiWalk.ArityHitMakesNoCall` | arity row matches: no `ArityProbe` |
| `AiWalk.ArityMissProbesOnce` | arity row stale: exactly one `ArityProbe` |
| `AiWalk.NonInterruptableActiveChildBypassesThePreprocessor` | contained active with `ain_interruptable = 0`: no `PreprocessStep`; the contained node runs |
| `AiWalk.SkipActiveRetainsTheSubtreesFocus` | `*result = kPsSkipActive`: the focused descendants stay in reached |
| `AiWalk.BuilderActivatesOnceThenRunsAsPreprocessing` | first walk `ActivateBuilder` then `PreprocessStep`; second walk no `ActivateBuilder` |

```python
def test_a_settled_leaf_tree_walk_is_bridge_free():
    for t in range(3): tick_ai(pre_over_plain, t * 0.01)               # settle: due arms ran
    d0 = _h.aitree_bridge_counts(); tick_ai(pre_over_plain, 0.035)     # nothing due at 0.035
    d = delta(d0, _h.aitree_bridge_counts())
    assert all(v == 0 for k, v in d.items() if k not in ("walks", "bridge_free_walks", "root_list"))
def test_a_rowless_contained_object_raises_type_error():               # PF1, replaces node_getters :291
    pre = PreprocessingAI(); pre._contained_ai = _Foreign(1)
    with pytest.raises(TypeError, match="_Foreign"): tick_ai(pre, 0.0)
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. The harness is unchanged, because each op makes the Python calls in the oracle's order.
- [ ] **Step 4: Build, run, expect PASS.**
```bash
cmake --build build -j 6
ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure
uv run pytest tests/unit/test_ai_walk_core.py tests/unit/test_interruptable_bypass.py tests/unit/test_ai_driver_got_focus.py tests/unit/test_ai_driver_fire_script_init.py tests/unit/test_ai_script_exception_guard.py tests/unit/test_preprocess_done_is_lethal.py -p no:cacheprovider
```
Then run the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): leaf AI nodes walk natively; only due steps call Python`.

---

### Task 7: The walk core, containers (PriorityList, Sequence, Random, Conditional)

**Files:**
- Modify: `ai_walk.{h,cc}`:
  - the four kinds, `refresh_conditional`, `_dispatch_priority_child` with its rollback, and R7 live iteration;
  - the ops below;
  - the transitional walk-state API (`reached_push`, `reached_len`, `reached_all_len`, `reached_truncate`) becomes core-internal.
- Modify: `aitree.cc`:
  - delete `run_kind` and the old container handlers;
  - route `aitree_refresh_conditional`, `aitree_eval_conditional` and `aitree_run` to the core. Every name `aitree_run` serves today keeps working for its Python callers;
  - `eval_impl` keeps only the miss body (the `eval_conditional` op);
  - delete the condition `GetStatus` type-test arm (P7).
- Modify, the PF1 condition doubles, each made a `TGCondition` subclass driven by `SetStatus` / `_status`:
  - `tests/unit/test_conditional_eval_memo.py` `_Cond` (:52, with its `Probe` subclass at :516) and `_StubCond` (:359);
  - the differential's `Marked` (in `_s2_lifetime_scene`, :1529) and `RaisingCond` (in `_glue_escape_scene`, :2643).
- Modify, the PF1 rewrites:
  - `test_without_an_evalfunc_any_stops_at_the_first_non_zero` (:510): its order probe was a `GetStatus` override, which a TGCondition no longer runs. It is rewritten to assert the result only (`ai._status == US_ACTIVE` with statuses `0, 1, 1`).
  - `_s2_lifetime_scene` / `test_conditional_locals_are_released_where_python_releases_them` (:1571): the `c*` probes go, and the test asserts the `e1` EvalFunc probe is released before the leaf's `script.Update` on tick 0.
  - `_glue_escape_scene`'s condition leg: a TGCondition status read cannot raise, so that leg is deleted from `test_engine_glue_raising_escapes_the_walk` (:2683); the expected escape list loses `"_cond"`.
  - `tests/unit/test_stage5a_gates_gone.py` `test_a_condition_that_is_not_a_tgcondition_has_get_status_called` (:123) is replaced by `test_a_rowless_condition_raises_type_error`.
- Modify: add the new `_mid_loop_edit_scene` and its test to the differential (Review Focus 1).
- Modify: `ai_walk_test.cc`, `test_ai_walk_core.py`.

**Interfaces:**
- Bridge methods added:

  ```cpp
  virtual int eval_conditional(int64_t node, std::span<const int64_t> statuses, int64_t* pre_fold) = 0;
  virtual int condition_status(int64_t cond, int64_t* status) = 0;   // P14: cond_status_exact == 0
  virtual int random_draw(int64_t node, int64_t* child) = 0;          // _untried refill, random.choice, remove, re-arm, _current_child
  virtual int child_entry(int64_t node, int64_t list_id, size_t index, int64_t* child, bool* end) = 0;  // R7
  ```
- **R7 in the core:**
  - A `for` loop records `ain_ais_list_id` at its start and reads `ain_ais[i]` by index at each step, so an in-place edit is seen.
  - After a bridge op, if the row's list id differs from the recorded one, the rest of the loop calls `child_entry` with the recorded id: the bridge iterates the pinned old list object.
  - A loop whose list has `ain_ais_shape_ok == 0` steps through `child_entry` from its start, so the bridge unpacks exactly as Python and raises the same error.
  - Every other read of `ai._ais` in the oracle (the Sequence's `ai._ais[idx]`, `len`, `_wrap_or_finish`) is a fresh row read.

- [ ] **Step 1: Write the failing tests**

| gtest | Asserts |
|---|---|
| `AiWalk.NothingDueContainerTreeMakesNoBridgeCall` | PriorityList > Conditional (memo hit) > Sequence > Plain, nothing due: op counts 0 except `RootList` |
| `AiWalk.DormantPreprocessingChildIsProbedOnlyWhenDue` | dormant child not due: no `PreprocessStep`; due: one |
| `AiWalk.RejectedProbeRollsBackFocusAndPending` | the probe returns dormant: reached lengths restored; `PendingTruncate` called with the pre-probe length |
| `AiWalk.SequenceWrapsAndRearmsOnAForeverLoop` | loops −1: at the end the index is 0 and every child's status is `kUsActive` |
| `AiWalk.SequenceHoldsOnADormantChildUnlessSkipDormant` | `skip_dormant = 0`: the index stays; `= 1`: it advances |
| `AiWalk.RandomDrawsOnlyWhenTheChildFinished` | child active: no `RandomDraw`; child done: one |
| `AiWalk.InPlaceAppendInsideALoopIsSeen` | the fake's op appends to `ain_ais` (same list id): the new child is visited |
| `AiWalk.RebindingInsideALoopContinuesOverTheOldList` | the fake changes the list id: the rest of the loop goes through `ChildEntry` with the old id (Review Focus 1) |
| `AiWalk.MemoHitNoCall` | key equals the statuses: no `EvalConditional` |
| `AiWalk.MemoMissCallsEvalConditional` | a different key: one `EvalConditional` |
| `AiWalk.ContainedDoneFoldIsOutsideTheMemo` | memo hit `kUsActive` with the contained node done: status `kUsDone`, memo status still `kUsActive` |

```python
@pytest.mark.parametrize("value", [True, 2.0])
def test_a_non_exact_condition_status_is_read_through_the_bridge(value):   # Review Focus 5
    c = TGCondition(); c._status = value; f = _Counted(); ai = conditional([c], f)
    d0 = _h.aitree_bridge_counts(); ai_driver._refresh_conditional_status(ai)
    assert delta(d0)["condition_status"] == 1 and f.args == [(value,)]
def test_a_rowless_condition_raises_type_error():                          # PF1, replaces gates_gone :123
    ai = ConditionalAI(); ai._conditions = [_Duck()]
    with pytest.raises(TypeError, match="_Duck"): ai_driver._refresh_conditional_status(ai)
```

`_mid_loop_edit_scene` has two ships. On ship M, a due leaf's script calls `root.AddAI(new_leaf, 3)` on its PriorityList at tick 5. On ship R, a due leaf's script calls `root.RemoveAI(other)` at tick 5. The test asserts:
- `run_walk_diff` passes;
- `new_leaf` is walked on tick 5 on both sides (it is reached in the same loop);
- `other` is still visited on tick 5 (the loop goes on over the old list) and not on tick 6.

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. Each container body follows its oracle function statement for statement: `_tick_priority_list`, `_tick_sequence`, `_tick_random`, `_tick_conditional`, `_refresh_conditional_status_python`.
- [ ] **Step 4: Build, run, expect PASS.**
```bash
cmake --build build -j 6
ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure
uv run pytest tests/unit/test_ai_walk_core.py tests/unit/test_conditional_eval_memo.py tests/unit/test_ai_dispatch_cache.py tests/unit/test_ai_activation_lifecycle.py tests/unit/test_ai_reparent_activation.py tests/unit/test_ai_done_event.py -p no:cacheprovider
```
Then run the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): container AI nodes walk natively; the transitional op is gone`.

---

### Task 8: Root lists owned (R10) and the roster by handle (R11, R15)

**Files:**
- Modify: `mirror.h` / `mirror.cc`: AiNodeRow `ain_focused`, `ain_active` (Ids) and their `_set` flags.
- Modify: `native_combat.py`: `RootNodeList(OwnedField)`.
  - A read returns a fresh `list` of the members, through `aitree_object_of`. A read of an unset list raises AttributeError, so the oracle's `getattr(root, name, ())` default holds.
  - A write stores the handles and replaces `__dict__["<name>_keep"]` with a tuple of the members, leaving the root itself out (P20), at the write's own statement.
- Modify: `ai.py`: `_focused_preprocessors` / `_active_nodes` descriptors on `ArtificialIntelligence`.
- Modify: `ai_walk.{h,cc}`:
  - the root end reads and writes the vectors in the rows;
  - it asks `store_root_keep` only when the content or order changed (R10);
  - delete `root_list` and `RootList`'s op (P21).
- Modify: `native_roster.h` (:41-53): declare `bool next_handle(std::int64_t* handle)` beside `next`.
- Modify: `host_bindings.cc` (beside `NonRockShips::next`, :6918): define `next_handle`, which yields the handle with no owned reference. The object is fetched only through the bridge (PF6).
- Modify: `aitree.cc`, the roster:
  - the prologue reads `AI_MAX_SLEEP_TICKS`, `_TICK_SECONDS` and `_AI_BREAKDOWN` once (R15);
  - each ship is a row; `ai_root` −1 is skipped and −2 goes to the `get_ai` op;
  - the observer is called;
  - the stamp is a double;
  - US_DONE goes to the `root_done` op (`_done_event_fired`, the still-installed `GetAI`, `ClearAI` / `fire_ai_done`);
  - the frame's `ship` / `ai` slots are filled only when that ship's walk entered the bridge, and released where the oracle rebinds them (R11).
- Modify: `tests/helpers/ai_walk_spy.py` (P6). The native roster no longer calls `GetAI`. `watch_roster_walks` installs the walk observer for the native side and keeps its `GetAI` wrapper for the oracle roster. Same API, same callers.
- Modify: harness :552: the root lists are read as attributes.
- Modify, PF1 / P20:
  - `tests/unit/test_stage5a_walk_state.py` `_Probe` (:36): delete its `_focused_preprocessors` / `_active_nodes` properties, which would now hide a mirrored field. P20 keeps the root out of its own keep.
  - The differential's `_ProbeRoot.__setattr__` stops dropping `_active_nodes`.
- Modify: `ai_walk_test.cc`, `test_ai_walk_core.py`.

**Interfaces:**
- Bridge methods added:

  ```cpp
  virtual int store_root_keep(int64_t root, RootList which) = 0;   // the keep rewrite (R10, P20)
  virtual int get_ai(int64_t ship, int64_t* root) = 0;             // ai_root == -2
  virtual int root_done(int64_t ship, int64_t root) = 0;           // the oracle's US_DONE tail
  ```
- Produces: `aitree_bridge_counts()` keys `store_root_keep`, `get_ai` and `root_done`. The `root_list` key is gone.

- [ ] **Step 1: Write the failing tests**

| gtest | Asserts |
|---|---|
| `AiWalk.UnchangedRootListsAskForNoKeep` | second walk: no `StoreRootKeep` |
| `AiWalk.AnArrivalRewritesTheKeepOnce` | a new reached member: exactly one `StoreRootKeep(Focused)` |

```python
def test_root_lists_read_back_as_fresh_lists_and_deactivate_resets_them():
    tick_ai(root, 0.0); a = root._active_nodes; b = root._active_nodes
    assert a == b and a is not b and root in a
    ShipClass._deactivate_ai_tree(root)
    assert root._active_nodes == [] and root._focused_preprocessors == []
def test_the_keep_holds_departed_members_until_the_rewrite():
    leaf = make_leaf_under(root); tick_ai(root, 0.0); r = weakref.ref(leaf)
    detach(leaf); del leaf; gc.collect(); assert r() is not None            # held by the keep
    tick_ai(root, 1.0); gc.collect(); assert r() is None                    # rewrite released it
def test_a_root_is_not_in_its_own_keep():                                   # P20
    tick_ai(root, 0.0); assert root not in root.__dict__["_active_nodes_keep"]
def test_the_roster_reads_ai_root_and_never_calls_get_ai(monkeypatch):
    monkeypatch.setattr(ShipClass, "GetAI", _raise); tick_all_ai(0.0)
    assert walks_of(ship) == 1
def test_a_non_node_ai_slot_asks_get_ai_then_raises_on_walk():             # R11 -2, then P7
    ship._ai = _Duck()
    with pytest.raises(TypeError, match="_Duck"): tick_all_ai(0.0)
    assert delta_counts()["get_ai"] == 1
def test_the_spy_still_sees_each_walk_once(monkeypatch):
    seen = []; watch_roster_walks(monkeypatch, [ship], seen.append)
    tick_all_ai(0.0); tick_all_ai(1 / 60); assert seen == [ship, ship]
def test_prologue_globals_are_read_once_per_roster(monkeypatch):
    monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0); tick_all_ai(0.0)
    assert ship._ai_next_walk_due == pytest.approx(0.0)                   # cap 0 honoured on this tick
def test_a_settled_roster_tick_holds_no_ship_reference():
    settle(); n = sys.getrefcount(ship); tick_all_ai(t_nothing_due)
    assert sys.getrefcount(ship) == n and delta_counts()["bridge_free_walks"] == delta_counts()["walks"]
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** as listed. The roster stays in `aitree.cc` as per-tick orchestration. Its path for a ship whose walk made no bridge call makes no CPython call.
- [ ] **Step 4: Build, run, expect PASS.**
```bash
cmake --build build -j 6
ctest --test-dir build -R "combat_AiWalk|combat_Mirror" --output-on-failure
uv run pytest tests/unit/test_ai_walk_core.py tests/unit/test_ai_detach_clears_focus.py tests/unit/test_ai_inspector_model.py tests/unit/test_defensive_cloak_suppression.py tests/unit/test_stage3e_rowless_refusals.py tests/unit/test_ai_done_event.py -p no:cacheprovider
uv run pytest tests/unit/test_stage3e_roster_handles.py -k "not head_on_stock_scenes" -p no:cacheprovider
```
Then run the AI regression set.
- [ ] **Step 5: Commit** `perf(stage5c): root focus lists live in rows; the roster walks by handle`.

---

### Task 9: The exit pin (non-launching)

**Files:**
- Modify: `aitree.cc` (PF10). Add `aitree_bridge_counts()["python_calls"]`, incremented at every call into a Python callable that `aitree.cc` makes while a roster or walk entry runs, inside a bridge op or not: every `PyObject_Call*` / `PyObject_Vectorcall*` site, including `_require_live`, `manager_sync`'s Python fallback and the prologue. A tick that enters no Python therefore reads 0 there AND in every op count.
- Create: `tests/unit/test_ai_walk_nothing_due_no_python.py`.
- Create: `tests/unit/test_ai_walk_core_is_python_free.py` (tree guard).
- Modify: `tests/helpers/sdk_ai_world.py`, only to move `CASES` there if sharing needs it (then `test_ai_sdk_scripts_differential.py` imports it from there).

**Interfaces:**
- Consumes: `aitree_bridge_counts()`, `sdk_ai_world.world(...)`, `retire_previous_side()` and the SDK differential's `CASES`.

- [ ] **Step 1: Write the tests.** They should PASS on Task 8's tip. If one fails, that is a 5c bug to fix in this task, not a test to bend.

The scene, shared by the tests:
- `sdk_ai_world.world(n_ships=n)` with one `CASES` tree per ship, round-robin over every case.
- A tree is dropped, named in `EXCLUDED` with its reason, only if it contains a ConditionalAI whose `_evalfn_memoisable` verdict is False after warm-up, or a NotStock node.
- `monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0)`; 240 warm-up ticks, then 240 measured ticks.

A tick QUALIFIES when both hold:
- **(A)** before it, every node in each root's `_active_nodes` has `_next_update_time > game_time`;
- **(B)** after it, the full-tree row snapshot (every owned and mirrored node field, the memo and arity rows, the root lists) is unchanged.

```python
@pytest.mark.parametrize("n", [8, 16])
def test_a_nothing_due_tick_makes_no_bridge_or_python_call(n):
    qualifying = run_scene(n)
    assert len(qualifying) >= 20 and len({q.script for q in qualifying}) >= 5
    for q in qualifying:
        assert q.delta["walks"] == q.ships_walked == q.delta["bridge_free_walks"]
        assert q.delta["python_calls"] == 0
        assert all(v == 0 for k, v in q.delta.items()
                   if k not in ("walks", "bridge_free_walks"))
@pytest.mark.parametrize("n", [8, 16])
def test_a_nothing_due_tick_enters_no_python_frame(n):
    events = profile_qualifying_ticks(n)     # sys.setprofile across ai_driver.tick_all_ai
    assert [e for e in events if e.kind == "call"] == []   # nothing between aitree_tick_all's c_call and c_return
def test_bridge_free_walks_scale_with_ships():
    assert free_walks_per_qualifying_tick(16) == 2 * free_walks_per_qualifying_tick(8)
```
```python
# test_ai_walk_core_is_python_free.py (tree guard)
def test_ai_walk_is_a_combat_library_source():
    assert "src/ai_walk.cc" in combat_sources(read("native/src/combat/CMakeLists.txt"))
def test_the_core_includes_no_python():
    for f in ("native/src/combat/src/ai_walk.cc", "native/src/combat/include/dauntless/combat/ai_walk.h"):
        text = read(f); assert "Python.h" not in text and "PyObject" not in text
def test_the_combat_library_has_no_python_include_path():
    cm = read("native/src/combat/CMakeLists.txt"); assert "Python" not in cm
```

- [ ] **Step 2: Run, expect PASS.**
```bash
cmake --build build -j 6
uv run pytest tests/unit/test_ai_walk_nothing_due_no_python.py tests/unit/test_ai_walk_core_is_python_free.py tests/unit/test_gate_tiers.py -p no:cacheprovider
```
Then run the AI regression set. Then prove the pin bites:
1. `cp native/src/combat/src/ai_walk.cc /tmp/bak`.
2. Make the not-due Plain arm call `b.unpin({})`.
3. Build; run the test and watch it FAIL on `unpin`.
4. `cp /tmp/bak native/src/combat/src/ai_walk.cc`, then `diff` to prove it byte-identical.
5. Rebuild.
- [ ] **Step 3: Commit** `test(stage5c): a nothing-due AI walk makes no CPython call`.

---

### Task 10: Docs

**Files:**
- `CLAUDE.md`, the "Native AI tree engine" row: the core/bridge split, the rows, the exit pin and the two test hooks.
- `native/src/host/aitree.h` header:
  - the core lives in `ai_walk.cc`, and every Python touch is a bridge op;
  - the pin rule (P3);
  - the divergences from Tasks 1-8: R14, P7, P8, P5's kind at registration, P19, P20, and GetShip / GetAI not called.
- `native/src/combat/include/dauntless/combat/ai_walk.h` header: the same split, from the core's side.
- `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md`:
  - item 5 status: 5c built (merge with 5b's line);
  - item 7's list: the mirrored fields of Task 3 and the views of Task 4.
- The 5c spec's §7 Outcome. `perf-register.md` gets no row (there is no measured run).

- [ ] **Step 1: Edit**, labelling every rule SDK-forced, our design or platform.
- [ ] **Step 2: Run** `uv run pytest tests/docs/test_doc_consistency.py tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -p no:cacheprovider`.
- [ ] **Step 3: Commit** `docs(stage5c): the AI node table and the Python-free walk core`.

---

### Task 11: Mark's launch batch (only with Mark's consent, asked once)

Run each command below. Read every failure and fix it at the cause in a follow-up commit. No expectation may move (R16); a move is BLOCKED.

```bash
uv run pytest tests/integration/test_native_ai_ab.py -p no:cacheprovider
uv run pytest tests/integration/test_golden_fights.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_walk_differential.py -k "k1_gameloop or sdk_dumb_fire" -p no:cacheprovider
uv run pytest tests/unit/test_stage3e_roster_handles.py -k "head_on_stock_scenes" -p no:cacheprovider
uv run pytest tests/host/test_wings_tree.py tests/host/test_qb_km_targeting.py -p no:cacheprovider
uv run pytest tests/integration/test_stage3e_stock_counters.py tests/unit/test_stage4_exit_no_python_ship_pass.py -p no:cacheprovider
uv run pytest tests/unit/test_ai_freed_after_scene.py tests/integration/test_defensive_cloak_cadence.py -p no:cacheprovider
```
Also run every launch test a task report named as edited, and report each result.

- [ ] **Step 1: Ask Mark** for consent, listing these commands.
- [ ] **Step 2: Run** them on his yes. Fix, commit, and re-run only what failed.
