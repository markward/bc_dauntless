# Native App layer Stage 3d: subsystem conditions owned by C++

**Status:** built (Tasks 1-6), live check owed. Mark, 2026-11-14: "Yes continue on through 3d"; the
standing ruling for Stage 3 parts is that like-for-like migrations need no
spec or plan approval. Branch `ws/native-app-stage3d-state` (from the Stage
3c tip 9539829ea, worktree `.claude/worktrees/native-app-stage0`; 3a, 3b and
3c are built and reviewed, not yet live-checked or merged). Merges into the
project branch after 3a, 3b and 3c, after Mark's live check.

**Programme:** `2026-11-11-native-app-layer-programme-design.md` §4 item 3
(e) "the rarely-changing, much-read state (conditions, current shields,
timers, set membership), each when its Python readers have moved". 3a's
spec §3.4 and 3b's spec §3.2 hand the condition write-back to 3d.
**Pattern:** the 3a, 3b and 3c specs (owned fields, refusals, frozen
oracles, queued post-walk work).

Labels: **SDK-forced**, **our design**, **platform**.

Recon 2026-11-14: four reports (conditions and damage writes, a census of
every field still mirrored, timers, set membership and the `_drop` causes),
every claim with file:line, kept in the plan workspace. "HB" =
`native/src/host/host_bindings.cc`, "NC" = `engine/appc/native_combat.py`,
"DMG" = `native/src/combat/src/damage.cc`.

## 1. Why, and the rules this stage inherits

Stage 3 moves state out of Python so the sim can later be threaded. A part
is judged by **what still needs Python, the GIL, or a write into a Python
object's `__dict__` while a native stage runs**, not by its saving now.

Inherited, binding (see the 3c spec §1 for each):

- **Like for like.** No stock behaviour changes except those §7 lists. Any
  other change to a recorded golden or A/B expectation stops the task
  (BLOCKED) for Mark.
- **Appc contract** (Mark, 2026-11-13): a gate or hand-back that exists only
  to honour a Python override or patch of an engine method is deleted.
- **Refusals** are counted, logged once, at the smallest unit; every refusal
  counter reads 0 in the stock test scenes.
- **Points stay Python values** (programme §5.4).

## 2. Scope: what the recon found, and the calls made

The programme's list for 3d had four items. Only one of them still puts
Python inside a native stage.

| Item | Finding | Call |
|---|---|---|
| **Conditions** | The **only** C++→Python copy-back left in the whole engine: `_condition`, `_threshold_state` and a condition watcher's `_value`, stored into `__dict__` with the GIL held after every K2 pulse and K3 hit that damages, after every repair tick, and inside every non-kernel damage call (DMG 78-91, 199-254; HB 21080-21088, 21733-21744, 19676-19696, 4963-4965). The subsystem stage holds the GIL for its whole walk because of it (HB 19663-19697). | **3d's scope** (our design) |
| Current shields | Shield faces have been row-owned since 3a; the damage chain never logs them (DMG 92-101). | Already done |
| Timers | No native stage reads or writes them; they run in Python between stages and every fire runs SDK handlers (`core/loop.py:49-52`). Owning the schedule saves ~0.05 ms a tick and frees no stage of the GIL. | **Out** (ruling 1) |
| Set membership | Python-owned `SetClass._objects`, mirrored one way into the native SetIndex; no copy-back. Owning it is SDK-surface work: ~1,900 SDK call sites (`GetSet`, `GetObject`, iteration order, `ET_EXITED_SET` timing). | **Out**, Stage 4 (ruling 2) |

Recorded rulings (the ledger carries them with their costs):

1. **Timers leave Stage 3.** Cost if wrong: one more small part later; no
   code depends on the call.
2. **Set membership is Stage 4.** The narrow piece a GIL-free roster needs
   (record each member's native handle at `on_added` instead of reading
   `__dict__["_nslot"]` per member per stage, HB 6284-6339) is safe only once
   a member's handle can never change, i.e. after `_drop` is deleted: it
   joins the **3e** list. Cost if wrong: none now; rosters keep their GIL.
3. **3e does not depend on 3d** (set-and-drop recon, Part 2): every `_drop`
   cause is either test-only, already validated, or closed by validating at
   the setter. 3d does not touch `_drop`.
4. **Out of 3d, left where they are:** `_dying` / `_dead` / `_damaged` and
   the splash fields (death family: Stage 4 readers first); the repair
   queue's `_queue` list (membership-like, mutated by SDK-visible delivery);
   the override flags in the row `_flags` (`has_real_is_dead`, the getter
   flags; a 3e or Stage 4 item, census §7.3); gap #15
   (`ET_SUBSYSTEM_COMPLETELY_DESTROYED` / `_DAMAGED` / `_STATE_CHANGED`
   are never posted): BC's timing is un-RE'd and the reference server is
   down, so building an emitter would be an invented mechanism.
5. **The native AI rating keeps calling the Python condition getters**
   (HB 8820-8980, 9965-9981). It mirrors SDK Python, and SDK Python calling
   an `App` getter sees a Python patch of it, exactly as in BC (programme
   §3.2). SDK-forced.

## 3. The condition family, owned (our design)

### 3.1 Fields

C++ owns, with getters forwarding as 3a-3c's owned fields do:

| Class | Fields | Kind |
|---|---|---|
| `ShipSubsystem` (`subsystems.py:365-370, 421-427`) | `_condition`, `_max_condition`, `_disabled_percentage`, `_repair_complexity` | `OwnedScalar(float)` |
| | `_destroyed`, `_invincible`, `_critical`, `_in_repair_queue`, `_radiation_out` | `OwnedScalar(bool)` |
| | `_threshold_state` | `OwnedScalar(int)` (new: §3.2) |
| `ShipClass` (`ships.py:95,100`) | `_hurtable`, `_invincible` (key `Object._invincible`) | `OwnedScalar(bool)` |
| The condition and combined watchers (`subsystems.py:428-431`, NC 2441-2522) | `_value` | adopted by the subsystem, as 3a adopts the shield and power watchers (§3.3) |

`OwnedScalar` (3c) is used, never 3a's `OwnedField`: a bad write raises
`TypeError` and changes nothing, instead of dropping the row (behaviour
change §7.2). The row already holds every value (DMG 78-91), so the damage
chain needs no new arithmetic.

Every engine read of `_condition`, `_max_condition` and `_threshold_state`
is already inside `subsystems.py` (plus two in `weapon_subsystems.py`), so
no engine reader changes; SDK readers go through the getters
(`GetCondition`, `GetConditionPercentage`, `IsDisabled`, ...), which stay
Python methods reading the owned fields (SDK-forced surface).

### 3.2 `OwnedScalar(int)`

`OwnedScalar` accepts float or bool today (NC 1130). It gains int: a value
validates if it is an `int` (not a bool subclass ambiguity: `True` is
accepted as 1, as `int(True)` is), or an integral float; anything else
raises `TypeError`. The row encodes it as `_threshold_state`'s NativeField
does today.

### 3.3 Condition watcher values

`FloatRangeWatcher._WatchedValue` (`float_range_watcher.py:82-114`)
already reads the row for an adopted shield or power watcher (`_watch_owner`)
and for pulse charge (`_owner`). It gains a third branch, `_cond_owner` /
`_cond_which`, reading `cond_watch_value` / `comb_watch_value`, which
`CondWatcherField` (NC 2494-2522) already adopts and pushes. Hand-back
reuses `_hand_back_watchers` / `_hand_back_value` (NC 3182-3214). A foreign
watcher (`COND_WATCH_FOREIGN`, any watcher that is not a plain, self-adopted
`FloatRangeWatcher`) is test-only: the SDK has no `SetConditionWatcher`
(`subsystems.py:1212-1237`). It stays a counted refusal of the native write
as today.

### 3.4 Python writers that become owned writes

The plain setters (`SetDestroyed`, `SetInvincible`, `SetCritical`,
`SetDisabledPercentage`, `_RepairQueue._mark_queued`) need nothing: their
assignment becomes an owned write. `SetMaxCondition`
(`subsystems.py:887-894`) writes both values then runs `_condition_changed`;
it gains a native one-call path like `combat_dmg_set_condition` (HB 5598), so
the change and its emits happen in the damage chain, with the Python body
kept as the fallback (§4).

## 4. The damage path after ownership

### 4.1 The write half of `combat_write_apply` is deleted (our design)

With nothing logged, the post-walk K2 and K3 batches and the repair
piece's apply have no writes left: delete `store`, `watcher_store`, the
`APPLY_PYTHON` kind (test-only, `tests/helpers/apply_hook.py`), the
`writes` vectors and `put_f` / `put_i`'s logging (DMG 78-91, 199-202, 231,
254), and the `k2_damage_batch_writes` / `k3_damage_batch_writes` /
`c_applied_writes` counters.

What stays is the **handle→PyObject resolver** (`WriteApplier::live`, the
pins, the registry read): K1Held (HB 4612-4640), `k2_present_rest` (HB
4369-4389) and the damage entry append (HB 4853-4925) use it. It stays where
it is (renaming is churn with no gain); its docs say it resolves entries,
not writes. The entry append still runs after the walk with the GIL held:
that is the family's residual "Python after the stage", owned by the effect
queue's delivery design, not by 3d.

### 4.2 The subsystem stage releases the GIL (our design)

`combat_subsys_run` runs `cb::subsystems::run` with the GIL held (HB
19663-19697); K0-K3 and motion run theirs in `released_compute` (HB 4563).
After 3a the walk calls no Python, and after §4.1 its repair piece writes
nothing back, so the walk runs as a new `ComputeSite` in `released_compute`,
with the post-walk effect flush and the entry append after it, GIL held, as
today. A test proves the walk touches no Python (the released-compute
guard's existing assertion, or a profile hook seeing no Python frame during
the call).

### 4.3 The instance-patch gate is deleted (Appc contract)

`_DMG_SUB_PATCHES` (NC 8538-8543, 8779), `_dmg_patched` (NC 8645-8649, used at
8800, 8841) and `dmg_fast_patched` (HB 5514-5526, called at 5615-5617,
5670-5672) send a condition write or `DamageSystem` to Python when a
subsystem's `__dict__` shadows a damage method. Deleted. The hit path
already ignores instance patches (NC 8714-8716).
`test_native_damage_patches_not_honoured.py` and
`test_native_damage_dispatch.py` flip from "condition-write patch honoured"
to "not honoured" (behaviour change §7.1).

### 4.4 Non-kernel calls the native chain refuses (our design)

A kernel's refused hit is a counted refusal and is lost (3b). A non-kernel
call (SDK `SetCondition`, `DamageSystem`, `AddDamage`, collisions, splash,
scenery contact, radiation, ...) that the native chain refuses keeps running
its Python body, as 3b chose so "an SDK-forced call never becomes a silent
no-op" (3b spec 224-228). With the fields owned, the Python body writes
through the owned descriptors, so its result lands in the row: the two
paths cannot disagree about state.

Each such fallback is now **counted by reason** in
`native_combat.damage_python_calls()`. A call made before the mirror is
configured (the **first mission load** runs before `GameLoop()` calls
`configure()`, host_loop.py:12031 vs 12605) is not a refusal and is not
counted: the owned fields sit in `__dict__` and `register` moves them in,
as for 3a-3c.

| Reason | Trigger | Stock play |
|---|---|---|
| `no_row` | the target or subsystem has no row (dropped, or a class that never gets one), including a hit on a ship with no handle | 0 (deleted with `_drop` in 3e) |
| `class` | `DMG_PYTHON` (a Subsystem row that is not a `ShipSubsystem`) or `dmg_ship == 0` (a hit on a non-ship Object) (NC 8577-8591) | 0 |
| `unrepresentable` | `hit_point is None`, a `float()` refusal, `dmg_target_representable`, a chain `std::invalid_argument`, a foreign watcher (NC 8717-8763; DMG 44-57, 365-377) | 0 |
| `reentrant` | a call refused by the fast entry (counted even if its follow-on finishes natively), the "decide in Python" `None` returns: no plain dict, a non-int `_nslot`, the reused context in use (HB 5433-5507, 5588-5592) | 0 |
| `off_main` | a call from a thread other than the main one (an SDK finaliser, a mod's thread), checked after `_enabled` and before the applier context is made | 0; **deferred** to the main thread's drain, not a Python body: the whole call is queued (keyed on the subsystem, the ship for a hit) and replayed there through the caller (native path or its refusal path). A Python body run off-main would read the row while its owned writes queue, leaving the threshold state out of step (final review I1) |

Ruling: the Python bodies (`combat._apply_hit`, `ShipSubsystem._set_condition`
body and `_condition_changed`, `DamageSystem` body, `objects.write_condition`,
`ShieldSubsystem.ApplyDamage`) stay live as this fallback until 3e decides
each reason; they are also the differential's reference
(`tests/integration/test_native_damage_differential.py` stubs the native
entry points to `False`). No frozen copy is made now: freezing a body still
live in production would be two copies to keep equal. Cost if wrong: 3e
freezes them.

## 5. Reference copies and tests

- No new oracle: the live Python bodies are the reference (§4.4); the
  existing differentials stay (`test_native_damage_differential.py`,
  `test_repair_oracle_galaxy.py`, the K2/K3 differentials whose oracles call
  the live `combat.apply_hit`).
- Rewritten: `tests/unit/test_native_write_apply.py` (the write half goes;
  the resolver's tests stay), `tests/helpers/golden_fight.py:234` and
  `tests/unit/test_native_combat_mirror.py:381,394` (raw `__dict__` reads of
  `_condition`), `test_native_damage_differential.py:299-300` and any test
  reading `__dict__["_threshold_state"]` or a watcher's `__dict__["_value"]`.
  `tests/helpers/apply_hook.py` is deleted with `APPLY_PYTHON`.
- New: owned-field tests for every §3.1 field (read, write, raise on a bad
  value with or without a row, hand-back at drop, `register` moving a
  pre-configure value in); the watcher branch; native `SetMaxCondition`;
  `damage_python_calls` reasons; the GIL-free subsystem walk; a stock
  counters test (`test_stage3d_stock_counters.py`, as 3c's): every
  `damage_python_calls` reason reads 0 in the stock scenes.
- `DAUNTLESS_NATIVE_AUDIT=1` stops auditing the owned fields (3a §3.5 rule).

## 6. Costs to measure (owed with the live check)

An owned read is a binding call where it was a dict read (NC 1048-1066).
`GetConditionPercentage` reads `_condition` and `_max_condition`; the AI
rating calls these per subsystem per rating (SIG-197: ~162k ratings at 128
ships), and the UI panels poll at 2-10 Hz. Never measured. The Release
measurement at 128 ships prices it; if it costs, Stage 4's C-level `App`
getters are the fix (not a Python shadow copy, which 3a §3.2 rejected).
Derived estimate (census §7.1): 0.1-0.2 ms a tick at Stage 0 read rates.

## 7. Behaviour changes

None reachable in stock play.

1. A Python instance patch of a damage method on a subsystem
   (`SetCondition`, `_set_condition`, `DamageSystem`, the predicates) no
   longer redirects the native condition write (Appc contract).
2. A write of a value a condition field cannot hold raises `TypeError` and
   changes nothing, instead of dropping the object's row.
3. The condition fields, `_threshold_state` and the watchers' `_value` are
   no longer in `__dict__` while the object has a row (only tests read them
   there).
4. `GetCritical()` after a `SetCritical(v)` with `v` above 1 reads 1, not
   `v` (`_critical` is an owned bool). It still answers an int, 0 or 1;
   every stock hardpoint sets 0 or 1 (final review M1).

## 8. Exit criteria

- No C++→Python copy-back remains anywhere (grep: no `store` /
  `watcher_store` / `PyObject_SetAttr` / `__dict__` write in the damage
  chain or `combat_write_apply.cc`).
- The subsystem stage's walk runs without the GIL.
- Every `damage_python_calls` reason and every existing refusal counter
  reads 0 in the stock scenes; no golden or A/B expectation moved.
- Owed to Mark (launches): the `tests/host` files the tasks touch, a
  headless stock fight with the counters, `tools/golden_ab.py` base vs head,
  one Release measurement at 128 ships (§6), his live check (a long Quick
  Battle with repairs running, ships losing and repairing subsystems, a
  campaign mission's condition scripts: E2M0 / E3M4 `ConditionSystemBelow`
  watchers, a ship death).
