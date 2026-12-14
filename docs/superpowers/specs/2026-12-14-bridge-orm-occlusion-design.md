# Bridge ORM occlusion: design

**Date:** 2026-12-14
**Branch:** `feat/bridge-orm-occlusion` (from `release/0.4` `076beb46a`)
**Follows:** `2026-12-12-bridge-orm-maps-design.md`, which left the red channel
stored and unread until the bridge lighting spikes were done. They are done
and `release/0.4`'s lighting stays, so the channel can be read now.

Lines marked **(Mark)** are his decisions. Everything else is the builder's
call and can be changed.

## Intent

The bridge reads the red (occlusion) channel of a material's `<stem>_orm.tga`
map, so an occlusion bake made with the roughness and metalness shows in
game. **(Mark)**

## Goals

- A surface whose `_orm` map has red below 255 is darkened there: its diffuse
  light and its reflections.
- One strength dial, so a heavy bake can be pulled back. **(Mark)**
- A surface with no `_orm` map, or with red at 255, draws exactly as today.

## Non-goals

- No change to the screen-space AO pass, its kernels or its other dials.
- No new texture, sampler or file: the `_orm` map is already loaded, bound
  (unit 5) and sampled for roughness and metalness.
- Comm sets and the legacy (non-PBR) path do not read `_orm` maps and still
  do not.
- No per-material strength.

## Anti-goals

- The dial at 0 must give today's picture exactly, on every surface.
- Never darken emission (a glowing panel stays as bright).

## Approaches

1. **Fold it into the screen-space detail AO** (multiply the detail factor
   by the map). One line, no dial. Rejected: with today's dial settings the
   detail AO never reaches reflections, so a crease on a glossy surface would
   keep its full reflection; and there is no way to weaken a heavy bake.
   The only real bake today, `crew_chair_orm.tga`, is glossy (mean roughness
   about 0.22) and heavy (red mean 141, minimum 0).
2. **Its own term with one strength dial** (chosen). **(Mark)**
3. **Ambient light only, before the brightness ceiling** (the textbook
   placement). Rejected: the ceiling's knee flattens darkening applied before
   it on a bright surface, the reason the detail AO was moved after it.

## Design

**The factor.** In the PBR branch of `bridge.frag`, where the `_orm` map is
already read:

```
occ = u_has_orm_map != 0 ? mix(1.0, texture(u_orm_map, uv).r, u_ao_map) : 1.0
```

`uv` is the same coordinate the roughness and metalness read. `u_ao_map` is
the new dial, 0..1.

**Diffuse.** `occ` multiplies the diffuse after the brightness ceiling, with
the detail AO's "final" share: the `post` argument of `combine()` becomes
`ao_post * occ`. That covers the room light and the placed lights' diffuse
alike. **(Mark)**

**Reflections.** The probe reflection's specular occlusion takes
`ao * occ` in place of `ao`: `specular_occlusion(NdotV, ao * occ, rough)`.
The formula already weakens the effect on rough surfaces. **(Mark)** The
placed lights' own specular highlights are not changed (they take no AO
today either).

**Combined with the screen-space AO by multiplying.** The main and detail
kernels are applied at different stages, so "the darker of the two" is not
available without restructuring; the dial answers double darkening.
**(Mark)**

**Where it applies.** Everywhere the PBR branch runs with an `_orm` map: the
main bridge view and the reflection probe captures (which have no
screen-space AO; `occ` still applies there).

**Debug view.** "AO Only" (view 3) shows `ao * occ`, so the map can be seen
on its own surface.

**The dial.** `map_occlusion` joins the "bridge ao" dial group
(`engine/bridge_ao_dials.py`), default 1.0, step 0.25, range 0..1, and
travels the existing path: `engine/renderer.py` `set_bridge_ao_tuning` →
the host binding → `renderer::BridgeAoTuning` (new field `map_occlusion`,
default 1.0) → `bridge_pass.cc` sets `u_ao_map`. Default 1 means "as baked";
Mark expects to tune it after the first look at the chair.

**CPU twin.** `renderer/bridge_pbr.h` holds the twins of the shader's
helpers. `combine()` there has no `post` argument today; add nothing unless a
test needs it. `specular_occlusion` is unchanged (only its input changes).

**Comments and docs.** The `bridge.frag` header comment that says red is
"stored, never sampled here" is corrected. `2026-12-12-bridge-orm-maps-design.md`
gets one line pointing here. The module docstring of
`engine/bridge_ao_dials.py` gains the new dial.

## Tests

- GL frame test (`native/tests/renderer/bridge_pbr_frame_test.cc`, beside the
  existing ORM tests): a surface with an `_orm` map whose red is 128 is
  darker than the same surface with red 255; with the dial at 0 the two
  frames are identical; a surface with red 255 is identical to today at any
  dial value; emission is unchanged by the map.
- The same file: with a probe bound and a smooth surface, red 128 lowers the
  reflected light.
- `tests/unit/test_bridge_ao_dials.py`: the new dial's default, step and
  clamp, and that it is pushed.
- The binding's argument list changes: its existing tests are updated in the
  same change.

## Live check

EBridge's crew chair is the only surface with a real bake, and that chair
needs the added-shapes loader from `worktree-ebridge-shape-diff`, which is
not on `release/0.4`. For Mark's look, either his EBridge files are placed in
the worktree uncommitted (as for the earlier lighting looks), or a test
`_orm` map with a painted red channel is put on a DBridge material (as the
ORM branch did with `Map 27_orm.tga`). **(Mark decides at the time.)**

## Left to the builder

- The exact uniform location of the `occ` read relative to the existing
  roughness/metalness read (one texture fetch for all three is fine).
- Whether "AO Only" needs anything more than the product.
