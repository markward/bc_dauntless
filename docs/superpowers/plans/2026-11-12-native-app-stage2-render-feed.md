# Native App Layer Stage 2 (the renderer reads C++ state) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The per-ship Python loops that decide what the renderer gets (hull visibility, cloak, running lights, emissive and scale, glow regions, emitter lights) run natively from the C++ stores. Every value the renderer receives stays the same, except the cloak-visibility fix Mark chose.

**Architecture:** A new native module `render_feed` in `native/src/combat/` reads the combat mirror (ObjectRow, SubsystemRow), the frames table, the severed mask and the published part poses. It returns or applies the renderer updates. Its bindings live in `host_bindings.cc`. `engine/appc/native_render_feed.py` drives it, and also holds the switch, the counts and the per-item getter gate. The per-ship Python bodies stay as the production fallback. A frozen copy of each is the test oracle.

**Tech Stack:** C++17 (combat lib, `-ffp-contract=off` already set in `native/src/combat/CMakeLists.txt`), pybind11 bindings, Python 3.11, pytest, gtest.

**Spec:** `docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md` (approved by Mark 2026-11-12; §7 answered: fix cloak visibility first). Programme: `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md`.

## Global Constraints

- Branch `ws/native-app-stage2-renderer`, worktree `.claude/worktrees/native-app-stage0`. Never commit to main. Stage only explicit paths, and commit with `git commit -F <file>`.
- ⛔ No destructive git: no `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A` or `add .`. Back files up by copy, never by git.
- ⛔ No gate scripts and no whole-suite pytest runs. Run only the focused test files a task names, plus the tree guards: `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`.
- ⛔ Never launch the game, headless included. Tasks 2 and 9 are Mark's.
- Build with `cmake --build build -j 6` in the worktree, never a bare `-j`. Never reconfigure and never change `CMAKE_BUILD_TYPE`.
- Every new item is behind `DAUNTLESS_NATIVE_RENDER_FEED`, on unless `=0`, until the close (Task 9).
- Equivalence (spec §4): discrete outputs exact, floats bitwise against the frozen oracle (Python's operand order, `py_math.h`). A change to a native item changes its oracle in the same commit.
- Label every comment or doc claim about a constraint as SDK-forced, our design or platform.
- The getter gate covers every getter an item's Python body calls, on the ship and on its subsystems (spec §6 call 9). A flagged ship runs that item in Python for that ship, and is counted.
- A ship switching path mid-life resets that item's state once, and the switch is counted and logged once per ship (spec §6 call 8). No state is transferred.
- The Ship Property Viewer open, or the dev forced-glow preview active: the affected ship (the player), or for the preview every ship, runs the Python path (spec §6 call 10).
- CLAUDE.md reference-table rows stay within 1,200 characters (`tests/docs`).

## Review Focus

1. **Running lights must keep fading through a cloak.** The hidden set the running lights consult excludes the cloak reason, so lights fade as (1 − cloak frac) instead of snapping off when cloaking starts (Task 1 test).
2. **A frame where the visibility flush is skipped** (pause menu, cutscene, hologram-only mode, the frame of a mission swap) must not leave a hull shown or hidden wrongly. The flush runs on every frame that reaches `r.frame` (Task 1 test).
3. **`glow_state`'s classification must match natively:** destroyed, disabled by any cause `IsDisabled` sees (the radiation outage flag `_radiation_out`, power), and the condition-drop flicker (Task 6 differential scenes).
4. **A reused or freed iid must not inherit a "last pushed" cache.** A stale cache would suppress the first push to a new ship. Native caches forget on instance removal and on mirror-row unregister (Task 5 test).
5. **SDK changes mid-mission must show:** `SetScale` (E1M2's `SetScale(3)` rocks) and `DisableGlowAlphaMaps` toggled on and off (Tasks 4 and 5 tests).

---

### Task 1: Hull visibility, one rule for every hide (the §7 fix, Python)

**Files:**
- Create: `engine/hull_visibility.py`
- Modify: `engine/host_loop.py`:
  - `_push_cloak_refraction` (≈ line 968-1018);
  - `_apply_bridge_player_visibility` (≈ 9713);
  - the warp hide in `_sync_instance_transforms` (≈ 10236-10241; ships only, not planets or celestials);
  - the Ship Property Viewer hide and restore (≈ 13611, 13696);
  - the render-scope writer (≈ 7098-7110);
  - `_push_running_lights` (≈ 914-941);
  - the frame loop: one `flush` before `mark("r.frame")`.
- Modify: `engine/host_loop.py:reset_mission_state` (clear the store).
- Test: `tests/unit/test_hull_visibility.py` (new)

**Interfaces:**
- Produces, in `engine/hull_visibility.py`:
  - `REASONS = ("scope", "warp", "bridge", "spv", "cloak")`
  - `begin_frame() -> None`: clears the per-frame reasons. `scope` is persistent and keeps reading `session.scope_hidden`.
  - `hide(iid: int, reason: str) -> None`
  - `hidden_iids(exclude: tuple = ()) -> frozenset[int]`: ships with any reason outside `exclude`.
  - `flush(r, live_ship_iids, scope_hidden) -> None`: visible = no reason holds and iid not in `scope_hidden`. Calls `r.set_visible` only when that differs from what this module last pushed for the iid, and forgets iids no longer live.
  - `clear() -> None`
- Characters, planets, celestials, debris chunks and detached parts keep their own `set_visible` calls. They are not ships.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_hull_visibility.py`, with a fake renderer recording `set_visible` calls:
  - `test_any_reason_hides`: `hide(5, "bridge")`, then flush with live `{5}` → `[(5, False)]`.
  - `test_cloak_decloaked_does_not_reshow_a_bridge_hidden_player`: the player is cloak-capable with frac 0, on the bridge. Run `_apply_bridge_player_visibility` then `_push_cloak_refraction`, then flush → the player's last pushed visible is `False`.
  - `test_warp_hidden_cloak_capable_npc_stays_hidden`: the same with the warp hide and an NPC.
  - `test_push_only_on_change`: two flushes with the same reasons → one call.
  - `test_forgets_dead_iid`: flush with live `{5}`, then live `{}`, then live `{5}` with no reason → `(5, True)` is pushed again.
  - `test_running_lights_hidden_excludes_cloak`: `hide(5, "cloak")` → `hidden_iids(exclude=("cloak",)) == frozenset()`. `_push_running_lights` passes `exclude=("cloak",)` (assert on the levels a cloaking ship gets: equal to `1 - frac`, not 0).
  - `test_flush_runs_every_rendered_frame`: drive the frame path the existing host-loop tests use, with the pause menu open → `flush` was called once.
  - `test_reset_mission_state_clears_hull_visibility`.
- [ ] **Step 2: Run them.** `uv run pytest -q tests/unit/test_hull_visibility.py`. Expected: they FAIL (no module).
- [ ] **Step 3: Implement** the module. Then route the five ship hides through `hide()`, delete their direct `set_visible` calls on ships, and add one `begin_frame()` at the start of each frame and one `flush()` just before `mark("r.frame")`. The render-scope writer keeps `session.scope_hidden` as its record and stops calling `set_visible`. `_push_running_lights` takes its hidden set from `hidden_iids(exclude=("cloak",))`, replacing the `warp_hidden_iids | hidden_iids` union. Keep `session.warp_hidden_iids` only if another reader remains (grep it).
- [ ] **Step 4: Run** the new file, plus every existing test file that names one of the touched functions: `git grep -l -E "_push_cloak_refraction|_apply_bridge_player_visibility|_push_running_lights|scope_hidden|warp_hidden_iids" tests`. Then the tree guards. Expected: all pass. Where an existing test pinned the old last-writer-wins order, change it, and say so in the report.
- [ ] **Step 5: Commit.** `fix(render): one hull-visibility rule; cloak no longer re-shows hidden hulls`.

### Task 2 (NOT run by subagents; needs Mark): live check of Task 1, then measure

- [ ] Mark's live check: fly a Bird of Prey or Warbird. On the bridge, its own hull must not appear on the viewscreen or clip the forward view. An NPC warping out stays hidden. Cloak and decloak look as before, player shell and enemy vanish. Running lights fade with the cloak.
- [ ] Ask Mark before launching anything. Then the spec's Task 0: a Release build, and the Python stack sampler (`sampvenv` in the session scratchpad, as SIG-231) on the SIG-230 scene (`combat_stress`, 128 ships, exterior). Split `sim.render_xforms`, `cb.render_data` and the `scene_push` phase by function. Record a signal in `docs/reference/engine/perf-register.md`.
- [ ] Mark decides whether Tasks 3-8 are worth their size. Stop here until he does.

### Task 3: Scaffolding, the getter gate, and one frames table a frame (item F)

**Files:**
- Create: `engine/appc/native_render_feed.py`
- Modify: `engine/appc/native_combat.py` (`torpedo_feed`, `beam_feed`: a `frames=None` parameter), `engine/host_loop.py` (`_push_combat_render_data` builds the frames table once; `reset_mission_state` resets the counts), `engine/core/frame_profiler.py` (a `render feed native:` line, like `collisions native:`)
- Test: `tests/unit/test_native_render_feed_gate.py` (new)

**Interfaces:**
- Produces, in `engine/appc/native_render_feed.py`:
  - `enabled() -> bool`: `os.environ.get("DAUNTLESS_NATIVE_RENDER_FEED") != "0"`.
  - `ITEMS = ("cloak", "running_lights", "ships", "glow", "emitters")`.
  - `ITEM_GETTERS: dict[str, tuple[str, ...]]`: every method name the item's Python body calls on a ship or a subsystem. Each later task fills in its own entry.
  - `python_ships(item: str, ships) -> set`: ships whose class (or the class of a subsystem the item reads) resolves a name in `ITEM_GETTERS[item]` from outside the engine package, or was patched since first seen. Reuse `native_combat._k2_foreign` / `_k2_resolution` / `_k2_same`; do not copy them.
  - `note_path(ship, item: str, native: bool) -> bool`: returns True on a path change (the caller resets that item's state), counts it, logs once per ship.
  - `counts() -> dict` (keys `native_ships`, `python_ships`, `path_changes`, per item); `reset_counts() -> None`.
- Produces: `native_combat.torpedo_feed(..., frames=None)` and `beam_feed(..., frames=None)` use the given table when not None.

- [ ] **Step 1: Write the failing tests:**
  - `test_frames_table_built_once_per_frame`: count calls to `native_combat._beam_frames` across one `_push_combat_render_data` call → `1`.
  - `test_stock_ship_is_native` → `python_ships("cloak", [stock]) == set()`.
  - `test_mod_override_runs_python`: a subclass overriding `GetTransitionFraction` on its cloak → flagged.
  - `test_patched_after_first_seen_runs_python`.
  - `test_path_change_counted_once`.
  - `test_counts_reset_per_mission`.
- [ ] **Step 2: Run** `uv run pytest -q tests/unit/test_native_render_feed_gate.py`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new file, `tests/unit/test_frame_profiler.py`, every test file naming `torpedo_feed` or `beam_feed` (`git grep -l`), and the tree guards. Expected: all pass.
- [ ] **Step 5: Commit.** `feat(render-feed): switch, getter gate, counts; one frames table a frame`.

### Task 4: Cloak and running lights native (items C and D), with the native dark flag

**Files:**
- Create: `native/src/combat/include/dauntless/combat/render_feed.h`, `native/src/combat/src/render_feed.cc` (add to the combat target), `native/tests/combat/render_feed_test.cc` (in the existing combat gtest target)
- Create: `tests/helpers/render_feed_oracle.py` (the frozen copies: today's `_push_cloak_refraction` decision and `running_lights.level_for`, after Task 1), `tests/helpers/render_feed_diff.py`, `tests/integration/test_native_render_feed_differential.py`
- Modify: `native/src/host/host_bindings.cc`, `engine/appc/native_combat.py` (`_REQUIRED_BINDINGS`), `engine/appc/glow_maps.py` (the dark state pushed to C++ on change), `engine/appc/native_render_feed.py`, `engine/host_loop.py` (`_push_cloak_refraction`, `_push_running_lights`)

**Interfaces:**
- Produces (bindings):
  - `render_feed_set_dark(handle: int, dark: bool)` and `render_feed_set_dark_global(dark: bool)`: `glow_maps` calls these on every change. Today's `is_dark` = a per-object epoch plus a global toggle; keep `is_dark` as the Python reader.
  - `render_feed_cloak(rows: list[tuple[int, int]], player_handle: int) -> tuple[list[tuple[int, float]], list[int]]`. `rows` are `(ship handle, iid)` for the native ships. Returns the cloak list for `set_cloak_ships` and the iids to `hide(iid, "cloak")`. The frac is computed from the cloak SubsystemRow exactly as the cloak class's `GetTransitionFraction`; IsCloaked from `_cloak_state`.
  - `render_feed_running_levels(rows: list[tuple[int, int, float]], cloak_fracs: dict[int, float], now: float) -> list[tuple[int, float]]`. `rows` are `(ship handle, iid, phase)`. Returns `level_for` per ship. `emitter_flicker` gets a C++ twin in `render_feed.cc`, mirrored bit for bit from `light_emitters.emitter_flicker`.
- `ITEM_GETTERS["cloak"]` and `["running_lights"]`: every name their Python bodies call, including `GetCloakingSubsystem`, `GetTransitionFraction`, `IsCloaked`, `IsDying`, `IsDead`, `GetPowerSubsystem`, `IsDestroyed`, `IsDisabled`.
- Gated, row-less or SPV-previewed ships go through the Python bodies, which stay in `host_loop.py` / `running_lights.py`.

- [ ] **Step 1: Write the failing tests.**
  - Differential scenes, bitwise, native against the oracle, frame by frame:
    - cloak, then decloak, then `InstantDecloak`, for the player and for an enemy;
    - running lights through a power-plant disable and destroy;
    - a cloak fade on a lit ship;
    - `DisableGlowAlphaMaps` toggled on, then off, for one ship and globally;
    - a dying ship.
  - The test asserts the native path ran: `counts()` has every ship native.
  - gtest, for `emitter_flicker`: fixed inputs → values recorded from the Python function.
- [ ] **Step 2: Run** the differential file and `ctest -R render_feed` (after `cmake --build build -j 6`). Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the differential, the gate tests, Task 1's tests, `tests/unit/test_running_lights*.py`, every cloak test file (`git grep -l -i cloak tests/unit`), and the tree guards. Run each both ways: as is, and with `DAUNTLESS_NATIVE_RENDER_FEED=0`. Expected: all pass both ways.
- [ ] **Step 5: Commit.** `feat(render-feed): cloak visibility and running-light levels from the mirror`.

### Task 5: Ship render feed native (item A)

**Files:**
- Modify: `render_feed.h/.cc`, `host_bindings.cc`, `native_combat.py` (`_REQUIRED_BINDINGS`), `native_render_feed.py`, `engine/host_loop.py`:
  - the per-ship body of `_sync_instance_transforms`;
  - `_emissive_scale_for`;
  - `_push_sim_source`, `_set_interp_mode`;
  - the realize and spawn writes to `session.emissive_scales`, `sim_sources`, `interp_modes` (≈ 1687, 6712, 6937, 8361).
- Modify: `render_feed_oracle.py`, `render_feed_diff.py`, the differential file.

**Interfaces:**
- Produces: `render_feed_ships(rows: list[tuple[int, int]], frames: dict, player_iid: int, player_interpolated: bool, hd_boost: float, model_scale: float) -> list[int]`. It applies the emissive scale, the sim source and the interpolation mode to the renderer directly, each only on a change against a native per-iid cache. It returns the iids it covered.
- Produces: `render_feed_forget(iid: int)`, called wherever Python dropped an iid from those dicts today, and on instance removal. A mirror-row unregister also forgets every iid of that handle.
- The glow controller update stays Python in this task (Task 6 moves it). The player's throttle notch and warp-glow envelope stay Python (spec §6 call 5).
- `ITEM_GETTERS["ships"]`: `GetScale`, `IsDying`, `IsDead`, plus any name `_emissive_scale_for` or `_view_offset` calls.

- [ ] **Step 1: Write the failing tests:**
  - differential scenes: `SetScale(3)` mid-run; a ship dying; `DisableGlowAlphaMaps` (emissive dark); a set change (the view offset); the player toggling interpolation (a cutscene, `GetAI`);
  - `test_reused_iid_pushes_first_frame`: a freed iid reused by a new ship gets its emissive scale and sim source pushed on its first frame;
  - `test_row_unregister_forgets_cache`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the differential, `git grep -l -E "_sync_instance_transforms|emissive_scale|sim_source|interp_mode" tests`, the gate tests and the tree guards, both ways. Expected: all pass.
- [ ] **Step 5: Commit.** `feat(render-feed): per-ship emissive, scale, sim source and interp mode from the mirror`.

### Task 6: Subsystem glow controller native (item B)

**Files:**
- Modify: `render_feed.h/.cc`, `host_bindings.cc`, `native_combat.py`, `native_render_feed.py`, `engine/appc/subsystem_glow.py` (`ShipGlowController` registers its regions natively; `update` becomes the Python fallback path), `engine/host_loop.py` (the glow update moves into the native per-ship call), `render_feed_oracle.py` (a frozen `ShipGlowController.update` and its helpers), the diff helper and the differential.

**Interfaces:**
- Region registration stays Python, at spawn. It walks SDK properties: SDK-forced input. It then calls `render_feed_glow_register(iid: int, regions: list[tuple[int, int, bool, bool]])`, where each region is `(region idx, subsystem handle, boost, warp)`.
- Produces: `render_feed_glow_update(rows, now: float, player_iid: int, player_throttle: float | None, player_warp: tuple[float, float] | None)`. It ports:
  - `commanded_impulse_frac` (`_speed_setpoint`, `_max_speed`);
  - `glow_state` (`_threshold_state`, plus every other input `IsDisabled` reads, such as `_radiation_out`; any field not yet in the mirror is mirrored in this task, and the report says which);
  - `_condition_frac`, `damage_flicker_secs`, `glow_edge`, `dim_and_flicker`, `eased_frac`, `warp_gain`;
  - the 20 Hz staggered poll (`_stagger_slot`) and the per-region state.

  It pushes `set_glow_region_dim` / `_impulse` / `_gain` on change, as the Python does.
- The dev forced preview (`dev_light_preview.forced_glow_state()` not None) sends every ship's glow down the Python path while it is active.
- `ITEM_GETTERS["glow"]`: every name the frozen update and its helpers call.

- [ ] **Step 1: Write the failing tests:**
  - differential scenes, for each region kind (impulse, warp, sensors):
    - healthy, then damaged (the condition drop starts a flicker; a second hit extends it), then disabled (power off, and separately the radiation outage), then destroyed;
    - throttle changes for the player and the AI;
    - a cross-system warp envelope on the player;
  - the AI stagger: the native poll lands on the same frames as the oracle's;
  - the Ship Property Viewer's `refresh_ship_glow` re-registration;
  - `test_forced_preview_runs_python`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the differential, `tests/unit/test_subsystem_glow*.py`, `git grep -l -E "glow_controller|refresh_ship_glow" tests`, and the tree guards, both ways. Expected: all pass.
- [ ] **Step 5: Commit.** `feat(render-feed): subsystem glow regions stepped natively`.

### Task 7: Emitter lights native (item E)

**Files:**
- Modify: `render_feed.h/.cc`, `host_bindings.cc`, `native_combat.py` (the emitter build inside `torpedo_feed`), `native_render_feed.py`, `engine/host_loop.py` (`_build_ship_emitter_cache` also pushes natively; `_build_emitter_light_render_data` becomes the Python fallback for flagged ships), the oracle, the diff helper and the differential.

**Interfaces:**
- Produces: `render_feed_emitters_set(iid: int, ship_handle: int, emitters: list[dict])` at spawn (the body-frame structs `_build_ship_emitter_cache` makes; their source is SDK hardpoint properties, SDK-forced input), and `render_feed_emitters_forget(iid)`.
- Produces: `render_feed_emitter_lights(camera_eye: tuple, now: float, player_iid: int, player_throttle, player_warp) -> list`. Returns entries in exactly the shape `_build_emitter_light_render_data` returns. Python appends the gated ships' entries and the explosion lights, then calls `set_dynamic_lights_budgeted` unchanged. Ports:
  - the camera-distance fade and cull;
  - `resolve_emitter_intensity`;
  - `_articulate_emitter_light` / `_part_pose_at`, through the published part poses;
  - the severed mask.
- `ITEM_GETTERS["emitters"]`: every name the Python body calls, including `GetWorldLocation`.

- [ ] **Step 1: Write the failing tests:** differential scenes:
  - a ship crossing the ≈ 86 GU cull edge;
  - an impulse emitter under throttle;
  - a disabled and a destroyed parent subsystem;
  - an emitter on an articulated part while the part moves;
  - the same part severed;
  - the player's warp envelope.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the differential, `git grep -l -E "emitter_light|light_emitters" tests`, and the tree guards, both ways. Expected: all pass.
- [ ] **Step 5: Commit.** `feat(render-feed): emitter lights built natively`.

### Task 8: Lockstep and docs

**Files:**
- Modify: the differential file (a `combat_stress` 64-ship lockstep over every item, as Stage 1's: it asserts the native counts, with no Python ships and no path changes), `CLAUDE.md` (one row "Native render feed": files, the switch, the gate, "the oracle changes with the native code", the counts line; ≤ 1,200 characters), the spec (drift only).
- [ ] **Step 1:** Add the lockstep test and run it. Expected: PASS, with the native counts asserted.
- [ ] **Step 2:** Add the CLAUDE.md row and run `tests/docs`. Expected: PASS.
- [ ] **Step 3: Commit.** `test(render-feed): combat_stress lockstep; docs`.

### Task 9 (NOT run by subagents; needs Mark): measure, live check, close

- [ ] Ask Mark before launching. Release capture of the SIG-230 scene, native on against `DAUNTLESS_NATIVE_RENDER_FEED=0`, on/off/off/on, recorded as a signal.
- [ ] Mark's live check, from spec §5's list.
- [ ] Close: delete the switch and any whole-loop Python. Keep the per-ship Python bodies (spec §6 call 7) and the oracles. Reset the counts per mission (Task 3 already does). Add the dropped-row half of the per-ship fallback to the Stage 3 exit criterion in the programme spec (§4 item 3), next to Stage 1's.
- [ ] Merge `ws/native-app-stage2-renderer` into `project/native-app-layer`, after Mark says so.
