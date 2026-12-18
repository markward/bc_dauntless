# NiAlphaProperty transparency — design

Status: merged into release/0.4 2026-11-15; live-verified by Mark 2026-11-16. Still owed: an A/B frame-time capture (§5 anti-goal, argued, not measured).

## 1. Intent

A NIF shape can ask to be drawn see-through: its `NiAlphaProperty` turns on
alpha blending and names the blend factors. Dauntless parses that property and
decodes it into `assets::Material`, then ignores it. Every ship, station and
space object is drawn solid, and the bridge pass honours only the alpha
*test*. So a texel BC shows as transparent comes out in the texture's own
colour, usually black.

Goal: honour the alpha property on **any model** that has one, in both places
models are drawn: space (the main view and the viewscreen feed) and bridge or
comm-screen sets.

The trigger was the AnimateTest cube by Cordy, committed as a GPL test fixture
in `native/tests/assets/fixtures/animate_test_cube/` (credited in
`README.md`). It is the reference for this work.

## 2. Evidence

### 2.1 The cube's properties (decoded from the fixture)

| Property | Raw | Meaning |
|---|---|---|
| `NiAlphaProperty` flags | `0x00ED` | blend on; src factor 6 = `SRC_ALPHA`; dst factor 7 = `ONE_MINUS_SRC_ALPHA`; alpha test off; bit 13 ("no sorter") clear |
| `NiAlphaProperty` threshold | `0` | unused (test off) |
| `NiZBufferProperty` flags | `0x0003` | depth test on, depth write on |

- **Geometry:** one `NiTriShape`, `Box01`: 20 vertices and 12 triangles, all wound to face outward.
- **Texture:** one `NiTextureProperty` whose own image is `001_glow.tga`, plus an `NiFlipController` over `001`–`004_glow.tga` (delta 0.1111 s).
- **Frames:** each is 256×256 RGBA. Alpha is effectively binary (about 85% of texels are 0 and 15% are 255). RGB is pure white wherever alpha is 255 and black wherever it is 0.

### 2.2 What BC shows (Mark's video capture, 2026-11-11)

- Where the frame's alpha is 0, the box is **fully see-through**: the nebula and stars behind it show with no darkening.
- Where alpha is 255 the digit is solid. Faces toward the camera are white with a glow halo. A flat-on face showed the digit as **neutral grey**, measured at RGB 157–205 with saturation 0.00 over a strongly coloured nebula (saturation 0.48–0.63). So it is drawn solid and lit, not half-transparent.
- **A bright, steady "1"** sits over the animated digit in every frame (frames 1–4 compared side by side), and it is visible even where the current animated frame is transparent.

### 2.3 What Dauntless shows today (Mark's screenshot, 2026-11-12)

Dauntless draws the same steady "1" with the grey animated digit on top, but every alpha-0 texel is drawn **black**: the box is solid.

The steady "1" has a known cause. A shape whose only texture is a `_glow` image gets that image in both the `Base` and `Glow` stages (`material_build.cc`, `apply_texture_property`). The flip controller substitutes frames into `Base` only, so the glow stays on frame 001. Dauntless and BC agree on this, and it is **not** part of this work.

### 2.4 Stock content affected

Of the 805 stock NIFs, 5 carry an `NiAlphaProperty`, all `0x00ED` with threshold 0. Only two are ever loaded by SDK scripts:

- `data/Models/Sets/SovereignEng/MiscEng2.NIF`: E1M2 loads it as a comm-screen set (`MissionLib.SetupBridgeSet("MiscEng", …)`). 20 alpha properties.
- `data/Models/Sets/SovereignEng/sovereignEng.nif`: loaded by E8M2. 20 alpha properties.

`MiscEng1.NIF`, `Effects/BoPdisruptor.NIF` and `enterprise_firing_arc.NIF` are never loaded. No stock ship hull has an alpha property, so stock ships must render byte-identically.

### 2.5 The decoder's labels are wrong

`material_build.cc:apply_alpha_property`, `material.h` and `native/src/assets/docs/material_translation.md` describe the flag fields with Direct3D names. The authority is the table in `native/third_party/openmw_nif/property.hpp` (`NiAlphaProperty`, taken from the niftools docs):

- **Blend factors (bits 1–4 src, 5–8 dst):** 0 `ONE`, 1 `ZERO`, 2 `SRC_COLOR`, 3 `ONE_MINUS_SRC_COLOR`, 4 `DST_COLOR`, 5 `ONE_MINUS_DST_COLOR`, 6 `SRC_ALPHA`, 7 `ONE_MINUS_SRC_ALPHA`, 8 `DST_ALPHA`, 9 `ONE_MINUS_DST_ALPHA`, 10 `SRC_ALPHA_SATURATE`. These are NetImmerse values, not `D3DBLEND_*`. Read as D3DBLEND, the cube's 6/7 would be nonsense.
- **Alpha test functions (bits 10–12):** 0 `ALWAYS`, 1 `LESS`, 2 `EQUAL`, 3 `LEQUAL`, 4 `GREATER`, 5 `NOTEQUAL`, 6 `GEQUAL`, 7 `NEVER`. These are not `D3DCMP_*`.
- **Bit 13 is "no sorter"**, not "z-write when blended". When it is set, the shape is not depth-sorted. Depth writing comes from `NiZBufferProperty`.

The stored integers are the raw fields, so nothing reads them wrongly today, because nothing reads them at all. Correcting the names is part of this work.

## 3. Goals

1. **Space pass:** a shape whose material has blending on is drawn blended with its authored factors. Everything else stays exactly as it is.
2. **Bridge and comm sets:** blending works the same way. This is what changes E1M2 and E8M2.
3. **Glow:** the glow (self-illumination) is independent of the base colour's alpha. It shows wherever the **glow image's** alpha says, even where the current base frame is transparent (§2.2, the steady "1").
4. **Labels:** decoder field names, comments and the translation doc match §2.5.
5. **Tests:** the behaviour is pinned by tests that run without BC content, using the committed cube.

## 4. Non-goals

- The steady glow "1" (§2.3): it already matches BC.
- **Alpha test in the space pass:** no stock content uses it, so it is out of scope. The bridge pass keeps its current threshold behaviour, which ignores the test function. Builder's call whether to leave that or honour the function, as long as no current bridge visual changes.
- Order-independent transparency, and sorting blended shapes against the other translucent effects (shield bubbles, nebulae, particles, weapons).
- The cube's genus-3 rock behaviour (rock halo, rock shading). That comes from its hardpoint, not its NIF.
- BoP disruptor and the firing-arc NIF (never loaded).

## 5. Anti-goals: this is a failure even if it works

- Any pixel change on a model **without** a blending alpha property. Every stock ship, station and planet must be byte-identical.
- A measurable frame-time cost in a scene with no blended shapes.
- Breaking hull damage, decals, cloak, the SPV hologram or the viewscreen feed on a model that *does* have blended shapes. They may look imperfect on the blended shapes themselves, but nothing may crash, go missing or draw garbage.

## 6. Decided behaviour

### 6.1 Which shapes

Selection is per material: `Material::blend_enabled` (bit 0). A model can mix solid and blended shapes, and its solid shapes stay in the solid path.

### 6.2 Space pass

- **When:** blended shapes draw after all solid work in the space pass (after `space.hull_interior` and the rock passes) and before `space.shield`. The space pass is the lambda shared by the main view and the viewscreen feed, so both get it.
- **Sorting:** shapes are sorted far to near by distance from the camera, unless their alpha property's bit 13 ("no sorter") is set. Sort granularity (per shape or per instance) is the builder's call. Per instance is acceptable if per shape is costly.
- **Blend factors** map one-to-one from the §2.5 table to `glBlendFunc`.
- **Depth test:** on.
- **Depth write: off for every blended shape, whatever `NiZBufferProperty` says** (Mark, 2026-11-12: a see-through shape must not hide what is behind it; BC's capture shows the Sovereign through the cube). This is a deliberate departure from the cube's z-buffer property (write on). Solid shapes keep their authored depth write.
- **Back-face culling:** unchanged. The screenshots gave no evidence that BC draws the far faces.
- **Base alpha (my call):** texture alpha (the current flip frame's, when animated) × `NiMaterialProperty` alpha (`Material::alpha`, decoded today but unread). Vertex-colour alpha is left out: the space shader reads no vertex colour at all today, so honouring it is its own change. The cube's material alpha is 1.0, so for the cube this reduces to texture alpha.
- **Colour:** the base colour (lit, with the flip frame substituted) is blended by the **base** alpha. The glow is added on top, weighted by the glow image's own alpha (the existing `_glow`-alpha rule), and is **not** multiplied by the base alpha. One shader with suitable factors, or a blended pass plus an additive glow pass, are both acceptable. Which one is the builder's call. Glow independence is exact only for the standard pair (6, 7), which draws premultiplied; any other pair uses straight output, where the authored factors also weight the glow.

### 6.3 Shadows

A blended shape must not cast a solid box shadow. The builder chooses between leaving blended shapes out of `submit_shadow_depth` and cutting their shadow by base alpha.

### 6.4 Bridge and comm sets (`bridge_pass.cc`)

The same rules as §6.2: draw after the set's solid shapes, sort unless bit 13 is set, apply the authored factors, never write depth, and add glow independently. The existing alpha-test threshold behaviour stays.

E1M2's and E8M2's engineering sets **will** look different. That is the point, not a regression to guard against (Mark, 2026-11-12): the target is the look BC's authors intended, and Mark judges it live. No escape hatch or per-set exception is planned.

### 6.5 Other passes that redraw instances

The cloak pass, the SPV hologram (`submit_opaque_instance` + `hologram_pass`) and the hull interior and plating passes must keep working on a model with blended shapes (§5). Changing how they *look* on blended shapes is not required.

## 7. Tests

Every test here runs without BC content, using the committed cube or synthetic data.

- **Decode:** on the cube fixture, the material has `blend_enabled`, src factor 6, dst factor 7, alpha test off, and "no sorter" clear.
- **No depth write:** a blended shape does not occlude a translucent draw made after it, behind it.
- **Factor map:** all 11 NetImmerse factors map to the right GL enums.
- **GL render:** a blended textured quad over a coloured background. An alpha-0 texel leaves the background unchanged, and an alpha-255 texel shows the texture.
- **Glow independence:** with a base frame whose alpha is 0 and a glow image whose alpha is 255, the glow colour still lands.
- **Unchanged solid path:** the existing frame tests pass unchanged. One more test renders a solid model alone, then again with a blended model elsewhere in the scene, so the new pass runs, and compares the solid model's pixels exactly. There is no runtime switch for the new path (my call: the project avoids hidden feature toggles).
- **Bridge pass:** a blended set shape blends.

During development, run only the focused test files and the cheap tree guards (CLAUDE.md "Test gate").

## 8. Live checks (Mark)

1. **The cube:**
   1. Install `Data/Models/Bases/Cordy/AnimateTest/*` with `Scripts/Ships/Cord_AnimateTest.py` and `Scripts/Ships/Hardpoints/Cord_Dummy_HP.py` as a mod. Leave out `Scripts/Custom/Ships` so the Mods screen doesn't gate it, and leave out the stray `Data/Textures`.
   2. Run `DAUNTLESS_SHIP=Cord_AnimateTest DAUNTLESS_MISSION=engine.dev_missions.ship_preview ./build/dauntless --developer` and fly back from the cube.
   3. Expect see-through faces, a white glow "1", and the grey animated digit, as in the BC video.
2. **E1M2:** the MiscEng comm-screen set. Judge it against BC's intended look, not against today's.
3. **E8M2:** the Sovereign engineering set, judged the same way.
4. **A stock ship scene:** looks unchanged.

## 9. Left to the builder

- Sort granularity and implementation.
- How glow independence is achieved (§6.2).
- The shadow choice (§6.3).
- Exactly where in the bridge pass blended shapes draw.
- Whether to honour the alpha-test function in the bridge pass (§4).
