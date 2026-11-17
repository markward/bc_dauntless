# Native App layer Stage 6a — the AI-tick dips at 128 ships

**Status:** built 2026-11-17 (3.1, 3.2; 3.3 dropped, §6); golden A/B 11 of 11 identical (SIG-244), Release re-capture: worst dip 120.3 → 47.2 ms, no dip ≥ 50 ms (SIG-245); live-verified by Mark 2026-11-17 (Release, 128 ships: "the battle sim all checks out"). Programme item 6 ("the long tail, only when a
profile shows it"), first slice. Branch `ws/native-app-stage6a-ai-dips` off
`release/0.4` `625411ced`. Mark approved the three fixes below (2026-11-17,
"Yes, all three").

## 1. Why

Mark saw ~30 fps with dips at 128+ ships. The steady 30 fps was the Debug
build: in Release the CPU frame is ≈ 7.1 ms (SIG-242). The dips are real in
Release: 8 frames of 25-121 ms in 3,000, **`gl.ai` the largest row in 6 of
them** (SIG-243, C-624; of the other two, one splits with `sim.render_xforms`
and one is most likely a GC pass landing in the contacts panel). A raw stack sampler with GC timing (C-626) splits them into three
causes, all in our code or our policy:

1. **First-time SDK AI-script imports** inside BuilderAI activation (the
   118 ms and 59 ms spikes). Each first import lifts the retail `.pyc`
   (`engine/py15/lift.py`) and runs the loader's AST transforms
   (`tools/mission_harness.py`); `engine/sdk_code_cache.py` is in-memory,
   so every session pays once per module, in the first seconds of a fight.
2. **AI tree construction** in BuilderAI activation (25-31 ms spikes when
   several ships activate in one tick; stock `FedAttack` builds ~50 nodes a
   ship). 57% of the sampled time in `native_combat.register` is
   `available()`, which probes 165 binding names with `hasattr` on every
   call.
3. **Gen-2 GC passes of 15-32 ms that collect nothing.** The heap is frozen
   at load (`engine/core/gc_freeze.py`), but everything built after the load,
   including all 128 AI trees built at engagement, is not; CPython 3.11's
   long-lived gate then lets full passes walk that growing heap.

## 2. Goals, non-goals

- **Goal:** remove the three causes without changing what the game does.
  Exit: a re-capture of C-624's spike run in Release shows no `gl.ai` frame
  from causes 1-3 (the remaining spikes, if any, attributed), and the golden
  A/B shows no move.
- **Non-goals:** a persistent on-disk compiled-code cache (a separate later
  decision; it touches the shared loader and the mod-text rule); campaign-only
  AI compounds; spreading BuilderAI activation over ticks (a behaviour change);
  a C++ batched init push (only if the cheap items leave cause 2 visible);
  GPU cost at Mark's window size.
- **Anti-goal:** any change to SDK script timing that a mission can observe:
  event-type numbers, `__del__` teardown timing of SDK condition scripts,
  node construction order.

## 3. Design

### 3.1 Prewarm the stock combat AI scripts at boot (cause 1; our design)

Extend `engine/host_loop.py` `_PREWARM_SDK_MODULES` (today `("Effects",)`,
perf-register P-4; run once at boot after `_setup_sdk`, behind the
Activision notice, before the mission load) with the stock modules the
Quick Battle / `combat_stress` compounds import lazily: the 7
`AI.Compound` builders (BasicAttack, FedAttack, NonFedAttack,
CloakAttackWrapper, CloakAttack, StarbaseAttack, FollowThroughWarp), the 5
`AI.Compound.Parts`, `AI.Preprocessors`, the `AI.PlainAI` and `Conditions`
modules they reach (recon list, 49 in all; scratchpad
`s6/recon/r1-imports.md` §1), **minus every module whose import allocates
an event type**, directly or through a module-level import:
`AI.PlainAI.Warp` (`ET_TOW_INCREMENT`, `ET_AI_EXITED_WARP`),
`Conditions.ConditionPulseReady` (`ET_CHARGE_TOGGLE`), and whatever imports
`Warp` at module level (`AI.PlainAI.FollowThroughWarp`,
`AI.Compound.FollowThroughWarp`, and any other found by the test in 3.1.2).

Why the exclusion (SDK-forced + our design): `reset_sdk_globals` sets
`App._next_event_type_id = 1200` at every mission start
(`host_loop.py:4446`). A module imported at boot would keep numbers from
1200 up, and the mission's own `GetNextEventType` calls would then hand the
same numbers out again. The excluded modules stay lazy (a few ms in all).

Order: dependency order (Preprocessors, BaseAI, PlainAI, Conditions, Parts,
Compounds) so each import is a plain first load. Boot cost measured
standalone ≈ 0.25-0.3 s (r1 §4), inside the notice's hold.

Tests (non-launch, real stock loader via `tests/conftest.py`):
1. The prewarm does not move `App._next_event_type_id` (pins the exclusion).
2. Coverage guard: after the prewarm, building each stock compound in the
   list for one ship through `tests/helpers/sdk_ai_world.py` and activating
   its builders imports no new SDK module except the excluded ones (so the
   list cannot rot silently).
3. Every listed name resolves in the stock manifest (a typo fails, it does
   not silently fall back to lazy).
The existing `tests/unit/test_sdk_module_prewarm.py` keeps passing; the
boot-order pin `tests/host/test_boot_notice_pump.py` is a launch file and
is not touched (the call site does not move).

### 3.2 Cheaper AI node construction (cause 2; our design, exact)

In `engine/appc/native_combat.py`:
1. **Memoise `available()`'s True verdict** while `_h` is the same object
   with the same `__dict__` at the same length; a False is never stored and
   always re-probes. (Built 2026-11-17. The first design, identity only, was
   wrong: `test_native_fast_push.py` and `test_native_k3_dispatch.py` delete
   bindings from the real module in place, and a stored False could be
   reused after delete A / restore A / delete B: review I-1.) Also helps
   `sensor_occlusion.begin_tick` (once a tick) and the torpedo visual push
   (the "per torpedo spawn" follow-up).
2. **Cache `_owned_fields_of(cls)` per class**, like `_fields_of`.
3. **`_push_extras` / `_flags`: test AiNode and Condition first**, so those
   rows skip the five-deep `_kind()` chain; resolve the kind ints once.
4. **Optional, only if the C++ is a pure function of the type**
   (`aitree_kind_of` in `native/src/host/aitree.cc`): memoise it per type,
   as `_ain_isa_by_type` already does. If it reads anything but the type,
   leave the call.

Not in 6a: replacing `weakref.finalize` with a bare weakref callback, and a
C++ batched init push (r2 E, F): only if the re-capture still shows cause 2.

Exactness: none of these changes which fields are mirrored, when a value
reaches its row, or the order of `_h` calls for a node. Pinned by a new
non-launch test that builds one stock `FedAttack` tree through
`sdk_ai_world` with a recording `_h` wrapper and asserts the exact sequence
(or multiset where order is not observable) of `combat_register` /
`combat_push_*` / `aitree_*` calls, recorded on the base commit before the
change; plus the existing node-row, mirror-push, builder-activation, SDK
differential and `_h`-swap tests.

### 3.3 Refreeze after an automatic full pass (cause 3; our design on a platform mechanism) — DROPPED from 6a

> **Outcome (2026-11-17):** the precondition below FAILED, so this section was not built. Mark: drop cause 3 from 6a; breaking the cycles is a later slice with its own A/B. See §6.

**Precondition (a gate, checked first):** a stock AI tree that is replaced
(`SetAI` / `ClearAI`) must be freed by **reference counting alone**. SDK
condition scripts rely on `__del__` for teardown (`ai.py:122`:
ConditionInRange removes its ProximityCheck, ConditionSingleShieldBelow its
shield watcher, ConditionPulseReady its range checks). Freezing never stops
refcount frees, only cyclic collection; so if replaced trees are acyclic,
freezing them changes nothing a mission can see. **If a replaced stock tree
is cyclic garbage, 3.3 stops (BLOCKED) and goes back to Mark**: freezing it
would hold its ProximityChecks and timers alive until teardown.

Design (r3 §4, option a3): `gc_freeze` registers a `gc.callbacks` hook while
armed. When an automatic gen-2 pass has just finished (the callback sets a
flag; it never calls `freeze()` itself, so a 3.14 incremental GC stays
harmless), the next `service()` refreezes with `gc.collect(1); gc.freeze()`
(a young-generation sweep, ≈ 0.3 ms, not a full pass) — only when:
a load freeze is in force, no load request is pending, `gc.get_count()[2]
== 0`, and growth since the last freeze is recorded deterministically (a
counter bumped by `ai_driver._activate_builder`). `thaw()` clears the state;
`arm()` / `disarm()` own the callback. The module's own collects never
count as the automatic pass. The `gc.freeze` profiler row stays the scope.

Docs: the module docstring's mid-mission contract and
`docs/reference/architecture/test-suite-memory.md` §"GC freeze".

Tests (non-launch, `tests/unit/test_gc_freeze.py` and a new file): the
refcount precondition on a replaced stock `FedAttack` tree (with
`gc.disable()`, weakrefs to its root and conditions die on replacement);
refreeze after a build wave with no gen-2 pass inside `service()`; no
refreeze without growth, after `thaw()`, while a request is pending, or
after a gen-1 promotion; a cycle made after the refreeze still collects and
its finalizer fires; `thaw()` / `disarm()` remove the callback.

## 4. Verification and exit

- Focused non-launch tests per task, plus the cheap tree guards.
- **Launches (Mark's consent, asked at the end):** golden A/B against
  `625411ced` (no expectation may move; GC timing in armed binary runs
  changes by design, behaviour must not), and a re-capture of C-621..C-624's
  protocol on a Release tree of the tip with `DAUNTLESS_PROFILE_FRAMES=3000`
  (SIG-242's caveat), recorded as new signals.
- Live check by Mark at 128+ ships in a Release build.

## 5. Found, not fixed here (report to Mark)

Event-type numbers already collide across mission swaps today: a module
first imported in one mission keeps its numbers while the next mission's
start resets the counter to 1200 (`host_loop.py:4446`). 3.1 does not make
this worse (it excludes the allocating modules). A fix is a separate
decision.

## 6. Outcome

- **3.1 built** (`631dc5ffc`, `a5279f928`): 43 stock modules prewarmed (≈ 290 ms at boot, behind the notice); five excluded as event-type allocators or importers of one at module level (`AI.PlainAI.Warp`, `Conditions.ConditionPulseReady`, `AI.PlainAI.FollowThroughWarp`, `AI.Compound.FollowThroughWarp`, `AI.Compound.Parts.WarpBeforeDeath`). They still import lazily, so a fight that reaches them pays a small one-time import.
- **3.2 built** (`ca5bbd6a0` pin on the base code, `428cedbba`, review fix `d9c4f4165`): the 2,748 host calls of one stock `FedAttack` build are unchanged; `available()` ≈ 5 → 0.09 µs; one FedAttack build and activation ≈ 5.6 → 4.8 ms (Debug, noisy machine). Item 4 not done: `aitree_kind_of` is already cached per type in C++.
- **3.3 not built: replaced AI trees are cyclic garbage.** A probe (one ship, stock `FedAttack`, 30 ticks, `gc.disable()`, then `SetAI` or `ClearAI`) found 230 of the tree's 231 objects alive under reference counting alone. 222-224 of them died after one `gc.collect()`. The cycles:
  - `ConditionScript._instance` → the SDK condition instance → `pCodeCondition` → the same `ConditionScript` (all 67 conditions);
  - `PlainAI._script_instance` → the SDK script → `pCodeAI` → the node;
  - `PreprocessingAI._preprocessing_instance` → `pCodeAI` → the node.

  The script half of each cycle is SDK-forced; our half, the strong engine-side link, is our design. So today a replaced tree's SDK `__del__` teardown (ProximityChecks, shield watchers) runs at the next gen-2 pass. A refreeze would hold it until mission teardown. Making the engine-side links weak would free a replaced tree at once. That moves `__del__` earlier, a timing change that needs its own A/B, and is the prerequisite for any later refreeze.
- **Found, not fixed:** a replaced tree's `ConditionIncomingTorps` instances stay reachable through the SDK module global `g_dInternalInstances` until teardown, whatever the GC policy.
