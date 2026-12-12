# Bridge Crew Hit Sway Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every player hit makes every visible officer sway a little toward the hit side, each differently; the big reaction clips play only on a per-officer roll.

**Architecture:** A native sway layer composed onto the spine, neck and head locals after `eval_channels`, beside the lip-sync jaw (`animation_update.cc`). Python (`engine/bridge_hit_reactions.py`) sends each officer one nudge per hit through a new binding and rolls the big clip from the presentation generator. Dials on `/ L O`.

**Tech Stack:** C++17 (renderer, scenegraph, pybind11 host bindings), GoogleTest, Python 3.11, pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-bridge-crew-hit-sway-design.md`

## Global Constraints

- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/bridge-chair-clip`, branch `fix/ebridge-hit-anim-pose`. Build: `cmake --build build -j 8` (never bare `-j`). Never `uv run --active`.
- Run ONLY the focused tests named in each task plus the cheap guards (`tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`). No gate, no whole-suite run.
- No destructive git (`checkout --`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`/`add .`). Stage explicit paths; commit with `git commit -F <file>`, message ending with the two trailer lines `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_0179sU68ipaJGh72TFVwK8Ak`.
- All rolls draw the presentation generator (`engine/appc/presentation_rng.py`), never a gameplay stream (`tests/unit/test_presentation_source_guard.py` lists `engine/bridge_hit_reactions.py`).
- Motion stays small: one lean and an ease back, no overshoot, total ≤ 8°.
- Asset-backed tests need `DAUNTLESS_GAME_DIR="/Users/mward/Documents/Star Trek Bridge Commander/game"`.

## Frames (verified 2026-12-12, so no task re-derives them)

- Officer instances draw with `OFFICER_TRANSFORM` = identity (`engine/host_loop.py:2130`): officer model space IS the bridge set's space.
- The bridge set is the ship body rotated 180° about Z: helm/tactical placements sit at bridge −Y of the captain (EB_stand_H_M y −48.5, EB_stand_C_M y +70.5; DB likewise −105 vs +56), and helm (conn, port side in TNG layout) is at +X. So a ship-body horizontal vector `(bx, by)` (X starboard, Y forward) is `(−bx, −by)` in the bridge set.
- The native clock for officer animation is `renderer::render_now()` (`host_bindings.cc`, used by every bind).

## Review Focus

- A burst of hits (phaser pulses several times a second): at most 2 nudges per officer, the total angle never past 8°, no runaway lean. Pinned in Task 1.
- A model without the biped spine bones (a comm-set prop, a non-officer instance): the sway is a no-op, no crash. Pinned in Task 1.
- A hit with no hit point, or one straight above/below the ship centre (horizontal component ≈ 0): no sway, no NaN, the big-clip roll still runs. Pinned in Task 3.
- A destroyed or unknown instance id passed to the binding: silent no-op. Pinned in Task 2.
- Light hits: never a big clip, whatever the dials say (chance 0 × any scale). Pinned in Task 3.

---

### Task 1: Native sway layer

**Files:**
- Create: `native/src/renderer/include/renderer/hit_sway.h`, `native/src/renderer/hit_sway.cc`
- Modify: `native/src/scenegraph/include/scenegraph/instance.h` (state beside the jaw fields, ~line 174), `native/src/scenegraph/include/scenegraph/world.h:54` + `native/src/scenegraph/src/world.cc:100` (setter beside `set_officer_jaw`), `native/src/renderer/animation_update.cc` (`pose_instance`), the renderer library source list in `native/src/renderer/CMakeLists.txt`
- Test: create `native/tests/renderer/hit_sway_test.cc`, add it to `native/tests/renderer/CMakeLists.txt` after `officer_jaw_test.cc`'s neighbours

**Interfaces:**
- Produces (scenegraph, `instance.h`):
  ```cpp
  struct HitSwayNudge { float dir_x = 0, dir_y = 0; float peak_rad = 0;
                        double start = 0; float rise_s = 0.15f; float settle_s = 1.0f; };
  std::array<HitSwayNudge, 2> hit_sway{};   // peak_rad == 0 => empty slot
  ```
- Produces (`World`): `void add_officer_hit_sway(InstanceId id, float dir_x, float dir_y, float peak_rad, double start, float rise_s, float settle_s);` — fills an empty or expired slot, else replaces the one with the earliest `start`; normalises `(dir_x, dir_y)`, ignores a zero vector.
- Produces (`renderer/hit_sway.h`):
  - `inline constexpr float kHitSwayMaxRad = 0.13963f;  // 8°`
  - bone shares: `"Bip01 Spine"` 0.30, `"Bip01 Spine1"` 0.25, `"Bip01 Spine2"` 0.20, `"Bip01 Neck"` 0.10, `"Bip01 Head"` 0.15
  - `float hit_sway_kick(float t, float rise_s, float settle_s);` — 0 for `t < 0` or `t >= settle_s`
  - `bool hit_sway_active(const scenegraph::Instance& inst, double now);`
  - `void apply_hit_sway(const assets::Model& model, std::vector<glm::mat4>& locals, const scenegraph::Instance& inst, double now);`

- [ ] **Step 1: Write the failing tests** in `hit_sway_test.cc` (synthetic skeleton, no assets: a chain `Bip01` → `Bip01 Spine` → `Bip01 Spine1` → `Bip01 Spine2` → `Bip01 Neck` → `Bip01 Head`, identity rotations, each translated (0,0,10) from its parent):
  - `HitSwayKick.PeaksAtRiseTime`: `hit_sway_kick(0.15f, 0.15f, 1.0f)` ≈ 1 (±1e-4); values at 0.05, 0.10, 0.20, 0.40 are all < it.
  - `HitSwayKick.ZeroBeforeStartAndAfterSettle`: `t = -0.01` → 0; `t = 1.0` and `1.5` with settle 1.0 → 0; `t = 0.99` → in [0, 0.05].
  - `HitSwayKick.NeverNegative`: sampled every 0.01 s over [0, 1.2] → all ≥ 0 (no overshoot).
  - `HitSway.LeansTowardTheNudgeDirection`: one nudge dir (1,0), peak 8°, start 0; at `now = 0.15` the Head's model-space position has x > 0.5 and z below its unswayed z; dir (0,1) gives y > 0.5 instead.
  - `HitSway.SpreadsOverTheFiveBones`: with the same nudge, each listed bone's local rotation differs from identity by its share × total angle (±0.01°); `Bip01` and any unlisted bone are unchanged; translations unchanged.
  - `HitSway.TotalIsClampedAndTwoNudgesAtMost`: three `add_officer_hit_sway` calls each peak 8°, same dir, same start → the summed lean at the peak is ≤ 8° (+1e-4), and the instance holds 2 nudges, the third having replaced the earliest.
  - `HitSway.NoSpineBonesIsANoOp`: a skeleton named `A`/`B` → `apply_hit_sway` leaves `locals` bit-identical.
  - `HitSway.SettledInstanceIsReposedWhileSwaying`: an instance with `anim.dirty = false`, a rest pose and a nudge at `start = 0`: `update_animations(world, lookup, 0.15)` changes `bone_palette`; at `now = 2.0` `hit_sway_active` is false and the palette returns to the unswayed one.

- [ ] **Step 2: Build and watch them fail**
  Run: `cmake --build build -j 8 --target renderer_tests` — expected: compile errors naming `hit_sway.h` / `add_officer_hit_sway`.

- [ ] **Step 3: Implement** `hit_sway.{h,cc}`, the `Instance` fields, `World::add_officer_hit_sway`, and the `pose_instance` hook: re-pose when `anim.dirty || jaw_active || hit_sway_active(inst, now)`, and after the jaw call `apply_hit_sway(*m, locals, inst, now)`. Kick shape and composition (not determined by the signatures):
  ```cpp
  // kick: rises to 1 at t = rise, eases out, tapered to exactly 0 at settle
  k = (t / rise) * exp(1 - t / rise) * (1 - smoothstep(0.75f * settle, settle, t));
  // compose: v = Σ dir_i * peak_i * kick(now - start_i); angle = min(|v|, kHitSwayMaxRad)
  // axis_model = normalize(cross({0,0,1}, {v.x, v.y, 0}))  (leans TOWARD v)
  // parent world rotations Rp from the UNMODIFIED locals (root to leaf);
  // for each listed bone: local.rot = angleAxis(angle * share, inverse(Rp) * axis_model) * local.rot,
  // translation kept.
  ```

- [ ] **Step 4: Run them**
  Run: `cmake --build build -j 8 --target renderer_tests && ./build/native/tests/renderer/renderer_tests --gtest_filter='HitSway*:OfficerJaw*:AnimationUpdate*:BonePalette*'`
  Expected: all pass.

- [ ] **Step 5: Commit** the five native files, the two CMakeLists and the test (`feat(renderer): officer hit sway layer`).

### Task 2: Host binding and renderer wrapper

**Files:**
- Modify: `native/src/host/host_bindings.cc` (beside `set_officer_jaw`, ~line 4089), `engine/renderer.py` (wrapper beside `set_officer_jaw` ~line 1420; add the name to the soft-guarded name set at ~line 139)
- Test: create `tests/unit/test_officer_hit_sway_binding.py`

**Interfaces:**
- Consumes: `World::add_officer_hit_sway` (Task 1).
- Produces: `_dauntless_host.add_officer_hit_sway(id, dir_x, dir_y, peak_deg, delay_s, rise_s, settle_s)` — converts degrees to radians, `start = renderer::render_now() + delay_s`, no-op for an unknown id. `engine.renderer.add_officer_hit_sway(iid, dir_x, dir_y, peak_deg, delay_s, rise_s, settle_s) -> None`, `hasattr`-guarded like `set_officer_jaw`.

- [ ] **Step 1: Write the failing tests**
  - `test_binding_exists_and_ignores_unknown_id`: `_dauntless_host.add_officer_hit_sway(987654, 1.0, 0.0, 3.0, 0.0, 0.15, 1.0)` returns `None` without raising.
  - `test_renderer_wrapper_forwards`: monkeypatch `engine.renderer._h` with a stub recording calls; `engine.renderer.add_officer_hit_sway(7, 1, 0, 3, 0.1, 0.15, 1.0)` records exactly `(7, 1.0, 0.0, 3.0, 0.1, 0.15, 1.0)` as floats after the id.
- [ ] **Step 2:** Run `uv run pytest -q tests/unit/test_officer_hit_sway_binding.py` — expected: FAIL (`AttributeError`).
- [ ] **Step 3: Implement** the binding and the wrapper.
- [ ] **Step 4:** `cmake --build build -j 8 && uv run pytest -q tests/unit/test_officer_hit_sway_binding.py` — expected: PASS. Also run whatever test pins `engine/renderer.py`'s binding name sets (`grep -rln "_OPTIONAL_BINDINGS" tests`) and make it pass.
- [ ] **Step 5: Commit** (`feat(host): add_officer_hit_sway binding`).

### Task 3: Python — one shared lean per hit, big clips on a roll

**Files:**
- Modify: `engine/bridge_hit_reactions.py`
- Create: `engine/bridge_hit_sway_dials.py` (dials module, pattern of `engine/appc/running_light_dials.py`; `register()` is wired in Task 4)
- Test: `tests/unit/test_bridge_hit_reactions.py`

**Interfaces:**
- Consumes: `engine.renderer.add_officer_hit_sway` (Task 2); `resolve_reaction`, `select_reaction` (existing).
- Produces:
  - `engine/bridge_hit_sway_dials.py`: `DEFAULTS = {"sway_scale": 1.0, "rise_s": 0.15, "settle_s": 1.0, "big_chance_scale": 1.0}`, `DIAL_ORDER`, `reset()`, `current() -> dict`, `register()` (group name `"crew sway"`); steps 0.1 / 0.01 / 0.05 / 0.1, minimums 0.0 / 0.05 / 0.3 / 0.0.
  - `hit_lean_direction(ship, hit_point) -> tuple[float, float] | None` — the hit's horizontal direction from the ship centre in the ship body (`GetCol(0)` right, `GetCol(1)` forward), normalised, mapped to the bridge set `(−bx, −by)`; `None` with no hit point or a horizontal length < 1e-6.
  - `reaction_band(verb) -> str` — `"React"` for `ReactLeft`/`ReactRight`, else the verb.
  - Module tables: `_SWAY_PEAK_DEG = {"React": 1.5, "Hit": 3.0, "HitHard": 5.0, "Fly": 6.0}`, `_BIG_CHANCE = {"React": 0.0, "Hit": 0.10, "HitHard": 0.25, "Fly": 0.40}`, `_BIG_COOLDOWN_S = 8.0`.
  - `HitReactionHandler(controller, get_player, get_characters, anim_mgr, renderer=None, now=time.monotonic, rng=None, big_chance=None)` — `rng` defaults to `engine.appc.presentation_rng` (needs `.random()` and `.uniform(a, b)`); `big_chance` overrides `_BIG_CHANCE` (tests).

- [ ] **Step 1: Write the failing tests** (a `_Renderer` stub recording `add_officer_hit_sway` calls; a stub `rng` with fixed `random()` / `uniform()` returns; a fake clock):
  - `test_hit_lean_direction_maps_into_the_bridge_frame`: ship at origin with right = +X, forward = +Y; hit (10,0,0) → (−1, 0); hit (0,10,0) → (0, −1); hit (0,0,10) → None; hit point None → None.
  - `test_every_officer_gets_one_nudge_in_one_shared_direction`: three visible officers, one hit → three calls, identical `(dir_x, dir_y)`, each to that officer's `_render_instance`; a hidden officer and one without `_render_instance` get none.
  - `test_nudge_numbers_follow_band_and_dials`: rng `uniform` returning the low end → peak = 0.6 × band peak, delay 0.0, settle 0.8; high end → 1.3 × peak, 0.15, 1.2; `rise_s` = the dial; `sway_scale` 0 → no call.
  - `test_light_hits_never_play_a_big_clip`: rng `random()` → 0.0, `big_chance_scale` 10 → no `SetCurrentAnimation`, no `ClearExtraAnimations`.
  - `test_big_clip_plays_on_a_winning_roll_only`: Hit band, `random()` 0.05 → clip enqueued; 0.5 → not (chance 0.10).
  - `test_big_clip_cooldown_is_per_officer`: two heavy hits 2 s apart with winning rolls → one clip; a third at +8.5 s → a second clip; a second officer is not blocked by the first's cooldown.
  - `test_no_direction_still_rolls_the_big_clip`: hit point None → no sway call, a winning roll still enqueues.
  - Existing resolution tests (`test_handler_submits_directional_reaction`, the posture and fallback tests, …): construct the handler with `big_chance={"React": 1, "Hit": 1, "HitHard": 1, "Fly": 1}` and an rng whose `random()` returns 0.0, so they keep testing which clip plays.
- [ ] **Step 2:** `uv run pytest -q tests/unit/test_bridge_hit_reactions.py` — expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Per hit: `verb = select_reaction(...)`, `band = reaction_band(verb)`, `lean = hit_lean_direction(...)`, `dials = bridge_hit_sway_dials.current()`. Per visible officer with a `_render_instance`: (1) if `lean` and `dials["sway_scale"] > 0` → `renderer.add_officer_hit_sway(iid, *lean, peak, delay, dials["rise_s"], settle)` with `peak = _SWAY_PEAK_DEG[band] × sway_scale × uniform(0.6, 1.3)`, `delay = uniform(0.0, 0.15)`, `settle = dials["settle_s"] + uniform(-0.2, 0.2)`; (2) if `rng.random() < chance[band] × big_chance_scale` and `now() − last_big[name] ≥ _BIG_COOLDOWN_S` → today's resolve / `ClearExtraAnimations` / `IsGoingToAnimate` / `SetCurrentAnimation` path, stamping `last_big[name]` only when a clip was enqueued. Keyed by `ch.GetName()`. Draws happen inside `presentation_rng.scope()` only where SDK code runs (the builder already does that); the handler's own draws go through `rng`. Update the module docstring: sway every hit, big clip on a roll (OUR design).
- [ ] **Step 4:** `uv run pytest -q tests/unit/test_bridge_hit_reactions.py tests/unit/test_presentation_source_guard.py` — expected: PASS.
- [ ] **Step 5: Commit** (`feat(bridge): crew sway on every hit, big reactions on a roll`).

### Task 4: Wire it in the host, check it end to end

**Files:**
- Modify: `engine/host_loop.py` — pass `renderer=r` (the renderer facade in that scope; confirm the name) to `HitReactionHandler(...)` at ~line 11906; call `bridge_hit_sway_dials.register()` where `running_light_dials` registers its group (~line 12116); call `bridge_hit_sway_dials.reset()` in `reset_mission_state` only if the other dial modules reset there (follow `running_light_dials`).
- Test: `tests/integration/test_quickbattle_end_frees_battle.py` (must stay green), plus a new `tests/integration/test_bridge_hit_sway_e2e.py`

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the failing test** `test_bridge_hit_sway_e2e.py::test_quick_battle_officers_sway_on_a_hit` (use the `world` fixture from `tests/integration/test_quickbattle_setup_e2e.py`, as `test_quickbattle_end_frees_battle.py` does): start a battle, set `_render_instance` on the bridge officers, build `HitReactionHandler` with a recording renderer stub, fire one starboard hit (damage 30) → one `add_officer_hit_sway` per officer, all with direction (−1, 0).
- [ ] **Step 2:** run it — FAIL only if Task 3 is missing pieces; otherwise it passes at once, which is fine for an integration check (note it in the report).
- [ ] **Step 3: Implement** the two host wiring lines.
- [ ] **Step 4:** `DAUNTLESS_GAME_DIR=… uv run pytest -q tests/integration/test_bridge_hit_sway_e2e.py tests/integration/test_quickbattle_end_frees_battle.py` plus the cheap guards — expected: PASS. `cmake --build build -j 8` so `build/dauntless` is current.
- [ ] **Step 5: Commit** (`feat(bridge): wire crew hit sway into the host`). Then hand Mark the launch command: `cd /Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/bridge-chair-clip && ./build/dauntless --developer`; dials: Developer Options → Diagnostics → Dial keys → "crew sway".
