# Bridge ORM maps: one packed texture replaces `_rough` and `_metal`

Date: 2026-12-12. Branch `feat/bridge-orm` (off `release/0.4`). Size: a small change.

## Intent

Bridge PBR reads roughness and metalness from two sibling textures,
`<stem>_rough.tga` and `<stem>_metal.tga`, each using only its red channel.
Mark authors bridge materials in tools that export the usual packed ORM
texture (R occlusion, G roughness, B metalness). The bridge should read that
one file instead of the pair: one texture to author, one to load, and one
sampler unit freed.

## Goals

- A `<stem>_orm.tga` sibling supplies roughness (G) and metalness (B) for the
  bridge PBR path.
- Every existing `_rough` / `_metal` map in the project is converted, and the
  bridges look the same afterwards.
- `_rough` and `_metal` siblings are no longer read.

## Non-goals

- **The occlusion channel (R) is stored but not read.** How baked occlusion
  should darken a bridge depends on how the set lighting works, and that is
  about to be revisited (see "What comes next"). Until then R is carried in
  the file and ignored by the shader.
  Read since 2026-12-14: see `2026-12-14-bridge-orm-occlusion-design.md`.
- No change to the non-PBR bridge path, to comm sets, to ships, or to the
  Bridge Editor's material file format.

## Anti-goals

- A visible change on either bridge from the conversion alone.
- A fallback that keeps reading the old pair. Two ways to say the same thing
  is the state this change exists to end.

## Constraints

- Sibling lookup keeps today's interior policy: for a stock albedo only our
  replacements overlay is probed; for a mod albedo, the folder beside it
  (emitters spec §9.2/§9.3).
- Per channel the first hit still wins: map, then the per-shape override from
  the bridge's material file, then the default (roughness 1, metalness 0).
  With a packed map, both channels come from the map together. So on a
  texture that had only a `_rough` map, a metalness slider that used to work
  stops working once the texture has an ORM map. No committed material is
  affected: none sets metalness on DBridge `Map 16`, `Map 20` or `Map 27`
  (`Map 27` sets 0, which is the packed value).
- The bridge pass binds every declared sampler on every draw, with the white
  fallback when a material has no map. A white fallback on the ORM unit must
  not be read as roughness 1 / metalness 1: the "has map" flag gates it, as
  it does today.
- CLAUDE.md tree rules apply: no path capture at import, no spelled `game` or
  `sdk` segment, focused tests only, no gate until merge.

## Approaches

1. **Replace the pair outright (chosen).** One `Orm` material slot, one
   sibling probe, one sampler. The old suffixes stop being read. Simple, and
   it leaves one convention. The cost: a mod bridge that shipped `_rough` /
   `_metal` beside its own albedo loses them until its author repacks. None
   is known, and the converter script is there for it.
2. **ORM first, old pair as a fallback.** Nothing can break, but the loader
   keeps three probes and two code paths for a format we no longer author.
   Rejected: it keeps the state this change is meant to end.
3. **Pack at load.** Keep the pair on disk and combine them into one texture
   when the bridge loads. Rejected: it frees the sampler but not the
   authoring problem, which is the point.

Occlusion had its own three options (indirect light only; folded into the
screen-space detail AO; its own term with its own dial). Mark preferred the
second, then chose to leave occlusion unread on this branch, because the
lighting spike that follows may change what occlusion should multiply.

## Design

**Loader** (`native/src/assets/src/model_build.cc`, `material_build.{h,cc}`,
`include/assets/material.h`). The sibling probe table loses `_rough` and
`_metal` and gains `_orm`. `Material::StageSlot` loses `Roughness` and
`Metalness` and gains `Orm`. The non-interior (ship) load probes the same
table prefix as today, now two entries (`_normal`, `_orm`) instead of three;
nothing on the ship path reads the slot, as now.

**Bridge pass** (`native/src/renderer/bridge_pass.cc`). Unit 5 carries the
ORM map with one `u_has_orm_map` flag. Unit 6 is no longer declared or bound.

**Shader** (`native/src/renderer/shaders/bridge.frag`). `u_rough_map` and
`u_metal_map` become one `u_orm_map`. Roughness reads `.g`, metalness reads
`.b`, in both the view path and the probe-capture path. `.r` is not sampled.
Debug views 6 (roughness) and 7 (metalness) keep working.

**Conversion** (`tools/textures/pack_orm.py`, new). Given a folder, for each
`<stem>_rough.tga` and/or `<stem>_metal.tga` it writes `<stem>_orm.tga`:
G from the roughness map's red channel (255 when there is none), B from the
metalness map's red channel (0 when there is none), R = 255. Red is the
channel the shader reads today, so the result is exact even where an old map
is slightly tinted. It refuses a pair whose sizes differ, and never
overwrites an existing `_orm` file (so `crew_chair_orm.tga`, with Mark's
real occlusion bake, is left alone). Output is 24-bit RLE TGA.

**Content.**

| Texture | Before | After |
|---|---|---|
| DBridge `Map 16`, `Map 20`, `Map 27` | `_rough` (tracked) | `_orm`; `_rough` deleted on the branch |
| EBridge `wallpanel_H` | `_rough` + `_metal` (tracked) | `_orm`; pair deleted on the branch |
| EBridge `alcovecolor`, `wallcolor` | pair, untracked in Mark's main checkout | `_orm` written beside them; pair deleted after the match check |
| EBridge `crew_chair` | pair + Mark's `_orm`, untracked | `_orm` untouched; pair deleted after the match check |

The untracked EBridge files are Mark's work in progress and are not on this
branch. The script is run over his checkout's folder to add the `_orm` files.
Mark approved deleting the six old files there (2026-12-12) once each `_orm`
is verified: G equals the old roughness map's red channel and B the old
metalness map's red channel, pixel for pixel. They are uncommitted, so the
check comes first and a file that fails it is kept.

**Tests.** `native/tests/assets/cpu/model_build_test.cc` (probe and slot),
`native/tests/renderer/bridge_pbr_frame_test.cc` and `bridge_pbr_test.cc`
(the map drives roughness from G and metalness from B; a white fallback with
the flag off does not), `native/tests/host/model_identity_maps_test.cc`.
A unit test for the converter: channel placement, the missing-map defaults,
the size refusal, no overwrite.

**Docs.** CLAUDE.md's Bridge PBR row and the emitters spec §9.2 say `_orm`.

## Left to the builder

- Exact names (`Orm`, `u_orm_map`, `sibling_orm_for_image`).
- Whether `pack_orm.py` takes a folder or a list of stems.
- How the frame tests build their small ORM fixture texture.

## Verification

- Focused C++ and Python tests above.
- Mark's in-game check: DBridge and EBridge look unchanged with Bridge PBR
  on; debug views 6 and 7 show the same maps as before.
- Live-verified by Mark 2026-12-13, DBridge only: a test texture in place
  of `Map 27_orm.tga`, run from the branch's build, visibly drove the
  surface. EBridge's three `_orm` maps (`alcovecolor`, `wallcolor`,
  `crew_chair`) have not been seen in game.

## What comes next

A separate spike on bridge lighting: baked per-emitter-group diffuse with
shadows, plus better local reflections, so thirty glowing panels can light
the Sovereign bridge without thirty per-pixel lights. Reading the occlusion
channel is decided there.
