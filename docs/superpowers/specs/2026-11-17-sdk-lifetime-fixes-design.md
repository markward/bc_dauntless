# SDK lifetime fixes — event-type numbers and replaced AI trees

**Status:** built 2026-11-17; A/B move accepted by Mark (Enemy-3 now evades torpedoes after a same-name rebuild); launch-tier 206/206; merge gate green; **live-verified by Mark 2026-11-17 in E6M1** (Release, `perf-s6-fix` at `b028b8f47`): the Galors' `ResetGalor2AI` swap (both on the new tree, disable-before-destroy on), San Francisco fleet orders Defend Target then Protect Me (`ClearAI(0)` graft kept its own tree at priority 2 under both), Galor deaths torn down. A Quick Battle restart was not live-checked. Branch `ws/stage6-sdk-lifetime-fixes` off
`ws/native-app-stage6a-ai-dips` `2e3610454`. Found during Stage 6a (spec
`2026-11-17-native-app-stage6a-ai-dips-design.md` §5-6). Mark approved both
fixes 2026-11-17, including re-recording golden / A/B expectations for fix 2
after he sees the diff.

Recon (session scratchpad): `s6/recon2/r-event-types.md` (+ `et_sites.txt`),
`s6/recon2/r-torps-leak.md` (+ `probe/`).

## 1. Event-type numbers are handed out twice

**Bug (our design).** `App.py:1079-1095` serves every
`*_GetNextEventType` from one counter, `App._next_event_type_id`.
`engine/host_loop.py` `reset_sdk_globals` (~4512) resets it to 1200 at boot
and on the dev picker's mission swap. SDK modules are never unloaded here
(`Game.AddPersistentModule` is a no-op), so a number a module took at
import (99 module-level allocations in shared SDK modules: `AI/PlainAI/Warp`,
`ConditionPulseReady`, `ConditionShipDisabled`, `ChainFollowThroughWarp`,
mainmenu, KeyboardConfig; Foundation plugins at load) or cached once
(`ConditionPowerBelow`, `LoadBridge`; ours: `engine/appc/dash_helm.py:100`,
`engine/appc/weapon_tactical_commands.py:69`) is issued again, and dispatch
is keyed on the int alone. In production it bites a mod that allocates at
plugin load (plugins load before the boot reset) and any dev picker swap.

**BC (decompile, unreviewed; SDK-text agrees):** one process-wide counter,
never reset; BC also unloads non-persistent modules on mission change.

**Fix (our design):** delete the reset; the counter starts at 1200 once per
process and only counts up. The allocator skips Dauntless's fixed event
ints (`0x1000` keyboard, `0x1400`, `0x5E01`-`0x5E03`; the implementer
confirms the full set from `App.py` / `engine/appc/constants*` and pins it
with a test). The per-test reset (`tests/conftest.py`) may keep resetting
for test isolation. Golden / A/B rows name these types `dyn#N` relative to
1200 (`tests/helpers/golden_fight.py:731`), so no expectation moves.
`tests/host/test_mission_session.py:45` (asserts the reset leaves 1200; a
launch file) is updated and run in the launch batch.

## 2. Replaced AI trees are never released

**Bug (our design).** `ShipClass.SetAI` / `ClearAI` (`engine/appc/ships.py`
~321-360) only deactivate the old tree and post `ET_AI_DONE`;
`engine/appc/ai_teardown.tear_down` runs only on ship death or deletion.
Every replaced tree is cyclic garbage (`ConditionScript._instance` ↔
`pCodeCondition`; `PlainAI._script_instance` ↔ `pCodeAI`;
`PreprocessingAI._preprocessing_instance` ↔ `pCodeAI`), so its SDK
`__del__` teardown (ConditionInRange's ProximityCheck, shield watchers,
timers) waits for a gen-2 pass; and `ConditionIncomingTorps` instances never
die at all: the SDK global `g_dInternalInstances` → `Internal.lCodeConditions`
→ our `ConditionScript` → `_instance`. Their four broadcast handlers keep
firing for the whole session, and a later ship of the same name reuses the
stale internal object (inferred: it never flags torpedoes from its named
attacker). Two native memo keeps (`_preprocess_arity_cache_keep`,
`_evalfn_cache_keep`) also hold a tree in a loop after `tear_down`, on the
death path too (measured: probe).

**BC (decompile, unreviewed):** `SetAI` deletes the old tree whatever its
flags (the first flag only lets the old tree run until the new one is
built; the second calls an empty function); `ClearAI(bDelete=1)` deletes; a
DONE tree is deleted. The C++ condition owns the script object and releases
it in its destructor, so `__del__` runs at once. **SDK-forced exception:**
`HelmMenuHandlers.py:2323-2325` — `ClearAI(0, pOldAI)` "tells the game not to
delete the old AI" (the fleet-override graft keeps and reinstalls it).

**Fix (our design on decompile evidence):** split a `release_tree(root)`
out of `ai_teardown` and call it from `SetAI` when the old tree is not the
new one, from `SetAI(None)`, and from `ClearAI` when its first argument is
truthy or absent — never on `ClearAI(0, …)`. Order: end in-system warp,
deactivate (LostFocus still has its scripts), post `ET_AI_DONE`, then
release. The release drops the engine-side script links, removes the tree's
handlers from shared conditions, and clears the two memo keeps (on the
death path as well). `__del__` order does not matter (each of the 8 stock
condition `__del__` bodies touches only its own resources). Measured by
probe: a replaced FedAttack tree goes from 230 live objects to 4, and the
IncomingTorps entry is gone at once.

**Expected to move:** golden / A/B scenes where a ship's AI is cleared or
replaced mid-scene (`combat_stress` clears Friend-3 and Enemy-3: their
leftover timers, proximity checks and event posts stop). Launch tests with
warm-up workarounds for those leftovers (`test_k1_gameloop_ai_trees`,
`test_presentation_rng_falsifier`) may need their workarounds removed.
Every moved scene is shown to Mark with its reason before any re-record.

**Out of scope (follow-ups):** `RemoveAIByPriority` / `RemoveAI*` /
`SetContainedAI` also tear nothing down (the fleet override's
`RemoveAIByPriority(1)` still leaks an IncomingTorps entry); a
`ConditionEventCreator` keeps its child conditions (the
`ConditionCriticalSystemBelow` → `ConditionSystemBelow` pair waits for the
cyclic GC); a release scans every broadcast handler and AI process
(measured 0.6-1.2 ms per `SetAI` at 8-32 ships, ≈ 2.5 ms extrapolated at
128): index handlers by owner if a mission swaps many ships' AI at once.

**Built (2026-11-17):** `503793220`, review fixes `a678a9b08`. A replaced
stock FedAttack tree: 270 live objects → 2 with cyclic GC off (the named
`ConditionSystemBelow` pair), 0 after a collect; the IncomingTorps entry is
released at once. Assumption (no guard): the old tree is not reachable from
the new one unless the caller ran `ClearAI(0, old)` first, as the SDK's only
graft does.

## 3. Verification

Focused non-launch tests per task; then (Mark's consent, given for this
work) the launch files touched, the golden A/B against the 6a tip with the
diff shown to Mark before any re-record, and a live check.
