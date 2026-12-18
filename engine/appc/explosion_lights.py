"""Dynamic point lights for death-explosion fireballs.

BC's death explosion is a SPRITE-ONLY effect: the fireball reads bright but
contributes nothing to the shading of hulls near it, so a ship alongside a
detonation is lit exactly as if nothing had happened. This module registers a
short-lived point light per blast so the fireball actually casts onto nearby
hulls.

WHY A SCHEDULE RATHER THAN A PER-PUFF HOOK. The particle backend is
*analytic*: a controller stores keyframe curves and the renderer derives every
puff from them each frame (see engine/appc/particles.py's module docstring), so
there is no per-puff callback for Python to hang a light on. What Python does
know is the schedule -- ship_death spawns a fixed number of blasts evenly
across the throes window -- and that is deterministic, so the blast times are
reproduced here rather than observed.

The schedule itself is NOT duplicated: `engine.appc.death_cascade` owns BC's
blast constants (spacing, BLAST_LIFE, and the fireball size formula) and calls
register() once per blast as it fires. This module owns only the LIGHT tunables
below. Two homes, one for each concern, so neither can drift into a second
interpreter of the other's numbers.

TUNING: every look-affecting value lives in this file and nowhere else, so
retuning after a live look is a Python edit with no rebuild -- the same rule
the depth-of-field work settled on.
"""

import _dauntless_host as _h

# ── Light tunables — the only home for these numbers ─────────────────────
# Deliberately conservative; expect to calibrate up and then back down after a
# live look.
PEAK_INTENSITY = 3.0      # intensity at the top of the bloom.
                          #
                          # MEASURED, not guessed: native/tests/renderer/
                          # explosion_light_frame_test.cc renders a hull lit by
                          # exactly this light and reads the pixel back. Summed
                          # RGB, 765 = saturated white, 30 = the unlit baseline:
                          #     i=1.0  ->  422 at 10 GU, 293 at 20 GU
                          #     i=1.5  ->  554 at 10 GU, 424 at 20 GU
                          #     i=6.0  ->  765 at 10 GU, 752 at 20 GU (blown out)
                          # 6.0 was the original guess and clips everywhere
                          # close. 1.5 was the measured starting point; 3.0 is
                          # Mark's live-chosen value -- brighter, still short of
                          # the clipping 6.0.
RADIUS_FACTOR = 34.0      # light reach as a multiple of the fireball's drawn
                          # size.
                          #
                          # MUST clear renderer's kDynLightShipCeilingGU (40 GU)
                          # by a wide margin, and that is not a matter of taste.
                          # Below the ceiling the attenuation reference is 1, so
                          # the light falls off as 1/(d^2+1) with d in GAME UNITS
                          # -- a curve meant for lights sitting ON a hull, like
                          # the subsystem emitters. It dies within a few GU.
                          # Above the ceiling the reference grows and the light
                          # actually carries between ships.
                          #
                          # Measured, at PEAK_INTENSITY 6 and a warbird-sized
                          # fireball, effective brightness on a hull 20 GU away:
                          #   factor  3 -> radius  33 GU -> 0.011   (invisible)
                          #   factor 10 -> radius 110 GU -> 3.28
                          # The first shipped at 3 and could not be seen even
                          # with 50 ships packed together.
                          #
                          # 10 died by 100 GU, ordinary combat spacing. Raised
                          # to 20, then to 34 -- Mark's live-chosen value.
                          # Ceiling is 60; see nudge_radius_factor for what the
                          # top of that range does to the falloff.
MIN_LIGHT_RADIUS_GU = 60.0  # floor, comfortably clear of the renderer's 40 GU
                          # ship-scale ceiling. RADIUS_FACTOR alone is not
                          # enough: a shuttle's per-blast fireball (a quarter
                          # of its radius) would land at ~20 GU -- under
                          # the ceiling, on the hull-local falloff curve, and
                          # invisible. Small craft get a light that carries;
                          # capital ships still scale past this by size.
COLOR = (1.0, 0.62, 0.28)  # warm orange; r > g > b is what reads as fire
RISE_FRACTION = 0.12      # fraction of a blast's life spent brightening
DECAY_EXPONENT = 2.0      # >1 fades fast at first, then lingers
# The bloom-and-fade envelope these two shape is the native feed's
# (vfx_tables.cc envelope): 0 outside (0, 1), t/RISE_FRACTION while rising,
# then (1 - decay) ** DECAY_EXPONENT -- a fast bloom and a slow fade.

# Nudge steps for the live dev keys (engine/dev_keybindings.py). Sized as a
# sensible FRACTION of the value each moves, so a press is visible without
# being a third of the range. The intensity step was cut 1.0 -> 0.25
# alongside the 6.0 -> 1.5 recalibration, for the same reason.
PEAK_INTENSITY_STEP = 0.25
RADIUS_FACTOR_STEP = 2.0

# Live, per-session values seeded from the constants above. The dev keys move
# THESE, never the module constants: a live experiment must not become the
# shipped default by accident -- you read the number off stderr and paste it
# in deliberately. Deliberately NOT cleared by reset(), which is mission
# state; tuning survives a mission swap so a calibration session is not lost
# to loading a different mission.
_peak_intensity = PEAK_INTENSITY
_radius_factor = RADIUS_FACTOR


def nudge_peak_intensity(delta):
    """Move the bloom's peak brightness. Dev tuning only."""
    global _peak_intensity
    _peak_intensity = max(0.0, min(60.0, _peak_intensity + delta))
    _h.explosion_lights_set_tuning(_peak_intensity, _radius_factor)
    return _peak_intensity


def nudge_radius_factor(delta):
    """Move the light's reach, as a multiple of the fireball's drawn size.

    Ceiling raised 20 -> 60 on request after a live look. Worth knowing what
    the top of that range does: the renderer's attenuation reference GROWS with
    radius above the 40 GU ship-scale ceiling, so a very large radius flattens
    the falloff rather than merely extending it. At factor 60 a warbird
    fireball reaches 660 GU and lights nearly everything on screen about
    equally, which reads as the whole scene brightening rather than as a blast
    throwing light. If that is the look, it is available.
    """
    global _radius_factor
    _radius_factor = max(0.0, min(60.0, _radius_factor + delta))
    _h.explosion_lights_set_tuning(_peak_intensity, _radius_factor)
    return _radius_factor


def tuning_values():
    """The whole live tuning state, for a one-line stderr readout."""
    return (("peak_intensity", _peak_intensity),
            ("radius_factor", _radius_factor))


# Below this an entry contributes nothing worth the per-instance top-K scan
# that runs for every hull on screen, so it is dropped rather than emitted.
_MIN_EMITTED_INTENSITY = 1e-3

# The tables are NATIVE (native/src/host/vfx_tables.h, vfx_bindings.h;
# native App layer Stage 9+10 Task D2): the blasts that have been born and
# are still glowing, and the death sequences that still have blasts to bear.
# The tunables above stay here, the only home of their numbers, and are
# pushed to the native table at import (and the live nudges on change), so
# retuning is still a Python edit with no rebuild.
_h.explosion_lights_configure(COLOR, RISE_FRACTION, DECAY_EXPONENT,
                              MIN_LIGHT_RADIUS_GU, _MIN_EMITTED_INTENSITY)
_h.explosion_lights_set_tuning(_peak_intensity, _radius_factor)

#: ``register(ship, *, size_gu, count, spacing_s, life_s)``: schedule
#: `count` blasts for a dying ship, `spacing_s` apart. Births land at
#: i*spacing for i in 0..count-1, so the first blast is at t=0 and fires on
#: the next advance() -- mirroring the emission ship_death sets up on the
#: particle controller. `size_gu` is the fireball's drawn size, computed by
#: ship_death and passed in so this module never becomes a second
#: interpreter of that formula. Nothing for count <= 0, size_gu <= 0.0 or
#: life_s <= 0.0. The ship is held by its Object row handle.
register = _h.explosion_lights_register
#: ``register_at(loc, pSet, *, size_gu, life_s)``: one blast at a fixed
#: point, with no ship to follow: the rock death burst's crack flash
#: (engine.rocks.vfx), whose rock leaves its set 0.5 s later. `loc` is a
#: TGPoint3 (or (x, y, z)) in `pSet`'s coordinates. Born at once, then aged
#: by advance() like any scheduled blast.
register_at = _h.explosion_lights_register_at
#: ``advance(dt)``: bear any blasts whose time has come -- a long frame can
#: cross more than one birth time, and every one is borne -- then age the
#: live ones. A blast is born at the ship's CURRENT position (its store
#: position, read through its row) and in its containing set, and both are
#: then fixed: the hull is removed after the throes while the last blast is
#: still burning, and a fireball barely moves relative to its own size. A
#: ship whose row or transform is gone bears nothing (the blast is spent).
advance = _h.explosion_lights_advance
#: ``reset()``: clear every blast and pending sequence (mission swap / test
#: teardown; called from the host loop's swap drain beside
#: ship_death.reset(): a ship that died in the previous mission must not
#: keep lighting the next one from its old world position).
reset = _h.explosion_lights_reset


def render_data() -> list:
    """Light descriptors for the current frame, in the blasts' own set
    coordinates (a readback: the render feed is native_combat.torpedo_feed's
    blend).

    The point-light shape set_dynamic_lights takes: position / color /
    radius / intensity -- plus "set", the set the blast was born in. Radius
    and intensity resolve per frame rather than at birth, so a live nudge
    moves blasts that are already burning.
    """
    return _h.explosion_lights_render_rows()
