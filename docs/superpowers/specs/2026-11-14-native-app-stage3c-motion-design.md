# Native App layer Stage 3c: motion, torpedo fields, AI scheduling and articulation, owned by C++

**Status:** built (Tasks 1-14), live check owed. Mark, 2026-11-14: "spec, plan
and implement 3c subagent driven"; "You don't need to verify the spec or plan
with me as this is just about migrating like for like." Branch
`ws/native-app-stage3c-motion` (from the Stage 3b tip 2299ac296, worktree
`.claude/worktrees/native-app-stage0`; 3a and 3b are built and reviewed, not
yet live-checked or merged). Merges into the project branch after 3a and 3b,
after Mark's live check.

**Programme:** `2026-11-11-native-app-layer-programme-design.md` §4 item 3
(c) motion and (d) the AI tree's scheduling fields; 3a's spec adds
articulation ("goes native in 3c"); 3b's spec §4.7 adds the torpedo fields.
**Pattern:** the 3a and 3b specs (owned fields, refusals, frozen oracles,
queued post-walk work).

Labels: **SDK-forced**, **our design**, **platform**.

Recon 2026-11-14: four reports (motion, torpedoes, AI scheduling,
articulation), every claim with file:line, kept in the plan workspace. This
spec cites the code locations the design acts on.

## 1. Why, and the rules this stage inherits

Stage 3 moves state out of Python so the sim can later be threaded. A part is
judged by **what still needs Python, the GIL, or a write into a Python
object's `__dict__` while a native stage runs**, not by its saving now.

Inherited, binding:

- **Like for like.** No stock behaviour changes, except the ones §8 lists.
  Any other change to a recorded golden or A/B expectation stops the task
  (BLOCKED) for Mark.
- **Appc contract** (Mark, 2026-11-13): the original Appc is what we abide by.
  A Python override or patch of an engine method was never seen by BC's
  engine; a native path that ignores one is the faithful path. Every gate or
  hand-back that exists only to honour one is deleted.
- **Refusals** (3b §4.1): a case a native step cannot decide becomes a counted
  refusal with a do-nothing outcome, logged once, at the smallest unit (ship,
  part, torpedo), never a whole-step hand-back to Python. Every refusal
  counter reads 0 in the stock test scenes.
- **Switches go; Python copies become frozen oracles** in `tests/helpers/`
  with an `install(mp)` that the differentials use (3b §5).
- **Points stay Python values** (programme §5.4): a getter builds a fresh
  `TGPoint3` in C++; no point object is ever owned state.

## 2. Where these families need Python today

| Family | Python inside or around the native stage today | Stock play? |
|---|---|---|
| **Motion** (kernel M) | (a) **Write-back**: `motion_write_apply.cc` writes 8 fields into every moving ship's `__dict__` with the GIL held. (b) **Python rows**: `PYTHON_ROW` (NoRow, NotStock, Unrepresentable, FallBack, BadTransform, TurnGoal, driver `Instance`) runs the Python reference row. (c) **`WARP_ROW`**: an in-system warp flight runs `warp_flight.step` mid-stage. (d) **Gates**: the `DAUNTLESS_NATIVE_MOTION` switch, `_stock_holds` (≈60 names compared every tick), per-class `motion_stock` flags and the class watch, per-instance `_overridden`, `_python_rest`, `_resync`. (e) **Python rosters**: the motion walk, the tractor step and the publish each build a ship list in Python. (f) Tractor HOLD's Python `SetVelocity(0)` per held target. (g) Rocks: `gl.rock_motion` is a pure-Python `drift.step` loop that kernel M already ports | (a), (e), (g) every tick; (c) every in-system warp tick (SDK `Intercept.py`, wing `WingRejoin`, the player's dashes); (b), (d) never in stock (the differential asserts no row reaches Python); (f) while a tractor holds |
| **Torpedo fields** (K3) | `_k3_apply` copies `_age`, `_vel`, `_last_seen_target_pos`, `_last_target_vel`, `_mount_key` and the incoming-scan velocity from the K3 row (which already holds them) back into Python every tick; `_bubble_entry` and the `out` hit list are built and never read; a table rebuild re-reads every field from Python | every tick with torpedoes in flight |
| **AI scheduling** | The C++ roster calls the Python generator `iter_non_rock_ships()` and `defensive_cloak.is_defensive(ship)` for every ship every tick, before the sleep check, then writes `ship.__dict__["_ai_next_walk_due"]` for every awake ship | every tick |
| **Articulation** | Nothing native: every listed ship runs Python `articulation.tick_ship` after the subsystem walk (rigged ships every tick; **every** ship once after each `ARTICULATION_GEN` bump, which every ship spawn causes through the SDK's hardpoint reload); it pushes the pose table, writes the renderer's node overrides, and on a posed-flag flip re-pushes the hull pieces | every tick per rigged ship (the stock Bird of Prey); every ship after each spawn |

## 3. Torpedo fields (part 1)

### 3.1 Owned (our design)

C++ owns `_age`, `_velocity` (the `_vel` slot behind the property),
`_last_seen_target_pos`, `_last_target_vel` and `_mount_key`. The K3 row
already holds each one (`k3_projectiles.cc` `finish()`); `_k3_apply` is
deleted.

Torpedoes have no Object row: they live in the TorpedoTable keyed by
`_k3_row`. So the owned descriptors need a **torpedo-table flavour**: same
semantics as 3b's (`OwnedField` for `_age`; `OwnedOffset` semantics, a fresh
`TGPoint3` or None, for the two guide points; an always-set point for
`_velocity`), reading through new per-field torpedo getters
(`combat_torp_get_f`, `combat_torp_get_v` or equivalent). A row-less torpedo
keeps the value in `__dict__` until it gets a row (register moves it in), as
3b's owned fields do.

`_mount_key` `(target_obj, x, y, z, sub_obj)` needs a new kind: the row gains
a mount-target handle (and the sub-object ref, kept alive as 3b's `_keep`
does), and the "attributed" flag that today is Python's
`key[0] is _target_ship` becomes a C++ compare against the row's target
handle, recomputed when `_target_ship` is written.

### 3.2 The table keeps its rows (our design)

Today a reshape of `_active` (or go-live, `forget_rows`, `reset`) clears the
table and rebuilds it from Python. With owned fields that would lose them.
The rebuild becomes a **reorder**: a binding takes the handles in `_active`
order, keeps the rows of torpedoes it already has (data untouched), adds rows
for new ones and drops absent ones. `forget_rows` / `combat_clear` must hand
torpedo-owned values back to Python first (torpedoes are not in
`_registry`, so `hand_back_owned`'s loop never sees them).

### 3.3 The scan velocity (our design)

The incoming-torpedo `TorpedoScan` (transforms) keeps its own velocity copy,
kept in step from Python today. K3 `finish()` writes the scan row's velocity
natively as well (the torpedo row carries the scan key, its `GetObjID`).
There is no scan generation (Task 3 ruling): an id the scan does not hold
is no write, and a write to a row a dirty scan still holds is replaced by
its rebuild. The scan keeps its own order contract (insertion order);
folding the two tables is not in scope.

### 3.4 Deleted

`_k3_apply`; `_bubble_entry` and the `out` list in `_k3_walk` (dead in
production: `_k3_apply_hits` ignores `hits`), with the stale "read by
host_loop as the shield-flash anchor" comment; the plain-list `_active` test
path's Python `_walk_incoming_ids` fallback (it honours a patch); the owned
fields' entries in `_audit_torpedoes`. The frozen `oracle_k3` keeps writing
its fields, now through the owned setters.

## 4. Motion (parts 2 and 3)

### 4.1 Owned fields (our design)

C++ owns every field kernel M writes back (`MotionWhat`): `_current_speed`,
`_current_angular_velocity`, `_velocity`, `_drift_velocity`, `_motion_vel`,
`_acceleration`, `_target_angular_velocity_setpoint`,
`_target_angular_velocity_fraction`, and the turn goal's setpoint slot.
`motion_write_apply.cc` and `_apply_writes_py` are deleted.

Kinds:

- `_current_speed`: `OwnedScalar(float)` (an `OwnedField` that validates:
  the final fix wave, review M-4; `_turn_goal_owns_setpoint` and the AI due
  stamp are `OwnedScalar` too).
- **`OwnedPoint`** (new): a `TGPoint3` built fresh at the getter, a whole
  `TGPoint3` at the setter. For `_velocity` and `_current_angular_velocity`.
  An **optional variant** (None allowed, and absent for `_drift_velocity`) for
  `_drift_velocity`, `_target_angular_velocity_setpoint` and
  `_target_angular_velocity_fraction`: stock code sets the last two to None
  (`ships.py:257, 450`, `host_loop.py:2848`, `dash.py:288`).
- **`OwnedOptTuple`** (new): None or n floats, read as a tuple: `_motion_vel`
  (4), `_acceleration` (3).
- **Turn goal**: the spec stays a pushed input; the "this goal owns the
  setpoint" relation, today Python's `goal[1] is av` identity test, becomes a
  bit in the row (identity cannot survive fresh-copy getters).

An unrepresentable value **raises `TypeError` at the setter** (our design):
engine writers always store representable values and SDK scripts write none
of these fields (programme §5.2), and a dropped row would stop the ship.

### 4.2 Readers that must move with the fields

The census claim "only `_velocity` is read" is wrong. Every reader moves to
the descriptor (Python) or the mirror row (C++) in the same task as its field:

- SDK getters: `GetImpulse`, `IsReverse` (`_current_speed`);
  `GetAngularVelocityTG` / `GetAngularVelocity` (`ships.py:462, 472`);
  `GetAccelerationTG` (`objects.py:803`); `GetVelocityTG` (already a getter).
- Engine `__dict__` reads: `ships.py:777, 783` (`_steer_turn_goal`),
  `collisions.py:303`, `host_loop.py:2584, 2744, 2835`,
  `ship_motion.py:204, 434, 439`, `warp.py:864`, `drift.py:60`.
- **C++**: `read_acceleration` (`host_bindings.cc:8972-9004`) reads
  `__dict__`; it must read the mirror row, or native FireScript silently sees
  zero acceleration (the bug `objects.py:796-800` documents).
- **In-place writers** of `_current_angular_velocity` (`host_loop.py:2744-2750,
  2813-2819`): a fresh-copy getter makes `cav.x = ...` a silent no-op, so each
  becomes a whole-value write, and a guard test fails on `.x/.y/.z =` applied
  to an owned point name read from a ship.

The player helm (`_PlayerControl`, frame time, outside the tick) and AI-time
steering (`_begin_turn_goal` → `_steer_turn_goal`, which returns the ETA the
SDK uses) **stay Python** and write through the owned descriptors. Their law
functions (`step_vector_velocity`, `law_step_vector`, `_effective_motion`,
`_cap_keep`, `_no_thrust`, the steering helpers) stay live code.

### 4.3 Gates and the switch: deleted (Appc contract)

`DAUNTLESS_NATIVE_MOTION` and `configure`/`enabled`; `_SURFACE`,
`_SNAPSHOT`, `_stock_holds`, `_patched_name`, `_note_patched`,
`patched_stages`, `_python_rest`; the per-class `motion_stock`,
`motion_ies_stock`, `motion_pod_stock` flags, `_MOTION_*_NAMES`,
`_stock_surface`, `_ROLES`, `_watch`, `_watch_classes`,
`_repush_motion_flags`, the kernel's `NotStock`; the per-instance
`_overridden` / `INSTANCE` reason; `_resync`. The kernel's remaining reasons
(Unrepresentable, FallBack, BadTransform, TurnGoal) become counted
refusals, `motion_refusals`, outcome: the ship does not move this tick. (A
FallBack is where Python would have raised: zero spin rate, infinite angle,
overflow. Never seen in stock; a refusal instead of an exception is §8 item 1.
Unrepresentable cannot arise once the setters raise, §4.1; it stays as a
counted guard.)

**NoRow keeps the Python row until 3e** (our design; the Stage 1 and 2
precedent). `_drop` still removes Object rows for causes outside motion, and
a dropped row never comes back, so a refusal would freeze the ship for the
rest of the mission. Like for like, a row-less ship (or rock) keeps running
the live Python reference row (`_step_ship_motion`, `drift.step`), its fields
handed back into `__dict__` as 3b's owned fields are; counted
`motion_python_rows`, 0 in stock. It is added to the programme's 3e debt list
(deleted with `_drop`, alongside `collisions._tick_python` and the render
feed's per-ship fallback). A ship whose impulse-engine or pod row was
dropped (its ref reads -2) is treated the same way, counted
`motion_python_rows["dropped_ref"]` (Task 6 ruling), and so is a ref the
impulse fractions meet past those (a subsystem's `_parent_subsystem`,
`_parent_ship` or `_property` reading -2 or naming a row that is gone:
the final fix wave, review M-5). The same rule covers a row-less ship's
articulation (§6.3) and AI stamp (§5.1).

### 4.4 In-system warp rows stay Python (our design; deferred)

A ship in an in-system warp transit still stops the walk and runs
`warp_flight.step` (≈1,870 lines of Python, which at a flight's end
dispatches the SDK's `ET_IN_SYSTEM_WARP` handlers synchronously). Porting it
is the programme's long tail (§4 item 6 lists warp), and moving it to a
pre-pass changes ship order. So `WARP_ROW` is the **one Python stop left in
the motion walk**, named and counted (`motion_warp_rows`), and documented as
open for the warp stage. The walk resumes natively after it.

### 4.5 Native roster, rocks, tractors (part 3)

- **Roster.** The motion walk, the tractor step and the publish take their
  ship lists from the native set index (`set_index.cc`), not from Python
  generators. The order must equal today's exactly (set order, then each
  set's `_objects` dict slot order with multiplicity, snapshot semantics
  included, and the re-scan of a set's tail after a warp row's Python step);
  the motion differential pins it. The set order (`g_kSetManager._sets`) is
  not mirrored today; it gains a native list pushed where sets are added and
  removed. Rock-ness and ship-ness for an object come from the index's
  per-object flags (pushed by `reclassify`), never from a Python
  `isinstance`.
- **Rocks.** `gl.rock_motion`'s Python loop is deleted: kernel M's
  `drift_step` steps every rock in the same position in the tick (after the
  publish, as today; the publish excludes rocks). `drift.step` stays live only
  for a row-less rock (§4.3) and is frozen into the oracle.
- **Tractors.** The HOLD `SetVelocity(0)` becomes a row write inside
  `combat_tractor_force_step`.

### 4.6 The oracle

`tests/helpers/oracle_motion.py`: a frozen copy of `_step_ship_motion`,
`_step_after_warp`, `_integrate_rotation`, the reference applier and
`drift.step`, with `install(mp)`. It is a **copy**, not a move: the helm still
uses the shared law functions. `ship_motion.py` keeps the helm's laws and the
entry `tick_all_ship_motion`; code only the reference used is deleted.

## 5. AI scheduling (part 4)

### 5.1 Owned due stamp

`ShipClass._ai_next_walk_due` becomes a C++-owned double on the ship's
Object row (`OwnedField(float)`); `aitree.cc` reads and writes the row. The
stale-epoch clamp (`due <= game_time + cap`) stays on the read. Stock dues are
always floats; the differential case that pins an int stamp's type now
expects a float (§8 item 3). A ship with no row stores no stamp and is walked
every tick (today's safe outcome), counted.

### 5.2 Native roster and sleep decision

The roster walk, the rock skip, the defensive-cloak skip and the no-AI skip
are decided in C++, so **in the roster, a sleeping or AI-less ship costs no
Python call**: ships from the native set
index in today's `iter_non_rock_ships` order (§4.5 rules, including its lazy
per-set snapshot: a ship added to a not-yet-reached set during an earlier
ship's AI tick is ticked this tick); `defensive_cloak._defensive` mirrored
natively as the id set itself (Task 10 ruling: `_DefensiveIds` pushes the
whole set on a real change, read by id as Python's; not a per-ship flag);
**AI presence** mirrored as a
per-ship flag pushed by every `_ai` writer (`SetAI`, `ClearAI`, teardown), so
the player, stations and derelicts skip natively (an overridden `GetAI` is
ignored: Appc contract). Only an awake ship with an AI then crosses into
Python (`GetAI`, the walk). The readers of `__dict__["_ai_next_walk_due"]`
(`tests/helpers/ai_walker_oracle.py:1195, 1216`,
`engine/ui/ai_inspector_model.py:607`) move to the descriptor.

`defensive_cloak.tick_defensive_cloak` (every tick before `gl.ai`, a Python
loop over every ship calling `GetAI`, `_functional_cloak`, `_hull_pct`) is
**not** in 3c: it is cloak glue, stage 5 or 6. So the tick still pays one
Python loop over the ships before the roster.

### 5.3 Not in 3c

The walk itself calls SDK script code at every due node (SDK-forced) and
reads and writes node attributes; it stays under the GIL. Node scheduling
fields (`_next_update_time`, `_last_preprocess_status`) and the walk's
stock-identity gates (`_STOCK_WALK`, `_STOCK_HANDLERS`,
`_STOCK_CONDITION_GETSTATUS`, `_STOCK_SET_ACTIVE/INACTIVE`, which are App
override gates under the contract) belong to **stage 5 (AI glue)**, which
owns the walk; the gates' deletion breaks the walk differential's recorder,
which stage 5 rewrites. No wake on `ForceUpdate`/`SetAI` (a behaviour change).
`DAUNTLESS_AI_MAX_SLEEP` and `DAUNTLESS_AVOID_EVADE_DELAY_S` are cadence
knobs, not native-path switches: unchanged.

## 6. Articulation (part 5)

### 6.1 A native step

Articulation becomes a native piece at the end of `subsystems::run`, per ship
in roster order (the same place and order `tick_ship` runs today; none of the
four existing pieces reads part poses). It ports `tick_ship`: state choice,
the transition state machine (relabel, drop, new transition with
`_transition_duration`/`_swing_spreads`), `u += dt/duration`, snap at
`u >= 1`, `part_pose.interpolate` (quaternion slerp + anchor lerp), and
derives `part_poses` and `has_posed_parts` itself (`is_identity`, eps 1e-9).
Bit-exact against the oracle; `#pragma clang fp contract(off)` as in
`part_pose.cc`.

### 6.2 Inputs pushed to C++

- **The rig, by value**, per leaf: part names in rig order, anchor,
  `transition_seconds`, the four state poses (precomputed R, t), the swing
  spreads. Pushed at `snapshot_for_leaf`/`restore`/`reset`, and **re-pushed
  when a template setter runs** (today a setter on a snapshotted template
  changes live behaviour; like for like keeps that).
- **State inputs**: a has-target bit (pushed by every `_target` writer), the
  alert level (pushed by its writers), the player handle (pushed on
  `SetPlayer` and swap), the dev override (a global). The warp flag is
  already readable natively. All settle before `gl.subsystems`. `state_for`'s
  Python method calls (overridable) go: the native step reads the fields
  (Appc contract).
- **The leaf**: resolving it calls SDK ship-script code (`GetShipStats`), so
  it stays Python and is resolved at an event edge before the ship's first
  step (where the ship's script becomes known), never per tick. A ship whose
  leaf is unknown at step time is a counted refusal (holds its pose); stock
  scenes read 0. The plan checks where the script is set; if no edge precedes
  the first step, a once-per-ship Python resolution in the driver before the
  set's run is acceptable (it never repeats for a ship).
- **Detached parts** (severance): pushed to C++ so the render push skips
  them. The step still steps a severed part, as `tick_ship` did (Task 12,
  like for like): only the render push leaves it out.

### 6.3 Owned pose state

`_articulation_poses` and `_articulation_transitions` become C++-owned: a new
**`OwnedPoseMap`** kind whose read is a fresh immutable mapping built at the
getter, and whose write is whole-value (the SPV's `_store_forced` and dev
paths; any name, rig or not). An in-place `poses[name] = ...` raises, as 3a's
aggregates do. `pose_for_part`, `posed_part_names`, `time_to_reach` and
`native_combat._posed_flag`/`_pose_names`/`_pose_table` read the native state.
A row-less ship keeps the live Python `tick_ship` until 3e (§4.3), its pose
state in `__dict__`; `_rigless_key`, `_rigless_gen`, `articulation_runs` and the
rigless memo are deleted (a rig-less leaf is a C++ lookup), and so is the generation churn's
per-ship Python tick.

### 6.4 After the walk (Python, like 3a's events)

Two side effects stay Python and move **after the set's walk**, on the main
thread, in roster order, before anything else in the tick reads them:

- the renderer's node overrides for ships whose pose changed (C++ returns the
  list; `_sync_ship_articulation`'s guard and detached-skip rules unchanged),
  so the sim-side mesh trace still reads the sim pose;
- `hull_bounds.sync_native_pieces` for ships whose posed flag flipped.

Nothing between a ship's articulation and the end of its set's walk reads
either, so the order is unchanged.

### 6.5 Bit-exactness and Python versions (platform)

The Python step sums with `sum()`, which starts at int 0 (so a `-0.0` total
becomes `+0.0`) and on CPython 3.12+ uses compensated summation;
`pyproject.toml` allows 3.11+. The frozen oracle replaces each `sum()` with a
left-to-right loop from `0.0`, which is bit-identical to 3.11's `sum()` and the
same on every version; the C++ matches that.

### 6.6 The oracle

`tests/helpers/oracle_articulation.py`: frozen `tick_ship`, `state_for`,
`_poses_equal`, `_transition_duration`, `_swing_spreads`, `_rot_angle`,
`_dist`, `target_pose`, and the `part_pose` math it uses, with `install(mp)`.
The live `part_pose` module stays (the SPV and geometry use it).

## 7. What still runs in Python after 3c

- In-system warp rows mid-walk (§4.4; the warp stage).
- The player helm (frame time, outside the tick) and AI-time steering
  (SDK-called), writing through owned descriptors (stage 4 shape).
- The AI walk at awake ships (SDK-forced script calls; stage 5 for our glue),
  and `tick_defensive_cloak` before it (stage 5 or 6).
- Row-less ships and rocks: the Python motion row and articulation tick until
  3e deletes `_drop` (§4.3).
- After the walks: articulation's render push and hull-piece sync (§6.4), the
  queued effects, torpedo expiry (`expire`, `ET_TORPEDO_EXITED_SET`), the
  damage batches (3d).
- Leaf resolution, once per ship (§6.2).

## 8. Behaviour changes (all unseen in stock play)

1. A motion FallBack (Python would have raised) is a refusal: the ship holds
   still that tick instead of an exception propagating.
2. An unrepresentable write to an owned motion field raises `TypeError` at the
   setter instead of dropping the ship's row.
3. The AI due stamp is a float; an int interval's stamp reads back as a float.
4. Overrides of `GetTarget`, `GetAlertLevel`, `GetWarpEngineSubsystem`,
   `IsWarping` no longer steer articulation; overrides and patches of the
   motion surface no longer send a ship to Python (Appc contract).
5. `_bubble_entry` is gone from torpedoes.
6. Kernel M steers a turn goal only while the goal owns the setpoint (the
   Python reference's rule, now a row bit). Against the old native path this
   changes one degenerate case: a "turn toward a point" goal within 1e-9 GU of
   the ship, which the old kernel flew uncapped and Python capped; it is now
   capped as Python does.
7. A pushed motion input the kernel cannot represent (an int or string speed,
   an angular space that is not 0 or 1) holds the ship still that tick
   (counted refusal) instead of flying Python's branch. No stock writer can
   store one (SetSpeed stores floats, the angular space is `int()`ed).
8. The render feed's impulse glow reads the engine's `_max_speed` even when a
   mod's impulse-engine class overrides `GetAuthoredMaxSpeed` (the deleted
   per-class stock flag; Appc contract). Stock classes override nothing.

Expected test/A-B differences: the `python_motion` golden arm runs the frozen
oracle instead of the switch; owned fields leave `__dict__`-reading test rows;
the scene assertion `counts["articulation"]` changes meaning (no Python ticks).
Recorded golden values must not move; if one does, stop.

## 9. Exit and verification

- No C++ write into a Python `__dict__` for any motion, torpedo, AI-due or
  articulation field; `motion_write_apply.cc`, `_apply_writes_py`,
  `_k3_apply` deleted. The 3b guard test (owned names never read through
  `__dict__`) covers the new owned names.
- `DAUNTLESS_NATIVE_MOTION` gone (the switch-deleted test drops its
  whitelist entry).
- Differentials bit-exact against the frozen oracles: motion (40 seeds ×
  180 ticks), K3, AI walk (sleep cases), articulation (`posed_fight`).
- Every new refusal counter 0 in the stock scenes (motion, K3, articulation,
  AI).
- Docs: CLAUDE.md rows (Native ship motion, Native AI tree engine),
  `motion-law.md`, `perf-cadences-and-latency.md`, the programme spec §4 item
  3 status line.
- Owed to Mark (launches): live check (a big Quick Battle with Birds of Prey
  swinging wings, torpedoes homing across regions, tractors, the manual helm,
  an in-system warp and Intercept, rocks drifting), the `tests/host` files the
  tasks edit, the golden A/B, one Release measurement at 128 ships.

## 10. Left to the builder

The binding names and shapes; the row layout of the new fields; how the
native roster reproduces the lazy per-set snapshot; where the leaf edge is;
whether the rig push is per template or per leaf; task order inside a part.
