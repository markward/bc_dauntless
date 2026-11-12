# NiAlphaProperty Transparency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Draw any NIF shape whose `NiAlphaProperty` turns blending on as see-through, in space (main view and viewscreen feed) and on bridge/comm sets.

**Architecture:**
- Each `Material` already carries the decoded flags. This plan fixes their names and maps NetImmerse's blend factors to GL.
- The space pass gains a second, blended phase: after all solid work, sorted far to near, depth write off, glow kept independent of the base alpha by a premultiplied output.
- The bridge pass does the same per mesh after its solid shapes.
- Solid materials take exactly today's path, and stay byte-identical.

**Tech Stack:** C++20, OpenGL 4.1 / GLSL 410, GoogleTest; pytest only for the tree guards.

**Spec:** `docs/superpowers/specs/2026-11-12-nialphaproperty-transparency-design.md`. Read it first. §6 is the behaviour, §7 the tests.

## Global Constraints

- **Byte-identical solid models:** a model with no blending alpha property renders byte-identically (spec §5). Never reassociate an existing shader expression; compute new terms beside it.
- **Depth write:** blended shapes NEVER write depth, whatever `NiZBufferProperty` says (spec §6.2).
- **Blend factor table** (NetImmerse, from `native/third_party/openmw_nif/property.hpp`): 0 ONE, 1 ZERO, 2 SRC_COLOR, 3 ONE_MINUS_SRC_COLOR, 4 DST_COLOR, 5 ONE_MINUS_DST_COLOR, 6 SRC_ALPHA, 7 ONE_MINUS_SRC_ALPHA, 8 DST_ALPHA, 9 ONE_MINUS_DST_ALPHA, 10 SRC_ALPHA_SATURATE.
- **Flag bit 13** is "no sorter" (the shape is not depth-sorted), not "z-write when blended".
- **Base alpha** = texture alpha of the drawn Base (the flip frame when animated) × `Material::alpha`.
- **Destination alpha** in the HDR target is never changed by a blended draw (alpha factors ZERO, ONE).
- **No runtime switch or toggle** for the new path.
- **Tests:** run only the focused test binaries/filters named in each task, plus the tree guards: `.venv/bin/python -m pytest -q tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`. NEVER run either gate, a whole pytest suite, or `./build/dauntless` (CLAUDE.md "Test gate"; launching the game needs Mark's per-launch yes).
- **Build:** always with a bounded job count, e.g. `cmake --build build --target renderer_tests -j 8`. Never a bare `-j`, and never reconfigure `CMAKE_BUILD_TYPE`.
- **Git:**
  - Stage explicit paths only. Commit with `git commit -F <msgfile>` and end the message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Banned: `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`.
  - To mutate a file temporarily (a mutation check), back it up with `cp`, restore with `cp`, and prove the restore with `diff`.
- **Working directory:** the worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/animate-test-cube`, branch `feat/nialpha-transparency`. Its `build/` is configured (Debug).

## Review Focus

1. **A model mixing solid and blended meshes:** its solid meshes still draw, solid and lit, in the solid phase. Test in Task 3.
2. **A factor value outside 0–10** (a malformed or exotic file): the draw falls back to the standard pair (SRC_ALPHA / ONE_MINUS_SRC_ALPHA) and warns once per value. It never sends an invalid enum to GL. Test in Task 2.
3. **Uniform leakage:** after a frame that drew a blended mesh, a solid-only frame is byte-identical to one that never saw a blended draw. Uniforms persist per program. Test in Task 3.
4. **A flip-animated blended material** (the cube's case): the *current frame's* alpha decides see-through, not frame 0's. Test in Task 3.
5. **Material alpha < 1 on an opaque texture:** the shape is partially see-through. Test in Task 3.

---

### Task 1: Correct the alpha-flag labels; model helpers; cube decode test

**Files:**
- Modify: `native/src/assets/include/assets/material.h` (the `// From NiAlphaProperty` block).
- Modify: `native/src/assets/src/material_build.cc:53-70` (`apply_alpha_property`).
- Modify: `native/src/assets/include/assets/model.h` (add helpers beside `material_or_default`, line ~241).
- Modify: `native/src/assets/docs/material_translation.md` (the `## NiAlphaProperty` section).
- Test: `native/tests/assets/cpu/material_build_test.cc` (fix the `NiAlphaPropertyAdditiveBlend` comment and add a test).
- Test: `native/tests/assets/cpu/model_build_test.cc` (add a cube decode test beside `AnimateTestCubeFlipIsWiredWithAllFourFrames`).

**Interfaces:**
- Produces:
  - `assets::Material::no_sorter` (bool, bit 13). This replaces `zwrite_when_blended`, which is deleted.
  - `bool assets::model_has_blended_material(const Model& model)`: true when any material has `blend_enabled`.
  - `std::vector<std::uint8_t> assets::solid_mesh_mask(const Model& model)`: one entry per `model.meshes`, 1 for a mesh whose material has blending off, 0 when it is on.

- [ ] **Step 1: Write the failing tests.**

  In `material_build_test.cc`, add `TEST(MaterialBuild, NiAlphaPropertyBit13IsNoSorter)`:
  - With `alpha.flags = 0x2001`: `EXPECT_TRUE(m.blend_enabled); EXPECT_TRUE(m.no_sorter);`.
  - With `alpha.flags = 0x00ED`: `EXPECT_EQ(m.blend_src_factor, 6u); EXPECT_EQ(m.blend_dst_factor, 7u); EXPECT_FALSE(m.alpha_test_enabled); EXPECT_FALSE(m.no_sorter);`.

  Change the comment in `NiAlphaPropertyAdditiveBlend` to say factor 2 is SRC_COLOR in NetImmerse's table. The assertions stay as they are.

  In `model_build_test.cc`, add `TEST(ModelBuildRealAssets, AnimateTestCubeMaterialIsBlended)`. Load the fixture exactly as `AnimateTestCubeFlipIsWiredWithAllFourFrames` does, then for the material with `animation_index == 0` assert:
  - `blend_enabled`
  - `blend_src_factor == 6`
  - `blend_dst_factor == 7`
  - `!alpha_test_enabled`
  - `!no_sorter`
  - `alpha == 1.0f` (`EXPECT_FLOAT_EQ`)

  Also assert `assets::model_has_blended_material(model)` and `assets::solid_mesh_mask(model) == std::vector<std::uint8_t>(model.meshes.size(), 0)`.

  Add `TEST(ModelHelpers, SolidMeshMaskMarksOnlyBlendedMeshes)`: a `Model` with two materials (blend off, blend on) and three stub meshes using materials 0, 1, 0, built like `make_stub_mesh` in `native/tests/renderer/bridge_pass_test.cc`. Expect mask `{1, 0, 1}` and `model_has_blended_material == true`. With blending off on both materials, expect `false` and an all-ones mask.

- [ ] **Step 2: Run the tests and confirm they fail to compile.** `no_sorter` and the helpers don't exist yet.

  `cmake --build build --target assets_tests -j 8`

- [ ] **Step 3: Implement.**
  - Rename the field to `no_sorter` in `material.h` and `material_build.cc`.
  - Rewrite the `apply_alpha_property` comment and the `material.h` field comments with the Global Constraints table. Bits 1–4 / 5–8 are NetImmerse blend factors, bits 10–12 are NetImmerse test functions, and bit 13 is "no sorter".
  - Rewrite the translation doc's `## NiAlphaProperty` table the same way, and add one line: blended shapes never write depth in Dauntless (spec §6.2).
  - Add both helpers to `model.h`, as `inline` functions next to `material_or_default`.

- [ ] **Step 4: Run the tests and confirm they pass.**

  `build/native/tests/assets/assets_tests --gtest_filter='MaterialBuild.*:ModelBuildRealAssets.AnimateTest*:ModelHelpers.*'`

  Expected: all PASS, with no skips.

- [ ] **Step 5: Commit.** Stage the six files above and use the message "assets: NiAlphaProperty flags carry NetImmerse names; blended-mesh helpers".

### Task 2: NetImmerse blend factors → GL blend state

**Files:**
- Create: `native/src/renderer/include/renderer/alpha_blend.h`
- Create: `native/src/renderer/alpha_blend.cc`
- Modify: `native/src/renderer/CMakeLists.txt` (add the `.cc` to the renderer library's sources).
- Test: `native/tests/renderer/alpha_blend_test.cc` (new). Add it to `native/tests/renderer/CMakeLists.txt` beside `frame_test.cc`.

**Interfaces:**
- Consumes: `assets::Material` fields `blend_src_factor` and `blend_dst_factor` (Task 1).
- Produces, in `namespace renderer`:

```cpp
// How a blended draw writes: Premultiplied = the shader outputs
// (colour - glow) * a + glow with alpha a, drawn ONE / ONE_MINUS_SRC_ALPHA;
// Straight = the shader outputs (colour, a) under the mapped factors.
enum class BlendOutput : int { None = 0, Premultiplied = 1, Straight = 2 };

struct BlendState {
    std::uint32_t src;      // GL enum for the colour source factor
    std::uint32_t dst;      // GL enum for the colour destination factor
    BlendOutput   output;   // the value of the shaders' u_blend_output uniform
};

// One NetImmerse factor (0..10) as its GL enum; std::nullopt outside 0..10.
std::optional<std::uint32_t> ni_blend_factor_to_gl(std::uint32_t ni_factor);

// The blend state for a blended material. The pair (6, 7) is Premultiplied
// with {GL_ONE, GL_ONE_MINUS_SRC_ALPHA}; any other valid pair is Straight
// with the mapped factors; an out-of-range factor falls back to the (6, 7)
// state and writes ONE stderr line per distinct (src, dst) pair, starting
// "[alpha-blend] unknown NetImmerse blend factor".
BlendState blend_state_for(const assets::Material& mat);

// Applies `s` with glBlendFuncSeparate(s.src, s.dst, GL_ZERO, GL_ONE):
// destination alpha is never changed.
void apply_blend_state(const BlendState& s);
```

- [ ] **Step 1: Write the failing tests.** These are CPU-only: include `<glad/glad.h>` for the enum values, but no context is needed.
  - `TEST(AlphaBlend, MapsAllElevenNetImmerseFactors)` asserts each of 0..10 maps, in order, to `GL_ONE, GL_ZERO, GL_SRC_COLOR, GL_ONE_MINUS_SRC_COLOR, GL_DST_COLOR, GL_ONE_MINUS_DST_COLOR, GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_DST_ALPHA, GL_ONE_MINUS_DST_ALPHA, GL_SRC_ALPHA_SATURATE`, and that 11 and 15 give `std::nullopt`.
  - `TEST(AlphaBlend, StandardPairIsPremultiplied)`: for a material with src 6, dst 7, expect `{GL_ONE, GL_ONE_MINUS_SRC_ALPHA, BlendOutput::Premultiplied}`.
  - `TEST(AlphaBlend, AdditivePairIsStraight)`: for src 0, dst 0, expect `{GL_ONE, GL_ONE, BlendOutput::Straight}`.
  - `TEST(AlphaBlend, UnknownFactorFallsBackAndWarnsOnce)`: for src 12, dst 7, expect the (6, 7) state. Use `testing::internal::CaptureStderr()` to call it twice, and expect exactly one line containing `unknown NetImmerse blend factor`.

- [ ] **Step 2: Run the tests and confirm they fail to compile.** `cmake --build build --target renderer_tests -j 8`

- [ ] **Step 3: Implement** `alpha_blend.h` / `alpha_blend.cc` as declared. Keep the warn-once set in a function-local static.

- [ ] **Step 4: Run the tests and confirm they pass.** `build/native/tests/renderer/renderer_tests --gtest_filter='AlphaBlend.*'`

- [ ] **Step 5: Commit** with the message "renderer: map NetImmerse blend factors to GL".

### Task 3: Space pass, with a blended phase after the solid phase

**Files:**
- Modify: `native/src/renderer/include/renderer/frame.h`:
  - add `enum class BlendSelect { Solid, Blended };`
  - add a trailing parameter `BlendSelect blend = BlendSelect::Solid` to `draw_model`
  - declare `FrameSubmitter::submit_blended_in_pass` with exactly the parameter list of `submit_opaque_in_pass`
  - add `const HullDrawStats& blended_stats() const` and `void reset_blended_stats()`, mirroring `opaque_stats()` / `reset_opaque_stats()` (frame.h:593); the host resets it beside `reset_opaque_stats()`
- Modify: `native/src/renderer/frame.cc`:
  - `MeshFilter` (line ~820) gains `BlendSelect blend = BlendSelect::Solid;`
  - `draw_model_pass`'s mesh loop (line ~1131)
  - `draw_model` (line ~1294) passes `blend` into every `MeshFilter` it builds
  - `submit_opaque_in_pass` (line ~1560) becomes a private `submit_in_pass_impl(..., BlendSelect)`, with `submit_opaque_in_pass` / `submit_blended_in_pass` as thin callers
- Modify: `native/src/renderer/shaders/opaque.frag`.
- Test: `native/tests/renderer/alpha_blend_render_test.cc` (new; add it to the test CMakeLists).

**Interfaces:**
- Consumes: `assets::model_has_blended_material` and `assets::solid_mesh_mask` (Task 1); `renderer::blend_state_for`, `apply_blend_state` and `BlendOutput` (Task 2).
- Produces: `void FrameSubmitter::submit_blended_in_pass(const scenegraph::World&, const scenegraph::Camera&, Pipeline&, const ModelLookup&, const Lighting&, scenegraph::Pass, float decal_time = 0.0f, float ambient_scale = 1.0f, const std::vector<DynamicLightDescriptor>* dyn_lights = nullptr, const std::vector<SunDescriptor>* suns = nullptr, const planet_detail::PlanetDetailPass* detail = nullptr);`. Task 4 calls it.

**Behaviour to implement:**
- **`draw_model_pass` mesh loop:** look up `mat` before any per-mesh uniform. Skip the mesh when `mat.blend_enabled != (filter.blend == BlendSelect::Blended)`. EVERY drawn mesh sets `u_blend_output`: 0 in the Solid phase. In the Blended phase, set it to `static_cast<int>(blend_state_for(mat).output)`, set `u_material_alpha` to `mat.alpha`, and call `apply_blend_state` before `glDrawElements`.
- **`submit_in_pass_impl(Blended)`:**
  - Does NOT erase `plating_list_cache_`, reset `plating_far_draws_last_frame_` or touch `opaque_stats_`. It counts into a separate `blended_stats_` (a `HullDrawStats`).
  - Collects the visible pass instances whose model passes `model_has_blended_material`, after the same frustum cull as the solid phase.
  - Ordering: instances whose blended materials ALL have `no_sorter` draw first, in world order. The rest draw sorted by descending distance from the camera to `inst.world * model_bounds(...).centre`.
  - Each instance runs through the same per-instance body as the solid phase, passing `BlendSelect::Blended` to `draw_model`.
  - Around the whole phase: `glEnable(GL_BLEND)` and `glDepthMask(GL_FALSE)`. Restore `glDisable(GL_BLEND)` and `glDepthMask(GL_TRUE)` afterwards. Depth test stays as the solid phase leaves it.
  - When no instance qualifies, it returns before touching GL state or any program.
- **`opaque.frag`:**
  - New uniforms: `uniform int u_blend_output;` and `uniform float u_material_alpha;`.
  - Capture `float g_blend_alpha = base.a;` immediately after `base` is sampled (line ~1661), before any `u_coverage_cutout` change.
  - Compute the glow-map term on its own line, `vec3 blend_glow = u_emissive_scale * glow_rgb * glow.a * gf * nac * region_gain * glow_alive;`, leaving the existing `self_illum` expression untouched.
  - After `frag_color = vec4(final_color, out_alpha);` and before the impostor branches, with `a = g_blend_alpha * u_material_alpha`:
    - `u_blend_output == 1` writes `vec4((final_color - blend_glow) * a + blend_glow, a)`
    - `u_blend_output == 2` writes `vec4(final_color, a)`
  - Skinned, plating and planet are variants of this one file, so they get it too.

- [ ] **Step 1: Write the failing tests** in `alpha_blend_render_test.cc`.
  - Use a fixture like `TangentBasisTest` (`native/tests/renderer/frame_test.cc:1040`): a 256×256 hidden `renderer::Window`, `GTEST_SKIP` with no context, and a `renderer::Pipeline`.
  - Build quads the way `tangent_probe::build_quad` does (`frame_test.cc:892`), with RGBA textures whose alpha you set.
  - Render: clear to (0, 0, 1) blue, run `submit_opaque_in_pass`, then `submit_blended_in_pass`, both with `scenegraph::Pass::Space`, a camera at z = 3 looking at the origin, and a directional light along +Z. Read the centre pixel.

  The tests:
  - `BlendedTexelWithZeroAlphaShowsBackground`: a blended (6, 7) quad, white with alpha 0 → the centre is blue (b > 200, r < 30).
  - `BlendedTexelWithFullAlphaShowsTexture`: a white quad with alpha 255 → r > 200.
  - `GlowShowsWhereBaseAlphaIsZero`: base white with alpha 0, a Glow stage that is red with alpha 255, `emissive_scale` 1 → the centre's r > 150, while b stays above 150 (the background is still visible through the base).
  - `BlendedShapeWritesNoDepth`: a blended alpha-0 quad at z = 0.5 in front of a SOLID green quad at z = 0, with the blended instance created FIRST so world order is no help. Draw solid, then blended, then the solid green quad again through a second `submit_opaque_in_pass` with depth test on → green shows (g > 150). Today's solid draw of the blended quad would occlude it.
  - `FarBlendedDrawsBeforeNear`: two blended quads with full alpha, red at z = 0 and green at z = 0.5, with the near one created first → the centre is green.
  - `SolidMeshesOfMixedModelStillDraw` (Review Focus 1): one model, two meshes side by side, one solid red and one blended alpha-0 → the solid mesh's pixel is red after the solid phase and after the blended phase.
  - `SolidFrameUnchangedAfterBlendedFrame` (Review Focus 3): render a solid-only scene and read the whole 256×256 buffer. Render a scene with a blended quad. Render the solid-only scene again and assert the buffers are byte-equal. Then render the solid quad on the left half of the view with a blended quad on the right half: in view, so not culled and the blended phase runs, but not overlapping. Assert the left-half pixels are byte-equal to the solid-only render.
  - `AnimatedFrameAlphaDecides` (Review Focus 4): a blended quad with a flip animation, frame 0 alpha 0 and frame 1 alpha 255, `delta` 1 s, like `flip_probe::build_animated_quad` (`frame_test.cc:3660`). At `decal_time` 0 the centre is blue; at 1.0 it shows the texture.
  - `MaterialAlphaHalfBlends` (Review Focus 5): an opaque white texture with `mat.alpha = 0.5` → the centre is between the background and white: r in 100..160, b > 150.

- [ ] **Step 2: Run the tests and confirm they fail.**

  `cmake --build build --target renderer_tests -j 8 && build/native/tests/renderer/renderer_tests --gtest_filter='AlphaBlendRender*'`

  Expected: a compile error until `submit_blended_in_pass` exists.

- [ ] **Step 3: Implement** the behaviour above.

- [ ] **Step 4: Run the tests and confirm they pass**, along with the shader compile check and the existing frame tests:

  `build/native/tests/renderer/renderer_tests --gtest_filter='AlphaBlendRender*:PipelineTest.*:FrameTest.*:TangentBasisTest.*'`

  Expected: all PASS, with no new skips.

- [ ] **Step 5: Mutation check.**
  1. Back up `opaque.frag` with `cp`.
  2. Make mode 1 write `vec4(final_color * a, a)` (glow multiplied by alpha).
  3. Rebuild and confirm `GlowShowsWhereBaseAlphaIsZero` FAILS.
  4. Restore with `cp` and prove it with `diff`.

- [ ] **Step 6: Commit** with the message "renderer: blended phase for NiAlphaProperty shapes in the space pass".

### Task 4: Wire the space pass and the shadow map

**Files:**
- Modify: `native/src/host/host_bindings.cc`: the space lambda. Insert after the rock specks block (the `rock.specks.draw` scope, line ~2057) and before `space.shield` (line ~2081).
- Modify: `native/src/renderer/frame.cc`: `submit_shadow_depth` (line ~2051).
- Test: `native/tests/renderer/alpha_blend_render_test.cc` (append).

**Interfaces:**
- Consumes: `submit_blended_in_pass` (Task 3) and `assets::solid_mesh_mask` / `model_has_blended_material` (Task 1).

**Behaviour:**
- **Space lambda:** a `DAUNTLESS_FRAME_SCOPE("space.blended")` block calls `g_submitter->submit_blended_in_pass` with exactly the arguments the `space.opaque` call (line ~1943) passes.
- **`submit_shadow_depth`:** for an instance whose model passes `model_has_blended_material`, pass `&mask` from `solid_mesh_mask(*m)` as `draw_model_positions_only`'s `mesh_mask`. Do this at both call sites (lines ~2109 and ~2126). If the parts call site already passes a mask, AND the two. Every other model keeps passing `nullptr`.

- [ ] **Step 1: Write the failing test.** `ShadowDepthSkipsBlendedMeshes`: a world with one `Pass::Space` instance, with `rim_eligible = true` (only those cast), whose model holds a solid mesh and a blended mesh. Call `submit_shadow_depth` with a `HullDrawStats*`, as `native/tests/renderer/plating_render_test.cc` or `frame_test.cc` does, and assert `stats.mesh_draws == 1`. With both meshes solid, assert 2.

- [ ] **Step 2: Run the test and confirm it fails** (it reports 2): `build/native/tests/renderer/renderer_tests --gtest_filter='AlphaBlendRender*Shadow*'`

- [ ] **Step 3: Implement** both changes.

- [ ] **Step 4: Run and build.**

  `build/native/tests/renderer/renderer_tests --gtest_filter='AlphaBlendRender*'`, then `cmake --build build --target dauntless _dauntless_host -j 8`.

  Expected: PASS, and the host builds.

- [ ] **Step 5: Commit** with the message "host: draw blended shapes after solid ones; no solid shadows from them".

### Task 5: Bridge and comm sets

**Files:**
- Modify: `native/src/renderer/bridge_pass.cc`: sub-pass A (line ~531 onward, `draw_shell` and `walk_bridge_meshes`).
- Modify: `native/src/renderer/shaders/bridge.frag`: the two final `FragColor` writes (lines ~731 and ~740).
- Test: `native/tests/renderer/bridge_blend_test.cc` (new; add it to the test CMakeLists). Use `bridge_test_room.h`.

**Interfaces:**
- Consumes: `blend_state_for`, `apply_blend_state` and `BlendOutput` (Task 2).

**Behaviour:**
- **Sub-pass A, solid draws:** `draw_shell` returns early for a material with `blend_enabled`, so blended meshes are left out of the solid draw.
- **Blended draws:** collect them during the same walk as `{model, mesh, mat, world, handle}`. After the walk, and only when `!normal_pass_ && !capture_pass_` (blended shapes stay out of the AO pre-pass and the probe captures):
  - Sort them: `no_sorter` first in walk order, the rest by descending distance from the camera to the mesh's world box centre (`mesh_box` + `bridge_cull::transform_box`).
  - Draw each through the same `draw_shell` body, with `glEnable(GL_BLEND)`, `glDepthMask(GL_FALSE)`, `apply_blend_state(blend_state_for(mat))`, `u_blend_output` set to `blend_state_for(mat).output`, and `u_material_alpha` set to `mat.alpha`.
  - Restore `glDisable(GL_BLEND)` and `glDepthMask(GL_TRUE)`.
- **Uniform reset:** EVERY solid draw sets `u_blend_output` 0.
- **`bridge.frag`:**
  - Add the same two uniforms.
  - At the two final writes, compute `vec3 emit = emissive_term(base_uv, base.rgb) * u_viewscreen_brightness;` beside the existing `col` expression, which stays untouched.
  - Mode 1 writes `vec4((apply_highlight(col) - emit) * a + emit, a)`. Mode 2 writes `vec4(apply_highlight(col), a)`. Here `a = base.a * u_material_alpha`.
  - The existing `u_alpha_test_threshold` discard stays where it is.

- [ ] **Step 1: Write the failing tests.**
  - `BridgeBlend.BlendedShapeShowsWallBehind`: in the `bridge_test_room.h` corner, render with `BridgePass::render` and `Pass::Bridge`. Add a blended (6, 7) quad between the camera and the red wall with a white alpha-0 texture → the centre pixel is red-dominant. With alpha 255 → near white (every channel > 150; the downlight shades it).
  - `BridgeBlend.SolidRoomUnchanged`: render the corner alone, then with a blended quad in view in one corner of the frame, not overlapping the sampled region. Assert the pixels outside that corner are byte-equal.

- [ ] **Step 2: Run the tests and confirm they fail.** `cmake --build build --target renderer_tests -j 8 && build/native/tests/renderer/renderer_tests --gtest_filter='BridgeBlend.*'`

- [ ] **Step 3: Implement** the behaviour above.

- [ ] **Step 4: Run the tests and confirm they pass**, along with the existing bridge tests:

  `build/native/tests/renderer/renderer_tests --gtest_filter='BridgeBlend.*:BridgePass*:BridgeLighting*:BridgePbr*:BridgeAo*:BridgeHighlight*:PipelineTest.*'`

  Expected: all PASS.

- [ ] **Step 5: Commit** with the message "bridge: blend NiAlphaProperty shapes on sets and comm screens".

### Task 6: Docs, and the live-check hand-off

**Files:**
- Modify: `CLAUDE.md`. Add one row to the Key reference material table, after the "Hull name-cut fix" row:

  `| NiAlphaProperty transparency | native/src/renderer/alpha_blend.{h,cc}, frame.cc (submit_blended_in_pass), bridge_pass.cc, shaders opaque.frag/bridge.frag (u_blend_output), spec 2026-11-12-nialphaproperty-transparency-design.md | Shapes whose alpha property blends draw after solid ones, sorted far to near (bit 13 = no sorter), NEVER writing depth; glow ignores base alpha (premultiplied output for the standard pair). Factors are NetImmerse's table, not D3D's. Fixture: Cordy's AnimateTest cube. ⚠️ Not live-verified. |`
- Modify: the spec's Status line, to say it is implemented and awaiting the live check.

- [ ] **Step 1:** Make both edits.
- [ ] **Step 2:** Run the tree guards. Expected: all PASS.

  `.venv/bin/python -m pytest -q tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`

- [ ] **Step 3: Commit** with the message "docs: NiAlphaProperty transparency row and status".
- [ ] **Step 4: Hand off the live check to Mark.** Do NOT launch the game. Give him the spec §8 checks, with the cube recipe exactly as written there:

  `cd /Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/animate-test-cube && DAUNTLESS_SHIP=Cord_AnimateTest DAUNTLESS_MISSION=engine.dev_missions.ship_preview ./build/dauntless --developer`

  The worktree's `mods/AnimateTest` is already stripped to the cube.
