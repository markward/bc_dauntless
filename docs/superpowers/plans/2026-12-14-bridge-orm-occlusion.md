# Bridge ORM Occlusion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The bridge reads the red (occlusion) channel of `<stem>_orm.tga` maps and darkens diffuse and probe reflections by it, with one strength dial.

**Architecture:** One new float, `map_occlusion`, on `renderer::BridgeAoTuning`, sent to `bridge.frag` as `u_ao_map`. The shader computes `occ = mix(1, orm.r, u_ao_map)` in its PBR paths and multiplies it into the post-ceiling diffuse and into the specular-occlusion input. The dial rides the existing "bridge ao" dial group and its one binding.

**Tech Stack:** GLSL 4.1 (`bridge.frag`), C++ renderer + gtest (`renderer_tests`), pybind11 binding, Python dial module + pytest.

**Spec:** `docs/superpowers/specs/2026-12-14-bridge-orm-occlusion-design.md`

## Global Constraints

- With `map_occlusion` 0, every surface draws exactly as before this branch.
- A surface with no `_orm` map, or with red 255, draws exactly as before at any dial value.
- Emission is never multiplied by the map.
- No new sampler, texture or file. `u_orm_map` stays on unit 5.
- Comm sets and the legacy (`u_pbr == 0`) path do not read the map.
- `map_occlusion` is the LAST field of `BridgeAoTuning` and the LAST argument of `set_bridge_ao_tuning` (the binding brace-initialises the struct in field order).
- Build with `cmake --build build -j 6 --target <target>`; never a bare `-j`. Never run a whole pytest suite or either gate: only the focused files named in each task.
- Shared checkout rules: no `git checkout --`, `git restore`, `git stash`, `git reset --hard`, `git clean`, `git add -A` or `git add .`; stage with explicit paths. Commit with `git commit -F <file>`.

## Review Focus

- A material WITH an `_orm` map on a UV-less mesh: the read must be harmless (no NaN, no black); pinned in Task 1.
- Dial at 0 with a red-0 map: identical to red 255 (the anti-goal); pinned in Task 1.
- The probe capture path is a separate branch of the shader with its own ceiling line: the map must apply there after the ceiling too, or a reflected chair disagrees with the chair itself; pinned in Task 1.
- "AO Only" debug view on the legacy path (`u_pbr == 0`) must not read the map; covered by reading `occ` only inside `u_pbr != 0`. No test: the legacy path binds no `_orm` map.
- A stale dial set pushed from Python without the new key would raise in `set_bridge_ao_tuning(**d)`; `DIAL_ORDER` is derived from `DEFAULTS`, and Task 2's signature test pins the two together.

---

### Task 1: The shader reads occlusion; `BridgeAoTuning::map_occlusion`

**Files:**
- Modify: `native/src/renderer/include/renderer/bridge_ao_pass.h` (`BridgeAoTuning`)
- Modify: `native/src/renderer/bridge_pass.cc` (beside `s.set_float("u_ao_final", ...)`, about line 485)
- Modify: `native/src/renderer/shaders/bridge.frag`
- Test: `native/tests/renderer/bridge_pbr_frame_test.cc`, `native/tests/renderer/bridge_ao_test.cc`

**Interfaces:**
- Produces: `float renderer::BridgeAoTuning::map_occlusion = 1.0f;` (last field). Uniform `uniform float u_ao_map;` in `bridge.frag`, set on every use of the bridge program from `ao_.tuning().map_occlusion`.

- [ ] **Step 1: Write the failing tests** in `bridge_pbr_frame_test.cc`. Replace `OrmOcclusionChannelIsNotRead` and rewrite the red half of `ProbeCaptureReadsMetalnessFromBlueAndIgnoresRed` (rename it `ProbeCaptureReadsMetalnessFromBlueAndOcclusionFromRed`). Use the fixture's existing helpers (`set_base`, `set_map`, `set_map_on`, `render_floor`, `use_red_wall_corner`, `set_floor_override`, `pass->set_ao_tuning`). New tests and their assertions:

```cpp
// Red darkens the floor's diffuse; the dial at 0 switches it off exactly.
TEST_F(BridgePbrFrame, OrmOcclusionDarkensDiffuse) {
    set_base({0.6f, 0.6f, 0.6f, 1.0f});
    set_map(assets::Material::StageSlot::Orm, {1.0f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 open = render_floor();
    set_map(assets::Material::StageSlot::Orm, {0.5f, 1.0f, 0.0f, 1.0f});
    const glm::vec3 half = render_floor();
    EXPECT_GT(open.r, 0.1f);
    // Applied after the ceiling, in display space: about half.
    EXPECT_NEAR(half.r, open.r * 0.5f, 0.03f);
    renderer::BridgeAoTuning off;
    off.map_occlusion = 0.0f;
    pass->set_ao_tuning(off);
    const glm::vec3 dial0 = render_floor();
    for (int i = 0; i < 3; ++i) EXPECT_EQ(dial0[i], open[i]) << i;
}

// Red at 1 (255) is today's picture at any dial value.
TEST_F(BridgePbrFrame, OrmOcclusionAtFullRedChangesNothing) { /* red 1.0 map:
    frame at map_occlusion 1 == frame at map_occlusion 0, channel-exact */ }

// A half-strength dial lands halfway: mix(1, red, dial).
TEST_F(BridgePbrFrame, OrmOcclusionDialScalesTheMap) { /* red 0.0 map,
    map_occlusion 0.5: floor.r within 0.03 of 0.5 x the red-1.0 frame */ }

// Red lowers the probe reflection on a smooth metal floor (specular occlusion).
TEST_F(BridgePbrFrame, OrmOcclusionLowersTheReflection) { /* red wall corner,
    probe captured, floor map {R, 0.05 rough, 1.0 metal}: reflected.r with
    R 0.3 is < 0.8 x reflected.r with R 1.0, and > 0 */ }

// Emission is not occluded.
TEST_F(BridgePbrFrame, OrmOcclusionNeverDarkensEmission) { /* a glowing floor
    (the fixture's emissive helper, as the existing emissive tests use) with
    ambient 0 and no lights: frame with red 0.0 == frame with red 1.0 */ }

// An _orm map on a UV-less mesh is harmless.
TEST_F(BridgePbrFrame, OrmOcclusionOnAUvLessMeshIsHarmless) { /* as
    NormalMapOnAUvLessMeshIsHarmless: finite, non-negative, not black */ }
```

In the renamed probe test, keep the metalness half as it is and replace the last four lines: a wall with red 0.5 reflects less red in the floor than the same wall with red 1.0 (`EXPECT_LT(dark_r.r, bright_r.r * 0.8f)`), and still some (`EXPECT_GT(dark_r.r, 0.01f)`).

In `bridge_ao_test.cc`, `BridgeAoTuning.DefaultsAreMarksLivePick`: add `EXPECT_EQ(t.map_occlusion, 1.0f);`.

- [ ] **Step 2: Build and run; verify they fail**

Run: `cmake --build build -j 6 --target renderer_tests && ./build/native/tests/renderer/renderer_tests --gtest_filter='BridgePbrFrame.Orm*:BridgePbrFrame.ProbeCapture*:BridgeAoTuning.*'` (from the worktree root; if the binary is elsewhere, `find build -name renderer_tests -type f`).
Expected: compile error on `map_occlusion` first; after adding only the field, the new tests FAIL on their darkening assertions.

- [ ] **Step 3: Implement**

`bridge_ao_pass.h`, last field of `BridgeAoTuning`:

```cpp
    /// 0..1: how much of a material's `_orm` red channel (baked occlusion)
    /// is applied (bridge.frag u_ao_map): on all diffuse after the ceiling
    /// and on the probe reflection's specular occlusion. 0 = the map is
    /// ignored, 1 = as baked.
    float map_occlusion   = 1.0f;
```

`bridge_pass.cc`: `s.set_float("u_ao_map", ao_.tuning().map_occlusion);` beside the other `u_ao_*` floats, on every path that sets them (view and probe capture use the same program; check the capture path sets it too).

`bridge.frag`:
- `uniform float u_ao_map;` with the other `u_ao_*` uniforms; fix the header comment that says red is "stored, never sampled here".
- One helper beside `channel()`:

```glsl
// Baked occlusion from the _orm map's red, scaled by the dial; 1 = open.
float map_occlusion() {
    return u_has_orm_map != 0 ? mix(1.0, texture(u_orm_map, v_uv).r, u_ao_map) : 1.0;
}
```

- View path (`u_pbr != 0` branch): `float occ = map_occlusion();` then `specular_occlusion(NdotV, ao * occ, rough)` and `combine(diffuse, spec, u_diffuse_max, ao_post * occ)`.
- Probe capture path: `decode(diffuse_ceiling(encode(lit), u_diffuse_max) * map_occlusion()) + decode(glow_c)`.
- Debug view 3 ("AO Only"): show `ao * (u_pbr != 0 ? map_occlusion() : 1.0)`.
- Nothing in the legacy (`u_pbr == 0`) shading.

- [ ] **Step 4: Rebuild and run the same filter, then the whole two suites the change touches**

Run: `cmake --build build -j 6 --target renderer_tests && ./build/native/tests/renderer/renderer_tests --gtest_filter='BridgePbrFrame.*:BridgeAo*:BridgeProbe*'`
Expected: all PASS. A shader compile error shows at runtime as a failed fixture: read its log line.

- [ ] **Step 5: Commit** the five files with message `feat(bridge): _orm red channel darkens diffuse and probe reflections`.

---

### Task 2: The `map_occlusion` dial

**Files:**
- Modify: `native/src/host/host_bindings.cc` (`set_bridge_ao_tuning`, about line 5246)
- Modify: `engine/renderer.py` (`set_bridge_ao_tuning`, about line 384)
- Modify: `engine/bridge_ao_dials.py`
- Modify: `docs/superpowers/specs/2026-12-12-bridge-orm-maps-design.md` (one line under "The occlusion channel (R) is stored but not read": "Read since 2026-12-14: see `2026-12-14-bridge-orm-occlusion-design.md`.")
- Test: `tests/unit/test_bridge_ao_dials.py`

**Interfaces:**
- Consumes: `BridgeAoTuning::map_occlusion` (Task 1), last field.
- Produces: `_dauntless_host.set_bridge_ao_tuning(..., detail_final, map_occlusion)` (15th argument, float); `renderer.set_bridge_ao_tuning(..., detail_final: float, map_occlusion: float)`; dial `"map_occlusion"` in `bridge_ao_dials.DEFAULTS` (1.0), `_STEP` (0.25), `_MIN` (0.0), `_MAX` (1.0), last in `DIAL_ORDER`.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_bridge_ao_dials.py`:

```python
def test_map_occlusion_dial_defaults_steps_and_clamps():
    pushed = []
    dev_dial_groups.reset()
    bridge_ao_dials.reset()
    bridge_ao_dials.register(pushed.append)
    assert bridge_ao_dials.current()["map_occlusion"] == 1.0
    assert bridge_ao_dials.DIAL_ORDER[-1] == "map_occlusion"
    bridge_ao_dials._step("map_occlusion", +1)
    assert bridge_ao_dials.current()["map_occlusion"] == 1.0      # clamped at 1
    bridge_ao_dials._step("map_occlusion", -1)
    assert pushed[-1]["map_occlusion"] == 0.75
    for _ in range(10):
        bridge_ao_dials._step("map_occlusion", -1)
    assert bridge_ao_dials.current()["map_occlusion"] == 0.0
    bridge_ao_dials.reset()
    dev_dial_groups.reset()
```

Also add `assert d["map_occlusion"] == 1.0` to `test_defaults_match_the_native_defaults`. `test_dials_match_the_renderer_wrapper_arguments` already pins the wrapper's parameter order to `DIAL_ORDER`; it fails until the wrapper gains the parameter.

- [ ] **Step 2: Run; verify they fail**

Run: `env -u VIRTUAL_ENV uv run pytest tests/unit/test_bridge_ao_dials.py -q`
Expected: FAIL with `KeyError: 'map_occlusion'`.

- [ ] **Step 3: Implement.** Binding: add `float map_occlusion` as the last lambda parameter, last brace-init value and last `py::arg("map_occlusion")`; extend the docstring by one clause. Wrapper: add the parameter and pass `float(map_occlusion)` last. Dials: the four table entries, and one sentence in the module docstring ("`map_occlusion` scales a material's baked `_orm` occlusion: 0 ignores it, 1 is as baked.").

- [ ] **Step 4: Build and run**

Run: `cmake --build build -j 6 --target dauntless _dauntless_host && env -u VIRTUAL_ENV uv run pytest tests/unit/test_bridge_ao_dials.py tests/unit/test_offmain_ratchet.py tests/unit/test_host_io_binding_manifest.py tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py -q`
Expected: all PASS. (`host_bindings.cc` is compiled into the `dauntless` target; both targets must be rebuilt.)

- [ ] **Step 5: Commit** the five files with message `feat(bridge): map_occlusion dial in the bridge ao group`.
