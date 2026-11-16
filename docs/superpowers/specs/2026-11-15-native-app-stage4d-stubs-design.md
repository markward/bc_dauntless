# Native App layer Stage 4d (stubs): BC's own surface as explicit stubs; the catch-all `__getattr__` removed

**Status:** design, 2026-11-15. Programme item 4 (Stage 4 = 4a-4d). Branch `ws/native-app-stage4d-stub`, worktree `.claude/worktrees/native-app-4d-stub`, from the 4b tip `03b275a08`; a parallel stream (Mark: parallelise), rebased onto the main line before the full gate. Recon: `.superpowers/sdd/2026-11-15-native-app-stage4d-stubs/recon/report.md` ("recon"). Mark's ruling (2026-11-15): "explicit stubs for each name in BC's own App surface that we haven't implemented (a generated list, so stub-heatmap telemetry keeps working); a name BC never had raises AttributeError, as it does in BC; fix engine code that leaned on the catch-all and list each case."

## 1. Why
`TGObject.__getattr__` (engine/core/ids.py:281) answers every missing name with a truthy `_Stub`. Any class with a `__getattr__` gets CPython's `slot_tp_getattr_hook`, which stops 3.11+ specialising method loads: every App method call on every App object builds a bound method (measured 33.6 ns vs 18.0 ns per `o.M()`, recon §6), and it capped the 4a/4b C getters' gain. In BC no TGObject-derived class has `__getattr__` (recon §2): a missing name raises.

## 2. Scope
1. **The surface table, generated.** `tools/gen_app_surface.py` reads the committed `stbc.exe` measurements (`tools/probes/results/ghidra_export/stbc_methods.csv`, `stbc_classes.csv`; never the SDK) and writes `engine/appc/app_surface_generated.py`: per non-Ptr BC class, the method names it introduces and its direct bases. Drift test like `test_constants_generated.py` (byte-identical regeneration; counts; spot checks). Never hand-edited.
2. **A class map and an installer.** Each engine TGObject subclass stands for a BC class: by default its own name; an explicit map for the recon §3 list (HullSubsystem→HullClass, ShieldSubsystem→ShieldClass, TractorBeam→TractorBeamProjector, Light→LightObjectClass, AsteroidField→AsteroidFieldPlacement + AsteroidField, the `_`-prefixed window/pane classes); or is declared engine-only (inherits its base's surface). For every BC name the mapped class's surface has and the class does not implement anywhere on its MRO, the installer puts an explicit stub on the class at definition (`TGObject.__init_subclass__`, cooperating with `TGAction.__init_subclass__`). A stub is one cached Python function per name, marked `_dauntless_app_stub = True`, that records telemetry when **called** and returns `_Stub(name, owner)` (today's value). A final verify at the end of `App.py` import checks every TGObject subclass is mapped or engine-only and no stub shadows a real attribute.
3. **Introspection ignores stubs.** `ids.implements` skips marked stubs (cache cleared after install); `events.py`'s `vars(k)` probe for `RemoveHandlerForInstance` likewise; every other `__dict__`/`vars` introspection of App classes in engine/ is checked.
4. **The catch-alls go.** `TGObject.__getattr__` is deleted. `CharacterClass`'s bag (characters.py) and `SetClass`'s `_RendererStub` catch-all (sets.py) become generated per-name methods with today's semantics for BC names; their `__getattr__` go too (else those classes stay unspecialised). Same for `_TGTypedEvent`, `_UtopiaModule`, `_SystemWrapper` in App.py (warm SDK paths), mapped to their BC classes. `TGModelProperty` (semantic, hot; 4b handles it in C) and the cold non-TGObject helpers are out of scope.
5. **Every reliance found and fixed, listed for Mark.** An audit (§3 R6) finds each site that would now raise or whose guard answer would flip; each is fixed per R1/R5, and the list goes in this spec's Outcome.
6. **Docs:** CLAUDE.md "Stub heatmap" row (it names `TGObject.__getattr__`), `stub_telemetry.py` and `ids.py` docstrings, the native comments recon §4 lists, programme item 4.

## 3. Rulings (ours, recorded under Mark's ruling)
- **R1 Guards keep today's outcome.** Where a `hasattr`/`getattr(..., default)` guard on an App object would flip (recon §4b: ~80 sites probing ship-only or damageable-only names on maybe-other receivers), the fix keeps today's behaviour explicitly (e.g. an `isinstance` or `implements` check giving the same answer the stub chain gave). This is a perf stage: the native A/B stays byte-identical. Each site is listed.
- **R2 CharacterClass and SetClass converted** (else they stay slow and base stubs would shadow their bags).
- **R3 `_TGTypedEvent`, `_UtopiaModule`, `_SystemWrapper` included; `TGModelProperty` deferred.**
- **R4 Telemetry on call, not on access/`hasattr`.** Heatmap counts drop for names only probed, never called; the heatmap is already stale (recon §1).
- **R5 An SDK call on the wrong class** (our object is a different class than BC's at that call site, e.g. a plain `TGEvent` where BC posts `TGObjPtrEvent` — `GetObjPtr`, ~20 SDK sites): fix the emitter or the class map first; a small hand-kept `EXTRA_STUBS` table with a one-line justification per entry (like `DEVIATIONS` for constants) is the exception.
- **R6 The audit** uses a "would-raise / would-flip" recorder in the three catch-alls before removal, run over the focused files plus the in-process SDK-mission integration tests (pytest files that run SDK missions through the harness in-process — never `tests/host`, never the binary) and the 33 SDK AI script smoke differential. The post-4d full gate is the backstop.
- **R7** Dunders: after removal Python's defaults apply (copy/pickle no longer swallowed by a stub); no engine code depends on the old behaviour (recon §5).

## 4. Tests
Generator drift test; installer tests (a BC name stubs, stays truthy, records on call; a non-BC name raises AttributeError; `implements()` is False for a stub; no stub shadows a real method; every subclass mapped or engine-only); the recon §4d must-change tests rewritten; `tests/integration/test_native_ai_ab.py` and `test_golden_fights.py` unchanged (BLOCKED if they would move); focused files only.

## 5. Exit
`TGObject`, `CharacterClass`, `SetClass`, `_TGTypedEvent`, `_UtopiaModule`, `_SystemWrapper` have no `__getattr__`; the surface table generated with a drift test; every reliance fixed and listed; no golden or A/B expectation moved. Measurement after the post-4d full gate.

## 6. Outcome (built 2026-11-15/16 on `ws/native-app-stage4d-stub`; not merged, not live-checked)

### What was built, per task
1. **T1 `0166bd4cd`**: the BC method surface table, generated (`tools/gen_app_surface.py` from the committed stbc.exe measurements; `engine/appc/app_surface_generated.py`, drift-tested): 16,741 rows, 1,693 names over 211 TGObject-derived classes.
2. **T2 `b9ae5cf1f`, `36563f68f`**: `engine/core/app_surface.py` installs explicit stubs per class from a central class map keyed `module:qualname` (an unmapped engine class fails at definition; a whole-engine import test catches gaps; the import cycle with `ids` fixed).
3. **T3 `25cac883d`**: an audit recorder (a pytest plugin, deleted in T4) over 603 files found 20 engine sites relying on the catch-all; each was made explicit, keeping today's answer (R1). Zero engine or SDK rows on re-run.
4. **T4 `d210edc86`, `0fe634f61`**: the catch-alls removed (TGObject, CharacterClass, SetClass, `_TGTypedEvent`, `_UtopiaModule`, `_SystemWrapper`); masks over inherited stubs outside a class's own BC surface; K1-K3 oracles given a frozen copy of the dead-target test; the 51 test-site rows rewritten (no assertion weakened).
5. **T5**: this documentation.

### Every engine site fixed in Task 3 (before -> after; all keep today's outcome, R1)
1. `actions.py` TGSequence.Stop: Stop was called on every TGObject action (a no-op stub for those without one), never Abort -> explicit: sequence aborts; a real Stop is called; else left alone.
2. `combat.py` `_iter_subsystems`: stub GetHull/GetSubsystems, no subsystems -> a TGObject with no GetSubsystems yields none.
3. `combat.py` `shields_block` (DamageableObject, Planet): stub chain, False -> `implements(ship, "GetShields")` -> False.
4. `events.py` AddEvent id release (typed events, ~28,600 hits): `_obj_id` was a stub, popped nothing -> only a TGObject event releases an id.
5. `input.py` `_window_takes_raw_input` (_MainViewWindow): IsInteractive stub, True -> a TGObject with no IsInteractive of its own: True.
6. `input.py` KeyboardBinding focus probe: GetFocus stub, no main window matched -> GetFocus only if implemented, else None.
7. `objects.py` `ObjectGroup.broadcast_membership` (TGObject with no GetName): returned -> TGObject: implements -> None -> return.
8. `sets.py` AddObjectToSet rename: SetName stub no-op -> only a real SetName is called.
9. `objects.py` `_route_zero_crossing` (non-ship DamageableObject): stubs, nothing -> implements -> None: nothing.
10. `ship_death.py` `begin`: RunDeathScript stub no-op -> called only if implemented.
11. `ship_death.py` `_clear_target_locks`: GetTarget/SetTargetSubsystem stubs, skipped -> implements for both.
12. `override_routing.py` `hardpoint_leaf_for_ship`: GetScript stub, import failed, None -> a TGObject with no GetScript gives None.
13. `part_severance.py` `_mounted_subsystems` (a ShipClass planted in a subsystem slot, test-only): a "mount" at stub coordinates -> skipped, as its docstring always said. **The one deliberate exception to R1**; no production receiver.
14. `shields.py` `_find_shield_property`: `getattr(ship, "subsystems", [])` gave a stub iterating empty -> a TGObject never has the flat list.
15. `ship_display_panel.py` `_range_and_speed_to` (planet target): GetVelocityTG stub, speed 0.0 -> implements -> None -> 0.0.
16. `target_list_view.py` `_query_hull_percentage`: ship with no hull or a planet read 0% -> kept explicitly (see kept-odd).
17. `target_list_view.py` `_query_shield_percentage`: planet 0 -> implements -> 0.
18. `target_list_view.py` `_query_has_shields`: planet True -> kept explicitly (see kept-odd).
19. `manual_aim.py` `update` (planet target): IsDead stub truthy, revert -> `objects.target_reads_dead` (a TGObject with no IsDead reads dead, as the native kernels do).
20. `ui_attention.py` `show_pointer_arrow` (a subsystem standing for its repair-queue row): IsCompletelyVisible stub, highlighted -> a TGObject with no IsCompletelyVisible of its own takes the arrow.

No engine emitter posted the wrong event class (R5): the two SDK-row tests that posted a plain event now post the right one (TGIntEvent, TGFloatEvent). No `EXTRA_STUBS` were needed.

### Names that now raise (for Mark)
- **Any name outside a class's mapped BC surface**, on every TGObject subclass, CharacterClass (old bag: Set*/Add* stored, Get* read, Is* 0/1, else None), SetClass/BridgeSet/_NullSet (old `_RendererStub`), App's typed events, `g_kUtopiaModule`, `g_kSystemWrapper`. Reached only in tests (the 51 rows); none at an engine or SDK site in the 603-file audit.
- **55 masked inherited names** (our tree's base has a BC stub the class's own BC class lacks; 108 masks on 12 classes, each class and its subclasses):
  - KeyboardBinding, TGEventManager, TGInputManager: Destroy, GetObjType, IsTypeOf, Print.
  - Light: AlignToObject, CanTargetObject, GetCollisionFlags, GetLocalRandomPointAndNormalOnModel, GetRelativePositionInfo, LineCollides, RefreshReplacedTextures, SetCollisionFlags.
  - STMenu (and the ST*Menu family): the same eight plus GetNiObject.
  - PhaserBank, PulseWeapon, TractorBeam: ClearTargetList, GetFiringChain, GetFiringChainName, GetLastGroupFired, GetLastWeaponFired, GetNextWeapon, GetNumFiringChains, GetTargetList, IsSingleFire, IsTryingToFire, RemoveFromTargetList, UpdateTargetList, UpdateWeapons.
  - STRoundedButton: GetContainingWindow, GetText, IsChoosable, IsUseEndCapSpace, IsUsingEndCaps, SetMarkerHighlightedColor, SetMarkerNormalColor, SetMarkerSelectedColor, SetUseEndCapSpace.
  - TGAction (every action): AddPythonMethodHandlerForInstance, GetAttrInt, GetAttrValue, LookupAttrInt, LookupAttrValue, LookupLocalAttrValue, RemoveAttr, SetAttrInt, SetAttrValue.
  - TGFrame, TGIcon: FindPos, GetFocus, GetTrueNthChild, GetTrueNumChildren, MoveFocus, MoveToBack, MoveToFront, MoveTowardsBack, MoveTowardsFront, PrependChild, RemoveChild.
  - Cost if wrong: a mod that relied on one of these now raises. Zero would-mask rows in the audit. A mask also hides a later class-level patch of the base's method (`verify()` reports it at boot).
- **Dunders** (R7): explicit lookups get Python's defaults.

### Kept-odd answers (unchanged by choice, R1; candidate GitHub issues)
- A planet, or a ship before its hull loads, reads **hull 0%** in the target list (its docstring said 100).
- A planet reads **has_shields True** (an empty bar).
- A plain DamageableObject hit by `combat.apply_hit` would skip its hull branch (no production receiver).

### Blind spots
- **Class-level probes** (`getattr(type(x), "Name", None)`) are invisible to the recorder; a mask now raises on the class too.
- **Uncalled chaining or access-only use** of a BC name (`obj.GetFoo.Bar`, `int(obj.GetFoo)`): a BC stub is a bound method on access, not a `_Stub`; on the App singletons access-only gives a bound method instead of a `_NamedStub` (still truthy). Never seen.
- Coverage is the tests' coverage; the post-4d full gate is the backstop. Order-dependent failures seen identically at HEAD (they pass alone): `test_presentation_rng_falsifier`, `test_quickbattle_end_frees_battle`, `test_m1basic_initialize`, `test_stage4a_getter_differential[motion_branches]`; investigate in the full gate.

### Notes added at integration (final review M1-M3, M5-M7; written by the 4d main line's Task 7)
- **`implements()` without a TGObject gate (Task 3 ruling).** Six sites call `ids.implements` with no `isinstance(TGObject)` check: combat.py:369, input.py:537, objects.py:849 and :861, ship_death.py:102, :139 and :143, ship_display_panel.py:724 (line numbers as reviewed). A duck-typed fake that is not a TGObject and carries the method as an INSTANCE attribute (SimpleNamespace / MagicMock style) flipped from "called" to "skipped". No production receiver is affected and no test relies on it; accepted.
- **The ~20 unnumbered recon §4b guard sites, read by the Task 3 review; none flips:** combat.py:843 and :897 (DamageSystem: implemented, objects.py:1166); ship_death.py:219 (SetDead: objects.py:1016); subsystem_cascade.py:80, host_loop.py:12758, dev_keybindings.py:115 (DestroySystem: objects.py:1190); splash_damage.py:42-43 (the splash getters: `float(stub)` was 0.0, the default is 0.0 now); warp.py:289, :333, :857 (SetTargetSubsystem, ClearAI, SetVelocity: the receivers are ships); internal_blast.py:68 (IsDying: ships); ai_driver.py:446 (SetTargetSubsystem: ships).
- **R7 copy semantics.** `copy.copy(tgobject)` now copies `__dict__`, `_obj_id` included: a second, unregistered object sharing the id (the old stub `__setstate__` dropped the state). `copy.deepcopy` used to return a `_Stub`; it now copies the whole object graph. No engine, SDK or mod site copies or pickles a TGObject, and the engine's only `__del__` (debug.py) unregisters nothing by id, so nothing acts on the shared id.
- **Lenient casts (M1).** `_NullMenuClass` (characters.py) carries STTopLevelMenu's surface only: a SortedRegionMenu-only name (`SetPlacementName`, `ClearInfo`, ...) raises on it (E6M3.py:438 would, if Helm's menu were the null handle; it never is in play). Its docstring says so.
- **A multi-base mod class can fail at definition (M2).** `install` checks every class with more than one base: a stub or mask on one base shadowing a real method later on the MRO (a mixin's) raises TypeError naming both. Before 4d the mixin's method won. No SDK class or shipped mod does this; documented in `engine/core/app_surface.py`.
- **An out-of-engine class named like a BC class is mapped by name (M3)**: it gets that class's surface and masks (`bc_classes_of`; module docstring).
- **Access-only uses are unrecorded (M7)**: a line emitted by `tools/stub_heatmap.py` above the truthiness table says so.

### The incident (Task 4)
To re-run the audit against HEAD, the Task 4 agent backed up its 32 changed files to the scratchpad and wrote HEAD content over the worktree (by `git show`, not a restoring git command), intending to restore. The controller flagged it as destructive and took a second copy. The agent restored by copy afterwards; `cmp` of all 32 files against the backup was identical, `git status` matched the saved one, and the backup equalled the controller's copy. Nothing was lost; no other worktree was touched.

### Measured (CPython 3.11.15, micro-benchmark per call)
- `ShipClass().GetName()`: 53.1 ns with a `__getattr__` added -> 27.5 ns now (22.5 ns for a one-attribute instance).
- `CharacterClass().GetGender()`: 77.9 ns -> 59.8 ns.
- Objects with 30 or more instance attributes (CharacterClass 39, ShipClass 78) specialise their method loads via the dict path (`LOAD_METHOD_WITH_DICT`), which alternates with the adaptive form (about 3105 vs 1888 of 5000 samples; cause not established). Smaller objects stay on the values form. Whole-game effect: to be measured after the post-4d full gate.

