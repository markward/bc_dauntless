# Native App layer Stage 7c — control inputs and the AI tree become C++-owned

**Status:** design, 2026-11-18. Branch `ws/native-app-stage7c-control-ai-fields`
off the Stage 7b tip (order 7a → 7e → 7b → **7c** → 7d). Recon: session
scratchpad `s7/recon-next/r-7bc.md` §1 (7c tables), §2.3, §3, §4 (+
`census_now.tsv`, `xref.txt`, `c605_rates.tsv`). **Rulings 2026-11-18
(binding):** scope = 9 ship control inputs + `ShipClass._ai` + 16 AI node
fields (26); Q1 a field whose value is a Python object keeps the "keep"
pattern; Q2 `_ais` is OWNED, with a row version so mid-walk edits are
detected (5c R7); Q4 a value the row cannot hold is refused at the setter,
counted; oracle policy freeze → record → retire, and
`tests/helpers/ai_walker_oracle.py` and `tests/helpers/ai_walk_diff.py`
retire in 7c. Labels: **SDK-forced**, **our design**, **platform**. "nc" =
`engine/appc/native_combat.py`, "hb" = `native/src/host/host_bindings.cc`.
Line numbers are at the 7e tip `2cf0533de`; 7b moves some, and Task 1's
pre-flight re-reads them.

7c builds on 7b as built and reuses its names: the read path Task 1 of 7b
chose (Option A, `_h.OwnedDescr` with a C `tp_descr_get` and
`OwnedField._get_slow`; or Option B, the `kRef` FieldKind and a row-read
slot-getter kind), `setter_refusals()` / `_cannot_hold`, `OwnedRef` with its
-2 referent in `<name>_keep`, the ledger `tests/unit/test_mirrored_field_ledger.py`,
the in-place guard `tests/unit/test_owned_container_inplace_guard.py`, the
C++ name ratchet `tests/unit/test_owned_field_guard_cxx.py`, and the
invariant **"while a row lives, no owned field's own name is a key of the
object's `__dict__`"**. 7c also relies on 7e: every handle → object read
goes through 7e's one native weak table (`_registry` and aitree's
`RowEntry` table are gone).

## 1. Why

After 7b, 34 fields are still mirrored: 7c's 26, plus 8 that stay (§12).
A mirrored field keeps two copies (the `__dict__` value and the row) and
pushes on every write. 7c moves the 26 that remain on the ship's control
surface and in the AI tree into the row, so that after 7c the only mirrored
fields are `_containing_set` (7d) and the adoption slots.

Two parts of 7c are not field swaps:

1. **The AI walker oracle cannot follow.** It reads `n.__dict__.get(...)`
   for `_contained_ai`, `_ais` and `_preprocessing_instance`
   (`ai_walker_oracle.py:331, :334, :376-379`) and iterates the live `_ais`
   list object. Once those fields are owned, it reads nothing and would
   agree with any native walk. So it is recorded and retired first (§10).
2. **`_ais` list identity (5c R7).** The walk iterates a child list as
   Python's list iterator does: an in-place edit mid-loop is seen, a rebind
   is not. Today that rests on the list object's `id()` and a pin of the
   list object. An owned `_ais` has no list object, so the row carries a
   version instead (§5).

Reads matter as in 7b. Measured (C-605, Release, 64 ships; SIG-237 for the C
getters):

| Reader | Rate | Today |
|---|---|---|
| `GetAI` slot getter | 170/tick | C, generic read of a descriptor with no `__get__` |
| `GetTarget` slot getter | 71/tick | same |
| AI `GetShip` slot getter | 1.83% of main-thread own time at 128 | same |
| `_target` Python reads | 23/tick (`gl.ai` 13.9) | dict |
| `_target_subsystem` | 6.2/tick | dict |
| `_insystem_warp_transit` | 4.1/tick (SDK `IsDoingInSystemWarp`, C `g_transit` kDict) | dict |
| `_turn_goal` | 3.5 reads + 3.5 writes/tick | dict + push |
| `_speed_setpoint` | 3.5 writes/tick | push |

AI node fields are invisible to C-605 (nodes are not TGObjects). The walk
reads them from rows already (5c); their Python readers are bridge ops,
the inspector and `GetAllAIsInTree` (inferred low rate: SelectTarget
changes, FireScript updates; not per node visit).

## 2. Scope: 26 fields

| # | Field (class, file:line) | Today | Becomes |
|---|---|---|---|
| 1 | `_target_subsystem` (ShipClass, `ships.py:89`) | `NativeRefField("Subsystem")` | `OwnedRef("Subsystem")` |
| 2 | `_use_target_offset` (`:90`) | `NativeField(bool)` | `OwnedScalar(bool)` |
| 3 | `_manual_target_offset` (`:91`) | `NativeField(OFFSET)` | `OwnedOffset()` (exists) |
| 4 | `_speed_setpoint` (`:141`) | `SpeedSetpointField` | **`OwnedSpeedSetpoint`** (§4.2) |
| 5 | `_turn_goal` (`:142`) | `TurnGoalField` | **`OwnedTurnGoal`** (§4.3) |
| 6 | `_stationary` (`:143`) | `NativeField(bool)` | `OwnedScalar(int)`: `IsStationary` keeps returning an int; every kernel reader tests truth (`motion_step.cc:496, 752`, `collision_geometry.cc:187`) |
| 7 | `_insystem_warp_transit` (`:163`) | `PresenceField` | **`OwnedKeptPresence`** (§4.4) |
| 8 | `_target` (`:181`) | `TruthField(key="has_target")` | **`OwnedTargetRef`** over a new row field `ship_target` (§6) |
| 9 | `_alert_level` (`:182`) | `NativeField(int, key="alert_level")` | `OwnedScalar(int, key="alert_level")` |
| 10 | `_ai` (ShipClass, `:172`) | `AiRootField` | **`OwnedAiRoot`**: `OwnedRef("AiNode", key="ai_root")` that also writes `has_ai` |
| 11 | `_status` (TGCondition, `ai.py:116`) | `ConditionStatusField` | `OwnedScalar(int, key="cond_status")` |
| 12 | `_ship` (ArtificialIntelligence, `:512`) | `NativeRefField("Object", key="ain_ship")` | `OwnedRef("Object", key="ain_ship")` |
| 13 | `_interruptable` (`:513`) | `TruthField` | `OwnedScalar(bool, key="ain_interruptable")` |
| 14-16 | `_ais` (PriorityListAI `:890`, SequenceAI `:930`, RandomAI `:1009`) | `AiChildList` | **`OwnedChildList(priority=…)`** (§5) |
| 17 | `_skip_dormant` (SequenceAI `:931`) | `NativeField(int)` | `OwnedScalar(bool, key="ain_skip_dormant")` (the writer stores `bool(v)`; the core tests `!= 0`, `ai_walk.cc:1343`) |
| 18 | `_current_child` (RandomAI `:1010`) | `NativeRefField("AiNode")` | `OwnedRef("AiNode", key="ain_current_child")` |
| 19, 22 | `_contained_ai` (PreprocessingAI `:1062`, ConditionalAI `:1210`) | `NativeRefField("AiNode")` | `OwnedRef("AiNode", key="ain_contained")` |
| 20 | `_preprocessing_instance` (`:1063`) | `ScriptInstanceField` | **`OwnedKeptInstance`** (§4.4) |
| 21 | `_preprocessing_method` (`:1064`) | `MethodNameField` | **`OwnedKeptMethod`** (§4.4) |
| 23 | `_evaluation_function` (`:1211`) | `CallableAddressField` | **`OwnedKeptCallable`** (§4.4) |
| 24 | `_conditions` (`:1212`) | `NativeRefList("Condition")` | `OwnedRefList("Condition", key="ain_conditions")` |
| 25-26 | `_activated`, `_activation_failed` (BuilderAI `:1387-1388`) | `TruthField` | `OwnedScalar(bool, key=…)` |

Total 9 + 1 + 16 = 26.

## 3. Read paths

7c adds no read-path mechanism of its own. It uses 7b's:
- under **A**, every generic `PyObject_GetAttr` of an owned field from C
  is a C get. That covers the slot getters `GetAI`, `GetTarget` and AI
  `GetShip`, startfire's `attr(ship, "_target")`,
  `attr(ship, "_target_subsystem")` and `attr(code_ai, "_ship")`, and
  `hb` ~13167 / ~15418;
- under **B**, those slot getters take the `kRef` slot kind, and the host
  reads above read the row.

Readers rewritten whatever the choice:

| Reader | Today | After |
|---|---|---|
| `getters_rows.cc` `g_transit` (`IsDoingInSystemWarp`, kDict, `:28, :222`) | dict value `is not None` | the row's presence int (Task 2 as built: a new FieldKind `kPresence` and `owned_presence`, the `g_has_focus` pattern but `is not None`, not the flight's truth; the keep is checked to match) |
| `getters_rows.cc` `ai_is_interruptable` (`truth_of_attr`, `:446`) | generic read | `owned_truth` on `ain_interruptable` (as `ai_has_focus`) |
| aitree `capture_visits` (`own_dict_value` of `_preprocessing_instance` / `_preprocessing_method`, ~1694-1696) | dict | the `_keep` slot, gated by the row's presence (§4.4) |
| aitree `method_is_current` (~853) | dict identity | the `_preprocessing_method_keep` identity |
| aitree `focus_instance_of_impl` (~2072-2096) | `d.get("_preprocessing_instance")` | the keep, gated by `ain_pre_inst_set` |
| aitree `retain_subtree_focus_impl` (~2221, ~2233) | `n.__dict__.get("_contained_ai" / "_ais")` | `getattr(n, name, None)`: only container classes declare the descriptors, so a PlainAI still reads None |
| aitree `pin_object` for a list pin (~1500-1515), `child_entry` (~3899-3960) | the dict's list object | §5.4 |
| `ai.py:641` `Reset` | `d.get("_preprocessing_instance")` | `getattr(self, "_preprocessing_instance", None)` (never `GetPreprocessingInstance`, which creates one) |
| `ai_driver.py:94` (`_timed_dispatch`), `ai_inspector_model.py:181` | dict | `getattr(ai, "_preprocessing_instance", None)` |
| `ai_inspector_model.py:492` | `ship.__dict__.get("_speed_setpoint")` | `getattr(ship, "_speed_setpoint", None)` |
| `ai_inspector_model.py:171, :201` | `isinstance(conditions / children, list)` | `(list, tuple)`: `_conditions` and `_ais` read tuples (§4.5) |
| `ai.py:597` `GetAllAIsInTree` | `isinstance(children, list)` | `(list, tuple)` |
| `ship_death.py:223, :241`, `ai_teardown.py:28` | `ship.__dict__.get(...)` | `getattr(ship, "_ai" / "_insystem_warp_transit", None)`. Since Stage 4d no class answers these through a catch-all `__getattr__`, so this is the same "the ship's own slot" read |
| `ShipClass.GetTargetOffsetTG` | `_manual_target_offset` read twice | read once |

Not rewritten: `GetAllAIsInTree` stays Python. It reads `_ais` and
`_contained_ai` once per node. Its rate is measured in the stage-7 census,
and a C getter is added only if that census shows a cost (not speculative).

## 4. The kinds

### 4.1 Reused, unchanged

These kinds are reused as they are (7b final forms): `OwnedScalar`,
`OwnedOffset`, `OwnedRef` (its -2 referent goes in `<name>_keep`) and
`OwnedRefList` (reads a tuple; -2 members go in `<name>_unnamed`;
`_row_state` drops `*_unnamed`).

### 4.2 `OwnedSpeedSetpoint` (our design)

- **Row.** The existing FloatList `_speed_setpoint`: `[]` for None, or
  `[speed, dx, dy, dz, frame]`.
- **Accepts:** None, or a 3-item sequence `(speed, direction, frame)` in
  which:
  - `type(speed) is float`;
  - `direction` has `.x/.y/.z` that `float()` takes;
  - `frame` is an int, a bool or an integral float.
- **Refused (counted):** anything else. That includes an int or bool
  speed, a str speed and a non-integral or str frame. Today each of these is
  `[0]*6` and kernel M refuses the row.
- **Reads:** a fresh `(float, TGPoint3, int)`, or None.
- **Engine writers already produce exactly this:** `SetSpeed` (`ships.py:460`:
  `float()`, `TGPoint3(...)`, `int()`), `:635`, `dash.py:287, :338` and
  `host_loop.py:2872` (None).

### 4.3 `OwnedTurnGoal` (our design)

- **Row.** The existing FloatList `_turn_goal`, in `TurnGoalField`'s
  encoding minus `[0]`.
- **Accepts:** None, or `[spec, None]` in exactly the shape
  `TurnGoalField._encode` maps to a non-`[0]` list (every point an exact
  `TGPoint3`).
- **Refused (counted):** anything else.
- **Reads:** a fresh `[spec, None]`. The spec is `("loc", TGPoint3)` or
  `("dirs", pf, pt, sf | None, st | None)`, with fresh points.
- **Side effect.** Every write still clears `_turn_goal_owns_setpoint`.
- **Writers.** `_begin_turn_goal` (`:685`) builds every point with
  `TGPoint3(...)`, which `float()`s each component (`math.py:24-27`), so
  engine writes never refuse.

### 4.4 The keep-backed kinds (Q1; our design)

A **kept** field holds a Python object that the row cannot hold. The row
holds what C++ reads:

| Field | Row fields |
|---|---|
| `_insystem_warp_transit` | its presence |
| `_preprocessing_instance` | `ain_pre_inst_set`, `ain_pre_inst_addr`, `ain_pre_inst_damage_event` |
| `_preprocessing_method` | a **new** `ain_pre_method_set`, plus `ain_pre_method_truth` and `ain_pre_method_id` |
| `_evaluation_function` | `ain_eval_fn_set`, `ain_eval_fn_addr` |

The object sits in `<name>_keep`.

**Read:** the row's presence is 0 → None; 1 → the keep. A presence of 0
beside a keep cannot happen, because only Python writes these fields; if
it did, the read would return None and drop the keep.

**Write:**
1. Compute the row values. A raising truth test raises here, and nothing
   is written.
2. Write the row.
3. Store the keep, or pop it for None.

Every write is accepted, because a keep can hold any object. Off the main
thread the write is queued with its value, as for `OwnedField`.

Kind-specific behaviour:
- `OwnedKeptInstance` keeps `ScriptInstanceField`'s write-time
  `_damage_event_flag` and its clear of `ain_select_latched`
  (nc ~2850-2857).
- `OwnedKeptMethod` keeps every value, including an exact str. It does
  **not** read the str back from `_method_names[id]`, as the recon
  proposed: that would change the object's identity, and
  `method_is_current` and the visit locals compare identity. The id
  table stays the walk's key.

Why `ain_pre_method_set` is new: today `-1` means both None and "not an
exact str", so the row alone cannot answer "present".

Kind names: `OwnedKept` (base), `OwnedKeptPresence`, `OwnedKeptInstance`,
`OwnedKeptMethod`, `OwnedKeptCallable`. Each is an `OwnedField` subclass,
so `_owned_fields_of`, `hand_back_owned`, `_row_state` and the ledger see
it.
- `_hand_back` puts the keep back as `__dict__[name]`.
- `_release` moves a dict value into the row and the keep.

Identity is preserved, which `dash.py:450, :493, :568`
(`player._insystem_warp_transit is st.flight`) needs. The keep also holds
the object strongly, so `ain_*_addr` cannot be reused while the row names
it.

### 4.5 Read shapes

| Field | Reads |
|---|---|
| `_ais` | a **tuple** (§5.1) |
| `_conditions` | a **tuple** (OwnedRefList) |
| truth fields | `bool` |
| `_stationary`, `_alert_level`, `_status` | `int` |

Why a tuple, not a list: an in-place edit then raises `AttributeError`
instead of silently editing a copy. The `isinstance(..., list)` readers are
ours (§3 table), and the SDK never reads underscore fields (programme
§3.2).

## 5. `_ais`: owned, with a row version (Q2, 5c R7)

### 5.1 Storage

`OwnedChildList(priority)` is an `OwnedRefList` relative. It owns these row
fields:
- `ain_ais`: handles, in list order;
- `ain_ais_priority`: one per entry, for a PriorityList;
- **`ain_ais_version`** (new): it replaces `ain_ais_list_id`.

`ain_ais_shape_ok` is deleted. Every value the row holds is well formed,
and anything else is refused at the setter.

Members:
- A member with an AiNode row is its handle.
- Any other member (None, a row-less object) is `-2` and is kept, in order,
  in `_ais_unnamed`, as `OwnedRefList` does.
- The members are kept alive by `_ais_keep` (a tuple).

The value must be iterable:
- A PriorityList entry must be an exact `tuple` of two, the first an exact
  `int` within int64. That is the 5c `shape_ok` rule, which `AddAI`'s
  `int(priority)` always meets.
- A Sequence or Random entry may be any object.

Anything else raises `TypeError` and is counted.

**Read:** a fresh tuple. A PriorityList read is `((prio, node), ...)`; any
other is `(node, ...)`. The -2 entries are drawn from the side list.

### 5.2 Two kinds of write: rebind and edit

Python's semantics are two operations, so the row has two writes:

- **Rebind.** This is assignment through the descriptor: `self._ais = ...`
  in `__init__`, `PriorityListAI.RemoveAI` and `RemoveAIByPriority`, plus
  unpickling and `_release`. It writes the new content and gives the row a
  **fresh version**. That is Python's "a new list object".
- **Edit.** This is `OwnedChildList.edit(obj, entries)`, called as
  `type(self)._ais.edit(self, entries)`. It writes the new content and
  **keeps the version**. That is Python's in-place `append` / `sort` /
  `remove` / `pop`. The `ai.py` call sites:
  - `PriorityListAI.AddAI`: the current entries plus `(int(priority), ai)`,
    then a stable sort by priority. That equals the in-place append then
    sort.
  - `SequenceAI.AddAI`, `RandomAI.AddAI`: append.
  - `SequenceAI.RemoveAI`: `list.remove(ai)` on a list copy, which keeps
    equality semantics.
  - `SequenceAI.RemoveAIByIndex`: `pop(int(index))` on a copy.

  The four `native_combat.push_field(self, "_ais")` calls go.

**The version** is a process-global counter in the C++ mirror. It is never
0 and never reused, so two nodes or two generations can never collide (no
ABA). One host binding performs both writes and the stash below:
`_h.aitree_set_children(h, ids, prios, rebind, old_keep, old_unnamed)`.

### 5.3 Who checks the version

| Who | When | What |
|---|---|---|
| the core's `loop_next` (`ai_walk.cc` ~1024) | each loop step | row version == the loop's: read item `i` from the row by index, ending at the row's current length. So an edit is seen exactly as a Python list iterator sees it. Different: the loop has **diverged** (a rebind happened inside a bridge call); read item `i` through the bridge `child_entry`, from the stash (§5.4) |
| the core's `subscript` (Sequence's fresh `ai._ais[idx]`, ~1038) | each read | the row; an out-of-range index or a -2 entry goes to the bridge, which reads the attribute (the tuple's IndexError, or R3's TypeError naming the type) |
| `retain_subtree_focus`'s `rows_follow` (~575) | each node | a -2 entry → the bridge op (today's `shape_ok == 0` arm) |
| host `pin_object` for a list pin | first bridge op of a loop's frame | the row version still equals the pin's version, else SystemError (today's `id()` check) |
| host `aitree_set_children` | a rebind | a list pin on the row's **current** version → stash (§5.4) |

Every walk loop that today records `ain_ais_list_id` records
`ain_ais_version` instead: `all_done`, `priority_list_body` and Sequence's
re-arm loop. `Loop.list_id`, `hold_list` and `PinRef.list` carry the
version; the rename is mechanical. Deleted with `shape_ok`:
- `exact_list`;
- `bad_ref`'s "not a list" arm (aitree ~3693-3703);
- `child_entry`'s `PyList_Check`.

### 5.4 The rebind stash: how the walk reacts to a rebind mid-loop

**Today.** A diverged loop goes on over the old list object, which its pin
holds. That is Python's iterator going on over the list it was created
from.

**Owned.** There is no list object, so the old content is saved at the
moment it stops being the row's:

1. A loop pins its node's list at its frame's first bridge op. In the host
   that pin is `g_list_pins[version]`, which holds no object yet.
2. A rebind can only happen while Python runs, and every bridge op pins
   first, so any loop open across a rebind is already pinned.
   `aitree_set_children(..., rebind=1, old_keep, old_unnamed)` then finds
   the pin for the row's current version and moves into it:
   - the row's old handles and priorities;
   - a new reference to `old_keep` and `old_unnamed`, the members the old
     list held.

   After that it writes the new content and the new version.
3. The diverged loop's `child_entry(node, version, i)` reads item `i` from
   the stash. A -2 entry resolves from the stashed side list, then R3's
   TypeError, as today. A diverged loop with no stash raises SystemError:
   that is the invariant, not a fallback.
4. `release_pin` at count 0 releases the stash. So the members of the old
   list are released where Python's iterator releases the old list (R6).

**Why this is exact:**
- After a rebind, nothing can reach or edit the old list. Reads return
  fresh tuples, and `_ais` is only written through the descriptor. So the
  stash is exactly what the old list object would hold.
- Nested walks share the pin key and its count.
- A second rebind gives a new version. Only a loop that started on that
  version pins it.

**Cost.** A rebind with no open loop pays one hash lookup. A diverged
loop pays one bridge op per remaining step, as today. Counted:
`aitree_list_counts()` → `{"stashed": n}` (test-only reads).

**Ordering note** (accepted, our design). `Sequence.RemoveAI` today
releases the removed member inside `list.remove`, before `push_field`. With
an edit, the member is released when the new keep tuple replaces the old,
after the row write. Both happen inside `RemoveAI`. Only a finaliser that
reads that node's row could tell the difference, and none does (5c R6's
finaliser cases cover the walk).

### 5.5 Coverage that decides Q2 (recorded in Task 1, before conversion)

The recon recommended Q2-A only if the vectors cover mid-walk AddAI and
RemoveAI. The existing differential covers:
- PriorityList AddAI in place and RemoveAI rebind mid-loop
  (`test_a_script_editing_the_list_mid_loop_is_seen_as_python_sees_it`);
- AddAI during a scan (`test_add_ai_on_a_priority_list_being_scanned`);
- Sequence live reads (`test_sequence_takes_n_once_and_reads_its_list_live`).

Task 1 adds these scenes, under the **live** oracle, before recording:
- Sequence `RemoveAI` mid-loop;
- `RemoveAIByIndex` mid-loop;
- `RemoveAIByPriority` mid-loop;
- two rebinds in one loop;
- a rebind that drops the last reference to a member that has a
  finaliser probe;
- RandomAI `AddAI` mid-draw;
- `AddAI` inside `all_done`'s generator;
- a nested root walk over the same list while the outer loop has
  diverged.

If the oracle and native disagree on any of them, it is **BLOCKED**: a 5c
bug, reported, not recorded.

## 6. `_target`: a new row field

`ShipClass._target` gets a new Object-row Ref field, `ship_target`
(`mirror.h` ObjectRow, `mirror.cc` `kInfo` `{"ship_target", Kind::Object,
FieldType::Ref}`). `OwnedTargetRef(OwnedRef("Object", key="ship_target"))`
writes, in one main-thread block:
- the referent's handle (-1 for None; -2 for an unnameable referent, kept);
- `has_target`, which is `1 if value else 0`.

`has_target` stays a row field that this setter writes, rather than one C++
derives from the handle. A -2 referent's truth is Python's: `bridge_set.py:47`,
`characters.py:1784` and others define `__bool__`. So the truth is computed
where the value is.

**Readers:**
- `articulation_step.cc:118` and `defensive_cloak.cc:180` keep reading
  `has_target`;
- `GetTarget` and startfire read the ref (§3).

`TruthField`'s "push only on a truth change" goes. Every write now pushes
two row fields. C-605 shows ShipClass `_target` writes at 0.02/tick, so the
cost is nil. **SDK-forced:** `GetTarget` returns what `SetTarget` resolved,
which is the keep for -2. `SetTarget`'s `self._target is not old_target`
compare still works: a registered referent comes back from the weak table
as the same object, and a -2 one from the keep.

## 7. C stores that replicate a descriptor (type-checked): rewritten

There are two of them. Each is today a copy of `NativeRefField.__set__`'s
main-thread store, guarded by an exact-type check of the descriptor:

- **Startfire, `hb` namespace `firesync`:**
  - `Host::NativeRefField` (~15323);
  - `stock_descr` (~15508), which requires `type(d) is NativeRefField`
    with `_name == _key == "_target_subsystem"`, `_target == "Subsystem"`
    and `_lazy is False`;
  - `set_target_subsystem` (~15538), which does `__dict__[name] = value`,
    then `set_ref`.
- **aitree `current_child_set`** (~686-779, the RandomAI draw's
  `ai._current_child = child`, 5c final review M1). It has the same shape,
  through `owned_fast(g_current_child_slot, ...)`. The recon did not list
  this one.

Both become one shared helper, `owned::ref_store(obj, descr, field, kind,
value)` (declared in `host_bindings.h`), which replicates `OwnedRef._write`'s
main-thread store, in its order:
1. `set_ref(row, field, handle)`;
2. pop `__dict__[name]` (absent by the invariant, kept for exactness);
3. `__dict__[<name>_keep] = value`, or pop the keep for None. The old
   keep's release happens here, where the descriptor releases it.

The C arm runs only when all of these hold; otherwise it calls `setattr`,
so the descriptor runs:
- the stock-descriptor check passes: `type(d) is OwnedRef` (exactly, so
  under 7b's Option A that is the subclass, not `OwnedDescr`), with
  `_name`, `_key`, `_target`, `_keep`, `_lazy is False` and `_part_key is
  False` (7b added both) matching, cached per class version tag as today
  (Task 2 as built: the check is the caller's, `ref_store` is declared in
  `namespace dauntless::host::owned`, since host_bindings.cc's own `owned`
  namespace is anonymous);
- the holder has a built str-keyed dict and an exact-int `_nslot`;
- the code is on the main thread;
- the value is None or a handle of the right kind. Anything else is a -2,
  and -2 goes through `setattr`.

That `setattr` path covers a -2 value, a stale handle (the descriptor
raises), off-main writes and a row-less holder.

**Pins:**
- `test_fire_sync_native.py::test_sync_enters_no_python_frame_on_a_stock_ship`
  stays green (no Python frame for a stock ship).
- `test_start_firing_kinds_native.py::test_the_stock_descriptor_check_follows_the_class`
  checks the new type.
- `test_ai_walk_core.py`'s `current_child` store test (~939) checks that the
  C arm equals the descriptor, -2 included.

**Must not regress:** 7b §6.8 forbade touching `NativeRefField`. After 7c,
`NativeRefField` is still `_containing_set`'s kind (7d), so it is **not**
deleted in 7c (§12). The recon's 7c T4 deleted it.

## 8. Rules

**8.1 Q1 keep.** As defined in §4.4. Tested invariant: no owned name in
`__dict__` while the row lives. This includes the kept kinds, OwnedRef -2,
and `_ais`.

**8.2 Q4 refuse at the setter, counted.** Through 7b's `_cannot_hold` →
`setter_refusals()[name]`. 7c's refusals are:
- an exotic `_speed_setpoint` or `_turn_goal` (§4.2-4.3);
- a malformed `_ais` (non-iterable, or a bad PriorityList entry);
- a non-iterable `_conditions`;
- a `TGCondition._status`, or an int field, that `OwnedScalar(int)`
  refuses (a non-integral float, a str, or out of int64);
- an `OFFSET` TGPoint3 whose components `float()` refuses.

Stock reads 0 (pinned by the stage-end stock counters).

**8.3 Writers stay total.** Checked engine writers:
- `SetSpeed`, `SetImpulse` → `SetSpeed`, `:635`, `dash.py`, `host_loop.py:2872`;
- `_begin_turn_goal`;
- `SetStationary` (`int(v)`);
- `SetAlertLevel` (`int(v)`);
- `TGCondition.SetStatus` (`int(status)`);
- `SetInterruptable` / `SetSkipDormant` (`bool(v)`);
- `_activate_builder` (True);
- `AddAI` (`int(priority)`);
- `set_manual_target_offset` (a TGPoint3).

`SetSpeed` with a str speed raises today in `float()`, and still does.
Task 2 and Task 3 each list the writers they checked.

**8.4 In-place → whole write.** These are the sites:
- `_ais`: §5.2's edits;
- `ConditionalAI.AddCondition` (`ai.py:1239-1240`): a whole write of
  `self._conditions + (cond,)`, and its `push_field` goes.

7b's in-place guard gains `_ais` and `_conditions`. Its scope is
`engine/appc/ai.py`, `engine/appc/ai_driver.py`,
`engine/ui/ai_inspector_model.py` and `tests/helpers/`. Its blind spot:
`actions.py:1252` and `ConditionEventCreator` (`ai.py:1303`) have plain
`_conditions` lists, which are unrelated, so the guard does not scan those
classes.

## 9. Traps

1. **Silent dict reads.** A missed `__dict__` read of a kept or owned name
   reads None. Two such reads are not in the recon:
   - `ai.py:641` `Reset`: preprocessors' `Reset` would stop being called.
     That is SDK-visible: `AI/Compound/TractorDockTargets.py:20`.
   - aitree `focus_instance_of_impl`: preprocessors' GotFocus and
     LostFocus would stop.

   7b's guard (Python) and its C++ ratchet (string literals of owned names
   in `native/src/host/`) catch new ones. The C++ ratchet's allowlist
   loses `_ais`, `_contained_ai`, `_preprocessing_instance`,
   `_preprocessing_method`, `_current_child` and `_target_subsystem` as
   dict keys, and gains the `_keep` names with a reason.
2. **Name collisions in `test_owned_field_guard.py` `OWNED_NAMES`:**
   - `_ship`: WarpSequence `host_loop.py:4684`, `warp.py:1232`;
     STSubsystemMenu, 26 reads/tick in C-605.
   - `_status`, `_conditions`: `actions.py:1252`, ConditionEventCreator.
   - `_target` is already listed (weapons).

   These take per-line `# owned-guard: <reason>` escapes, as in 7b (no
   receiver heuristic). 5c's owned AI scalars (`_status`, `_has_focus`, …)
   were never added to the list; 7c adds them with its own.
3. **Snapshot blindness** (5c risk 1). The harness reads mirrored node
   fields from `__dict__` (`ai_walk_diff.py:588`). Once they are owned, it
   reads `_ABSENT` on both sides. Task 1 switches the snapshot to attribute
   reads **before** recording (identical today), and the vector checker
   asserts each class's fields read non-absent (§10.3).
4. **`TGCondition._status` exactness.** `OwnedScalar(int)` stores
   `int(value)`, so a bool reads 1. Deleted with `ConditionStatusField`:
   - the `cond_status_exact` row field;
   - the core's P14 arms (`ai_walk.cc` ~854, ~882);
   - the bridge op `condition_status` (`ai_walk.cc` ~1470) and its host
     body.

   Not in the recon.
5. **Kernel M's dead refusals.** These become unreachable:
   - the speed-setpoint size arm (`motion_step.cc:513-515`);
   - `MotionReason::TurnGoal` with `goal_representable` (~685).

   Both are deleted, and the setter tests pin the invariant. The
   `Unrepresentable` reason itself stays: other arms use it (`:399, :427,
   :435, :528, :558, :625, :698, :838`). Tests that read the
   `motion_refusals["turn_goal"]` key change (§10.5).
6. **Pickling** (nodes and conditions only, R13). `_row_state` reads every
   owned field through its descriptor and drops `*_keep`, `*_unnamed` and
   7e's token. `_set_row_state` writes back through `setattr`, so `_ais`
   rebinds (a fresh version), and kept values come back as themselves. A
   round-trip test covers each kept kind and `_ais` with a -2 member.
7. **AI mutation is main-thread** (5c §7.6). Owned writes still queue off
   the main thread, with the value. A queued `_ais` rebind is applied at
   the drain, where no walk loop is open, so it needs no stash.
8. **The roster's -2 root.** `ai_root == -2` still asks `GetAI` through
   the bridge (R11). `GetAI` now resolves the keep.
9. **Deep test tier.** `tests/gate_tiers/deep_pytest.txt` lists 66 entries
   in the retiring files. A deleted or renamed test leaves a stale entry,
   which `test_gate_tiers.py` fails on. Entries are renamed or removed **in
   place** in the same commit, per the precedent `82f208580` (a rename kept
   its sorted position). New vector tests that replace a deep entry take
   its slot. Nothing else is hand-edited; the next full gate regenerates.

## 10. Oracle retirement (freeze → record → retire)

### 10.1 What retires

- `tests/helpers/ai_walker_oracle.py` (1,343 lines) is deleted.
- `tests/helpers/ai_walk_diff.py` (1,068 lines) is deleted **as a
  differential**:
  - its Python side, `run_walk_diff`, `first_difference` and the
    oracle-entry counters go;
  - its native-side recorder moves, stripped of every oracle reference,
    to **`tests/helpers/ai_walk_vectors.py`**. That covers `_Recorder`,
    `_norm`, `Scene`, `synthetic_scene`, `recorder_for`, `glue_gate`,
    `current`, `release_walk_state` and `walked_ticks`.
  - Our reading of "retire": the recorder is needed to check vectors and
    is not an oracle.
- CLAUDE.md's "a change to the native walk changes the oracle in the same
  commit" rule ends. The new rule: **a change that moves a recorded vector
  is BLOCKED unless Mark rules it a behaviour change**, as with goldens.

### 10.2 The vectors

- **Location.** One file per case:
  `tests/fixtures/ai_walk_vectors/<module>/<case>.json.gz`.
- **Content.** Per tick:
  - the normalised call log;
  - the snapshot;
  - the native-entry invariants that `run_walk_diff` asserted on the
    native side: the roster ran on every entry, the native walk ran
    whenever the recorded side walked, and the conditional count. Op
    counts are **not** compared, because 7c legitimately removes bridge
    ops (the P14 op).
- **Canonical form, so a vector does not depend on the order tests run
  in:**
  - AI ids and object ids are stored as offsets from the side's bases
    (`_bases()`), because both counters are process-global;
  - list and tuple tags are unified;
  - the five truth fields are stored as `bool`;
  - `TGCondition._status` is stored as an int;
  - floats are stored by hex, as today.
- **What normalising gives up.** The oracle could see "stored as given"
  differences in these fields, and the vectors cannot. 7c removes that
  distinction on purpose.
- **Size and commit gate (Mark 2026-11-18).** Task 1 records the vectors
  into a gitignored scratch location first and reports the exact size (plain
  and compressed) and whether per-tick digests would suffice. **Nothing is
  committed until Mark has seen the size and approved committing
  SDK-derived recorded values.** Over 8 MB compressed: per-tick digests plus
  full records only for named cases.

The checker, `ai_walk_vectors.check(case, scene, ticks)`:
- runs the native side;
- compares each tick against the vector;
- raises AssertionError naming the tick and the first difference;
- returns the record, so each test's own scene assertions (e.g.
  `updated(5)`) still run.

`tools/record_ai_walk_vectors.py --write [--case …]` re-records. It is used
only in Task 1, or after a ruling that names the case. A completeness test,
`tests/tools/test_ai_walk_vectors_complete.py`, fails on a vector without a
case, or a case without a vector.

### 10.3 Record, then prove, then delete (Task 1, all before any 7c field moves)

1. **Harness, no behaviour change.**
   - The snapshot reads every 7c name by attribute.
   - `run_walk_diff` returns both records.
   - The canonical normaliser goes in.
   - The non-launch differential is still green.
2. **R7 scenes** (§5.5) are added to the live differential, and must
   agree.
3. **Record** every case of these files:
   - `test_ai_walk_differential.py`: its 59 non-launch tests, minus the 7
     `test_harness_catches_*` tests, which become the perturbation tests
     of step 4;
   - `test_ai_sdk_scripts_differential.py` (33 SDK trees + the awake
     scenes);
   - `test_stage5a_preprocessor_kinds.py`'s `run_walk_diff`;
   - the walker-vs-walker comparisons that assert no concrete value:
     `test_ai_node_memos.py::test_both_walkers_keep_the_same_entries`
     (~188) and its second comparison (~643).

   A case is recorded only when its `run_walk_diff` agrees, so every vector
   equals the oracle's verdict. The two launch cases (`k1_gameloop`,
   `sdk_dumb_fire`) are recorded **only with Mark's consent** for that
   run. This is outside the standing end-of-sub-stage consent. Without it,
   they are dropped, and the reason is stated in the commit:
   `test_golden_fights.py` and `test_native_ai_ab.py` run real k1 trees at
   stage end.
4. **Prove the vectors catch what the oracle caught.**
   - **(a) Perturbations, kept as tests.** For each recorded case, a test
     perturbs the vector in memory and checks that `check` fails on it:
     - drop a call;
     - swap two calls;
     - change one node status;
     - move one float by 1 ulp;
     - drop a tick;
     - change the walk-due stamp.

     This includes the 7 `test_harness_catches_*` intents: a node status
     mutated, an extra call, a wrong sleep stamp, a native side that never
     entered the native walker or the native roster (via the entry
     invariants), and Python bodies run natively. The last one is gone with
     the bodies; `test_ai_no_python_walker.py` pins their absence.
   - **(b) Native mutations, one-off, recorded in the Outcome.** Each
     mutation below is a temporary C++ or Python edit. Back the file up
     with `cp`, rebuild with `cmake --build build -j 6 --target dauntless
     _dauntless_host`, run the live differential (non-launch files) and the
     vector checks, then restore by `cp` and `diff` to prove it is
     byte-identical. Record the set of failing cases for each side; for
     every mutation, the vectors' set must be **⊇** the oracle's.

     | # | Mutation |
     |---|---|
     | M1 | `loop_next` never diverges: a rebind is read from the row |
     | M2 | `loop_next` snapshots at loop start: an edit is unseen |
     | M3 | `dispatch_priority_child` skips the rollback |
     | M4 | the not-due test uses `<` for `<=` |
     | M5 | a memo hit ignores the key |
     | M6 | Sequence wrap does not decrement `_loops_remaining` |
     | M7 | Python: `random.choice` draws from a second stream |
     | M8 | Python: `_report_script_error` swallows |

     A mutation that **neither** side catches is reported, as a coverage
     gap. It is not a blocker.
5. **Delete, and convert the users.**
   - Delete the two helpers.
   - Rename `test_ai_walk_differential.py` → `test_ai_walk_vectors.py` and
     `test_ai_sdk_scripts_differential.py` → `test_ai_sdk_scripts_vectors.py`.
   - Move the two launch cases to `tests/unit/test_ai_walk_vectors_launch.py`
     (the controller adds it to the launch list, so the `-k` exception
     ends).
   - The python/native walker fixtures lose their python arm, and their
     concrete assertions stay: `test_ai_due_time_walking`,
     `test_ai_node_memos`, `test_ai_scheduler_invariants`,
     `test_conditional_eval_memo`, `test_priority_list_refreshes_conditional`,
     `test_stage5a_walk_seams` (`params=["native", "oracle"]`), and
     `test_ai_walk_core` ~719-735.
   - `ai_walk_spy.py` loses its oracle-roster signal.
   - Docstrings: `ai_rows.py`, `ai_driver.py:23, 150, 344, 649, 720`,
     `event_bus_oracle.py:24` (it stays; only its "as the walker oracle"
     note changes), and `test_presentation_rng_falsifier.py:154` (comment).
   - `test_ai_node_owned_fields.py` and `test_stage5a_glue_gates.py` import
     `ai_walk_vectors`.

### 10.4 The `oracle_motion` cases: dropped (ruling: record or drop)

`oracle_motion.py` itself stays. It reads `_speed_setpoint`, `_turn_goal`
and `_insystem_warp_transit` by attribute, and the views rebuild the shapes
it reads (`(float, TGPoint3, int)`; `[spec, None]`).

Its **exotic-value cases** become unreachable, and they are **dropped**,
not recorded:
- `test_native_motion_driver.py` `_ODD`:
  - `frame_string_0`;
  - `speed_int`;
  - `speed_int_on_a_bare_ship`;
  - `speed_bool`.
- From the same file:
  - the speed half of `test_odd_value_encodings`;
  - `test_a_string_speed_is_refused`.
- From `test_native_motion_kernel.py`: `test_unrepresentable_goal_is_refused`.

Why drop:
- Each compared kernel M's refusal of a row against Python flying that
  row. The setter now refuses the input, so no row can hold it.
- A recorded vector of an unreachable state tests nothing.
- The same inputs move to setter-refusal tests in the non-launch
  `tests/unit/test_stage7c_control_fields.py`: each one raises, counts,
  and writes nothing.

Two tests keep their intent through reasons that are still reachable:
- `test_a_refusal_says_so_once` switches from `frame_string_0` to a reason
  that can still happen (DroppedRef, a dropped impulse ref).
- `test_native_motion_differential.py:321` loses the `turn_goal` key.

Both files are launch-tier: they are edited, not run (Final).

## 11. Behaviour changes (none changes a stock fight; golden A/B and AI A/B must stay identical)

1. **Reads are normalised.**
   - Truth fields read as `bool`.
   - `_ais` and `_conditions` read tuples, and `_speed_setpoint` and
     `_turn_goal` fresh views.
   - A non-TGPoint3 `_manual_target_offset` reads None.
   - A bool written to `TGCondition._status` reads 1.

   The SDK sees none of these (it reads no underscore field). Our readers
   are fixed in §3.
2. **A malformed direct write raises and is counted** (§8.2). Engine
   writers never reach this (§8.3).
3. **An in-place edit of a read container raises `AttributeError`** (it was
   a mutation). The 7b guard keeps such edits out of `engine/`.
4. **`aitree.h`'s "KNOWN, ACCEPTED DIVERGENCES" shrinks.**
   - These go: "Mirrored fields: a `__dict__` write never reaches the row,
     `del` is refused…"; the P14 bridge path; and the "not an exact list"
     TypeError.
   - New: the `Sequence.RemoveAI` release order (§5.4).

## 12. Out of scope

What stays mirrored after 7c is the ledger's 8 entries:
- `_containing_set`, which is 7d's and is a `NativeRefField`, so
  `NativeRefField`, `NativeField` and `_repush_native` stay;
- the 6 watcher adoption slots (Q3);
- `_articulation_leaf` (Q3).

Also out of scope:
- threading the walk;
- a C `GetAllAIsInTree` (§3);
- `PythonTorpedoScan`.

**Deleted in Task 4** (nothing else uses them; grep first):
- `TruthField`, `PresenceField`, `SpeedSetpointField`, `TurnGoalField`,
  `AiRootField`;
- `_MirroredMulti` and its five subclasses (`AiChildList`,
  `ScriptInstanceField`, `MethodNameField`, `CallableAddressField`,
  `ConditionStatusField`);
- `NativeRefList`;
- `push_field` and `push_ids`, if no caller is left;
- the row fields `ain_ais_shape_ok`, `ain_ais_list_id` and
  `cond_status_exact`.

## 13. Verification

- **Per task:** the focused non-launch tests (plan) and the tree guards:
  `tests/docs`, `test_path_indirection`, `test_install_write_guard`,
  `test_gate_tiers`, `test_owned_field_guard`, the 7b ledger, the in-place
  guard and the C++ ratchet.
- **Task 1:** the perturbation tests, plus the M1-M8 table in this spec's
  Outcome.
- **End of 7c (standing consent: the headless golden A/B and 7c's own
  launch-tier tests):**
  - golden A/B against the 7b tip, zero diff;
  - `test_native_ai_ab.py`, identical;
  - `test_ai_walk_vectors_launch.py` (if recorded);
  - `test_golden_fights.py`;
  - `test_native_motion_driver.py`, `test_native_motion_differential.py`;
  - `tests/host/test_wings_tree.py` (it reads `root._ais` as pairs: a tuple
    serves it), `tests/host/test_qb_km_targeting.py`,
    `tests/host/test_native_beam_feed.py`,
    `tests/host/test_native_k2_differential.py`,
    `tests/host/test_native_combat_scene_audit.py`;
  - `test_native_k2_dispatch.py`;
  - `test_stage3e_roster_handles.py`;
  - `test_stage4_exit_no_python_ship_pass.py`;
  - `test_ai_freed_after_scene.py`;
  - `test_quickbattle_end_frees_battle.py` (if launch-listed);
  - `test_presentation_rng_falsifier.py`;
  - stock counters 3c/3d/3e, with `setter_refusals` at 0.
- **End of stage 7 (Mark):**
  - the C-605 census: the 7c names leave the Python read list; record
    `GetAllAIsInTree`'s rate;
  - a SIG-237-style sampler: `GetAI` / `GetTarget` / `GetShip` own time
    must not rise;
  - Release `combat_stress` at 128 against SIG-248;
  - the merge gate;
  - Mark's live check:
    - E1M1 (AI, Manual Aim with `UseTargetOffsetTG`, target cycling);
    - a Quick Battle with wings;
    - an in-system dash;
    - a conditions mission (E2M0 / E3M1).
- **Exit:**
  - the ledger lists exactly the 8 of §12;
  - `audit_mirror` covers only `_containing_set`;
  - the oracle files are gone;
  - CLAUDE.md's "Native AI tree engine" and "Native combat mirror" rows
    are updated within budget.

## 14. Points for the controller

1. §10.1's reading of "`ai_walk_diff.py` retires": the differential is
   deleted, and its native recorder moves to `ai_walk_vectors.py`.
2. The two launch cases need consent at Task 1, or they are dropped (§10.3
   step 3).
3. The vectors hold normalised call names and values that stock SDK
   scripts produce (no source text). Are they OK to commit?
4. `deep_pytest.txt` is renamed in place, per the precedent (§9 trap 9).
5. The vector size cap (§10.2).
6. Q1 is applied to `_preprocessing_method` for every value, str included
   (§4.4).

## Outcome

### Task 1 (record the oracle; 2026-11-18)

**What was built.** The native-side recorder is
`tests/helpers/ai_walk_vectors.py` (no oracle import); `ai_walk_diff.py` keeps
the oracle arm, `run_walk_diff` and `first_difference`. Canonical form as
§10.2, plus points by component. The snapshot reads the 12 Stage 7c node
fields and the 9 ship control fields through the attribute (a class's own
descriptor object reads `_ABSENT`, as the dict read did), and each
ConditionalAI's condition statuses as ints. Recorder:
`tools/record_ai_walk_vectors.py` (dry run / `--write` / `--case` /
`--launch`); replay modules `test_ai_walk_vectors.py`,
`test_ai_sdk_scripts_vectors.py`, `test_stage5a_preprocessor_kinds_vectors.py`,
`test_ai_node_memos_vectors.py` and (launch tier) `test_ai_walk_vectors_launch.py`
re-export the differential tests with `run_walk_diff` routed to `check`, until
the oracle is deleted (controller ruling: deletion moves to the close-out).

**Not yet done in Task 1 (controller rulings).** The vectors are written to
`tests/fixtures/ai_walk_vectors/` and NOT committed (Mark's gate, §10.2). The
oracle helpers and the differential files are not deleted, and the users are
not converted. The two launch cases are recorded by the controller at the end
of 7c: `uv run python tools/record_ai_walk_vectors.py --write --launch`.

**§5.5 R7 scenes.** All eight agree under the live oracle. One deviation:
"`AddAI` inside `all_done`'s generator" is unreachable. Neither walker runs
Python inside the generator. The native core reads each row's `ain_status`.
The oracle reads `c._status` through the owned descriptor. Every member is
held by the list the generator iterates, so no finaliser can fire there. The
scene records the closest reachable edits: the last probe's, just before the
generator. It covers an in-place AddAI, and a rebind that leaves only DONE
children, so the root latches DONE.

**Scenes made process-independent** (found by replaying in a fresh process):
- the lifetime scenes' fixed `_ProbeRoot` ids are now relative to the side's
  AI base (`awd.ai_id`);
- the preprocessor-kinds scene keys avoidance phases by ship name
  (`k1_fight._deterministic_loop`). The phase hashes the process-wide ObjID,
  so with a different id base it scheduled differently.

The replay is green in a fresh process, after the whole differential (higher
bases), and per module.

**Sizes.** 103 vectors:

| | First recording | After the review fixes |
|---|---|---|
| On disk (`.json.gz`) | 2,326,510 bytes | 2,428,830 bytes (+102,320, +4.4%) |
| Decompressed JSON | 119,727,818 bytes | 124,548,398 bytes (+4.8 MB) |
| `tar -czf` of the directory | 1,054,380 bytes | 1,065,111 bytes (+10,731) |

Mark approved committing the vectors (2026-11-18).

The largest vector is `test_awake_scene_walks_identically[FedAttack]` at
724 KB. The vectors hold only normalised names, ids, statuses and float hex:
no string longer than 30 characters other than three module and function
names.

**Step 4b, the native mutation table.** Each mutation was backed up with
`cp`, rebuilt (`cmake --build build -j 6 --target dauntless _dauntless_host`)
and run: the live differential (the recorder's four non-launch runs) and the
four replay modules. Each was then restored with `cp`, `diff` proved the file
byte-identical, and the tree was rebuilt clean. "Oracle" is the failing
differential cases and "vectors" the failing vector cases, both by case name.

| # | Mutation (site) | Oracle | Vectors | Vectors ⊇ oracle |
|---|---|---|---|---|
| M1 | `loop_next` never diverges (`ai_walk.cc`, the `list_id` compare removed) | 5 | 5 | yes (equal) |
| M2 | `loop_next` reads a snapshot taken at the loop's first step | 2 | 2 | yes (equal) |
| M3 | `dispatch_priority_child` skips the rollback | 17 | 17 | yes (equal) |
| M4 | PlainAI not-due test `gt <= next` for `gt < next` | 28 | 28 | yes (equal) |
| M5 | `memo_hit_row` ignores the key | 9 | 9 | yes (equal) |
| M6 | `wrap_or_finish` does not decrement `_loops_remaining` | 4 | 4 | yes (equal) |
| M7 | `ai_driver.random` = `random.Random(0x5EC0D)` (a second stream) | 8 | 8 | yes (equal) |
| M8 | `_report_script_error` returns at once (swallows) | 2 | 2 | yes (equal) |

No mutation went uncaught by both sides. M1 was caught by
`test_a_script_editing_the_list_mid_loop_is_seen_as_python_sees_it` and by
four of the new R7 scenes (rebind by priority, two rebinds, the dropped
member, the nested walk while diverged). M2 was caught by the in-place edits
(`...mid_loop...`, `test_add_ai_on_a_priority_list_being_scanned`). The
baseline before and after the table is 0 / 0.

**Perturbations (step 4a).** Each of the 101 walk vectors fails each of the
six perturbations. The one exemption is checked: four SDK trees
(`parts/EvadeTorps`, `parts/WarpBeforeDeath`, `plain/RunScript`,
`plain/TriggerEvent`) end on tick 0, so no snapshot holds a node and
`node_status` has no place. Their statuses are in the call log. Both value
vectors fail when their value changes.

**Pre-flight.** 7b is not built on this branch (Task 1 ran alongside it), so
the read path, the kind names and the ledger count are still to be checked
when 7b lands.

**Review fixes (controller rulings, 2026-11-18).** All vectors were
re-recorded under the live oracle afterwards, and it agreed on every case.
- I1: the completeness test is split. "Every vector has a case" and "every
  non-launch case has a vector" are green during 7c. The only expected red is
  `test_the_two_launch_cases_have_vectors`, until the end-of-7c launch
  recording.
- I2: the `True` step is gone from
  `test_ai_node_memos/test_both_walkers_keep_the_same_entries`'s recorded
  sequence. That vector pinned P14's "a bool status writes no memo", which 7c
  deletes by design (§9 trap 4, §11.1). **Task 3 adds a unit test pinning the
  new behaviour: a bool status stores `int(True)`.**
- m1: an object with no `GetName` is recorded as `("type", <class>, k)`, with
  `k` its first-seen index in the side's run. That index is held by weak
  reference, and a reused `id()` gets a new index. So a kept object swapped
  for another of the same type now shows: `_preprocessing_instance`,
  `_evaluation_function`, `_insystem_warp_transit` and every other such
  entry.
- m3: `_stationary` and `_alert_level` are recorded by their raw type, so an
  int read turning into a bool shows. The condition status stays an int, as
  §10.2 requires (7c stores `int(value)`).
- m5: a vector is written only after the test's call has passed, including its
  own assertions. The recording plugin (`-p tests.helpers.ai_walk_vectors`,
  passed by the tool) holds the vectors until then. Recording without the
  plugin raises.
- m6: `test_ai_walk_vectors.py` lists its replayed tests by name. A
  recorded vector whose test is not listed fails the completeness test.
- Nits: the absent sentinel is the tuple `("<absent>",)`, not a str. Also
  fixed: a dead import and the `_GROUPS` comment.
- m4: kept as is. `test_ai_sdk_scripts_differential.py`'s
  `mission.SetScript(...)` literal is recorded in CallDamageAI's vector, and
  is now commented as such.
- **Controller ruling:** the substitution for "AddAI inside `all_done`'s
  generator" is accepted. Neither walker runs Python inside the generator.

The M-table's vector side was re-run against the re-recorded vectors (the
oracle side was not re-run). The oracle sets are the table's:

| # | Vectors failing now | Superset of the oracle set |
|---|---|---|
| M1-M6 | the same as the table | yes |
| M7 | 12 (8 before) | yes |
| M8 | 6 (2 before) | yes |

The identity tokens and the raw int types make the vectors stricter than the
oracle's verdicts. The restored baseline is 0.

**Close-out list (deferred by ruling):**
- delete `ai_walker_oracle.py` and `ai_walk_diff.py`;
- move the differential bodies into the vector modules;
- fold the stage5a and memos vector modules into their sources;
- convert the python-arm users, `ai_walk_spy`, the docstrings, the
  `deep_pytest.txt` renames and the CLAUDE.md row;
- m4: when `test_ai_sdk_scripts_differential.py` is renamed, keep the
  recorded `mission.SetScript("tests.unit.test_ai_sdk_scripts_differential")`
  literal, or CallDamageAI's vector moves;
- m7: strip the oracle logic left in `ai_walk_vectors.py` (`run_side`'s `arm`
  and the Python-side `counted_entry` / `release_root_scratch`, and
  `_focus_depth` / `release_walk_state`'s Python branches);
- `test_awake_scene_walks_identically`'s static Python-side `run_side`.

### Task 2 (the 9 control inputs; 2026-11-18)

**Pre-flight against 7b as built (merged at `7b543d443`).** 7b ruled
Q5 = A: `_h.OwnedDescr`'s C `tp_descr_get` serves OwnedField / OwnedScalar /
OwnedClassDefault / OwnedPoint / OwnedRef / OwnedMountRef (each kind's
Python body is `_get_slow`); the C getters' replicas are `kRef` / `kScalar`
(no kGeneric); `_cannot_hold` counts `setter_refusals()`; `OwnedField._set_row`
carries a kind's side effect into a queued write; an off-main read sees its
object's queued writes (7b §5.4, `_owned_pending` / `_queued_view`). The
deltas from this spec's text:
- `OwnedTargetRef` is an OwnedRef subclass that does not override
  `_get_slow`, so it keeps the C read (`_c_shape`: C_REF): GetTarget's slot
  getter and startfire's `attr(ship, "_target")` are C gets.
- The new non-C kinds (`OwnedSpeedSetpoint`, `OwnedTurnGoal`, `OwnedKept`,
  `OwnedKeptPresence`) define `_get_slow` and point `__get__` at it, with the
  read-your-writes overlay first, as 7b's aggregates do.
  `test_owned_descr_base.py` lists them.
- `g_transit`: `owned_truth` needs an exact OwnedScalar and tests the
  value's truth; the flight is tested `is not None`. So a new FieldKind
  `kPresence` and `owned_presence` (§3 table).
- 7b's OwnedRef has `_lazy` and `_part_key`: firesync's stock check
  requires both False (§7).
- The ledger here: this branch is at 7b Task 2 (105 rows), so Task 2 takes
  it to 96; against 7b's exit it is 34 -> 25.
- `ref_store` is `dauntless::host::owned::ref_store` (host_bindings.h): the
  `owned` namespace in host_bindings.cc is anonymous, so Task 3's aitree
  call needs a named one.

**Built.** `ships.py`: `_target_subsystem` OwnedRef, `_use_target_offset`
OwnedScalar(bool), `_manual_target_offset` OwnedOffset, `_speed_setpoint`
OwnedSpeedSetpoint, `_turn_goal` OwnedTurnGoal, `_stationary`
OwnedScalar(int), `_insystem_warp_transit` OwnedKeptPresence, `_target`
OwnedTargetRef (`ship_target` + `has_target`), `_alert_level`
OwnedScalar(int, "alert_level"). SetTarget resolves, then writes once (the
`is not old_target` compare kept); GetTargetOffsetTG reads the offset once
(and still copies it: a row-less ship's read is its stored point).
`_steer_turn_goal` already read the goal once. Readers: `ship_death.py`,
`ai_inspector_model.py` (attribute reads). C++: ObjectRow `ship_target`
(Ref, -1); kernel M's speed-setpoint size arm, `goal_representable` and
`MotionReason::TurnGoal` deleted (Python `REASONS` / `turn_goal` key too);
`g_transit` -> `kPresence`; firesync's store -> `ref_store`.

**Decisions taken here (our design).**
- A target with no truth value (a raising `__bool__`) is REFUSED at the
  setter, TypeError, counted (Q4): the row cannot hold its has_target. Before
  7c, TruthField's `bool` validation raised TypeError for it too.
- A turn goal's second slot must be None (the row holds no second slot):
  `[spec, X]` is refused.
- The speed setpoint's frame must be exact as a double (an int past 2**53
  is refused) so it reads back as written.
- Row-less, both views store the normalised value and read a fresh copy, so
  a row-less ship reads the same shapes.

**Tests.** `tests/unit/test_stage7c_control_fields.py` (66 cases): every field
owned and no name in `__dict__`; non-default setter + read for the five
fields the vectors never vary (the I3 ruling; `IsStationary` an int); SetTarget's
three resolutions and the event only on a resolved change; spec §10.4's
dropped `oracle_motion` values (str frame, int / bool / str speed) and the
rest as setter refusals; engine writers never refuse; the views' shapes;
the owns bit; the kept transit and IsDoingInSystemWarp's C read (no Python
frame, left-over / missing keep -> the descriptor); hand back and
re-registration; off-main queued writes and reads. `test_fire_sync_native.py`
gains the ref_store pins (order; exact-type check; -2, off-main). Mutation
check: dropping the keep write and accepting an OwnedRef subclass in the
stock check each failed the new pins (5 failures); restored by `cp`, `diff`
identical, rebuilt.

**Not run (launch tier), edited:** `test_native_motion_driver.py` (the
`_ODD` cases and `test_odd_values_are_refused`, the speed half of
`test_odd_value_encodings` and `test_a_string_speed_is_refused` dropped;
`test_a_refusal_says_so_once` on DroppedRef), `test_native_motion_differential.py`,
`test_native_motion_mirror.py`, `test_golden_fights.py` (the turn_goal key),
`tests/host/test_native_beam_feed.py`, `tests/host/test_native_k2_differential.py`,
`tests/helpers/motion_fight.py` (four reads: three dict reads and the `d`
alias of `_speed_setpoint`, which the guard cannot see). The gtest
`native/tests/combat/motion_step_test.cc` lost its two TurnGoal-refusal
blocks: not built here (the build rule names only dauntless and
_dauntless_host).


### Task 3 (`_ai` and the AI node fields; 2026-11-18)

**Pre-flight against 7b + Task 2 as built.** The kinds reuse Task 2's
`OwnedKept` base (`_present`, `_row_write`), OwnedRef's C read and
`owned::ref_store`. Deltas from this spec's text:
- `ain_ais_version` is given to every AiNode row at `register_row` (never
  0), so a list pin (`PinRef.version != 0`) is never a node pin; the
  counter is `Mirror::next_ais_version()` (process-wide, never reset).
  `Mirror::set_ai_children(h, ids, prios, rebind)` is the one row write; it
  returns the old version.
- `ref_store` throws pybind's error, and aitree.cc has no pybind11: a
  wrapper `owned::try_ref_store` (1 / 0 / -1 with the error restored).
- The stock check for RandomAI's `_current_child` (Task 2 review m3) is
  aitree.cc's `stock_child_descr`: exact `native_combat.OwnedRef`, `_name`
  "_current_child", `_key` "ain_current_child", `_target` "AiNode", `_keep`
  "_current_child_keep", `_lazy` and `_part_key` False, read from the
  descriptor's own dict, cached per RandomAI version tag.
- `random_draw`'s refill `list(ai._ais)` and `eval_conditional`'s
  `ai._evaluation_function` read the row (and the keep) in C: the
  OwnedChildList / OwnedKeptCallable reads are Python, and the pins
  (`test_a_random_draw_enters_no_engine_python_frame`,
  `test_native_misses_write_the_rows_without_the_descriptors`) forbid a
  Python frame there.
- P14 is deleted in full: the core's arms, `Op::ConditionStatus`, the
  `Bridge::condition_status` op, `KeyBuf::exact`, and
  `eval_conditional`'s `exact` span (every key is the rows' ints).
- `AiChildList` and `ConditionStatusField` are deleted here (their row
  fields are gone); the other old kinds wait for Task 4.
- Row-less, `_ais` stores and hands back a tuple; `_conditions`
  (OwnedRefList) hands back a list, so `AddCondition` writes
  `tuple(self._conditions) + (cond,)`.
- **The live oracle** (`ai_walker_oracle.py`, kept until the close-out)
  read three of these fields from `__dict__` and iterated `ai._ais` as a
  list; it would have disagreed with native on every preprocessor focus
  and every mid-loop edit. It now reads them by attribute and iterates
  `_live_children(ai)` (Python's list iterator over the owned `_ais`:
  re-read while the row keeps the version, the last content read once a
  rebind took a new one). Its one blind spot (an edit and a rebind inside
  one step) is in its docstring; the vectors are the authority.

**Built.** `ai.py`: the declarations (TGCondition `_status`
OwnedScalar(int, "cond_status"); `_ship` OwnedRef; `_interruptable`,
`_skip_dormant`, `_activated`, `_activation_failed` OwnedScalar(bool);
`_ais` OwnedChildList; `_current_child`, `_contained_ai` OwnedRef;
`_preprocessing_instance` / `_preprocessing_method` /
`_evaluation_function` OwnedKeptInstance / OwnedKeptMethod /
OwnedKeptCallable; `_conditions` OwnedRefList), the mutators (edits through
`OwnedChildList.edit`, rebinds by assignment; the four `push_field` calls
gone), `Reset`, `GetAllAIsInTree`. `ships.py`: `_ai` OwnedAiRoot. Readers:
`ai_driver.py`, `ship_death.py`, `ai_teardown.py` (also its three
`_preprocessing_instance` / `_conditions` dict reads, not in the brief),
`ai_inspector_model.py`. C++: `mirror.{h,cc}` (`ain_ais_version`,
`ain_pre_method_set`; `ain_ais_shape_ok`, `ain_ais_list_id`,
`cond_status_exact` deleted); `ai_walk.{h,cc}` (the version in `Loop`,
`hold_list`, `PinRef`; a -2 entry to `child_entry` in `loop_next` and
`subscript`; `exact_list` and the shape arms gone); `aitree.{h,cc}`
(`aitree_set_children` with the stash, `aitree_list_counts`, list pins by
version with a `Stash`, `kept_value` for `capture_visits` /
`focus_instance_of_impl` / `eval_conditional`, `method_is_current` on the
keep, `retain_subtree_focus_impl` by attribute, `child_entry` on the
stash or the attribute, `bad_ref`'s `_ais` arm and `condition_status`
deleted, `current_child_set` through `try_ref_store`, the divergences
block); `getters_rows.cc` (`IsInterruptable` through `owned_truth`).

**Tests.** New `tests/unit/test_stage7c_ai_fields.py` (36): kinds, the
dict invariant, the kept kinds' identity and presence, "" / None / a
non-str method, the latch clear, tuples with -2 members, `GetAllAIsInTree`
and the inspector over tuples, `Reset` reaching the preprocessor, a bool
status storing `int(True)` (the Task 1 ruling I2), the root's `has_ai`,
a pickle round trip, hand back and re-registration, the version, the
stash (a rebind inside an op with a loop open stashes once and the
member lives until the pin goes; none with no loop; a diverged loop reads
the stash), and the draw's store (C for the stock descriptor, setattr for
each of five non-stock attributes and for a -2 pick).
`test_ai_node_mirror_pushes.py` rewritten as owned writes (46).
`test_ai_tree_construction_calls.py` re-pinned (the counts and both
digests; the root's and the first condition's own calls in full).
P14's tests in `test_ai_node_memos.py`, `test_conditional_eval_memo.py`,
`test_ai_walk_core.py` rewritten to the int status.

**Not run (launch tier), checked:** `tests/host/test_wings_tree.py`
(reads `root._ais` as pairs: a tuple serves), `test_stage3e_roster_handles.py`,
`test_ai_freed_after_scene.py` (no dict access of a 7c name), and the
other launch-list files (grep: none reads a 7c AI name from `__dict__`).
gtest `ai_walk_test.cc` / `mirror_test.cc` edited (the fake bridge's lists
by version, `set_ai_children`, P14's case replaced, three new cases) and
NOT built (the build rule names only dauntless and _dauntless_host).

**Found by the wide sweep (fixed here).**
- `tests/conftest.py`'s per-test AI-ship scan read `__dict__.get("_ai")`
  through `getattr(o, "__dict__", {})`, a guard blind spot: with `_ai`
  owned it never saw a tree, so the reset stopped collecting
  (`test_ai_tree_teardown_collect.py`). It now reads the attribute of a
  ShipClass. Also `test_gc_refreeze_ai_trees.py`'s helper and the two
  integration tree walkers (`test_dormant_priority_child_recovers.py`,
  `test_fed_attack_survives_power_management.py`).
- Two Task 2 regressions no earlier run covered:
  `test_articulation_inputs_pushed.py` pinned TruthField's push only on a
  truth change (gone by §6: every SetTarget now writes both row fields),
  and `test_ai_driver_subsystem_target_sync.py`'s no-change pin poked the
  row, which since Task 2 is the only copy (it now pokes the keep).

**Proof the new pins catch their bug** (each `cp` backed up, mutated, run,
restored by `cp`, `diff` identical, rebuilt): an edit written as a rebind
and no latch clear (Python) failed the latch, version and edit tests and
two vectors; no stash and a stock check ignoring `_lazy` (C++) failed both
stash tests, the `_lazy` case and seven R7 vectors.

**Runs.** The four vector modules, the catch tests, the stage5a and memo
modules and the SDK-scripts differential: 311 passed; the live
differential (`-k "not k1_gameloop and not sdk_dumb_fire"`): 72 passed;
the expected red is only `test_the_two_launch_cases_have_vectors`. The
wide sweep (379 non-launch files that import ai / ai_driver / aitree /
native_combat or name a node class; `test_configure_before_first_load.py`
left out for its `k1_fight` marker): all green after the fixes above.

**Review fixes (task-3-review.md, controller rulings).**
- I1: `test_ai_tree_construction_calls.py` names a method-name id
  (`method:<name>`, as 7b's ab9ea724f) instead of pinning the index into
  the process-wide `_method_ids` table; both digests re-pinned (63907098...
  / 46fe0c37...), green alone and in both orders with
  `tests/integration/test_ai_driver_preprocess_arg.py`.
- M1: `focus_instance_of_impl` reads the kept field from the row only on a
  node whose row says PreprocessingAI (`ain_isa` bit 5); any other node is
  `getattr(node, "_preprocessing_instance", None)`, as the oracle (a plain
  attribute included). Test: a PlainAI subclass carrying one gets its
  LostFocus.
- M2: unit tests for an edit then a rebind in ONE op with the loop open
  (the stash holds the edited content: the added child is reached, the
  oracle's blind spot) and a -2 member read from a stash (R3's TypeError).
- M3: `OwnedKeptMethod` runs the truth test once per write (its own
  `__set__` hands it to the row write); pinned, and a double test fails it.
- N1: `combat_tests` / `host_tests` built; `ctest -R
  "ai_walk|aitree|mirror|AiWalk|Mirror"`: 132 passed after
  `AMalformedSubtreeIsRetainedThroughTheBridge` was moved from the deleted
  shape flag to a -2 member.

### Task 4 (close-out; 2026-11-18)

**Commits.** `b0f2308ff` (A: the launch cases as per-tick digests),
`cf264fe14` (B: the walker oracle retired), `eebf700b9` (C: the dead
mirrored kinds deleted, `_turn_goal` in CONTAINER_NAMES) and the docs
commit that adds this Outcome (D), on
`ws/native-app-stage7c-control-ai-fields` after the 7b final merge
`6e6c439c7`.

**Rulings that bind this task.**
- **Mark 2026-11-18: the two launch cases are stored as PER-TICK DIGESTS**
  (full, the controller's recordings were 8.2 MB and 4.4 MB); the other 103
  vectors stay full and were not touched.
- Task 1: the oracle and the differential files were not deleted in Task 1;
  their deletion and the users' conversion moved here (the close-out list).
- Task 3: the walker-oracle adapter edit (attribute reads, version-aware
  children) was ACCEPTED; the vectors are the binding contract and did not
  move. The oracle's one blind spot (an edit and a rebind in one step) goes
  with it; the unit tests of Task 3 review M2 cover that case natively.
- From here on (spec §10.1): **a change that moves a recorded vector is
  BLOCKED unless Mark rules it a behaviour change**, as with the goldens.

**A. Digest vectors.** `ai_walk_vectors`: a digest vector is
`{"format", "entries", "digests"}`, one sha256 per tick of the SAME
canonical record a full vector holds (`[log, snapshot]` through `canon()`,
then sorted-key compact JSON), with the same entry invariants.
`DIGEST_GROUPS` names the launch group; `record()` / the recording plugin
pick the form by case; `check()` verifies either. A digest mismatch names
the first differing tick, the two digests and the ticks that agree, and
shows the run's own record of that tick in full (truncated at 6,000
characters): the digest cannot say what the vector held. A run's ticks are
canonicalised one at a time (a launch fight's whole canonical record would
be hundreds of MB). Every vector file is now written gzip with mtime 0 and
NO file name in the header (it held the `.tmp` name before), so the same
walk re-recorded is the same bytes; the committed full vectors were not
rewritten.
- Proof, kept as tests (`test_ai_walk_vectors_catch.py`): a digest is the
  sha256 of the canonical tick; the file is deterministic (mtime 0, no
  FNAME flag); a digest vector checks its own run; one planted mutation (a
  ForceUpdate at tick 4) fails the full and the digest vector **at the same
  tick**, and the digest message shows the planted call; each of the six
  perturbations fails the digest form; the entry invariants hold.
  Completeness: launch vectors are digests and no other is (proved red by
  planting a full vector in the launch group).
- Proof, one-off: all 101 non-launch walk vectors converted to digests in a
  scratch root and replayed through a plugin pointing `vector_root` there:
  103 passed. Under M8 (`_report_script_error` returns at once; `cp`
  backup, restored, `diff` identical) the full and the digest replays fail
  the **same 2 cases at the same ticks**:
  `test_exceptions_escaping_the_walk_and_swallowed_ones` (tick 0) and
  `test_the_preprocessor_arity_cache_paths` (tick 20).
- Also fixed: `test_ai_walk_vectors_catch.py` held every loaded vector
  (~120 MB of JSON objects) for the rest of the session, so every later
  test's `gc.collect` walked them; a module-scoped fixture drops them when
  the module ends.

**B. The oracle retired (§10.1, §10.3 step 5, the Task 1 close-out list).**
- Deleted: `tests/helpers/ai_walker_oracle.py`, `tests/helpers/ai_walk_diff.py`,
  `tests/unit/test_ai_walk_differential.py` (its bodies moved),
  `test_stage5a_preprocessor_kinds_vectors.py` and
  `test_ai_node_memos_vectors.py` (folded into their sources).
- `test_ai_walk_vectors.py` holds the differential's scene bodies; each
  walks once natively through `ai_walk_vectors.walk_case` (checked, or
  recorded in a recording run; `value_case` for a plain value). Gone with
  the oracle: the 7 `test_harness_catches_*` tests (their intents are the
  catch module's since Task 1; the two "a Python body run natively" ones
  are pinned by `test_ai_no_python_walker.py`). The two k1 scenes are
  `test_ai_walk_vectors_launch.py`. `test_ai_sdk_scripts_differential.py`
  is `test_ai_sdk_scripts_vectors.py`; **m4**: the recorded
  `mission.SetScript("tests.unit.test_ai_sdk_scripts_differential")`
  literal is kept (CallDamageAI's vector holds it; `SetScript` only stores
  the name), and the awake scenes' static comparison run is native.
- **m7**: `run_side` is `run_scene`, with no Python arm, no python entry
  counts, no Python branches in `_focus_depth` / `release_walk_state` and
  no `is_native`; `recorder_for` takes no native flag; `case_base` names
  the group by the module stem (`_GROUPS`, `_LAUNCH_TESTS` and `replay`
  are gone: the modules that hold the cases carry the group names the
  vectors were recorded under, so no vector was renamed).
- Python-arm users converted, native only, their concrete assertions kept:
  `test_ai_due_time_walking`, `test_ai_node_memos` (its two value cases
  now `value_case`), `test_ai_scheduler_invariants` (its oracle-source
  scan became `test_the_driver_holds_no_due_time_gate`; the aitree.cc and
  walk-core scans stay), `test_conditional_eval_memo`,
  `test_priority_list_refreshes_conditional`, `test_stage5a_walk_seams`,
  `test_ai_walk_core`. `ai_walk_spy` lost its oracle-roster signal (its
  `GetAI` wrapper is a pass-through token carrier). Users of the deleted
  helper re-pointed: `test_ai_node_owned_fields`, `test_stage5a_glue_gates`,
  `test_ai_node_mirror_pushes` (it imported `CASES` from the renamed file).
- `tools/record_ai_walk_vectors.py` runs the vector modules; a recording is
  the native walk as it is, with nothing to compare it to. **Dry run: all
  103 committed vectors "same"** (the native recording through the new
  path reproduces every vector's content).
- Completeness: a case is a test whose body calls `walk_case` /
  `value_case` (parsed), so the vector modules may hold other tests; a
  helper calling one fails the test.
- `deep_pytest.txt`: entries renamed in place (precedent `82f208580`), the
  8 `harness_catches` entries dropped, kept in the generator's sorted order.
- Docstrings and comments: `ai_driver`, `ai_rows`, `event_bus_oracle`,
  `sdk_ai_world`, `test_ai_no_python_walker`, `aitree.{h,cc}`,
  `ai_walk.{h,cc}`, `ai_walk_test.cc`, `test_presentation_rng_falsifier`
  (a comment; launch tier, not run). No reference doc named the walker
  oracle. CLAUDE.md's "Native AI tree engine" row still names the deleted
  helpers and the old rule: the controller's.

**The launch digests: not recorded here.** The controller records them
(a launch): `uv run python tools/record_ai_walk_vectors.py --write --launch`.
Since the oracle is gone, that records the native walk with no comparison.
Both scenes agreed with the live oracle on the controller's run at the 7b
final merge (`874271cb8` tip); Task 4 changed no walk code (C++ comments
only), and the non-launch dry run shows a native recording reproduces the
oracle-verified vectors exactly. Until then the only red is
`test_the_two_launch_cases_have_vectors`.

**C. Deleted (spec §12).** `TruthField`, `SpeedSetpointField`,
`TurnGoalField`, `PresenceField`, `ScriptInstanceField`, `MethodNameField`,
`CallableAddressField`, `AiRootField`, `_MirroredMulti`, `NativeRefList`
and the `_NUMBERS` tuple only `SpeedSetpointField` read (`AiChildList`,
`ConditionStatusField` and the row fields `ain_ais_shape_ok`,
`ain_ais_list_id`, `cond_status_exact` went in Task 3). Users:
`fire_diff._REF_DESCRIPTORS` loses `NativeRefList`; `test_owned_kinds_7b`'s
push-refusal case loses its `NativeRefList` parameter (the code path is
gone). C++ comments that named the deleted kinds now name their owners
(`mirror.h` `has_ai`, `render_feed.cc`, `getters_owned.cc`,
`method_getters.h`, `render_feed_test.cc`).
- **Kept:** `NativeRefField` (with `_REF_DESCRIPTORS`' first entry,
  `_hidden_fields`' refs branch and `_NATIVE_REF_KEYS`): `_containing_set`,
  7d's, still uses it, so the 7d spec note's deletion waits for 7d.
  `push_field` / `_repush_field`: still the documented path for a direct
  `__dict__` write of a mirrored field, named by
  `test_stage3e_offmain.py` on `_containing_set`. `NativeField` and
  `_repush_native` (§12).
- `_turn_goal` joined CONTAINER_NAMES (it reads a fresh `[spec, None]`
  list, so an in-place edit would change a copy; proved red with a planted
  `ship._turn_goal[1] = None` in `tests/helpers/`).
- **The ledger is 8 mirrored rows** (`_containing_set`; the 6 watcher
  adoption slots; `_articulation_leaf`). `audit_mirror`'s per-field loop
  sees `_containing_set` and the watcher fields, whose own `audit`s defer
  to their dedicated audits.

**Behaviour changes.** None in the engine (Task 4 is tests, docs and dead
code). In the tests: every walk test runs one native walk (no oracle
side); the awake scenes' static comparison run is native.

**Runs.** The four vector modules, the catch tests and every converted file:
479 passed; the guards (`tests/docs`, path, install-write, gate tiers,
ledger, owned-field guards, in-place guards, `test_native_configure`):
green; `combat_tests` `AiWalk*` 64 and `render_feed*` 36 passed after the
comment rebuild (`dauntless`, `_dauntless_host`, `combat_tests`,
`host_tests`). The wide sweep (182 non-launch files that touch ai,
ai_driver, native_combat, the walk helpers or the owned kinds, plus the
guards, in three processes): 2,943 passed, 1 failed, the expected
`test_the_two_launch_cases_have_vectors`.

**Not run (launch tier):** `test_ai_walk_vectors_launch.py` (its digests
are the controller's), `test_presentation_rng_falsifier.py`,
`test_stage3e_roster_handles.py` (it uses `ai_walk_spy`'s unchanged API),
`tests/integration/test_e1m2_intercept_planet_warp.py` (boots a mission
headless; touches no changed code).

**Parked findings.**
- `ai_driver._note_due_ret` stays "for the scheduler-invariant scans", and
  `_run_script_step` for Python callers; with the oracle gone neither has
  an engine caller (both have test pins). A later cleanup may decide.
- Found and fixed: the combined run of the catch module, the completeness
  test and the four vector modules in one process took over five minutes
  of CPU before it was stopped (each alone: 10-45 s). After the vector
  cache fix above the same combined run takes 46 s.
