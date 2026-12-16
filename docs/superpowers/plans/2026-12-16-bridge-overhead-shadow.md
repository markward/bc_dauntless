# Bridge overhead shadow — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the overhead shadow spike (already on this branch as commit `d5b49f232`) into production code: built once per bridge, tuned from one header, controllable per bridge and per object from the Bridge Editor, and tested.

**Architecture:** The spike's rendering is kept as it looks. `BridgePass` owns three top-down depth maps and rebuilds them only when a signature of their inputs changes. `BridgeAoPass` samples the shadow map and writes the term to the AO target's alpha; `bridge.frag` applies it. Two new lighting-file keys (`shadow`, `no_shadow`) travel from the Bridge Editor through `BridgeRuntime` and one new binding to the pass.

**Tech stack:** C++ / GLSL (`native/src/renderer`, `native/src/host`), Python (`engine/bridge_editor`, `engine/ui`), CEF JS/CSS (`native/assets/ui-cef`).

**Spec:** `docs/superpowers/specs/2026-12-16-bridge-overhead-shadow-design.md`

## Global constraints

- The look does not change: strength 1.0, spread 0.6, post share 0.5, bias 0.75, head clearance 1.6, map size 1024, ceiling margin 0.02 × range, clearance fallback range / 3 (used when clearance is not within 0.05..0.9 × range), AO strength 1.26 in both twins (`bridge_lighting_tuning.h`, `engine/bridge_ao_dials.py`). Do not retune anything.
- Lighting file: top level `shadow` is a number 0..2 (absent = 1.0); object key `no_shadow` may only be `true`. Format number stays 4.
- Main view only, only where AO runs. Skinned models and alpha-blended materials never cast.
- The bridge pass's texture units 8, 11, 12, 13 are reserved by a renderer test; the shadow map binds on unit 2 of the AO pass only.
- GL only on the render thread: a binding reaches the pass through `render_post`, as `set_bridge_material_overrides` does.
- Run only the focused test files named in each task. Never a whole suite or a gate. Build with `cmake --build build -j 6`, never a bare `-j`. Renderer tests: `./build/native/tests/renderer_tests --gtest_filter='<Suite>*'` from the project root (find the binary's real path with `find build -name renderer_tests` if that one is absent).
- No destructive git (`checkout --`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`). The worktree holds other uncommitted work (DBridge mesh fix, lighting files, chair textures, staged texture deletions, `normal_gen.cc`, `triangulate.py`): never stage or touch it. Stage with explicit paths and commit with `git commit -F <file> -- <paths>`, so the staged deletions stay out of your commit.
- Never spell `game` or `sdk` as a path segment. Never launch the game.

## Review focus

1. A bridge whose model has no CPU geometry (box of ±1e5 around the eye) must get no shadow, not a garbage map — Task 2.
2. The maps must not be rebuilt on a timer: 120 frames of an unchanged room is one build — Task 2.
3. A slab at ceiling height must not darken the floor (the spike's first bug) — Task 2.
4. A lighting file saved before this change loads and renders at strength 1.0 with nothing excluded; clearing the strength or unticking the last object returns the file to its old shape — Task 4.
5. A stale or out-of-range excluded mesh index, a stale instance id, or a non-finite strength must not raise or corrupt the map — Task 3.

---

### Task 1: tuning header, pure helpers, scaffolding out

**Files:** create `native/src/renderer/include/renderer/bridge_sky_shadow.h`, `native/tests/renderer/bridge_sky_shadow_test.cc` (register it where `bridge_ao_test.cc` is registered); modify `native/src/renderer/include/renderer/{bridge_lighting_tuning.h,bridge_pass.h,bridge_ao_pass.h}`, `native/src/renderer/bridge_pass.cc`.

**Interfaces — produces:**
- In `kBridgeLighting`: `sky_shadow_strength = 1.0f`, `sky_shadow_spread = 0.6f`, `sky_shadow_post_share = 0.5f`, `sky_shadow_bias = 0.75f`, `sky_shadow_clearance = 1.6f`, `sky_shadow_ceiling_margin = 0.02f`, `int sky_shadow_map_size = 1024`.
- `bridge_sky_shadow.h`, namespace `renderer`, header-only, no GL:
  - `glm::mat4 sky_top_down(glm::vec3 box_min, glm::vec3 box_max, bool up)` — the spike's `top_down` lambda, including its 1-unit padding below and above the box and the `max(half, 1)` guard.
  - `float sky_head_clearance(float eye_z, float floor_z, float range, float cut)` — `cut × (eye_z − floor_z)`, else `range / 3` outside 0.05..0.9 × range or when not finite.
  - `bool sky_box_usable(glm::vec3 box_min, glm::vec3 box_max)` — false when any extent is ≥ 1e4 or not positive/finite.

- [ ] **Step 1: failing tests** in `bridge_sky_shadow_test.cc`, suite `BridgeSkyShadow`:
  - `TopDownMapsTheBoxToClipSpace`: box (−10,−20,0)..(30,20,100); down matrix sends (−10,−20,z) to x,y = (−1,−1) and (30,20,z) to (1,1); z = 101 (top + 1) → NDC z −1, z = −1 → +1; the up matrix sends z = −1 → −1 and z = 101 → +1. Tolerance 1e-5.
  - `ClearanceIsCutTimesEyeHeight`: `sky_head_clearance(50, 0, 160, 1.6f) == 80`.
  - `ClearanceFallsBackToAThirdOfTheRoom`: eye below floor, eye 0.01 above floor, a result above 0.9 × range, and NaN each give `range / 3`.
  - `HugeOrEmptyBoxIsUnusable`: ±1e5 box false; zero-height box false; the box above true.
  - `TuningIsMarksPick`: the seven constants above, and `kBridgeLighting.ao_strength == 1.26f`.
- [ ] **Step 2:** build `renderer_tests`, run `--gtest_filter='BridgeSkyShadow*'`, see them fail to compile or fail.
- [ ] **Step 3:** add the constants and the header; make `update_sky_shadow` use them (`sky_params_` initialised from the header, `sky_cut_` removed); delete `sky_env_read_`, both `getenv` blocks, the PGM dump and the `[sky-shadow]` print; drop `#include <cstdlib>` if nothing else needs it; replace every "SPIKE" / "throwaway" comment in the ten carried-over files with a plain description citing the spec. `grep -rn "SPIKE\|DAUNTLESS_SKY_SHADOW" native engine` must print nothing.
- [ ] **Step 4:** build `renderer_tests` and `dauntless`; run `--gtest_filter='BridgeSkyShadow*:BridgeAo*'`: all pass.
- [ ] **Step 5:** commit.

### Task 2: build once, render tests, the two shaky tests

**Files:** modify `native/src/renderer/include/renderer/bridge_pass.h`, `native/src/renderer/bridge_pass.cc`, `native/src/host/host_bindings.cc` (reload hook); tests in `native/tests/renderer/bridge_sky_shadow_test.cc` (GL fixture, modelled on `BridgeAoFrame` in `bridge_ao_test.cc` and `bridge_test_room.h`); possibly `native/tests/renderer/` the file holding `BridgeSpotProjectionFrame`.

**Interfaces — produces (public on `BridgePass`):**
- `void invalidate_sky_shadow()` — the next AO frame rebuilds.
- `int sky_shadow_builds() const` — count of map builds, for tests.
- `bool sky_shadow_valid() const`.

Rebuild rule: `update_sky_shadow` computes a signature from the bridge model handle, that instance's world matrix, `box_min_`, `box_max_`, `probe_origin_` and (Task 3) the excluded set; it builds only when the signature differs from the last built one or `invalidate_sky_shadow()` was called. `sky_age_` and the 30-frame rule go. When `sky_box_usable` is false it deletes nothing, sets `sky_valid_ = false` and builds nothing. `reload_bridge_model` calls `invalidate_sky_shadow()` on the render thread beside whatever it already does for the pass.

- [ ] **Step 1: failing GL tests**, suite `BridgeSkyShadowFrame`, room = a 400×400 floor at z 0, a 60×60×40 box standing on it, a 400×400 ceiling slab at z 200 facing down, eye at z 50, camera looking at the floor beside the box, AO on at Medium, ambient only, model built WITH CPU data so the box is real:
  - `ABoxDarkensTheFloorBesideIt`: mean luminance of a floor patch 10 units from the box's side is lower than the same patch with debug view `SkyShadowOff`, by at least 5%.
  - `OpenFloorIsNotDarkenedByTheCeiling`: a floor patch 150 units from the box differs by under 1% between default and `SkyShadowOff`.
  - `BuiltOnceOverManyFrames`: 120 renders → `sky_shadow_builds() == 1`.
  - `MovingTheRoomRebuilds`: change the instance's world translation → builds becomes 2. `invalidate_sky_shadow()` → 3.
  - `NoCpuGeometryMeansNoShadow`: the same room without CPU data → `sky_shadow_valid()` false, builds 0, and the near-box patch matches `SkyShadowOff` exactly.
- [ ] **Step 2:** run, see them fail.
- [ ] **Step 3:** implement the rule above.
- [ ] **Step 4:** run `--gtest_filter='BridgeSkyShadow*:BridgeAo*'`: pass.
- [ ] **Step 5: the two shaky tests.** Run `--gtest_filter='BridgeSpotProjectionFrame.TheProjectionUnitsDoNotLeak'` and `--gtest_filter='BridgeSpotProjectionFrame.ExtremeConesAndFramesStayFinite'` each alone, 5 times. For any failure, find the root cause before changing anything (in the spike the second read a 9×9 pixel block around a projected point with no bounds check; unproven). To learn whether a failure predates this branch, build a temporary worktree of commit `1f6c6ecf7` outside this one rather than switching branches here. Fix the cause — in the pass if the shadow leaks GL state (bound texture, FBO, viewport, depth func, cull, draw buffer: `update_sky_shadow` must restore every one it changes), in the test only if the test itself reads out of bounds. Report what the cause was. If it cannot be found, report BLOCKED with the evidence.
- [ ] **Step 6:** run `--gtest_filter='Bridge*'` once, whole: no failure, no crash.
- [ ] **Step 7:** commit.

### Task 3: strength and exclusions in the renderer

**Files:** modify `native/src/renderer/include/renderer/bridge_pass.h`, `native/src/renderer/bridge_pass.cc`, `native/src/host/host_bindings.cc`, `engine/host_io.py`, `engine/renderer.py` if bridge setters are mirrored there, `tests/conftest.py` (reset beside the material-overrides / probe-tints reset), `tests/unit/test_host_io_binding_manifest.py`, `tests/unit/test_offmain_ratchet.py`; tests `native/tests/renderer/bridge_sky_shadow_test.cc`, `tests/host/test_bridge_editor_bindings.py`.

**Interfaces — produces:**
- `void BridgePass::set_sky_shadow(std::uint32_t model_handle, float strength, std::vector<int> excluded_meshes)`; `void BridgePass::clear_sky_shadow()` (strength back to the header default, no exclusions). Strength is clamped to 0..2; a non-finite strength is ignored (keeps the previous). Excluded indices are sorted, de-duplicated, and apply only to the model with that handle; an index outside the model's mesh list is ignored at draw. The excluded set is part of the Task 2 signature. Strength multiplies in `bridge.frag` only (it replaces `sky_params_.x`) and never triggers a rebuild; strength 0 sets `u_sky_on` to 0.
- Binding `_dauntless_host.set_bridge_shadow(instance_id, strength, excluded)` and `host_io.set_bridge_shadow(instance_id, strength, excluded) -> None`: `None` or a stale id clears; never raises; same shape and guards as `set_bridge_material_overrides`.

- [ ] **Step 1: failing tests.** GL, in `BridgeSkyShadowFrame`: `StrengthZeroMatchesOff` (near-box patch equal to `SkyShadowOff`, builds unchanged); `StrengthScalesTheDarkening` (2.0 darker than 1.0); `AnExcludedMeshCastsNothing` (exclude the box's mesh index: near-box patch within 1% of `SkyShadowOff`, builds +1); `OutOfRangeIndexIsIgnored` (exclude index 999: same image as none excluded); `NonFiniteStrengthIsIgnored`. Python, in `tests/host/test_bridge_editor_bindings.py`: the binding accepts `(None, 1.0, [])`, a stale id, and a real instance without raising; the manifest and ratchet tests list it.
- [ ] **Step 2:** run, fail.
- [ ] **Step 3:** implement.
- [ ] **Step 4:** run `--gtest_filter='BridgeSkyShadow*'` and `uv run pytest tests/host/test_bridge_editor_bindings.py tests/unit/test_host_io_binding_manifest.py tests/unit/test_offmain_ratchet.py -q`. (`test_offmain_ratchet.py::test_every_binding_is_in_refuses_or_allowlist` already fails on this branch for `nif_block_count`; that one name is not yours to fix, but `set_bridge_shadow` must not be added to its complaint.)
- [ ] **Step 5:** commit.

### Task 4: lighting file and edits

**Files:** modify `engine/bridge_editor/lighting_doc.py`, `engine/bridge_editor/editing.py`; tests `tests/unit/test_bridge_lighting_doc.py`, `tests/unit/test_bridge_editing.py`.

**Interfaces — produces:**
- `lighting_doc.DEFAULT_SHADOW = 1.0`; `lighting_doc.shadow_strength(doc) -> float`; `lighting_doc.shadow_excluded(doc, matched) -> list[int]` (sorted mesh indices of objects with `no_shadow` whose key is in `matched`, the object-key → mesh-index map `BridgeRuntime` holds).
- `validate`: top-level `shadow` allowed, `_num` 0..2, bools rejected; object key `no_shadow` allowed, must be exactly `True`.
- `editing.set_shadow_strength(doc, raw) -> bool` (parses like `set_room_light`; a value equal to the default removes the key), `editing.clear_shadow_strength(doc)`, `editing.set_no_shadow(doc, block, name, on)` (creates the object entry as `add_light` does; turning it off removes the key and prunes an entry left with nothing, via `_prune`).

- [ ] **Step 1: failing tests:** a doc without either key validates and gives 1.0 / `[]`; `shadow: 0`, `0.5`, `2` valid; `-0.1`, `2.1`, `"1"`, `true` rejected; `no_shadow: false` and `no_shadow: 1` rejected; `shadow_excluded` skips an unmatched object and sorts; `set_shadow_strength(doc, "1")` and `clear_shadow_strength` leave no `shadow` key; `set_shadow_strength(doc, "abc")` returns False and leaves the doc unchanged; `set_no_shadow` on then off returns the doc to deep-equal its start, and keeps an entry that still has a material or lights.
- [ ] **Step 2:** `uv run pytest tests/unit/test_bridge_lighting_doc.py tests/unit/test_bridge_editing.py -q`: the new ones fail.
- [ ] **Step 3:** implement.
- [ ] **Step 4:** same command: pass.
- [ ] **Step 5:** commit.

### Task 5: runtime push

**Files:** modify `engine/bridge_editor/runtime.py`; test `tests/unit/test_bridge_runtime.py`.

**Interfaces — consumes:** `host_io.set_bridge_shadow` (Task 3), `ld.shadow_strength`, `ld.shadow_excluded` (Task 4).

`push()` calls `self._io.set_bridge_shadow(self._iid, ld.shadow_strength(doc), ld.shadow_excluded(doc, self._matched))` inside its existing guard, only when the pair differs from the last one pushed for this attach; `_clear_io()` calls `set_bridge_shadow(None, ld.DEFAULT_SHADOW, [])` and forgets the last pair.

- [ ] **Step 1: failing tests** with the file's fake io: attach with a plain doc pushes `(iid, 1.0, [])` once; a second `push` of the same doc pushes nothing more; a doc with `shadow: 0.5` and one `no_shadow` object pushes `(iid, 0.5, [<its mesh index>])`; detach / `_clear_io` pushes `(None, 1.0, [])`; a fake io whose `set_bridge_shadow` raises does not raise out of `push`.
- [ ] **Step 2–4:** `uv run pytest tests/unit/test_bridge_runtime.py -q`: fail, implement, pass.
- [ ] **Step 5:** commit.

### Task 6: editor UI

**Files:** modify `engine/ui/bridge_emitters_panel.py`, `native/assets/ui-cef/js/bridge_emitters.js`, the bridge editor CSS beside `.be-settings-panel`; tests `tests/unit/test_bridge_emitters_panel.py`, `tests/ui/test_bridge_emitters_js.py`.

**Behaviour:**
- Bridge Settings, under the room light rows: one row "Overhead shadow" with a number field (0–2, step 0.1) showing `ld.shadow_strength(doc)` and a reset button shown only when the doc sets `shadow`. Events `bridge-emitters/shadow:<value>` and `bridge-emitters/shadow-clear`.
- Object tab, for the selected object: a tick box "Casts no shadow". Event `bridge-emitters/no-shadow:<0|1>`.
- Each is one undo step through the panel's `_edit`, like the room colour; the payload carries `shadow`, `shadow_set` and the selected object's `no_shadow`. The field follows the panel contract (commit on `change`; keyboard capture is automatic).

- [ ] **Step 1: failing tests:** panel — each event edits the doc as Task 4 defines, pushes through the runtime, is one undo step, and `shadow:abc`, `shadow:9`, `no-shadow:x`, and `no-shadow:1` with nothing selected neither raise nor change the doc; payload fields present and correct. JS — the row and tick box render from the payload, and fire the events above.
- [ ] **Step 2–4:** `uv run pytest tests/unit/test_bridge_emitters_panel.py tests/ui/test_bridge_emitters_js.py -q`: fail, implement, pass.
- [ ] **Step 5:** commit.

### Task 7: docs

**Files:** modify `CLAUDE.md` (the "Bridge lighting baseline" and "Bridge editor" rows: one clause each — the overhead shadow, its files, debug views 12–13, the two lighting-file keys, "not live-verified until Mark's check"; keep each row one paragraph), `engine/ui/developer_options_panel.py` only if a label still says spike.

- [ ] **Step 1:** edit; run `uv run pytest tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -q`: pass.
- [ ] **Step 2:** commit.

---

## After the tasks (with Mark, not a subagent)

- Frame-profiler A/B on the bridge: default against debug view 13, on `./build/dauntless`.
- Mark's look at the DBridge and the EBridge (AO 1.26 is global), and at the two editor controls.
