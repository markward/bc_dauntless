# Bridge crew hit sway — design

Status: approved by Mark 2026-12-12 (short design, small change). Branch
`fix/ebridge-hit-anim-pose`.

## Why

Every officer reacts to every hit with the same clip on the same frame, so
the bridge moves in lockstep (Mark's screenshot, 2026-12-12: Felix, Kiska and
Saffi all in `seated_console_explode_right`). Mark wants each hit to read as
one jolt of the ship: a small sway that differs per officer, with the big
reaction clips kept for an occasional random chance per officer.

OUR design, not BC's: BC plays the reaction clip for every officer whose key
is registered, every time.

## Goals

- Every hit: every visible officer sways a little, the same way for everyone
  (the ship's lurch), with his own strength, delay and settle time.
- The big reaction clip (the officer's own registered reaction, or the
  seated/standing fallback on this branch) only on a per-officer roll that
  grows with damage, and not twice in a row too soon.
- Breathing and any playing clip keep running under the sway.

## Non-goals and anti-goals

- No wobble chains, no oscillation, no per-officer direction. A lean and an
  ease back, a few degrees. Big or complex motion is a failure even if it works
  (Mark: "so long as the motion is not too big and complex").
- No new animation files.
- No gameplay effect: the rolls draw the presentation generator
  (`engine/appc/presentation_rng.py`), never a gameplay stream.

## Approaches

- **A. Native sway layer, like the lip-sync jaw (picked by Mark).** After
  `eval_channels`, compose a small extra rotation onto the spine, neck and head
  locals, exactly where `apply_jaw_rotation` composes the jaw
  (`animation_update.cc`). Python sends one nudge per officer per hit.
  Breathing continues; it layers over any clip; near-zero cost.
- B. Generate a sway clip per officer and bind it as a gesture. Rejected: a
  bound clip owns its bones (per-bone last-bind-wins), so breathing would
  freeze on the spine during every sway, and the sway would fight any other
  clip on those bones.
- C. Vary the existing clips (delay, speed, side). Rejected: still the same
  big motions, only staggered; no small sway.

## Design

**Native (C++).** Per instance, up to 2 active nudges: direction (a horizontal
vector in the bridge set's frame), peak angle, delay, settle time, start time.
Each nudge's angle over time is a kick that rises to its peak and eases back
with no overshoot: `a(t) = peak · (t/τ) · e^(1 − t/τ)` for `t ≥ 0` after the
delay, τ = rise time (peak at t = τ), gone after the settle time. The officer
leans TOWARD the hit side (inertia: the ship is shoved away from the
impact). The lean axis is `up × direction`, converted into each bone's local
frame, and the angle is spread over the bones: Spine 30%, Spine1 25%, Spine2
20%, Neck 10%, Head 15%. Active nudges add; the total is clamped to a maximum
angle. An instance with an active nudge is re-posed each frame, like a
speaking jaw. New binding, e.g. `set_officer_hit_sway(iid, dir_x, dir_y,
peak_deg, delay_s, rise_s, settle_s)`.

**Python (`engine/bridge_hit_reactions.py`).** On a player hit, for each visible
officer:
1. Always: one nudge. Direction from the hit bearing, shared by everyone.
   Peak by damage band (proposal: light 1.5°, medium 3°, heavy 5°, torpedo 6°)
   × a per-officer random scale 0.6–1.3. Delay 0–0.15 s, settle 0.8–1.2 s,
   random per officer.
2. Sometimes: the big clip, through today's key resolution. Chance per officer
   by band (proposal: light 0%, medium 10%, heavy 25%, torpedo 40%), and never
   within 8 s of that officer's last big clip.

**Dials.** A "crew sway" group on `/ L O` (`engine/dev_dial_groups.py`):
strength scale, rise time, settle time, big-clip chance scale.

Later change (Mark 2026-12-12, after the first build): intensity doubled
to try it. The strength scale default is 2.0 and the native total cap is 16°
(was 8°), so heavy hits double too instead of flattening at the cap.

## Left to the builder

- Confirm the bridge set's axes match the ship body frame (X starboard, Y
  forward) before mapping the hit bearing to the sway direction; if not, map
  through the set's frame.
- The exact constants: start from the proposals above; Mark tunes them live
  with the dials.
- Tests: the kick curve (peak at τ, zero before the delay and after the
  settle time, no overshoot); the bone spread and clamp; Python: every officer
  nudged once per hit with one shared direction; the big-clip roll and
  cooldown with a seeded presentation generator.
