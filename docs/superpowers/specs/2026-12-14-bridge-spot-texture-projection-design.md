# Bridge spot lights: project the surface's texture

Date: 2026-12-14. Status: built from a spike Mark looked at in game the same
day on the EBridge alcove roof lights ("pretty good"; rotation and the aim
button were added from that look).

## What it is for

A light behind a grille throws the grille's pattern into the room. A spot
light in the Bridge Editor belongs to an object; with **Project texture**
ticked, the spot multiplies its light by that object's own texture, like a
slide projector. First use: the EBridge alcove roof lights.

## Behaviour

- Per spot light, three optional fields in the bridge lighting data (format
  number unchanged; absent = today's light exactly):
  - `project` (bool): on.
  - `project_soft` (0..1, default 0.3): blur of the pattern, by texture mip.
  - `project_roll` (degrees, -90..90, default 0): turns the picture about
    the beam; positive is clockwise seen from the light along the beam.
- The picture is the part of the object's BASE texture that its own UVs
  cover (its UV bounding box), stretched so the box's half-size meets the
  OUTER cone's half-angle. The cone still cuts the corners.
- "Up" is the way the texture sits on the surface: the world directions of
  increasing U and V on the mesh (area-weighted), made perpendicular to the
  beam, then turned by `project_roll`. A degenerate case falls back to a
  stable perpendicular frame.
- The texel, decoded to linear, multiplies the spot's radiance: diffuse and
  specular, in the main view and in reflection-probe captures. Dark texels
  remove light, so a projecting spot usually needs more intensity.
- The spot keeps its colour from its material's glow, as today.
- At most 4 spots per bridge project. A fifth lights as an ordinary spot and
  the editor's status line says so.
- Changing any of the three fields recaptures the probes.

## Editor

- A spot's row gains a "Project texture" tick box; softness and rotation
  sliders show while it is ticked.
- **Aim at next click** replaces "Aim where I'm looking": press it, then
  click the point the light should shine at. The selection does not change.
  A click on nothing cancels, with a note in the status line.

## Approaches considered

1. **Fit the picture into the cone (built).** Works on any fixture shape and
   uses the dials a spot already has. Not a geometrically exact shadow.
2. **A true shadow:** the light set back behind the surface, each ray taking
   the texel it passes through. Exact, but only for flat rectangular
   fixtures and with a fiddly set-back dial. Not built.

## Known limits (accepted)

- The base texture is projected, never the `_emissive` map.
- Softness uses mips of the whole texture, so on an atlas, neighbouring
  regions blur in at high softness.
- A Lottie panel's live image is projected in the view; the probes keep the
  frame showing when they were last captured.
- One object's lights all project the same UV box (an object that is four
  fixtures in one mesh projects all four fixtures' texture area).

## Hardening over the spike

- A spot and its projection travel to the renderer in ONE call, so no frame
  draws a projecting spot un-projected and a dropped (non-finite) spot can
  never shift projections onto the wrong light: `set_bridge_spots(spots,
  captures, instance_id, projections)`, each projection naming a row of that
  call's `spots` by index.
- The renderer clamps `project_roll` and `project_soft` to the same ranges
  the document validator accepts.
- The dead "aim where I'm looking" handler and its tests are removed.
- A non-finite projection value, an unknown mesh or a missing model leaves
  an ordinary spot (a NaN roll drew the whole beam black).
- An armed **Aim at next click** names one light of one object and is
  dropped by anything that could make that name mean another light:
  deselecting, a bridge swap, undo, revert, removing a light, closing the
  editor. It is never armed on a strip or panel.
- Softness picks its mip level from the size of the texture actually bound:
  a Lottie panel's live image has its own size, not its still's.
- The projected textures use texture units 14-17, which no other pass uses.
  The spike's 11-14 overlapped the hull-decal masks (8-11, whose "fallback
  is bound" cache the opaque pass trusts), the planet atlas (12) and the
  rock-puff hash (13).
- The model the projecting meshes belong to is part of a probe capture's
  input snapshot, like the spots themselves.
