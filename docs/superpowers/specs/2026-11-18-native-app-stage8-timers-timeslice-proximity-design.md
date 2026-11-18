# Native App layer Stage 8 — native timers, TimeSlice, the proximity loop and the tick queues

**Status:** BUILT, 2026-11-18 (§11 Outcome): integrated with Stage 7 on
`ws/native-app-stage78` and the four oracles retired; not merged, not
live-checked. The golden A/B, the launch tiers, the perf capture and Mark's
live checks are owed. As designed, five branches, each in its own worktree:

- **8.0** (prelude), **8a** (timers), **8b** (TimeSlice) and **8d** (tick
  queues) branch off the Stage 7e tip (`ws/native-app-stage7e-row-tokens`,
  `a8d708976`); 8a, 8b and 8d start from the 8.0 tip.
- **8c** (proximity) branches off the **Stage 7d tip**, not 7e: 7d rewrites
  `engine/appc/sets.py`'s membership doors, and 8c adds epoch doors to the
  same file (`_SetDict`, the `_sets` setter, `GetProximityManager`). 7d keeps
  `_sets` and `_SetDict` (7d spec §2 "Kept", §7), so the doors 8c needs
  survive it.
- **8.end** integrates all of them on `ws/native-app-stage8` (off the 7d tip).

Recon: session scratchpad `s8/recon/r-8.md`. Its errors are listed in §10.
Programme: `2026-11-11-native-app-layer-programme-design.md` item 4, Stage 4
exit exception (a). Style and rules follow Stages 7a / 7e.

**Rulings (controller, 2026-11-18, binding):**
- **Scope.** 8a is timers. 8b is TimeSlice. 8c is proximity **P1** only:
  the epoch moves to C, doors bump it, and one native pass loop runs; P2
  (a native pair table) is deferred. 8d is **D2 only**: one native queue for
  alert levels, group changes and condition events, keeping their three
  drain orders. **D1 (the native effect-queue drain) is Stage 10, not 8.**
- **Timer quirks are kept like for like:**
  - insertion order;
  - a timer deleted mid-walk still fires;
  - Remove + Add is stepped at the old snapshot position;
  - missed periods collapse into one fire;
  - done is never reset;
  - duration is measured against absolute time;
  - an exception aborts the walk.
- **Pause and real time.** BC's real-time timers run on the wall clock; ours
  advance per sim tick and freeze under pause. This is a known gap,
  recorded (§7), with no change.
- **`TGTimer.__reduce__`:** not now; it comes with the save system.
- **Oracle policy, for each sub-stage: freeze → record → retire.**
  - A frozen copy and a seeded differential go first, green on today's
    code. The handlers mutate mid-walk, raises and GC-driven deletes
    included.
  - The oracle is recorded to vectors.
  - It is retired at the end of Stage 8.
- **Per sub-stage end:** a headless golden A/B and that sub-stage's own
  launch-tier tests. The stage-7 standing consent **does not cover Stage 8**:
  the controller asks Mark each time.

Labels: **SDK-forced**, **our design**, **platform**. Evidence:
*code-read*, *measured* (a SIG/C id), *derived*, *inferred*.

## 1. Why

**Cost now** (measured, SIG-248 tip runs C-639 / C-641, Release,
`combat_stress` 128 ships, ms a tick, run 1 / run 2; from the recon):

| Row | ms a tick |
|---|---|
| `gl.timers.game` | 0.020 / 0.024 |
| `gl.timers.real` | 0.000 |
| `gl.timeslice` | 0.018 / 0.018 |
| `gl.proximity` | 0.018 / 0.032 |
| the three boundary lists | three Python calls a tick (≈ µs, inferred) |

Together that is under 2% of `sim.gameloop` (1.63 / 2.32). **The payoff is
structural, not milliseconds:**

1. **Stage 4 exit exception (a) closes.** That exception is the Python walk
   over every SDK timer each tick, about one timer per AI ship: ≈ 280-300
   timers at 128 ships (derived from C-605's 138-144 `_advance` calls a tick
   at 64 ships).
2. **A quiet GameLoop tick enters no Python of ours in these four stages.**
   A quiet tick is one where no timer or process is due, no proximity pair
   is reported and the three queues are empty. Python then runs only for:
   - the SDK handlers these stages deliver into (SDK-forced);
   - the few per-delivery bodies of ours that stay Python (§3).
3. **The due tests become C++ over C++ state.** That is the precondition
   for a sim thread (the follow-up in §7).

**Today's shape** (code-read; the recon's §(a)-(d), verified):

| Piece | Data | Walk | Python of ours in a quiet tick |
|---|---|---|---|
| Timers | `TGTimerManager._timers` dict; fields in each `TGTimer.__dict__` | Python `tick` + `_advance` | the walk over every timer |
| TimeSlice | `_procs`, a weakref list; fields in each process's `__dict__` | Python `tick` + `_live` | `_live()` and the due test per process |
| Proximity | pair table built in Python; the pair test is native (`TransformStore.proximity_report`) | Python `evaluate` | `_levels` + `_key` per set, and the `evaluate` frame |
| Tick queues | three Python lists | three Python functions | three calls |

Event dispatch itself is already C: `AddEvent`, `ProcessEvent` and
`CallNextHandler` since Stage 4d (`native/src/host/event_bus.h`). There is no
general event queue; `AddEvent` dispatches synchronously.

## 2. What must not move

### 2.1 Shared (SDK-forced)

- **The stage order inside `GameLoop.tick`** (`engine/core/loop.py:49-99`):
  1. `timers.game`, then `timers.real`;
  2. `timeslice`, then `cloak`, then `ai`;
  3. alert levels, then group changes, then condition events;
  4. bridge characters, then crew speech;
  5. proximity.

  The profiler scopes stay around the calls.
- **Delivery is synchronous and in place.** A due timer is one
  `AddEvent(event)` at its turn in the walk; a due process is one
  `Update(delay)`. Nothing that is delivered directly today is queued for
  later. E1M2's ordering depends on how events and timers interleave.
- **Re-entrancy.** A handler may add, remove or re-arm timers, create or
  drop processes, register proximity checks or post queue entries. §2.2-2.5
  say what each walk does with that.
- **An exception propagates out of `GameLoop.tick`**
  (`tests/integration/test_gameloop_harness.py`, `test_loop_fail_bad_timer`).

### 2.2 Timers (8a): our design, but SDK-visible, kept like for like

- **T1. The SDK surface.**
  - `TGTimer_Create`;
  - `Set/GetTimerStart`, `Set/GetDelay`, `Set/GetDuration`,
    `Set/GetEvent`;
  - `AddTimer`, which returns the id (SDK `ConditionAttacked` keys on it);
  - `RemoveTimer(id)` (one SDK site, `ConditionTimer.py:73`);
  - `DeleteTimer(id)` (56 SDK sites);
  - `UtopiaModule.GetGameTime`, which is `g_kTimerManager.get_time()`
    looked up at call time.
- **T2. Identity.** The SDK keeps and reuses its `TGTimer`.
  `ConditionTimer.Activate` calls `RemoveTimer(id)`, then `SetTimerStart`,
  then `AddTimer`, all on the same object (SDK `ConditionTimer.py:62-76`,
  code-read).
- **T3. Insertion order.** Due timers fire in the dict's order:
  - an overwrite keeps its slot;
  - a pop followed by a re-add goes to the end.
- **T4. The snapshot.** The walk steps a snapshot taken at its start.
  - A timer added during the walk is not stepped until the next tick.
  - A timer **deleted** during the walk is still stepped, and **fires** if
    it is due.
  - A timer **re-armed** during the walk (Remove, SetTimerStart, Add) is
    stepped at its **old** position, with its **new** fields.
  - A timer that finishes is popped **by id**. If it was re-added, that pop
    removes the re-added entry.
- **T5. Due-ness is decided at the timer's turn.** Its fields are read when
  the walk reaches it, after earlier handlers have run.
- **T6. Collapse.** Several missed periods give **one** fire.
  - `while abs >= next_fire`: if `delay <= 0` the timer is done; otherwise
    `next_fire += delay`.
- **T7. Duration.** `duration > 0 and abs >= duration` means done. It is
  measured against the manager's **absolute** time, not the timer's start.
- **T8. Done is sticky.** Neither `AddTimer` nor `SetTimerStart` resets it,
  so a done timer that is re-added is silently dropped on its next step.
- **T9. An exception aborts the walk.** An exception from `AddEvent` stops
  it; the rest of the snapshot is not stepped this tick. A one-shot that
  raised stays in the table, done, and is popped silently next tick.
- **T10. `AddEvent` is looked up per fire.** It is
  `self._event_manager.AddEvent`, so an instance-patched `AddEvent` wins.
  Tests rely on this. Like for like; this is an attribute call, not a gate.
- **T11. Lifetime.** The snapshot holds every stepped timer until the walk
  ends, so a timer deleted mid-walk dies when the walk returns. The registry
  weakref callbacks keep their timing.
- **T12. The clocks.**
  - Time accumulates `+= delta` in IEEE double.
  - `tick(delta)` runs per manager, so a later time scale changes only the
    delta fed in.
  - `_time` stays settable. Its writers are `host_loop.reset_sdk_globals`,
    `tools/mission_harness.py`, `tests/conftest.py` and tests.
- **T11's order.** When a walk ends, its timers are released in the
  order the Python walk's locals went: the snapshot last entry to first,
  except the last timer stepped (its loop variable outlived the list),
  which goes last. SDK-visible through the finalisers, weakref callbacks
  and `__del__` of an event's destination chain dying with its timer, so
  kept like for like (8a.4; `test_timer_differential.py`'s release-order
  tests compare it unsorted, as the fuzz sorts a batch's `del` rows). On
  an abort the order is the same, but at once, not with the traceback
  (§3.1, platform).
- **Iterating `_timers` (our design, 8a.3).** `_timers` is a live view of
  the native table (§3.1). `iter(_timers)` walks a COPY of the ids taken
  when the iteration starts: a timer added or removed meanwhile does not
  disturb it, where a dict raised `RuntimeError` ("changed size during
  iteration"). No caller depends on the raise: `_reset_timers` and the
  differential copy the keys first anyway.

### 2.3 TimeSlice (8b)

**SDK-forced:**
- **S1.** A process registers itself at construction. BC's constructor
  registers; the SDK never calls `Add`.
- **S2. Weak hold.** Dropping the last reference unregisters the process
  (`ConditionFacingToward.py:100`). `PythonMethodProcess` holds its instance
  weakly, or strongly when the instance cannot be weakly referenced.
- **S3. `Update(dTimeAvailable)`** receives the delay. The delay is read at
  call time, and an `Update` override wins.
- **S4.** The priority bands NORMAL and LOW, lower int first.
- **S5. BC's measured rule:** a process is due when `t > next + 1e-6`.

**Our design, but SDK-visible, so like for like:**
- **S6. First sight.** The first tick that sees a process schedules it
  (`next = t + delay`) and skips it.
- **S7.** `t` is the game or real clock, chosen by the process's flag, read
  when the due list is collected.
- **S8. Order.** Due processes are **stable**-sorted by priority, read at
  collection. Ties keep registration order.
- **S9. Restamp.** After `Update`, the delay is read again:
  `delay > 0` gives `next = t + delay`, measured from this run, not the
  grid; otherwise `next = +inf`. A spent one-shot is never re-armed:
  `SetDelay` does not touch `next`.
- **S10.** A process that is `Remove`d or dropped during the tick **still
  runs** if it is in this tick's due list, which holds strong references. A
  process created during the tick is first seen next tick.
- **S11.** An `Update` exception aborts the rest of the tick and propagates.
  The raiser is not restamped, so it is due again next tick.
- **S12. The dedupe mark.** Each process holds one `(manager, epoch)` mark.
  - `Add` returns early only on an exact match.
  - `Remove` on **any** manager clears the mark.
  - `clear()` bumps the epoch, so a re-Add appends.
  - Duplicates in one manager are therefore possible.
  - `_next_fire` lives on the **process**, so it survives `Remove` / `clear`
    and a re-Add (code-read, `time_slice.py:171-190`).
- **S13. Removal also prunes.** `Remove` drops dead entries too, and
  `_live()` compacts the list.

### 2.4 Proximity (8c)

**SDK-forced** (`test_proximity_table.py` pins these against
`_reference_pass`):
- **P1. Order.** Every set in `_sets` order, then every registered check of
  that set in list order, then every watched entry in order. A handler's
  mid-pass changes are seen by later pairs in the same pass.
- **P2. Each check's protocol is unchanged.** Level-triggered firing,
  destination, the same-set gate and `_delete_me` all stay in Python
  `_evaluate_one`.

**Our design, kept:**
- **P3. The reported-row loop.**
  - Run row k.
  - If a handler may have run, re-report from k + 1.
  - If the epoch moved, finish from k "the old way"
    (`proximity_table._finish_old_way`).
  - `retrigger` patches the `want` byte in place, without a rebuild.
- **P4. `_ALWAYS` rows** run Python every tick. These are explicit anchors
  and objects that answer `GetWorldLocation` themselves.
- **P5. When the table is rebuilt.** Exactly when today's `_key` or epoch
  would trigger a rebuild, no more and no less.

### 2.5 Tick queues (8d)

**Our design, but SDK-visible** (BC drained its queue after the AI window),
so like for like (code-read):

- **Q1. Alert levels** (`ships.apply_pending_alert_levels`).
  - The batch is copied, then the list is cleared, then
    `ship.SetAlertLevel(level)` runs for each entry.
  - A level queued while those run waits for the next tick.
  - There is **no try**: an exception propagates, and the rest of the
    copied batch is lost.
- **Q2. Group changes** (`ObjectGroup.deliver_changes`).
  - One event per group. Groups are deduplicated by identity and kept in
    first-mark order.
  - The list is swapped before delivery, so a handler's own marks wait for
    the next tick.
  - Per group, `except Exception` logs through
    `App.g_kEventManager._log_broadcast_failure("ObjectGroup changed ->
    <type>", evt)`. Anything else propagates, and the rest of the swapped
    batch is lost.
- **Q3. Condition events** (`ai.deliver_condition_events`).
  - Delivered by popping the head until the list is empty, so an event
    queued during the drain goes out in the same call.
  - There is no dedupe.
  - `except Exception` goes to
    `dev_mode.log_swallowed("AI add activation event", e)`.
  - Anything else propagates, and the rest **stay queued**.
- **Q4. Two drain points.**
  - `GameLoop.tick` drains Q1, then Q2, then Q3.
  - **`effect_queue.boundary()`** drains Q3 alone, after its `flush()`
    (`effect_queue.py:540-544`). The recon missed this one.
- **Q5. Mission-swap clears.**
  - Alert levels are cleared in `host_loop.reset_sdk_globals`
    (~4465).
  - Groups and condition events are cleared at `host_loop` ~7801-7807.

## 3. Design (our design unless labelled)

### 3.0 8.0 prelude: the "delivery" native context

**Why it is needed.** Today the frames that timer and process deliveries
enter are attributed, by the Stage 4 exit check
(`tests/unit/test_stage4_exit_no_python_ship_pass.py` `_origin`), to the
`TGTimerManager.tick` and `TimeSliceProcessManager.tick` DRIVERS. Once the
walks are C there is no Python frame to attribute them to. An engine handler
they reach (an `actions.py` sequence step, say) would then count as a
"plain" grower.

**The change:**
- `nativectx` moves verbatim out of `host_bindings.cc` (~7197-7243) into
  `native/src/host/native_context.h`. No behaviour changes.
- It gains a third label, `kDelivery = "delivery"`.
- 8a and 8b push it (RAII `Scope`, popped on any exit) around each delivery
  their C walks make.
- The exit test's `_origin` maps a frame entered under `"delivery"`, with no
  SDK or driver frame between, to a DRIVERS pseudo-entry
  `("<native>", "delivery")`, may grow. Its reason: exception (c)'s family,
  one delivery per due timer or process, into handlers, not a walk over
  ships.

8.0 is S. It lands before the 8a / 8b / 8d worktrees fork, so the label is
one shared line, not three.

### 3.1 8a: timers

**The record.** `TimerRecord` is a non-GC C object held in
`TGTimer.__dict__` (the name is chosen in the task, e.g. `_trec`) and made
in `TGTimer.__init__`. It holds `start`, `delay`, `duration`, `next_fire`
(doubles) and `done` (a bool).
- **The 7e pattern, reused:**
  - a non-GC token whose lifetime is the `__dict__`'s;
  - no `weakref.finalize`;
  - no `tp_new`;
  - not picklable.
- **What is NOT reused, the mirror row and its row object table, and why:**
  - `mirror.h`'s 3-bit kind field is full (8 kinds; "a ninth kind needs a
    wider kind field");
  - no kernel and no off-GIL code reads timer state, so a free needs no
    deferral to the drain;
  - the manager holds its timers itself, so no handle → object lookup is
    needed.
- **The event stays a Python field** (`__dict__['_event']`, GC-visible).
  The cycle TGTimer → event → destination wrapper → SDK condition →
  `pTimer` must stay visible to the collector. A non-GC record owning the
  event would leak every such cycle (recon error, §10).

**The SDK methods are C method descriptors.** They are fixed-function
entries (`method_getters.cc` `kFixed`, `c_getters` table) over the record:
- `SetTimerStart` sets `start` and `next_fire`.
- The setters take a **real number**, one rule shared with the `_time`
  setter and `tick(delta)` (`PyFloat_AsDouble`: `__float__`, else
  `__index__`; so a float, int, bool, `Decimal` or `Fraction`). Anything
  else raises `TypeError` at once, a `str` or `bytes` included, numeric or
  not: nothing is parsed. Today the setters stored any object and the walk
  raised later (our design; 8a.4 made the three agree, 8a.3 review M2,
  after 8a.3's `PyNumber_Float` setters parsed `"1.5"` and raised
  `ValueError` for `"abc"`). Every SDK call passes a number (grep: each
  `SetTimerStart` / `SetDelay` / `SetDuration` on a timer).
- The getters return floats; today they returned whatever object was set.
  The SDK never calls `GetTimerStart`, `GetDelay` or `GetDuration` (grep:
  only `App.py`'s bindings), so this is SDK-invisible.
- `Set/GetEvent` stay Python: they are off the tick path.

**Other `TGTimer` names:**
- `_start`, `_delay`, `_duration`, `_next_fire` and `_done` become Python
  properties over the record, for tests only. No engine code reads them,
  and they are off the tick path.
- `_fire_pending` and `_advance` are deleted. `_fire_pending` becomes a
  walk-local; only `timers.py` read either (code-read).
- `TGTimer.__reduce_ex__` raises `TypeError`, which names the save-system
  follow-up. Otherwise a shallow copy would share one record.
- Today a TGTimer pickles as its `__dict__`, but nothing in production
  pickles one: `save_load.py` is JSON and there is no pickle path.

**The manager's table.** `TimerTable` is a GC-tracked C object with
`tp_traverse` / `tp_clear` over its entries, held at
`TGTimerManager.__dict__['_timer_table']` (the 4d `_event_tables`
precedent). It holds:
- `time`, a double;
- an insertion-ordered vector of `(obj_id, TGTimer strong)` with
  tombstones;
- a hash `obj_id → slot`. An overwrite keeps its slot; an erase followed by
  an add appends.

`_event_manager` stays a Python attribute.

**The manager's C methods** (fixed entries):
- **`AddTimer(timer)`** needs a `TimerRecord` (`TypeError` otherwise) and
  returns `GetObjID()`.
- **`RemoveTimer(timer | int)`.** An int (bool included, as `isinstance`)
  is the key; anything else is asked `GetObjID()`.
- **`DeleteTimer(key)`** follows dict-key semantics:
  - an int, or a float equal to one, matches;
  - `None` and any other hashable match nothing (a no-op);
  - an unhashable key raises `TypeError`.
- **`tick(delta)`.**
- **`get_time`** becomes a **fixed** C getter that reads the table. The
  slot getter would otherwise call a Python `_time` property behind every
  one of the 239 SDK `GetGameTime` sites. The `GetGameTime` global call is
  unchanged.
- **`_time`** becomes a Python property (get and set) over the table.

**`_timers`.** It becomes a **live** read view, a C type that is the table,
not a copy:
- `len`, `iter` (ids in order), `[]`, `get`, `keys` / `values` / `items`
  (as lists), `in`;
- **`clear()`, which clears the table**;
- any other mutation raises.

So the 26 `.clear()` sites under `tests/` (`conftest` ~1805 among them)
and the three in engine and tools (`host_loop._reset_timers`;
`mission_harness` ~982 and ~984) stay as they are, and none can silently
clear a copy.

**`tick(delta)` in C:**
1. `time += delta`.
2. **The snapshot.** A C array of `(obj_id, timer INCREF'd)`. It allocates
   no Python object, so no collection can run mid-copy. The `gc.disable()`
   guard is deleted (platform).
3. **For each entry, at its turn:**
   - Find the record in the timer's `__dict__`. If it is missing, raise and
     abort, as today's `AttributeError` would.
   - Advance it with bit-identical arithmetic: `>=`, `+=`, `<= 0`, `> 0`.
     There is no multiply, so no contraction is possible. The new TUs still
     join `DAUNTLESS_HOST_EXACT_FP_SOURCES`.
   - If it fired and `__dict__['_event']` is not None, call
     `getattr(manager.__dict__['_event_manager'], "AddEvent")(event)` under
     `"delivery"`.
   - On an exception, DECREF the rest of the snapshot and return NULL,
     leaving the state as it is.
   - Read `done` again **after** the delivery; if it is set, erase by
     `obj_id` (T4).
4. DECREF the snapshot (T11).

**Accepted platform difference.** On an exception the snapshot's references
go at once, not with the traceback. Nothing SDK-visible changes: the
differential clears the traceback before it compares registry state.

**The Python-free core.** `native/src/host/timer_table.{h,cc}`, in
`dauntless_host_core`, holds the ordered map, `advance()`, and the snapshot
walk as a template over a step callback. It is tested by `host_tests`
gtests.

**`_reset_timers(keep)`** stays Python, over the view plus `DeleteTimer`
(mission change, rare). It keeps today's rules: copy the keys first, and
skip a timer that is gone before its turn.

**The exit check.** `TGTimerManager.tick` leaves `DRIVERS`, and exception
(a) is closed. It does **not** go to `NATIVE_ENTRIES`: that table pins
Python bodies the probe traces, and a C body has none (recon error, §10).

**Deleted (Python):**
- in `TGTimer`: `_advance` and the setter and getter bodies;
- in `TGTimerManager`: `tick`, `AddTimer`, `RemoveTimer` and `DeleteTimer`;
- `_fire_pending`;
- the `gc` guard;
- the `get_time` slot-getter entry.

### 3.2 8b: TimeSlice

**The record.** `ProcessRecord` is a non-GC C object held in the process's
`__dict__`, made by `TimeSliceProcess.__init__` before its `Add`. It holds:
- **`priority`**, an int64 set with `int()` semantics. A value past int64
  raises; today ints were unbounded, but no SDK value comes near.
- **`delay`**, a double, with `float()` semantics.
- **`uses_game_time`**, 0 or 1, from `int(v)`.
- **`next_fire`**: NaN means unscheduled (today's `None`); +inf means a
  spent one-shot.
- **`mark`**: the manager's serial and its epoch (S12).

The record lives on the process, not in the manager's entry, because
`_next_fire` survives `Remove` / `clear` and a re-Add (S12; recon error,
§10).

**C method descriptors:**
- `Set/GetPriority`, `Set/GetDelay`, `Set/GetDelayUsesGameTime`;
- **`TimeSliceProcess.Update`**: a C no-op;
- **`PythonMethodProcess.Update`**: reads `_instance` and `_method_name`
  from `__dict__`. A weakref is dereferenced; anything else is used as is.
  If the instance is None or the name is empty it returns; otherwise it
  calls `getattr(instance, name)(dTimeAvailable)`.

`SetFunction`, `SetInstance`, `_set_instance` and `_resolve_instance` stay
Python (setup code, and `ai_teardown` ~253). `_priority`, `_delay`,
`_delay_uses_game_time` and `_next_fire` become properties for tests
(`_next_fire` reads None for NaN). The `_manager` attribute goes; nothing
reads it outside `Add` / `Remove`.

**The manager's table.** `ProcessTable` is GC-tracked. Each entry owns one
weakref with no callback, which is exactly today's `ref()` test, including
the case of an object already being deallocated. The table also holds a
`serial` and an `epoch`.

**C methods:**
- `Add`;
- `Remove`: rebuilds without the dead entries and the process, and clears
  its mark;
- `clear`: empties the table and does `epoch += 1`;
- `_live()`: compacts, then returns a new list;
- `count`;
- `tick(game_time, real_time)`.

**`tick` in C:**
1. Compact the dead entries. This allocates no Python object.
2. For each live entry in order:
   - choose `t` by the process's flag;
   - if `next_fire` is NaN, schedule it and skip;
   - if `t > next + 1e-6`, add it to the due list with a strong reference,
     its priority and `t`.
3. `std::stable_sort` the due list by the int64 priority.
4. For each due entry, under `"delivery"`, call
   `getattr(proc, "Update")(delay)`, with the delay read just before the
   call. On an exception, stop and return NULL; the raiser is not
   restamped.
5. Restamp, reading the delay after `Update`.
6. Every due process is held until `tick` returns, as the Python body's
   `due` list and `proc` local held them, and given back in the order
   CPython frees those locals: the list in reverse, then the last one
   reached (Task 8b.3, found by the differential).

**Platform:**
- On 3.11, the weakref is read with `PyWeakref_GetObject` plus an INCREF;
  on 3.13 with `PyWeakref_GetRef`. The 3.13+ path compiles against the
  3.13 and 3.14 headers but is never built or run here (the venv is 3.11).
- Today `_live()` allocates lists, so a collection can run during
  compaction; the C compaction allocates nothing. That is nondeterministic
  either way. The differential runs with automatic gc off (the 4d
  precedent), and also in a gc mode built so collection timing cannot move
  its trace (§4, "8b additions").
- The core's vectors are the only C++ that can throw (`std::bad_alloc`).
  Every manager method turns it into `MemoryError` and leaves every handle
  owned or given back. This binary links ThorVG, whose global
  `operator new` returns null instead of throwing, so the path is
  unreachable here and untested by execution (Task 8b.4).

**Accepted differences** (Tasks 8b.3 and 8b.4; none is reachable from the
SDK or the engine, checked against both):
- **A failed tick gives its due processes back when `tick` returns**
  (platform). The Python body's locals lived on in its frame until the
  traceback went, i.e. through the caller's `except` block. So inside that
  block, a process that ran and lost its other references is already freed,
  and a `count()` is one lower. GameLoop does not catch the exception, and
  nothing reads a manager inside such a handler.
- **`PythonMethodProcess.Update` reads `_instance` and `_method_name`
  directly** (our design, this section's wording): an overridden
  `_resolve_instance` is not called; `_method_name` is read once, where the
  Python body read it twice; a weakref is recognised by
  `PyWeakref_CheckRef`, not `isinstance` (which honours a `__class__`
  override). The SDK's names are class methods on plain classes.
- **`Remove` of an object with no record** (not a TimeSliceProcess) prunes
  the dead entries and returns. The Python body then set `proc._manager =
  None`: an AttributeError for an object that takes no attribute (an int),
  an attribute written on one that does. Only `ai_teardown` calls `Remove`,
  on live processes.
- **`tick` converts both clocks up front**: Python accepted a `None` clock
  that no process read. The engine passes floats (`engine/core/loop.py`).
- **The `Set*` methods are `METH_O`**, so they take no keyword argument.
  The SDK passes them positionally.
- **A shallow `copy.copy` of a process shares its record.** Nothing copies
  or pickles a process.
- **A collection inside `Add`'s weakref allocation** whose `__del__`
  clears the same manager: Python appended to the discarded list, C appends
  to the cleared table.

**The Python-free core.** `native/src/host/time_slice_table.{h,cc}`, plus
gtests.

**The exit check.** `TimeSliceProcessManager.tick` leaves `DRIVERS`.

### 3.3 8c: proximity, P1, on the 7d tip

**The epoch moves to C:** `_h.proximity_touch()` and
`_h.proximity_epoch()`. `proximity_table.touch()` calls it and drops
`_table`.

**Doors. Each one is a touch:**
- **(i)** every `_SetDict` write, on any owner: `__setitem__`,
  `__delitem__`, `pop`, `popitem`, `clear`, `update`, `setdefault` and
  `__ior__` (`sets.py` ~774-835); and the `SetManager._sets` setter;
- **(ii)** `SetClass.GetProximityManager`'s lazy creation (`sets.py`
  ~468-480);
- **(iii)** the `_proximity_checks` writes, and the check-list, radius and
  anchor changes. These already touch (`planet.py` ~414 / ~777 / ~820;
  `ai.py` ~1494-1801).

**The `len` part of `_key`** ("an append that skipped touch") has no
writer in `engine/`, `tools/` or `tests/` (grep). It becomes a test-only
audit inside the differential (§4), not a runtime check (no hidden
toggles).

**A manager swap.** `App.g_kSetManager` replaced by a new manager (a reset,
or a test) is not a `_SetDict` write. Today's `_key` catches it through the
set ids. The pass instead compares the `_set_dict` object the table was
built from with `App.g_kSetManager.__dict__['_set_dict']`: two dict lookups
in C, no frame. The recon missed this door.

**The build stays Python** (rare).
- `_levels` creates any missing manager, and only then is the epoch read
  and recorded. The build's own creations therefore do not invalidate the
  table it is building; otherwise it would rebuild every tick.
- It hands the four buffers, the row count, the set dict and that epoch to
  C (`_h.proximity_set_table(...)`).

**The pass** is one C entry, bound as `planet.evaluate_proximity_checks`
(so `loop.py`'s call line is unchanged). The Python callbacks it calls are
installed once.
1. If the table is stale, call the Python build.
2. Report from 0 through `dauntless::transform_store().proximity_report`
   directly on the buffers. The buffer protocol is taken per call, so
   `retrigger`'s in-place `want` patch is seen, and a resize is never
   locked out.
3. For each reported row, call `run(table, k)`, which is Python `_run`,
   unchanged.
4. If the epoch moved, call `finish(table, k)` (Python `_finish_old_way`)
   and return; otherwise re-report from k + 1.

A quiet tick is then one C call with no Python frame. A C counter,
`proximity_always_rows`, is added for the capture; inferred 0 in
`combat_stress`, not measured.

**Deleted:** the per-tick `_levels` / `_key` / `evaluate`. They are frozen
in the oracle.

**P2 stays deferred.** The pair table is still built in Python, and
`_evaluate_one`'s gates read Python state.

### 3.4 8d: the tick queues (D2)

**`TickQueues`**, in `native/src/host/tick_queues.{h,cc}`, holds three
lists of owned references:
- alerts: `(ship, level int)`;
- groups: deduplicated by identity, in first-mark order;
- conditions: events, no dedupe.

**Posts:**
- `_h.tickq_post_alert(ship, level)`, from `ships.py` ~1300. The
  `int(event.GetInt())` stays in Python.
- `_h.tickq_post_group(group)`, from the last lines of
  `ObjectGroup._mark_changed`.
- `_h.tickq_post_condition(evt)`, from
  `ConditionEventCreator.ConditionChanged`.

**`_h.tickq_drain()`** is called by `GameLoop`. With all three lists empty
it returns without running any Python. Otherwise:
1. **Alerts.** Take the batch, then call `ship.SetAlertLevel(level)` for
   each, as an attribute call. On an exception, drop the rest of the batch
   and propagate (Q1).
2. **Groups.** Take the batch. For each group, call the Python body
   `ObjectGroup._post_changed(group)`: today's event build, `AddEvent` and
   `except Exception` log. If anything escapes it, drop the rest of the
   batch and propagate (Q2).
3. **Conditions.** Pop the head and call
   `App.g_kEventManager.AddEvent(evt)`, looked up per event.
   - On an `Exception`, call the Python `ai._log_condition_event_failure(e)`
     (`dev_mode.log_swallowed`).
   - On anything else, propagate; the rest stay queued (Q3).

**The other calls:**
- `_h.tickq_drain_conditions()`, for `effect_queue.boundary()` (Q4);
- `_h.tickq_clear(kind)`, for the two reset sites (Q5);
- `_h.tickq_snapshot(kind)`, a copy, for tests.

**Deleted:**
- `_pending_alert_levels` and `apply_pending_alert_levels`;
- `ObjectGroup._changed` and `deliver_changes`;
- `_pending_condition_events` and `deliver_condition_events`.

**GC.** The lists hold strong references, as the module-level lists did.
They were GC roots before and are roots now, so nothing gains or loses
collectability.

**No native context (controller ruling, 8d.2 review I-1).** The drains push
no native context. The Python drains they replace were never Stage 4 exit
DRIVERS, so every engine frame under them was judged "plain" (a per-ship
grower) unless a driver sat above; pushing `"delivery"` would have moved
those frames into an allowance that may grow. `"delivery"` stays the timer
and process walks' (8a, 8b). `tests/unit/test_native_tick_queues_quiet.py`
pins that a drain's calls run with `native_context()` None.

**Lifetime differences from the Python bodies (8d.2; our design, accepted,
not SDK-observable):**
- On a raise, the dropped alert or group batch, or the popped condition
  event, is freed at once, not when the traceback dies.
- A group's ET_OBJECT_GROUP_CHANGED event dies when `_post_changed`
  returns, not when the drain returns.
- The last condition event is released inside the loop, before the
  emptiness re-check (Python kept it until the function returned). A
  finaliser on it that posts a condition therefore has that condition
  delivered in the same drain, where Python left it for the next one. Not
  reachable today: a creator keeps its event, engine events have no
  `__del__`, and the SDK's `__del__`s are on condition scripts, which are
  never queued.

## 4. Oracles and differentials (freeze → record → retire)

**Each sub-stage's Task 1 runs before any native code:**
- **Freeze.** A verbatim copy of today's code, importing nothing it
  replaces:
  - `tests/helpers/timer_oracle.py`: `TGTimer` and `TGTimerManager`
    (`timers.py:9-121`), and `_reset_timers`.
  - `tests/helpers/time_slice_oracle.py`: `time_slice.py:30-220`.
  - `tests/helpers/proximity_pass_oracle.py`: today's `evaluate`, `_levels`,
    `_key`, `_build`, `_run`, `_finish_old_way`, `touch`, `retrigger`, and
    `_reference_pass` (`test_proximity_table.py:41-47`). This is a NEW name:
    the existing `proximity_oracle.py` is the candidate-query oracle.
  - `tests/helpers/tick_queue_oracle.py`: the three drain functions, their
    appends, and the boundary drain.
- **A seeded differential**, `tests/helpers/<piece>_diff.py`, in
  `event_bus_diff.py`'s style:
  - objects named by creation order, never by `id()`;
  - automatic gc off, so `gc.collect()` runs only where the script says;
  - handler actions drawn from the seed's one RNG.

  **Compared:** the delivery trace `(tick, manager, timer / process / check
  label, event type, destination label)` and, after every op, the end
  state: ids in order, record fields and the clocks.

**The ops, all run inside handlers too:**
- **8a:**
  - add, overwrite, Remove, Delete, re-add;
  - `SetTimerStart` / `SetDelay` / `SetDuration` / `SetEvent`;
  - a re-arm of a later timer;
  - the same timer in both managers;
  - a raise;
  - a GC-driven `DeleteTimer` (the `_GCDeleter` pattern, `test_timers.py`);
  - `_reset_timers(keep)`;
  - `_time` writes.
- **8b:**
  - create, drop, `Remove`, `clear` and re-Add;
  - two managers;
  - `SetDelay` / `SetPriority` / `SetDelayUsesGameTime` inside `Update`;
  - a `PythonMethodProcess` whose owner dies;
  - a raise.
- **8c:**
  - set create and delete, a `_sets` swap, a manager swap, the first
    `GetProximityManager`;
  - check add and remove, a radius or anchor change, a re-arm;
  - `forget_deleted`;
  - a raise.

  The frozen `_key` runs beside **every** pass and fails on any
  disagreement with the epoch.
- **8d:**
  - posts from inside every kind's handlers;
  - raises of `Exception` and of `BaseException`;
  - a boundary drain in the middle of a tick;
  - clears.

**Green on today's code first.** The live side (today's Python) must equal
the oracle. Then planted mutations must each fail the differential, applied
by backup and restore by copy:
- **8a:**
  - a deleted timer skipped;
  - walk in due-time order;
  - `AddTimer` resets done;
  - duration measured from start.
- **8b:**
  - an unstable sort;
  - a restamp from the grid;
  - a removed process skipped.
- **8c:**
  - a door's touch deleted;
  - finish-old-way from k + 1.
- **8d:**
  - groups not swapped first;
  - conditions drained once instead of to empty.

**Seeds:** about 1,000-2,000 × 200 ops each, sized in Task 1 to run in a
few seconds.

**8b additions (Task 8b.1 and its review; our design):**
- **A gc mode.** Automatic gc is on at a low threshold, so cyclic garbage
  dies wherever a collection lands. Whatever the run drops is "forgotten"
  at the drop, so the trace does not depend on when a collection runs; a
  control test checks one trace with gc off and at three thresholds. This
  stays exact after the C table, whose compaction allocates nothing
  (§3.2 "Platform").
- **Refcount rows.** After every op, each held process and owner's
  `sys.getrefcount` is recorded relative to a per-run baseline and
  compared with the oracle. This turns a missing INCREF, an extra
  reference or a +1 leak into a diff at the op that made it.
- **Lifetime rows.** A closing row lists what is still alive after the
  run drops everything, the run's managers `A` and `B` included.
- **After the port, run the differential once under
  `PYTHONMALLOC=debug`.** An over-DECREF that frees a process the run still
  holds is a use-after-free; only the debug allocator makes it
  deterministic.

**Record**, in each sub-stage's last task:
- `tests/fixtures/{timer,time_slice,proximity_pass,tick_queue}_vectors.json`
  (7d's convention; the recon's `tests/vectors/` does not exist);
- objects appear by label;
- the file is generated by the differential's `--record`, never
  hand-edited, and guarded by a drift test;
- the vectors must be shown to catch the planted mutations.
- **8a (controller ruling, 8a.4 review):** the timer vectors are
  `tests/fixtures/timer_vectors.json.gz`, not `.json`: gzipped with mtime 0
  and no file name, so a re-recording is byte-identical and the drift test
  compares bytes (about 0.1 MB, against 2.0 MB as plain JSON).
- The 8a `gc_auto` vectors depend on when CPython's collector runs at
  `gc.set_threshold(1, 1, 1)`: re-record them on a Python change (while the
  oracle exists); after 8.end the replay is their only pin.
- 8b (Task 8b.4): `tests/fixtures/time_slice_vectors.json.gz`, gzipped
  (the controller's ruling for large vector files, as 7c's; 128 KB, 2.9 MB
  of JSON): every named case plus coverage-chosen seeds in both modes and
  four pinned seeds that showed port mutations the coverage picks miss
  (`time_slice_diff.VECTOR_PINNED_SEEDS`). A spent one-shot's `inf` is
  stored as `{"float": "inf"}`. The drift test compares the decompressed
  text, so a different zlib cannot fail it.

**Retire at 8.end.** The four oracles are deleted, and the differentials
replay the vectors. **Done (8.end.1, §11):** the drift tests and every
oracle-vs-live arm went with them; the vectors cannot be re-recorded.

## 5. Rejected

- **A due-time heap for timers.** It breaks T3-T5. An O(n) C++ walk over
  about 300 records costs about 1-2 µs (inferred).
- **Timers or processes as mirror rows.** The kind field is full, and there
  is no kernel reader (§3.1).
- **A non-GC record that owns the event.** It would leak cycles (§3.1).
- **Token liveness instead of weakrefs for processes.** A collection clears
  weakrefs before it tears down the `__dict__`, so the tick could see a
  cycle member as alive after its weakrefs were dead.
- **A C walk over Python-owned `__dict__` floats, with no record.** It
  boxes a float on every restamp, and it leaves the state Python-owned
  (programme §3.1).
- **A `_timers` view that raises on `clear()`.** It would mean 29 sites to
  migrate for no safety gain once `clear()` acts on the table itself.
- **`_clear_except` on the timer table.** `_reset_timers` is rare and stays
  Python.
- **P2 and D1 in Stage 8** (ruled).
- **The `"delivery"` native context for the tick-queue drains** (8d.2
  review I-1, ruled): it would widen the Stage 4 exit allowance to frames
  that were "plain" before (§3.4).

## 6. Risks

1. **The exit check's attribution.** Covered by 8.0's `"delivery"` label.
   The launched exit run at each sub-stage end confirms it.
   **Ruling (controller, 8c.3; as for 8d): the proximity pass pushes NO
   native context.** The old Python pass (`proximity_table.evaluate`) was
   not a DRIVER, so its reported-row frames counted as "plain" and were
   judged as per-ship growers. The C pass keeps exactly that: its build,
   run and finish callbacks run with no context, and `"delivery"` stays
   reserved for 8a / 8b, whose Python walks were DRIVERS.
2. **A missed proximity door.** It would give a stale table, so a missed or
   an extra fire. Mitigation: the frozen `_key` runs beside every pass in
   the differential, and the door seeds.
3. **Golden scenes rarely hit the quirks** (T4, T8, S10-S12). A zero golden
   diff is weak evidence for them; the differential seeds carry them.
4. **Test churn.**
   - `test_timers.py` patches `t._advance` per instance (~230); it moves
     onto the differential.
   - `test_time_slice.py` counts `_procs` (~269).
   - 9 test files read the three queue lists.
5. **A test that sets `App.g_kSetManager` to an object with no
   `_set_dict`** makes 8c's pass raise `TypeError`. 8c Task 1 greps for this
   and converts any such test to a `SetManager`.
6. **Merges.** The branches touch only registration lines in common (§9).
   7b / 7c / 7d may touch the same files.

## 7. Known gaps and out of scope

- **Pause and real time (ruled).** BC's real-time timers run on the wall
  clock and are unscaled (Q3). Ours advance by `TICK_DELTA` per sim tick
  and freeze under pause. No time scale exists anywhere.
  - Related, code-read: `UtopiaModule.GetRealTime` is not implemented. It
    is a generated `_NamedStub` method (`App.py` `_named_stub_method`);
    the SDK calls it in `bridgeeffects.py:248`, `mainmenu.py:6210` and
    `MissionShared.py:282`.
  - Not Stage 8. Check `docs/stub_heatmap.md` before acting on it.
- **Save.** After 8a, `TGTimer` and the processes refuse pickling. The save
  system must carry:
  - the record's fields;
  - each manager's membership and order.

  The SDK constrains it: `ConditionTimer.__getstate__` copies `pTimer`;
  `ConditionInLineOfSight.__setstate__` recreates its timer;
  `ConditionFacingToward` stores only `pTimerProcess is not None`.
- **D1 (the native effect drain) is Stage 10**, together with the
  per-kind bodies.
- **P2 (the native pair table)** comes later, with Stage 12 or "No
  mirrors".
- **Threading follow-up.** A sim thread could precompute the due
  candidates at walk start. Exactness would then need:
  - re-evaluation at each timer's turn, with setters marking the record
    dirty;
  - taking in entries a setter makes due mid-walk.

  Deliveries stay on the main thread.
- **Owed:** a live-process count (`g_kAIManager.count()`) in the next
  census capture.
- **Unknown:** whether BC has the timer quirks. stbc-reference was
  unreachable during the recon; an oracle probe could settle it later.

## 8. Verification

**Per task (non-launch):**
- the focused test files the plan names, plus the tree guards:
  `tests/docs/test_doc_consistency.py`, `test_path_indirection.py`,
  `test_install_write_guard.py`, `test_gate_tiers.py`;
- `test_c_getters.py` whenever a `c_getters` table changes;
- `host_tests` gtests for the cores.

**Pins for "no Python of ours in a quiet tick"** (non-launch, one per
sub-stage):
- `test_native_timer_walk_quiet.py`;
- `test_native_time_slice_quiet.py`;
- `test_native_proximity_pass_quiet.py`;
- `test_native_tick_queues_quiet.py`.

Each traces engine frames during a quiet call of its stage, in the style of
`test_ai_walk_nothing_due_no_python.py`, and expects zero.

**Per sub-stage end** (the controller; Mark's consent each time):
- the headless golden A/B against the sub-stage's base, expected identical;
- the sub-stage's launch-tier list (the plan).

A moved scene stops and goes to Mark.

**8.end** (the controller; Mark):
- the integrated golden A/B against the 7d tip;
- the union of the launch lists;
- a Release perf capture against SIG-248's rows, giving a new SIG:
  - `gl.timers.game`, `gl.timeslice` and `gl.proximity` should approach 0;
  - `sim.gameloop` must not get worse;
  - the counter `proximity_always_rows`;
- Mark's live checks:
  - E1M1: the skip-intro sequence, Graff's greeting, and Dock (timers and
    level-triggered proximity);
  - E1M2: Haven and the cutscene's real-time timers;
  - a Quick Battle: ConditionAttacked forgiveness, End / Restart, and late
    arrivals;
  - a warp tunnel;
  - the bridge PowerDisplay refresh and Helm's collision alert (TimeSlice
    LOW).

## 9. Parallel worktrees and shared lines

| Worktree | Base | Runs in parallel with |
|---|---|---|
| 8.0 | 7e tip | nothing (it is S; the others fork from it) |
| A = 8a | 8.0 tip | B, D, C |
| B = 8b | 8.0 tip | A, D, C |
| D = 8d | 8.0 tip | A, B, C |
| C = 8c | 7d tip (once 7d is built) | A, B, D |
| 8.end | 7d tip + 8.0 + A, B, C, D | serial |

**Each sub-stage puts its code in new files.** The only shared lines are
registrations:

| File | 8a | 8b | 8c | 8d |
|---|---|---|---|---|
| `native/src/host/CMakeLists.txt` | `timer_table.cc` in `dauntless_host_core`; `timer_bindings.cc` in `HOST_BINDINGS_SOURCES` and `DAUNTLESS_HOST_EXACT_FP_SOURCES` | the same for `time_slice_table.cc` and `time_slice_bindings.cc` | `proximity_pass.cc` in both lists | `tick_queues.cc` in both lists |
| `native/tests/host/CMakeLists.txt` | `timer_table_test.cc` | `time_slice_table_test.cc` | `proximity_pass_core_test.cc` | — |
| `native/src/host/host_bindings.cc` module init | one `timers::install(m)` | one `timeslice::install(m)` | one `proxpass::install(m)` | one `tickq::install(m)` |
| `native/src/host/method_getters.cc` `kFixed` | a timer block | a TimeSlice block | — | — |
| `engine/appc/c_getters.py` | `_timers()` + one aggregator line | `_time_slice()` + one line | — | — |
| `engine/core/loop.py` | — | — | — | three calls → one |
| `tests/unit/test_stage4_exit_no_python_ship_pass.py` | delete the timer DRIVER | delete the TimeSlice DRIVER | — | — |
| `tests/conftest.py` | — | — | `proximity_table.reset` (if needed) | the queue clears |

**8.0 owns** `native_context.h`, the `host_bindings.cc` move and the exit
test's `_origin`. Docs (this spec's Outcome, the programme's item 4 and
exception (a), CLAUDE.md if a row needs it) are written once, at 8.end.
**The golden A/B, the launch tiers and the perf capture run serially**: the
machine is shared and used for perf.

## 10. Recon corrections

1. **The exit test.** "`TGTimerManager.tick` from `DRIVERS` to
   `NATIVE_ENTRIES`" cannot work. `NATIVE_ENTRIES` asserts that a traced
   Python body ran at least once a tick and stayed flat, and a C body is
   never traced. The right change is to drop it from `DRIVERS` and add the
   `"delivery"` attribution (§3.0).
2. **The timer record.** "A non-GC token … holds … an owned `event`
   (`PyObject*`)" would hide the TGTimer → event → … → `pTimer` cycle from
   the collector, a leak. The event stays in `__dict__`.
3. **TimeSlice.** Putting `next_fire` and the priority in the **table
   entry** loses them across `Remove` / `clear` + re-Add, and today they
   live on the process (S12). The `(manager, epoch)` mark is per process and
   is cleared by `Remove` on any manager.
4. **D2.** It missed the second drain point: `effect_queue.boundary()`
   drains the condition events after its flush (`effect_queue.py:540-544`).
   It also missed the three lists' different exception rules (Q1-Q3) and the
   reset sites (`host_loop` ~4465, ~7801-7807).
5. **8c doors.**
   - It missed the `App.g_kSetManager` swap, which today's `_key` catches
     through the set ids.
   - It missed that lazy manager creation **during the build** must not
     invalidate the table it is building.
6. **The vector path.** `tests/vectors/stage8_*.json` does not exist. The
   precedent is `tests/fixtures/<name>_vectors.json` (7d §6.2).
7. **FP.** `-ffp-contract=off` "for that TU" adds nothing: the walks only
   add and compare. The host already has
   `DAUNTLESS_HOST_EXACT_FP_SOURCES`; the new TUs join it.
8. **`_timers`.** There are 26 `.clear()` sites in tests (not "about 22
   files read"), plus three in engine and tools. A live view whose `clear()`
   clears the table removes that churn. `_clear_except` is unnecessary.
9. **Launch tier.** Two tests the recon lists as timer evidence launch:
   - `tests/integration/test_gameloop_harness.py` runs SDK missions through
     `tools/gameloop_harness`;
   - `tests/unit/test_time_slice_owner_lifetime.py`
     `::test_sdk_power_display_one_refresh_process_per_load` calls
     `headless_mission.load` (~196).

   Neither is a focused run.
10. **`get_time`.** Left as a slot getter over a `_time` property, it would
    put a Python frame behind every SDK `GetGameTime`. It must become a
    fixed getter (§3.1).

Verified as the recon stated (code-read): `timers.py:9-125`,
`loop.py:49-99`, `time_slice.py:30-224`, `proximity_table.py:1-236`,
`planet.py` ~393-415, ~771-837, `sets.py` ~468-480, ~774-855,
`ships.py:2330-2339`, `objects.py:1300-1341`, `ai.py:1338-1369`,
`c_getters.py:102,112`, `host_loop.py:4445-4447, 4609-4640`,
`mission_harness.py:981-984`, `conftest.py:1800-1822`,
`ai_teardown.py:253-256`, and the exit test's `DRIVERS` (~105-131).

## 11. Outcome

**Built (2026-11-18), integrated on `ws/native-app-stage78`** with Stage 7
(7b, 7e, 7d; 7c is merged afterwards), in the order 7d, 8.0 + 8a, 8b, 8d,
8c. Not merged into a release line, not live-checked.

- **8.0** (prelude): the `"delivery"` native context
  (`native/src/host/native_context.h`), pushed by the timer and TimeSlice
  delivery loops, and the exit check's `("<native>", "delivery")` driver.
- **8a** (timers): a TGTimer's numbers in a native record, each manager's
  timers in a native table, stepped by a C walk
  (`native/src/host/timer_{table,bindings}.{h,cc}`); every T1-T12 quirk kept
  like for like; `TGTimerManager.tick` and `get_time` are C fixed getters
  (`c_getters._timers()`).
- **8b** (TimeSlice): `ProcessRecord` / `ProcessTable` and the C tick
  (`native/src/host/time_slice_{table,bindings}.{h,cc}`), S1-S13 kept.
- **8c** (proximity, P1): the epoch in C, every set door touches, one C
  pass loop (`native/src/host/proximity_pass{,_core}.{h,cc}`); Python runs
  only the build and the reported rows. P2 deferred.
- **8d** (tick queues, D2): one native `TickQueues` for alert levels,
  group changes and condition events, their three drain orders kept
  (`native/src/host/tick_queues.{h,cc}`); `GameLoop.tick` makes one
  `_h.tickq_drain` call.

**Programme item 4, exception (a): closed.** `TGTimerManager.tick` and
`TimeSliceProcessManager.tick` left the exit check's `DRIVERS`: both walks
are C, and their deliveries are exception (c)'s family under `"delivery"`.
The proximity pass and the tick queues push NO native context (rulings in
§3.3, §3.4 and §6): their callbacks' engine frames stay judged "plain", as
under the Python passes they replaced. The launched exit run is owed.

**The oracles are retired (8.end.1).** `tests/helpers/{timer,time_slice,
proximity_pass,tick_queue}_oracle.py` are deleted, with their drift tests,
body-text checks and every oracle-vs-live arm. The live engine replays the
recorded vectors (`tests/fixtures/{timer,time_slice,proximity_pass}_vectors
.json.gz`, `tick_queue_vectors.json`), which cannot be re-recorded. Kept,
on the live side alone: every vector replay, the quiet-tick pins, the
directed tests (the timer release orders, now literal; the tick queues'
named rules, each the oracle's answer spelt out), the fuzzers' determinism,
coverage and lifetime checks, the gc-timing controls, and the proximity
audit with its planted controls. The audit keeps the frozen pass's `_key`
as its own test-only key (`proximity_pass_diff._audit_key`, §3.3) and
compares a reused table with the one the live `_build` makes now; the
`reference` pass is `tests/unit/test_proximity_table.py`'s
`_reference_pass`.

**Owed (the controller; Mark):** the integrated golden A/B against the 7d
tip; the union of the four launch lists; a Release perf capture of
`combat_stress` at 128 ships (a new SIG against SIG-248's rows); Mark's
live checks (§8); the merge gate only when Mark says to merge.

**8c amendment to §2.4 P5 (controller ruling on the 8c.2 review, L1;
recorded at 8c.3).** P5's "exactly when today's `_key` or epoch would
trigger a rebuild, no more and no less" overstates what live does. Live
rebuilds **never less often, and more often only on a door that changed
nothing the frozen key could see**, by design (§3.3):
- a write on any owner (a non-current manager's `_SetDict`, a new
  `SetManager()`);
- a no-op write (`pop("absent", None)`, `m._sets = m._sets`);
- a swap to a manager holding identical sets in the same order;
- after a mid-pass set door, the rest of that pass runs the old way
  (`_finish_old_way`) where the frozen pass carried on from its table.

None of these moves an SDK-visible row: the differential compares live with
`touching` (the frozen oracle whose set doors touch) row for row, and with
the frozen oracle on the SDK rows (`tests/unit/
test_proximity_pass_differential.py`). The one exception is designed: a raw
`_proximity_manager` write mid-pass (no engine writer) now fires as the old
pass did, where the frozen table missed it (`pm_raw_swap_with_check_mid_pass`,
`frozen_stale`).

**8c ruling on the exit check's attribution (controller, 8c.3; §6 risk 1).**
The C proximity pass pushes no native context around its callbacks: a frame
it enters with no SDK or driver frame above stays "plain" in
`tests/unit/test_stage4_exit_no_python_ship_pass.py`, as under the old
Python pass, which was not a DRIVER. `"delivery"` is the timers' and
TimeSlice's only. Pinned by `tests/unit/test_native_proximity_pass_quiet.py`
(`native_context()` is None in the build, run and finish).

**8c vectors (Task 8c.4; our design).** `tests/fixtures/proximity_pass_vectors.json.gz`
(gzipped by controller ruling: over ~200 KB; mtime 0, no stored name, OS
byte 0xff) holds the ORACLE side: 32 fuzz seeds and 8 gc-mode seeds through
`touching` (what live equals row for row), 16 `ref_safe` seeds as the old
pass's SDK rows, and every non-planted named case. Each `state` row is a
delta against the previous one, and its body locations (the generator's
input; the pass never writes one) are compared as one crc32 digest instead
of raw floats, which were three quarters of the file. Replay:
`tests/unit/test_proximity_pass_vectors.py` (live against the vectors);
its drift test (re-recording the oracle gives the committed bytes) goes
with the oracle at 8.end. The 30 planted mutations of 8c.1-8c.4, mapped
onto today's code: 26 fail the replay; the 4 no trace can show fail a named
directed test (`test_native_proximity_pass_quiet.py`): the Python `_table`
kept after a check door (`test_a_check_door_releases_both_holds_of_the_table`),
a native context pushed (`test_reported_rows_run_through_the_installed_callables`),
`proximity_always_rows` not counted (`test_always_rows_are_counted`) and no
release at interpreter exit (`test_the_held_table_is_released_at_interpreter_exit`,
the 8c.3 review L1 fix: an atexit hook releases C's held table and
callables while the interpreter is alive).
