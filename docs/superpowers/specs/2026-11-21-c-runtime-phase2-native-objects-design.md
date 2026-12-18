# C runtime programme, phase 2: native objects

**Status:** written 2026-11-21 (consents §8, plan-time decisions §10); built on
`ws/native-objects` (Tasks 0-21), live-checked by Mark 2026-11-27; END and
the merge into `release/0.4` pending. Outcome: §11. Follows phase 1
(`2026-11-21-c-runtime-phase1-cleanup-design.md`, branch `ws/native-cleanup`).

## 1. Intent

Mark's target (2026-11-21): Dauntless in stbc's shape. stbc was a C++
runtime (Appc) under a thin Python interface: SWIG shadow classes in
`App.py` whose every method was bound straight onto an Appc C function.
"Logic of most methods needs to be in C, and the seam should be per system
not per field or method." "As little python as possible." With that shape
in place, modernisation (threading, a C++-owned frame) can be discussed on
solid ground; today it cannot.

Phase 2 makes the game's objects native. A ship, its subsystems and their
properties, weapons, torpedoes, debris and AI nodes become C++ objects that
own their state AND run their App methods. Each Python class becomes a thin
shadow: a handle plus a generated table of C methods, plus only the Python
the SDK forces.

## 2. Where we are (the map, scratchpad `c-runtime/group{1..5}-report.md`)

- **Managers are already native system objects** behind thin classes: event
  bus, timers, TimeSlice, set index, transform store, effect queue, lifetime
  registry.
- **Object classes are Python-owned** with a C++ mirror row each
  (`mirror.h:737 ObjectRow`, an omnibus struct; `mirror.h:832 SubsystemRow`,
  ~125 fields shared by every subsystem kind), read and written through
  generic field ids.
- **The bridge layer** `engine/appc/native_combat.py` (12,552 lines, 7,067
  code lines) keeps them in step: ~3,300 lines of descriptor machinery (45+
  kinds on ~240 fields across `ai.py`, `ships.py`, `weapon_subsystems.py`,
  `subsystems.py`, `objects.py`, `nebula.py`, `projectiles.py`), ~1,300 of
  row construction, lifetime and off-main-thread queues, ~1,070 of mirror
  pushes, ~1,350 of stage drivers.
- **The SWIG shape exists in miniature**: `engine/appc/c_getters.py` installs
  ~136 C method descriptors as ordinary, assignable class attributes.
- **Python logic still in the object families** (measured, function-body
  lines): ShipClass ~1,060, subsystems ~1,350, weapons ~1,600, damage/death
  ~1,250, ObjectClass family ~600, AI containers ~470, properties ~220.
- **What the SDK forces** (programme spec §3.2-3.3, Stage 0 audit): calls into
  SDK scripts and handlers; class attributes assignable from Python (FixApp's
  `ObjectGroupWithInfo` dunders); App module attributes set by scripts;
  arbitrary attributes on some instances (`TGPythonInstanceWrapper`);
  settable value-type fields (`NiColorA`); math value types stay Python
  (§5.4). The SDK never subclasses an App class, never patches an engine
  method, never calls Appc, and never imports Python's `random` (it draws
  only through `GetRandomNumber`: 346 calls in 58 files).
- **The obstacles are ours**: Python object identity as a key across the
  engine; `RockClass` reassigns `__class__`; `Torpedo` and `DebrisChunk` are
  row-less Python subclasses by design; 112 test files read `__dict__`, 51
  patch App classes; frozen oracles and vectors keyed to Python bodies.

## 3. Goals, non-goals, anti-goals

**Goals**
1. Every object family below is native-first: the C++ object is created
   first and owns every field as a C++ member; its App methods are C.
2. One seam per system: each family's Python class is a shadow with a
   generated method table; no per-field descriptor, no mirror row, no push.
3. `native_combat.py`'s descriptor machinery, row plans, registration,
   mirror pushes, off-main queues and audit are deleted. What remains of it
   is the stage drivers, each reduced to a call into a native system object.
4. One C random generator behind `GetRandomNumber`, shared by SDK scripts and
   every engine draw (§6).
5. Stock behaviour identical (golden A/B identical after the one RNG
   re-record), SDK surface identical.

**Non-goals (later phases)**
- Turning the host loop round (C++ owning the frame); the stage drivers'
  last Python call goes then.
- Systems that are not object families and do not write their internals:
  the sensor contact manager and perception, ProximityManager queries,
  actions/sequences (TGSequence and the SDK action chains, including the
  ones a set-to-set warp drives), cameras, CEF panels, crew, our features
  (wings, rocks scenery tiers, world systems), setup-time code.

**Pulled in (Mark 2026-11-21, "Pull them in"):** every Python system that
reads or writes a moving family's internals moves to C in this stage rather
than reaching native objects through temporary engine-only operations. Known
today: in-system warp flight (`warp_flight.py`, `warp_path.py`; kernel M no
longer calls `warp_flight.step` in Python), the dash (`dash.py`,
`dash_helm.py`), warp states and set-to-set warp's own ship-state logic
(its SDK sequences, handler chains and mission change stay Python:
SDK-forced), articulation (`articulation.py`, `articulated_part.py`, part
poses, physical-parent queries), the player helm's motion law
(`_PlayerControl` integrates through kernel M's C law; key reading stays
host-loop code), and `nebula_runtime.py`'s sensor fields. The plan's recon
lists the rest by grep (any `engine/` module outside the families touching
a family's private attributes).
- Threading.

**Anti-goals**
- A new descriptor kind, a new per-field binding, or a Python accessor layer
  over native fields: each is a step away from the target.
- Keeping a Python copy of logic that moved to C (no dual implementations,
  no "reference" kept in `engine/`; a frozen oracle may live in
  `tests/helpers/` only while a differential needs it).
- Any SDK-visible change: names, signatures, return types, identity
  (`is`) semantics the SDK or engine rely on, event order.

## 4. Approaches (decided)

| | Approach | Trade-off |
|---|---|---|
| A | Objects native everywhere first (members + Python bodies over C accessors), logic later per system | bridge gone sooner, but an accessor layer for ~1,000 methods is built then thrown away; every method touched twice |
| **B** | **Object and logic move together, per family** | each family ends at the target shape; the bridge lives for families not yet moved |
| C | Machinery + a pilot, then decide | an extra decision point and stage |

**Mark (2026-11-21): "B but do it in bulk"** — B's per-family "object and
logic together", run as ONE combined stage (tracks per family, internal
checkpoints, one live check and merge at the end), like Stage 11+12.

## 5. Design (decided parts; our design unless labelled)

### 5.1 Native-first objects and their shadows

- A **factory** (`ShipClass_Create`, `TorpedoSubsystem_Create`, the property
  `*_Create`s, the AI `*_Create`s, ...) creates the C++ object and its Python
  shadow together; the shadow carries the handle (BC's SWIG `this`).
- **One canonical shadow per native object** (our design): every C entry that
  returns an object returns the same shadow, so `is` identity, dict keys and
  weak references in the engine and the SDK behave as today. BC's SWIG made
  a fresh shadow per return; we keep today's identity because the engine and
  tests rely on it (like-for-like).
- **Lifetime stays Python's reference count** (our design, like-for-like):
  the SHADOW owns the native object (as today's row token owns the row,
  `objects.py:140-165`); the native object's back-pointer to its shadow
  owns nothing -- an untracked, callback-less weak reference that CPython
  clears (Task 5, ruling T5-1: see §10 "Native base type") -- so there is no
  cycle the collector cannot see and nothing leaks across a mission swap.
  An object lives exactly as long as Python holds it, as today; a stale SDK
  reference to a dead ship still answers `IsDead()` / `GetName()` from its
  native members. Native code that holds another object (a target, a mount,
  a parent) holds a handle, never a shadow; a handle to a freed object is a
  counted refusal, as today's stale-handle rule (Stage 3e).
- **A Python-defined subclass keeps working** (our design): the native part
  is created by the base class when the instance is made (`__init__` or the
  factory, whichever creates it today), so ObjectClass subclasses that are
  not moved in this phase (`STMenu` & co, `CharacterClass`, `Planet`, `Sun`,
  `Light`, `Backdrop`, `PlacementObject`, `ProximityCheck`, `Nebula`,
  `AsteroidField`, `AsteroidTile`, `GridClass`, `Placement`) get a native
  ObjectClass part with members and keep their own Python logic until their
  system's phase. "The factory creates both" means "whatever creates the
  instance today creates the native part with it".
- Shadows are **ordinary Python classes** (our design): `isinstance`, class
  attribute assignment (FixApp), and an instance `__dict__` for the SDK's
  extra attributes all work unchanged. A shadow class body holds the
  generated method table install and only SDK-forced Python.
- **Engine-defined subclasses become native kinds**: rock-ness becomes a
  native flag set when `SetupProperties` sees genus 3 (the SDK holds `pShip`
  across that call, so the shadow cannot be swapped); the `__class__`
  reassignment (`engine/rocks/rock.py`) and the `RockClass` shadow go, and
  the engine's `isinstance(..., RockClass)` checks (`ship_iter.py`,
  `sensor_occlusion.py`, `set_index.py`, ...) read the flag. `RockClass` is
  our invention: the SDK never names it. `Torpedo` and
  `DebrisChunk` become native objects with members, ending "row-less by
  design" and the Python paths that served it (combat `_apply_hit` for
  chunks, the row-less sensor rule — the phase-1 `sensor queries:` counter
  must read 0 for `python_rowless` at the end).

### 5.2 The method table

- One **generated table per BC class**: every App method the class
  implements maps to a C function, installed as a C method descriptor class
  attribute (c_getters generalised: getters, setters, actions). The surface
  is `app_surface_generated.py` (measured from the original binary); the
  table is generated from a declaration file, never hand-edited, with a
  drift test.
- A **patch changes Python callers only** (programme §3.2): the descriptor is
  an ordinary attribute; engine C code calls the C function directly, never
  through the class attribute.
- **SDK-forced Python stays as Python methods** on the shadow only where a
  method's job is to call SDK Python (death script, AI script instances,
  condition handlers). Where a C method must call SDK Python mid-logic
  (an event post, a script callback), it calls out through one callout
  helper; the Python object it calls is held in a **Python-object slot**
  on the native object (the residue of today's `OwnedKept*` kinds).

### 5.3 Families (tracks, in dependency order)

0. **Machinery**: factories + canonical shadows, the generator and drift
   test, Python-object slots, the callout helper, lifetime hooks, the C RNG
   (§6). **Properties are the proof** (mostly data; `SetupProperties`
   depends on them; they exercise factory, shadow and generated setters).
1. **ObjectClass family**: ObjectClass, PhysicsObjectClass, DamageableObject,
   ObjectGroup, ids/casts; names, flags, event-posting setters, deletion
   bookkeeping.
2. **ShipClass**: control (SetImpulse, TurnToward*, SetTarget, ...),
   SetupProperties, targets; the turn math uses kernel M's C law (the
   Python copy in `ships.py` goes).
3. **Subsystems with their properties**: power, shields, sensors, engines,
   repair, cloak, tractors; the omnibus SubsystemRow becomes per-kind C++
   classes; the subsystem stage reads members.
4. **Weapons, projectiles, debris, rocks**: weapon subsystems (charge
   included: `UpdateCharge` becomes the C step, phase-1 R3), torpedoes,
   debris chunks, RockClass; damage and death bodies (splash, breakup,
   cascade) move to C on the C RNG.
5. **AI nodes**: containers, conditions, preprocessor objects; the SDK's AI
   scripts, conditions, preprocessors and EvalFuncs stay Python and are
   called out to (the stock-identity gate for native preprocessors stays:
   SDK-forced).
6. **Travel and articulation** (pulled in, §3): in-system warp flight and
   path planning, the dash, warp states, set-to-set warp's ship-state logic,
   articulation and part poses, the player helm's motion law, nebula sensor
   fields.
7. **Bridge deletion**: what is left of `native_combat.py` (stage drivers as
   single native calls) and the generic `combat_get_*`/`combat_set_*`
   bindings; the mirror rows for moved families are gone.

### 5.4 Rules

- Like-for-like: no stock behaviour change except the RNG re-sequence (§6).
- The branch may break between tasks; no dual Python/C scaffolding: delete
  the Python path, write the native one (as Stage 9+10 onward).
- Recorded first: at stage start, before any code moves, the contracts the
  stage changes are recorded as vectors (as Stage 11+12 Task 0), and the
  golden fights and death vectors are re-recorded on the C RNG.
- Tests that read `__dict__` or patch App classes are rewritten in the track
  that breaks them (programme §5.3).
- Checkpoints: golden A/B identical + vector replay after Track 0+1, after
  Tracks 2-3, after Tracks 4-6; at the end the same plus the launch tier,
  the full gate, the merge gate once, Mark's live check, then merge into
  `release/0.4`.
- Measured at the end against phase 1's tip (Release, 128 ships, interleaved
  pairs; plus a py-spy pair Mark runs). **Perf bar** (our proposal): the
  128-ship Python phase and frame time are no slower than phase 1's tip
  beyond the interleaved pair's own spread; a slowdown is fixed inside the
  stage, not accepted. One interleaved pair at each checkpoint, so a
  regression is found where it was introduced.

### 5.5 Earlier "stays Python" rulings (our proposal)

Overturned where native objects remove the reason; kept where the reason
stands.

| Ruling | Phase 2 | Why |
|---|---|---|
| Stage 11+12 ruling 23 (Mark): collisions whole-frame Python fallback and ASK kept | **delete (Mark 2026-11-21: "Delete it")** | the ASK reasons are row-less / unrepresentable bodies and dropped rows; with every collidable native they cannot occur. A residual ASK becomes a counted refusal (log once, skip the pair) |
| Stage 9+10 ruling 26: `hull_breakup` stays Python | **move to C** (Track 4) | its reason was the shared `random` stream, which §6 removes |
| Phase 1 R3: weapon `UpdateCharge` bodies | **move to C** (Track 4) | the C charge step becomes the method |
| Phase 1 R3: `ShipClass` turn math | **move to C** (Track 2) | kernel M's law |
| Phase 1 R3: condition-setter fallbacks | **delete** (Track 3) | the `class` reason is a Python subclass; subsystems are native |
| `combat._apply_hit` (chunk/torpedo path) | **delete** (Track 4) | chunks and torpedoes are native |
| Phase 1 R3: `frames.py`, force-python render bodies | **keep** | not object families (non-goals) |
| `ship_motion.py` | **moves to `tests/helpers/`** as the frozen kernel M reference; the player helm integrates through kernel M's C law (Track 6) | Mark pulled the helm law in |

## 6. Random numbers (decided)

The SDK draws only through `GetRandomNumber` (App surface; in BC an Appc
function). Our engine also draws from Python's `random` module (death
blasts, splash, RandomAI's pick, debris). Stage 9+10's decision 3 kept both
streams on Python with their order unchanged, which is what kept those
bodies in Python. **Cleanest, and Mark's pick (2026-11-21, "Whats
cleanest?")**: one C generator behind `GetRandomNumber`, used by SDK scripts
(through the App method) and by every engine draw (in C). No Python random
callbacks. The sequence changes once: golden fights and death vectors are
re-recorded at the stage start, then A/B stays identical. The presentation
generator P (Stage 9+10) stays separate.

Reach (our design): **draws in code that moves to C come from C**.
- Shared-stream draws in the moving families (death points, debris spin,
  RandomAI's pick, splash, breakup, particle seeds from those bodies) join
  the one C stream with `GetRandomNumber`.
- A private seeded generator used by moving code (e.g. `math._unit_vector_rng`
  if an AI node or ship body that moves uses it) becomes a private C
  generator with the same seeding rule; its sequence is re-recorded with
  the rest.
- Draws in code that does not move (radiation, `late_arrivals`,
  `shuttle_service`, `nebula_thunder`, `hull_discharge`, crew prompts,
  wings, Quick Battle, the host loop) and the crc32 name hashes rocks seed
  from are untouched in this phase.
- Production seeding is unchanged: entropy-seeded per process, as
  `_SystemWrapper` is today, and `SetRandomSeed` reseeds the C stream.

## 7. Left to the builder (plan and recon)

- The exact family boundaries for classes the map places in two families
  (e.g. ShipClass's damage surface vs Track 4).
- The generator's declaration format and where it lives.
- How the stage drivers' remaining Python shrinks per track.
- Which vectors Task 0 records (by the R1-R9 pattern of Stage 11+12).
- The order of tracks inside the stage where dependencies allow overlap.
- The test rewrite per track.

## 8. Consents (Mark 2026-11-21, "Yes, all")

Run without asking: golden A/B at each checkpoint and the end, vector
recording at the start and the one golden/death-vector re-record for the C
RNG, the launch tier, Release perf pairs, the full gate. Still Mark's: the
live check and his py-spy run (one, covering phase 1 and phase 2: "I'll
live check and pyspy after phase 2"), the merge into `release/0.4`, any
other re-record, any behaviour change beyond the RNG re-sequence. Phase 2
branches from phase 1's tip (`ws/native-cleanup` `c4eaf874d`), which is not
merged on its own.

## 9. Size (a guess)

Python deleted, not ported: ~6,000 lines of bridge machinery. Python logic
moved to C: ~6,500 lines across the families (§2), plus ~3,000 for the
pulled-in travel, articulation and helm code. New C++: the object
classes, generated tables, and the moved logic, building on `mirror.h` /
`mirror.cc`, `owned_descr.cc`, `method_getters.cc` and the 30k-line combat
library. Larger than Stage 11+12.

## 10. Plan-time decisions (2026-11-21, after the plan recon)

Recon: `docs/superpowers/plans/2026-11-21-c-runtime-phase2-recon/r{0..4}-*.md`.

**Mark's answers**
- Fixtures: re-record everything the ONE C-RNG commit moves (golden A/B base,
  `death_schedule_vectors`, the `ai_walk_vectors` files that log
  `random.choice`, SDK AI-script vectors, `debris_ghost_vectors`, launch
  digests) and retire vectors that record the Python representation
  (`ai_row_init_vectors`' `__dict__` keys, `set_doors_vectors`' `__class__`
  swaps, the collision ASK fake-shield cases), each replaced by a behaviour
  vector recorded at stage start and named in the ledger ("Yes, both").
- Six small non-goal writers are pulled in too: the sensor contact manager
  (`sensor_contacts.py`), the shuttle service, Quick Battle's
  `sim_restore`, rock promotion, radiation; ProximityManager writes only
  its own `ProximityCheck` (not moving) and needs nothing ("Pull them in
  too").
- Found gaps implemented in the AI track: `ConditionScript.GetConditionScript`
  (SDK `AI/Compound/Defend.py:18` raises today) and
  `PlainAI.SetScriptInstance` ("Implement both").
- "Things can be left broken between tasks, so long as everything is working
  at the end": no temporary Python paths to keep a task green; the track
  order follows dependency, and checkpoints sit where the tree is whole.

**Our design (rulings)**
- **Native base type.** A C base type in `_dauntless_host` carries each App
  object's native handle; `TGObject` and `TGModelProperty` (made a TGObject,
  as BC's is) derive it, so every App class does. Its dealloc frees the
  native record (deferred to the drain points, as `RowToken`'s does today);
  it is GC-tracked and its Python-object slots live in the instance
  `__dict__`, so the collector sees every cycle. `RowToken`, `_nrow` and
  `_nslot` go; native readers take the handle from the base struct. The
  row object table's back-pointer to the shadow is an untracked,
  callback-less weak reference cleared by CPython, not a raw pointer
  cleared at dealloc (Task 5, ruling T5-1): an SDK `__del__` running during
  a cyclic collection must look its peers up as None, which CPython's
  handle_weakrefs gives (it clears every weakref to the garbage before any
  finaliser) and a dealloc-cleared raw pointer does not. One weakref object
  a row in memory, zero GC cost. The handle's kind field is widened in
  Track 0 for the new native kinds (Torpedo, DebrisChunk, per-kind
  subsystems, property kinds).
- **Method table source.** One C declaration (X-macro `.def` per family)
  generates the C registry; `install(cls)` asks C for the class's entries,
  so there is no hand-kept Python twin; a drift test checks the table
  against `app_surface_generated.py`.
- **C RNG algorithm.** CPython's MT19937 with Python's seeding and
  `randrange`, so `GetRandomNumber`'s own sequence is bit-identical and only
  draws that change stream (S2's engine draws joining S1) re-sequence. Every
  moving draw (death rolls, the damaging blast's hull point, debris spin,
  RandomAI's pick, `RandomOrientation`, the native FireScript pick) joins in
  the same commit as the generator; the presentation scope depth moves to C.
- **Synchronous SDK posts inside native walks** (a flight's end posting
  `ET_IN_SYSTEM_WARP`, the torpedo launch's `Create` / set join / sound /
  `ET_TORPEDO_FIRED`) keep today's order by stopping the walk and calling
  out, as Stage 11+12's collision stops do.
- **Group membership delivery order** becomes creation order (today WeakSet
  address order, not stable across runs), recorded as a single-group
  contract.
- **Native callers of a patched or subclass-overridden App method** call the
  C function (programme §3.2, Mark 2026-11-01: "Engine stages never check
  for patches"); the Stage 6/7 rulings that called Python overrides from
  native AI edges are retired with it.
- **Property catch-all.** The 46 BC-surface bag names become typed members;
  the indexed / unknown `Set*` / `Get*` bag (our `GlowRegion*` /
  `LightEmitter*` extension and mod setters) is served by the property base
  type in C, storing Python values in an instance-dict mapping.
- **Rock-field scenery contact** (`engine/rocks/scenery_contact.py`, a
  non-goal) keeps the collision helpers it uses; only the collision
  fallback, ASK and `_apply_hit` paths are deleted.
- **Golden harness and oracles** read state through a test-only native dump
  added in the first task, before any field moves; frozen oracles take
  frozen copies of the Python bodies they call (`oracle_motion`'s
  `_steer_turn_goal`, `oracle_k0`'s `UpdateCharge`).
- **Track order** (replaces §5.3's numbering): 0 recording + RNG + machinery
  + properties; 1 ObjectClass family; 2 subsystems; 3 weapons, projectiles,
  debris, rocks, damage, `SetupProperties` and ShipClass's non-motion
  surface; 4 ShipClass motion with travel, articulation, the helm and
  nebula sensor fields; 5 AI nodes; 6 the six small pulled-in systems;
  7 bridge deletion and the §5.5 deletions; END.

## 11. Outcome (2026-11-27)

Built on `ws/native-objects`, Tasks 0-21 of the plan
(`docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md`).

**What phase 2 did.**

- Every object family (properties, ObjectClass, subsystems, weapons,
  projectiles, debris, rocks, ShipClass, AI nodes and conditions) is a
  native-first object: the C base type (`_dauntless_host.NativeBase`,
  `native/src/host/native_base.h`) carries the row handle, and the object's
  state is its native record's members (`native/src/host/*_native.h`).
- Its App methods are C, installed from one generated method table per
  family (`native/src/host/methods/*.def`, `method_table.h`); the table has
  no Python twin and no `ENGINE` entry, and its `EXTENSION`s are pinned
  (`tests/unit/test_method_table.py`).
- The bridge is deleted (Task 20): no descriptor class, no generic
  `combat_get_*` / `combat_set_*` binding, no row-less sensor query in a
  stock fight, no `_K*Context` class, nothing called by name in
  `begin_death` / `spawn_components`, and `engine/appc/native_combat.py`
  holds only its survivor set (configure/reset, the damage glue, aliases of
  C entries). `tests/unit/test_p2_exit.py` holds the eight exit clauses,
  green since T20 slice 20-Z.
- The systems that wrote those internals are C: the kernel drivers, the
  drain, the push, the live flag, the once table, the K1 compute rows, the
  collision walk with no Python fallback (a case C cannot decide is a
  counted refusal), travel, articulation, the helm's flight and ShipClass's
  motion API.
- The patch rule is option A (Ruling OVR-1, Mark 2026-11-22): native code
  calls the C function of an App method and never a Python override,
  patch or instance attribute; the one honour kept by ruling is the event
  bus's `ProcessEvent` on the destination (Ruling T20-25 L-3 (a),
  `method_table.h`). SDK-forced Python (scripts, handlers, conditions,
  preprocessors, EvalFuncs, death scripts, projectile modules) is still
  called out to.
- Gameplay draws one C RNG (§6, the Task 4 re-sequence).
- The deleted Python bodies a differential still needs are frozen oracles
  in `tests/helpers/`; the recorded vectors are the contracts.

**Live check.** Mark, Friday 27 November 2026, on the Debug build at
`6ac920812`: Vesuvi, E1M1, collisions and the 128-ship
`combat_stress`, with no issues.

**After that check.** T20 slice 20-Z2 moved the fire-control routes
(`Weapon.Fire` / `CanFire` / `FireDumb`: THE SDK ROUTES,
`native/src/host/k1_sdk_routes.h`) to C, with the strip geometry (THE
STRIP, `weapons_native.h`), the collision walk counts, the keyless
refusal and the rock ghosts' row-less frame count; slice 20-M and Task 21
(docs only) followed. That code is not covered by the live check above.

**END results** (at `a081c6269`: `69270359e` plus the regenerated gate
tiers). The final whole-branch review's fix wave put the main-thread check
first in the internal writers and in every binding that runs a released
compute, and added the off-main ratchet (`tests/unit/test_offmain_ratchet.py`;
128 writers remain on its frozen, shrink-only UNCHECKED list for the
hygiene phase).
- Golden A/B, 8c0898fd5 vs 69270359e: 11 of 11 identical.
- Full gate: pytest 27963 passed, 6 skipped, 17 xfailed, 0 failed (peak
  RSS 3112 MB); ctest and the 14 gtest binaries in-process, 0 failures and
  0 skips. The merge tier had outgrown its budget, so the tiers were
  regenerated.
- Release perf, 4 runs a side, interleaved, quiet machine (60 Hz pacing):
  Python phase at 128 ships 4.58 ms [4.54..4.82] against the base's
  5.31 [5.29..5.39] (−14%, `gl.ai` −35%); at 16 ships 2.62 [2.46..2.75]
  against 2.79 [2.69..3.03] (−6%). No frame ≥ 100 ms after frame 1 in the
  spike runs.
