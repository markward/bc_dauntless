# Native App layer Stage 3a: power and shields, owned by C++

**Status:** design, for Mark's approval. Branch `ws/native-app-stage3a-power`
(from `project/native-app-layer` a9b45adf8, worktree
`.claude/worktrees/native-app-stage0`). Merges into the project branch after
Mark's live check, as Stages 1 and 2 did.

**Programme:** `2026-11-11-native-app-layer-programme-design.md` §4 item 3.
Stage 3 split agreed 2026-11-13: 3a power and shields, 3b weapons, 3c motion
and AI scheduling (articulation joins it), 3d much-read state, 3e close
(`_drop` and the fallbacks).

Labels: **SDK-forced**, **our design**, **platform**, as in earlier stages.

## 1. Why

Stage 3 moves state out of Python so the sim can later be threaded (Mark,
2026-11-13). It is not judged by its saving now. The test for each part:
**what still needs Python, or the GIL, while the native stage runs.**

The subsystem stage (shield regen, power plant and pump, cloak transition,
repair bay; `native/src/combat/src/subsystem_step.cc`, driven by
`engine/appc/native_subsystems.py`) is already computed in C++ only: phase 6
Task 8 deleted the Python copy. It still needs Python in four places:

| # | Python inside the stage today | 3a |
|---|---|---|
| 1 | **Field copy-back.** After the walk, and before each record, C++ writes 22 kinds of value into the Python objects' `__dict__` (`native/src/host/subsystem_write_apply.cc`) | Deleted: C++ owns the fields (§3) |
| 2 | **Mid-walk events.** At each watcher crossing, breach, forced decloak, cloak completion and repair event the walk stops, Python runs the SDK handlers, and the walk resumes (phase 6 ruling R3) | Queued, delivered after the walk (§2) |
| 3 | **Articulation**, handed back per rigged ship as `RUN_PYTHON` | Stays Python; moves after the walk (§4). Goes native in 3c |
| 4 | **The driver**: one Python→C++ call per record | One call per set (§4) |

After 3a the walk itself runs start to finish with no Python call and no
`__dict__` write. What remains in Python is all after the walk: the repair
piece's condition writes (§3.4), the articulation loop and the delivery of
the queued events.

## 2. Events: queued, delivered after the walk

### 2.1 Evidence

**BC queues events** (RE tier): an event is enqueued onto the
`TGEventManager`'s singly linked queue and a pump drains it later
(`docs/reference/engine/native-combat/damage-map-refresh.md:15,165`, from the
clean-room `TGEventFamily.md` §5; `event-emitter-gaps.md:496-503` relies on
the same FIFO). When the pump runs relative to the sim tick is not
reconstructed. Our `TGEventManager.AddEvent` dispatches synchronously
(`engine/appc/events.py:995`): that, not BC, is why the stage stops for
Python. R3 ("stop and resume, never batched") was chosen to keep our own
synchronous order bit-exact; it cites no BC source.

So queuing is closer to BC, not further from it. The delivery point is
**our design**.

### 2.2 Mechanism (our design)

The stage's events go into the combat effect queue
(`native/src/host/combat_effect_queue.h`, `engine/appc/effect_queue.py`),
the one queue the weapons, combat and damage kernels already use. New kinds,
**placed before `COND_WATCH`** in both enums (the queue classifies damage
kinds by `kind >= COND_WATCH` and subsystem subjects by `kind <= REPAIR_ADD`):

| Kind | Operands | Delivery (Python, after the walk) |
|---|---|---|
| `SHIELD_CROSS` | generator row, watcher index 0-6, old, new | that watcher's `_fire_crossed(old, new)` against the checks registered **at delivery** (as the weapon `WATCH` kind, ruling E3) |
| `BATTERY_CROSS` | plant row, 0 main / 1 backup, old, new | the same, on that battery watcher |
| `BREACH` | plant row | `plant._trigger_breach()` (targetable gate, `death_check.note_breach`); `_breach_fired` is already latched natively |
| `DECLOAK` | cloak row, was-cloaked flag | the dev log line, `contact_refresh.mark_dirty("cloak")`, and `ET_DECLOAK_COMPLETED` when it was cloaked. The state snap and clock reset are **native** now (§2.4) |
| `CLOAK_DONE` | cloak row, 1 cloaked / 0 decloaked | `_fire(ET_CLOAK_COMPLETED / ET_DECLOAK_COMPLETED)` (state already written natively, as today) |
| `REPAIR_CANNOT` | bay row, member row | `bay._fire_repair_event(ET_REPAIR_CANNOT_BE_COMPLETED, member)` |
| `REPAIR_DONE` | bay row, item row | `bay._queue.discard(item)`, then `ET_REPAIR_COMPLETED` |

**Delivery point:** `step_all` ends with a non-boundary flush
(`flush(boundary=False)`), after the articulation loop (§4). So the
handlers still run in the same tick, before weapons and combat, as they do
today. The repair piece's damage entries (condition writes) keep their
current timing: a non-boundary flush holds damage kinds to the tick boundary,
exactly as now. Order within the stage's own kinds is emission order, which
is the walk order: ship by ship, piece by piece, as today.

**Operand layouts:** each new kind gets an `OPERANDS` layout, so `_resolve`
reads the watcher index, main/backup code and flags as ints, not as row
handles.

**Gone objects (our design):** an entry is skipped and counted when its
subject row was freed, or its ship is gone, before delivery. That matches
today's outcome: a ship deleted by a handler mid-walk has its later pieces
skipped (`LOST_ROW`), so its later events never fire. Today
`effect_queue._drain` applies the ship-gone rule (`_subject_gone`) only to
the damage kinds (`kind >= COND_WATCH`); 3a extends it to the stage's kinds,
which is a third kind class in `effect_queue.py` and the C++ kind table.

### 2.3 What changes for scripts

**One behaviour change, deliberate.** A handler's change to a ship's power,
shields, cloak or repair queue no longer affects ships, or pieces, later in
the **same walk**. It lands for the rest of this tick (weapons, combat) and
for every piece from the next tick. Programme decision 9 (threaded weapons
roadmap) already accepts a one-tick lag for handler effects. The cases:

- **`REPAIR_CANNOT` handlers editing the bay's queue.** Today the walk
  re-reads the queue after the handler. After: the edit applies from the
  next tick. Stock handlers of this event do not edit the queue (to be
  confirmed in the plan's first task by reading every SDK `ET_REPAIR_*`
  handler).
- **Watcher crossings.** Today, with checks, `_update` fires the handlers
  **before** committing the new value, so a handler calling
  `GetWatchedVariable()` sees the old value. After: the value is committed
  natively during the walk, and a handler sees the new one. Stock SDK code
  reads `GetWatchedVariable()` only when a condition is set up
  (`ConditionSingleShieldBelow.py:122`, `ConditionSystemBelow.py:99`);
  handlers read `pEvent.GetFloat()`, which carries the new value either way.
  The weapon `WATCH` path already commits first.
- **A check added or removed between the crossing and its delivery** is
  judged as registered at delivery (ruling E3, as for weapons).
- **A check added by an earlier delivery in the same flush** (our design).
  A stage crossing (SHIELD_CROSS / BATTERY_CROSS) is queued only when the
  walk sees a crossing against the checks registered AT WALK TIME
  (`subsystem_step.cc`); unlike K0's WATCH (queued whenever checks exist,
  `k0_charging.cc`), a check that an earlier delivery adds to a watcher with
  no walk-time crossing does not see this tick's crossing. Before 3a the
  synchronous walk would have. Stock conditions read `GetWatchedVariable()`
  at setup, so they are unaffected.

### 2.4 What the walk no longer hands back

These exist only because a mid-walk handler might change what the rest of
the walk reads. With no mid-walk Python they are deleted (our design):

- **`SHIELD_WATCHER_TAIL`, `POWER_TAIL`**: the rest of a watcher loop handed
  to Python after a handler dropped the row or replaced a watcher.
- **`REPAIR_SET`**: one repair item handed to Python when the native
  condition chain cannot finish it (a class overriding the chain methods, a
  missing child or parent row, a condition watcher of a foreign type). No
  stock path reaches it (recon 2026-11-13: only base classes define the
  chain; the one test forces it with a `FloatRangeWatcher` subclass). Under
  the Appc contract (Mark, 2026-11-13: the original Appc is what we abide
  by; a Python override of an Appc method was never seen by BC's engine),
  such an item becomes a counted skip, `REPAIR_ITEM`, like `QUEUE_MEMBER`:
  passed over, the walk goes on.
- **`FORCE_DECLOAK`'s Python state change**: the native piece snaps
  `_cloak_state` to decloaked and resets `_transition_elapsed` itself
  (`CloakingSubsystem._force_decloak`'s two writes), then queues `DECLOAK`.
  `_force_decloak` stays as a Python method for its other callers, with its
  writes going through the owned fields (§3).

The existing skips (`NO_ROW`, `REF`, `SHIELD_UNREADY`, ...) are unchanged,
except three that Task 5 deleted: `LOST_ROW`, `BAY_GONE` and
`POST_BREACH_UNREADY`. They were reachable only when Python ran in the middle
of the walk and could free a row or change a piece; with no Python mid-walk
they cannot happen (controller ruling).

## 3. Fields: owned by C++

### 3.1 Which fields

Every field the write log writes today (`subsystem_step.h` THE WRITE LOG):

- **PoweredSubsystem** (every consumer): `_power_wanted`, `_power_received`,
  `_efficiency`, `_power_factor`.
- **ShieldSubsystem**: `_current_shields`, `_ramp_fraction`,
  `_charge_accum`, and the seven shield watchers' values.
- **PowerSubsystem**: `_available_power`, `_main_battery_power`,
  `_backup_battery_power`, `_main_conduit_current`,
  `_backup_conduit_current`, `_interval_elapsed`, `_power_dispensed`,
  `_power_wanted_total`, `_breach_fired`, and the two battery watchers'
  values.
- **CloakingSubsystem**: `_cloak_state`, `_transition_elapsed`,
  `_backup_reserve`.
- **RepairSubsystem**: `_cannot_complete_notified`.

Recon (2026-11-13): outside `subsystems.py` no engine module reads these
directly; seven are never read after construction; no save/load or copy
code touches them; nothing in `tools/`, `scripts/` or `mods/` names them.

### 3.2 How (our design)

A new descriptor, **`OwnedField`** (a `NativeField` kind, in
`native_combat.py`), for each field above:

- **Read** (`__get__`): the object has a row (`_nslot`): read the value from
  the C++ row through a new raw fast-call binding,
  `combat_get_scalar(h, fid)` (the read twin of `combat_push_scalar`, which
  costs ≈ 30 ns, SIG-198). No row: read `__dict__` (§3.3).
- **Write** (`__set__`): with a row, push only; nothing is stored in
  `__dict__`. Without, store in `__dict__`.
- **List fields** (`_current_shields`, `_ramp_fraction`) read back as a
  **tuple**, a fresh copy, like BC's getters. An in-place write
  (`sub._current_shields[i] = v`) then raises `TypeError` instead of
  silently changing nothing. In-place writers become explicit writes: a new
  per-index push for `SetCurrentShields`, `SetMaxShields` and
  `ApplyDamage`.
- **Watcher values:** an adopted watcher's `_value` (the watcher's
  `_watch_owner` set, `native_combat` adoption rules unchanged) reads from
  and writes to its owner's row; an unadopted one keeps its own `__dict__`.
  `GetWatchedVariable()` is unchanged on the outside.
- **`_cannot_complete_notified`** reads back as a frozenset of handles.

The write log, `subsystem_write_apply.{h,cc}` and the `SubsystemWrite`
plumbing are deleted. The identical-write skip goes with them.

### 3.3 Objects with no row (our design, deleted in 3e)

A row-less object is real today, not a ruled-out case: every subsystem is
built and initialised before it is registered, and `_drop` can still free a
row (programme §4 item 3; deleted in 3e). So:

- **Before registration**, values live in `__dict__`; registration's
  existing `_push_all` pushes them, then removes those keys from `__dict__`.
- **On `_drop`**, before the row is freed, its owned values are read back
  into `__dict__` (as `_hand_collision_state_to_python` does for
  collisions), so a dropped object keeps its last values.

Cost: one dict lookup (`_nslot`) per read. When 3e deletes `_drop`, the
drop half goes; the before-registration half stays unless registration
moves into construction.

### 3.4 The repair piece's condition writes (our design; owned in 3d)

The repair piece also writes item conditions through the damage chain's own
write log (`s.dmg.writes`, applied by the damage `WriteApplier` under
`dmg_fast_run` in `combat_subsys_next`, `host_bindings.cc` ~18684): plain
`_condition` / `_threshold_state` stores, condition-watcher values, quiet
setters and `passive_state.wake` hooks. Those fields are much-read state
(3d), so 3a does not own them. Instead the per-set native call applies the
session's damage writes **in one batch after the walk**, then appends their
queue entries (rule F5: an entry is queued only after its writes are
applied). No later piece of the walk reads them from Python (the walk reads
the mirror), so nothing in the walk depends on when they land in `__dict__`.
This is the one copy-back left in the stage after 3a; 3d removes it.

### 3.5 What reads these fields after

- The SDK-surface getters and setters (`GetMainBatteryPower`,
  `SetCurrentShields`, `IsCloaked`, ...) are unchanged in shape; they read
  through the descriptor.
- `DAUNTLESS_NATIVE_AUDIT=1`'s `audit_mirror` compares `__dict__` with the
  rows; for owned fields there is no second copy, so they leave the audit.
- `_resync` (`native_subsystems.py:432`, re-pushes after a failed walk)
  skips owned fields: C++ already holds them.

## 4. The driver after 3a

`step_all(dt)`:

1. Per ship set, **one native call** runs the whole walk for the set:
   shield, power, cloak and repair pieces for every ship, queuing events,
   logging skips, then applying the repair condition writes (§3.4). No
   records come back mid-walk.
2. Per ship set, **articulation**, in Python, for each rigged ship in roster
   order (`articulation.tick_ship`). Today it runs as the fifth piece of
   each ship, interleaved. Moving it after the walk is safe because none of
   the four native pieces reads part poses (to be confirmed in the plan's
   first task against `subsystem_step.cc`'s reads). Goes native in 3c.
3. **Once, after every set**: the non-boundary flush delivers the queued
   events (§2.2). One flush per stage, not per set, so no handler's change
   reaches a later ship in the same stage.

The `next()` record protocol, `RUN_PYTHON`, `EVENT` and the per-event Python
handlers in `native_subsystems.py` are deleted; the skip reporting stays.

## 5. Tests

- **Differential reference.** The phase 6 goldens and the subsystem scene
  helper (`tests/helpers/subsystems_scene.py`) compare per-tick state. The
  event timing change (§2.3) changes when handler effects appear, so any
  golden or scene expectation that depends on a mid-walk handler effect is
  re-recorded. **Ask Mark before re-recording any golden** (standing rule).
- **Two shared helpers read `__dict__`** (`subsystems_scene._fields`,
  `golden_fight.field`): switch to attribute reads.
- **38 test files** touch these fields; most set `_power_factor` to stage a
  scene, which still works through the descriptor. The three in-place list
  writes (`test_ai_sdk_scripts_differential.py:177`,
  `test_native_subsystems_scene.py:110-111`,
  `test_intelligent_circle_object_smoke.py:40`) become whole writes.
- **New tests:** each new queue kind delivers once, in walk order, after the
  walk; a handler's change does not reach a later ship in the same walk;
  an owned field reads back what C++ wrote with no `__dict__` entry; a
  pre-registration value survives registration; a dropped object keeps its
  last values; an in-place list write raises; `REPAIR_ITEM` skip counted.
- **Tree guard:** no `__dict__` access to an owned field name outside
  `native_combat.py` (parse, like the path guard).

## 6. Exit and verification

- Focused tests and tree guards pass; C++ `combat_` gtests pass.
- **Mark's live check:** shield-low crew lines (Brex, the engineer) on
  taking shield damage; power-below conditions (an AI ship's power falling,
  the engineer's battery lines); cloak and decloak completing, and a cloaked
  ship forced to decloak by losing power; repair teams finishing items, and
  "cannot be completed" on a destroyed system; a warp-core breach.
- One Release measurement at 128 ships, as the record (not a gate).
- Merge into `project/native-app-layer`; update the programme memory and the
  progress table.

## 7. Left to the builder

Task split and order; the binding names beyond `combat_get_scalar`; the
skip name for an unfinishable repair item; how `OwnedField` shares code
with `NativeField`.
