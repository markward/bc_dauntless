# Native App layer Stage 9+10 — AI edges and construction, death and lifetime, combat presentation native

**Status:** APPROVED in advance by Mark (2026-11-18); in progress 2026-11-19. One branch for the whole stage,
off `release/0.4` at `1127a7a2d` (stages 0-8 merged: configure-first, row
tokens and the native row object table, C++-owned config / control / AI
fields with C reads, native set doors, native timers / TimeSlice /
proximity / tick queues; the AI walk, set door, timer, TimeSlice, proximity
and tick-queue oracles are retired and their recorded vectors in
`tests/fixtures/*_vectors*` are the contracts).

Recons (session scratchpad): `s9/recon/r-9.md` (AI edges and construction),
`s10/recon/r-10.md` (presentation, death, lifetime). Both were written
against older tips; every claim this spec relies on was re-read at
`1127a7a2d`. What turned out wrong is in §15.

Programme: `2026-11-11-native-app-layer-programme-design.md` items 5 and 6
(exception (b)'s remaining per-event entries; the long tail), and the
Stage 8 spec's §7 ("D1 is Stage 10"). Patterns: 7c (vector contract), 8a
(C walk over a native table, in-place Python callouts, exact-FP list,
gzipped vectors).

Labels: **SDK-forced**, **our design**, **platform**. Evidence:
*code-read*, *measured* (SIG/C id or recon probe), *derived*, *inferred*.

## 0. Binding decisions (Mark, 2026-11-18)

1. Stages 9 and 10 are ONE stage, organised by tracks:
   - **A foundations:** new object-row fields (render instance id, deleted
     flag), the per-class row-init template, batched per-row registration
     binding the 7e `RowToken`;
   - **B AI tree:** native activation / focus / deactivation edges calling
     SDK hooks only where a class defines them; per-row tree construction;
     the EvalFunc memo verdict; root `US_DONE` and tree detach native;
   - **C death and lifetime:** the schedules kept IN PLACE in the tick
     (death runs before K1/K2, never a queue kind), together with the AI
     teardown on death;
   - **D effects:** the native effect-queue drain (nested-flush rule
     included); HIT_PRESENT native with Python callouts at their exact
     positions for gameplay-in-presentation (part severance,
     `hull_breakup.after_wear`); VFX tables and feeds; particle controllers
     as native records; the dead particle "tickables" deleted;
   - **E:** K2 resting contacts with no Python.
2. Debris chunks (old 10f) move to Stage 12.
3. **Presentation RNG P is re-sequenced** with a simple native RNG (not a
   bit-exact MT19937 port). Presentation checks compare STRUCTURE (which
   effects fire, their order, counts, parameter ranges), not draw-for-draw
   values. P's tests and the feed goldens are re-recorded ONCE. Gameplay
   draws (S1 `GetRandomNumber`, S2 module `random`) stay on Python's
   streams, order unchanged.
4. **Stage rules:** one branch; it MAY be broken between tasks (no dual
   Python/C++ scaffolding: delete the Python path, write the native one);
   at stage START record vectors and goldens for every area the stage
   changes; TWO internal checkpoints (headless golden A/B + vector replay,
   no Mark): after A+B, and after C; at stage END: golden A/B identical,
   every vector replays, launch tier, merge gate, Mark's live check.
   Reviews per track, not per task.
5. Carried rulings: the 7c AI walk vectors' logged `cond.SetActive` /
   `cond.SetInactive` lines are filtered by a fixed rule; an instance
   hook assigned after its class flag is decided is unsupported (the SDK
   never does it); RandomAI's draw and SelectTarget's first-visit init
   stay bridge ops; native id registries only if a census still shows
   their weakrefs; a moved golden or vector is diagnosed, then goes to
   Mark, never re-recorded without him (except decision 3's one P
   re-recording).
6. Launch-tier runs need Mark's consent (the controller asks); the launch
   list is the controller's.

## 1. Why

**Structural payoff (the point of the stage).** After it, the combat step
and its boundary, and the AI walk, enter Python only:
- to call SDK code (scripts, conditions, preprocessors, EvalFuncs on a memo
  miss, BuilderCreateN, death scripts, `Effects.*` recipes, sound pickers,
  event handlers);
- for a named per-EVENT body of ours that stays Python (§2.2).

No per-tick or per-frame Python list walk of ours remains in `cb.vfx`,
`cb.death`, `cb.damage_sys`, `cb.phasers`' rest presentation, `sim.effects`
and `cb.render_data`'s Python builders, and an AI edge on a node whose
instance defines no hook makes no Python call.

**Cost now** (measured unless marked):
- AI construction: one FedAttack build + activation = 169 rows (97 AiNode,
  67 Condition, 5 Object), 2,729 host calls; our Python ≈ 58.6% of the
  profiled build, SDK Python 8.1% (r-9 probes, Debug, noisy machine); our
  constructor + mutator glue ≈ 2.4 ms of a 4.8-9 ms Debug build (derived).
  SIG-243's 25-31 ms Release dips were several trees built in one tick.
- AI edges: per stock FedAttack ship the glue pin counts 10 calls of the
  empty `ArtificialIntelligence._on_activated`, 2 of
  `ConditionalAI._on_activated`, 9 `_memoisable_evalfunc`
  (`tests/unit/test_stage5a_glue_pin.py:121-126`, code-read).
- Presentation in steady state (SIG-248 C-639 / C-641, Release, 128 ships,
  ms a tick): `cb.vfx` 0.006, `cb.death` 0.005, `cb.damage_sys`
  0.007 / 0.008, `sim.effects` 0.020 / 0.030; `cb.phasers` minus
  `k2.compute` 0.050 / 0.058 (derived); `cb.render_data` 0.239 / 0.233 a
  frame (the Python builders' share is not measured).
- Death: **no capture has a death in it** (`death.ship` 0.000). The B2d
  death scene must be captured Release before track C to have a "before"
  (Task 0, with consent).

## 2. Scope

### 2.1 In

| Track | Item |
|---|---|
| A | Object row: `obj_iid`, `obj_deleted`, `obj_eligible`. AiNode / Condition rows: hook kinds, condition active bit, focus / activate method flags, `_script_instance` owned, `_done_event_fired` bit, the memo verdict pair. `_method_flag`. `init=` defaults; per-class row plans; `ai_node_init` / `condition_init`. |
| B | Activation edges (E1/E3), focus edges (E4), root `US_DONE` + `aitree_deactivate_tree` (E5), `_memoisable_evalfunc` in C, mutators as single calls (B2), `_activate_builder` in C (B4), native id registries only if the census shows them (B3). |
| C | Ship death schedule (throes, hulk, cascade blast walk, final barrage, hulk cap), `_mark_dead` sequenced natively with the AI teardown on death and a native lock scan, object lifetime, subsystem cascade, rock death countdown; the damage-system queues (warp-core breach wound, visible damage, internal blast). |
| D | Native P; native tables + feeds for hit VFX, shockwaves, warp-in flashes, explosion lights, camera shake; particle controller records + feed; tickables deleted; native effect drain (all its state); HIT_PRESENT native with callouts; `hull_wear`'s pending table native. |
| E | K2's unshielded resting contacts presented natively (sparks, rock flag, body anchor, hit-VFX append); `_k2_present_batch` / `_k2_present_rest` / `host_loop._phaser_contact` / `hit_feedback.beam_contact` deleted. |

### 2.2 Stays Python (per event)

| Body | Label | Why |
|---|---|---|
| SDK `GotFocus` / `LostFocus` / `Activate` / `Deactivate`, EvalFunc on a memo miss, `BuilderCreateN`, every condition / script ctor | SDK-forced | SDK code |
| `RandomAI` draw op; SelectTarget first-visit init op | ours (ruling 5) | S2 is a Python object shared with gameplay; the init's body is App surface that is Python (TGPythonInstanceWrapper, `SetTarget`) |
| `ShipClass.ClearAI` / `SetAI`, `fire_ai_done` | ours (App surface) | in-system warp end, TGEvent post |
| `ai_teardown.release_tree` (one call per tree released) | ours | touches Python structures by design: TGCondition handler weakref lists, SDK instance `__dict__`s (`_event_creators_of`), the broadcast predicate (Q2) |
| `ship_death.begin` (incl. `roll_duration` / `plan`: S1 draws), `death_cascade._fire_blast(ship, sound_ok, rand)` per blast (was `_fire`) (S1/S2 draws, `AddDamage`, SDK `Effects`), `_fire_final`, `_remove` | ours + SDK-forced inside | gameplay draws stay on Python's streams (decision 3) |
| `SetDead`, `_end_in_system_warp`, `_broadcast_destroyed` / `_exploding`, `SetTarget(None)` on a lock match | ours (App surface) | event posts |
| `object_lifetime._expire`, `subsystem_cascade._fire`, `ship_death.retire` | ours (gameplay) | splash, `DestroySystem` |
| `splash_damage.apply`, `death_check._check`, every non-presentation `_DELIVER` body | ours / SDK | events, gameplay |
| HIT_PRESENT callouts: `_play_audio` (only on an audio edge), `_emit_smoke` (only on a passing roll), `hull_breakup.after_wear`, `part_severance.record_hit`, `dev_mode.log_swallowed` on an error | SDK-forced (recipes, pickers) / ours (gameplay) | decision 1 |
| `hull_breakup` (throttle, `_split`, drain) | ours (gameplay) | Stage 12 with the chunks |
| Rock ghost-pair separation (`rocks.death._advance_ghosts`) | ours | peers can be `DebrisChunk`s (`collisions.ghost_peer_gone:172`), Stage 12; Python per tick only for the seconds after a rock breakup |
| `EffectAction.Start`'s `kind: native` → `_spawn_native` | ours | per effect |
| `GetRandomPointOnModel` / `render_instances` | ours | S2 draws for damaging blasts; `render_instances` keeps a stale iid after a teardown pop by design (`render_instances.py:1-13`), unlike the session map |

### 2.3 Out

- Debris chunks and `hull_breakup`'s drain (Stage 12, decision 2).
- The CEF `render_payload` panels, the player-only environment VFX drivers,
  `hull_visibility.flush`, cloak refraction, running lights, the scene
  reconcile (Stage 12).
- A native `release_tree` (needs native condition handler tables; Q2).
- Threading; releasing the GIL in held stages (Stage 11).
- A save format for any new record (as Stage 8 §7).

## 3. Stage rules (decision 4, applied)

- **One branch** `ws/native-app-stage910` off `1127a7a2d`, one worktree, one
  `build/`. Tasks run one at a time (§12 of the plan).
- **Broken between tasks is allowed.** Each task deletes the Python body it
  replaces in the same commit and writes the native one. No switch, no
  fallback, no "both" mode, no oracle kept beside the native code.
- **Task 0 records every contract from TODAY's Python before any code
  change** (§9). From then on the vectors are the only reference; the
  Python bodies they were recorded from are deleted by the tasks.
- **Checkpoint 1** after A+B, **checkpoint 2** after C (§10): headless
  golden A/B against `1127a7a2d` identical, every vector so far replays,
  the non-launch focused set green. No Mark. A red checkpoint stops the
  stage until diagnosed.
- **End:** golden A/B identical, every vector replays, the launch tier
  (Mark's consent), the merge gate (when Mark says merge), Mark's live
  check.
- **Reviews per track** (A+B together, C, D+E together), on the track's
  diff, by a reviewer given the code, not this spec's conclusions.

## 4. Track A — foundations

### 4.1 Current mechanism (code-read)

- **ship → render instance:** `session.ship_instances`, a
  `TrackedInstances` (`engine/core/tracked_instances.py:19`, a dict that
  counts its mutations). Written at `host_loop.py:6947` and `:8394`, popped
  at `:7045` (`teardown_set_objects`) and `:7288` (the removal sweep),
  cleared at `:6598`. K2 already receives it as a table re-sent on a
  version change (`native_combat.k2_phasers:10339`, `_iids_table`). Every
  presentation body reads `ship_instances.get(ship)`.
- **gone flag:** `__dict__["_deleted"] = True` at
  `objects.broadcast_object_deleted:1663` and `forget_deleted_all:1700`;
  read by `effect_queue._subject_gone:762` and `warp.py:1172`.
- **eligibility:** K4 decides; Python keeps a frozenset of `id()`s
  (`damage_eligibility.set_current:33`, `is_eligible:44`).
- **AI rows:** every node and condition calls `native_combat.register` as
  its constructor's first statement (`ai.py:530`, `:130`) →
  `_register_row:5280` (`combat_register`, `combat_row_token` (7e: the
  token and the row-object entry in one call), `_nslot`,
  `set_index_set_handle`) → `_push_all:7242` (≈ 15 host calls per row),
  then every owned field is written again by the `__init__` chain's
  descriptor `__set__`s.
- **plain AI attributes the edges need:** `PlainAI._script_instance`
  (`ai.py:847`, written by `SetScriptModule:853` and the lazy
  `GetScriptInstance:879`; read raw from `__dict__` by `Reset:656` (with
  `or`, i.e. by truthiness), `ai_teardown.py:64,106-116`,
  `engine/systems/shuttle_service.py:1580`, `aitree.cc`'s
  `_focus_instance_of` body, and `tests/helpers/ai_walk_vectors.py:438,444`);
  `TGCondition._active` (`ai.py:148`, plain bool); `ConditionScript._instance`
  (`ai.py:271`, plain); `_done_event_fired` (set by the `root_done` op
  with `PyObject_SetAttr`, `aitree.cc:~4116`).

### 4.2 Native design (our design)

**A1. Object row fields.**
- `obj_iid` (int64; -1 = none, or a None map value; -2 = a map value
  is present but is not an `InstanceId`, e.g. a headless test's int: our
  design, matching K2's iids rule (`py::isinstance`, subclasses count);
  otherwise `(index << 32) | generation`). The **single writer is `TrackedInstances`**:
  a map built with `owns_rows=True` writes the row on every mutating door
  (`__setitem__`, `__delitem__`, `pop`, `popitem`, `clear`, `update`,
  `setdefault`, `__ior__`) for keys that have a row. At most one owning
  map is live: constructing a new one clears the iids the previous owner
  wrote, then takes over. `host_loop`'s session map is the owner; tests
  that need instances build one (`tests/helpers/fake_instances.py`).
  An audit test walks the owner and the rows and requires equality.
- `obj_deleted` (0/1). `objects._mark_deleted(obj)` replaces the two
  `__dict__` writes: it writes `__dict__["_deleted"]` (kept for Python
  readers) and the row bit when the object has a row. A row-less object
  (a torpedo) keeps only the `__dict__` key, which the C gone rule reads
  through the C-API (no frame).
- `obj_eligible` (0/1): K4 writes it with its verdict (the frozenset stays
  for Python readers).
- The player for HIT_PRESENT's camera kick is the existing mirror global
  `player_handle` (`mirror.cc:401`). A1 verifies that every place
  `Game.GetPlayer()` can change pushes it (`combat_set_player`), and adds
  any door missing.

**A2. AI / Condition row fields** (all in one commit, so B never edits
`mirror.h`'s field list or the field-id table again):
- AiNode: `ain_hook` (0 = the type's `_on_activated` / `_on_deactivated`
  are `ArtificialIntelligence`'s, 1 = `ConditionalAI`'s, 2 = anything
  else), decided once per type at its plan (A3);
  `ain_script_inst_set` / `_addr` and the focus-instance flags
  `ain_focus_got` / `ain_focus_lost` (NONE / CLASS / ASK) for the node's
  focus instance (`_script_instance` when not None, else
  `_preprocessing_instance`), recomputed on every write of either;
  `ain_done_fired` + `ain_done_fired_set` (unset reads AttributeError, as
  `getattr(..., False)` sees today); `ain_memo_verdict_fn_addr` +
  `ain_memo_verdict` (B3).
- Condition: `cond_hook` (0 = `TGCondition`'s `SetActive` / `SetInactive`,
  1 = `ConditionScript`'s, 2 = foreign); `cond_active`; `cond_inst_set` /
  `_addr`; `cond_inst_activate` / `cond_inst_deactivate` flags.
- `PlainAI._script_instance` becomes `OwnedKeptInstance` (7c §4.4's kind:
  presence, address, flags, the object in `_script_instance_keep`);
  `TGCondition._active` becomes `OwnedScalar(bool, key="cond_active")`;
  `ConditionScript._instance` becomes an `OwnedKeptInstance` with the
  activate flags. Every raw `__dict__` reader listed in §4.1 moves to the
  attribute (the 7b/7c owned-field guard catches a missed one).
- `native_combat._method_flag(value, name)` generalises
  `_damage_event_flag:3825` (R14's rule): ASK when the class answers
  attributes through code (`__getattr__` in the MRO or a non-object
  `__getattribute__`; `_AIScriptInstance:374` is ASK), or the attribute is a
  descriptor other than a plain function; CLASS for a plain function or a
  non-descriptor callable; NONE otherwise. **Plus** ASK when the class
  defines `__bool__` or `__len__` (`ConditionScript.SetActive:321` tests
  `if self._instance` by truthiness).

**A3. Per-class row plans and one init call per row.**
- `OwnedScalar(..., init=<value>)` and the 7c kinds gain `init`. The rule:
  a field today's `__init__` chain assigns gets `init` with the value and
  type it assigns; every other field stays unset (unset reads
  AttributeError, which the vector snapshot records as `_ABSENT`).
- `native_combat.row_plan(cls, kind)`, built at a type's first
  construction and cached in Python and C++ (cleared with
  `_DISPATCH_BY_TYPE` by `tests/conftest.py`): `ain_kind`, `ain_isa`,
  `ain_hook` / `cond_hook`, the hidden-field check (`_hidden_fields:5191`;
  a raise stores no plan, so every construction raises, as today), and the
  template (field id, code, value) in the order the chain assigns.
- `_h.ai_node_init(obj, ship) -> handle` and `_h.condition_init(obj) ->
  handle`: main-thread check; make the row; copy the template; write the
  ship ref (AiNode); set the `RowToken` and row-object entry (7e's
  `combat_row_token`, folded in); set `__dict__["_nslot"]`. No
  `set_index_set_handle` (a no-op for AI rows: no set holds one).
- **No pre-configure fallback:** 7a made every native entry raise before
  `configure()`, and `register()`'s deferred path (`_defer`) stays only for
  Object / Subsystem / Property / Set / Ammo rows. AI nodes and conditions
  built before `configure()` keep today's deferred path through
  `register()` (the two `import App` objects are not AI rows; A3 checks
  with a grep and, if none is built pre-configure, removes AI kinds from
  `_defer`). `forget_rows` and `_rebuild_row` (pickle) keep `register()`.
  As built (A3, then A+B review M-2): no production code builds one
  pre-configure, but tests do (after `_unconfigure()`), so the AI kinds
  stay in `_defer`. Since B6 the id entries name a row, so a row-less
  construction DEFERS its entries (`native_combat._defer_id_bind`, in
  call order) and `_register_pending` makes them once the rows exist
  (`ai_ids_bind_deferred`; no counter advances): an AI node or condition
  built before `configure()` is found by GetAIByID /
  ConditionScript_GetByID / TGObject_GetTGObjectPtr after it, as before
  B6. A pickled copy runs no constructor and defers nothing.
- `ai.py`'s constructors (`:118-136`, `:265`, `:527-576`, `:844`, `:908`,
  `:951`, `:1033`, `:1090`, `:1240`, `:1411`) start with the init call,
  drop their owned-field assignments (the template has them), keep their
  plain attributes, and keep `_allocate_id` at the end of
  `ArtificialIntelligence.__init__` (id order unchanged).

### 4.3 SDK-observable order to keep

- `GetID()` / `GetObjID()` sequences per build (`_allocate_id:580` after
  the row; `ids.allocate_id()` in `TGCondition.__init__` after the row).
- Construction and wiring interleave per node (SDK `BuilderCreateN`).
- Absent vs default: a field the old chain never set stays unset; one it
  set reads the same type.
- Lifetime: nodes and conditions are freed by refcount or the cyclic GC as
  today (SDK `__del__` teardown depends on it).

### 4.4 Risks

- **GC timing** (r-9 §5 R3): fewer allocations in construction move gen-0/1/2
  trigger points; replaced trees are cyclic garbage until a gen-2 pass, so
  an SDK `__del__` (ConditionInRange's ProximityCheck) can land on another
  tick. If checkpoint 1's golden moves, compare gen-2 pass ticks first,
  then go to Mark (6a precedent).
- **Row iid vs session map drift**: one writer (the owning map) and the
  audit test. A test fixture that uses a plain dict gets no iids (it is
  then "headless" for presentation): the fixtures that need instances
  move to `fake_instances`.
- The host-call pin `test_ai_tree_construction_calls.py` moves by design
  (one init per AI row); its exactness argument moves to the row-init
  vectors (R3), so the re-pin is a test ruling, not a behaviour change.

## 5. Track B — the AI tree

### 5.1 Current mechanism (code-read)

- The root end runs in the Python-free core (`ai_walk.cc:~1560-1575`):
  `reconcile_focus:341`, then the GotFocus flush op when the host's
  pending list is non-empty, then `reconcile_active:391`.
- `activation():370` writes `ain_is_active_in_tree` on an edge and ALWAYS
  makes the `activation_hook` op (`aitree.cc:3619`:
  `PyObject_CallMethodNoArgs(ai, "_on_activated")`); six of seven stock
  classes have the empty base body (`ai.py:792`); `ConditionalAI`'s
  (`ai.py:1298`) loops `_conditions` calling `cond.SetActive()` →
  `ConditionScript.SetActive:321` (`TGCondition.SetActive:217` sets
  `_active`, then `getattr(_instance, "Activate")`, call under `except
  Exception → dev_mode.log_swallowed("condition Activate")`).
- LostFocus: `reconcile_focus` → `lost_focus` op → `dispatch_lost_focus_impl`
  (`aitree.cc:2397`): focus instance, `getattr(inst,"LostFocus")`, call
  under the script-step policy, then `_has_focus = False`,
  `_got_focus_called = False`.
- GotFocus: `queue_got_focus` (`ai_walk.cc:497`) makes an op on every visit
  while the latch is clear; the op dedups against the Python list
  `g_pending` (`aitree.cc:1488`) and appends `(node, inst)`; the flush op
  calls each `GotFocus` and sets the latch; a rollback truncates the list.
- Root `US_DONE`: `root_done` op (`aitree.cc:4098`): `_done_event_fired`
  via getattr / setattr, `ship.GetAI() is ai`, then `ship.ClearAI()` or
  `fire_ai_done`.
- Detach: `ShipClass._deactivate_ai_tree` (`ships.py:399`): Python
  `GetAllAIsInTree` (`ai.py:592`), per node `HasFocus` →
  `_dispatch_lost_focus`, `SetInactive()`; then the root's two lists
  cleared. Called by `_retire_ai_tree:384` (SetAI / ClearAI) and
  `ship_death._mark_dead:203`.
- `_memoisable_evalfunc` (`ai_driver.py:277`), called on the first miss per
  (node, fn) from `eval_impl`; verdict tuple in
  `__dict__["_evalfn_memoisable"]` (`aitree.cc:~1381`).
- `_activate_builder` (`ai_driver.py:487`): Kahn sort (`block_names` in dict
  order, `queue.pop(0)`, children in `block_names` order), module by
  `sys.modules.get` / `__import__`, `getattr(mod, func_name)` per block,
  `fn(ai._ship, *dep_args, **kwargs)`; error capture sets
  `_activation_failed`, `_activation_error`, `_status = US_DONE`; success
  `gc_freeze.note_growth()`.

### 5.2 Native design (our design unless labelled)

**B-E1/E3 activation.** In `activation()` after the row write, on an edge:
`ain_hook` 0 → nothing; 1 → for each handle of a **snapshot** of
`ain_conditions` taken at loop start (Python iterated the tuple it read),
`condition_set_active(cond, on)`; 2 → today's `activation_hook` op.
`condition_set_active` (core; one binding `_h.condition_set_active(cond,
on)` for Python callers): `cond_hook` 2 → `condition_activate` op calling
`cond.SetActive()` / `SetInactive()`; else write `cond_active`, then, if
`cond_hook` 1 and the instance flag is not NONE, the `condition_hook` op:
`getattr(inst, "Activate" | "Deactivate")`, `callable`, the call under
`except Exception → log_swallowed("condition Activate" | "Deactivate")`.
`TGCondition.SetActive/SetInactive` and `ConditionScript.SetActive/
SetInactive` become one-line forwarders (callers: `ConditionalAI.
AddCondition`'s late activation `ai.py:1286`, `ConditionEventCreator.
AddCondition:1327`, SDK `pCondition.SetActive()`). `IsActive` reads the row
(a C getter).

As built (Task B1 and its review round; our design unless labelled):
- The binding is `_h.condition_set_active(cond, on, body=-1)`: `body` -1
  dispatches as the core does (the class's own method when the row's
  `cond_hook` is 2, else its stock body); 0 / 1 run TGCondition's /
  ConditionScript's stock body itself, which is what the forwarders pass,
  so a subclass's own SetActive calling `super()` never re-enters itself.
  A condition with no Condition row is R3's TypeError.
- A cached verdict (`ain_hook`, `cond_hook`, the instance's Activate /
  Deactivate flag) is trusted only after `verdict_state` proves it holds
  for the classes as they are NOW: an IDENTITY check against the stock
  hooks `native_combat.freeze_stock_hooks` took (condition_edges.h), not a
  `tp_version_tag` (the AI id step writes `_next_id` on the class at
  every node build, which moves every AI class's tag). Stale → the
  `refresh_verdict` op decides it again, then the state is asked once
  more (B1 re-review R-1); an instance-dict entry of the hook's name →
  Override, Python's path (B1 review M-1). ConditionScript's body writes
  `_active` natively only while its super() target is TGCondition's own;
  else the `condition_super` op makes that call in Python (B1 review I-1).
- `TGCondition.IsActive` is a C getter (`cond_is_active`, the row's
  `cond_active`); the walk reads the row, so a patch of it is not seen
  there (the patch rule, §5.4).
- Off the main thread `condition_set_active` runs the stock bodies through
  the attributes (the descriptor queues `_active`; B1 review M-3).

**B-E4 focus.** `queue_got_focus` natively: no focus instance → return
(latch stays clear); dedup against a core vector of node handles; push.
The host keeps a strong reference to EVERY queued instance (as built, Task
B2: Python's `(node, inst)` tuple held each one until the flush returned,
so a mid-walk rebind still calls the old one, a GotFocus patched onto its
class between the queue and the flush is found, and a rebound-away
instance finalises at the flush's return, not at the rebind). The node of
each entry is pinned as the tuple held it, so a cut releases each instance
and then its node (B2 review M-1). A row the focus flags cannot describe
(no PlainAI / PreprocessingAI isa bit, or the native identity check says
Override) queues through the `focus_hook(node, Queue)` arm: Python decides
the instance and the host captures it. Flush in order: latch set → skip;
a non-NONE flag, or a captured instance whose class no longer proves "no
GotFocus" → `focus_hook(node, Got)` op on the captured instance under the
script-step policy; set the latch. Departure: unless the row proves no
LostFocus (no instance, or a NONE flag the identity check confirms) →
`focus_hook(node, Lost)` on the current focus instance; then clear
`ain_has_focus` and `ain_got_focus_called`. `pending_len` /
`pending_truncate` become core-local. `ai_driver._dispatch_lost_focus:794`
stays the name, forwarding to the C body (the whole body off the main
thread, its latches through the descriptors' queue).

**Ruling (controller, B2 review N-5): the capture table is not traversed
by the cyclic GC.** Against the letter of Review Focus 3, justified: the
table is transient (empty after every `tick_all` through
`release_walk_state`, after every root walk's reset and at the test
reset; a C++ exception unwinding the core leaks entries, as the pins),
and it is equivalent to the old untraversed `g_pending` root, a module
global the collector could never free. A mission swap needs nothing
extra: walks never span one, and `tick_all` always releases.

**B-E5 root end and detach.** `ain_done_fired` replaces the attribute;
"still installed" is `ship row ai_root == root` (7c made `_ai` owned and
`GetAI` a C getter); the op then calls `getattr(ship, "ClearAI")()`
(attribute lookup kept: ClearAI is an ACTION, so a patch is called by the
patch rule, §5.4; the vector recorder wraps it per ship), else
`fire_ai_done` by global name (monkeypatchable). `_h.aitree_deactivate_tree
(root)`: nodes in `GetAllAIsInTree` order on the rows (self; `_ais` in
list order, a PriorityList entry's child; recursion; then `_contained_ai`;
duplicates included), per node: `ain_has_focus` → E4's LostFocus; then
E3's SetInactive edge; then the root's two lists cleared.
`ShipClass._deactivate_ai_tree` becomes a forwarder.

As built (Task B4; our design unless labelled):
- `_done_event_fired` is an owned `OwnedPresentBool` over A2's
  `ain_done_fired` / `_set` (absent until set). The roster tests and sets
  it, then reads "still installed" from the ship row (re-found through the
  set index when the walk ran Python; a ship whose row went mid-walk reads
  not installed), all before any op: the `root_done` op is only ClearAI /
  `fire_ai_done`, so a done root already fired, or replaced, makes no op.
  The `get_ai` Frame local of the old GetAI call is gone (GetAI is a
  tree-state read: an override is not seen there, the patch rule, §5.4,
  as the roster's own read).
- The detach is the core's `deactivate_tree` (ai_walk.h THE TREE DETACH).
  The list is built from the rows before any hook. A tree the rows cannot
  follow (a -2 member, a NotStock node) is listed by a new op,
  `tree_nodes` (the root's own GetAllAIsInTree, as `_retain_subtree_focus`
  hands such a subtree to Python). A cyclic tree fails with the depth error
  (RecursionError) before any hook. Each member is held as the list held it
  (THE PINS): the list goes at the loop's end, last first, the last kept to
  the return; on an error the loop variables' nodes outlive the list.
- A node's own `GetAllAIsInTree` / `HasFocus` / `SetInactive` and a
  patched `ai_driver._dispatch_lost_focus` are not called on the rows
  (tree-state reads and internal glue: the patch rule, §5.4). The hooks
  behind them (LostFocus, `_on_deactivated`, a condition's SetInactive /
  Deactivate) are edges, decided as on a walk's edge, so a late, base or
  instance patch is called.
- A root with no AiNode row (an `object()` AI marker), and the detach off
  the main thread, run the old body through the attributes
  (`detach_by_attributes`: the descriptors queue off-main writes, the B1
  review M-3 pattern). Track C calls `aitree::deactivate_tree(root)`
  (aitree.h) directly.

**B-memo.** `_h.aitree_memoisable(fn)`: the same reads in the same order
through `PyObject_GetAttr` (the vector recorder's `_EvalWrap` exposes
`__code__` / `__globals__` as attributes: never `PyFunction_GET_CODE`):
`__code__` (absent → False), `__globals__` (absent → False), `g.get("App")`,
then a stack of code objects: `co_freevars` non-empty → False; each
`co_names` entry present in `g` and not `App` → False; push nested code
constants (popped LIFO, as `pending.pop()`). Verdict computed at the first
miss per (node, fn), stored as fn address + verdict in the row, ONLY for
the node's own kept EvalFunc; `Mirror::set_i` drops the verdict when
`ain_eval_fn_addr` is rebound (as built, Task B3: the address is not kept
alive by the memo's keep, so the verdict must never outlive the binding it
was decided for). `_memoisable_evalfunc` stays the name, forwarding to C
(test callers).

**B-construction.** A3's init plus **mutators as single calls**:
`PriorityListAI.AddAI` (append + stable sort by int priority + version
kept + keep), `SequenceAI.AddAI`, `RandomAI.AddAI`,
`ConditionalAI.AddCondition`'s list write, `SetContainedAI`,
`SetPreprocessingMethod`'s instance / method / flag write,
`SetScriptModule`'s instance write: one host call each instead of a
descriptor `__set__` plus a whole-list re-push (`combat_set_ids` 245 calls
per tree, quadratic in list length, derived). The SDK-visible parts of each
mutator stay Python and in order: `SetScriptModule`'s import and class
call, `SetPreprocessingMethod`'s `optimized_version_of`, `pCodeAI` and
`CodeAISet()`, `AddCondition`'s `cond.AddHandler(self)` and
`RegisterExternalFunctions(self)`.

**B-builder.** `_h.aitree_activate_builder(ai)`: the Kahn sort in C with the
same iteration order; `sys.modules.get` / `__import__`; `getattr(mod,
func_name)` per block at call time (the recorder monkeypatches
`BuilderCreateN`); the SDK call `fn(ship, *dep_args, **kwargs)`; the same
error capture and `gc_freeze.note_growth()` (a Python call, per tree).
`ai_driver._activate_builder` stays the name, forwarding to C.

As built (Task B5; our design unless labelled; native/src/host/ai_mutators.h):
- Five bindings, one per mutator write: `ai_add_child(node, child[,
  priority])` (a third argument, None included, is a priority: `int(None)`
  raises as before), `ai_set_contained`, `ai_add_condition`,
  `ai_set_script_instance(node, inst)` and `ai_set_preprocessing(node,
  method[, instance])` (without an instance: the method, then a fresh
  `_AIScriptInstance(node)` made by the call, the one-argument form's
  order; with one: the instance, then the method).
- Each writes in C only when its descriptor's main-thread rule is proven
  with no Python run (metatype `type`, the STOCK descriptor by identity,
  generic setattr / getattr, a live AiNode row, `_MAIN_IDENT`, every
  member's handle answered); anything else is the old statement through
  the attributes (the descriptor runs, queueing off-main: the B1 M-3
  pattern), as B4's detach. A node class declaring both focus fields
  takes the descriptors' path. The method flags are `_method_flag`'s rule
  in C for metatype-`type` classes, else native_combat's Python function.
- The walk's `activate_builder` op calls the C body directly (counted as
  its one Python call): a patch of `ai_driver._activate_builder` is not
  seen (it left the walk vectors' patchable list), and the walk's one
  direct engine callee in an activation is `gc_freeze.note_growth`
  (the 5a glue pin). The capture runs as an except block (the handled
  exception set), so an error raised in it chains as in Python; a
  malformed dependency entry is unpacked by a compiled Python helper (this
  interpreter's message). The body's other builtins (list, dict, len,
  getattr, type, str) are the interpreter's own: a patch is not seen.

**B-registries (conditional).** `ArtificialIntelligence._registry`,
`ConditionScript._registry` and `ids.register_weak` for conditions become
a native id → handle map read through the 7e row-object table, ONLY if
the post-A3 Release census still shows their weakrefs among the top
tracked objects per tree (ruling 5). The counters stay Python
(`sdk_ai_world.retire_previous_side` swaps `ids._counter`).

As built (Task B6, B7 and FIX-AB; our design unless labelled;
native/src/host/ai_ids.h): the census condition held, so three id →
row-handle maps replace the dicts (they hold no Python object; a lookup
answers the row's object through the row's own weak reference, so it is
found exactly while the old weakref would have been). Bindings:
`ai_ids_install(ai_class, ids_globals)` (ai.py at import), `ai_id_init
(node)` (the old `_allocate_id`: `_id`, the counter, the AI map entry),
`condition_script_id_bind(cond)` (ConditionScript.__init__), the
object-id entry as `condition_init`'s last step (the old `ids.allocate_id`
+ `ids.register_weak`), the lookups `ai_by_id`, `condition_script_by_id`
and `condition_by_obj_id`, `condition_obj_id_forget(id)`
(`ids.unregister`), `condition_obj_ids_clear()` (`ids.clear_weak()` now
also empties the conditions' object-id entries), `ai_ids_sizes()`, and
`ai_ids_bind_deferred(obj, which, key)` (A+B review M-2: §4.2 A3). An
entry goes with its row (rowobj::forget / clear). Test-only:
`_test_object_by_id(id)`, host_bindings.cc's C twin of
`ids.get_object_by_id` (B6 review M1), cross-checked with the Python one.

**New / removed ops.** New: `condition_activate`, `condition_hook`,
`refresh_verdict` and `condition_super` (Task B1 and its review),
`focus_hook` (Got / Lost / Queue), `tree_nodes` (Task B4). Removed: `queue_got_focus`,
`flush_got_focus`, `pending_truncate`, and `lost_focus` outright (a
departure's call is `focus_hook(Lost)`); `activation_hook` only for
`ain_hook` 2. **Exit statement:** a walk whose only events
are edges on nodes and conditions whose instances define no hook makes no
CPython call. Standing exception (B1 review N-3): an instance whose class
holds a non-callable, non-descriptor attribute of a hook's name (e.g.
`Activate = 3`) reads NONE by the flag but fails the edges' narrow "no
such name" proof, so every edge on it pays one `refresh_verdict` call
(exact, slower; no SDK class does this). And the walk is main-thread only
(A+B review M-1): every walk entry raises RuntimeError off native_combat's
`_MAIN_IDENT` before anything runs; the forwarders that branch off main
(condition_set_active, `_dispatch_lost_focus`, the detach, the mutators)
keep their attribute bodies.

### 5.3 SDK-observable order to keep

- `_active` written before `Activate`; conditions in list order;
  departures before arrivals; a condition shared by two ConditionalAIs
  gets `Activate` twice.
- LostFocus calls (`reconcile_focus`) before the GotFocus flush, before
  `reconcile_active`'s edges (today's statement order).
- `_has_focus` cleared after LostFocus; GotFocus on the instance captured
  at queue time.
- In detach, per node: LostFocus before SetInactive (`Warp.LostFocus`
  re-enables collisions).
- Exceptions: LostFocus / GotFocus through `_report_script_error`;
  Activate / Deactivate `log_swallowed`; a `BaseException` propagates.
- Builder: block order, kwargs, the error capture.

### 5.4 Risks

- GC timing (as §4.4).
- The 7c vectors' `cond.SetActive` / `SetInactive` lines (ruling 5: the
  filter, §9 R1).
- `_AIScriptInstance` and foreign types stay ASK / hook 2: their ops stay.
- An instance hook assigned after the flag is decided IS seen on the
  edges since the B1 review M-1 ruling and B2's Override arm: an
  instance-dict `_on_activated` / `_on_deactivated` / `SetActive` /
  `SetInactive` / `Activate` / `Deactivate` / `GotFocus` / `LostFocus`
  answers Override and takes Python's path. Only the R14 flags read by
  the kernels (SelectTarget's `DamageEvent`) still miss an instance-level
  method (accepted, ruling 5; an SDK grep finds no `.GotFocus =` /
  `.Activate =` outside `App.py`'s UI bindings).
- **THE PATCH RULE** (controller ruling on the A+B review I-1, our design;
  it supersedes the B4 review m-3 premise, which called GetAllAIsInTree
  "App (SWIG) surface": the SDK's App.py binds none, though the retail App
  exposes one, `tools/probes/results/q13b_method_surface.txt`). EDGE /
  ACTION hooks are CALLED when patched, on the class, a base or the
  instance (the B1 / B2 identity checks: Stale → `refresh_verdict`,
  Override → Python's path): a node's `_on_activated` / `_on_deactivated`;
  a condition's `SetActive` / `SetInactive` (TGCondition's,
  ConditionScript's) and its instance's `Activate` / `Deactivate`; a focus
  instance's `GotFocus` / `LostFocus`; the ship's `ClearAI` at the root
  end; builder and SDK block functions, EvalFuncs and script-instance
  hooks. Tree-STATE READS are read from the rows and a patch is NOT seen:
  `HasFocus`, `GetAI`, `GetAllAIsInTree` (on a tree the rows can follow),
  `GetStatus`, `IsActive`, and a node's `_is_active_in_tree` latch (its
  own SetInactive is not called on the rows; ArtificialIntelligence's
  SetActive is gone, A+B review M-3) -- the stage-5 walk's rule for a
  stock GetStatus, extended. Internal ai_driver glue
  (`_dispatch_lost_focus`, `_memoisable_evalfunc`, `_activate_builder`)
  are forwarders into C, not patch points. Cost if wrong: a mod patching a
  state read loses effect (none known).

## 6. Track C — death and lifetime, in place, with the AI teardown

### 6.1 Current mechanism (code-read)

`_advance_combat_step` (`host_loop.py:1239`): `cb.vfx` (`:1294-1298`) →
`step_memo.forget()` → `cb.death` (`death.ship`: `ship_death.advance:153`;
`death.lights`: `explosion_lights.advance:178`; `death.lifetime`:
`object_lifetime.advance:35`) → `forget` → `cb.damage_sys`
(`subsystem_cascade.advance:48`, `warp_core_breach.advance:61`,
`visible_damage.advance:170`, `internal_blast.advance:81`,
`camera_shake.update:81`) → `forget` → `cb.held_weapons` (K1) →
`cb.phasers` (K2). `rocks.death.advance` (`engine/rocks/death.py:351`) runs
in `GameLoop.tick` (`loop.py:~133`).

Each list's re-entrancy quirk:
- `ship_death.advance`: iterates the LIVE `_active` list; a `begin()` from
  a handler appends and is visited in the same walk; `forget(ship)`
  (`:276`) assigns `_active[:]` in place, so the running iteration
  continues over the new contents at the same index; at the end
  `_active[:] = survivors` (only what the walk kept), then
  `_evict_excess_hulks:189` (`_remove` per excess hulk, then
  `_active.remove(entry)`, by `==` on dicts).
- `death_cascade.advance:215`: `elapsed += dt`; every blast with
  `t <= elapsed` fires with `sound_ok = _sound_due(...)` (mutates
  `last_sound_at`); then the final barrage at `max(0, duration - 2.5)`.
- `object_lifetime.advance`: live iteration; `life = getattr(obj,
  "_life_time", None)` (None → dropped); `life -= dt`; WRITE back (an
  `OwnedScalar(float)`, `objects.py:969`); `> 0.0` keeps; else
  `_expire(obj)`; `_timed[:] = survivors`.
- `subsystem_cascade.advance`: live iteration, `time_left -= dt`, `_fire`.
- `rocks.death.advance`: ghosts first; then a SNAPSHOT `list(_dying)`,
  `time_left -= dt`, skip a rock no longer in a set or dead, `retire`;
  removal by identity (`_remove_entries`).
- `warp_core_breach.advance`: `_grow` (age every wound, lay due records,
  `after_wear` at the last), then a `pop(0)` FIFO over `_armed` that picks
  up chained arms in the same tick (`_breached` guards termination).
- `visible_damage.advance`: queue order, a wall-clock budget
  (`time.perf_counter`, 3 ms, at least one realised entry), realised →
  resolve + mesh probe + `hull_damage_add` + `after_wear`; unrealised ages
  to 5 s.
- `internal_blast.advance`: realised → `_blast` (exit ray traces, hull
  records); else ages.

`_mark_dead:203`: `SetDead()` → `_deactivate_ai_tree(ai)` (swallowed) →
`ai_teardown.tear_down(ship)` (`release_tree(root)`, `ship._ai = None`) →
`ship._ai = None` → `_end_in_system_warp("aborted")` if a transit →
`_broadcast_destroyed`. `_clear_target_locks:131`: for every ship in
`iter_ships()` other than the dying one whose `GetTarget()` is it:
`SetTarget(None)`, `SetTargetSubsystem(None)`; swallowed as a whole.

### 6.2 Native design

**The pattern is 8a's:** a C table owns each entry's numbers and a strong
reference to its object; the walk runs **at today's call site and
position** (never a queue kind: a ship marked dead in `cb.death` is dead to
K1 / K2 the same tick); for each due item it calls ONE Python body (§2.2)
in today's order. New TUs join `DAUNTLESS_HOST_EXACT_FP_SOURCES` (`-= dt`,
`+= dt`, compares copied as they are: `> 0.0`, `<=`, `<`, `>=`).

**No native context is pushed** around these callbacks: the Python walks
they replace were not Stage 4 exit DRIVERS (Stage 8 ruling, spec §3.4 /
§6 risk 1), so an engine frame they enter stays judged "plain".

**C1 ship death.** `_h.death_begin(ship, duration, blasts, rand)` (from
Python `begin`, which still rolls the duration and plans the blasts with S1
and runs the death script, `_broadcast_exploding` and the SPLASH emit, in
that order); `_h.death_advance(dt)` reproduces the live-list walk,
`forget`'s in-place compaction (`_h.death_forget(ship)` compacts the live
table under the walk's index exactly as `_active[:] =` does), the
survivors write and the hulk eviction. Per entry: the cascade walk
(`elapsed`, the blast index, `_sound_due` with `last_sound_at`
unset/set, the final barrage) calls `death_cascade._fire_blast(ship,
sound_ok, rand)` and `_fire_final(ship)` (Python: S1/S2 draws, `AddDamage`,
SDK `Effects`, lights, sound). At throes end, `_mark_dead` runs natively:
1. callout `ship.SetDead()` (attribute call);
2. the AI teardown: when `getattr(ship, "_ai", None)` is not None (as
   built: an attribute read, not a row read; C1 review M2),
   `aitree_deactivate_tree(root)` (B-E5; SDK LostFocus / Deactivate only
   where flagged; an exception swallowed as `"deactivate AI tree on
   death"`), then callout `ai_teardown.release_tree(root)` and the `_ai`
   row cleared (one write; today's two `_ai = None`s are the same write);
3. callout `ship._end_in_system_warp("aborted")` iff
   `getattr(ship, "_insystem_warp_transit", None)` is not None (an
   attribute read, as built);
4. callout `_broadcast_destroyed(ship)`;
then the lock scan: the native ship roster **in `iter_ships()` order**
(checked by a vector; if `combat_roster_object_list` differs, C1 builds
the order `iter_ships` uses), `target == dying` from the 7c `_target` row
field; per match callouts `other.SetTarget(None)` then
`other.SetTargetSubsystem(None)` (when implemented); one swallow around the
whole scan, as today. `retire(ship)` stays Python (it calls the same
native `_mark_dead` sequence, then `_remove`).

As built (Task C1; our design unless labelled; native/src/host/
death_walk.h, the Python-free core death_walk_core.h, gtest `DeathWalk`):
- `_h.death_install` takes six `(holder, name)` pairs, each callout looked
  up by name at EVERY call (the timers' AddEvent T10 / `fire_ai_done`
  precedent), so a replaced module attribute (a test, R6's spies) is the
  one called and the R6 harness re-installs nothing; only its `tables()`
  observer moved, to the `_h.death_entries()` readback (same rows).
- `begin` calls `_h.death_begin` at the old append's position (after the
  duration roll and the plan, BEFORE the death script, `ET_OBJECT_EXPLODING`
  and SPLASH), so a death script or handler sees its own entry as before.
- Kept names forwarding to C: `ship_death.advance` / `forget` (the bindings
  themselves), `_mark_dead` (`death_mark_dead`), `_clear_target_locks`
  (`death_clear_locks`: also `_remove`'s and three engine callers' scan),
  `is_targetable_wreck`; `entries()` is the readback. `MAX_HULKS`,
  `SOUND_MIN_GAP`, `FINAL_BARRAGE_LEAD` are the C constants.
- The lock scan walks a new `native_roster::Ships` (the roster rules,
  kind Ships, rocks included: iter_ships' order); a target the Object row
  cannot name (-2), or a row-less ship, is read through the `_target`
  attribute (a C read). The scan's `implements` guards always held for a
  roster ship (ShipClass defines both), so they are not re-asked.
- `hasattr(ship, "SetDead")` + `ship.SetDead()` is one attribute fetch.
  An exception aborting the walk releases its locals at once (no frame
  keeps them to the caller's `except`, as aitree.h notes for the roster).
- The table is a process-wide C root, not GC-tracked: reachable from no
  Python object, it roots its ships exactly as the module-global `_active`
  list did, and no cycle can pass through it (Review Focus 3).
- The `death.cascade` / `death.mark_dead` / `death.clear_locks` profiler
  sub-scopes fold into `death.ship` (perf-register note, 2026-11-19).
- (C1 review M2.) Steps 2 and 3 read `_ai` and `_insystem_warp_transit`
  as ATTRIBUTES (`getattr(ship, name, None)`, the descriptor runs), not
  row fields: the deleted body's reads, row-less ships included. The walk
  no longer goes through `ship_death._mark_dead`,
  `ship_death._clear_target_locks`, `ShipClass._deactivate_ai_tree` (the
  old body's `ship._deactivate_ai_tree(ai)`; the C walk calls
  `aitree::deactivate_tree`) or `ai_teardown.tear_down` (its body is
  inline: the slot re-read, `release_tree`, the `_ai = None` write): a
  patch of any of these no longer affects a death in the walk. They are
  internal glue, not SDK surface (the B3 / B5 forwarder ruling); the kept
  `_mark_dead` / `_clear_target_locks` names forward to C for their other
  callers (`retire`, `_remove`, three engine callers).
- (C1 review M1.) `_mark_dead`'s `ai` is held to the end of the sequence,
  as the deleted frame local was, so a tree whose last reference it is is
  freed AFTER `_end_in_system_warp` and ET_OBJECT_DESTROYED's handlers;
  tear_down's `root` after the `_ai = None` write
  (tests/unit/test_native_death_walk_scan.py, a `__del__`-recording root).
- (C1 review M3.) The lock scan is checked against the deleted body (an
  oracle copy) across three sets and with a SetTarget(None) handler that
  removes a member of a set already reached (still scanned: found by its
  handle), removes one from a set not yet reached (not scanned) and adds a
  locked ship there (scanned): identical calls and locks
  (test_native_death_walk_scan.py). Known divergence, inherited from the
  roster rules (native_roster.h) and NOT reached by any test: a ROW-LESS
  ship removed from every set after its set was reached is passed over,
  where iter_ships' per-set list would still yield it and clear its lock.
  A reset mid-walk (a mission swap) ends the walk and the survivors write
  restores what was already walked (gtest `DeathWalk.AResetMidWalk...`).
- (C1 review N1.) `death_entries` copies each entry's fields and cascade
  pointer before building any Python object.

**C2 countdowns.** `object_lifetime`: `_h.lifetime_register(obj)`
(identity dedupe), `_h.lifetime_advance(dt)` reads and writes the owned
`_life_time` row field in C (the per-tick Python→C push goes away), unset →
dropped, callout `_expire(obj)`. `subsystem_cascade`: table + callout
`_fire(ship)`. `rocks.death`: the countdown table with the snapshot +
identity-removal semantics, the "no set or dead" skip from row reads
(`_containing_set` row-owned since 7d; `_dead` owned), callout
`ship_death.retire(rock)`. Rock ghost pairs stay Python (§2.2).

As built (Task C2; our design unless labelled; native/src/host/
countdown_walks.h, the Python-free core countdown_walks_core.h, gtest
`CountdownWalks`):
- A NEW TU (countdown_walks.cc, on `DAUNTLESS_HOST_EXACT_FP_SOURCES`), not
  death_walk.cc as the plan said: the stage rule "new native code in new
  files". Each module installs its one callout as a `(holder, name)` pair
  looked up at every call (`lifetime_install((object_lifetime, "_expire"))`,
  `subsys_cascade_install((subsystem_cascade, "_fire"))`,
  `rock_death_install((ship_death, "retire"))`), so R6's spies need no
  re-install; only its `tables()` moved, to the readbacks
  `object_lifetime.entries()` (the objects), `subsystem_cascade.entries()`
  and `rocks.death.entries()` (fresh `{ship|rock, time_left}` dicts).
- Kept names: `object_lifetime.register` / `advance` / `reset` and
  `subsystem_cascade.advance` / `reset` ARE the bindings;
  `subsystem_cascade.schedule` keeps its None check and its
  `IsDestroyBrokenSystems` gate in Python and calls
  `_h.subsys_cascade_schedule` (identity dedupe, append);
  `CASCADE_DELAY = _h.SUBSYS_CASCADE_DELAY` (1.5). `rocks.death.begin`
  appends at the old position (`_h.rock_death_begin(rock, _life(rock))`,
  after the death script, before the breakup); `is_dying_rock` is the
  binding; `advance` stays a Python function: the ghosts, then
  `_h.rock_death_advance(dt)`.
- Each list's quirk: lifetime and cascade walk the LIVE table then write
  the survivors (an entry added by a callout is visited; a re-registration
  of an object still listed is deduped, then dropped by the survivors
  write; a reset by a callout ends the walk and the survivors come back);
  rocks walk a SNAPSHOT of shared entries and remove what they processed by
  identity (an entry a callout adds survives unvisited; one a reset dropped
  is still walked). An exception escaping a callout aborts the walk with no
  survivors write / removal, as the loop did.
- The lifetime step: the read is the C getters' owned-scalar replica (the
  row, else the dict, else PyObject_GetAttr; an AttributeError is
  `getattr`'s None: dropped); `life -= dt` in C for a float, else
  `PyNumber_InPlaceSubtract`; the write is the stock `OwnedScalar(float)`'s
  store made in C (the row by handle on the main thread; the dict when
  `_nslot` is absent, as `OwnedField._store`), else `PyObject_SetAttr`;
  `> 0.0` in C for a float, else the rich compare. The first walk in a
  process resolves the field once (`native_combat._fid`, a Python call).
- The rock skip reads `_containing_set` and `_dead` through the getters'
  replicas: the state `GetContainingSet` / `IsDead` (C getters) read, so
  a patch of either method is not seen (the patch rule: a state read).
- GC (Review Focus 3): as C1's, each table and callout pair is a
  process-wide C root reachable from no Python object, as the module lists
  were; emptied where they were (`reset_mission_state`, `mission_change`,
  conftest through `tests/helpers/in_flight.py`'s `IN_FLIGHT_RESETS`).
- No profiler scope is folded: `death.lifetime`, `dmg.cascade` and
  `gl.rock_death` are the callers' and stay. No native context is pushed.

**C3 damage-system queues.** `warp_core_breach` (FIFO + breached set +
wounds), `visible_damage` (queue + age + budget), `internal_blast` (queue
cap 64 + age) become native tables walked at their lines. The record
laying (resolve in the ship body frame, `ray_trace_mesh` probes,
`hull_damage_add`, the decal for a scuff, the shockwave spawn into D2's
table) is native through the host's own binding bodies; the plating dials
(`plating_dials.current()`) and `internal_blast` constants are pushed on
change. Callout: `hull_breakup.after_wear(ship, iid)` at today's
positions. `queue_*` / `arm` / `clear_for` stay Python names forwarding to
the tables. The budget follows Q1.
**Cut line:** C3 is the first item to move to Stage 12 if the stage runs
long (it is bursty per-entry work, not a steady walk).

As built (Task C3; NOT cut; our design unless labelled; native/src/host/
damage_queues.h, the Python-free core damage_queues_core.h, gtest
`DamageQueues`, the host bodies' shared face native/src/host/
mesh_queries.h):
- A NEW TU (damage_queues.cc, on `DAUNTLESS_HOST_EXACT_FP_SOURCES`). The
  five mesh-query bindings' lambda bodies moved verbatim into
  `mesh_queries::` functions in host_bindings.cc, which the bindings and
  the queues both call (ONE body each); the native shockwave goes into D2's
  table through `vfx::shockwave_spawn` (white tint, the set's row handle).
- Kept names: `warp_core_breach.arm` / `advance` / `detonate` / `reset`,
  `visible_damage.clear_for` / `reset` / `advance` and `internal_blast.
  advance` / `reset` / `hole_radius` ARE the bindings; `visible_damage.
  queue_*` and `internal_blast.queue` keep their checks and conversions in
  Python and append (a scuff's tangent stored as given, any length: one
  not of length 3 fails at advance's unpack, logged and dropped, as the
  deleted body's `tx, ty, tz = ...`; C3 review m-1); `hole_scale` stays Python (read at queue time).
  Readbacks: `warp_core_breach.armed()` / `breached()` / `growing()`,
  `visible_damage.entries()`, `internal_blast.entries()` (fresh dicts with
  the deleted entries' keys); R7's `tables()` reads them, its `install()`
  observes the bodies through the TEST-ONLY `_h.dq_set_observer(fn)`
  (cleared between tests by tests/helpers/in_flight.py IN_FLIGHT_RESETS;
  called after each real body with the arguments the deleted Python
  passed host_io / shockwaves.spawn: identical rows), `tick()` unchanged.
  The constants stay in their modules (their only home) and are pushed at
  import; `plating_dials` pushes `breach_wear` / `deck_break_wear` on every
  change of `_dials` (`_mirror`).
- Callouts, each a module lookup by name plus `getattr(module, name)` at
  EVERY call (`PyImport_ImportModule(name)`, i.e. `sys.modules[name]`,
  then the attribute; NOT C1's / C2's install-time `(holder, name)` pair):
  `hull_breakup.after_wear`, `dev_mode.log_swallowed` (every logging
  `except Exception`, same context strings; BaseException propagates),
  `warp_core_breach.detonate` (the drain's call: the module's patch point
  kept), `frames.view_offset` (ours: Python-owned frame state, one call per
  realised use), `damage_decals.current_game_time` (a scuff's time),
  `hit_vfx.spawn` (an exit's flash; the golden and R7 spies see it
  unchanged) and `builtins.print` (internal_blast's two lines, formatted
  with Python's own `%`). No native context is pushed.
- (Track C review M1.) So Track C has TWO callout mechanisms, both looked
  up at every call, so a `monkeypatch.setattr(module, name, ...)` reaches
  either: C1 / C2 call `getattr(holder, name)` on the holder object
  installed once (`death_install`, `*_install`); C3 imports the module by
  name at each call and needs no install. They differ when a module is
  REPLACED in `sys.modules` (a delete-and-reimport, or
  `monkeypatch.setitem(sys.modules, ...)`): C3 follows it, C1 / C2 keep
  the module object they were installed with; C3 also pays an import
  lookup per callout and per `mount` (`step_memo._depth`). Not unified:
  C3 has a dozen lookup sites (callouts and module constants) and no
  install step, and no caller or queue test replaces these modules
  (grepped; only a shutdown-lookup test poisons `engine.appc.subsystems`,
  driving no queue). (A third
  variant: countdown_walks.cc's main-thread test caches the
  `engine.appc.native_combat` module object for good and reads
  `_MAIN_IDENT` from it at each call.) The swallow's
  `log_swallowed` is looked up each walk's own way, with one semantics
  (native/src/host/walk_support.h).
- State reads come from the rows (the patch rule): the pose through the
  read window (`combat_pose`, what the mount and the hit pose read), a
  mount from `combat::subsystem_world_position` (its step memo while
  `step_memo._depth > 0`; on its PartStale -- a posed ship whose mount's
  part slot is not current, for good when the class's pose table cannot be
  encoded -- `subsystems.subsystem_world_position(sub, ship)` by name
  answers, the function the deleted bodies called: C3 review I-1, pinned
  by tests/unit/test_damage_queues_posed_mount.py), GetRadius from the C getter, the containing set
  from its owned reference, GetPowerSubsystem as the `_power_subsystem`
  slot. A ship with no combat row raises TypeError where its first row read
  is, always inside a swallow (the Fallbacks paragraph below).
- PATCH POINTS THAT DISAPPEAR (internal glue; the B3 / B5 forwarder
  ruling): `warp_core_breach._grow` / `_emit_due` / `core_radius_gu` /
  `_core_normal`; `visible_damage._advance_one` / `_resolve` /
  `_mesh_probe` / `_mesh_normal` / `_outward_normal` / `_body_dir_to_world`
  / `_ship_up` / `_radius_mod`; `internal_blast._blast` / `find_exits` /
  `_body_dir_to_world` / `_world_to_body` / `EXIT_DIRS`; and, for these
  three queues only, patches of `host_io.ray_trace_mesh` / `hull_damage_add`
  / `damage_decal_add` / `breach_burst` / `world_to_body`, `shockwaves.
  spawn`, `subsystems.subsystem_world_position` (still called on a stale
  part slot, above), `hit_feedback._mesh_xyz`,
  `plating_dials.current` (or a direct `_dials` rebind) and the module
  constants after import. Tests that used them moved to real ships and
  real headless instances (tests/helpers/damage_queue_rig.py).
- Departures, each unobservable in R7 (our design): the breach's
  view-coordinate point is formed only when a record is due (frames.
  view_offset is a pure read; it saves a Python call on every tick of a
  growing wound); `_blast`'s unused `damage_decals.current_game_time()`
  read is not made; a blast's instance is looked up once (realised check
  and blast), a visible entry's twice, as before.
- The budget (§14 Q1): `steady_clock` seconds, `(now - start) * 1000.0 >=
  budget_ms`, at least one realised entry processed; `advance(...,
  clock=fn)` replaces it (R7's injected clock, unchanged).
- GC (Review Focus 3): as C1's / C2's, each table is a process-wide C root
  reachable from no Python object, as the module lists and set were;
  emptied where they were (the modules' `reset`: `reset_mission_state`,
  conftest through `tests/helpers/in_flight.py`'s `IN_FLIGHT_RESETS`).
- The `vd.resolve` / `vd.after_wear` profiler sub-scopes fold into
  `dmg.visible` (perf-register note, 2026-11-19); `dmg.core_breach`,
  `dmg.visible`, `dmg.internal_blast` are the caller's and stay.

**Fallbacks: one rule for Track C** (as built; controller ruling,
CLEANUP-C; our design). Production objects always have rows: every
ShipClass, RockClass and DamageableObject a Track C table holds has one
while it is held. What the walks do when a row cannot answer:
- A stale part slot (a posed mount whose part is not current): Python
  answers, by name (`subsystems.subsystem_world_position`; C3 review I-1).
- Off the main thread, or a stale handle: the field's descriptor
  answers (C2's lifetime store; the getters' replicas).
- No row at all: C1 and C2 keep their attribute fallback (C1's lock scan
  reads `_target`, its `_mark_dead` reads `_ai` / `_insystem_warp_transit`
  as attributes; C2 reads `_life_time`, `_containing_set` and `_dead`
  through the replicas: row, else dict, else the attribute). C3 refuses
  with TypeError, and EVERY C3 raise site sits inside the walk's existing
  `except Exception` swallow, logged and dropped: the visible-damage entry
  (`"visible damage advance"`), the blast (`"internal blast"`), a growing
  wound (`"grow warp core wound"`) and the breach detonation, whose mount
  moved inside `"spawn warp core shockwave"` (the deleted body read it just
  before that `try`; a new wound's own mount refuses in `"start warp core
  wound"`). So a row-less object can never abort `cb.damage_sys`, and K1 /
  K2 are never skipped for it (tests/unit/test_native_damage_queues.py,
  the row-less tests).

### 6.3 SDK-observable order to keep

- Tick position (§6.1), with `step_memo.forget()` between stages.
- In a death: `begin`'s S1 draws, the death script (P scope),
  `ET_OBJECT_EXPLODING`, SPLASH; per blast `rand(10)`, the point (S2 if
  damaging, P otherwise), the scale (S1 ×2 if damaging, P otherwise),
  `AddDamage`; the same blasts on the same tick in the same order.
- `_mark_dead`'s order (§6.2 1-4), LostFocus before SetInactive per node,
  no `ET_AI_DONE` on death.
- The release order of SDK instances in `release_tree` (unchanged: Python).
- Every swallow kept, none added; an exception escaping a swallow aborts
  the walk where Python's loop would have propagated.

### 6.4 Risks

- A handler that mutates a list mid-walk (begin, forget, retire,
  `SetLifeTime` on another object, a blast's `AddDamage` zeroing a critical
  system): every quirk in §6.1 is a named vector case (R6).
- `iter_ships()` order vs the native roster (checked).
- The `death.cascade` / `death.mark_dead` / `death.clear_locks` profiler
  sub-scopes: kept if the frame profiler can push a scope from C, else they
  fold into `death.ship` (a perf-register note).
- Visible damage's budget (Q1).

## 7. Track D — effects

### 7.1 Current mechanism (code-read)

- **P:** `presentation_rng._rng = random.Random(0x9E5E17)`
  (`presentation_rng.py:38`); `rand` / `random` / `uniform` / `gauss` /
  `randrange` / `reset` / thread-local `scope()`. Callers: hit feedback,
  smoke, particles' `_seed` (`particles.py:66`), death cascade, crew speech,
  idle gestures, viewscreen static, NanoFX compat, minor contact,
  `App.g_kSystemWrapper.GetRandomNumber` and `GetRandomPointOnModel` inside
  a scope.
- **VFX lists:** `hit_vfx._active` (`hit_vfx.py:31`; ages and prunes at
  0.7 / 3.2 s), `shockwaves._active`, `warp_in_flash._active` (age with a
  1e-9 slack; advanced in `GameLoop.tick`), `explosion_lights._sequences` /
  `_active` (births at the ship's CURRENT position), `camera_shake._energy`
  / `_phase`. Feeds built in Python every frame
  (`host_loop._build_shockwave_render_data:1816`,
  `_build_warp_in_flash_render_data:1835`, `_warp_in_flash_params:1862`,
  `_build_hit_vfx_render_data:1877`, `_build_particle_render_data:1920`,
  `_build_explosion_light_render_data:1574`, the last called from the
  native `torpedo_feed`, `native_combat.py:10652`).
- **Particles:** `AnimTSParticleController` (`particles.py:22`) with
  setters, key lists, a tolerant `__getattr__:130`; registry `_active`,
  `advance:233` (`_effect_age += dt`; keep while `<= _effect_life_time` or
  `has_live_particles()`), `_descriptor_for:260`. `_tickables` and
  `register_tickable` have **no caller** anywhere (grep of `engine`,
  `tools`, `tests`, the root shims). `active()` is read by
  `part_severance.py:383` and `hull_breakup.py:265`.
- **Effect drain:** `effect_queue.py`: state `:417-424`, `deferring:427`,
  `scope:435`, `session:482`, `session_ended:523`, `boundary:532`,
  `flush:650`, `_drain:690`, `_resolve:735`, `_subject_gone:762`,
  `_DELIVER:994`; a `_PyQueue` fallback (`:267`) for a host without the
  queue binding.
- **HIT_PRESENT:** `combat.py:922` emits it; delivery `_hit_present:952` →
  `hit_feedback.present:248` → `dispatch:258`: classify; shield flash;
  `_hull_impact_visual:549` (spark params, rock check, `world_to_body`,
  `hit_vfx.spawn`); `hull_hit_smoke.maybe_emit` (rock / level / normal
  gates, a 0.5 s throttle keyed `(id(ship), id(source))` before the P roll,
  `_emit_smoke` → SDK `CreateSmokeHigh` in scope); audio edge
  (`_audio_should_play:192`, keyed `(id(ship), severity)`) →
  `_play_audio:487` (SDK picker in scope); player camera kick; decal
  (0.2 s throttle keyed `(id(ship), wclass)`) and plating wear
  (`hull_wear.accumulate_phaser` / `flush` / `send`, `hull_wear.py:101-155`,
  each send → `hull_breakup.after_wear`); severance
  (`damage_eligibility.is_eligible`, `world_to_body`,
  `part_severance.record_hit`).

### 7.2 Native design

**D1 P, re-sequenced (decision 3).** A small native generator in
`native/src/host/presentation_rng.{h,cc}` (xoshiro256** seeded by
splitmix64 from the int seed; our design), main thread only:
`rand(n)` (0 for n ≤ 0, unbiased bounded draw), `random()` (53-bit),
`uniform(a, b)` (`a + (b - a) * random()`, Python's formula), `gauss(mu,
sigma)` (Box-Muller with a cached second value, cleared by `reset`),
`randrange(*args)` (Python's argument rules and errors), `reset(seed)`,
`state()` (an opaque tuple of ints, for "did it move" tests) and a
**test-only** `script(values | None)`: while set, each draw returns the
next scripted value mapped into its range (rand: `v % n`; random: `v`),
so a structural recording and its replay see the same draw outcomes
whatever the generator (§9 R9). `presentation_rng`'s API and `scope()` are
unchanged; its functions forward to C. `getstate()` users in tests move to
`state()`. P's tests and every test that pins a P value are re-recorded
once in D1's commit, the ruling named.

**D2 VFX tables and feeds.** `native/src/host/vfx_tables.{h,cc}`: hit VFX,
shockwaves, warp-in flashes, explosion lights (sequences + blasts),
camera shake. Each entry holds doubles, the Set handle (the
`_containing_set` row), the iid and body anchors. Ageing at today's call
sites with Python's arithmetic (exact-FP list). Explosion-light births
read the ship's current world position from the store through its row.
The feeds are built in C from the tables and the native frames table
(`_beam_frames`, as `beam_feed` / `torpedo_feed`), deleting the five
`_build_*` builders; the `warp in` dials are pushed on change. Python
modules keep their names as thin bindings (`spawn`, `register`,
`register_at`, `advance` (for tests), `snapshot` / `render_data` /
`active` readbacks, `reset` hooked into `reset_mission_state`).
`WarpFlash_Create` returns a small handle object (the SDK discards it:
`Actions/EffectScriptActions.py:41`). New readback bindings:
`hit_vfx_debug`, `shockwaves_debug`, `warp_in_flashes_debug`,
`particle_emitters_debug`.

**As built (Task D2; our design unless labelled).** `native/src/host/
vfx_tables.{h,cc}` and `vfx_bindings.{h,cc}` (both exact-FP). The spawn
rules, each recorded as accepted at the D2 review:
- **copy at spawn**: a hit's points become doubles when it is spawned, so a
  caller that later mutates its `TGPoint3` moves nothing;
- **set at spawn**: the set is the row handle the entry was spawned in (a
  warp-in flash captures it then; explosion births read the ship's set at
  birth, as `_bear` did);
- **an iid is refused at spawn unless it is an InstanceId** (or None):
  `hit_vfx.spawn` raises TypeError (the D+E iid rule below);
- **unplaceable**: an entry whose set the frames table cannot place is
  dropped from the feed and counted (`vfx_feed_counts`): only the last
  ≤3.2 s of leftovers in a set the SDK deleted live (E8M2) are lost;
- `hit_vfx.reset` (and the other tables' resets) run at the mission swap
  (`reset_mission_state`) and per test;
- the five `host_io` VFX setters are deleted: the feeds push from C.

**D3 particle records.** `AnimTSParticleController` / `Spark` / `Debris`
keep their Python classes (the SDK calls `*_Create`, setters, keys,
`EffectAction.Play/Start/Stop`, `GetController`) with a non-GC
`ParticleRecord` token in `__dict__` (8a's `TimerRecord` precedent: not a
mirror row; the kind field is full). Setters and key adders are C fixed
method descriptors writing the record; the tolerant `__getattr__` stays
Python on the class; `_library_kind` / `_native` stay Python. `_emit_from`
is kept in the controller's `__dict__` (a strong, GC-visible reference) and
the record holds only its row handle (or the point): see D3 As built. `_seed` is a P draw in the record's init (same position in
construction). The registry (`register` / `deregister`, identity), the
advance and prune rule (`_effective_stop_age`, `has_live_particles`,
`_duration` when set) and the descriptor (attach through the row iid and
the store velocity; the wreck-site fallback from the store) are C. The
registry keeps the controller objects in order so `active()` returns them
(`part_severance`, `hull_breakup`). `_tickables` and `register_tickable`
are deleted.

**As built (Task D3; our design unless labelled).** `native/src/host/
particle_core.h` (the numbers and rules, gtest) and `particle_records.
{h,cc}` (exact-FP). The record (`_prec` in the controller's `__dict__`) is
NOT GC-tracked and holds no Python object. `SetEmitFromObject` /
`AttachEffect` store the object in the controller's `__dict__` (`_emit_from`
/ `_attach_node`, GC-visible: `part_severance`, `hull_breakup` and the
kind:native spawn read them) and classify it in the record by row handle
(D3 review c2). **The row-less emit-from rule** (D3 c1, as corrected at
the D3 review): an emitter whose emit-from object has no Object row stays
at its emit position; no per-frame `GetWorldLocation` call. Stock passes
the ship or a bare point, so stock is unchanged. A mod emitter on a
SUBSYSTEM is mapped once, in `fx_api._emit_source` (D6): its parent ship
plus the subsystem's body-frame position, attached through the ship's
instance. A controller whose ship's session-map value is not an
InstanceId draws no emitter and is counted `particles_iid` (the iid rule
below).

**D4 the effect drain (r-8's D1).** `native/src/host/effect_drain.{h,cc}`
owns `depth`, `sessions`, `draining`, `boundary`, `held`, `errors`,
`epoch`, counts. `deferring()`, `flush(boundary)`, `boundary()`,
`session_ended()`, `reset()`, `counts()` become C functions bound into
`effect_queue` (no Python frame); `scope()` / `session()` stay thin Python
context managers over C enter / exit calls (they need `yield`).
`_PyQueue` is deleted (configure-first: the queue binding always exists).
The drain loop, exactly:
- take a batch; resolve its kernel handles through the 7e row-object
  table before any delivery;
- per entry: epoch moved → return; resolve failed → `skipped_gone`; a
  damage kind on a non-boundary flush → `held`; the gone rule (§7.1) from
  `obj_deleted` (row) or `__dict__["_deleted"]` (no row) through the
  C-API; count; deliver;
- nested: a flush inside a delivery takes only what was appended since,
  and delivers it before the outer batch continues;
- at the outermost end: re-post `held` in order if the epoch is the same;
  the errors list → strict (`_strict()`, a Python call only when errors
  exist): the first raised with notes, else logged.
HIT_PRESENT is delivered natively (D5). Every other kind calls
`_DELIVER[kind](*ops)` under the `"delivery"` native context:
`effect_queue._drain` was a Stage 4 exit DRIVER, so its deliveries move to
`("<native>", "delivery")` and `_drain` leaves `DRIVERS`; `effect_queue.
flush` leaves `REMAINING` (it is C).

**As built (Task D4; our design unless labelled).** The rules are
`native/src/host/effect_drain_core.h` (Python-free, gtest `EffectDrain`),
bound by `effect_drain.{h,cc}` (exact-FP list for the Debug -O2; no float
arithmetic). `effect_queue`'s `deferring` / `flush` / `boundary` /
`session_ended` / `reset` / `counts` ARE the C functions (`effect_*`);
`scope()` / `session()` stay Python over `effect_scope_enter/exit` /
`effect_session_enter/exit`; `_drain`, `_resolve`, `_subject_gone`, `_close`,
`_end_session`, the state globals and `_PyQueue` are deleted, and the K1
session reads the C state directly (no effect_queue global). The kind
families (`*_KINDS`, `_SUBSYSTEM_SUBJECT_KINDS`) are read from C
(`effect_kind_families`), never kept twice. `_DELIVER`, `_strict` and
`_logger` are looked up on the module at each use (R8). The gone rule: the
Object row's `obj_deleted`, else `__dict__["_deleted"] is True` (the A+B
carry); a subsystem subject's ship by a PORT of `_owning_ship`'s walk (the
method lives on; a parity test ties the two, D6)
(attribute reads of the owned `_parent_ship` / `_parent_subsystem`; a
patched `_owning_ship` is not seen, the state-read rule), only when the
subject's type has an `_owning_ship` at all. Resolve: a native operand of a
freed or re-slotted row skips the entry; a referent with no `__dict__` is
treated as gone (the deleted Python raised AttributeError there). Each
delivery pushes `"delivery"`, so a session's end inside the K1 body (which
pushes `"engine"`) delivers under `"delivery"`, innermost. An empty queue
outside a delivery is a no-op flush. D5's seam: `set_native_body(kind,
body)` (TEST-ONLY `effect_drain_set_test_body`, reset through
`IN_FLIGHT_RESETS`). The drain's Python references (held, errors) live only
inside a flush. R8 replayed unchanged.

**D5 HIT_PRESENT native.** `native/src/host/hit_present.{h,cc}`, called by
the drain with the decoded operands (no Python decode). In today's order:
1. classify (the C++ twin of `classify`; hull condition from the row);
2. shield flash: the absorbed fraction, `obj_iid`, the body anchor,
   `push_shield_hit` (the host's own body, as K2's drain uses);
3. if severity ≠ SHIELD: the hull visual (spark params, rock flag
   `is_rock`, `world_to_body`, D2's hit-VFX append); the smoke gates
   (weapon threshold, rock, effect level constant HIGH pushed once, normal,
   the throttle keyed by `(ship handle, source handle)`, then the P roll,
   iid, `world_to_body`) → callout `hull_hit_smoke._emit_smoke(ship,
   body_point, body_normal)` only on a passing roll;
4. the audio edge (keyed `(ship handle, severity)`; game time from the
   timer table) → callout `hit_feedback._play_audio(severity, point,
   weapon_type)` only on an edge;
5. the camera kick when the ship row is `player_handle` and severity ≠
   SHIELD (D2's camera-shake state);
6. the decal (throttle keyed `(ship handle, wclass)`; the host's decal
   body) and the plating wear: `hull_wear`'s pending table native (per
   ship row: accumulate a phaser tick in the body frame, flush on an emit,
   send for other weapons; the host's `hull_damage_add`), each send →
   callout `hull_breakup.after_wear(ship, iid)` under `log_swallowed(
   "hull_breakup.after_wear")`, the wear block under `log_swallowed("hull
   wear")`; `hull_wear.drain` (per frame, `host_loop.py:11557`) becomes
   the native walk over the same table with the same callout;
7. severance: `obj_eligible`, iid, `world_to_body` → callout
   `part_severance.record_hit(ship, iid, body_point, absorbed_hull)`.
`present`'s swallow: an Exception escaping a callout ends the body and is
logged through `dev_mode.log_swallowed("hit_feedback.dispatch", e)`.
`hit_feedback.dispatch` / `present` / `beam_contact` /
`_hull_impact_visual` / `use_instances` / `delivery_instances` are deleted
(the row iid replaces the map handover). The source guard
(`tests/unit/test_presentation_source_guard.py`) moves to a native check:
the HIT_PRESENT and particle bodies never call the S1 / S2 bindings, and
the module list follows the code that left.

**As built (Task D5; our design unless labelled).** `native/src/host/
hit_present.{h,cc}` (exact-FP list) attaches its body with
`effect_drain::set_native_body(HIT_PRESENT)` at the extension's load; the
Python half is `hit_feedback._install_native()` at import
(`_h.hit_present_install(callouts, constants, severities, weapons,
TGPoint3, hull_wear)`), each callout a (module name, attribute) looked up at
its call. The rows read: the ship row's `_hull` (classify), `obj_iid`
(`has_instances` gates it; A1's -2 raises TypeError where the deleted
Python's first host_io call with it did, D2 review Low-3), `obj_eligible`,
`is_rock`, `_containing_set`; the camera kick reads `Mirror::player()`. A
row-less ship has no hull, instance or player (test doubles only). The VIEW
shift (`_mesh_xyz`) is the instance's own sim-source `sim_view_offset` (the
frame its translation is in), new `mesh_queries::view_offset`: equal to
`frames.view_offset` except between a view change and the next sync push.
The game clock is `float(App.g_kUtopiaModule.GetGameTime())` through the C
getters, 0.0 on an Exception. The throttles key by row handle (Q4; a
row-less object by address). `hull_wear`'s pending table is C (insertion
order, the ship held strongly, `hull_wear.drain` / `reset` /
`pending()` the C functions; its drain walks a snapshot as Python's
`list(items())` did); `PHASER_RATE` / `COLLISION_MIN_HULL_DAMAGE` are read
from `hull_wear`'s module dict at use; every other constant is pushed once.
K2's rests present through the same `hull_impact_visual` (E1 review M4; the
target row's fields copied before any callout, M1); the spark constants
left `combat_k2_present_constants`. `classify` / `spark_params` /
`shield_impact_intensity` / `hull_wear.wear_for_hit` stay as bindings of the
body's rules. Deleted: `dispatch`, `present`, `_hull_impact_visual`,
`use_instances`, `delivery_instances`, `_audio_should_play`, `_mesh_xyz`,
`_structural_hit`, `hull_hit_smoke.maybe_emit`, `hull_wear._pending`,
`accumulate_phaser`, `flush`, `send`; `effect_queue._hit_present` raises
(the slot keeps `_DELIVER` indexed). The observer reports `hit_present`
(the decoded inputs, by keyword), `hit_shield`, `damage_decal_add`,
`hull_damage_add(_body)`, `hit_present_done`, and the shared
`world_to_body` / `hit_vfx`; `k3_fight.spy_hits` / `spy_presentation`
rebuild the base rows from them (a HIT_PRESENT's rows plain, a K2 rest's
RestRows, told apart by the marker that preceded them). The drain's
TEST-ONLY body saves and restores the body it displaces (D4 review Minor
1) and takes an optional stand-in `fn(*operands)` for tests that stub every
delivery; an empty flush with errors left from before a reset inside a
delivery drops them as Python did (D4 review Minor 2). R9 / R8 / R10 / R11
replayed unchanged.
D5 review (fixed at D6): the ship row's fields are COPIED at the body's
start and `obj_eligible` re-fetched by handle at the severance step, so no
pointer into the mirror's Object table is held across a Python callout
(Important 1); the instance id is read ONCE, at the body's start, where the
deleted Python re-read `ship_instances.get(ship)` at each step -- a callout
that re-realised the struck ship mid-body would leave the later steps on the
old instance; no stock callout does (Minor 3, our design). `InstanceId` is a
value: equal and hashed by `(index, generation)`, so the fresh object each
callout gets matches the session map's own (`hull_breakup._split`'s guard,
`_part_labels`; Minor 1). A value names one instance only within one
renderer World: `init` / `shutdown` replace the World and restart its
generations at 1 (production inits once per process; tests reset their
iid-keyed state per test). The hash and compare are the type's own C slots
(`native/src/host/instance_id_type.{h,cc}`: `tp_hash` mixes the packed
`index << 32 | generation`, `tp_richcompare` compares both fields, another
type is NotImplemented), not pybind11 methods: the iid keys per-frame dicts
and sets (Track D+E review Important 1; Minor 2). The install checks the hard-coded Severity, weapon
and transition codes against Python's values; the swallow hands
`log_swallowed` the exception with its traceback (Nits 2, 3).

**The golden scenes' presentation spies are retargeted, not dropped.**
`tests/helpers/k3_fight.py` `spy_hits:282` (wraps `hit_feedback.present`)
and `spy_presentation:371` (wraps `hit_vfx.spawn`, `host_io.shield_hit`,
`hit_feedback.beam_contact`) lose their targets in E and D5. A test-only
native observer (`_h.presentation_set_observer(fn)`, the
`aitree_set_walk_observer` precedent) reports each HIT_PRESENT's inputs,
each hit-VFX append, each shield hit and each K2 rest's inputs; the spies
rebuild **the same row tuples** from it, so `tools/golden_ab.py`'s tip
side (which runs its own tree's helpers) produces rows comparable with
the base's. No row changes shape.

**As built (Track D+E review; the iid rule, our design).** ONE rule for an
iid that is not an InstanceId (row value -2, "present, not an InstanceId";
only tests make one: every production iid is a `create_instance` result):
**each producer keeps the outcome the deleted Python had for it**, so a
producer the deleted Python routed through a raising `host_io` call
raises, and one that did not, does not:
- `hit_vfx.spawn` raises TypeError (its own argument check; host_io's
  setter raised);
- HIT_PRESENT raises TypeError at its first renderer step, inside its
  swallow: what was presented before stays, the rest of that hit is
  skipped (D2 review Low-3);
- K2 rests present it as "no instance": no anchor, no shield splash (the
  kernel's iids table marks it bad; its trace takes the sphere tier, as the
  Python trace's error fell back);
- particles drop the emitter and count `particles_iid` (the deleted feed
  skipped it);
- C3's internal blast hands the map value to `hit_vfx.spawn`, which
  raises inside the blast's swallow.
A new native producer copies the nearest deleted Python's outcome; with
none, it drops and counts. Unifying K2 on drop-and-count was not done: its
"no instance" outcome is pinned by the K2 dispatch differentials (launch
tier).

**Two doors into the hit-VFX table (as built; our design).** HIT_PRESENT
and K2 rests append through `vfx::hit_append` (the presentation observer
reports it; a patched `hit_vfx.spawn` is not seen). C3's internal blast
calls `engine.appc.hit_vfx.spawn` by name at each blow-out point
(`damage_queues.cc` `blast`): `k3_fight.spy_presentation`'s `spawn_spy`
sees it (the observer does not), and a patch is obeyed. The golden rows
match the base's because `spy_presentation` installs both. It stays a
Python call: routing it through `hit_append` would move its golden row
from the spawn spy to the observer (where the RestRow marker of a
preceding body would claim it), which only the golden A/B can check.

### 7.3 SDK-observable order to keep

- P is presentation only: the falsifier
  (`tests/integration/test_presentation_rng_falsifier.py`) stays green;
  S1 / S2 draws are untouched.
- Inside HIT_PRESENT, the callouts in today's relative order (smoke before
  audio before kick before decal / wear before severance), and only on the
  same gates.
- The drain's delivery order, nesting, hold and epoch rules.
- SDK recipes called inside `presentation_rng.scope()` as today.

### 7.4 Risks

- **Throttle keys** move from `id()` to row handles: a recycled `id()`
  inherited a stale stamp, a recycled handle never does (7e handles carry
  a generation). Cosmetic for audio, decal and smoke; `hull_breakup`'s
  gameplay throttle stays Python and keyed as today. `hull_wear`'s pending
  entry holds the ship strongly, so its id could not be recycled: no
  difference (Q4).
- The row iid must equal the session map at every HIT_PRESENT (A1 audit).
- Feed goldens (`tests/fixtures/render_goldens/`, "lights" includes
  explosion lights whose non-damaging sizes draw P) move with D1: the one
  re-recording of decision 3, named.

## 8. Track E — K2 resting contacts with no Python

### 8.1 Current mechanism (code-read)

`native_combat.k2_phasers:10339` → `run_k2:10254` → `_run_k2`: one
`combat_k2_next()`, then `combat_k2_drain()` presents shielded rests
natively (the host's `k2_present_rest`, `host_bindings.cc:4461`, shield
splash only) and returns the rest; `_k2_present_batch:10206` calls
`_k2_present_rest:10236` → `host_loop._phaser_contact:1178` →
`hit_feedback.beam_contact:611` → `_hull_impact_visual` for each unshielded
rest, counting `k2_present_python`.

### 8.2 Native design

The drain presents unshielded rests too: `_phaser_damage_for_tick ×
PHASER_INTENSITY_SCALE[level]` (constants sent once with
`_k2_send_present_constants`), spark params (thresholds sent once), the
rock flag, `world_to_body` and D2's hit-VFX append, through the same
native body D5's hull visual uses. `_k2_present_batch`, `_k2_present_rest`,
`_k2_points`, `host_loop._phaser_contact` and `beam_contact` are deleted;
`k2_present_python` is pinned at 0; a rest naming a freed object is
skipped and counted, as `k2_present_gone` is today. `tests/helpers/
oracle_k2.py`'s rest presentation (it calls `beam_contact`) is cut: K2's
presentation is held by the K2 rest vectors (R11), its damage by the K2
differential as before.

**As built (Task E1).** `native/src/host/k2_present.{h,cc}` (exact-FP
list) presents every drained rest; `combat_k2_drain` returns nothing and a
TEST-ONLY `combat_k2_rests()` reads the queue. The bank's `_max_damage`,
`_max_damage_distance` and `_damage_radius_factor` are read from its row
(state reads, the one patch rule: a patched `GetDamageRadiusFactor` is no
longer called at the drain). New counts: `k2_present_gone` moved native, and
`k2_present_unpresentable` (our design) counts a rest the drain cannot
present and draws nothing for: its shields answer unknown (the deleted
Python evaluated `combat.shields_block`), a power level that indexes no
intensity (Python raised `IndexError`), an instance with no view offset.
**Two view-offset rules for the shared hull visual (as built; Track D+E
review Minor 3, NOT unified).** K2 rests shift by the target set's
`frames.view_offset` captured at the session's begin (`k2_beams.cc`
`queue_contact`), and "no entry for the set" is unpresentable; HIT_PRESENT
shifts by the instance's own `sim_view_offset` (`mesh_queries::
view_offset`), and a missing one is a zero shift. They differ only when the
view or the set changed in the frame before the sync push (a dash hand-off,
a set-to-set arrival): a K2 rest's anchor and splash are then off by the
view delta for that frame. Moving K2 onto `sim_view_offset` leaves R11
unmoved, but `test_native_present_queue.py`'s `shift` cases pin K2 bit-exact
to the deleted Python's set-offset formula with a set offset the instance
does not carry, so they would fail; that file is launch tier, so the change
waits for a ruling.
A Python error inside the drain (only `walk.live` or the test observer can
raise there) ends it at once; the deleted batch presented the others first.
The oracle keeps a rest's INPUTS (`oracle_k2.rest_contact`, a no-op hook)
so the differentials still compare each rest by its arguments
(`k3_fight.spy_rest_contacts`); its presentation is cut. The golden spies
read the TEST-ONLY presentation observer (`presentation_observer.h`:
`k2_rest`, `shield_hit`, `world_to_body`, `hit_vfx`), the rows unchanged;
a rest's shield / VFX rows are `RestRow`s, kept by the golden rows and left
out by `compare_calls`.

## 9. Stage-start recording plan (Task 0: before ANY code change)

All recorded from `1127a7a2d`'s Python, by recorders committed in Task 0.
Files are generated (`--record`), never hand-edited, gzipped with mtime 0
and no stored name when over ~200 KB (8a / 8c ruling), compared on the
decompressed text, each with a completeness test. Objects appear by label,
never `id()` or a handle; floats by `.hex()`. Each recorder is shown to
catch planted mutations (cp-backed, diff-verified restore) before its
vectors are committed. **P values are never recorded as values**: P draws
are recorded as `(method, args)` events, and P-dependent outcomes are
recorded with P **scripted** (R9), so no vector needs re-recording when D1
replaces the generator.

| # | Contract | File | How |
|---|---|---|---|
| R1 | 7c AI walk vectors, filtered | existing `tests/fixtures/ai_walk_vectors/` (unchanged bytes) | `ai_walk_vectors.check` gains the fixed filter (drop `call` / `ret` / `raise` lines named `cond.SetActive` / `cond.SetInactive`), applied to BOTH the stored vector and the live log; replayed green on today's code. The recorder's two instance wrappers (`tests/helpers/ai_walk_vectors.py:461-463`) are removed in B-E3, not now. |
| R2 | AI edge and builder vectors | `tests/fixtures/ai_edge_vectors.json.gz` | the `ai_walk_vectors` recorder over directed scenes: Activate order on a ConditionalAI edge; a condition shared by two nodes; a mid-walk rebind before the GotFocus flush; LostFocus then latch clear; `ClearAI` on a Warp leaf (collisions re-enabled); the HelmMenuHandlers graft (`ClearAI(0, old)` then re-activation); a root ending `US_DONE` (installed / not installed / no `ClearAI`); BuilderAI with a diamond, a cycle, a missing function, a `None` root; a condition with a `__bool__` instance; an `_AIScriptInstance` focus. |
| R3 | Row-init vectors | `tests/fixtures/ai_row_init_vectors.json.gz` | for each stock AI / condition class: a fresh row (every field's value and set bit via `combat_get_*` over the row's field list) and `__dict__` keys with value types; every row after a FedAttack and a NonFedAttack build (`sdk_ai_world`); the `GetID` / `GetObjID` sequences as offsets from the side's bases. |
| R4 | EvalFunc verdicts | `tests/fixtures/evalfunc_memoisable_vectors.json` | `_memoisable_evalfunc` over every EvalFunc the SDK CreateAI modules and the engine define (the 458 of `ai_driver.py:261-266`): qualified name → bool. |
| R5 | Construction census "before" | perf register (Mark's consent) | Release FedAttack build + activation: ms, host calls, tracked objects. |
| R6 | Death and lifetime schedules | `tests/fixtures/death_schedule_vectors.json.gz` | new `tests/helpers/death_schedule_diff.py` (the 8a fuzz style, ships labelled by creation order, automatic gc off): `ship_death` (begin / advance / forget / retire / hulk cap), `death_cascade` (blasts, sound throttle, final), `object_lifetime`, `subsystem_cascade`, `rocks.death` countdown; ops include handlers that begin another death, forget the dying ship, retire another, `SetLifeTime` on another, a blast whose `AddDamage` zeroes a critical system, a raise, a GC-driven delete. Trace per tick: each callback `(tick, list, kind, label)`, the S1 / S2 state digests after each, P draws as events, the end tables. With real AI trees on a few ships, the death's AI teardown trace: LostFocus / Deactivate calls in order, `ET_OBJECT_DESTROYED`, no `ET_AI_DONE`, finaliser order of the released SDK instances, broadcast handlers and processes removed. Also the lock-scan order against `iter_ships()`. |
| R7 | Damage-system queues | `tests/fixtures/damage_queue_vectors.json.gz` | breach / visible damage / internal blast with `fake_instances` and a `host_io` + renderer spy (`hull_damage_add`, `damage_decal_add`, `ray_trace_mesh`, `world_to_body`), the injected `clock` for the budget, `after_wear` calls. |
| R8 | Effect drain | `tests/fixtures/effect_drain_vectors.json.gz` | new `tests/helpers/effect_drain_diff.py`: kinds with stub `_DELIVER` bodies (monkeypatched table entries) that post, flush, open a session, call `boundary()`, call `reset()`, raise `Exception` / `BaseException`; native entries naming freed objects; the gone rule by `_deleted`; strict and non-strict; trace = delivery order, counts, held re-posts, the raised error and its notes. |
| R9 | HIT_PRESENT structure | `tests/fixtures/hit_present_vectors.json.gz` | a corpus of `dispatch` inputs (shield / hull / critical; phaser LIGHT / phaser / torpedo / collision / None; rock; player / not; eligible / not; instance / none; normal / none; repeated contacts for every throttle) with P scripted: the ordered log of `shield_hit`, hit-VFX spawn args, `world_to_body`, `damage_decal_add`, `hull_damage_add` (through `hull_wear`), camera energy after, every callout with its arguments (`_play_audio`, `_emit_smoke`, `after_wear`, `record_hit`), every P event. |
| R10 | VFX tables and feeds | `tests/fixtures/presentation_feed_vectors.json.gz` | scripted scenes over hit VFX, shockwaves, warp-in flashes, explosion lights (incl. a ship that moves between births), camera shake and stock particle effects: per tick the end tables and the five feeds' normalised output from today's `_build_*` (frames included); particle seeds masked (they are P), `test_stock_particle_output_unchanged.py` kept as is (it already drops `seed`). |
| R11 | K2 rests | `tests/fixtures/k2_rest_vectors.json.gz` | K2 sessions over a scripted fleet (`k1_fight`'s scene helpers, headless, `fake_instances`): per drained rest its inputs and its effects (hit-VFX spawn args, `shield_hit`, `world_to_body`), and `k2_present_python` / `_gone` counts. |
| R12 | Death-scene perf "before" | perf register (consent) | B2d Release capture (`perf-register.md` baseline). |

The golden scenes need no recording (they are code); their base is
`1127a7a2d`. R5 and R12 are launches: the controller asks Mark; without
consent they are skipped and the stage has no "before" for those rows.

## 10. Checkpoints

**Checkpoint 1 (after A + B; headless, no Mark):**
- `tools/golden_ab.py --base 1127a7a2d`: every scene identical;
- R1 (all non-launch cases), R2, R3, R4 replay;
- the AI focused set (plan) and the tree guards green.

**Checkpoint 2 (after C; headless, no Mark):** the same, plus R6 and R7.

A moved scene or vector stops the stage: diagnose (for a golden move,
gen-2 GC pass ticks first), then Mark rules (ruling 5).

## 11. Verification

**Per task (non-launch):** the plan's focused files (each grep-checked
for launches), the tree guards (`tests/docs`, `test_path_indirection`,
`test_install_write_guard`, `test_gate_tiers`, `test_owned_field_guard`,
the 7b ledger and in-place guard, the C++ ratchet), `test_c_getters.py`
when a `c_getters` table changes, gtests (`ctest -R` the new suites).

**Quiet pins (non-launch, new):**
- `test_ai_walk_nothing_due_no_python.py` extended: an edge-only walk on
  the stock trees makes no CPython call;
- `test_native_death_walk_quiet.py`: a `cb.death` with dying ships and no
  due blast enters no Python;
- `test_native_vfx_quiet.py`: `cb.vfx` and the feeds enter no Python;
- `test_native_effect_drain_quiet.py`: an empty drain enters no Python;
- `test_hit_present_native.py` (`test_a_hit_with_no_gate_open_enters_no_python`):
  a HIT_PRESENT with no callout gate open enters none.

**Stage end (controller; Mark):**
- golden A/B against `1127a7a2d`: identical;
- every vector replays (R1-R4, R6-R11 and the 7c launch digests);
- the launch tier (the controller's list; suggested: `test_golden_fights.py`,
  `test_native_ai_ab.py`, `test_ai_walk_vectors_launch.py`,
  `tests/host/test_wings_tree.py`, `tests/host/test_qb_km_targeting.py`,
  `tests/host/test_native_k2_differential.py`,
  `tests/host/test_native_beam_feed.py`, `test_stage4_exit_no_python_ship_pass.py`
  (with a death window added), `test_stage3e_stock_counters.py`,
  `test_presentation_rng_falsifier.py`, `test_ai_freed_after_scene.py`,
  `test_quickbattle_end_frees_battle.py`, the render-golden tests);
- Release captures: construction census and the 128-ship dip
  (vs R5, SIG-243/248), B2d (vs R12), `combat_stress` 128 (`cb.vfx`,
  `cb.death`, `cb.damage_sys` → ~0 steady; `cb.phasers` − `k2.compute`
  down; `cb.render_data` down; `sim.effects` not worse) → a new SIG;
- the merge gate when Mark says merge;
- Mark's live check: E1M1; a Quick Battle with wings and End; E2M0 / E3M1
  (conditions); a helm override (`OverrideAIInternal` → `ClearAI(0)`); a
  ship death (throes, blasts, final barrage, hulk, the 9th-hulk eviction);
  E7M1's freighter (`SetLifeTime(4.0)`); E1M2's Haven and asteroid death
  scripts; E3M2's probe; a warp-core breach; unshielded phaser rest sparks;
  torpedo hull smoke and sounds; E3M5 KillGonDev (the hold).

**As built (Task D6; our design).** The exit check's death window
(`test_stage4_exit_no_python_ship_pass.py`, a launch file, edited only):
the same two ships (`Friend-2`, `Enemy-3`) are destroyed on the traced
window's first tick in both runs, through the `]` key's path
(`DestroySystem` of the hull), with a fixed 0.75 s death and blast plan
standing in for the S1 rolls, so the throes, the blasts, the final barrage,
the end of the throes and the hulk all run in the window; a death's own
Python is the same in both runs, a pass over the fleet inside one grows and
is named. The presentation source guard's final list adds the D2 thin
modules (Python) and `k2_present.cc` / `vfx_tables.cc` / `vfx_bindings.cc`
(native, drawing no stream at all). R8-R11's recorders (`--record`) and
recording-run tests are removed: the Python they recorded is deleted
(Stage 8's end precedent); the replays stay.
CLEANUP-C did the same for R2 (AI edges), R3 (AI row init), R4 (EvalFunc
verdicts), R6 (death schedule) and R7 (damage queues): each now drives
native code (Tracks A, B, C), so a recording would write native output.
`tools/record_ai_edge_vectors.py` and `tools/record_ai_row_init_vectors.py`
are deleted, `tools/record_evalfunc_verdicts.py` keeps only the corpus the
replay rebuilds, the R6 / R7 helpers lose `--record`; every replay stays
and no vector moved.
D3 review Low-1: a NanoFX `CreateControllerFX` emitting from a SUBSYSTEM
(mod-only) is mapped once, in `fx_api._emit_source`, to its parent ship
with the subsystem's body-frame position as the emit position, so it
follows the ship's instance at the mount with no per-frame call (the
deleted feed asked `GetWorldLocation` each frame and ignored `vEmitPos`;
the mount is now read at creation: our design).
E1 review: a rest whose pinned bank or target has lost its mirror row is
counted `k2_present_gone` (it raised a logic_error out of the combat step,
M3); the first `k2_present_unpresentable` since the counts' reset is
returned by `combat_k2_drain` and logged once through the K2 refusals'
line (M2); `host_loop._phaser_damage_for_tick` is deleted (M5, engine-dead;
`oracle_k2` keeps the text).

## 12. Cross-cutting risks

1. **GC timing** (§4.4): the likeliest golden mover. Diagnose first.
2. **The golden spies** (§7.2): if the observer's rows differ in any field,
   the A/B reports a difference that is the harness, not the game; the
   spies' retarget is reviewed against the base helpers line by line.
3. **Exit-check attribution:** the drain's deliveries under `"delivery"`;
   the C walks of track C push none; the launched exit run confirms.
4. **Callouts re-entering the walks** (a callout that begins a death,
   arms a breach, posts effects, flushes): each table's quirk is a vector
   case; no walk holds a raw pointer into a table across a callout.
5. **Test churn:** ~9 test files read `hit_vfx._active` / `snapshot`, ~11
   read `explosion_lights._active` / `_sequences`, 2 `shockwaves`, plus the
   P pins and the drain's internals; they move to readbacks in their
   track's tasks.

## 13. Rejected

- **A bit-exact MT19937 P** (decision 3).
- **Death or lifetime as effect-queue kinds** (decision 1: the tick
  position is gameplay).
- **"N rows in one call" for construction** (r-9 §3.3: the SDK wires each
  node in the statement that creates it; a row arena only if a Release
  census after A3 still shows registration).
- **A native exact `random.choice` for RandomAI** (ruling 5).
- **Moving SelectTarget's init to construction time** (SDK-observable
  timing).
- **`"delivery"` context around the track-C callbacks** (Stage 8 ruling).
- **Porting `part_severance`'s accumulator** (decision 1 keeps it a
  callout).

## 14. Open questions for Mark: RULED 2026-11-19

Mark approved the plan in advance (2026-11-18) and consented to A/B and
vector replay at both checkpoints, the stage-end launch tier, and the two
perf captures (R5, R12) before and after. Questions 1-4 take their
defaults below (controller rulings, Mark reviews at the end); question 5
is Mark's "yes, both".

1. **Visible damage's wall-clock budget (C3).** Default: keep a 3 ms
   wall-clock budget natively (`steady_clock`, like for like; tests inject
   the clock). Alternative: a count budget (deterministic; a behaviour
   change).
2. **AI teardown on death, depth.** Default: deactivation native (B-E5),
   `ai_teardown.release_tree` stays ONE Python call per released tree
   (it works on Python structures by design); a native `release_tree` is
   a follow-up needing native condition handler tables.
3. **Committing SDK-derived vectors** (R2-R4, R6: EvalFunc qualified
   names, row values of SDK trees, death-script call traces; no source
   text). Default: the same approval as 7c §10.2.
4. **Throttle keys by row handle** (audio edge, decal, smoke). Default:
   accept the cosmetic difference; `hull_breakup` keeps its `id()` keys.
5. **Launch consents for Task 0's "before" captures** (R5, R12). Default:
   yes; without them the stage reports no before/after for construction
   and death.

## 15. Recon corrections (verified at `1127a7a2d`)

1. **The golden A/B DOES see presentation** (r-10 §0.7, §4.4 say it
   "barely sees" it): the scenes log every HIT_PRESENT's inputs, every
   hit-VFX spawn, shield hit and beam contact through Python spies
   (`tests/helpers/k3_fight.py:282`, `:371`). Those targets are deleted by
   D5 / E, so the spies must be retargeted to a native observer producing
   the same rows (§7.2), or the stage-end A/B cannot run.
2. **No native context for the track-C walks.** r-10 §3.4 puts the death /
   lifetime callbacks under `"delivery"`; Stage 8's ruling reserves it for
   walks whose Python form was an exit DRIVER (`ship_death.advance` etc.
   were not). The effect drain's deliveries DO get it (`effect_queue._drain`
   is a DRIVER, `test_stage4_exit_no_python_ship_pass.py:117-131`).
3. **The row iid has one door, not "the two host_loop sites"** (r-10 §3.0):
   the session map is a `TrackedInstances` with pops at `host_loop.py:7045`
   and `:7288` and a clear at `:6598`; its mutating methods are the door.
   `render_instances` is NOT popped at those sites (stale by design), so the
   row follows the session map, not `render_instances`.
4. **K2 already receives an iid table** (`k2_phasers`, `_iids_table`, the
   `TrackedInstances` version), not mentioned by r-10.
5. **`hull_wear`'s pending table is HIT_PRESENT state**, not a 10f debris
   item (r-10 §1.3 / 10f): `dispatch` calls `accumulate_phaser` / `flush` /
   `send`; it moves with D5. `hull_breakup` stays (Stage 12).
6. **`particles.active()` has readers** (`part_severance.py:383`,
   `hull_breakup.py:265`) that r-10 §3.2 does not list: the native registry
   must hand back the controller objects in order.
7. **`_PyQueue`** (`effect_queue.py:267`), the drain's no-binding fallback,
   is not mentioned by r-10; it is deleted in D4 (configure-first).
8. **K2's host entry is `native_combat.k2_phasers:10339`**, not `run_k2`;
   the present functions are at `:10206` / `:10236` (r-10 cites
   `:9078-9123`).
9. **The 7e token is already one call** (r-9 §3.3 B1 step 4):
   `_register_row:5280` makes the token and the row-object entry with one
   `combat_row_token`. A3 saves `combat_register`, `set_index_set_handle`
   and the push, not the token call.
10. **`_script_instance` readers** r-9 §2.3 E2 does not list:
    `ai_teardown.py:64` and `:106-116` (raw `__dict__` read AND write),
    `engine/systems/shuttle_service.py:1580`,
    `tests/helpers/ai_walk_vectors.py:438,444`.
11. **The 7c recorder moved:** the instance wrappers r-9 §6 cites at
    `ai_walk_diff.py:417-420` are now `tests/helpers/ai_walk_vectors.py:461-463`
    (`ai_walk_diff.py` was deleted by 7c).
12. **Truthiness of `_instance`:** `ConditionScript.SetActive:321` tests
    `if self._instance` (truthiness), not `is not None`; r-9's flag rule
    needs ASK for a class with `__bool__` / `__len__` (A2).
13. **Paths:** r-10's `tests/vectors/stage10_*.json.gz` does not exist; the
    convention is `tests/fixtures/<name>_vectors.json[.gz]`.
14. **Line drift** (expected, re-anchored above): `ai.py` hooks at `:792`
    and `:1298` (r-9: 776, 1277); `ships.py` ClearAI `:368`, `_retire_ai_tree`
    `:384`, `_deactivate_ai_tree` `:399`; `aitree.cc` `activation_hook`
    `:3619`, `root_done` `:4098`, `g_pending` `:1488`; `objects.py`
    `_life_time` `:969` (r-10: 960); `host_loop.py` debris pass
    `:11548-11557` (r-10: 11541-11550); the exit test's `REMAINING`
    `:201-219` (r-9: 188-205).
15. **SDK hook census** (r-9 §0.1 counts classes): by file, `def GotFocus`
    is in 2 SDK `AI/` files, `def LostFocus` in 5, `def Activate` in 5
    `Conditions/` files and `def Deactivate` in none. Not a contradiction;
    the flag corpus test (A2) decides it per class.
