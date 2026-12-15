# Bridge shape diff: added shapes

Status: approved by Mark 2026-11-18 and built (branch `worktree-ebridge-shape-diff`). Reviewed by a
builder check; its four questions are answered here (§1, §4, §5, §6).
Extends `2026-10-09-bridge-shape-diff-design.md` (the base spec; its §11 is
the runbook) and `2026-10-27-bridge-authored-smoothing-design.md`.

## 1. Intent

Mark has reworked the E bridge (`data/Models/Sets/EBridge/EBridge.nif`) in
Blender far past what the fix format can hold. His 2026-11-18 19:50 export
(`~/Documents/dauntless-artwork/Ebridge/EBridge_modded.obj`) adds about 40
objects that have no stock shape behind them:

- two rebuilt surfaces, `walls_and_pillars` (wallcolor.tga, ~1,100 faces)
  and `alcoves` (alcovecolor.tga, ~500 faces), into which 22 stock shapes
  were joined;
- new pieces: `replicator`, `replicator_frames`, an alcove panel set
  (`b0008_Box36`, `b0114_Cylinder07`, `b0159_Box01`, ... with MSD,
  science, engineering, environment, mission ops and control-pad screens),
  step, chase-light and underlight strips;
- `.NNN` objects Blender made by duplicating or separating a stock shape
  (`b0072_Blinking_GlowAlpha.001`, `b0265_walls.001`, ...).

Today the format can only edit shapes that already exist (spec §5.3), and
the tool refuses the export outright ("object 'replicator' is not a shape
export"). The goal: **Mark's export loads in game exactly as Blender shows
it, stored as a diff, with no Blender restructuring asked of him.**

Mark authored all of the new geometry himself (confirmed 2026-11-18), so it
may ship in the public repo. The alcove panel set and its textures
(`controlpad_1`, `MSD_1`, `engineering*_1`, `lm.tga`, ...) come from Mark's
own Sovereign bridge mod (extracted at
`bc_mod_tools/extracted/nemesis_high/.../EBridge/modeltwo/`); Mark confirmed
he made that mod.

## 2. Goals, non-goals, anti-goals

Goals
- A fix can **add new shapes** to a set NIF: their geometry, UV0, albedo
  (plain or flipbook) and authored smoothing.
- An added shape is a real NIF block after the fix applies, so every
  existing consumer works unchanged: model build, interior normal
  generation, authored smoothing, AO, reflection probes, the
  `_emissive`/`_emissive_y`/`_emissive_r`/`_rough`/`_metal`/`_normal`
  texture siblings, Bridge Editor picking, materials and lights.
- A Blender `.NNN` copy of a stock shape keeps that shape's behaviour
  (same parent node and render settings), so e.g. a copy of a Blinking
  GlowAlpha piece still blinks.
- Bridge Editor data on an added shape survives later regenerations.
- The diff tool takes Mark's export as it is.

Non-goals
- Adding NiNodes, transforms, animation, skinning or controllers other than
  the existing flipbook.
- Vertex colours or a second UV set on added shapes. Bridge shaders read
  neither (`bridge.vert` / `bridge.frag` have no vertex-colour input).
- Ship hulls. Fixes still apply to any NIF by hash, but this is designed
  and tested for interior sets only.
- Removing stock shapes. Deleted objects stay `--delete N` (emptied), as
  today.

Anti-goals (a failure even if it works)
- An absolute coordinate in the payload. Base spec §6.2 fix-round-1 posture
  holds for added shapes too: a position is a reference to an original
  vertex, plus an offset when it is not on one.
- Any change to how a fix without added shapes loads or renders. The
  committed DBridge fix must load byte-identically.
- Asking Mark to rename, join or split objects in Blender to suit the tool.

## 3. Approaches considered

1. **Added shapes are real blocks appended to the NIF at load** (chosen by
   Mark 2026-11-18). `apply_mesh_fix` already appends NiImage /
   NiTextureProperty / NiFlipController blocks for texture ops; an added
   shape appends a NiTriShape + NiTriShapeData pair and links it under a
   parent NiNode. Everything downstream sees an ordinary shape.
2. **New geometry as a separate model beside the bridge** (e.g. glTF, which
   the rock catalogue already loads). Simpler to write, but the bridge
   pipeline knows one model: picking, the Bridge Editor, AO, probes,
   smoothing and texture lookup would all need a second-model path, and
   pieces reusing BC vertices would need their own reference scheme.
   Rejected.
3. **Pour new objects into emptied stock shapes** (the round-8 trick). 27
   textures against 22 spare shapes, and spares carry their own glow/alpha
   settings. Rejected.

## 4. How an edit object is classified (diff tool)

Against the base export's object names, each edit object is exactly one of:

| Edit object name | Meaning |
|---|---|
| equals a base object name (`b0265_walls`) | that stock shape, edited as today |
| `<base object name>.NNN` (`b0072_Blinking_GlowAlpha.001`) | **added copy** of that stock shape |
| anything else (`walls_and_pillars`, `b0008_Box36`) | **added plain** shape |

So `b0008_Box36` is no longer read as stock block 8; only an exact name
match is. `obj_io.block_of` stops being the classifier (it raises on
`replicator` today). The object-set check becomes: every base object is
either present by exact name or passed to `--delete`; there is no other
refusal for unknown names. The existing "objects differ" message for a
base object that is missing without `--delete` stays, and should name where
its vertices went (the scratch `objsets.py` analysis: the top edit objects
sharing its positions), since with joins that is the common case.

An edit object with no faces (`b0072_Blinking_GlowAlpha.002`: 1 vertex) is
skipped with a one-line note.

**Faces with no material.** In an object whose other faces all carry one
albedo, faces with no material take that albedo, with a one-line note
naming the object and the count (Mark 2026-11-18: `walls_and_pillars` has 14
such faces, the old `stationcolor.tga` faces of blocks 204/443/445/452/454;
"just assign the wallcolor texture"). An object whose faces carry two or
more albedos is still refused (one albedo per shape).

**`--partial` and absorbed deletions** (my call). A `--delete`d stock shape
whose vertices reappear in an added shape is *absorbed* by it. If `--partial`
skips an added shape that absorbed a deleted shape, the run is refused,
naming both: landing the deletion leaves a hole, and dropping it renders
stock geometry Blender doesn't show. Base spec's "a removal never lands
without its replacement" rule, extended to added shapes.

## 5. What an added shape is in the NIF

Per added shape, `apply_mesh_fix` appends, in this order, before any
texture-op blocks:

- a **NiTriShapeData**: vertices, UV set 0, triangles; no normals, no
  colours (so interior normal generation and authored smoothing apply);
- a **NiTriShape** named after the Blender object (`walls_and_pillars`,
  `b0072_Blinking_GlowAlpha.001`), its data_link on the data block above,
  and a local transform chosen so the tool knows its frame without reading
  any node: a copy takes its template's local transform (so its world is
  the template's world, which `nif_shapes` reports); a plain shape takes
  the inverse of the root's local transform (so its world is model space);

and adds the NiTriShape to its parent NiNode's `child_links`.

**Parent and render settings**
- *Added copy* of stock shape S: parent = S's parent NiNode; the new
  NiTriShape gets **S's own `property_links` except its texture properties**
  (NiTextureProperty, NiMultiTextureProperty), shared not duplicated, so it
  inherits S's material, alpha, z-buffer and vertex-colour settings and its
  place in the node tree (a copy of a Blinking piece still blinks). Its
  albedo comes from its own texture op (§6).
- **An added shape's albedo replaces its whole texture state** (my call):
  no texture stage from the template or any ancestor applies to it, a
  multi-texture Base stage and glow stage included. `material_build` applies
  NiMultiTextureProperty after NiTextureProperty (material_build.cc
  ~323-335), so this needs an explicit rule in the model builder for added
  shapes, not just link order. Glow on new pieces comes from `_emissive*`
  siblings of the new albedo, which is how Mark's textures already work
  (`underlig_emissive_r.tga`, `food_unit_emissive.tga`, ...).
- *Added plain* shape: parent = the scene root (block 0's NiNode), no own
  properties beyond its texture op. It renders with whatever the root
  carries plus its own albedo. The builder confirms what EBridge's root
  carries and that the result is an opaque, depth-tested, lit surface; if
  the root carries nothing, the model builder's defaults apply.

Positions are stored in the new shape's local frame: the template's world
for a copy, model space for a plain shape.

## 6. The fix file

New optional key `added_shapes`: one base64 **BSA1** blob. A fix needs at
least one of `merges` / `shape_edits` / `added_shapes` / `textures` /
`smoothing`. Still `format` 1.

```
char[4]  magic "BSA1"
u16      shape_count
per shape:
  u8     kind                 0 = plain, 1 = copy
  u32    template_block       kind 1: the stock NiTriShape copied (block-array
                              index in the UNMODIFIED file); kind 0: 0xFFFFFFFF
  u16    name_len; u8[name_len] name   (UTF-8, the Blender object name)
  u16    n_vertex, n_triangle
  n_vertex   × { position; uv0 }      position / uv0 exactly as BSD2 (§6.1),
                                      "target-shape-local" = the new shape's frame
  n_triangle × { u16 a, b, c }
```

Positions follow the fix-round-1 posture: kind 1 when on an original vertex
(any stock shape), else kind 2 off the nearest original vertex across the
whole NIF, carried into the new shape's frame. Kind 0 is decoded (as BSD2)
but never written. UV0 uses **BSD2's full reference search** (base spec
§5.3 iteration 3): a reference to an original at that position with that
UV, else to any original anywhere with that UV, else a literal; so a stock
UV never appears as a number, even on a seam twin. No `attr_src`: added
shapes carry no colours or UV1.

Triangles are vertex indices into the added shape, so joined stock faces
are restated as index triples (my call). They hold no coordinate or UV, and
BSD2's re-added faces already do the same; base spec §6.2's "no original
triangle" is read as "no original geometry", which still holds.

**Block numbering.** With N blocks in the unmodified file, added shape k
(0-based, in blob order) is NiTriShapeData `N + 2k` and NiTriShape
`N + 2k + 1`. Texture ops append after all added shapes. The encoder
writes shapes **sorted by name**, so the numbering depends only on the set
of names. The tool learns N from a new `_dauntless_host.nif_block_count`.

`textures` and `smoothing` entries may name an added shape's NiTriShape
block number. Validation of those entries runs against the file as it is
after added shapes are appended (today they validate against the
unmodified file).

Refusals (loader; the whole fix is refused, as today): bad magic, unknown
kind, truncation, trailing bytes; kind 1 whose template is not a NiTriShape
or has no parent NiNode; empty or duplicate name, or a name equal to a
stock shape's; a triangle index ≥ n_vertex; n_vertex or n_triangle 0; a
position/uv reference out of range. Golden blobs pinned in both test suites
as BSD2's are (base spec §6.1).

## 7. Identity in the Bridge Editor

Lighting data matches objects by `(block, name)` (`lighting_doc.match_shapes`)
and warns and skips on a mismatch. Added-shape block numbers shift whenever
Mark adds or removes an added object with an earlier name. So for added
shapes only, matching falls back to the name: an entry whose block does not
hold a shape of that name matches the one **added** shape with exactly that
name, if there is one, and its block number is rewritten on the next save.
Stock shapes keep the strict rule. `host_io.model_identity` marks a mesh as
added (block ≥ the stock block count) so the editor can tell them apart.

Texture-keyed materials (`doc["textures"]`) need nothing: they follow the
albedo, which is how most of Mark's new pieces will be lit.

## 8. Verify (diff tool)

`verify.check` today requires the applied shape set to equal the stock set.
It becomes: applied = stock ∪ added; every stock shape not in the fix is
unchanged; every edited stock shape and every added shape compares
triangle-for-triangle against its edit object (`_compare`), and its albedo
binds. A verify failure still means nothing is written. Smoothing records
on added shapes are verified like any other (`smoothing_report`).

## 9. Known edges for the builder

- **Stock texture swaps may share the multi-texture flaw.** A stock shape
  whose texture op is beaten by an inherited NiMultiTextureProperty Base
  stage. Check it and report it; fixing it is out of scope here, because it
  would change how the committed DBridge fix renders (anti-goal).
- **Verify can't see which texture wins (closed, as built).** Verify checks
  membership only (`want in textures`). The risk is removed by construction
  instead: a copy drops its template's texture links, and the model builder
  skips ancestor texture stages for added shapes, pinned by
  `ModelBuildTest.AddedShapeIgnoresInheritedTextureStages`.
- **Material names.** `.mtl` names in this export include `missops_u.tga.`,
  `Floorlight` and `lm.tga`; only the `map_Kd` basename counts (base spec
  §5.3), and it must resolve in the replacements overlay or the stock dir.
  `lm.tga` is not in the overlay yet: copy it from Mark's mod folder
  (`.mtl` points there) with the other EBridge replacement textures.
- **Copies of shapes Mark also deleted.** `b0265_walls.001` / `.002` are
  copies of b0265, which is itself in `--delete`. The copy takes b0265's
  parent and properties from the unmodified file, so this is fine; pin it
  with a test.
- **Exact duplicates.** `b0292_Normal.001` duplicates b0292's surface. It is
  what Blender shows, so it is kept; the tool prints a warning for an added
  shape any of whose triangles coincide with a still-drawn stock triangle, with the count per block.
- **Vertex limit.** u16 indices: ≤ 65,535 vertices per added shape.

## 10. Testing

Focused files only (CLAUDE.md test-gate rules).

- Python (`tests/tools/test_shape_diff.py` or a new
  `test_shape_diff_added.py`): classification (§4); BSA1 encode against a
  hand-built golden; positions never kind 0; refs/deltas resolve back to the
  edit positions; verify accepts a good fix and refuses a wrong one; name
  sort fixes block numbers.
- C++ (`native/tests/assets/cpu/`): BSA1 decode golden; every refusal in
  §6; appended blocks and link ids (identity and real `block_ids`);
  copy inherits the template's parent and properties; texture op and
  smoothing on an added block; a fix without `added_shapes` leaves the file
  byte-identical (the committed DBridge fix in `EveryCommittedFixApplies`).
- Bridge Editor: `match_shapes` name fallback for added shapes only.
- End to end: Mark's 2026-11-18 export through `diff --partial` with the
  `--delete` list, then his in-game check. Commit the EBridge fix only
  after that check (base spec rule).

## 11. Left to the builder

Payload field order details beyond §6, file and function names, how the
tool picks the nearest original (the existing kind-2 search), and the exact
wording of tool messages.
