# Native App layer Stage 4a: re-measure, and C method getters for the simple App reads

**Status:** built; not live-checked (2026-11-15). Programme: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` item 4. Branch `ws/native-app-stage4a-getters`, from the Stage 3e tip `b9901da35` (full gate green) (`project/native-app-layer` has not been moved; Mark, 2026-11-15). Recon: `.superpowers/sdd/2026-11-15-native-app-stage4a-getters/recon/report.md` (copied from the session scratchpad). Like-for-like: no approval round (Mark's standing rule for native stages).

## 1. Why

Stage 4 makes the App methods the SDK calls thin reads of C++ state, the way BC's SWIG layer bound each method straight onto an `Appc` C function (`new.instancemethod(Appc.X, None, Class)`), so a call ran no Python frame. Mark chose the whole of Stage 4 (2026-11-15): 4a simple getters, 4b store and row getters plus the death family, 4c native rosters for the per-tick Python set walks, 4d C++-owned membership, the event bus and property reads. This spec is 4a only.

The recon's measured point (Stage 0 census, 64 ships, pre-Stage 1): **our own engine calls these getters far more than the SDK does** (`GetContainingSet` 261 a tick ours against 3.3 SDK, `GetObjID` 69 against 34, `GetDestination` 125 against 31). A C getter serves both. The census predates Stages 1-3, so every "ours" count is an upper bound; 4a re-measures first.

## 2. Scope

1. **Re-measure (first, a game launch; Mark: "Yes, in 4a").** On the 3e tip, Release build in a separate perf worktree (never this worktree's Debug `build/`), after the full gate has finished:
   - the field census (`tools/field_census.py` + `tools/field_census_mission.py`), `combat_stress` 64 ships, exterior, as Stage 0 §5.2 ran it;
   - the SIG-231 Python stack sampler (`docs/reference/engine/native-motion/phase0-runbook.md` §4 method), 128 ships exterior, switch interval 0.2 ms.
   Recorded as captures and a signal in `docs/reference/engine/perf-register.md`, in the register's format, sampler shares labelled perturbed. **This is NOT the SIG-230 frame-time comparison**: no clean frame-time runs, no frame-time claim. Mark has not agreed that run.
2. **The mechanism.** A host helper that installs a C method descriptor (`PyDescr_NewMethod` on the engine class, `METH_NOARGS`) as a class attribute. Called as `obj.M()` it takes CPython's method-descriptor fast path: no Python frame, no bound-method allocation. It stays patchable: a class-attribute assignment (19 test files do it) replaces it as before.
3. **The slot getter.** One C function per (class, attribute name) whose result is **exactly** `PyObject_GetAttr(self, name)`: instance dict, then the class's descriptors, then `__getattr__`, identical by construction to the Python body `return self._x`. A direct instance-dict read is allowed as a fast path only where it is provably identical: the name has no data descriptor anywhere on the type's MRO (checked once, when the getter is installed; a class layout fact, not a per-call check). Instance dicts are read with the same version-aware helper as the K0/K1 scans (`034112ae1`: managed dicts on 3.11-3.14; the free-threaded build falls back to `PyObject_GetAttr`).
4. **The getters** (each a one-line Python `return self._x` today, file:line in the recon §1):
   `TGObject.GetObjID` (`_obj_id`), `TGEvent.GetEventType` / `GetDestination` / `GetSource` (engine `events.py` AND the App.py shim's `_TGTypedEvent` at App.py:1289-1304), `ObjectClass.GetContainingSet` (`_containing_set`), `ShipClass.GetAI` / `GetShields` / `GetHull` / `GetCloakingSubsystem` / `GetTarget`, the AI node's `GetShip` (`ai.py:469`), and `TGTimerManager.get_time` (`_time`).
   A class that defines its own Python override of one of these (recon §1: `debris_chunk`, `ai.py:93`, `radar.py:139`, `actions.py:898`, `camera_modes.py:96`, `ship_display_panel.py:185`, `_ObjectNodeRef`, Torpedo's `_containing_set` property) keeps it: a subclass attribute wins over the base's descriptor, as today.
5. **`UtopiaModule.GetGameTime`** (App.py:1171, 239 SDK sites): a C method equivalent to `App.g_kTimerManager.get_time()`, looked up at call time (tests replace both the manager and its method).
6. **`_dispatch` hoist.** `events.py` `_dispatch` reads `event.GetDestination()` once per filtered handler (events.py:1063, 1085, 1107): read it once per dispatch. The destination cannot change during one dispatch only if no handler calls `SetDestination` on the event it is handling; check that against the SDK and our handlers, and keep the per-handler read if any does.

## 3. What stays, and what goes

- The Python bodies of the getters in §4 are deleted (plain attribute returns, our ruling following 3e Task 11's precedent; no oracle needed beyond the differential's; the C getter is `PyObject_GetAttr` by construction). Their docstrings move to the install site.
- Overrides on other classes stay Python.
- No switch, no fallback, no per-call gate (SIG-235: a per-call gate cost what Stage 2 saved).
- Timers stay Python (recon §4; Stage 4 is not the timer stage). Only `get_time` and `GetGameTime` change.

## 4. Tests

- A differential per getter: on every engine class that inherits it, over the stock scenes' objects, the C getter's result `is` the frozen Python body's result (`tests/helpers/` oracle of the one-liners, for the differential only), including a missing attribute (AttributeError vs `__getattr__`'s stub) and a property-backed name.
- Patching still works: assigning `ShipClass.GetAI = lambda self: X` changes what `ship.GetAI()` returns; assigning replaces the descriptor in the class dict, so `del Class.M` removes the class attribute and Python's MRO then decides what `M` is (a base class's method, or the `__getattr__` stub). Nothing puts the C getter back except installing it again, which only tests do.
- The fast path is identical: for a class with a data descriptor of that name, the installer uses `PyObject_GetAttr`.
- A microbenchmark (pytest, not a launch): Python body, Python wrapper over C, C descriptor; reported, not asserted.
- Python 3.11 is what CI and the gate run; the 3.14 dict path is covered by the existing managed-dict tests' pattern.

## 5. Exit

- The re-measure signal in the perf register.
- Every §4 getter a C descriptor; differentials green; stock counters (3c/3d/3e files) unchanged; no golden or A/B expectation moved.
- The SIG-231 bucket for these getters re-read by the 4b re-measure, not claimed here.

## 6. Rulings (recorded, not asked)

- The pre-configure mode stays (3e spec §6); row-backed getters (4b) keep a dict fallback. 4a getters read Python attributes, so it does not arise.
- `_dead/_dying/_life_time` become C++-owned in 4b (3d ruling 4).
- Computed getters (4b) get frozen oracles + bit-exact differentials; plain attribute returns are deleted outright.
- Getters read live state; SDK Python runs between native stages (today's model). A published snapshot is a later threading stage.
- Timers stay out of Stage 4 apart from `get_time` / `GetGameTime`.

## 7. Outcome

Built on `ws/native-app-stage4a-getters`. Not merged, not live-checked.

- **Task 1 (re-measure), SIG-237.** At 64 ships our own code fetched 3,847 App attributes a tick against the SDK's 163 (Stage 0: 4,313 and 209). The 4a getters' own time was 3.65% of the main thread in the 128-ship sampler. Of that, 3.03 points are `GetShip` and `GetAI` called back by the native AI tree; most of it is that tree's C++ time charged to the callback frame (a sampler artefact). The rest of the 4a list is about 0.62%. So the direct saving is small; the value is the mechanism, which 4b reuses on bigger getters. The 4b re-measure must not read a drop in the `GetShip`/`GetAI` share as a saving.
- **Task 3 (the getters).** Every §4 getter is a C descriptor and the Python bodies are deleted. `GetGameTime` is a global call (`install_global_call`).
- **Task 4 dropped.** The plan hoisted `GetDestination` out of `events._dispatch`. The SDK forbids it: `BridgeHandlers.py:194-211` (`SetAlertLevel`) calls `pEvent.SetDestination(pMenu)` on the event it is handling, so later destination-filtered handlers in the same dispatch see the new destination (SDK-forced). A hoist would change what SDK handlers see. No code change.
- **Ruling A: install at definition.** `characters._NULL_MENU` is built at engine import and registers a mirror row through `GetObjID`. With installs in `install_all()` at the end of App.py, that call hit the `__getattr__` stub and the row got obj_id 0 (real 2). Each defining module now calls `c_getters.install(Class)` right after the class body, the table stays in one place, and `install_all()` only verifies. This closes the window by construction; the regression test is mutation-proven. Cost: a little import-order coupling in six modules.
- **Global-call pool.** `install_global_call` has 16 slots. Each in-process re-run of App.py takes one; nothing does that today.
- **Found follow-ups (not done here).**
  - `k0_type_tag` (`host_bindings.cc`) never hits on Python 3.14 heap classes (`VALID_VERSION_TAG` is never set), so K0's type cache misses on every call on the Linux build.
  - `TGObject.__getattr__` (the stub) defeats CPython's method-call specialisation for every App method on every App object, so a C getter gains only about 10-20% a call. Removing that cost is 4b/4d scope.
  - Deferred minors: `install_all` should check each descriptor reads the table's attribute; the `ImportError` fallbacks in `objects.py` and `native_combat.py` are now dead; `install_global_call` has no C++ test of its error paths.
