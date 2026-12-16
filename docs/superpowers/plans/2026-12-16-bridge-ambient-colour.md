# Bridge ambient colour per status — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A colour per bridge status for the bridge's ambient light, set in the Bridge Editor's Bridge Settings, saved per bridge, applied in the normal game and in the reflection probes.

**Architecture:** Additive. The room light LEVEL keeps its existing float path untouched (`set_bridge_ambient_scale`, `set_bridge_probe_scales`). The colour rides a parallel RGB path (`set_bridge_ambient_tint`, `set_bridge_probe_tints`) that defaults to white, and the bridge pass multiplies both in. With no colour set the arithmetic is today's.

**Tech stack:** Python (`engine/bridge_editor`, `engine/ui`), C++ (`native/src/renderer`, `native/src/host`), CEF JS/CSS (`native/assets/ui-cef`).

**Spec:** `docs/superpowers/specs/2026-12-16-bridge-ambient-colour-design.md`

## Global constraints

- final ambient = game ambient × colour × room light level; a status with no colour is white `(1, 1, 1)`.
- Lighting file key `room_colour`: `{state: [r, g, b]}`, each 0-1, states from `lighting_doc.STATES`; format number stays 4; unknown state, wrong length, non-number or out-of-range value rejected.
- Comm sets and probe LAYERS take no tint. No fade of the direct ambient.
- Run only the focused test files named in each task. Never a whole suite or a gate. Build with `cmake --build build -j 6`, never a bare `-j`.
- No destructive git; stage with explicit paths; commit with `git commit -F <file>`.

## Review focus

1. A lighting file saved before this change (no `room_colour`) loads and renders exactly as before — Task 1 (doc) and Task 2 (white default) tests.
2. A colour on one status must not recapture the other four probes — Task 2 signature test.
3. Clearing the last colour removes the key, so the saved file returns to its old shape — Task 1.
4. The editor's status preview shows the previewed status's colour, not the player's — Task 3.
5. A malformed colour event from the page (`room-colour:red:abc`) must not raise or write the doc — Task 4.

---

### Task 1: lighting file and edits

**Files:** modify `engine/bridge_editor/lighting_doc.py`, `engine/bridge_editor/editing.py`; tests `tests/unit/test_bridge_lighting_doc.py`, `tests/unit/test_bridge_editing.py`.

**Produces:**
- `lighting_doc.room_colour(doc, state) -> Optional[tuple[float, float, float]]` — the bridge's own colour for `state`, else `None`.
- `editing.set_room_colour(doc, state, raw) -> bool` — `raw` is `"r,g,b"` text or a 3-sequence; clamps each to 0-1; returns False and leaves `doc` alone on a bad state or unparsable value.
- `editing.clear_room_colour(doc, state)` — removes the entry; removes the `room_colour` key when it empties.

- [ ] Tests: a doc with `room_colour: {"offline": [1, 0.1, 0.1]}` validates and `room_colour(doc, "offline") == (1.0, 0.1, 0.1)`; `room_colour(doc, "green") is None`; a doc without the key validates; each of `{"purple": [1,1,1]}`, `{"red": [1,1]}`, `{"red": [1,1,2]}`, `{"red": ["a",1,1]}`, `room_colour: []` raises the doc's validation error. Editing: set then read back; `set_room_colour(doc, "red", "abc")` returns False and adds no key; clear of the only entry removes the key.
- [ ] Run them, see them fail.
- [ ] Implement, following `room_light`'s code beside each.
- [ ] Run both files, pass. Commit.

### Task 2: renderer tint

**Files:** modify `native/src/renderer/include/renderer/{scene_settings.h,bridge_pass.h}`, `native/src/renderer/bridge_pass.cc`, `native/src/host/{host_bindings.cc,packet_checksum.h}`, `engine/renderer.py`, `engine/host_io.py`, `tests/conftest.py` (reset beside the probe-scales reset), `tests/unit/test_host_io_binding_manifest.py`, `tests/unit/test_offmain_ratchet.py`; tests `native/tests/renderer/bridge_probe_signature_test.cc`, `tests/host/test_bridge_editor_bindings.py`.

**Produces:**
- `BridgeSettings::alert_ambient_tint` (`glm::vec3{1}`) and `BridgeSettings::probe_tints` (`std::array<glm::vec3, kBridgeStates>`, all white); both in the packet checksum.
- `BridgePass::set_alert_ambient_tint(glm::vec3)`, `set_probe_tints(const std::array<glm::vec3, kBridgeStates>&)`, `probe_tint(int state)` (white outside the range).
- Main bridge ambient = `lighting.ambient × alert_ambient_scale_ × alert_ambient_tint_` (same condition as the scale); a base probe's ambient = `lighting.ambient × probe_scale(p) × probe_tint(p)`; a base probe's signature includes its own state's tint only.
- Bindings `_dauntless_host.set_bridge_ambient_tint(r, g, b)` and `set_bridge_probe_tints(tints)` (5 triples, else `ValueError`), reset to white wherever the scale and probe scales reset.
- `engine.renderer.set_bridge_ambient_tint(rgb)`, `engine.host_io.set_bridge_probe_tints(tints)` (same guards as their scale twins).

- [ ] C++ test: changing `probe_tints[3]` changes `probe_signature(3)` and leaves `probe_signature(0)` unchanged; default tints leave every signature equal to the pre-change value for the same inputs (compare two passes, one never touched).
- [ ] Python binding test: `set_bridge_probe_tints` with 4 entries raises `ValueError`; with 5 it is accepted; `set_bridge_ambient_tint(1, 0, 0)` is accepted.
- [ ] See them fail; implement; add the two binding names to the manifest and off-main ratchet lists beside their scale twins.
- [ ] Build `dauntless`, `_dauntless_host`, `renderer_tests`; run `renderer_tests --gtest_filter='BridgeProbe*'`, the binding test file, `tests/unit/test_host_io_binding_manifest.py`, `tests/unit/test_offmain_ratchet.py`. Commit.

### Task 3: runtime push

**Files:** modify `engine/bridge_lighting.py`, `engine/bridge_editor/runtime.py`, `engine/host_loop.py` (beside the `set_bridge_ambient_scale` push); tests `tests/unit/test_bridge_lighting.py`, `tests/unit/test_bridge_runtime.py`.

**Consumes:** Task 1's `room_colour`, Task 2's wrappers.

**Produces:**
- `BridgeRuntime.ambient_tint(level) -> Optional[tuple]` — the doc's colour for state `level`, `None` with no doc or no colour.
- `BridgeRuntime` pushes `set_bridge_probe_tints` whenever it pushes probe scales, only when changed, white for a status with no colour.
- `bridge_lighting.bridge_ambient_tint(player, preview=None, tint=None) -> tuple` — picks the state exactly as `bridge_ambient_scale` does (preview, else green with no player, else the player's state) and returns `tint(level)` or white.

- [ ] Tests: white with no `tint`; the preview state's colour wins over the player's; a state with no colour gives white. Runtime: a doc with an offline colour pushes five tints with only the offline slot coloured; applying the same doc twice pushes once; a doc with no colours pushes all white after a coloured one.
- [ ] Fail, implement, pass. Commit.

### Task 4: editor UI

**Files:** modify `engine/ui/bridge_emitters_panel.py`, `native/assets/ui-cef/js/bridge_emitters.js`, the bridge editor CSS beside `.be-settings-panel`; tests `tests/unit/test_bridge_emitters_panel.py`, `tests/ui/test_bridge_emitters_js.py`.

**Consumes:** Task 1's edits.

**Produces:**
- Each `room_light` payload row gains `"colour": [r, g, b]` (white when unset) and `"colour_source": "bridge" | "default"`.
- Events `bridge-emitters/room-colour:<state>:<r>,<g>,<b>` and `bridge-emitters/room-colour-clear:<state>`, one undo step each; a malformed one is ignored.
- Each status row shows a swatch filled with its colour; clicking it toggles a `ColourWheel` under the row (hue and saturation, as the material tint wheel uses it) that sends `room-colour` on change; a bridge-owned colour shows a clear button.

- [ ] Panel tests: payload carries colour and source; the two events edit the doc and undo restores it; `room-colour:red:abc` leaves the doc unchanged.
- [ ] JS test: the settings HTML for a row with a bridge colour contains its swatch colour and a `room-colour-clear:<state>` button; a default row has no clear button.
- [ ] Fail, implement, pass. Commit.
- [ ] Update the Bridge editor row of `CLAUDE.md` (room colour per state beside room light); run `tests/docs`. Commit.
