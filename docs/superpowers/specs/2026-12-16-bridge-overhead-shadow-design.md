# Bridge overhead shadow — design

Date: 2026-12-16. Status: approved by Mark in conversation (2026-12-16), after
a spike he judged by eye on the DBridge ("looks good").

## 1. Why

The bridge's ambient light is a directionless downlight times ambient
occlusion. AO darkens creases, but furniture casts nothing: chairs, consoles
and rails sit on the floor without grounding. Mark wants soft shadows from
furniture and props.

## 2. What it is

The ambient downlight comes from above, so its shadow is cast straight down.
A height map of the static set, seen from directly overhead, says how far
above any point the nearest thing is. Where something sits close overhead,
the downlight is occluded, softly, with a penumbra that widens with the
height of the blocker.

It is not a light: it has no position, colour or direction to author. It
modulates the same ambient term AO does, and it is computed inside the bridge
AO pass so the AO's depth-aware filter smooths it.

## 3. Goals, non-goals, anti-goals

Goals
- The look Mark approved on the spike, unchanged: shadow strength 1.0, spread
  tan 0.6, post share 0.5, bias 0.75, head clearance 1.6, map 1024².
- Works on any bridge with no authoring: the ceiling is measured, not guessed.
- Per-bridge strength and a per-object "casts no shadow" switch in the Bridge
  Editor, saved in the bridge's lighting file, applied in production.
- No per-frame cost beyond the AO pass's extra samples: the maps are built
  once per bridge, and again only when something they depend on changes.

Non-goals
- Shadows from the bridge's spot and area lights.
- Shadows cast by characters (skinned models are not in the map) or by
  animated set parts in motion (the map is the rest pose).
- The comm-set viewscreen feed (it has no AO, so no shadow).
- A player-facing setting. It is on wherever the bridge AO is on.

Anti-goals
- Darkening every up-facing surface (the spike's first bug: the roof in the
  map). The ceiling and anything at its height must never cast.
- A hidden developer toggle that the feature depends on.

## 4. Approaches considered

1. Overhead height map sampled in the AO pass (chosen). One static map,
   soft by construction, smoothed by a filter that already exists.
2. A horizon-based estimator over the same map. Tried in the spike; Mark
   found the result too hard-edged.
3. Shadow maps for the bridge's spot lights. Real directional shadows, but a
   map per light per frame, and the room's base light is the ambient term,
   which those would not ground.
4. Baked lightmaps on our own unwrap. Best quality, but an offline bake per
   bridge edit; the Bridge Editor is live.

## 5. How it works

### 5.1 The maps

Three depth renders over one top-down footprint (the bridge model's box),
static meshes only, alpha-blended materials skipped:

1. Floor: looking up from below, the lowest surface.
2. Ceiling: looking up again, skipping everything within head clearance of
   that floor. Head clearance = 1.6 × the seated eye's height over the floor
   under it (the reflection probe origin); a third of the room's height if
   that reading is unusable.
3. Shadow: looking down, skipping everything at or above the ceiling less a
   2% margin, and every mesh marked "casts no shadow".

The projection is written out by hand: this build's `glm::ortho` maps depth
to 0..1 while GL clips −1..1, which is what put the roof in the spike's map.

### 5.2 When they are built

Once, when a bridge is first drawn with AO, and again when any of these
changes: the bridge model, its world transform, its box, the eye position,
the set of excluded meshes, or the model is reloaded by the editor's Refresh.
Never on a timer. A bridge whose model has no CPU geometry (no real box) gets
no shadow.

### 5.3 The shadow term

In `bridge_ao.frag`, per pixel: a 12-sample blocker search over a radius of
spread × clearance, then a 24-tap filter whose width is spread × the average
blocker height, gated to up-facing surfaces. The kernel turns with the AO's
4×4 rotation tile, and the result rides in the AO target's alpha so
`bridge.frag`'s 4×4 depth-aware filter cancels the tile pattern.
`bridge.frag` multiplies it by the bridge's strength and splits it between
the ambient term and the post-lighting term by the post share.

### 5.4 Per-bridge data

In the bridge lighting file (format 4, no bump, as `room_colour` did):
- top level `"shadow": <number 0..2>`; absent means 1.0; 0 turns it off.
- on an object, `"no_shadow": true`; absent means it casts. `false` is
  rejected (the file never stores a default).

`BridgeRuntime` pushes both with the rest of the bridge's data, in
production. Bridge Settings shows the strength; the Object tab shows a
"Casts no shadow" tick box for the selected object.

### 5.5 Global AO strength

AO strength drops from 1.8 to 1.26 for every bridge (Mark, 2026-12-16), since
the shadow now carries part of the grounding. Mark looks at the EBridge once
before merge.

### 5.6 Developer views

Bridge Debug View keeps "Overhead shadow only" (12) and "Overhead shadow OFF"
(13). The spike's `DAUNTLESS_SKY_SHADOW` and `DAUNTLESS_SKY_SHADOW_DIAG`
environment variables are removed.

## 6. Tuning

All constants live in `bridge_lighting_tuning.h` (rebuild to tune), with the
spike's values in §3.

## 7. Verification

- CPU tests for the projection and the clearance rule.
- GL tests in the bridge test room: a box darkens the floor beside it; a
  slab at ceiling height does not; strength 0 and the OFF view match; an
  excluded mesh casts nothing; the maps are built once over many frames.
- Lighting file, editing, runtime and editor tests for the two keys.
- A frame-profiler A/B on the bridge (shadow on against view 13) before
  merge. No number exists yet.
- Mark's eye on the DBridge and the EBridge.

## 8. Left to the builder

Internal names (the code says `sky_shadow`), the signature's exact form, and
how the excluded set reaches the render thread, following the material
overrides' path.
