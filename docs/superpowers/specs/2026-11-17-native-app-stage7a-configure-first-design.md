# Native App layer Stage 7a — configure before the first load (retire pre-configure)

**Status:** built, 2026-11-18 (Outcome: §5). The end-of-stage launch batch
(§4), the first-load timing A/B and Mark's live boot checks are owed.
Designed 2026-11-17. Branch `ws/native-app-stage7a-configure-first`
off the Stage 6b tip `5522e542a`. Programme roadmap (2026-11-17 inventory,
session scratchpad `s6/inventory/what-is-left.md`): 7a is the first of the
"No mirrors" stages. **Mark's ruling 2026-11-17** (owed by the 3e spec §6):
`configure()` moves before the first mission load; the first-load timing
A/B runs in the end-of-stage launch batch. Recon: `s7/recon/r-7a.md`.

## 1. Why

Every load already runs with the mirror live except four: the **boot
mission** (`host_loop.py` loads at ~12257, `GameLoop.__init__` configures at
~12831), **`tools/mission_harness.py`** (never configures),
**`tools/gameloop_harness.py`**'s first mission, and the **golden / A/B
helpers** (`k1_fight._Scene`, `posed_fight`, `motion_fight`,
`native_ai_ab`, `subsystems_scene`, which `reset()` before loading to copy
production). To serve those four, every field keeps a second storage model:
88 `_enabled` sites in `native_combat.py`, `resync` as go-live, the lazy
go-live in `fire_control_native` / `_require_live` / `_feed_ready`, gates in
~10 other modules, and pre-configure arms in C++ (`getters_owned.cc`,
`aitree.cc`, `host_bindings.cc`). The history is the only reason for the
order (`2dcbcada3`, `9c3db5ec6`). One storage model from boot is the
precondition for 7b-7e.

## 2. Design (our design)

**2.1 Configure early.** `native_combat.configure()` runs right after the SDK
loader is set up (in `tools/mission_harness.setup_sdk()`, which the host and
both harnesses share, or immediately after it in each entry point), before
Foundation plugins, the prewarm and the first load. `GameLoop.__init__`
keeps its (idempotent) call. The golden helpers configure before loading.
`configure()` needs `App` imported first (its self-check imports
`engine.appc.nebula` → `App`; probe) and needs no game, set or ship
(2.4 ms; idempotent).

**2.2 D1 — deferred registration.** `import App` creates two rows before
any configure (`characters._NULL_MENU` Object, `sets._null_set` Set). A
`register()` before the first `configure()` records the object in a weak
pending list and gives it no `_nslot` (row-less, dict path — which stays for
row-less objects anyway). `configure()` registers the pending objects:
handles first, then pushes, Sets first (resync's two-pass logic over
never-registered objects only). A deferred `ObjectClass` gets its row
finalizer at deferred registration (`objects.py:150-153` captures `_nslot`
at construction). **Invariant: an object has `_nslot` only when its row is
pushed** — so no descriptor or C getter needs `_enabled`.

**2.3 `reset()` keeps the mirror live.** `reset()` clears counts and caches
but no longer turns the mirror off; `configure()` always re-pushes globals,
rigs and the player (because `combat_clear` empties them). "Unconfigured"
exists only at process start, plus a test-only `_unconfigure()` (asserts no
rows or forgets them) for `test_native_configure`'s failure cases. The 79
reset-and-stay-off test fixtures become configure-first with no edit.

**2.4 Delete:** `resync` as go-live; the lazy go-live (`fire_control_native`,
`_require_live`, `_feed_ready`) — replaced by nothing or a loud
`_configured` assert; every descriptor `_enabled` arm and `_off_row`'s
live-row-while-off arm; `OwnedRef._hand_back`'s arm; the four damage
pre-configure arms; the `_enabled` gates in `sensor_detection`,
`sensor_occlusion`, `float_range_watcher`, `projectiles`, `native_motion`,
`native_subsystems`, `nebula_runtime`, `radiation`,
`native_render_feed._live()`; C++ `getters_owned.cc` `enabled_exact` /
`combat_enabled` and `has && !on` arms, `method_getters`, `aitree.cc`
`mirror_live` in `owned_fast` and `require_live` (×5 walk entries),
`host_bindings.cc` K1 session `fire_control_native` (×3).

**2.5 Keep:** `hand_back_owned`, `forget_rows`, the torpedo hand-back (test
isolation and production), mirror-global pushes gated on a "configured" flag,
the row-less dict path and the `_py_*` rules. `rowless.forget_row` (relies on
resync's two-pass push) is rewritten onto the pending path. The per-ship
Python render bodies stay (SPV preview, dev forced glow).

**2.6 Cleanup (Mark 2026-11-17).** Delete `PythonTransformStore` (production
unreachable: `configure()` raises without the native module) under the
oracle policy: native-parameter conformance tests must assert concrete values
on their own (record vectors where a case only compared backends), then the
Python parameter and class go. Delete the opt-in engine avoidance scan
(`DAUNTLESS_ENGINE_AVOIDANCE`, `ai_optimized.py` ~1036-1074): its idea
shipped as Phase 6's native stock `AvoidObstacles` scan; its two direct unit
tests and the `perf-cadences-and-latency.md` section go with it.

**2.7 Oracle policy (Mark 2026-11-17): freeze → record → retire.** An oracle
that 7a's changes would force porting (built on the pre-configure dict path)
is retired in 7a: record its differential cases as input → output vectors,
show the vectors catch the mutations the live oracle did, then delete it.

## 3. Behaviour risk

At boot, load-time damage (every hardpoint `SetMaxCondition`) and sensor
queries take the native chain (counted; `test_stage3d_stock_counters` catches
new refusals). Row handle order changes (invisible to the A/B). The golden
A/B catches state, event and effect-order changes once its helpers configure
first. The real boot order is covered by
`tests/host/test_native_combat_scene_audit.py` and a live check.

## 4. Verification

Task 1 (configure early) is A/B'd alone: expected zero diff, else BLOCKED.
End of stage (launch, Mark's consent): golden A/B, `test_golden_fights.py`,
stock counters 3c/3d/3e, `test_native_combat_scene_audit.py`,
`test_native_damage_missions.py`, `test_whole_ticks.py`,
`test_host_frame_sim.py`, `test_native_ai_ab.py`, a first-load timing A/B,
merge gate, and Mark's live check of a campaign boot (E1M1) and a Quick
Battle boot.

## 5. Outcome (2026-11-18)

Built on `ws/native-app-stage7a-configure-first`, 6 tasks, each reviewed.
The end-of-stage launch batch is owed (§4).

**What changed.** Every item in §2 is done.

- **Configure early.** `setup_sdk` calls `configure()`. If it raises, the
  boot tears down. The golden and A/B helpers configure before they load.
  Commits `cd60470d7` and `45635d92c`. The Task-1-alone golden A/B was
  11/11 identical. The two posed host failures were the helpers counting
  native damage at load time; `247346d80` fixed them.
- **D1 and reset.** `register()` before the first configure defers the
  object; `configure()` gives it a row, handles first, then pushes, sets
  first. `reset()` keeps the mirror live, and `_unconfigure()` is test-only.
  `resync` is deleted, and so is every descriptor `_enabled` arm. Going
  live is all or nothing. Commits `53148e429` and `5629b47fb`.
- **No lazy go-live.**
  - `fire_control_native` is deleted.
  - `_require_live()` raises "configure() has not run" and accepts only
    `_enabled is True`.
  - The four damage entries, the subsystem, nebula, radiation and motion
    publish stages, and the SDK weapon routes all call it.
  - The `_enabled` gates in the eight reader modules are gone, and so is
    `native_render_feed._live()`.
  - Commits `f800f31de` and `aeb430863`.
- **C++ arms deleted.**
  - The `getters_owned` replicas and `combat_enabled` are gone.
  - aitree no longer has `mirror_live`. Its five walk entries raise the
    shared message before configure (`require_configured`, the same
    `is True` test).
  - The K1 session calls `require_configured`.
  - The redundant `_enabled` reads are gone: `native_store`, `read_list`,
    the prescan (`prescan_disabled` with it), `gate_can_detect`,
    `target_ok`, `concealed` and `parts_stale`. `set_target_subsystem` no
    longer copies the deleted descriptor arm.
  - The C++ still reads `_enabled` only in `require_configured` (K1
    session and aitree). It also reads the frame profiler's own flag.
  - Commits `913da4a6a` and `e7879f9da`.
- **Cleanup (§2.6).**
  - `PythonTransformStore` is deleted.
  - The opt-in engine avoidance scan is deleted.
  - `get_scan` has no Python-store branch.
  - Commits `624374982` and `34de51701`.
- **Tests and docs.** Commits `aa854f10a` and the docs commit.
  - No test forces `_enabled` off while rows are live, except two
    deliberate pins: the owned reads and the prescan never read the flag.
  - `test_native_entries_require_configure.py` pins every entry,
    including the SDK weapon routes. Its reader scan covers `engine/`,
    `tools/` and `tests/helpers/`.

**Oracles (§2.7): none retired.** No frozen oracle under `tests/helpers`
was built on the pre-configure path. None reads `_enabled`, `resync`,
`_go_live` or `fire_control_native`. None needs the mirror off.

- `start_firing_oracle.py` is the only oracle that 7a touched. Its three
  session bodies swapped one call: `fire_control_native()` became
  `_require_live()`, the same check as the C session. That is the
  precondition, not a port of the dict path.
- `ai_walker_oracle.py` never modelled P13's go-live. The walk entries'
  new raise before configure is outside what it compares.
- `PythonTorpedoScan` (in `engine/`, not a helper) still runs over the
  native store. It stays the conformance test's second backend, and its
  retirement is a later stage.

**Behaviour, our design.**
- A walk entry before configure raises RuntimeError. Before, it raised
  R3's TypeError on a row-less node, or walked nothing.
- `native_motion.publish_stage` raises before configure.
- A truthy `_enabled` that is not exactly True counts as unconfigured
  everywhere.
- None of these is reachable in production.

**Owed.**
- The launch batch (§4).
- The first-load timing A/B.
- Mark's live check of an E1M1 boot and a Quick Battle boot.
