# Bridge ambient colour per status — design

Date: 2026-12-16. Size: a small change. Status: awaiting Mark's approval.

## What and why

Mark wants to set the colour of a bridge's ambient light for each bridge
status in the Bridge Editor, next to the light level he can already set
there. His example: red while the power is offline.

Today the Bridge Settings panel (the cog, bottom right of the Bridge Editor)
has a "Room light" slider per status (offline, green, yellow, red, special),
saved as `room_light` in the bridge's lighting file
(`native/assets/bridge_lighting/<hash>.json`). The level multiplies the
ambient the game's bridge script sets, which on stock bridges is white at 0.7
(`LoadBridge.py`, `CreateAmbientLight(1, 1, 1, 0.7, ...)`). There is no way to
change the ambient's colour.

## Goals

- A colour per status, set in Bridge Settings beside that status's slider.
- Saved per bridge in its lighting file and applied in the normal game, not
  only in the editor.
- The reflections pick the colour up: each status's reflection probe is
  captured under that status's coloured ambient.
- A bridge with no colour set looks exactly as it does today.

## Not in scope

- Fading the direct ambient between statuses. The level switches at once
  today (only the reflection probes fade, over 0.5 s); the colour does the
  same.
- Colouring placed lights, materials or emitters. Those have their own
  controls.
- Comm sets (the other ship on the viewscreen). They do not take the room
  light level today and do not take the colour.

## Approaches

1. **Tint (picked by Mark).** final ambient = game ambient × colour × room
   light level. No colour means white, so nothing changes until one is set,
   and the saved levels keep their meaning. On a mod bridge whose script sets
   a coloured ambient, the tint stacks on it.
2. Replace. final = colour × level, ignoring the game's value. Exact on any
   bridge, but the game's 0.7 drops out, so levels would need retuning.
3. One HDR colour per status and no level. Fewest controls, but discards the
   sliders and DBridge's saved levels.

## Design

**Lighting file.** A new optional top-level key beside `room_light`:

```json
"room_colour": {"offline": [1.0, 0.1, 0.1]}
```

One entry per status that has a colour; each is three numbers from 0 to 1. A
status that is absent is white. Validation follows `room_light`: an unknown
status, a wrong length or a value outside 0-1 is rejected. The format number
stays 4 (my call: the key is optional and nothing existing changes meaning).

**Editing.** `editing.set_room_colour(doc, state, rgb)` and
`clear_room_colour(doc, state)`, each one undo step, like the room light
pair. Clearing the last one removes the key.

**Editor UI.** Each status row in Bridge Settings gets a colour swatch. A
click opens the editor's existing colour wheel (hue and saturation; the
slider stays the brightness) for that status. A status with its own colour
shows a clear button, like the slider's. The colour is independent of the
level: a status can have a colour with the default level, and the reverse.

```
Bridge Settings
  Room light
  Power offline  [■ red ] ×   ──●──────  0.30  bridge ×
  Green          [□ white]    ───────●─  1.16  bridge ×
  Yellow         [□ white]    ───●─────  0.50  bridge ×
  ...
```

**To the renderer.** The room light reaches the renderer as one number per
frame (`set_bridge_ambient_scale`) and five numbers for the probes
(`set_bridge_probe_scales`). Both become RGB: level × colour. `BridgePass`
multiplies the ambient by the RGB where it multiplies by the number today,
and each base probe is captured under its status's RGB. The probe scales are
already part of each probe's signature, so changing one status's colour
recaptures only that status's probe. The editor's status preview shows the
previewed status's colour, as it does the level.

**Unchanged look.** With no `room_colour` the RGB is (level, level, level):
the same arithmetic as today.

## Tests

Focused files only (no whole suites, no gate):

- lighting file: `room_colour` accepted, and each bad shape rejected;
- editing: set, clear, undo;
- the settings payload carries each status's colour and whether it is the
  bridge's own;
- the runtime pushes level × colour for the live status and for the five
  probes, and white when no colour is set;
- C++: the bridge pass's ambient is the lighting ambient × the RGB, and a
  changed probe RGB changes only that probe's signature.

## Left to the builder

- Whether the host bindings change shape (`set_bridge_ambient_scale` taking
  three numbers) or gain siblings; either way update every caller and test in
  the same change.
- The swatch and wheel layout within the row, reusing the existing
  `ColourWheel` and `cp-*`/`be-*` styles.

## After building

Mark checks it in game (`--developer` → Bridge Editor → cog): set offline to
red, switch statuses, and look at a glossy surface for the tinted
reflection. Not live-verified until then.
