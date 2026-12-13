# Bridge ORM Maps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The bridge PBR path reads roughness and metalness from one packed `<stem>_orm.tga` (G roughness, B metalness, R occlusion stored but unread) instead of `<stem>_rough.tga` + `<stem>_metal.tga`, and every existing map is converted.

**Architecture:** One `Orm` material slot and one sibling probe replace the two roughness/metalness slots and probes. The bridge shader samples one map on unit 5; unit 6 is freed. A small Pillow script packs the old maps.

**Tech Stack:** C++ (assets loader, renderer, gtest), GLSL (`bridge.frag`), Python 3.11 + Pillow (converter, pytest).

**Spec:** `docs/superpowers/specs/2026-12-12-bridge-orm-maps-design.md`

## Global Constraints

- Work only in the worktree `.claude/worktrees/bridge-orm` on branch `feat/bridge-orm`. Never commit to `main`.
- Banned git: `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Stage with explicit paths. Commit with `git commit -F <file>`.
- Run only the focused tests named in each task. Never a whole pytest suite, never `scripts/gate_merge.sh` or `scripts/gate_full.sh`. An empty pytest file list runs the whole suite: always name files.
- Build with a job count: `cmake --build build -j 6`. Never a bare `-j`. Never change `CMAKE_BUILD_TYPE`.
- No `game` or `sdk` path segment spelled in code; no path captured at import (`tests/unit/test_path_indirection.py`).
- Sibling lookup keeps the interior policy unchanged: stock albedo → only the replacements overlay; mod albedo → the folder beside it.
- Channel order, verbatim from the spec: **R occlusion, G roughness, B metalness.** R is never sampled on this branch.
- `_rough` and `_metal` siblings are no longer read. No fallback.
- Per channel the first hit wins: map, then per-shape override, then default (roughness 1, metalness 0).
- Do not launch the game. Mark does the in-game check.

## Review Focus

1. **A material with no ORM map** gets the white fallback bound on unit 5. It must resolve to the override or the default, never roughness 1 / metalness 1 from the white texel. (Task 2 test `NoOrmMapUsesOverrideThenDefault`.)
2. **Occlusion must not leak into the picture.** Two ORM maps that differ only in R must render identically. (Task 2 test `OrmOcclusionChannelIsNotRead`.)
3. **A roughness-only or metalness-only source** must pack the missing channel as the default (metalness 0, roughness 255), not as whatever the fallback was. (Task 1 tests.)
4. **Stems with spaces and upper-case extensions** (`Map 16_rough.tga`, `cons_side.TGA`) must convert and be found by the loader. (Task 1 test `test_stem_with_space_and_upper_ext`; the loader's `sibling_map_filename` test in Task 2.)
5. **A leftover `_rough` / `_metal` file** beside an albedo must be ignored by the loader, not bound and not warned about. (Task 2 test `OldRoughAndMetalSiblingsAreIgnored`.)

---

## Before Task 1: worktree setup

The worktree exists but has no build. From `.claude/worktrees/bridge-orm`:

```bash
cp ../../../settings.json .
uv sync --extra dev
```

Then configure and build exactly as the main checkout's `build/CMakeCache.txt` is configured: read `CMAKE_BUILD_TYPE`, `Python3_EXECUTABLE`, `Python3_ROOT_DIR`, `Python3_FIND_FRAMEWORK`, `Python3_FIND_STRATEGY` from `../../../build/CMakeCache.txt` and pass the same values, with `Python3_EXECUTABLE` pointing at this worktree's `.venv/bin/python`. Then `cmake --build build -j 6`. Do not symlink `build/`.

---

### Task 1: The converter, `tools/textures/pack_orm.py`

**Files:**
- Create: `tools/textures/__init__.py` (empty), `tools/textures/pack_orm.py`
- Test: `tests/tools/test_pack_orm.py`

**Interfaces:**
- Produces:
  - `pack_folder(folder: pathlib.Path) -> list[pathlib.Path]`: for every stem in `folder` with a `<stem>_rough.<ext>` and/or `<stem>_metal.<ext>` (extension matched case-insensitively as `.tga`), writes `<stem>_orm.tga` and returns the written paths, sorted. Skips (does not write, does not return) a stem whose `_orm` file already exists. Raises `ValueError` naming the stem when the two source maps differ in size.
  - `verify(orm: pathlib.Path, rough: pathlib.Path | None, metal: pathlib.Path | None) -> bool`: true when the ORM's G equals `rough`'s red channel and B equals `metal`'s red channel pixel for pixel (a `None` source checks against the default: G 255, B 0).
  - CLI: `python -m tools.textures.pack_orm <folder> [--verify-only]`. Prints one line per stem. `--verify-only` writes nothing and exits 1 if any stem with an `_orm` and an old map fails `verify`.

- [ ] **Step 1: Write the failing tests** in `tests/tools/test_pack_orm.py`. Build tiny RGBA TGAs with Pillow in `tmp_path`.

```python
def test_packs_red_channels_into_g_and_b(tmp_path):
    # rough: R=40, G=41, B=42 (tinted on purpose); metal: R=200
    # -> orm pixel == (255, 40, 200)

def test_rough_only_packs_metal_zero(tmp_path):
    # only x_rough.tga (R=90) -> orm pixel == (255, 90, 0)

def test_metal_only_packs_rough_255(tmp_path):
    # only x_metal.tga (R=30) -> orm pixel == (255, 255, 30)

def test_existing_orm_is_never_overwritten(tmp_path):
    # x_orm.tga pre-written with (7, 8, 9); pack_folder returns [] and the
    # file's bytes are unchanged

def test_size_mismatch_raises_naming_the_stem(tmp_path):
    # 4x4 rough, 8x8 metal -> pytest.raises(ValueError, match="x")

def test_stem_with_space_and_upper_ext(tmp_path):
    # "Map 16_rough.TGA" -> writes "Map 16_orm.tga"

def test_output_is_24_bit_rgb_same_size(tmp_path):
    # Image.open(orm).mode == "RGB" and .size == source size

def test_verify_true_after_pack_false_after_tamper(tmp_path):
    # verify(...) is True on a fresh pack; rewrite the orm with G+1 -> False
```

- [ ] **Step 2: Run, expect failure**

Run: `uv run pytest tests/tools/test_pack_orm.py -q`
Expected: FAIL, `ModuleNotFoundError: tools.textures`

- [ ] **Step 3: Implement** `pack_folder`, `verify` and the CLI with Pillow. Take channel 0 of each source via `Image.open(p).convert("RGBA").split()[0]`; merge `("RGB", (white, rough_r, metal_r))`; save with `compression="tga_rle"`. Paths come from the argument only; no module-level path.

- [ ] **Step 4: Run, expect pass**

Run: `uv run pytest tests/tools/test_pack_orm.py tests/unit/test_path_indirection.py -q`
Expected: PASS

- [ ] **Step 5: Commit** `tools/textures/__init__.py tools/textures/pack_orm.py tests/tools/test_pack_orm.py`, message `feat(tools): pack_orm converts _rough/_metal maps to one _orm texture`.

---

### Task 2: Loader, bridge pass and shader read `_orm`

These compile together (removing the two slots breaks every reader), so they are one task.

**Files:**
- Modify: `native/src/assets/include/assets/material.h` (`StageSlot`, its comment)
- Modify: `native/src/assets/src/material_build.h`, `material_build.cc` (sibling sink)
- Modify: `native/src/assets/src/model_build.cc` (probe table near line 344, `probe_count`, the Lottie set-aside index), `model_build.h`, `native/src/assets/include/assets/cache.h` (comments)
- Modify: `native/src/host/model_identity_maps.cc`
- Modify: `native/src/renderer/bridge_pass.cc` (map binding near line 273, sampler setup near line 479)
- Modify: `native/src/renderer/shaders/bridge.frag`
- Test: `native/tests/assets/cpu/model_build_test.cc`, `native/tests/host/model_identity_maps_test.cc`, `native/tests/renderer/bridge_pbr_frame_test.cc`

**Interfaces:**
- Produces:
  - `assets::Material::StageSlot::Orm` replaces `Roughness` and `Metalness` (same position in the enum; `Emissive…` follow).
  - `sibling_orm_for_image` replaces `sibling_rough_for_image` and `sibling_metal_for_image` everywhere they appear.
  - Probe table order: `_normal`, `_orm`, then the four emissive suffixes. `probe_count` is `6` interior, `2` otherwise. The Lottie set-aside test `pi >= 3` becomes `pi >= 2`.
  - Shader: `uniform sampler2D u_orm_map;` on unit 5 and `uniform int u_has_orm_map;` replace `u_rough_map`, `u_metal_map`, `u_has_rough_map`, `u_has_metal_map`. `channel()` gains a component argument: `float channel(int has_map, sampler2D map, int comp, float override_v, float dflt)` returning `texture(map, v_uv)[comp]` when `has_map != 0`. Roughness passes `1`, metalness passes `2`. Nothing passes `0`.
  - Unit 6 is no longer bound or declared.
  - `mesh_identity_maps(...)`: `roughness` and `metalness` are both true exactly when the `Orm` stage has a texture. The Python-facing keys do not change.
  - `renderer::BridgeDebugView::Roughness` / `Metalness` are unchanged.

- [ ] **Step 1: Update and add the failing tests.**

`model_build_test.cc`: every `_rough` / `_metal` fixture file becomes `_orm` and every `S::Roughness` / `S::Metalness` assertion becomes `S::Orm`, keeping each test's meaning (found beside the albedo; `-1` with no file; stock albedo takes the overlay's map and ignores the mod's; mod albedo takes its own and ignores the overlay's). In the two policy tests, write the "must be ignored" and the "must be used" file both as `hull_ID_orm.tga` in their two folders and assert on which texture was bound by giving them different sizes. Add:

```cpp
TEST(ModelBuild, OldRoughAndMetalSiblingsAreIgnored) {
    // hull_ID_rough.tga and hull_ID_metal.tga beside the albedo, no _orm
    // -> stages[S::Orm].texture_index == -1, and model.textures holds only
    //    the textures it holds with no sibling files at all
}
```

Update the `sibling_map_filename` cases to `"_orm"` (`"Map 3.tga"` → `"Map 3_orm.tga"`, `"wall_glow.TGA"` → `"wall_orm.TGA"`), and the "derived maps are never probed" suffix list near line 1040 to `{"_emissive", "_orm", "_normal"}`.

`model_identity_maps_test.cc`: the helper sets `S::Orm`; assert `roughness` and `metalness` are both true with it and both false without.

`bridge_pbr_frame_test.cc`: every `set_map(StageSlot::Metalness, {m,m,m,1})` becomes `set_map(StageSlot::Orm, {1, r, m, 1})` and every `Roughness` map likewise, keeping the tested values (a test that set only metalness uses roughness `1.0` in G, the default; one that set only roughness uses metalness `0.0` in B). Add:

```cpp
TEST_F(BridgePbrFrame, OrmMapDrivesRoughnessFromGreenAndMetalnessFromBlue) {
    set_map(S::Orm, {0.0f, 0.5f, 1.0f, 1.0f});
    // Roughness debug view reads 0.5 (±2/255); Metalness debug view reads 1.0
}
TEST_F(BridgePbrFrame, OrmOcclusionChannelIsNotRead) {
    // render with Orm {0, 0.5, 0, 1}, then with {1, 0.5, 0, 1}, PBR on,
    // default view: the two frames are pixel-identical
}
TEST_F(BridgePbrFrame, NoOrmMapUsesOverrideThenDefault) {
    // no Orm map: Roughness view reads 1.0 and Metalness view 0.0;
    // with overrides (0.3, 0.7): reads 0.3 and 0.7
}
```

- [ ] **Step 2: Build, expect compile failure** on `StageSlot::Orm`.

Run: `cmake --build build -j 6`

- [ ] **Step 3: Implement** the interface changes above. Update the comments that name `_rough` / `_metal` in `material.h`, `material_build.h`, `model_build.h`, `model_build.cc`, `cache.h`, `bridge_pass.cc` and `bridge.frag` to say `_orm` and the channel layout. In `bridge_pass.cc` the "bound on EVERY draw" comment lists units 1 and 5 only.

- [ ] **Step 4: Build and run the focused tests.**

Run: `cmake --build build -j 6`, then find the three binaries' ctest names with `ctest --test-dir build -N | grep -i -E "ModelBuild|ModelIdentity|BridgePbr"` and run them with `ctest --test-dir build -R "<that pattern>" -j 4 --output-on-failure`.
Expected: all pass, none skipped that passed before.

Then: `grep -rn "Roughness\b\|Metalness\b\|_rough\|_metal\|u_metal_map\|u_rough_map" native/src | grep -v "BridgeDebugView\|F_schlick_rough\|roughness_var\|u_p_roughness\|pbr_metallic_roughness\|u_roughness\|rough_override\|metal_override"`
Expected: no line that names the old slots, suffixes or samplers.

- [ ] **Step 5: Commit** the files listed above, message `feat(bridge): read roughness and metalness from one _orm map`.

---

### Task 3: Convert the content, update the docs

**Files:**
- Create: `native/assets/replacements/data/Models/Sets/DBridge/High/{Map 16,Map 20,Map 27}_orm.tga`, `.../EBridge/High/wallpanel_H_orm.tga`
- Delete: `.../DBridge/High/{Map 16,Map 20,Map 27}_rough.tga`, `.../EBridge/High/wallpanel_H_{rough,metal}.tga`
- Modify: `CLAUDE.md` (the Bridge PBR row: `<stem>_rough/_metal/_normal` → `<stem>_orm` (R occlusion unread, G roughness, B metalness) `/_normal`; add `tools/textures/pack_orm.py`), `docs/superpowers/specs/2026-10-08-bridge-emitters-spike-design.md` §9.2 (one dated note that the pair became `_orm`, pointing at this spec)

**Interfaces:**
- Consumes: `python -m tools.textures.pack_orm <folder> [--verify-only]` from Task 1.

- [ ] **Step 1: Convert the tracked maps.** In the worktree:

```bash
uv run python -m tools.textures.pack_orm "native/assets/replacements/data/Models/Sets/DBridge/High"
uv run python -m tools.textures.pack_orm "native/assets/replacements/data/Models/Sets/EBridge/High"
uv run python -m tools.textures.pack_orm --verify-only "native/assets/replacements/data/Models/Sets/DBridge/High"
uv run python -m tools.textures.pack_orm --verify-only "native/assets/replacements/data/Models/Sets/EBridge/High"
```

Expected: four `_orm` files written; both verify runs exit 0.

- [ ] **Step 2: Remove the old tracked maps** with `git rm` on the five explicit paths, and `git add` the four new ones.

- [ ] **Step 3: Update the docs** as listed. Run `uv run pytest tests/docs -q`. Expected: PASS.

- [ ] **Step 4: Commit**, message `content(bridges): pack roughness and metalness into _orm maps`.

- [ ] **Step 5: Convert Mark's untracked EBridge maps in the MAIN checkout.** These files are uncommitted and git cannot restore them, so the order is fixed: pack, verify, then delete only what verified. Run from the worktree (so the worktree's script is used) against the main checkout's folder `<main>/native/assets/replacements/data/Models/Sets/EBridge/High`:

  1. `pack_orm <that folder>`: writes `alcovecolor_orm.tga` and `wallcolor_orm.tga`; skips `crew_chair` (its `_orm` exists) and reports `wallpanel_H` as it finds it.
  2. `pack_orm --verify-only <that folder>`: must exit 0, covering `alcovecolor`, `wallcolor` and `crew_chair` (Mark's own bake against his old pair).
  3. Only for stems that verified, delete exactly these six files with `rm` on explicit paths: `alcovecolor_rough.tga`, `alcovecolor_metal.tga`, `wallcolor_rough.tga`, `wallcolor_metal.tga`, `crew_chair_rough.tga`, `crew_chair_metal.tga`. A stem that fails verification keeps its pair; report it.
  4. Leave the main checkout's tracked `wallpanel_H_rough/_metal.tga` and DBridge `_rough` files alone: they go when the branch merges. If step 1 wrote `_orm` files for them in the main checkout, remove those new files so the merge does not collide with untracked copies.

  Nothing here is committed: the main checkout stays on `main`.

- [ ] **Step 6: Hand to Mark for the in-game check.** The new loader only exists in this worktree's build, and Mark's EBridge textures only exist in the main checkout. Report both facts and ask how he wants to check (the spec's check: DBridge and EBridge unchanged with Bridge PBR on; debug views 6 and 7 show the same maps as before). Do not launch the game.
