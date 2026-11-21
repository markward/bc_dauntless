# Native App layer programme: C++ behind a thin Python App, as BC had it

**Status:** Stage 0 (ground rules and measurement) on `ws/native-app-stage0`,
off `project/native-app-layer`. Written 2026-11-11. Stage 3 (3a-3e) is closed
pending Mark's live checks. Stage 4 (4a-4d) is built, with its exit check,
not merged, not live-checked; next are the full gate, the re-measure and
Mark's live test at the tip (updated 2026-11-16, item 4). Stage 5 (5a-5c)
is built on `ws/native-app-stage5-ai-glue`, not merged, not live-checked;
its launch batch, interpreter runs and re-measure are owed (updated
2026-11-17, item 5). Stage 8 (timers, TimeSlice, the proximity loop, the
tick queues) is built and integrated with Stage 7 on `ws/native-app-stage78`,
oracles retired, not merged, not live-checked (2026-11-18, item 8).
Stages 11 and 12 are built as ONE combined stage on `ws/native-app-stage1112`
(spec `2026-11-20-native-app-stage11-12-design.md`, outcome in its section
19): the held sim stages released, the collision walk, debris and ghosts native,
the render half (roster, hide mask, reconcile) native, and the audio pump and
contact refresh native. Both are done in code and reviewed; Mark's live check
and the merge are pending (2026-11-20).

## 1. Why

Our `App` layer (`engine/appc`, about 76,600 lines of Python) is Python because
the founding plan (`docs/gap_analysis.md`, Phase 1) chose a Python
reimplementation of `Appc` to discover behaviour quickly. Phase 2 was defined
as the renderer, audio and animation, so the logic layer never had a planned
migration; pieces went native one profile row at a time (combat kernels,
motion, the AI tree, proximity), each keeping Python as the owner and the
reference. That produced the mirror, the write-back and the per-tick patch
checks.

Measured on current main (Release, `combat_stress`, 128 ships; perf register
SIG-230..232):

| Main-thread time | Share | Label |
|---|---|---|
| SDK script code itself | 0.7% | SDK-forced |
| Our code answering SDK calls | 11.7% | the call is SDK-forced; its cost is our design |
| Our code driven by our own engine | 55.2% | our design |
| Native render | 29.9% | our design (main-thread parts: platform) |

62.9% of the main thread is inside the Python interpreter. The sim costs
9.3-10.2 ms a tick at 128 ships, about 56-61% of real time, so a CPU about
1.7x slower than an M3 Pro falls into the catch-up spiral. No thread can fix
that (the GIL serialises our Python with the SDK's); shrinking our Python can.

BC's own layout is the template: its `App.py` was SWIG-generated Python
classes whose every method is bound straight onto `Appc` C++ functions
(`PhysicsObjectClass.SetVelocity = new.instancemethod(Appc.PhysicsObjectClass_SetVelocity, ...)`),
with no SWIG directors, so BC's C++ never called back into Python overrides.
Python time in BC was the SDK scripts.

## 2. The boundary

| Layer | Where it ends up | Label |
|---|---|---|
| SDK and mod scripts: missions, AI scripts, conditions, preprocessors, event handlers | Python, unchanged | SDK-forced |
| The order events and timers reach Python handlers | Defined by the engine, delivered to Python | SDK-forced |
| The `App` surface: names, signatures, behaviour | Thin Python classes forwarding to C++ | the surface is SDK-forced; the forwarding is our design |
| Object state and engine stages (collisions, motion, weapons, subsystems, feeding the renderer) | C++, owned there | our design |
| Rarely-called `App` surface (most of BC's 5,711 bound functions, 630 classes) | Stays Python; ported only when a profile shows it | our design |
| CEF UI panels | Not this programme; a separate track | our design |

## 3. Rules

### 3.1 Ownership

A field moves to C++ as a whole: C++ holds the only copy, Python reads it
through a getter on the thin class, and there is no mirror, write-back or
push for it any more. Until a field family moves, today's model (Python owns,
C++ mirrors) stands for it unchanged.

### 3.2 Patches (Mark, 2026-11-01, applied here)

Engine internals are not patchable. Mods come in categories (ships, bridges,
weapon packs, missions, campaigns); anything else is a feature request or a
PR, and a drop-in mod gets a deliberate extension point when it needs one
(`project_mod_categories_and_native_engine`). Concretely:

- Patching an `App` method or class attribute changes what **Python callers**
  get, exactly as in BC, and nothing else. Engine stages never check for
  patches. The per-tick `_overridden` / stock-surface checks are deleted with
  the stage that owns them.
- Mods that replace **SDK Python** (scripts, AI preprocessors, conditions)
  keep working: that code stays Python, and the gate that runs a native
  stand-in only while the SDK function is the stock one
  (`ai_native.preprocessor_is_stock`) stays. That part is SDK-forced. (The AI
  tree's own stock-identity gate, `_STOCK_WALK` and its siblings, was our
  test seam, not SDK-forced: the SDK never references `ai_driver` or an
  underscore node field. Stage 5a deleted it, spec R1.)

### 3.3 What the thin App classes must still allow (SDK-forced, Stage 0 audit)

Found in the SDK's 1,234 scripts (§5.1):

- Class attributes assigned from Python, dunders included: `FixApp.py` sets
  `App.ObjectGroupWithInfo.__getitem__/__setitem__/__delitem__`.
- `App` module attributes set by scripts: `App.iNumFires`, `App.globals.*`.
- Arbitrary Python attributes on at least some instances: `DynamicMusic.py`
  stores `pContainingInstance` on an `App.TGPythonInstanceWrapper`.
- Settable fields on value types: `PowerDisplay.py` writes `.r/.g/.b/.a` on an
  `App.NiColorA`.

Not needed: the SDK never subclasses an `App` class, never patches an engine
method, and never calls `Appc` directly.

### 3.4 How each stage runs

- One branch per stage off `project/native-app-layer`. A stage merges into
  the project branch once Mark has live-checked it; there is no gate on that
  merge (the gates run only before a merge into main). Main stays clear for
  the 0.3 fix releases (Mark, 2026-11-12): main's fixes are merged into the
  project branch as they land, and the project branch merges to main once,
  at a point Mark chooses, with the merge gate then.
- The Python implementation stays as the reference until the stage is proven
  (bit-exact differential where the stage is deterministic, `tools/golden_ab.py`,
  Mark's live check), then it is deleted, as with the combat kernels.
- Each stage is measured against SIG-230 (same scene, Release, like with like).
- The stage's tests are rewritten in the same stage (§5.3).

## 4. Stages

Costs from SIG-230 / SIG-231 at 128 ships. Sizes at our pace (native motion
phases 0-5a took about three days).

| # | Stage | Measured cost now | Depends on | Size |
|---|---|---|---|---|
| 0 | Ground rules and measurement (this document, the field census) | — | — | ~1 session |
| 1 | Collisions | `sim.collisions` ≈ 1.0 ms a frame; 7-11% of the main thread | 0 | 2-3 sessions |
| 2 | Renderer reads C++ state directly | `scene_push` 0.6 + `sim.render_xforms` 0.6 + `cb.render_data` 0.4 ≈ 1.6 ms a frame | 0 | 2-4 sessions |
| 3 | Ship state ownership, one field family at a time | driver Python ≈ 2 ms a tick (derived) | 0; order from the census | 10-15 sessions |
| 4 | The `App` methods SDK scripts call | 11.7% of the main thread | 3 | 2-3 sessions |
| 5 | AI glue | our share of `gl.ai` ≈ 7.5% (sampled) | 4; re-measure first | 2-4 sessions |
| 6 | The long tail, only when a profile shows it | — | — | — |
| 8 | Timers, TimeSlice, the proximity loop, the tick queues | Stage 4 exit exception (a) | 7 | ~1 session (built 2026-11-18) |
| 11+12 | Released sim stages, collisions/debris/ghosts, render half, audio and contact feeds (one combined stage) | SIG-252..254 | 9+10 | built 2026-11-20; live check and merge pending |

1. **Collisions.** Entirely our code; no SDK code runs inside the loop. Its
   output already has native destinations (the damage path, the ordered
   effect queue). Proves the pattern the later stages reuse: a native stage
   producing ordered events that Python handlers receive. Watch: E1M2's
   planet collision posts before its exploding event; scuff decals; rock
   contact.
2. **Renderer reads C++ state.** Poses, glow, lights and the VFX lists read
   from the native stores instead of Python pushing them every frame. No SDK
   code involved. Also the precondition for any later render thread.
3. **Ship state ownership** by field family. Order revised by the census
   (§5.2), cheapest first, i.e. fields that change every frame and that no
   Python reads: (a) power plant and shield charge; (b) weapon timers and
   charge (phaser, pulse, torpedo tube); (c) motion (only `_velocity` has
   readers, all through getters); (d) the AI tree's scheduling fields; then
   (e) the rarely-changing, much-read state (conditions, current shields,
   timers, set membership), each when its Python readers have moved. Per
   family: C++ owns the fields, Python getters forward, write-back deleted,
   the ship list from the native set index, the patch checks deleted. This is
   the stage that lowers the per-tick cost.

   **Stage 3 is split 3a-3e, one per family above.** 3a (power plant and
   shield charge) is built on its branch: C++ owns the power, shield, cloak
   and repair fields, the write log and stop-and-resume records are gone, and
   the stage's events queue and deliver after the whole walk (spec
   `2026-11-13-native-app-stage3a-power-shields-design.md`). 3b (weapon
   timers and charge) is built on its branch: C++ owns every weapon field the
   kernels write, `DAUNTLESS_NATIVE_COMBAT` and weapon sleep are deleted, K0,
   K2, K3 and K4 refuse (counted, logged once) what they cannot decide
   instead of handing it to Python, K2 and K3 damage applies in one batch
   after the walk, and frozen Python oracles live in
   `tests/helpers/oracle_k{0,2,3,4}.py` (spec
   `2026-11-13-native-app-stage3b-weapons-design.md`). 3c (motion, torpedo
   fields, AI due stamp, articulation) is built on its branch: C++ owns every
   field kernel M writes, the torpedo's age, velocity, guide points and mount
   key, the AI due stamp and the articulation pose state;
   `DAUNTLESS_NATIVE_MOTION` and its patch gates are deleted, the motion,
   AI and tractor rosters come from the native set index, rocks drift in
   kernel M, and articulation is a native step with frozen oracles in
   `tests/helpers/oracle_{motion,articulation}.py` (spec
   `2026-11-14-native-app-stage3c-motion-design.md`). 3d (conditions) is built on its branch: every condition field and the
   condition watchers' values are C++-owned, `DamageOut::writes` and the
   write half of `combat_write_apply` are deleted (nothing is copied back),
   the damage instance-patch gate is deleted, non-kernel damage calls the
   chain refuses are counted by reason in `native_combat.damage_python_calls()`,
   and the subsystem stage walk runs without the GIL (spec
   `2026-11-14-native-app-stage3d-conditions-design.md`). 3e is built
   on its branch: every mirrored setter validates (a bad write raises),
   `native_combat._drop` and its hand-back machinery are deleted, a row-less
   object meets a counted refusal instead of a Python fallback, rosters carry
   handles, and the subsystem stage walks the native roster (spec
   `2026-11-14-native-app-stage3e-close-design.md`; every refusal counter is
   pinned at 0 on the stock scenes by
   `tests/integration/test_stage3e_stock_counters.py`).
   **Stage 3 is closed pending live checks: 3a-3e are built and reviewed, not
   merged, not live-checked by Mark. Stage 4 is next.**

   ✅ **Done in 3e (the debt left by Stage 1).**
   Stage 1 kept the Python collision loop, `collisions._tick_python`, as a
   whole-frame fallback for a collidable with no C++ record (a mirror row
   dropped by `native_combat._drop`, or a class that never gets one; Stage 1
   spec §6 call 13). Both causes exist only because the mirror still copies
   Python-owned fields. When the last family is owned and `_drop` is deleted,
   also delete `_tick_python`, the no-row branch in `native_collisions.tick`
   that calls it, and the `python_frames` count it feeds. Keep the frozen
   oracle `tests/helpers/collision_oracle.py` (the differential's
   reference) and the per-pair helpers (ASK still uses them). If a
   collidable can still lack a row by then, that is a Stage 3 bug to fix,
   not a reason to keep the fallback.

   ✅ **Done in 3e: Stage 2's per-ship render fallback** (closed
   2026-11-13). A ship with no mirror row is no longer sent to the per-ship
   Python bodies: each item's split refuses it, counted
   `native_render_feed.refusals()` (Stage 3e Task 6; `native_combat._drop`
   is gone). The bodies stay (`host_loop._cloak_decision_python`,
   `_running_level_python`, `_ship_render_python`,
   `ShipGlowController.update`, `_build_emitter_light_render_data`) only for
   the ships still gated to Python: the dev-only forced glow preview, the
   Ship Property Viewer's previewed player, and every ship while the mirror
   is not live (`native_render_feed._live()`: the pre-configure first
   mission load, 3e spec §6). The frozen oracle
   `tests/helpers/render_feed_oracle.py` stays.

   ✅ Done in 3e: the paths below are gone (a refusal counter replaces each).
   Stage 3c added three more paths that existed only for a ship with no mirror
   row (or a dropped subsystem ref), to delete with `_drop`: the row-less
   motion Python row (`native_motion` counter `motion_python_rows`, reasons
   `no_row` and `dropped_ref`: `_step_ship_motion` / `drift.step`), the
   row-less articulation `tick_ship` (`articulation_python_ticks`), and the
   row-less AI stamp (walked every tick, counted). The in-system warp rows
   (`motion_warp_rows`: `warp_flight.step` stops the motion walk) are the
   warp-stage item (item 6), not 3e.
4. **SDK-called App methods** (`GetWorldLocation`, `GetShip`, property reads,
   ...) become thin reads of C++ state. The calls stay (SDK-forced); only
   their cost can go.
   **Status: Stage 4 is 4a-4d. 4a (C method descriptors for the simple
   getters, `ws/native-app-stage4a-getters`) and 4b (store, row, death,
   condition and `GetRelativePositionInfo` getters, reader contracts deleted,
   `ws/native-app-stage4b-store-getters`) are built, not merged, not
   live-checked. 4c rosters (`ws/native-app-stage4c-rosters`) is built, not merged, not live-checked (outcome: spec `2026-11-15-native-app-stage4c-rosters-design.md` §6); 4d is in progress in parallel streams.**
   **Event-bus stream (4d): built on `ws/native-app-stage4d-events`, merged
   into the Stage 4 integration line (`ws/native-app-stage4-integration`),
   not live-checked, no perf capture: C++ owns the handler tables, the
   chain/dispatch/registration loops are C, differential green at 10,000
   seeds** (spec `2026-11-15-native-app-stage4d-event-bus-design.md` §6).
   **Stubs stream (4d): built on `ws/native-app-stage4d-stub`, brought onto
   the Stage 4 integration line (`ws/native-app-stage4-integration`) after a
   re-audit, not live-checked, post-4d full gate owed:** `TGObject`,
   `CharacterClass`, `SetClass` and App's three singletons/typed events lose
   their catch-all `__getattr__`; BC's unimplemented methods are explicit
   generated stubs, a non-BC name raises (spec
   `2026-11-15-native-app-stage4d-stubs-design.md`, §6 Outcome).
   Mark
   live-tests at the tip after the post-4d full gate (specs
   `2026-11-15-native-app-stage4{a,b}-*-design.md`).
   **Tracked to the end of Stage 4 (Mark 2026-11-15, "make sure we don't
   miss them"):** four named 4d main-line tasks, "native defensive cloak"
   (decision in C++, `ET_CLOAK_*` through the combat effect queue),
   "warp-state step in kernel M", "native radiation driver"
   (`RadiationDriver.update`, `engine/host_loop.py` ~11199, every ship of
   the active set each tick; `ET_ENVIRONMENT_DAMAGE` through the effect
   queue) and "native nebula tracker" (`NebulaTracker.update`, ~11195, ship
   × nebula each tick in a set holding a nebula); and the pure-move split
   of `native/src/host/method_getters.cc` at the 4d tip (the two radiation
   and nebula tasks added after the 4c final review, 2026-11-16). Stage 4
   exit: no per-tick Python pass over ships remains on the sim path (met
   with three named exceptions, listed under the 2026-11-16 status below).
   **Out of Stage 4 (Mark 2026-11-16):** C++-owned set membership is
   deferred to a future project named "No mirrors" (retire the
   pre-configure mode, convert the ~94 remaining NativeField-family fields
   to C++-owned, move set membership into C++); until then the native
   SetIndex MIRRORS each set's `_objects`, and that mirror is the intended
   Stage 4 end state, not unfinished Stage 4 work (item 7).
   **Status 2026-11-16: Stage 4 is complete as built (4a-4d), on
   `ws/native-app-stage4d-main` (from the integration tip), not merged, not
   live-checked.** Frame time of Stages 3 + 4 together (Release, Stage 2
   close `a9cf4cc10` against the Stage 4 tip `a8dc63451`, `perf-register.md`
   SIG-239): no regression; at 128 ships `sim` ≈ 7.4 → 4.7 ms a tick and the
   CPU frame ≈ 13.4 → 11.6 ms, `gl.ai` unchanged within its noise (every run
   pinned at 60 Hz, so the saving shows as `cef.pump` slack). The 4d main line made the four passes
   native (nebula tracker, radiation driver, defensive cloak, warp-state
   step), made `_angular_velocity`/`_angular_space` C++-owned, and split
   `method_getters.cc` (spec `2026-11-16-native-app-stage4d-main-design.md`
   §6). **The exit check** is a test,
   `tests/unit/test_stage4_exit_no_python_ship_pass.py`: it runs
   combat_stress with 8 and with 16 AI ships (the same mix doubled, an
   armed nebula over the ring) through the host's own frame entry and counts
   the Python lines each engine function runs; it finds no per-tick or
   per-frame Python pass over ships on the sim path outside its allowed
   drivers; its `REMAINING` list is empty. The three passes it found at the
   exit were made native by 4d
   Task 8: the tick's ship list is built in C
   (`combat_roster_object_list`), K1's pump reads its row handles in C (K2's
   read), and `native_combat.resolve_stale_part_slots` finds its candidates
   by one C pass (`combat_part_stale_ships`). The 16-ship fight's every-call
   scan was the check's own fixture keeping the 8-ship run's ships alive,
   pending, in no list; a fresh pending entry now leaves the set.
   **The exit holds with three NAMED exceptions** (final whole-branch
   review I1, ruled 2026-11-16), each an allowed driver of the check
   (`DRIVERS`, reason in the test) that still carries per-ship Python in
   steady state:
   (a) **the SDK timer walk.** `TGTimerManager.tick`
   (`engine/appc/timers.py`) walks EVERY timer in Python every tick, and
   the SDK's AI conditions make about one timer per AI ship, so it grows
   with the fleet. Timers were ruled out of Stage 4 (4a spec §6); the walk
   itself is our design (BC's timer manager is C++; the SDK only needs
   timers to fire on time). Named follow-up: **"native timer walk"** (4d
   spec §6 Follow-ups). **Closed by Stage 8** (item 8, 2026-11-18): the
   timer walk (8a) and the TimeSlice walk (8b) are C and left `DRIVERS`;
   their due timers' and processes' deliveries run under the `"delivery"`
   native context, (c)'s family. The launched exit run is owed.
   (b) **the AI tree's engine glue per AI ship**, under the native walk
   (`tick_all_ai`): owned-field reads, `ids.implements`,
   `ai_driver._sync_fire_script_target_subsystem`,
   `_ensure_select_target_initialized`, `ship_death._out_of_action`,
   `GetSubsystems`, `ai_optimized._fire_update` and the like. Engine
   Python, not SDK nodes: item 5. **Removed by Stage 5** (5a + 5b, on
   `ws/native-app-stage5-ai-glue`, 2026-11-17): `tick_all_ai` left
   `DRIVERS` (still pinned flat as a native entry); a frame a native SDK
   stand-in enters is attributed to the SDK (5b spec B11); what the walk
   still enters by name is per event (activation edges, a node's first
   visit, a K1 session's end) and is ruled into `REMAINING`, from a
   non-launch scene; the launched exit run is owed.
   (c) **SDK-visible event deliveries**, per EVENT into SDK Python
   handlers, not removable while the handlers are Python: in an armed
   nebula every contained ship gets `ET_ENVIRONMENT_DAMAGE` at 16 Hz
   (SDK-forced: BC raises it per contained ship, measured), and its
   delivery includes the radiation listener's Python profile sample
   (`RadiationDriver.on_local_event`: our design); in a radiation zone the
   same 16 Hz per-ship RAD_ENV stream (our design: radiation departs from
   BC). The exit scene has no radial profile, so the RAD_ENV path is not
   measured by the check.
   Also allowed, and not per-ship-per-tick: per SDK TimeSliceProcess (a
   `"delivery"` frame since Stage 8b), and the player's 1 Hz sensor sweep. **Next:** the full gate
   (`scripts/gate_full.sh`, Mark), the census and sampler re-measure
   (Release), Mark's live test at the tip; then item 5, and item 7.
5. **AI glue.** The tree walk is already native; what is left is the Python
   node objects and the forwarders. Stage 5 = 5a / 5b / 5c. **5a** (the
   walk's own glue native, seams deleted) is built; **5b** (FireScript to
   K1: its `Update` a C callable, one C start-firing body with its gates
   from rows, TargetVisible, the K1 session, `subsystems_hidden` and the
   target-subsystem sync in C; spec `2026-11-16-native-app-stage5b-fire-
   design.md` §7) is built; both are merged on `ws/native-app-stage5-ai-glue`
   with exception (b) gone from the Stage 4 exit test. **5c** (the AI node
   table; spec `2026-11-16-native-app-stage5c-node-table-design.md` §7) is
   built on the same branch: every node's and condition's walk state lives
   in an `AiNode` / `Condition` row (owned where the walk writes, mirrored
   where Python writes), and the walk runs in a Python-free core
   (`native/src/combat/src/ai_walk.cc`, no Python include path) behind a
   bridge in `aitree.cc`. Stage 5 = 5a / 5b / 5c built on
   `ws/native-app-stage5-ai-glue`; not merged to the release line, not
   live-checked. **Owed:** the one launch batch (5a §6.4, 5b §7.4, 5c §7.4),
   the 3.12 and 3.13 interpreter runs (5b §7.4), the Release census and
   sampler re-measure against SIG-238, and Mark's live checks.
   **Threading (5c's exit, our design):** a walk in which nothing is due
   and no focus or activation edge happens now makes no CPython call
   (pinned by `tests/unit/test_ai_walk_nothing_due_no_python.py` on the
   stock SDK trees), so it no longer NEEDS the GIL; 5c does not release it.
   What still needs it (5c spec §4, SDK-forced unless marked): due steps
   (a PlainAI `Update`, a preprocessor call and its arity probe miss,
   `GetNextUpdateTime`, our wrappers' arms and the FireScript chain, the
   first SelectTarget init: ours), focus and activation edges, an EvalFunc
   on a memo miss, RandomAI's draw, BuilderAI activation, foreign-kind
   handlers (ours and tests'), a root ending US_DONE, script errors, and
   lifetime work (keep rewrites and pins); per tick, `tick_all_ai`'s frame
   and the roster prologue's global reads. In combat a steering leaf is due
   on most walks, so only cap and polling walks are Python-free end to end;
   a threaded walk also needs the kernels' stage barrier (SDK Python writes
   the mirrored fields on the main thread).
6. **Long tail.** Sensors and contacts, warp, cameras and the rest move only
   when a profile shows them.
   **6a (2026-11-17, `ws/native-app-stage6a-ai-dips`):** the profile (SIG-242,
   SIG-243) showed most frame dips at 128 ships in `gl.ai`, from three causes:
   first-time SDK AI-script imports (built: boot prewarm), AI row
   registration (built: `available()` memo and per-class caches; A/B 11/11
   identical, worst Release dip 120 → 47 ms: SIG-244/245; live-verified by Mark 2026-11-17), and gen-2
   GC over the post-load heap. The GC fix needs replaced AI trees to stop
   being cyclic garbage first (spec
   `2026-11-17-native-app-stage6a-ai-dips-design.md` §6); a later slice.
7. **"No mirrors"** (a future project, named by Mark 2026-11-16: "we need to
   do a project to clean these up later"; estimated 4-6 sessions). Retire
   the pre-configure mode (configure before the first mission load, so no
   field needs a Python copy for "before the mirror is live"), convert the
   ~94 remaining NativeField-family fields (Python-owned, mirrored into the
   rows) to C++-owned, and move set membership into C++ (a read-only `_objects`
   view per the 4d recon §A design; until then the SetIndex mirrors
   `_objects`). Stage 5c added to that list (5c spec §1, R2): the mirrored
   AI fields `_ship`, `_interruptable`, `_contained_ai`, `_current_child`,
   `_ais`, SequenceAI `_skip_dormant`, `_preprocessing_instance`,
   `_preprocessing_method`, `_evaluation_function`, ConditionalAI
   `_conditions`, BuilderAI `_activated` / `_activation_failed`,
   `TGCondition._status` and `ShipClass._ai` (`ai_root` + `has_ai`). Its
   row-owned fields still hold Python objects in `__dict__` keeps: the
   memo views `_evalfn_cache` and `_preprocess_arity_cache` (written and
   read through their descriptors, the function or instance in
   `<name>_keep`) and the root lists `_focused_preprocessors` /
   `_active_nodes` (a keep tuple each).
   The 2026-11-17 inventory split this item into five stages. Each of 7b-7e
   needs 7a first.
   - **7a, configure before the first load: built (2026-11-18, `ws/native-app-stage7a-configure-first`).**
     Spec `2026-11-17-native-app-stage7a-configure-first-design.md` (Outcome
     §5). Mark ruled on 2026-11-17. `configure()` runs in `setup_sdk`. An
     object built earlier gets its row when configure() runs (D1). `reset()`
     keeps the mirror live. Every native entry raises before configure().
     The pre-configure arms are gone, in Python and C++. The end-of-stage
     launch batch, the first-load timing A/B and Mark's live boot checks are
     owed.
   - **Next, in this order: 7e → 7b / 7c → 7d.**
     - 7e: row lifetime without `weakref.finalize`. **Built (2026-11-18, `ws/native-app-stage7e-row-tokens`)**: a native `RowToken` frees each row, one native table replaces `_registry` and aitree's row table; one tracked object a row, measured by the census test (was 4-5). Spec `2026-11-18-native-app-stage7e-row-tokens-design.md` (Outcome §6). The golden A/B, the launch batch and the GC census are owed at the end of 7e.
     - 7b: the static config families become C++-owned. **Built (2026-11-18, `ws/native-app-stage7b-config-fields`)**: 104 load-time config fields are row-owned. Owned scalars, points and refs are read in C (`OwnedDescr`, the C read base; the torpedo table's too), off-main reads see their own queued writes, and the setters refuse a value the row cannot hold, counted (`setter_refusals`). The mirrored-field ledger is 34 (7c's 26 and 8 out of scope), and the descriptor classes left with no field are deleted. Spec `2026-11-18-native-app-stage7b-config-fields-design.md` (Outcome §11). Task 6b moved the container kinds' reads to C as well (≈ 1.1-1.3 µs → 35-112 ns on Debug), over raw C-API read bindings. The golden A/B and the launch tier are owed at the end of 7b.
     - 7c: control inputs, the AI root and the AI node mirrors. **Built (2026-11-18, `ws/native-app-stage7c-control-ai-fields`)**: the ship's 9 control inputs, `ShipClass._ai` and the 16 AI node fields are row-owned (new kinds `OwnedSpeedSetpoint`, `OwnedTurnGoal`, the keep-backed `OwnedKept*`, `OwnedChildList` with a row version and the rebind stash, `OwnedAiRoot`). The mirrored-field ledger is 8 (`_containing_set`, 7d's; the 6 watcher slots; `_articulation_leaf`), and the mirrored kinds 7c left with no field are deleted. The frozen Python walker oracle is retired: the native walk is held to 105 recorded vectors (the two launch cases as per-tick digests, Mark 2026-11-18), and a change that moves one is BLOCKED unless Mark rules it a behaviour change. Spec `2026-11-18-native-app-stage7c-control-ai-fields-design.md` (Outcome). The golden A/B, the AI A/B, the launch-case digest recording and the launch tier are owed at the end of 7c.
     - 7d: set membership in C++, with `_objects` a read-only view. **Built (2026-11-18, `ws/native-app-stage7d-set-membership`)**: design B (Mark's ruling; the 4d §A GC-tracked view rejected). Each membership door is one native call writing the read-only `_h.SetMembers` dicts (`_objects`, `_non_torpedo`), the SetIndex and, when the contact view changes, the Set row's contact ids (no `push_set_members` round trip, no audit: `DAUNTLESS_SET_INDEX_AUDIT` deleted); `GetObject` / `GetFirstObject` / `GetNextObject` are C fixed getters; `_containing_set` is C++-owned. The frozen door oracle was recorded to vectors and retired (spec `2026-11-18-native-app-stage7d-set-membership-design.md`, Outcome §10). The golden A/B and 7d's launch-tier tests are owed at the end of 7d; the perf capture, the merge gate and Mark's live check at the end of stage 7.

8. **Timers, TimeSlice, the proximity loop and the tick queues** (spec
   `2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md`).
   **Built (2026-11-18), integrated with Stage 7 on `ws/native-app-stage78`**:
   8.0 the `"delivery"` native context; 8a the timer records, tables and C
   walk; 8b the C TimeSlice (`ProcessRecord` / `ProcessTable`); 8c the
   proximity epoch in C and one C pass loop (P1; P2 deferred); 8d one
   native queue for alert levels, group changes and condition events (D2;
   D1, the native effect-queue drain, is Stage 10). Item 4's exception (a)
   is closed. The four frozen oracles were recorded to vectors and retired
   at 8.end (spec Outcome §11). Owed: the golden A/B, the launch tiers, a
   Release perf capture at 128 ships and Mark's live checks.

Upper bound (derived from SIG-230): stages 1-3 could take about 2 ms off each
128-ship tick and about 2.5 ms off each frame; stages 4-5 are not yet sized.

## 5. Stage 0 findings

### 5.1 Audit: who patches, subclasses or decorates App objects

| Code | Patches App classes | Subclasses App classes | Attributes on App objects | Calls `Appc` |
|---|---|---|---|---|
| SDK scripts (1,234 files) | `FixApp.py` (three dunders on `ObjectGroupWithInfo`); module attributes (`App.iNumFires`, `App.globals.*`) | none | `TGPythonInstanceWrapper.pContainingInstance` (`DynamicMusic.py`); `NiColorA` fields (`PowerDisplay.py`) | none |
| Installed mods (DCMPv2, LB_Soveriegn, LC Intrepid Pack, Majestic Class, ussvalhalla) | none | none | none (their `__dict__` use is on Foundation's `ShipDef`, our Python layer) | none |
| Our engine | three internal flags (`ExitedSet._unknown_labelled`, `TGSoundManager._instance`) | — | — | — |

Method: text search for `App.X = `, `App.X.Y = `, `class X(App.Y)`,
`setattr(`, `__dict__`, `Appc`, and `p`-prefixed objects given attributes,
each hit read by hand. Limits: two LC Intrepid torpedo scripts exist only as
`.pyc` and were not searched; only the five installed mods were checked, not
the wider mod scene.

### 5.2 Field census

`tools/field_census.py`, armed by `tools/field_census_mission.py`, run once:
`combat_stress`, 64 ships, exterior, 1280x720 headless, Debug,
`ws/native-app-stage0` at `332e94565`, frames 300-900 after Initialize:
1,263 sim ticks, 60 snapshot pairs over 208 ticks, combat under way (7-16
projectiles in flight). Output `~/Documents/dauntless-perf/census-cs64-exterior-20261111-2247.{json,log}`.
The hooks slow the run to about 2.1 sim ticks a frame, so per-frame readers
(the HUD, feeding the renderer) are understated about 2x against a normal run;
per-tick numbers are not affected. C++ reading `__dict__` is not seen.

**SDK scripts never read an App object's field directly.** Field reads per
tick: SDK 0, mods 0, our code 7,120. Every SDK access goes through a method:
SDK scripts fetch about 209 App methods a tick, our code about 4,313. So who
owns a field is invisible to SDK scripts as long as the getters stay; the
SDK-forced part of stage 3 is the method surface, not the fields.

**The SDK's hot surface is about 30 methods** (per tick at 64 ships):
`TGEvent.GetDestination` 30.7, `TGPythonInstanceWrapper.CallNextHandler` 30.4,
`GetObjID` 34 (ships 17.6, torpedoes 16.6), `GetWorldForwardTG` 16.8,
`GetWorldLocation` 14.4 (ships 11.8, torpedoes 2.6), `GetCloakingSubsystem`
8.5, `IsDead` 8.5, `IsDying` 8.5, `GetVelocityTG` 10.5, `GetRelativePositionInfo`
4.7, `IsDoingInSystemWarp` 4.1, `IsCloaked` 3.4, `GetContainingSet` 3.3,
`SetImpulse` 3.2, `GetWorldRotation` 2.9, `GetRadius` 2.5, then a tail under 2.
That is stage 4's list.

**Fields that change every frame are almost never read by Python** (share of
instances changed between two frames; Python reads a tick):

| Field | Changed | Python reads/tick | Read by |
|---|---|---|---|
| `ShipClass` motion: `_velocity` | 97% | 166.5 | `ai.avoid` 122 (getters the SDK's avoidance calls), `sim.collisions` 31, `gl.ai` 9 |
| `ShipClass` motion: `_motion_vel`, `_turn_goal`, `_target_angular_velocity_setpoint`, `_current_speed`, `_current_angular_velocity`, `_acceleration` | 96-97% | 0 | — |
| `ShieldSubsystem._charge_accum` | 97% | 0 | — |
| `ShipClass._ai_next_walk_due` | 82% | 0 | — |
| `PowerSubsystem` `_main_battery_power`, `_main_conduit_current`, `_interval_elapsed`, `_power_dispensed` | 78% | 0 | — |
| `PulseWeapon._fire_timer` | 60% | 0 | — |
| `PhaserBank._fire_timer` | 47% | 0 | — |
| `TorpedoTube._reload_timers`, `_reload_advanced_at` | 36% | 0.7 | `gl.ai` |
| `PhaserBank._charge_level` | 13% | 1.0 | `ui.weapons` |

**The most-read fields barely change:** `TGTimer._next_fire` 135.7 reads a
tick (`gl.timers.game`), `SetClass._objects` 83.3 (`scene_push`, `gl.ai`,
`contacts.perceive`), `HullSubsystem._condition` 37.4 (`gl.cloak`, `gl.ai`,
`ui.target`), `ShipClass._speed_setpoint` 36.7 (`cb.render_data`,
`sim.render_xforms`), `CharacterClass._anim_current` 21.2,
`ProximityCheck._check_objects` 19.9 (`gl.proximity`), `STTargetMenu._contacts`
19.8 (`ui.sensors`), `PhaserBank._condition` 18.5 (`ui.ship-player`, `gl.ai`,
`ui.weapons`), `ShieldSubsystem._current_shields` 11.5 (`gl.ai`, `ui.target`).
All of them change in under 10% of frames.

**Reading (inferred):** for the hot-written fields, today's write-back into
`__dict__` is work no Python reader uses. Moving them costs almost nothing in
reads; `_velocity`'s 166 reads become getters that build a `TGPoint3` in C++
(about 200 ns each by SIG-198, ≈ 0.03 ms a tick). The hot-read fields are read
by our own Python stages (cloak, AI glue, HUD, renderer feed), so they move
when those readers move, not before.

### 5.3 Test burden

1,311 of the 1,826 test files import `engine.appc`; 112 reach into an
object's `__dict__`; 51 patch an `App` class. Every stage rewrites the tests
for what it moves, in the same branch.

### 5.4 `TGPoint3` stays a Python value type (agreed 2026-11-12)

BC's own getters return copies (SDK-forced semantics, SWIG tier): `App.py`'s
`GetWorldLocation`, `GetTranslate`, `GetWorldRotation` and the point results
of `Cross`/`UnitCross` all wrap the returned pointer with `thisown = 1`, so
Python owns a fresh object and changing it never moves the ship. A Python
value object built at the getter is therefore exactly BC's behaviour, not an
approximation of it. In BC every `.x` read went through `Appc`
(`TGPoint3_x_get`), so BC's points were the slow native kind; ours are faster.

`TGPoint3` is a `__slots__` Python class. SIG-198 measured a native point
type at about 135 ns a `.x` read against 10.7 ns for `__slots__` (13x), and
building a `TGPoint3` from C++ (`bind_new_obj`) as the cheapest way to
return one. So: points stay Python values, C++ builds them when a getter
returns one (as the motion write-back already does), and they are never
owned state. The same goes for `TGMatrix3` and `NiColorA` (value types;
`NiColorA` fields must stay settable, §3.3).

What it costs besides the duplicated math (Python methods for scripts, C++
for the kernels, kept in step by the differential tests as today):

- One small Python allocation per getter call (about 200 ns). At ~209 SDK
  calls a tick that is noise; it only matters for our own Python readers,
  which move to C++ over the programme anyway.
- C++ can never hand back "the same" point object, only a new one. BC never
  did either, so nothing in the SDK relies on it.
- Points stay picklable as they are; a native type would need its own save
  support.

## 6. Questions for Mark — answered 2026-11-12

1. Stage 3 order: accepted as revised.
2. Collisions first (stage 1), then the renderer feed.
3. Merging: stages merge into `project/native-app-layer`, not main; main is
   kept clear for the 0.3 fixes (§3.4).
4. Patch rule: no wider mod survey. BC's engine was C++, so no BC mod can
   depend on patching our Python engine internals; the per-tick patch checks
   go with their stages.
5. `TGPoint3` stays a Python value type (§5.4).

The original questions, for the record:

1. **Stage 3 order.** The census puts power and shield charge first (they
   change every frame and nothing in Python reads them) instead of motion.
   Accept the revised order (§4, stage 3)?
2. **Which first: collisions (stage 1) or the renderer feed (stage 2)?**
   They are independent. Proposed: collisions, because it proves the
   native-stage-to-ordered-events pattern the later stages reuse.
3. **Merging.** Merge `project/native-app-layer` to main after each stage is
   live-verified (with the merge gate each time), or once at the end?
   Proposed: after each stage; the programme is long and main moves fast.
4. **The patch rule in practice.** Applying the 2026-11-01 decision deletes
   every per-tick check for patched App methods, so a mod that patches one
   changes Python callers only, as in BC. The audit found no installed mod
   that does this; only five mods were checked. Is that enough, or should
   the wider mod scene be checked first?
5. **`TGPoint3` stays a Python value type** (§5.4). Agree?
