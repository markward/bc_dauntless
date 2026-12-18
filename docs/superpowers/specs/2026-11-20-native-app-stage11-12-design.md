# Native App layer Stage 11+12: threading-ready native stages, and the per-frame feeds from C++ state

**Status:** agreed 2026-11-20 (Mark: §16 answered; executing). One branch for the whole stage,
`ws/native-app-stage1112` off `release/0.4` at `ca70fd81b` (stages 0-10
merged; the 9+10 tip `75ad2958e` and `ca70fd81b` have identical `engine/`,
`native/` and `App.py`: `git diff --stat 75ad2958e ca70fd81b -- engine native App.py`
is empty, so C-664..C-667 measure today's code).

Inputs: recon `s11/recon/r-11-12.md` (written 2026-11-18 against stage 8,
BEFORE 9+10; every claim this spec relies on was re-read at `ca70fd81b`,
the verdicts are in §18); the programme spec
`2026-11-11-native-app-layer-programme-design.md` (§2 boundary) and the
inventory `s6/inventory/what-is-left.md` §E rows 11, 12, T; the Stage 9+10
spec's As-built blocks and its ledger
`.superpowers/sdd/2026-11-19-native-app-stage9-10/progress.md`; perf
register SIG-252, SIG-253, SIG-254 (captures C-664..C-667) and the py-spy
stacks `~/Documents/dauntless-perf/pyspy-cs128-20261120-0706.raw`.

Labels: **SDK-forced**, **our design**, **platform**. Evidence:
*code-read* (I read the cited line at `ca70fd81b`), *measured* (a SIG / C
id, or the py-spy stacks re-split by `s1112/probe/*.py`), *derived*,
*inferred*.

**How to read the py-spy numbers (measured, with one caveat, code-read).**
The capture (`pyspy-capture.sh`) ran py-spy without `--native`, so time
spent inside a C call is charged to the innermost PYTHON frame that made
it. A one-line wrapper around a native body (`native_combat.beam_feed`:
137 of its 143 samples are "self") is therefore mostly native time. A
share below is "samples whose stack contains this function, of the 3,444
Python-phase samples" (the 3,577 under the native `frame()` excluded).
Converted to time with SIG-253's 6.60 ms Python phase at 128 ships
(derived, includes that native time).

## 0. Binding decisions (Mark, 2026-11-18 and the brief)

1. Stages 11 and 12 are ONE stage, organised by **tracks** (areas), not by
   the old 11/12 numbering:
   - **A foundations:** the release machinery and the Debug GIL guard,
     the TransformStore off-main rule, P's thread check, the native frames
     table on the Set row;
   - **B the held sim stages:** release the GIL in the environment stages
     and K4 (with a native step scan), the proximity table built and owned
     natively and its report released, the AI walk guarded (not released);
   - **C collisions, debris and ghosts:** collision inputs native and the
     walk released per segment, debris chunks native, rock ghost pairs
     native, collision impacts native with the SDK event posts as
     callouts (cut line);
   - **D the render half:** a native render roster, the hide mask (cloak,
     running lights, warp), the native reconcile diff, the backdrop memo,
     K2's view offset;
   - **E other per-frame feeds of ours:** the audio attached-source pump,
     contact distances, the two App methods the AI rating calls back most.
2. **Stage rules** (Mark, 2026-11-18): one branch, which may be broken
   between tasks; no Python/C++ coexistence scaffolding (delete the Python
   body, write the native one, same commit); record the contracts
   (vectors, goldens, digests) for every changed area at the START (Task
   0); two internal headless checkpoints (golden A/B identical + vector
   replay), after A+B and after C; reviews per track, not per task; at the
   END: golden A/B identical, vector replay, launch tier, merge gate,
   Mark's live check. Nothing broken reaches `release/0.4`.
3. **Like-for-like:** no behaviour change. A golden or vector that moves is
   diagnosed, never re-recorded without Mark. One named exception is
   proposed (§7.5, K2's view offset) and is the one open question (§16).
4. **The goal is structural** (Mark): each part is judged by whether it
   removes Python from the path and by what still needs Python or the GIL
   after it (§1.2), not by its ms alone.
5. **Oracle policy:** freeze → record → retire (9+10 spec §9).
6. Debris chunks (old 10f), the rock ghost pairs and the K2 rest vs
   HIT_PRESENT view-offset split are IN this stage (earlier rulings).
7. Launch-tier runs need Mark's consent (the controller asks); the launch
   list is the controller's.

## 1. Why

### 1.1 Measured state at `ca70fd81b` (= the C-664..C-667 code)

- Outside the native `frame()`, **63.5%** of the busy main thread at 128
  ships is Python (SIG-252, measured); the five combat kernels' compute is
  **0.58 ms** of a **6.60 ms** Python phase, 9% (SIG-253, derived). So
  threading the kernels (Stage T) buys at most ~0.6 ms a frame today, and
  the release work of this stage has no frame-time payoff by itself (the
  recon's probe: an uncontended release/re-acquire pair ≈ 13 ns; SIG-177:
  the K0-K3 release was inert).
- **90.2%** of the Python-phase samples end in OUR code; 8.7% have an SDK
  frame anywhere on the stack (SIG-254, measured).
- The largest per-frame shares of ours the recon did not cover (re-split,
  measured; ≈ ms = share × 6.60, derived, native time inside included):

| Function (stack contains) | Samples | Share | ≈ ms/frame | Of which (measured) |
|---|---|---|---|---|
| `host_loop.tick_audio` | 285 | 8.3% | 0.55 | `attached_sources.pump` 251 (`node_world_position` 139, its `frames.offset_between` 68, `viewing_set` 25); `hum_allocator` 29 |
| `_push_combat_render_data` | 257 | 7.5% | 0.49 | `beam_feed` 135 (self 137: the native body), `torpedo_feed` 113 (`native_render_feed.emitter_lights` 83, `_emit_split` 27) |
| `PanelRegistry.render_all` | 224 | 6.5% | 0.43 | `SensorsPanel.render_payload` 131 (`_snapshot` 94, `json.dumps` 28) |
| `_pump_contacts` | 220 | 6.4% | 0.42 | `perception.refresh_distances` 169 (`dataclasses.replace` 84, `ship_positions_in` 52); the sweep's `_rebuild_contacts` 43 |
| `_sync_instance_transforms` | 173 | 5.0% | 0.33 | `nrf.ships` 71 (`_split_rowed` 16, `note_path` 11, `_view_handle` 10), `nrf.glow` 70 (`_glow_split` 28, `note_path` 14), `interp_compose` 8 |
| `_reconcile_scene` | 94 | 2.7% | 0.18 | `_reconcile_runtime_instances` 64, minors 14, far tier 8 |
| `_push_cloak_refraction` + `_push_running_lights` + `hull_visibility.flush` | 117 | 3.4% | 0.22 | `nrf.cloak` 51, `running_levels` 13, articulated re-send 12 |
| AI roster, our code called from an SDK frame | 219 | 6.4% | 0.42 | `ai_optimized` `GetTargetRating` 122 (its Python callbacks: `GetCombinedConditionPercentage` 31, `StartGetSubsystemMatch` 27); the rest spread over ~30 App methods, none above 16 |
| `native_collisions.tick` | 91 | 2.6% | 0.17 | self 87 (the native step inside it; `set_frames`, `constants`, the chunk tail) |
| `set_backdrops` (`sky_projection.project_sky`) | 31 | 0.9% | 0.06 | a pure function of (set, model, toggle), recomputed each frame |
| proximity `_build_pass` | 17 | 0.5% | 0.03 | the table rebuilt in steady state (AI trees making `ProximityCheck`s move the epoch) |

### 1.2 What each part buys (the goal, decision 4)

"Python removed" is what leaves the per-tick or per-frame path; "still
needs Python / the GIL" is what is left after the stage, by part.

| Part | Python removed from the path | Still needs Python / the GIL afterwards |
|---|---|---|
| A1 release machinery + Debug guard | none (structural: the rule becomes asserted) | — |
| A2 store off-main rule, P check | none (closes a data race a mod thread could hit) | off-main read-your-writes of the store (T) |
| A3 frames table on the Set row | `_beam_frames`, `_step_frames`, `set_frames`, the feeds' per-frame `frames.frame_of` walks | the doors (SetName, mark_mapped, resolve reset): Python, rare |
| B1 env stages released | none (already native) | the gather/apply around each call (GIL, µs) |
| B2 K4 + native step scan | the per-tick Python `ships` list into the scan | K4's PyList result build |
| B3 proximity table native + released report (Corrected at END: a death moves the epoch once; see §5.2) | `_build` / `_build_pass` on every epoch move | `_run` per reported row (SDK `ConditionInRange` handlers: SDK-forced), `_finish_old_way` |
| B4 AI walk guard | none | every bridge op (SDK scripts, preprocessors, conditions, EvalFuncs: SDK-forced); the walk stays GIL-held (ruling 2) |
| C1 collision inputs + per-segment release | `set_frames`, `constants()`, the debris tail loop, `list(_manager_sets())` | the stops (C4 shrinks them to SDK event posts) |
| C2 debris chunks | `debris_chunk.tick` per frame | `spawn` (S2 draws: gameplay), `_destroy` |
| C3 ghost pairs | `rocks.death._advance_ghosts` per tick after a breakup | `EnableCollisionsWith` callout on a release (an ACTION, per event) |
| C4 impacts native (cut line) | `_impact` / `_grind` bodies, `_trace_own_hull`, the TGPoint3 marshalling | the SDK event posts per impact (`ET_*_COLLISION`: SDK-forced, synchronous handlers); `_apply_hit` only on a native refusal; ASK and the whole-frame fallback (counted 0 measured) |
| D1 render roster | the pair lists, `_split_rowed`, `note_path`, the dead-key prunes | the dev force-python bodies (SPV preview, forced glow) |
| D2 hide mask | `hull_visibility` per-frame sets, the cloak list round trip, running lights' `by_iid` / `hidden` | the bridge / SPV writers (per change) |
| D3 reconcile diff | the per-set per-ship scope loop and the removal loop | realize / teardown (model loads, hardpoints: SDK-forced input, per change); QuickBattle player identity (player only) |
| D4 backdrop memo | `project_sky` each frame | a miss (set change, toggle) |
| E1 audio pump | `attached_sources.pump` per sound per frame | `attach` / `detach` per sound event; a row-less node's `GetWorldLocation` (counted; none in stock) |
| E2 contacts | `refresh_distances` per contact per frame | the 1 s sweep `_rebuild_contacts` (perception verdicts, our design, per sweep) |
| E3 App callbacks | the Python bodies of `GetCombinedConditionPercentage` and the subsystem-match walk | the attribute lookups the native rating makes (it honours a patch, programme §3.2) |

Upper bound of the per-frame Python this removes (derived): the IN rows
of §1.1 sum to ≈ 1,235 samples whole (≈ 36%), but `beam_feed`,
`torpedo_feed` and `native_collisions.tick`
are mostly native bodies charged to their Python caller; counting only
the Python parts (audio pump ≈ 256, contacts ≈ 169, the sync's splits
≈ 120, cloak / lights / flush ≈ 117, reconcile ≈ 64, rating callbacks
≈ 58, render-data wrappers ≈ 40, backdrops ≈ 31, proximity build ≈ 17,
collision setup: unknown share of 91) gives ≈ 870-950 samples, **≈ 25-28%
of the Python phase, ≈ 1.7-1.8 ms a frame at 128 ships**, an upper bound:
the native replacements cost something. The honest expectation is a
measurable drop in `ui_panels`' `contacts.distances`, `sim.render_xforms`,
`sim.reconcile`, `scene_push` and the unscoped `tick_audio`, re-measured at
the END against C-664..C-667.

## 2. Scope

### 2.1 In

| Track | Item |
|---|---|
| A | `ComputeSite` + timer indices for the new sites; `released_compute` rules; `gil_guard.h` (`DAUNTLESS_REQUIRE_GIL`, `NoPythonScope`, Debug only); the compute tripwire on the TransformStore doors, the effect-queue appends and the render-roster doors; source guard and combat-library no-Python CMake guard; off-main TransformStore writes queued, frees deferred, alloc refused; P's draw entries refuse off-main; the walk's unreachable off-main hand-offs deleted; the frames table on the Set row. |
| B | Release: defensive cloak, warp states, nebula, radiation, tractor force, K4; motion publish held by policy. Native step scan over the roster. Proximity pair table built natively and owned by C++, its report released. AI walk core under `NoPythonScope`, ops-per-tick recorded. |
| C | Collision inputs from rows (frames, constants pushed on change, the chunk tail from the chunk table) and the walk released per segment; debris chunks as native records with the Python `DebrisChunk` a thin reader; rock ghost pairs native; impacts and grinds native with the SDK event posts as callouts (cut line). |
| D | Native render roster (order kept at the `TrackedInstances` doors); items A-E iterate it; path counts native; per-frame prunes gone; the hide mask; the cloak list pushed natively; running lights from the mask; the warp hide and the frozen-frame rule; the native reconcile diff; the backdrop memo; K2 rests on the instance's `sim_view_offset` (§7.5, §16). |
| E | Native attached-source table and pump; native contact refresh; `ShipSubsystem.GetCombinedConditionPercentage` and `ShipClass.Start/GetNext/EndGetSubsystemMatch` as C methods. |

### 2.2 Stays Python (per event or per change)

| Body | Label | Why |
|---|---|---|
| Every SDK call, event delivery, timer / TimeSlice / tick-queue / effect-drain delivery | SDK-forced | programme §2 |
| `ET_OBJECT_COLLISION` / `ET_PLANET_COLLISION` / cloaked-collision posts, per impact | SDK-forced | `AddEvent` dispatches synchronously (`native/src/host/event_bus.cc:620`, code-read): handlers run mid-walk |
| `combat._apply_hit` on a native refusal; collision ASK; the whole-frame snapshot fallback | ours | counted refusals, 0 measured (C-639/C-641, and C-667's log: `asks 0`) |
| `debris_chunk.spawn`, `hull_breakup` (throttle, `_split`, `drain`, `after_wear`) | ours (gameplay, S2 draws) | per wear event; the drain is two empty-dict loops a frame |
| Realize / teardown, `apply_player_identity`, `_sync_player_identity` | ours / SDK-forced input | per change / player only |
| `proximity_table._run` / `_finish_old_way` | ours over SDK handlers | per reported row |
| `ai_teardown.release_tree`, condition handler weakrefs (~201 / tree) | ours | ruling 21 |
| The dev force-python render bodies (`_ship_render_python`, `ShipGlowController.update`, `_cloak_decision_python`, `_running_level_python`, `_build_emitter_light_render_data`) | ours (dev) | SPV preview, forced glow |
| `attached_sources.attach` / `detach`, `scene_scope.set_active_frame`, `hum_allocator` | ours | per sound event / 10 Hz / per frame scalar |
| `_rebuild_contacts` (the 1 s sweep and events) | ours | perception verdicts |

### 2.3 Out (recorded, with the reason)

| Item | Measured | Ruling |
|---|---|---|
| CEF panels: `PanelRegistry.render_all` (`SensorsPanel._snapshot`, JSON), `weapon_tactical_commands.sync`, `_forward_mouse_to_cef` | 6.5% + 0.9% + 0.8% | 1 (programme §2: "CEF UI panels: not this programme") |
| SDK `Effects` death presentation (`sim.effects` ≈ 45 ms of the B2d death frame, SIG-251) | not split | 22 |
| `release_tree` native, condition handler tables | per event | 21 |
| Light aggregation memo (`_aggregate_lights`) | 12 samples, 0.3% | 16 |
| `TGPoint3` / `TGMatrix3` arithmetic called from SDK scripts | ~15 samples | 1 (programme §5.4: value types stay Python) |
| Frame profiler `end_frame` | 35 samples, profiling runs only | 1 |
| Threading itself, TSan, a published snapshot, the stage barrier | — | Stage T (§15) |

## 3. Stage rules (decision 2, applied)

- **One branch** `ws/native-app-stage1112` off `ca70fd81b`, one worktree,
  one `build/`. Tasks run one at a time.
- **Broken between tasks is allowed.** Each task deletes the Python body it
  replaces in the same commit. No switch, no fallback mode, no oracle kept
  beside the native code. (A per-object refusal or attribute read for an
  object the rows cannot describe is not a mode: it is the 3e / 9+10
  fallback rule, counted, §12.)
- **Task 0 records every contract from today's code before any change**
  (§9). From then on the vectors are the only reference.
- **Checkpoint 1** after A+B, **checkpoint 2** after C (§10): golden A/B
  against `ca70fd81b` identical, every vector so far replays, the
  non-launch focused set green. No Mark. Red stops the stage.
- **End:** golden A/B identical, every vector replays, the launch tier
  (consent), the Release re-measure (consent), the merge gate (when Mark
  says merge), Mark's live check.
- **Reviews per track** (A+B together, C, D+E together), on the track's
  diff, the reviewer given the code, not this spec's conclusions.

## 4. Track A — foundations

### 4.1 Current mechanism (code-read)

- `released_compute(site, lambda)` (`host_bindings.cc:4655`): `ComputeDepth`
  (the tripwire, `mirror.h` `compute_depth`), `gil_scoped_release`,
  `ComputeSpan(compute_kernel(site))`, the test-only `GilProbe`
  (`:4595`). `enum class ComputeSite { K0, K1, K2, K3, K3Hits, Motion,
  Subsystems, kCount }` (`:4567`); `kComputeKernels = 7` timers. Sites: K1
  `:7760`, motion `:24199` / `:24266` / `:24301`, K0 `:25562`, subsystems
  `:25728`, K2 `:27291`, K3 `:27827`, K3 hits `:27881`. The checklist above
  `:4567` lists every mirror mutator and how it is kept off a compute.
- No `DAUNTLESS_REQUIRE_GIL` / `NoPythonScope` exists (grep). The build is
  Debug (`build/CMakeCache.txt:213`), so pybind11's
  `PYBIND11_ASSERT_GIL_HELD_INCREF_DECREF` already guards `py::handle`
  ref-counts; raw `Py_INCREF` / `Py_DECREF` are not covered.
- **TransformStore writes have no thread rule** (`engine/appc/transform_store.py`,
  `objects.py` `SetTranslate*` / `SetMatrixRotation` / `SetAngleAxisRotation`
  → `transform_set_position` / `_rotation`; `transform_alloc` / `_free`,
  `host_bindings.cc:22098-22130`): a mod thread's write during a released
  compute (motion, K3, warp states) is a data race today.
- **P** is "main thread only" by comment only (`presentation_rng.h:6`).
- The walk refuses off-main at entry (`aitree.cc:514`, `require_main_walk`,
  "Recorded for Stage 11"); the walk-internal off-main branches after it
  (e.g. `aitree.cc:631`, `pending_off_main()` inside a walk reader) are
  unreachable (9+10 ledger).
- **Frames** are recomputed in Python every frame: `native_combat._beam_frames`
  (`:10919`, every set, `frames.frame_of`), `_step_frames` (`:11336`, per
  step), `native_collisions.set_frames` (`:112`), and the C side converts
  the dict (`frame_table_from_py`, `host_bindings.cc:3186`; the beam,
  torpedo and VFX feeds since 9+10). `frames.frame_of` (`frames.py:39`)
  depends only on the set's mapped flag and its name's resolved system and
  anchor. The Set row already holds a frame door: `push_set_frame`
  (`native_combat.py:7983`, called by `SetClass.SetName` and
  `region_hooks.mark_mapped`), but it writes only the PROFILE frame (None
  for a mapped system without a radial profile, `_resolve_frame:7912`).

### 4.2 Native design (our design unless labelled)

**A1. Release machinery and guards.**
- `ComputeSite` gains `K4, Cloak, WarpStates, Nebula, Radiation, Tractors,
  Collisions, ProxReport`; the timers grow to 14 (indices 7-13, one per new
  site; K4 keeps 4). `combat_compute_take`'s range, the profiler rows
  (`k4.compute` exists; new `cloak.compute`, `warp_states.compute`,
  `nebula.compute`, `radiation.compute`, `tractors.compute`,
  `collisions.compute`, `prox.compute`) and the probe tests' `SITES` follow.
  Edited ONLY in A1.
- New `native/src/host/gil_guard.h`: `DAUNTLESS_REQUIRE_GIL(where)` (Debug:
  `PyGILState_Check() == 1` and `NoPythonScope::depth() == 0`, else a
  stderr line naming `where` and `std::abort()`; Release: nothing);
  `NoPythonScope` (thread-local depth, RAII). `released_compute` opens one.
  The macro goes at the raw C-API chokepoints pybind cannot see:
  `aitree.cc`'s `Ref` copy / destroy and each `HostBridge` op entry;
  `rowobj` lookups; `EffectQueue::append_objects` / `take` / `clear` and its
  `Release`; `k1_launch_modules`; `K1Held`; the timer, TimeSlice and tick
  queue entries; the roster's owned set order (`Cursor::begin` / `clear`).
- The tripwire (`refuse_during_compute`, an atomic load) is added to the
  TransformStore alloc / free / set doors, the effect-queue appends and the
  render-roster doors (D1).
- Source guard (`tests/unit/test_native_k1_holds_gil.py` extended): every
  `released_compute` lambda is ONE call into `cb::` or `transform_store()`
  with no `py::` / `Py` / `PyObject` token; no other binding releases.
  A CMake guard test: `native/src/combat/CMakeLists.txt` names no Python
  include or link.

**A2. Thread rules.**
- TransformStore: `transform_set_position` / `_rotation` called off
  `native_combat._MAIN_IDENT` queue a native record (index, generation,
  values) applied in order at `native_combat.drain()` (the 3e queue's
  drain point); `transform_free` off-main is deferred to the same drain;
  `transform_alloc` off-main raises `RuntimeError` (as `register` does,
  3e §2.5). Ruling 6.
- P: each draw binding refuses off-main with `RuntimeError` (ruling 7).
- The walk's unreachable off-main branches are deleted (ruling 8); the
  forwarders' off-main bodies (condition_set_active, `_dispatch_lost_focus`,
  the detach, the B5 mutators) stay.

*As built (Task A2):* the queue is `native/src/host/store_offmain.{h,cc}`
(one locked list of position / rotation / free records; a record whose
slot went stale before the drain is skipped and logged once on stderr).
Order in the doors: the set and free doors test the thread FIRST, so an
off-main call never reaches the store or A1's tripwire, which now guards
their main-thread halves (A1's tripwire test names its thread the main one
to reach them); the alloc runs the tripwire first, then the off-main
refusal. `native_combat.drain()` applies the store queue first, also with a
kernel session open (a main-thread store write is allowed then). P's
main-thread test and the store's are one function
(`store_offmain::on_main_thread`). The walk's one dead branch was
`owned_fast`'s `pending_off_main()` read-your-writes test: `owned_get` is
called only inside the walk, and `owned_set` / `memo_row` keep their own
main-thread test, which their off-main callers (`dispatch_lost_focus_impl`,
`aitree_eval_conditional`) reach. The held-compute test holds kernel M
(which reads and writes the store), not K0 (which reads no transform).

**A3. The frames table on the Set row.** `push_set_frame` (the existing
door, same callers, plus `resolve.reset_cache`'s re-push) also writes
`set_frame_sys` (int64: a process-wide interned id of the frame key's
system, or -1 for the set's own one-set frame) and `set_frame_anchor`
(3 doubles; zero for -1). Two sets share a frame exactly when both ids are
equal and ≥ 0, or they are the same set (`frames.offset_between`'s rule,
`frames.py:61`). A C reader `frames_table::offset_between(a, b)` and
`frame_of(set)` replace the dicts: `_beam_frames`, `_step_frames`,
`set_frames`, `frame_table_from_py` and the feeds' `frames=` arguments are
deleted. Python's `frames.frame_of` stays the API for Python readers
(unchanged body; a parity test ties it to the row for every set of the
recording's scenes).
The **viewed set** (`frames.viewing_set()`, Python: the explicit rendered
set or the player's) is pushed once per frame as a scalar
(`_h.frame_view_set(set_or_None)`) before the first reader (the reconcile).

*As built (Task A3):* `SetRow::set_frame_sys` takes a third value,
`kFrameUnresolved` (-2), written when `frames.frame_of` raises at the door:
every native reader refuses that set (the feeds' `frames` skip, K3/K4's
`frame` refusal, `frame_offset`'s ValueError), where the per-frame tables
it replaced refused a set they could not frame. The row rule is the combat
library's (`frames_table.h` `frame_offset`, `frames_internal.h` for the
feeds, `step_scan.cc` `offset_between` for K3/K4: each keeps its old
refusal order); `native/src/host/frames_rows.{h,cc}` holds the interned
system ids, the Python readers and the view scalar (`view_handle()`
re-checks the row: -1 once freed). Fix round 1 (like for like): the Set
row also carries `set_in_manager`, written at the manager's doors (the
`SetManager._sets` order push, `set_index_set_order`; a row made while its
set is already in: `set_index_member_push` from `push_set_frame`); every
reader the deleted manager-built tables fed (the beam, torpedo, VFX,
explosion-light, particle, ship and emitter-light feeds, `frame_offset`)
refuses a set outside the manager as the missing entry did, after
`sets.current_manager_sync` made natively (`frames_rows::sync_manager`).
Collisions build their step's table from the rows of the manager's sets
and the chunks' sets (`coll_frames_from_rows`), as `set_frames` did, until
C1. K3/K4 do NOT check membership: the deleted per-step table framed the
step's sets with no manager filter. The feeds still take their view
handle from Python's `_view_handle` (its `view_row` count); nothing reads
`frame_view_handle()` yet. `combat_step_frames` is deleted;
`combat_step_dump()["frames"]` reads the rows (R7's observer unchanged).

*Track A+B fix round 1 (rulings AB-1 to AB-4):*
- AB-1: the effect queue's object append keeps its Debug GIL check but NOT
  A1's compute tripwire: no released compute reads the queue's entries, so
  the tripwire only made a mod thread's post raise by timing. The store
  doors keep theirs.
- AB-2: a write to data a released compute reads never lands during one.
  Off the main thread: `set_index_set_order` (a mod thread's `AddSet` /
  `RemoveSet`) swaps the order at once but defers the Set rows' membership
  to the main thread's next settle (`set_index_offmain_drain` in
  `native_combat.drain()`, or the next main-thread push, which settles
  whole); `proximity_retrigger` patches nothing, and the drain drops the
  table for the next pass to rebuild (`proximity_offmain_drain`); the
  host-only `combat_step_roster` / `_scan` / `_reset` raise. Pinned by
  `tests/unit/test_stage1112_offmain_writers.py`.
- AB-3: `push_set_frame` keeps -2 for a raising `frame_of` but logs its
  type and text once; the collision step counts the sets its frames table
  drops for an unresolved frame (`native_collisions.frame_skips()`).
- AB-4: `transform_offmain_clear` applies queued frees (drops only the
  writes); both resets drop the step scan's held roster; the walk-state
  release's `NoPythonScope` is source-pinned; the walk-guard test asserts
  the guard is compiled in (`_h.gil_guard_compiled()`, a Debug build).

### 4.3 Order to keep

- Nothing computed moves: A changes no value. Frame ids are this process's
  interning, never compared across runs; only equality is observable.
- `push_set_frame` keeps its `@_main_or_queue` rule.

### 4.4 Risks

- A store write queued off-main is invisible to the writer until the drain
  (ruling 6).
- A Debug abort in a test that was "working" by luck (a raw decref without
  the GIL): that is a found bug, fixed at the cause.

## 5. Track B — the held sim stages

### 5.1 Current mechanism (code-read, lines at `ca70fd81b`)

| Stage | Binding | GIL | Python inside the call |
|---|---|---|---|
| Defensive cloak | `combat_defensive_cloak_step` `:24650` | held | gather `roster::handles_of(Ships)`; apply `append_native`, a refusals `py::dict` |
| Warp states | `combat_warp_states_step` `:24737` | held | a `py::list` append INSIDE the per-handle loop |
| Nebula / radiation | `:25817` / `:25890` | held | `si::key_of(pset)` gather; apply appends + dict |
| Tractor force | `:25961` | held | gather; apply a `py::list` of captures |
| K4 | `combat_k4_eligible` `:27991` (`ComputeSpan(4)` only) | held | apply a list; its input `combat_step_scan(ships, ...)` (`:27935`) walks a Python list of ship objects (`step_scan_ships`), fed by `_ships_this_tick = list(_all_ships_for_tick())` (`host_loop.py:11075`), itself `combat_roster_object_list("ships")` (`:1914`) |
| Motion publish | `:24802` | held ("one short copy") | — |
| Proximity | `proximity_pass` (8c, `proximity_pass.h`): C epoch + C pass loop; BUILD is Python (`proximity_table._build_pass:266` → `_build:187`, every check's `_check_objects`, `_anchor`, `_proximity_radius`, `location_is_stored`); the report (`TransformStore::proximity_report`) reads Python-owned buffers | held | per reported row `_run` (SDK handlers) |
| AI walk core | `aitree.cc` `enter_core`; `ai_walk.h:329`: "The core does not release the GIL" | held | every bridge op |

### 5.2 Native design

**B1. Release the environment stages.** Pattern (recon §1.3, unchanged):
gather under the GIL into C++ values; ONE `released_compute(site, ...)`
around the single library call; apply under the GIL. Warp states first
collect refusals into a `std::vector`, then one release around the whole
per-handle loop (a library function `warp_in_step_all(mirror, store,
handles, dt)` returning the refusals; the loop moves into the library so
the lambda stays one call). Motion publish: held by policy (ruling 5).

**B2. K4 and the native step scan.** `combat_step_scan` takes no list:
it walks `native_roster::Ships` (iter_ships' order, as C1 of 9+10 proved
for the lock scan) and reads each ship's row; the step's frames come from
A3's table (`_step_frames` deleted). K4's call is released. The tick's
`_ships_this_tick` list stays for its other Python readers (it is already
one C call).

**B3. Proximity.** The BUILD moves into C (`proximity_pass.cc`): the same
levels walk (`_levels`, `_build`, `_want`, `location_is_stored`) through
C-API attribute reads of the check objects in the same order, the first
trigger type per object id as `_build`'s `first` dict, the `_ALWAYS` /
`_WHOLE_CHECK` rows. The table (anchors, objects as strong refs, `r2`,
`want`) is a C++ struct, not Python buffers, so the report reads C++
arrays and is released (`ComputeSite::ProxReport`). RUN and FINISH stay
the installed Python callables. `_rebuild` / `reusable_table` become C
readbacks for tests.
Finding (code-read; Task 0 pins it): at base a death moves the epoch
twice — the tree release's `ProximityCheck.RemoveAndDelete`
(`ai.py:1856-1864`, `proximity_table.touch`; the SDK's
`ConditionInRange.__del__` calls it) and the end-of-linger set
removal (`ship_death._remove:211` → `sets.py:507`, `touch_sets`). This
stage does not change it.

**Corrected at END:** a ship death moves the proximity epoch ONCE, not
twice. Only the tree release's `touch` moves it. `ship_death._remove` calls
no proximity door (Task 0's R6 pins that, and B3 confirmed it). The same
correction applies to the §1.2 B3 row and anywhere else this spec says "twice".

**B4. The AI walk: guard, not release** (ruling 2). `enter_core` opens a
`NoPythonScope` around each core segment (set on entry and on each op
return, cleared for the op), so a Python touch from inside the core aborts
in Debug. `aitree_bridge_counts()` gains `ops_per_tick` (a running max and
a last-tick count) for Stage T's sizing; measured at the END (launch,
consent).

### 5.3 Order to keep

- Release in place reorders nothing: every value and every queue entry is
  as today (the existing differentials `cloak_warp_oracle`,
  `nebula_radiation_oracle`, `oracle_k4` stay green; the golden A/B is
  identical).
- B2: the scan's ship order and exclusions equal today's list (R7).
- B3: the table's rows in today's order (R6); the epoch rule unchanged.

### 5.4 Risks

- **Contention** (recon §1.5, platform): each release point can stall up
  to the switch interval (5 ms) when another CPU-bound Python thread
  exists. None exists in the engine (only `log_tee`'s follower). The END
  capture records release points per tick (the probe's `calls`).
- B3's C build reads Python objects (check lists): still GIL-bound; only
  the report is released.

## 6. Track C — collisions, debris, ghosts

(2026-11-27, C runtime phase 2: the Python collision fallback and the ASK
path named below are deleted, T20 slice 20-J (a case C cannot decide is a
counted refusal); the walk counts (`native_collisions._counts`), the
keyless refusal (`collision_state._refuse`) and the ghosts' Python-offset
count are C since slice 20-Z2: THE WALK COUNTS, `collision_stops.h`; THE
KEYLESS REFUSAL, `collision_doors.h`; `ghosts_counts()['rowless_offsets']`,
`rock_ghosts.h`.)

### 6.1 Current mechanism (code-read)

- `native_collisions.tick` (`:185`): `combat_collidables()` (Python objects
  list + keys), the debris tail (`debris_chunk.live()`, `__dict__` reads,
  `collision_state.push_chunk`), `set_frames(sets)` and `constants()` (two
  dicts per frame), `combat_coll_begin` (held), then a loop of
  `combat_coll_next()` (held) returning a dict per stop: IMPACT → `_impact`
  (`:299`): `_emit_planet_collision`, then (not for chunks)
  `_emit_cloaked_collision`, `_emit_object_collision`, then per movable
  side `_trace_own_hull` (Python mesh trace) + `combat.apply_hit`
  (`combat.py:625`: native first, `_apply_hit` on a refusal); GRIND →
  `_grind` (`:340`); ASK → `_ask` (`:381`, Python). Chunk poses are written
  back to `chunk._loc` per stop.
- `AddEvent` dispatches synchronously (`event_bus.cc:620`, the C bus of
  4d): an `ET_PLANET_COLLISION` handler runs before the walk resumes, and
  the walk re-reads live state after every stop (`collision_step.h`).
- `debris_chunk` (`debris_chunk.py`): `DebrisChunk` is a Python body
  (`_loc` TGPoint3, `_rot` TGMatrix3, `_vel`, `_current_angular_velocity`),
  `tick:205` integrates position and rotation per chunk per frame, releases
  parent masks, pushes the renderer transform through `frames.in_view`
  and `collision_state.push_chunk`; cap `kMaxLiveChunks = 32`, oldest
  evicted. `spawn:126` draws the tumble axis from module `random` (S2).
  Called from `host_loop.py:11308` (`sim.debris_chunks` 0.011 ms; measured
  C-667 log).
- Rock ghost pairs (`rocks/death.py:321-350`): a Python list of
  `{a, b, time_left}`, per tick `time_left -= dt`, `ghost_peer_gone`
  (`collisions.py:165`: chunk liveness by identity, `IsDead`, containing
  set), `spheres_clear` (`:185`: frame offset, positions, contact radii),
  then `_set_pairs([a, b], True)` (`EnableCollisionsWith` both ways,
  per-pair swallow), removal by identity.

### 6.2 Native design

**C1. Inputs and the per-segment release.** `combat_coll_begin` takes no
dicts: frames from A3, the constants pushed once at import and on change
(`native_collisions.push_constants()`, called where each constant's module
sets it; R2 proves no constant changes mid-run in the scenes), the roster
from `combat_collidables` with the chunk tail appended natively from the
chunk table (C2). `begin`'s snapshot and each segment of the pair walk up
to the next stop run in `released_compute(ComputeSite::Collisions, ...)`.
The Python driver loop stays until C4.

**C2. Debris chunks native.** A chunk record in the collision store
(`ChunkRow` exists: it gains velocity, angular velocity, rotation, mass,
radius, scale, centroid, set handle, iid, the parent mask state, live
order). `debris_chunk.spawn` keeps its Python body up to the draws and
the parent reads (S2, gameplay), then registers the record
(`_h.chunk_spawn(...) -> key`); `DebrisChunk` becomes a thin class whose
getters (`GetWorldLocation`, `GetWorldRotation`, `GetVelocity`,
`GetContainingSet`, ...) read the record (C getters, `c_getters` pattern).
`_h.chunks_tick(dt)` does the cap eviction (renderer destroy natively),
the integration (same arithmetic, exact-FP list: `R · D` with
`MakeRotation` order X, Z, Y as `_integrate_rotation`), the mask release
after every chunk moved, the transform push through `g_world` and A3's
frame offset with the hide-on-other-frame rule. `live()` is a readback of
the objects in order. `clear` / `reset_mission_state` / `IN_FLIGHT_RESETS`
empty the table.

**C3. Ghost pairs native.** `_h.ghosts_add(objs)` (from `_ghost`, after
the mask), `_h.ghosts_advance(dt)` reproducing the snapshot walk, the
order of checks (gone → expired → clear), the fail-open swallow (logged
`"rock ghost separation"`) and identity removal. Gone and clear read rows:
a chunk by its record's liveness, a ship by `obj_deleted` / `_dead` /
`_containing_set`, contact radius by the same rule `contact_radius` uses
(ported, exact-FP; R3 pins it). The unmask is a callout to each side's
`EnableCollisionsWith` by attribute (an ACTION, the 9+10 patch rule),
per-pair swallow kept.

**C4. Impacts and grinds native (CUT LINE).** The walk loop moves into C
(`native_collisions.tick` becomes the setup plus one `_h.collisions_run(dt)`):
per IMPACT, in today's order, callouts `collisions._emit_planet_collision
(a, b)`, then (neither a chunk) `_emit_cloaked_collision(a, b)` and
`_emit_object_collision(a, b, contact, |j|, off)` (looked up by name at
each call: SDK-forced posts, synchronous handlers); then per movable side
the hull trace through `mesh_queries` (the C body `_trace_own_hull`'s
`ray_trace_mesh` called) and the native damage entry with the same
arguments `_impact` passes (`weapon_type="collision"`, tangents, decal
radius and dent, `bypass_shields`, the shield point, `single_impact`,
`shield_radius`); a refusal calls `combat._apply_hit` by name (counted).
GRIND likewise, no events. ASK: the record handed to `native_collisions._ask`
(Python, unchanged; counted). The segments between stops are released
(C1). `presentation_rng.check_gameplay` and `step_memo.forget()` around
each native hit as `apply_hit` does (the C twin, or the module call: the
C3 precedent reads `step_memo._depth`).

### 6.3 Order to keep (SDK-observable)

- Pair order, the event order per impact (planet, cloaked, object A then
  B), all events before the damage, A's damage before B's (E1M2's Haven
  counts because `ET_PLANET_COLLISION` posts before the impact damage:
  `event-emitter-gaps.md` #13).
- A handler's change is seen by every later pair (the live re-read).
- Chunk eviction before integration; mask release after every chunk moved.

### 6.4 Risks

- The golden scenes have few collisions; R2's directed scenes carry the
  contract (impact with a handler mutating shields, a handler removing a
  member mid-walk, chunk-ship, chunk-chunk, planet).
- `_trace_own_hull` in C must use the hull's SIM pose (`hit_pose_of`), as
  every gameplay query does (CLAUDE.md "Native ship motion").

## 7. Track D — the render half

### 7.1 Current mechanism (code-read)

- The session map `session.ship_instances` is a `TrackedInstances` owner
  (`engine/core/tracked_instances.py`, 9+10 A1): every mutating door writes
  `obj_iid` on the ship's Object row. Doors in `host_loop`: clear `:6354`,
  realize `:6703`, teardown pop `:6801`, reconcile pop `:7044`,
  bridge-player realize `:8151`.
- `_sync_instance_transforms` (`:9986`): `_pairs = list(ship_instances.items())`;
  `nrf.ships(_pairs, ...)` (`native_render_feed.py:277`: `_split_rowed`
  one `native_combat.slot` per ship, `note_path` per ship, `_view_handle`,
  `render_feed_ships`); `nrf.glow(_pairs, ...)` (`:459`, `_glow_split`);
  the warp hide per ship (`hull_visibility.hide(iid, "warp")`);
  `interp_compose`; `xform_buf.prune`; four dead-key prunes of session
  dicts.
- `_push_cloak_refraction` (`:992`) → `nrf.cloak(pairs, player)` (`:174`);
  `_push_running_lights` (`:905`) builds `by_iid` and `hidden` (scope ∪
  `hull_visibility.hidden_iids`) per frame, `nrf.running_levels` (`:205`),
  the articulated re-send; `hull_visibility` (`hull_visibility.py`, 64
  lines: per-frame reason sets, `flush` pushes `set_visible` on change).
- `torpedo_feed` → `nrf.emitter_lights` (`:804`, `_emit_split`).
- `_reconcile_runtime_instances` (`:6904`): per set of the viewed or
  player frame (`frames.offset_between` twice per set), per ship
  (`_iter_ships_in_set`): the scope decision
  (`render_scope.within_draw_distance`, hysteresis on `shown`), realize
  lists, `_set_scope_visible`; then the removal loop over every key;
  QuickBattle `apply_player_identity`; `_sync_player_identity`.
- `_aggregate_backdrops` (`:6025`): `sp.vantage_for_set(pSet, model)` and
  `sp.project_sky(vantage, model)` every frame when the procedural sky is
  on: a pure function of the set (its system's vantage), the loaded model
  and the toggle.
- K2 rests shift by the target set's `frames.view_offset` captured at the
  session's begin (`k2_beams.cc` `queue_contact`); HIT_PRESENT by the
  instance's `sim_view_offset` (`mesh_queries::view_offset`): two rules
  (9+10 spec §8, Track D+E review Minor 3).

### 7.2 Native design

**D1. The render roster.** New `native/src/host/render_roster.{h,cc}`: an
ordered table of (row handle, InstanceId, flags) kept by the SAME doors:
`tracked_instances._write` (the owner's door) calls
`_h.render_roster_set(h, code)` / `_drop(h)` / `_clear()`, replicating
dict order (an overwrite keeps its position; a pop then re-insert moves it
to the end). A key with no row is counted (`render_roster_unrowed()`) so
`native_render_feed.refusals()["no_row"]` stays what the splits counted.
Items A, B, C, D, E (`render_feed_ships`, `_glow_update`, `_cloak`,
`_running_levels`, `_emitter_lights`) iterate the roster in its order: no
pair list, no `_split_rowed`, `_glow_split`, `_emit_split`; `note_path`
and the per-item path counts move into the roster (a path byte and a
log-once mark per entry). The dev force-python set is pushed once per
frame (`_h.render_roster_force_python(iids)`, usually empty) and those
entries come back to Python for their bodies. The native caches forget at
the teardown doors (`render_feed_forget` and friends move inside
`_drop`), so the four per-frame prunes and `xform_buf.prune`'s set are
deleted; the Python-only session dicts are pruned at the same doors.

**D2. The hide mask.** A per-entry bitmask in the roster with
`hull_visibility.REASONS`' bits (scope persistent; warp, bridge, spv,
cloak per frame); `begin_frame` clears the per-frame bits natively;
`flush` natively (`set_visible` only on change, entries not in the roster
forgotten). Cloak (item C) sets its bit and pushes the cloak-pass list to
the renderer directly; its `{iid: frac}` stays native for item D. Running
lights (item D) read the mask with the constant exclusion (cloak, spv),
so CLAUDE.md's "a NEW hull hide must be mirrored in `_push_running_lights`"
holds by construction (a new reason is a new bit). The warp hide: one
per-frame scalar (`streak_intensity() > 0` and active) pushed once, the
player-in-viewed-frame exception from A3. **Frozen frame**
(`_run_frame_sim`'s branch that skips the sync): the warp bit is NOT
cleared by `begin_frame` while frozen (today it is re-recorded from
`session.warp_hidden_iids`). `hull_visibility.hide` / `hidden_iids` /
`hidden_for` / `flush` stay as thin forwarders for the bridge and SPV
writers and the readers.

**D3. The native reconcile diff.** `_h.render_reconcile(player, centre)`
(view from A3's pushed scalar): per set of the viewed or player frame
(A3), the set's ships in `_iter_ships_in_set` order from the SetIndex,
the scope decision ported bit-exact (`within_draw_distance` with `shown`
= in the roster and the scope bit clear; positions from the SIM store,
never `interp_sample`), the player rule, the "no centre" rule; returns
`(realize_by_set, teardown)` — realize lists as row objects in today's
order, teardown entries for roster ships in no kept set — and applies the
scope-bit flips itself. Steady state returns two empty lists. Python then
runs `realize_set_objects` per set with its list (unchanged), the
teardown body per entry (unchanged), the QuickBattle identity and
`_sync_player_identity`. The no-view branch (legacy all-sets reconcile)
stays Python (no view: menus, loads). Realize stays BEFORE
`_xform_buf.capture()` (`test_scene_reconcile_ordering.py`).

**D4. Backdrop memo; K2's view offset.** `_aggregate_backdrops` keeps its
body behind a memo keyed (set handle, procedural toggle, model identity);
the renderer push is skipped when the result object is the same as last
frame's (`set_backdrops` today re-sends every frame). K2 rests use the
instance's `sim_view_offset`, as HIT_PRESENT (§7.5).

### 7.3 Order to keep

- Roster order = the owner map's iteration order (R1 compares).
- The reconcile stays the first visibility writer, after the sim and
  before `_sync_instance_transforms`, the camera and `_apply_render_origin`
  (`tests/host/test_scene_reconcile_ordering.py`); the hand-off within a
  frame (`_rebase_player_render`, `_rebase_view`) precedes the view push.
  **Corrected at END (the order as built, `engine/host_loop.py`):** the
  hand-off itself (`handoff.tick(player)`, part of the sim) runs first. The
  viewed set is then pushed (`_push_frame_view`) right before
  `_reconcile_scene`; the chunk tick pushes it once earlier in the frame
  for its own readers. After the reconcile, `_xform_buf.capture()` runs and
  only then `_rebase_player_render` and `_rebase_view`, which re-seed the
  drawn pose and the cameras for the new region. They run before the
  handover smoother, `_sync_instance_transforms`, the camera and
  `_apply_render_origin`. So the rebase calls FOLLOW the view push; they do
  not precede it. A frozen frame (pause) pushes the view and reconciles the
  same way.
- Attached dynamic lights still resolve in `frame()` after the transform
  sweep (`test_attached_lights_resolve_ordering.py`); item E emits
  body-frame entries.
- `InstanceId` is a value (9+10 FIX-DE: C `tp_hash` / `tp_richcompare`):
  realize / teardown lists may carry fresh objects.

### 7.4 Risks

- **Green ≠ game feel** (memory): a hidden hull, a floating light, a
  one-frame-late realize are invisible to headless tests. Mark's live
  check is the real gate (§11).
- The roster and the session map drifting: one writer (the owner's door)
  and an audit test (roster == owner map, after scripted realize /
  teardown / sweep / clear / re-insert).

### 7.5 K2's view offset (the one proposed behaviour change)

K2 rests move onto the instance's `sim_view_offset` (HIT_PRESENT's rule).
They differ only in the frame after a view or set change before the next
sync push (a dash hand-off, a set-to-set arrival): today a K2 rest's
anchor and splash are off by the view delta for that frame (9+10 D5
review: the instance rule is the correct one). R11 (K2 rest vectors) does
not move (9+10 spec §8); `tests/unit/test_native_present_queue.py`'s
`[shift-*]` cases (launch tier) pin the old formula and are re-pinned in
the same commit, the ruling named. Golden A/B must stay identical. §16
asks Mark to confirm.

## 8. Track E — other per-frame feeds of ours

### 8.1 Current mechanism (code-read)

- `tick_audio` (`host_loop.py:266`) runs even with audio off (the capture
  had `OPEN_STBC_AUDIO=0`: `_audio_mod` is the host's audio module with a
  null backend; inferred from the 285 samples). `attached_sources.pump`
  (`attached_sources.py`): per entry `handle.is_live()`
  (`_audio.is_finished(pid)`), `node_world_position(node)` (the node's
  `GetWorldLocation()`, number checks, `frames.viewing_set()`,
  `frames.containing_set(node)`, `offset_between`), `SetPosition`, the
  velocity from the previous position over `dt` with the ≥ c discontinuity
  guard, `SetVelocity`. Nodes are `_ObjectNodeRef`s (`objects.py:57`, a
  weak ref to the owner) in the engine's own attach path
  (`tg_sound.py:321`).
- `perception.refresh_distances` (`perception.py:288`): one
  `contact_index.ship_positions_in(pSet)` read, then per contact
  `dataclasses.replace(c, surface_gu=_surface_gu(d², ship))`;
  `_surface_gu` reads `GetRadius()` when implemented; `Contact` is a frozen
  dataclass with no `__post_init__` (grep).
- The native SelectTarget rating (`host_bindings.cc:11443-11700`) calls,
  per candidate, `StartGetSubsystemMatch(CT_WEAPON_SYSTEM)`, a
  `GetNextSubsystemMatch` loop with `GetCombinedConditionPercentage()` per
  system, `EndGetSubsystemMatch`, and the hull's
  `GetCombinedConditionPercentage()`, by attribute (it honours a patch, as
  the SDK body would). Both are Python bodies: `subsystems.py:953`
  (`return self.GetConditionPercentage()`, itself a C getter) and
  `ships.py:2133` (a list comprehension over the subsystems matched by
  `subsystem_class_for_ct`).

### 8.2 Native design

**E1. The attached-source table.** New `native/src/host/audio_attach.{h,cc}`:
records (pid, owner row handle + generation, prev pos set / value).
`attached_sources.attach(handle, node)` keeps its checks and, for an
`_ObjectNodeRef` whose owner has an Object row, calls
`_h.audio_attach(pid, owner)`; any other node is stored with a strong ref
to the node and read through its `GetWorldLocation` attribute by the C
pump (counted `audio_attach_python`; none in stock: our design, the 9+10
"copy the deleted Python's outcome" rule). `detach` → `_h.audio_detach`.
`pump(dt)` → `_h.audio_pump(dt)`: per record, in insertion order (dict
order: re-attach replaces in place): dead pid → drop; owner row freed →
drop (the weakref's None); position from the store; the frame rule from
A3 (viewed set pushed per frame: none → raw; node's set none → raw; other
frame → drop); `AudioSystem::set_position` / velocity with the same
double arithmetic, then the float cast the binding does today; the
discontinuity guard (`kSpeedOfSoundGU`). `owner_frame` reads the record.
Exact-FP list.

**E2. Contact distances.** `_h.contacts_refresh(contacts, observer) ->
tuple`: the observer's set (row), its position from the store; per record
in order, the ship's position from the store when the ship is a member of
that set (SetIndex), else the record unchanged; `surface_gu` by
`_surface_gu`'s arithmetic with the radius from the row's `_radius`
(state read; a row-less ship: the `GetRadius` attribute when
`ids.implements`, through the C-API); a NEW record made as
`dataclasses.replace` would (a fresh `Contact` with the same field values
and the new `surface_gu`, built through `Contact.__new__` + the frozen
fields' `__dict__` copy: equal to `replace` because `Contact` has no
`__post_init__`, `InitVar` or `init=False` field — a guard test pins
that). `refresh_distances` forwards.

**E3. The rating's App callbacks.** `ShipSubsystem.GetCombinedConditionPercentage`
becomes a C fixed method (`c_getters`, the 4a / 7b pattern) calling the
C `GetConditionPercentage` body; `ShipClass.StartGetSubsystemMatch` /
`GetNextSubsystemMatch` / `EndGetSubsystemMatch` become C methods over the
subsystem list with `subsystem_class_for_ct`'s table pushed at import (the
iterator a small C object; `None` filter → an empty iterator). The native
rating keeps calling them by attribute (patches honoured as today).

### 8.3 Order to keep

- Audio: per-record order of `set_position` / `set_velocity` calls (R4,
  through the null backend's call log).
- Contacts: record order; an absent ship's record is the SAME object.
- Subsystem match: the matched order and membership (R9).

### 8.4 Risks

- The audio pump with audio ON is not measurable headless; the null
  backend's call log is the contract (R4) and Mark's live check covers
  positional sound (§11).

## 9. Stage-start recording plan (Task 0: before ANY code change)

Recorded from `ca70fd81b` by recorders committed in Task 0; generated
(`--record`), never hand-edited; gzipped (mtime 0, no name) above ~200 KB;
compared on decompressed text; each with a completeness test; objects by
label, floats by `.hex()`. Each recorder is shown to catch planted
mutations (cp-backed, diff-verified restore) before its vectors are
committed. All non-launch (in-process scenes; `sdk_ai_world`; a fake
renderer recording its calls; `tests/helpers/fake_instances.py`).

| # | Contract | File | How |
|---|---|---|---|
| R1 | Render half | `tests/fixtures/render_half_vectors.json.gz` | new `tests/helpers/render_half_scenes.py`: realize / teardown / sweep / clear / re-insert, cloak on/off, running lights (incl. an articulated part), warp hide, a frozen frame during a warp hide, scope crossings with hysteresis, the player off-frame, SPV force-python, a planet; per frame the ordered renderer calls (`set_visible`, cloak list, running levels, `render_feed_*` inputs, realize / teardown order), the path counts and refusals |
| R2 | Collisions | `tests/fixtures/collision_vectors.json.gz` | `collision_diff` scenes + directed ones (planet impact, ship-ship, grind, chunk-ship, chunk-chunk, ASK, disabled masks, a handler mutating shields mid-walk, a handler removing a member): per frame the event posts in order, each `apply_hit`'s normalised arguments, poses and chunk poses after |
| R3 | Debris + ghosts | `tests/fixtures/debris_ghost_vectors.json.gz` | chunk spawn (S2 scripted), ticks across a frame change, cap eviction, mask release; ghost pairs: expiry, peer gone (chunk evicted, ship dead, out of set), clear, a raise in `spheres_clear` |
| R4 | Audio pump | `tests/fixtures/audio_pump_vectors.json.gz` | null-backend call log over: owner moves, owner freed, dead pid, re-attach, cross-frame node, no view, a teleport (≥ c) |
| R5 | Contacts | `tests/fixtures/contact_refresh_vectors.json.gz` | records before / after (planet radius, absent ship, observer in no set) | **Corrected at END:** a planet's contact record is KEPT, never re-measured (ruling M1; `perception.py` lists ships only), so "planet radius" is not an input. |
| R6 | Proximity build | `tests/fixtures/proximity_build_vectors.json.gz` | the built table rows (order, want, centre, r2) for directed check lists; the epoch moves across a scripted death (tree release, end of linger) |
| R7 | Step scan | `tests/fixtures/step_scan_vectors.json.gz` | `combat_step_dump()` after scans of scripted fleets (rocks, a row-less double, a ship leaving its set mid-tick) |
| R8 | Frames | `tests/fixtures/frames_table_vectors.json` | for every set of scripted systems: `frame_of` key class (system / own) and anchor hex, across `mark_mapped`, `SetName`, `resolve.reset_cache` |
| R9 | Subsystem match | `tests/fixtures/subsystem_match_vectors.json.gz` | per stock ship class (`sdk_ai_world`): `StartGetSubsystemMatch(CT_*)` sequences by subsystem label for every CT tag the SDK uses, and `GetCombinedConditionPercentage` hex per subsystem after scripted damage |

Existing contracts that must keep replaying: every `tests/fixtures/*_vectors*`
(9+10's R1-R11, 8's proximity pass / timers / TimeSlice / tick queues,
7d's set doors, the 7c AI walk vectors and launch digests), the render
goldens, `test_stock_particle_output_unchanged.py`.
**Before** captures: C-664..C-667 (ruled valid: same code). One more,
launch with consent: AI ops per tick at 64 / 128 (needs B4's counter, so
it is an END capture only).

## 10. Checkpoints

**Checkpoint 1 (after A + B; headless, no Mark):** golden A/B against
`ca70fd81b` identical; R6, R7, R8 and every existing vector replay; the
A / B focused set and the tree guards green.

**Checkpoint 2 (after C):** the same, plus R2, R3.

A moved scene or vector stops the stage: diagnose (gen-2 GC pass ticks
first for a golden), then Mark rules.

## 11. Verification

**Per task (non-launch):** the plan's focused files (each grep-checked for
launches), the tree guards (`tests/docs`, `test_path_indirection`,
`test_install_write_guard`, `test_gate_tiers`, `test_owned_field_guard`,
`test_owned_field_guard_cxx`), `test_c_getters.py` when a `c_getters`
table changes, gtests (`ctest -R` the new suites).

**Quiet pins (non-launch, new):**
- `test_render_half_quiet.py`: a steady frame (no realize, teardown or
  hide change) enters no Python frame under the reconcile, the sync and
  the cloak / running-light pushes;
- `test_audio_pump_quiet.py`: a pump over native records enters none;
- `test_contacts_refresh_quiet.py`;
- `test_collisions_quiet.py`: a frame with no contact enters none after
  the driver's entry (and, after C4, a frame with an impact enters only
  the three `_emit_*` callouts);
- `test_stage1112_release_sites.py`: each new site, probe armed:
  `released[site] == calls[site]`; a throw → the session abandoned, the
  queue empty; a store write from another thread during a held compute is
  queued, not applied.

**Stage end (controller; Mark):**
- golden A/B against `ca70fd81b`: identical;
- every vector replays;
- the launch tier (controller's list; suggested: `test_golden_fights.py`,
  `test_native_gil_release.py` and `test_native_off_lock_stress.py` with
  the new sites, `test_native_collisions_differential.py`,
  `test_native_render_feed_differential.py` (retired with its oracle at
  D1, see ruling 24: replaced by R1), `tests/host/test_scene_reconcile_ordering.py`,
  `tests/host/test_attached_lights_resolve_ordering.py`,
  `test_stage4_exit_no_python_ship_pass.py` (proximity build growers
  gone from `REMAINING`), `test_native_present_queue.py` (re-pinned),
  `test_stage3e_stock_counters.py`, the render-golden tests);
- Release captures (consent): `combat_stress` 128 profiler + py-spy (the
  C-664..C-667 recipe) → a new SIG: expect `contacts.distances`,
  `sim.render_xforms`, `sim.reconcile`, `scene_push` and `tick_audio`'s
  share down, the sim rows flat; release points per tick; AI ops per tick;
- the merge gate when Mark says merge;
- **Mark's live check:** a 128-ship Quick Battle (cloakers decloaking,
  running lights on a modded ship, a ship crossing the draw distance at
  the edge of a big map), the bridge view and back, the Ship Property
  Viewer preview, a set-to-set warp (transit hide, a frozen frame during
  it) and an in-system dash, positional sounds (phasers, torpedoes) with
  audio on, the target list's ranges, a ship ramming another and a
  planet (E1M2 Haven), a hull breakup with tumbling chunks, an asteroid
  breakup (ghosted pieces), QuickBattle RecreatePlayer.

## 12. Fallbacks: one rule for this stage (our design)

Production objects have rows. What a native body does when a row cannot
answer copies the deleted Python's outcome (the 9+10 rule): an attribute
read through the C-API, counted, where the deleted Python read one
(audio's row-less node, contacts' row-less ship, ghosts' row-less peer);
a counted refusal where today's code refuses (roster keys with no row,
collision `no_row`). No per-call patch gate on any App method (programme
§3.2).

**Corrected at END: the override split is a deliberate rule, not an
accident.** Two groups of readers treat a class override of
`GetWorldLocation`, `GetTranslate`, `GetRadius` and `GetContainingSet`
differently:
- The scene reconcile, the audio attached-source pump and the contact
  refresh honour an override. They read the store or the row only while
  the method is the stock one; an override is called and counted as a
  fallback (`python_positions`, `python_radii`, the reconcile's and pump's
  counted Python reads).
- The rock ghost walk and the collision walk read rows and ignore an
  override (rulings C3-3 and the collision rulings C1/C4: state reads come
  from rows, the 9+10 patch rule).
The reason: the first group draws or reports what a mod's override says a
ship is; the second decides physics from the sim state, which an override
must not change.

## 13. Rulings

1. **Ruling: scope by measured share and by the programme boundary — IN:
   the audio pump, contacts, the render roster / hide mask / reconcile /
   backdrop memo, the proximity build, the frames table, the two rating
   callbacks; OUT: CEF panels, `weapon_tactical_commands.sync`,
   `_forward_mouse_to_cef`, `hum_allocator`, player input, `TGPoint3`
   math, the frame profiler — the IN rows are our per-frame Python over
   ships or sounds (programme §2: object state and feeding the renderer
   are C++); the OUT rows are UI (programme §2: a separate track), SDK
   value types (§5.4), per-player or 10 Hz work, or instrumentation —
   cost if wrong: the UI track inherits 7.5% of the Python phase
   (`render_all` alone 6.5%), recorded here with its breakdown.**
2. **Ruling: no production GIL release in the AI walk core, and no
   test-only release mode; a Debug `NoPythonScope` guard instead — the
   core makes hundreds of bridge ops a tick in combat (recon §1.2,
   inferred), each a potential ≤ 5 ms re-acquire stall under contention,
   and its off-thread future is Stage T's snapshot-in / orders-out walk;
   the Debug guard proves "no Python between ops" without a second code
   path — cost if wrong: T finds a Python touch the Debug test scenes did
   not reach.**
3. **Ruling: TSan deferred to Stage T — it needs a second build tree
   (CLAUDE.md: one build tree) and proves little with no worker thread —
   cost if wrong: a C++ race in a released compute surfaces only in T.**
4. **Ruling: collision impacts keep the SDK event posts as callouts at
   their positions, never effect-queue kinds — `AddEvent` dispatches
   synchronously, so a handler runs before the next pair and the walk
   re-reads live state; queueing would move handler side effects past
   later pairs (a behaviour change) — cost if wrong: none (the
   alternative was not like-for-like); collisions stay a walk with stops
   on impacts until T rules on events.**
5. **Ruling: one release per stage call; collisions one per segment
   between stops; the motion publish, `can_detect`, the set doors, the
   timers, TimeSlice, the tick queues and the effect drain stay held —
   few coarse release points bound contention (recon §0.2); the held ones
   are µs copies or deliveries interleaving SDK calls — cost if wrong: a
   few µs of held time T must still schedule.**
6. **Ruling: off-main TransformStore writes queue to the drain, frees
   defer to it, alloc raises; no off-main read-your-writes overlay — the
   3e / 7b off-main rule extended to the one door it missed (recon
   headline 5); no engine thread writes the store off-main — cost if
   wrong: a mod thread reading back its own write sees the old pose until
   the next drain (7b §8 item 7 accepted the same for owned fields).**
7. **Ruling: P's draw bindings raise `RuntimeError` off the main thread —
   turns the comment (`presentation_rng.h:6`) into a tripwire, as the 9+10
   D1 review asked — cost if wrong: one thread-ident compare per draw.**
8. **Ruling: delete the walk's unreachable off-main branches; keep the
   forwarders' off-main bodies — `require_main_walk` refuses first, so the
   branches are dead code that T would have to re-design anyway — cost if
   wrong: none.**
9. **Ruling: the frames table extends `push_set_frame` (same doors) with
   a process-interned system id and the anchor for EVERY set, not only
   profiled ones; Python `frames.frame_of` keeps its body — one writer,
   already triggered by every input of `frame_of` (SetName, mark_mapped,
   resolve reset) — cost if wrong: a frame input changed by a door not on
   that list (none found: `frame_of` reads only those) leaves a stale
   frame; R8's parity test catches one in the scenes.**
10. **Ruling: the render roster's order is kept at the `TrackedInstances`
    owner's doors; no read-only dict subtype — 9+10 A1 made the owner's
    mutators the single writer of `obj_iid`, so the recon's R1 doors
    already exist — cost if wrong: a writer bypassing `TrackedInstances`
    (`dict.__setitem__` on the owner) desyncs the roster; the audit test
    and the tripwire catch it in tests.**
11. **Ruling: one native hide mask feeds `flush`, the cloak list and
    running lights; the warp bit survives a frozen frame — one mask makes
    CLAUDE.md's running-light rule true by construction (recon §2.3.4) —
    cost if wrong: a paused warp transit re-shows the scene (pinned by
    R1's frozen-frame case).**
12. **Ruling: the reconcile returns changes only; realize, teardown
    bodies, the QuickBattle identity, `_sync_player_identity` and the
    no-view branch stay Python — they are per change, per player or
    load-time, and realize is SDK-forced input (model loads, hardpoints)
    — cost if wrong: none for steady frames.**
13. **Ruling (proposed, §16): K2 rests use the instance's
    `sim_view_offset` — the instance rule is the one 9+10's D5 review
    found correct, and Mark moved the split into this stage — cost if
    wrong: a K2 rest's sparks and splash are off by the view delta for
    ≤ 1 frame after a view change (today's behaviour), and the
    `[shift-*]` re-pin is reverted.**
14. **Ruling: memoise backdrops by (set handle, procedural toggle, model
    identity) and skip the identical push — `vantage_for_set` depends only
    on the set and the model (code-read) — cost if wrong: a stale sky
    after a model reload, caught by the model-identity key.**
15. **Ruling: the audio pump is native over records keyed by the owner's
    row; a row-less node is read through its attribute (counted) — the
    pump is our per-frame feed of a native backend (`AudioSystem::
    set_position`), the same class of work as feeding the renderer
    (programme §2), and 8.3% of the Python phase with audio off —
    cost if wrong: positional audio misplaced; covered by R4's call log
    and the live check.**
16. **Ruling: light aggregation is NOT memoised in this stage — 0.3% of
    the phase, and an exact memo needs a generation on SDK-authored light
    fields — cost if wrong: ~0.02 ms a frame kept.**
17. **Ruling: contacts are refreshed natively, building each record as
    `dataclasses.replace` would (no property or array indirection) — keeps
    `Contact` a frozen value record for every reader — cost if wrong:
    none observable (a guard test pins `Contact`'s shape).**
18. **Ruling: `GetCombinedConditionPercentage` and the subsystem-match
    walk become C methods, and the native rating keeps calling them by
    attribute — the programme's "ported only when a profile shows it"
    (§2), measured at ~1.7% of the phase; the attribute call keeps the
    SDK body's patch semantics (§3.2) — cost if wrong: a few µs per
    candidate remain (a C call instead of a Python frame).**
19. **Ruling: debris chunks are native records with a thin Python
    `DebrisChunk`; `spawn` keeps its S2 draws in Python — S2 is gameplay
    and stays on Python's stream (9+10 decision 3) — cost if wrong: none
    (the draws are per spawn).**
20. **Ruling: ghost pairs are native; the unmask is an attribute callout
    of `EnableCollisionsWith` — an ACTION is called (9+10 patch rule),
    the per-tick checks are state reads — cost if wrong: none.**
21. **Ruling: `release_tree` and the condition handler weakrefs stay
    Python (recorded for T and a later GC slice) — per tree released, not
    per tick; they touch SDK instance `__dict__`s and handler lists by
    design (9+10 §14 Q2); SIG-250 found no frame dip from them — cost if
    wrong: ~201 tracked objects per tree remain for the GC.**
22. **Ruling: the B2d death frame's `sim.effects` (≈ 45 ms, SDK `Effects`
    scripts, SIG-251) is out of this stage; a py-spy capture of B2d (the
    C-667 recipe, consent) is an END measurement so the next stage knows
    our share inside it — the frame is attributed to SDK scripts, which
    stay Python (programme §2); without a split, porting would be guessing
    — cost if wrong: the death hitch stays until a later stage.**
23. **Ruling: the collision whole-frame snapshot fallback and ASK stay
    Python — counted 0 in every capture (`asks 0`, `python 0`); converting
    them to refusals is a behaviour change for unrepresentable bodies —
    cost if wrong: none measured.**
24. **Ruling: oracles — `render_feed_oracle` / `render_feed_diff` are
    recorded into R1 and retired at D1; `collision_oracle` /
    `collision_diff` into R2 and retired at C4 (or at C1 if C4 is cut, the
    diff's driver loop then still exists: kept); `cloak_warp_oracle`,
    `nebula_radiation_oracle`, `oracle_k4` are untouched (B changes no
    value) — the policy (freeze → record → retire) — cost if wrong: none.**
25. **Ruling: C-664..C-667 are the stage's "before" (no new before
    capture) — `engine/`, `native/` and `App.py` are identical between
    their commit `75ad2958e` and `ca70fd81b` — cost if wrong: none (the
    diff is empty).**
26. **Ruling: `hull_breakup` stays Python, including its per-frame
    `drain` — gameplay with S2 draws and SDK-visible subsystem
    destruction, per wear event; the drain is two loops over dicts that
    are empty in steady state — cost if wrong: two Python loops a frame.**
27. **Ruling: C4 is the cut line, then D4's backdrop memo — C4's Python
    is per impact (rare, 0 samples in C-667) and structural only — cost
    if wrong: collisions keep `_impact` / `_grind` in Python for T to
    revisit.**

## 14. Rejected

- Releasing the AI walk between bridge ops in production (ruling 2).
- Collision events as effect-queue kinds (ruling 4).
- A read-only dict subtype for `ship_instances` (ruling 10).
- Porting the light aggregation (ruling 16).
- Moving CEF panel snapshots or their JSON encoding (ruling 1).
- A property-backed `Contact.surface_gu` (ruling 17).

## 15. Stage T inputs this stage leaves (recorded)

1. The AI walk is GIL-held with hundreds of ops a tick (B4 measures them):
   its off-thread form is snapshot-in / orders-out.
2. Collisions stop on every impact for SDK event posts (ruling 4).
3. The store's off-main writes are queued without read-your-writes
   (ruling 6); the SetIndex doors and Python effect-queue appends still
   have no off-main rule (recon §3.2).
4. Timers, TimeSlice, tick queues, the effect drain and proximity's RUN /
   FINISH interleave SDK calls per item: Python-thread stages.
5. The render half reads live rows and the store on the main thread; a
   render overlap needs D1's roster and D2's mask in the published
   snapshot.
6. `release_tree`, condition handler tables (ruling 21); P has a thread
   check, not an owner (ruling 7).
7. Contention budget: release points per tick (END capture).
8. TSan (ruling 3).

## 16. Open questions for Mark

**Answered 2026-11-20 (Mark):** Q1 **unify** (the default: K2 rests on the instance's `sim_view_offset`, `[shift-*]` re-pinned as a named ruling, golden A/B identical). Consents given up front: golden A/B, vector commits, the launch tier and the END Release captures (incl. a py-spy run Mark starts).

1. **K2's view offset (§7.5, ruling 13).** Your rule is like-for-like,
   and you moved the K2 / HIT_PRESENT view-offset split into this stage.
   Unifying it changes where a K2 rest's sparks land for at most one frame
   after a view change (to the rule 9+10's review called correct), and
   re-pins `test_native_present_queue.py`'s `[shift-*]` cases. Default:
   unify (D4). Alternative: keep the two rules, documented, and drop it
   from the stage.

(Consents the controller asks for, not questions: the launch tier, the
END Release captures incl. B2d py-spy and AI ops per tick.)

## 17. Estimate (a guess)

| Track | Tasks | Sessions (guess) |
|---|---|---|
| 0 | contracts R1-R9 | 1.0-1.25 |
| A | A1 release machinery + guard, A2 thread rules, A3 frames table | 1.0-1.25 |
| B | B1 env stages, B2 K4 + scan, B3 proximity, B4 AI guard | 1.0-1.25 |
| C | C1 inputs + release, C2 chunks, C3 ghosts, C4 impacts (cut line) | 1.5-2.0 |
| D | D1 roster, D2 mask, D3 reconcile, D4 memo + K2 offset | 2.0-2.5 |
| E | E1 audio, E2 contacts, E3 App callbacks | 1.0-1.25 |
| CP / END | two checkpoints, reviews, END | 0.75-1.0 |
| **Total** | | **≈ 8.25-10.5 recon-style sessions** |

Against 9+10: its plan summed 12-14 recon-style sessions (recon said
7.5-9 for Stage 10 alone) and the stage was built in about one day of
sessions (ledger: implementation and reviews 2026-11-19, merge
2026-11-20). At that ratio this stage is **roughly one day**, with the
risk in D (the render half, which no headless test fully sees) and any
checkpoint diagnosis.

## 18. Recon claims re-verified at `ca70fd81b`

Verdicts: **holds** = code-read (re-checked) at `ca70fd81b`, lines
re-anchored; **changed by 9+10** (or by 8c) = the mechanism moved since
the recon; **gone** = deleted; **wrong** = the recon's design does not
survive a code read.

| Recon claim | Verdict |
|---|---|
| §0.3 / §1.2: cloak, warp states, nebula, radiation, tractors, K4 hold the GIL around Python-free compute | **code-read, holds** (`:24650`, `:24737`, `:25817`, `:25890`, `:25961`, `:27991`); warp states still append a `py::list` inside the loop |
| §1.1: `released_compute`, `ComputeSite` (7 sites), `GilProbe`, the checklist, the tripwire | **holds**, lines moved (`:4655`, `:4567`, `:4595`) |
| §1.1: pybind's Debug ref-count assert; raw C-API uncovered | **holds** (build is Debug) |
| §0.5: TransformStore writes / alloc / free have no off-main rule | **holds** (`transform_store.py`, `objects.py` setters, `:22098-22130`) |
| §1.2 collisions: per-frame `set_frames` / `constants` dicts, a Python chunk tail, a stop per impact returning to Python | **holds** (`native_collisions.py:112-260`) |
| §1.4 11d-2: impacts with events as effect-queue kinds after Stage 10 | **wrong as a like-for-like design**: `AddEvent` dispatches synchronously (`event_bus.cc:620`); replaced by callouts (ruling 4) |
| §1.2 proximity: the report reads Python-owned buffers; 8c "not built" | **changed by 8c**: the pass and epoch are C; the BUILD and the table are Python (8c's P2, the 9+10 D6 ledger note) |
| §1.2 AI walk: "core does not release the GIL" `ai_walk.h:188` | **holds** at `ai_walk.h:329`; 9+10 made edges native (fewer ops) and the walk main-thread-only (`aitree.cc:514`) |
| §1.4 11c: no native frames table | **partly changed**: the Set row has a frame door (`push_set_frame`, profile frames only); 9+10 D2 added `frame_table_from_py` (`:3186`) for the VFX feeds, still fed by Python dicts |
| §1.4 11f: a test-only release mode | **dropped** (ruling 2) |
| §2.1 render half: pair lists, `_split_rowed`, `note_path`, prunes, `hull_visibility`, the reconcile loop | **holds** (`host_loop.py:9986`, `:6904`; `native_render_feed.py`) |
| §2.1 shockwaves / warp flash / hit VFX / particle `_build_*` "Stage 10's" | **gone** (9+10 D2 / D3: native tables and feeds) |
| §2.2 R1: a read-only dict subtype and the five doors | **changed by 9+10 A1**: `TrackedInstances(owns_rows=True)` is the door; doors at `:6354`, `:6703`, `:6801`, `:7044`, `:8151` |
| §2.1 item E Python fallback `_build_emitter_light_render_data` | **holds** (`:1618`, dev path only) |
| §2.1 contacts `perception.py:288-310` | **holds** (`:288`) |
| §2.2 R6 lights / backdrops memo | **split**: backdrops in (ruling 14), lights out (ruling 16) |
| §1.4 "11d-2 waits for Stage 10" | **met** (HIT_PRESENT, decals, scuffs native in 9+10); see ruling 4 |
| Costs from SIG-248 (pre-9+10) | **superseded** by SIG-252..254 (C-664..C-667) for planning |
| Not covered by the recon: `tick_audio` (8.3%), `render_all` (6.5%), `_pump_contacts` (6.4%), the rating callbacks | **added** (E1, ruling 1, E2, E3) |

## 19. Outcome (as built)

Branch `ws/native-app-stage1112` off `ca70fd81b`; 55 commits to `a58ef07bd`.
Task 0 recorded the contracts R1-R9 before any code moved
(`6f6ba4b50`, `7029a601a`, `631eb5c99`, `83a917154`, `d7a38612c`). Reviews
were folded into per-track reviews (ruling R0-1, R0-3); every track was
reviewed and each fix round re-reviewed.

**Track A (foundations).** A1 `4b14b3e71`: the compute-site enum and timers,
the Debug GIL guard (`NoPythonScope` / `AllowPythonScope`), tripwires, source
and CMake guards. A2 `7a6cd39b3`: the transform store's off-main rule (queue,
defer frees, refuse alloc) and P's main-thread check. A3 `269d69019`,
`6ad90358c`: the frames table on the Set row (system frame, anchor, -2 for
unresolved, `set_in_manager`); `_beam_frames`, `_step_frames`, `set_frames`
and `combat_step_frames` are deleted. Accepted: A2-1 (thread check before the
tripwire), A2-2 (held-compute test on kernel M), A2-3 (only one owned_fast
branch deleted), A3-1 (sets outside the set manager are refused as before),
A3-2 (a broken system map is a counted `frames` skip, not a raise), P1.
Fix round `c451db019`, `d5cb5cde8` (AB-1 to AB-5): the effect-queue tripwire
is removed (AB-1); off-main writers never land in a released compute: queued
if a real off-main caller exists, else refused (AB-2); the frame door logs
(AB-3).

**Track B (held sim stages).** B1 `5618c372a`, `46684c08a`: cloak, warp
states, nebula, radiation and tractors released, with their `*.compute`
profiler rows (B1-1). B2 `f7fd106cb`: K4 released; the step scan reads the
Ships roster once a tick. B3 `672a2e098`, `df7c3f1ce`: the proximity table is
built and held in C, the report released (`prox.compute`). B4 `5b5f5eb38`: the
AI walk core runs under `NoPythonScope`, every bridge op under
`AllowPythonScope`; ops are counted per tick. Spec corrected: a death moves
the proximity epoch once (§5 B3 / §1.2).

**Track C (collisions, debris, ghosts).** C2 `c1e7eda12`, `58303305b`,
`298d5fb99`: debris chunks are native records with a native tick (C2-1: a
chunk answers from its row frame for any set). C3 `b49d4bc06`: rock ghost
pairs are a native table (C3-1: `obj_deleted` is not read, as the deleted
Python did not; C3-2: a freed row reads as gone; C3-3: live-row peers use
state reads). C1 `53aef46c0`: collision inputs come from rows and C state;
the walk is released per segment (`collisions.compute`); the seven collision
store writers refuse during a compute and the two mask setters queue (C1-1).
C4 `8b104a5bc`: impacts and grinds decided in C, the SDK event posts made as
callouts in order; `collision_oracle.py` and its differential retired
(ruling 24). C4-1: `collisions_run` takes the roster objects. C4-2: the hull
trace reads the view pushed at frame start. Fix round `10220da29`: the C
damage entry is pinned, superseded queued writes drop at drain.

**Track D (render half).** D1 `89fa3590c`, `ea4d18ee0`: the render roster; the
five items walk it; the oracle, its diff and the 64-ship lockstep are
retired, and `tests/unit/test_render_items_stock_native.py` pins that every
stock ship's items run natively (D1-1, D1-2). D2 `83fdd36d6`: the hide mask
on the roster (D2-1). D3 `0d34638ce`, `3fd79505d`: the native reconcile diff;
ships come from the Set rows in `_objects` order, positions from the SIM
store (D3-1, D3-2). D4 `4567f2567`, `c24b494fb`: the backdrop memo; K2 rests
shift by the instance's view offset (ruling 13, Mark 2026-11-20: unify; the
`[shift-*]` vectors were re-pinned).

**Track E (other feeds).** E1 `64415ab3b`, `aaaa69316`: the attached-source
table and pump are native; the table survives a mission swap, as at base
(E1-1, E1-2). E2 `b2ddb1c59`: the contact distance refresh is native, with
counted fallbacks for a non-stock `GetTranslate` or `GetRadius`; a planet's
record is kept, never re-measured (ruling M1; the spec's R5 wording was
wrong). E3 `917a8755f`: the rating's App callbacks (`GetCombinedCondition
Percentage`, the subsystem match iterator) are C methods; the CT-to-class
table is held from import.

**Task P.** `2d3f36395`, `9cd5e88ea`, `a2480d718`, `fbe73e9ed`, `1b227c7ed`,
`6d5ef498f`, then follow-up `79e431e4b`: the quiet pin
(`test_render_half_quiet.py`: a steady frame runs no per-ship Python frame;
the articulated running-light re-send is excluded by design), the R1-R7 drift
tests retired with their replays kept, thread checks on roster counters, the
audio liveness check made O(1), GC support for the match iterator, a hex
differential for the contact refresh.

**Final reviews and fix wave.** Two whole-branch reviews (C++ and Python), one
Important finding (FR-I1: the released collision walk inserted into the
collision store), fixed with eight minors in one wave (ruling FW-1, ruling
W-3a): `9781feff0`, `95bb609f4`, `a8000755b`, `306742bf2`, `85aa447cc`,
`1a3cedaca`, `9981a0899`, `79d69e24d`, `a58ef07bd`.

**END results so far.** Golden A/B 11 of 11 identical at CP1 (`d5cb5cde8`),
CP2 (`10220da29`) and END (`79e431e4b`); re-run at `a58ef07bd` was running
when this section was written. END launch tier: 38 files, 657 passed, 0
failed, 0 skipped. Vector replay: 443 passed (450 minus the seven R1-R7 drift
tests retired by Task P). Two final reviews and one fix wave. No vector moved
except the ruled `[shift-*]` re-pin.

Release captures (perf-register C-668..C-678, SIG-255, SIG-256): base/tip interleaved, two runs a side, the 128-ship Python phase is about 0.48 ms (8%) lower (6.07/6.24 -> 5.60/5.76 ms), scene_push halved, sim.render_xforms down ~60%, the sim rows flat; 16 ships 5-7% lower. The Python share of busy main-thread time outside rendering fell 63.5 -> 57.0% at 128 ships. Golden A/B after the final fix wave (a58ef07bd): 11/11 identical. py-spy split (C-667 recipe): pending Mark's run. Full gate 1 found 6 test-side failures (fixed, no production change) and the merge-tier budget overrun (lists regenerated, 83ed2416a).
Mark's live check: pending
