# Bridge shape diff: added shapes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A bridge mesh fix can add new shapes (plain, or Blender `.NNN` copies of a stock shape), so Mark's reworked EBridge export loads in game as Blender shows it.

**Architecture:** A new `added_shapes` key carries a BSA1 blob. `apply_mesh_fix` appends a NiTriShapeData + NiTriShape pair per added shape, links it under its parent node and marks it in `nif::File::added_shape_blocks`. The model builder gives added shapes their own texture only. The Python diff tool classifies edit objects by exact name, encodes added shapes with references (never absolute positions), and verifies through the real loader.

**Tech Stack:** C++20 (native/src/assets, gtest), pybind11 host bindings, Python 3.11 tool (pytest).

**Spec:** `docs/superpowers/specs/2026-11-18-bridge-shape-diff-added-shapes-design.md` (read it first; base spec `2026-10-09-bridge-shape-diff-design.md` §5.3, §6.1, §6.2 and §11).

## Global Constraints

- Work in `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/ebridge-shape-diff`, branch `worktree-ebridge-shape-diff`.
- ⛔ Never run `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Stage explicit paths. Commit with `git commit -F <file in the scratchpad>`, message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- ⛔ Run only the focused test files named in each task. Never a whole suite, never `scripts/gate_*.sh`.
- Build: `cmake --build build -j 8` (never a bare `-j`).
- Python: `env -u VIRTUAL_ENV PYTHONPATH=build/python uv run pytest -q <files>`.
- C++ tests: `DAUNTLESS_GAME_DIR="/Users/mward/Documents/Star Trek Bridge Commander/game" ctest --test-dir build -R "<regex>"` (the env var makes asset-backed tests run, not skip).
- Payload posture: positions are kind 1 (on an original) or kind 2 (original + offset); the encoder never writes kind 0. A UV equal to any original's is a reference.
- A fix with no `added_shapes` must load exactly as before (committed DBridge fix `native/assets/mesh_fixes/dbcdbd4a43dc5a56.json`).
- Never commit `native/assets/mesh_fixes/c4fd03a51bb99bae.json` (EBridge) before Mark's in-game check.
- New C++ test files go in `native/tests/assets/CMakeLists.txt` beside `cpu/mesh_fix_texture_test.cc`.

## Review Focus

1. A copy whose template is also `--delete`d still takes the template's parent, transform and non-texture properties (read from the unmodified file). Test: Task 2 `CopyOfEmptiedTemplateKeepsItsParentAndProperties`.
2. An added copy whose template carries a NiTextureProperty and whose ancestor carries a NiMultiTextureProperty builds with the op's albedo and no glow stage. Test: Task 3 `AddedShapeIgnoresInheritedTextureStages`.
3. Adding one more object in Blender renumbers later added shapes; their Bridge Editor entries must still match by name. Test: Task 8 `test_added_shape_matches_by_name_after_renumbering`.
4. Real NIFs have non-identity link ids; an added shape's links must be fresh ids and its parent's new child link must resolve. Test: Task 2 `AppendsWithFreshLinkIdsOnRealIds`.
5. An added object with a face corner lacking a UV is refused naming the object, not crashing. Test: Task 6 `test_added_object_corner_without_uv_is_refused`.

---

### Task 1: Decode BSA1 and parse `added_shapes`

**Files:**
- Modify: `native/src/assets/include/assets/mesh_fix.h`, `native/src/assets/src/mesh_fix.cc` (beside `decode_shape_edits`, `parse_mesh_fix`)
- Test: `native/tests/assets/cpu/mesh_fix_parse_test.cc`

**Interfaces:**
- Produces:
  ```cpp
  struct AddedShapeVertex { ShapeEditPos pos; ShapeEditUv uv0; };
  struct AddedShape {
      std::uint8_t kind = 0;                  // 0 plain, 1 copy
      std::uint32_t template_block = 0xFFFFFFFF;
      std::string name;
      std::vector<AddedShapeVertex> vertices;
      std::vector<std::array<std::uint16_t, 3>> triangles;
  };
  // MeshFix gains: std::vector<AddedShape> added_shapes;
  std::optional<std::vector<AddedShape>> decode_added_shapes(std::string_view bytes, std::string* error);
  ```

- [ ] **Step 1: Write the failing tests** (`MeshFixParse.*`)
  - `AddedShapesGoldenDecodes`: `kGoldenBsa1B64` =
    `QlNBMQIAAQcAAAALAGIwMDA3X3guMDAxAwABAAEHAAAAAAAAAACAPgAAQD8CBwAAAAEAAAAAPwAAAAAAAAAAAQcAAAABAAEDAAAAAgABAwAAAAIAAAABAAIAAP////8DAG5ldwMAAQACAwAAAAAAAACAPwAAAEAAAEBAAAAAAAAAAAAAAQMAAAABAAAAAIA/AAAAAAEDAAAAAgAAAAAAAAAAgD8AAAEAAgA=`
    decodes to two shapes:
    - shape 0: kind 1, template 7, name `"b0007_x.001"`; v0 pos ref (7,0), uv literal (0.25, 0.75); v1 pos ref (7,1) + delta (0.5,0,0), uv ref (7,1); v2 pos ref (3,2), uv ref (3,2); triangles `{(0,1,2)}`;
    - shape 1: kind 0, template 0xFFFFFFFF, name `"new"`; v0 pos ref (3,0) + delta (1,2,3), uv (0,0); v1 pos ref (3,1), uv (1,0); v2 pos ref (3,2), uv (0,1); triangles `{(0,1,2)}`.
  - `AddedShapesRefusals`: bad magic, kind byte 2, position kind 3, truncated by one byte, one trailing byte, each returning nullopt with an `added_shapes:` message.
  - `FileWithOnlyAddedShapesParses`: `{"format":1,"added_shapes":"<golden>"}` parses; the "has none of" message now lists `"added_shapes"` too.
- [ ] **Step 2: Build and run, expect FAIL** — `cmake --build build -j 8 && ctest --test-dir build -R "MeshFixParse"` (compile error: `decode_added_shapes` undeclared).
- [ ] **Step 3: Implement** `decode_added_shapes` with `PayloadReader` and the BSD2 kind rules (position kinds 0..2, uv kinds 0..1); name is `u16 len` + bytes. Wire `added_shapes` into `parse_mesh_fix` like `smoothing`.
- [ ] **Step 4: Run, expect PASS** — same command; all `MeshFixParse` cases pass.
- [ ] **Step 5: Commit** — `feat(mesh-fix): decode BSA1 added shapes`.

### Task 2: Append added shapes in `apply_mesh_fix`

**Files:**
- Modify: `native/src/nif/include/nif/file.h` (field), `native/src/assets/src/mesh_fix.cc` (`apply_mesh_fix`, `RefResolver`, `validate_texture`, `validate_smoothing`)
- Create: `native/tests/assets/cpu/mesh_fix_added_shape_test.cc`; register in `native/tests/assets/CMakeLists.txt`

**Interfaces:**
- Consumes: Task 1 `AddedShape`, `MeshFix::added_shapes`.
- Produces: `std::vector<std::uint32_t> nif::File::added_shape_blocks;` — NiTriShape block indices of added shapes, ascending; set by `apply_mesh_fix` only (like `NiTriShapeData::authored_edges`). Added shape k → NiTriShapeData `N + 2k`, NiTriShape `N + 2k + 1` (N = block count of the unmodified file).

Rules (spec §5, §6): validate everything first, mutate only when all ops pass.
- Copy (kind 1): template is a NiTriShape with a parent NiNode (`parent_of`), all read from the unmodified file. New shape: parent = template's parent; local transform = template's (translation, rotation, scale); `property_links` = template's own minus links resolving to NiTextureProperty / NiMultiTextureProperty.
- Plain (kind 0): template must be 0xFFFFFFFF; parent = block 0 (must be a NiNode); local transform = inverse of block 0's local T·R·S; no property links.
- Name: non-empty, unique among added shapes, not equal to any stock NiTriShape name. `av.flags` = 0x0004 (as every stock bridge shape).
- Data: `has_vertices`, one UV set (`data_flags` = 1, `has_uv`), no normals, no colours; bound centre/radius as `apply_edit` computes them; n_vertex 1..65535, n_triangle ≥ 1, each triangle index < n_vertex, no repeated index, area > 1e-10 (same rule as `validate_edit`).
- Positions resolve with `RefResolver` into the new shape's frame: add `std::string position(const ShapeEditPos&, const glm::dmat4& target_world, glm::vec3* out)`; target world = `nif_block_world(file, template)` for a copy, identity for plain.
- Link ids: fresh, as `apply_texture` hands them out (identity files: link == index). Append the NiTriShape's link to the parent's `child_links`.
- Order: merges, shape edits, **added shapes**, smoothing, textures. `shape_edits` naming a block ≥ N is refused. `textures` / `smoothing` may name an added NiTriShape (N + 2k + 1); smoothing's `vertex_count` must equal that shape's n_vertex.

- [ ] **Step 1: Write the failing tests** (`MeshFixAddedShape.*`, synthetic files built in the test like `mesh_fix_texture_test.cc` does)
  - `PlainShapeAppendsDataThenShapeUnderRoot`: blocks N and N+1 are NiTriShapeData / NiTriShape; name set; root's `child_links` gains the new link; `added_shape_blocks == {N+1}`; `nif_block_world(file, N+1)` is identity (within 1e-6) with a non-identity root transform.
  - `CopyTakesTemplateParentTransformAndNonTextureProperties`: template with material + alpha + texture property → copy's links are material + alpha only; parent = template's parent; world == template's world.
  - `CopyOfEmptiedTemplateKeepsItsParentAndProperties`: same fix also has a shape edit removing every triangle of the template → copy still matches the template's original parent/links.
  - `AppendsWithFreshLinkIdsOnRealIds`: non-identity `block_ids`; new ids = max+1, max+2; parent link resolves via `index_of`.
  - `PositionsResolveIntoTheNewFrame`: kind-1 ref to a vertex of a translated shape lands at its model-space position for a plain shape.
  - `TextureAndSmoothingMayNameAnAddedShape`: texture op on N+1 binds; smoothing record with vertex_count = n_vertex accepted, wrong count refused.
  - Refusals, one test each, file left byte-unchanged (`blocks.size()`, root child count): template not a NiTriShape; template without parent; plain with template ≠ 0xFFFFFFFF; empty name; duplicate added name; name equal to a stock shape's; triangle index out of range; zero-area triangle; shape edit naming block ≥ N.
  - `NoAddedShapesLeavesFileAsBefore`: a fix with only a texture op → `added_shape_blocks` empty, block count as today.
- [ ] **Step 2: Build and run, expect FAIL** — `cmake --build build -j 8 && ctest --test-dir build -R "MeshFixAddedShape"`.
- [ ] **Step 3: Implement** per the rules above (`validate_added` → plan; `apply_added` after edits; reset `file.root` after appending, as the texture path does).
- [ ] **Step 4: Run, expect PASS** — `ctest --test-dir build -R "MeshFix"` (all mesh-fix suites, including asset-backed `AssetCacheMeshFix.EveryCommittedFixApplies`, with `DAUNTLESS_GAME_DIR` set).
- [ ] **Step 5: Commit** — `feat(mesh-fix): append added shapes`.

### Task 3: Added shapes take only their own texture

**Files:**
- Modify: `native/src/assets/src/model_build.cc` (`gather_material_inputs` ~526-592 and its caller ~1134), `native/src/assets/include/assets/mesh.h` (flag)
- Test: `native/tests/assets/cpu/model_build_test.cc`

**Interfaces:**
- Consumes: `nif::File::added_shape_blocks` (Task 2).
- Produces: `bool Mesh::added() const noexcept; void Mesh::set_added(bool) noexcept;` set by build_model for meshes built from an added shape.

Rule: for a shape in `added_shape_blocks`, `consider()` on ANCESTOR links skips NiTextureProperty and NiMultiTextureProperty; its own links are read as today. Every other shape is unchanged.

- [ ] **Step 1: Write the failing tests**
  - `AddedShapeIgnoresInheritedTextureStages`: parent node carries a NiMultiTextureProperty (Base + Glow images); added copy with its own texture op → material's Base texture is the op's image, Glow stage empty, `mesh.added()` true.
  - `StockSiblingUnderSameNodeUnchanged`: a stock shape under the same node keeps Base + Glow from the multi-texture; `added()` false.
- [ ] **Step 2: Build and run, expect FAIL** — `ctest --test-dir build -R "ModelBuild"`.
- [ ] **Step 3: Implement** (pass `bool added` into `gather_material_inputs`; `std::binary_search` on `added_shape_blocks`).
- [ ] **Step 4: Run, expect PASS** — `ctest --test-dir build -R "ModelBuild|MeshFix"`.
- [ ] **Step 5: Commit** — `feat(model-build): added shapes take only their own texture`.
- [ ] **Step 6: Report only (no code change, spec §9):** does a STOCK shape's texture op lose to an inherited NiMultiTextureProperty Base stage today? Say whether any node in the EBridge or DBridge NIF carries a NiMultiTextureProperty above a shape the committed fixes retexture. Put the answer in the task report; fixing it is out of scope.

### Task 4: Host bindings report added shapes

**Files:**
- Modify: `native/src/host/host_bindings.cc` (`nif_shapes_impl` ~3530, `model_identity` ~19892, new `nif_block_count`)
- Test: `tests/tools/test_shape_diff_added.py` (create)

**Interfaces:**
- Produces:
  - `nif_shapes(...)` dicts gain `"added": bool`.
  - `model_identity(...)` mesh dicts gain `"added": bool` (from `Mesh::added()`); document it in the binding's docstring.
  - `_dauntless_host.nif_block_count(nif_abs_path: str) -> int | None` — block count of the unmodified file.

- [ ] **Step 1: Write the failing tests** (asset-backed: skip when the EBridge NIF can't be found via `engine.paths.game_asset`)
  - `test_nif_block_count_matches_stock_ebridge`: positive int; > the largest `block` in `nif_shapes(path)`.
  - `test_nif_shapes_reports_an_added_shape`: hand-built fix JSON with `added_shapes` = `payload.encode_added_b64` is not available yet, so build the BSA1 bytes in the test with `struct` (one plain triangle: three kind-1 refs to vertices 0,1,2 of the first stock shape, literal UVs) → `nif_shapes(path, fix)` lists a shape with `"added": True`, block N+1, name `"t"`; every stock dict has `"added": False`.
- [ ] **Step 2: Build and run, expect FAIL** — `cmake --build build -j 8 && <pytest> tests/tools/test_shape_diff_added.py`.
- [ ] **Step 3: Implement** the three bindings.
- [ ] **Step 4: Run, expect PASS**.
- [ ] **Step 5: Commit** — `feat(host): report added shapes to the shape-diff tool`.

### Task 5: Encode BSA1 in Python

**Files:**
- Modify: `tools/shape_diff/payload.py`
- Test: `tests/tools/test_shape_diff_added.py`

**Interfaces:**
- Produces:
  ```python
  def encode_added(shapes: list) -> bytes      # "BSA1"
  def encode_added_b64(shapes: list) -> str
  # shape dict: {"kind": 0|1, "template": int|None, "name": str,
  #              "vertices": [(pos: Ref, uv0: Ref|(u, v))], "triangles": [(a, b, c)]}
  ```
  Positions go through the existing `_position` (refuses literals); UVs through `_uv`. `template` None ↔ 0xFFFFFFFF; kind 1 requires an int.

- [ ] **Step 1: Write the failing tests**
  - `test_added_payload_matches_cpp_golden`: the two Task 1 shapes → base64 equals `kGoldenBsa1B64` exactly.
  - `test_added_payload_refuses_literal_position` and `..._refuses_copy_without_template`, `..._refuses_name_over_65535_bytes`.
- [ ] **Step 2: Run, expect FAIL** (`AttributeError: encode_added`).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** — `feat(shape-diff): encode added shapes`.

### Task 6: Classify edit objects and diff added objects

**Files:**
- Modify: `tools/shape_diff/match.py` (`NifIndex`, `with_deletions`, `diff`), `tools/shape_diff/obj_io.py` only if a helper is needed
- Test: `tests/tools/test_shape_diff_added.py`

**Interfaces:**
- Consumes: `payload.Ref`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class AddedObject:  name: str; kind: int; template: int | None   # in match.py
  def classify(base_objs: dict, edit_objs: dict, delete=()) -> tuple[dict, list[AddedObject], list[str]]
      # (stock name -> block, added objects sorted by name, names of face-less edit objects skipped)
  NifIndex.nearest(p) -> Ref                  # nearest original anywhere; ties lowest (block, vertex)
  NifIndex.uv_ref_any(uv, pos_ref, p) -> Ref | None
      # pos_ref's own UV, else lowest (block, v) AT p with that UV, else lowest (block, v) anywhere
  def diff_added(obj: AddedObject, mesh, shapes_by_block: dict, index: NifIndex,
                 texture_dirs, flipbook_fps=5.0) -> dict
      # {"kind","template","name","vertices","triangles","albedo"[, "flipbook"]}
  ```
  `diff(...)` keeps its signature and return shape for stock edits and additionally returns added records: `diff(...) -> (edits, added)` when not partial, `(edits, added, skipped)` when partial. Update every caller (`tools/bridge_shape_diff.py`) in this task.

Rules (spec §4, §5, §6):
- Exact name ⇒ stock; `<base name>.NNN` ⇒ copy of that block; else plain. Missing base objects need `--delete` (message names where its vertices went: the up-to-3 edit objects holding most of its positions). `block_of` is no longer called on edit names.
- Frame: copy → `frames.affine_inverse(template["world"])`; plain → identity.
- Vertices: one per distinct (position, UV) corner; position = `index.position_ref` (target = template or None) else `Ref(nearest, delta)` with the delta in the new frame; UV via `uv_ref_any`, else literal. A corner with no UV ⇒ refused. N-gons via `triangulate.ear_clip`; zero-area handling as `_added_triangles`.
- Albedo: as `_albedo_op` against "no base" (always recorded); faces with no material take the object's single albedo with a printed note `"<name>: N faces with no material take <albedo>"`; two or more albedos ⇒ refused.
- `--partial`: a refused added object goes to `skipped`; if it absorbed a `--delete`d block (≥1 of that block's base positions within POS_TOL of the object's), the whole run is refused naming both.
- Warning (record key `"duplicates"`, not encoded): an added object whose every triangle coincides with a stock shape's.

- [ ] **Step 1: Write the failing tests** (synthetic `ObjMesh` and shape dicts, as in `test_shape_diff.py`)
  - `test_classify_exact_copy_and_plain_names`: `b0007_x` stock, `b0007_x.001` copy of 7, `b0008_Box36` plain (even though block 8 exists), `empty` (no faces) skipped.
  - `test_missing_base_object_names_where_it_went`.
  - `test_added_positions_are_refs_never_literals` and `test_added_uv_reuses_any_original_uv`.
  - `test_copy_positions_are_in_the_template_frame` (template with a translated world).
  - `test_faces_without_material_take_the_single_albedo` (note printed) and `test_two_albedos_in_an_added_object_are_refused`.
  - `test_added_object_corner_without_uv_is_refused`.
  - `test_partial_refuses_run_when_skipped_object_absorbed_a_delete`.
  - `test_added_records_are_sorted_by_name`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.** `NifIndex.nearest` must stay fast on EBridge (~10k originals, ~4k added vertices): use the existing `_grid` cells, widening rings until a hit, then the exact minimum.
- [ ] **Step 4: Run, expect PASS** — `tests/tools/test_shape_diff_added.py tests/tools/test_shape_diff.py tests/tools/test_shape_diff_smoothing.py`.
- [ ] **Step 5: Commit** — `feat(shape-diff): classify and diff added objects`.

### Task 7: Write, verify and report added shapes in `bridge_shape_diff`

**Files:**
- Modify: `tools/bridge_shape_diff.py` (`make_fix_dict`, `build_fix`, `_summary`, `main`), `tools/shape_diff/verify.py` (`check`, `run`), `tools/shape_diff/smoothing.py` only if records need the added blocks
- Test: `tests/tools/test_shape_diff_added.py`

**Interfaces:**
- Consumes: Task 4 `nif_block_count`, `"added"`; Task 5 `encode_added_b64`; Task 6 `diff` / `classify` / `diff_added`.
- Produces: fix dict key `"added_shapes"` (base64), written only when non-empty; `textures` entries for added shapes at block `N + 2k + 1`; smoothing records for added shapes at the same block; `verify.check(stock_shapes, applied_shapes, edited, albedos=None, added=None, added_objects=None)` where `added_objects` = {block: (name, ObjMesh)}.

Verify rules (spec §8): applied = stock ∪ added (`"added": True`); stock not in the fix unchanged; each added shape `_compare`d to its edit object and its albedo in `textures`; an added shape the fix doesn't declare, or a declared one missing, fails.
CLI: one summary line per added shape (`added <name>: copy of block 72 | plain, V vertices, T triangles, texture X`), the faces-without-material notes, the duplicate warnings, and `--delete` hints.

- [ ] **Step 1: Write the failing tests**
  - `test_build_fix_round_trips_an_added_plain_shape` (asset-backed, EBridge): base export + an edit OBJ with one extra small object textured `stationcolor.tga` → `build_fix` verifies and the fix has `added_shapes`, a `textures` entry at N+1.
  - `test_build_fix_round_trips_a_copy` (asset-backed): edit adds `<stock name>.001` duplicating a stock object moved by +1 on x.
  - `test_verify_refuses_a_wrong_added_triangle` (synthetic, `verify.check` directly).
  - `test_fix_without_added_objects_is_unchanged`: the existing DBridge-style edit produces the same fix dict as before (no `added_shapes` key).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS** — the three shape-diff test files plus `tests/tools/test_mesh_fixes_drift.py`.
- [ ] **Step 5: Commit** — `feat(shape-diff): write and verify added shapes`.

### Task 8: Bridge Editor matches added shapes by name

**Files:**
- Modify: `engine/bridge_editor/lighting_doc.py` (`match_shapes` ~559), `engine/host_io.py` (`model_identity` passes `added` through, decoded like the other fields)
- Test: `tests/unit/test_bridge_lighting_doc.py`

**Interfaces:**
- Consumes: Task 4 mesh dict `"added"`.
- Produces: `match_shapes(doc, meshes)` unchanged signature; an entry whose block does not hold a shape of its name matches the single `added` mesh with exactly that name; the matched entry's stored block is rewritten to the mesh's block when the document is next saved (wherever the editor writes entries back, `lighting_doc.py` ~488-507).

- [ ] **Step 1: Write the failing tests**
  - `test_added_shape_matches_by_name_after_renumbering`: entry `{block: 700, name: "walls_and_pillars"}`, mesh `{block: 702, name: "walls_and_pillars", added: True}` → matched, no warning.
  - `test_stock_shape_does_not_fall_back_to_name`: same with `added: False` → warning, unmatched.
  - `test_ambiguous_added_name_is_not_matched`: two added meshes with that name → warning.
- [ ] **Step 2: Run, expect FAIL** — `<pytest> tests/unit/test_bridge_lighting_doc.py`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS** — `tests/unit/test_bridge_lighting_doc.py tests/unit/test_bridge_editor_preview.py`.
- [ ] **Step 5: Commit** — `feat(bridge-editor): match added shapes by name`.

### Task 9: Generate the EBridge fix from Mark's export and hand over

**Files:**
- Copy: `lm.tga` from `/Users/mward/Documents/Projects/bc_mod_tools/extracted/nemesis_high/Data/Models/Sets/EBridge/modeltwo/` into `native/assets/replacements/data/Models/Sets/EBridge/High/` (Mark's own texture; spec §1)
- Write (do NOT commit): `native/assets/mesh_fixes/c4fd03a51bb99bae.json`
- Modify: `docs/superpowers/specs/2026-10-09-bridge-shape-diff-design.md` §9 (iteration-log row "added shapes, EBridge round 1") and §11 (runbook: added objects, `.NNN` copies); the CLAUDE.md "Bridge shape diff" row (one clause: added shapes, spec 2026-11-18)

- [ ] **Step 1:** Re-export the base: `<python> -m tools.bridge_shape_diff export --nif data/Models/Sets/EBridge/EBridge.nif --out <scratchpad>/base` .
- [ ] **Step 2: Dry run** on `/Users/mward/Documents/dauntless-artwork/Ebridge/EBridge_modded.obj` with `--partial` and `--delete` for every stock object the export no longer has (the tool's message lists them). Read every `skipped`, note and warning; expected: the 14-face note on `walls_and_pillars`, a duplicate warning on `b0292_Normal.001`, the face-less `b0072_Blinking_GlowAlpha.002` skipped, `b0012_ceiling_structure` skipped (flipped face, known).
- [ ] **Step 3:** Fix any tool bug the dry run exposes with a test in the owning task's file before continuing. Then `--write`.
- [ ] **Step 4:** Run `ctest --test-dir build -R "MeshFix"` (with `DAUNTLESS_GAME_DIR`) — `EveryCommittedFixApplies` loads the new EBridge fix.
- [ ] **Step 5:** Commit the docs and `lm.tga` only (explicit paths). Report to Mark with the launch command (`./build/dauntless --developer` from the worktree, Sovereign-class ship) and wait for his in-game check before committing the fix JSON.
