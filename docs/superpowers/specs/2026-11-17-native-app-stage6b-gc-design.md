# Native App layer Stage 6b — GC passes over the post-load heap

**Status:** design, 2026-11-17. Branch `ws/native-app-stage6b-gc` off
`release/0.4` `a68e24530` (Stage 6a + SDK lifetime fixes merged). Mark
approved the refreeze with Stage 6a's three fixes; it was dropped there
because replaced AI trees were cyclic garbage (6a spec §6). The SDK lifetime
fixes release a replaced tree at `SetAI` / `ClearAI`, which unblocks it.

Recon: session scratchpad `s6/recon3/r-6b.md` (+ probes). GC census (launch,
Mark's consent): C-6xx, `~/Documents/dauntless-perf/s6b-gccensus-*`.

## 1. What is left (recon, measured)

- A replaced stock tree now frees ≈ 2,430 tracked objects by refcount. Left
  for a cycle pass: one `ConditionScript` + its SDK
  `ConditionSystemBelow` (the child a `ConditionCriticalSystemBelow` builds
  and holds through its `ConditionEventCreator`), its wrapper, an
  `ObjectGroup`, `EventTables` and one row finalizer; plus two inert SDK
  `ConditionSystemDisabled.SubsystemInfo` self-cycles. Only FedAttack,
  NonFedAttack and Parts/NoSensorsEvasive leave anything. The pair's
  `__del__` (`RemoveWatchers`) is the last SDK teardown a refreeze could
  defer.
- A ship is always cyclic garbage (`ShipClass` ↔ each subsystem's
  `_parent_ship`): 94-143 unreachable objects, 9-10 of our finalizers
  (transform slot, native rows), no SDK `__del__`. Every load-time ship is
  already held until teardown when it dies (the load freeze).
- Torpedoes, timers, sequences and events free by refcount.

## 2. Fix 1 — release a released tree's event-creator children (our design)

In `engine/appc/ai_teardown.release_tree`, also release the child
conditions held by the `ConditionEventCreator`s of the released condition
instances, when those creators are their only live handlers
(`ConditionCriticalSystemBelow`, `ConditionShipDisabled`,
`ChainFollowThroughWarp`). BC's fate for these children is unknown (no
evidence either way); this makes their `__del__` (`RemoveWatchers`) run at
release like every other condition's. A child also watched from outside the
tree is kept (same rule as shared conditions). The graft guard (`spare`)
applies. Possible A/B mover (watcher event posts stop at release; inferred).

## 3. Fix 2 — refreeze after an automatic full pass (designed after the census)

The 6a §3.3 design (r3 §4, a3): a `gc.callbacks` hook only flags an
automatic gen-2 pass; the next `gc_freeze.service()` runs
`gc.collect(1); gc.freeze()` when a load freeze is in force, no load request
is pending, `gc.get_count()[2] == 0`, and growth was noted
(`ai_driver._activate_builder` → `note_growth()`), with a per-load cap.
What it would still hold until teardown: ships born after the load freeze
that later die (as load-time ships already are), inert `SubsystemInfo`
cycles, and whatever the census shows.

**Census (measured, Release, `combat_stress` 128 ships, 7,300 frames,
merged code `b028b8f47`; `s6b-gccensus-cs128-exterior-20261117-1758`):**
in-play gen-2 passes at frames 761 / 942 / 1187 / 1601 walked 71k / 161k /
250k / 337k objects in 4.3 / 10.1 / 17.5 / 26.0 ms and collected **0**;
`would_pin` (objects alive after one automatic pass that were dead by the
next) **0** every time. The unfrozen heap levels off at ≈ 362k by frame
2,100 (364k at 6,900; 193k frozen): the engagement-time AI trees (6,480
`ConditionScript`, 3,472 `ConditionalAI`, 3,296 `PlainAI`, …) and their
mirror-row bookkeeping (≈ 80k weakrefs, 16.5k `weakref.finalize` + `_Info` +
`KeyedRef`: 5 tracked objects a row). No pass after frame 1601 in this run
(3.11's 25% long-lived gate), so later passes would walk the whole ≈ 362k
(≈ 28 ms, extrapolated). Verdict: refreezing after each automatic pass pins
nothing that dies here and cuts later passes to the churn. The ship cycle
need not be broken first (no ship died young enough to show in this run;
load-time ships are already held). A per-load cap is still worth having as
a bound for fights that kill many late ships.

## 4. Verification

Focused non-launch tests per task; golden A/B against `a68e24530` (fix 1 may
move scenes: shown to Mark before acceptance); Release re-capture of the
spike runs (C-624 protocol, 3,000 frames, base vs tip); live check.

## 5. Outcome (2026-11-17)

- **Fix 1 built** (`2e275189d`, review fixes `e5ffedad5`): a replaced
  FedAttack / NonFedAttack tree leaves only the two inert SDK
  `ConditionSystemDisabled.SubsystemInfo` self-cycles and no finalizer
  (before: 22 objects incl. the `ConditionSystemBelow` pair, 1 finalizer);
  `RemoveWatchers` runs at release. List-held creators
  (`ChainFollowThroughWarp`) and nested creators are covered; a condition with
  no handler list is kept by both rules (left to the cyclic GC, as before).
- **Fix 2 built** (`0a9a379c1`, review fixes `3a3c03218`): refreeze after an
  automatic gen-2 pass, `REFREEZE_CAP = 8` per load; counts in the profiler
  report (`gc refreeze: passes N, refrozen M, skipped …`).
- **Golden A/B 11 of 11 identical** (SIG-247). **Release, 128 ships**
  (SIG-248): dips ≥ 25 ms 5 / 7 → 4 / 2, worst 42.1 / 42.6 → 38.3 / 33.1 ms,
  summed 167 / 219 → 117 / 59 ms; the late GC-shaped dips are gone (1 of
  26.9 ms left across the two tip spike runs); every run refroze after each of its 4
  automatic passes. Steady state unchanged.
- **Left:** the engagement cluster (frame ≈ 261: 33-38 ms; frames 416 / 518 / 687:
  ≈ 26 ms), all `gl.ai`, by SIG-243 AI tree construction. Next lever: the
  5 tracked objects per mirror row (≈ 35% of a tree's objects, r-6b §11), or
  a C++ batched row init.
