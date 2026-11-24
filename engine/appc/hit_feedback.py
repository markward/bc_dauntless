"""Damage-impact feedback: HIT_PRESENT's Python half.

combat.apply_hit (and the native damage kernels) queue each hit's
presentation as a HIT_PRESENT effect-queue entry, just before its
WEAPON_HIT (native damage M2, engine/appc/effect_queue.py), so both run at
the tick boundary. Its delivery is NATIVE since Stage 9+10 Task D5
(native/src/host/hit_present.h: classify, the shield flash, the hull visual
and smoke gates, the audio edge, the camera kick, the decal, the plating
wear and the severance share, in that order, with Python's swallow). This
module keeps what stays Python:

- the constants, every one the native body reads, pushed once at import
  (``_install_native``); a change here needs no rebuild, only a reload;
- ``_play_audio``, the audio callout (the SDK sound picker, in the
  presentation scope), called on an audio edge;
- ``classify`` / ``spark_params`` / ``shield_impact_intensity``: the native
  body's own rules as bindings (one rule, one place);
- ``reset_audio_throttle``: the edge's stamps, cleared at a view-mode change
  and a mission swap.

Severity rule (spec §3.1):
- CRITICAL iff a non-hull subsystem flipped state this tick.
- SHIELD iff shields absorbed > 0 and nothing else absorbed anything.
- HULL otherwise.
"""
from enum import IntEnum

import _dauntless_host as _h


class Severity(IntEnum):
    SHIELD = 0
    HULL = 1
    CRITICAL = 2


# ── Spark-burst policy (transient impact VFX) ──────────────────────────────
# Sparks fire on a *heavy direct hit* (absorbed_hull magnitude) OR on any
# CRITICAL subsystem transition. Magnitude-based so a single torpedo clears
# the bar while per-tick phaser dribble does not. Policy lives here; the
# renderer only renders the count it is told.
SPARK_HULL_THRESHOLD = 80.0   # game-units of hull damage in one hit (tune-by-eye)

# Peak brightness of the shield impact flash — the seed handed to the
# shield_pass, which decays exponentially from there. Both are tune-by-eye and
# both are pure Python: changing them needs no rebuild.
#
# The seed is per PUSH, and the two weapon families push at wildly different
# rates. ShieldState keeps the 8 most recent hits and the shader SUMS them, so
# a phaser — which applies damage every tick — holds all 8 slots full of
# near-simultaneous, near-co-located splashes: at 60 Hz with ShieldGlowDecay
# 1.0 that is a summed intensity of 2.46 from this 0.325 seed. A torpedo is a
# single push. Sharing one seed left torpedo impacts 7.6x dimmer than phaser
# ones, which is exactly how they read in game.
#
# Both seeds were cut 35% (0.5/2.0 -> 0.325/1.3) in the HDR brightness pass:
# the flashes were blowing out against the rest of the tone-mapped scene. The
# ratio between them is unchanged, so the phaser/torpedo split above still holds.
#
# BC draws the same asymmetry: a shield hit always shows the glow, and a
# torpedo ADDITIONALLY fires Effects.TorpedoShieldHit subject to a magnitude
# check, while no PhaserShieldHit handler exists at all (stbc_reference
# spec/ShieldFacingDamage.md §4.3) — the same split _play_audio already makes.
SHIELD_IMPACT_INTENSITY = 0.325         # per phaser tick (and the default)
SHIELD_IMPACT_INTENSITY_TORPEDO = 1.3   # one discrete impact
# A rock striking raised shields (the only collision that reaches the shields:
# ship and planet collisions bypass them). Tuned by eye live 2026-10-01 -- at
# the torpedo seed the flash was invisible under the rock's breakup burst.
SHIELD_IMPACT_INTENSITY_ROCK = 13.0

# Python mirror of renderer kShieldSplashReachPerRadius (shield_state.h): the
# splash reach in GU is `radius * this`, clamped to [0.6, 2.0]. Lets a caller
# with a physical size (a rock's contact radius) ask for a reach directly.
# MUST match shield_state.h.
SHIELD_SPLASH_REACH_PER_RADIUS = 10.0


# Smallest fraction of a hit the shields must actually absorb before the flash
# is drawn at all.
#
# A "fully drained" arc is never at zero: ShieldSubsystem.Update regenerates
# every face every frame while the generator is on (subsystems.py:1699), so an
# arc the HUD draws as empty regains charge_per_second * power * dt each frame.
# A 60 Hz phaser tick absorbs that trickle, and before this gate existed that
# was enough to paint a FULL-brightness flash on an arc that had stopped
# roughly 2% of the shot. Fully-offline shields looked right only because regen
# and shields_block are both gated off there, so nothing is absorbed at all.
#
# The threshold also protects the renderer's 8-slot hit ring: trickle hits are
# pushed at 60 Hz and would evict genuine flashes even when scaled to nearly
# invisible.
#
# OUR DESIGN, not recovered BC behaviour — the clean-room spec describes how
# much damage a draining facing passes through, not how bright the flash is.
SHIELD_IMPACT_MIN_ABSORBED_FRACTION = 0.05


def shield_impact_intensity(weapon_type: str | None,
                            single_impact: bool = False) -> float:
    """Seed brightness for a shield flash from `weapon_type`: the native
    body's rule (hit_present.h). Anything that is not a torpedo -- phaser,
    tractor, collision, unknown -- takes the per-tick default. Torpedoes and
    the disruptor/pulse bolts that share their payload path get the
    single-impact seed, as does any hit the caller flags `single_impact` (a
    collision's closing impact, which is one push; its grind frames are
    per-frame pushes and keep the per-tick seed); a single-impact collision
    the rock seed."""
    from engine.appc import effect_queue
    return _h.hit_present_shield_intensity(
        effect_queue._HIT_WEAPON_CODES.get(weapon_type,
                                           effect_queue.HIT_WEAPON_NONE),
        bool(single_impact))


SPARK_KIND_PHASER = 0    # cool white-blue, fewer, tight cone
SPARK_KIND_TORPEDO = 1   # hot orange, more, wide cone (also disruptor/default)
SPARK_KIND_ROCK = 2      # grey-brown dust and grit, near-spherical (any hit on a rock)

_SPARK_BASE_COUNT = {SPARK_KIND_PHASER: 6, SPARK_KIND_TORPEDO: 12,
                     SPARK_KIND_ROCK: 10}
_SPARK_CRITICAL_MULT = 1.5


def spark_params(*, weapon_type, severity, absorbed_hull):
    """Return (spark_count, spark_kind). count == 0 means no burst: the
    native body's rule (hit_present.h). `severity` is a Severity."""
    return _h.hit_present_spark_params(weapon_type == "phaser", int(severity),
                                       float(absorbed_hull))


# Decal-emission throttle. A continuous phaser beam ticks ~60x/s; emitting a
# decal every tick saturates the 24-slot per-instance ring, so decals are
# FIFO-evicted within ~0.3 s -- before they can cool over T_GLOW. Cap to a few
# decals/sec per (ship, weapon class) so a beam leaves a short cooling trail.
# The stamps are native (hit_present.h THE THROTTLES; keyed by row handle).
DECAL_EMIT_INTERVAL = 0.2  # game-time seconds between decals per (ship, class)


def reset_decal_throttle() -> None:
    """Clear the decal throttle's stamps (a mission swap, tests)."""
    _h.hit_present_reset_decals()


def classify(*, absorbed_shields: float, absorbed_subsystem: float,
             absorbed_hull: float, sub_transition,
             subsystem, hull) -> Severity:
    """The native body's classify (hit_present.h): any transition given
    counts (the body reads HIT_PRESENT's code, nonzero for one)."""
    return Severity(_h.hit_present_classify(
        0 if sub_transition is None else 1, subsystem, hull,
        float(absorbed_shields), float(absorbed_subsystem),
        float(absorbed_hull)))


# Per-(ship, severity) audio edge-trigger (native: hit_present.h).
# Reason: a hit is presented every weapon-impact tick (60Hz x N beams during
# continuous phaser fire). Without gating, each tick spawns a new
# positional source and OpenAL's 256-source cap is exhausted within
# seconds -- plus a 60Hz impact loop reads as noise, not as feedback.
# Audio fires on the first tick of a contiguous burst: a gap of at least
# _AUDIO_CONTACT_GAP_S since the previous hit on this (ship, severity) marks
# a fresh contact. Continuous fire updates the stamp each tick but only plays
# once at the start of the burst. The gap is GAME time (the smoke and decal
# throttles' clock): several sim ticks run in one frame, microseconds apart
# on the wall clock, so a wall-clock gap made a slow frame play fewer
# sounds. A stamp from the future (the clock restarted) is stale: it plays.
_AUDIO_CONTACT_GAP_S = 0.15


def reset_audio_throttle() -> None:
    """Clear the per-(ship, severity) edge-trigger state. Called by
    tests, by view-mode transitions and at a mission swap."""
    _h.hit_present_reset_audio()


def _play_audio(severity: Severity, point, weapon_type: str | None = None) -> None:
    """Look up the tier's sound name and play positionally. Silent on
    missing sound manager or missing sound name.

    SDK semantics (Effects.py):
        SHIELD + phaser  → silent (no PhaserShieldHit handler exists)
        SHIELD + torpedo → g_lsWeaponExplosions (TorpedoShieldHit)
        SHIELD + None    → silent (safe default for unknown sources)
        HULL              → g_lsWeaponExplosions
        CRITICAL          → g_lsSubsystemCriticals (Project 4 extension)
    """
    # Deferred so test imports of hit_feedback don't require App to be
    # loaded yet (matches the App shim's lazy-load pattern elsewhere).
    import App
    mgr = getattr(App, "g_kSoundManager", None)
    if mgr is None:
        return
    # The SDK picker draws GetRandomNumber: inside the presentation scope that
    # is the presentation generator, so a sound played or throttled never
    # shifts a gameplay roll (engine/appc/presentation_rng.py).
    from engine.appc import presentation_rng
    with presentation_rng.scope():
        name = _pick_sound(severity, weapon_type)
    if name is None:
        return

    snd = mgr.GetSound(name)
    if snd is None:
        return
    snd.Play(position=(point.x, point.y, point.z))


def _pick_sound(severity: Severity, weapon_type: str | None):
    """The tier's sound name (an SDK random pick), or None for silence."""
    if severity == Severity.SHIELD:
        if weapon_type != "torpedo":
            return None
        try:
            import LoadTacticalSounds
            return LoadTacticalSounds.GetRandomSound(
                LoadTacticalSounds.g_lsWeaponExplosions)
        except Exception:
            return None
    if severity == Severity.HULL:
        try:
            import LoadTacticalSounds
            return LoadTacticalSounds.GetRandomSound(
                LoadTacticalSounds.g_lsWeaponExplosions)
        except Exception:
            return None
    # CRITICAL
    try:
        import LoadDamageHitSounds
        picker = LoadDamageHitSounds.GetRandomSound
        if picker is None:
            # LoadSounds() hasn't run yet — fall back to first entry.
            return LoadDamageHitSounds.g_lsSubsystemCriticals[0]
        return picker(LoadDamageHitSounds.g_lsSubsystemCriticals)
    except Exception:
        return None


def _install_native() -> None:
    """HIT_PRESENT's native body's Python half (hit_present.h): its two
    callouts, _play_audio and _emit_smoke (each looked up on its module at
    the call, so a patched one is called; the part check and the severance
    are C bodies called directly, checkpoint A sweep A2; its swallow is the
    C log_swallowed, OVR-1 slice 4f: no callout),
    its constants from their one home each, the Severity members, the weapon
    names and TGPoint3, hull_wear (whose two Developer Options knobs the
    body reads at use) and the transition names (the install checks the
    codes the body hard-codes against them)."""
    from engine.appc import (damage_decals, effect_queue, hull_hit_smoke,
                             hull_wear, particles)
    from engine.appc.math import TGPoint3
    codes = effect_queue._HIT_WEAPON_CODES
    _h.hit_present_install(
        (("engine.appc.hit_feedback", "_play_audio"),
         ("engine.appc.hull_hit_smoke", "_emit_smoke")),
        {"spark_threshold": float(SPARK_HULL_THRESHOLD),
         "kind_phaser": SPARK_KIND_PHASER,
         "kind_torpedo": SPARK_KIND_TORPEDO,
         "kind_rock": SPARK_KIND_ROCK,
         "base_phaser": _SPARK_BASE_COUNT[SPARK_KIND_PHASER],
         "base_torpedo": _SPARK_BASE_COUNT[SPARK_KIND_TORPEDO],
         "base_rock": _SPARK_BASE_COUNT[SPARK_KIND_ROCK],
         "critical_mult": float(_SPARK_CRITICAL_MULT),
         "shield_intensity": float(SHIELD_IMPACT_INTENSITY),
         "shield_intensity_torpedo": float(SHIELD_IMPACT_INTENSITY_TORPEDO),
         "shield_intensity_rock": float(SHIELD_IMPACT_INTENSITY_ROCK),
         "min_absorbed_fraction": float(SHIELD_IMPACT_MIN_ABSORBED_FRACTION),
         "decal_interval": float(DECAL_EMIT_INTERVAL),
         "audio_gap": float(_AUDIO_CONTACT_GAP_S),
         "wclass_heat": damage_decals.WEAPON_CLASS_HEAT_GLOW,
         "wclass_scorch": damage_decals.WEAPON_CLASS_SCORCH,
         "wclass_scuff": damage_decals.WEAPON_CLASS_SCUFF,
         "radius_scale": {int(k): float(v) for k, v
                          in damage_decals._RADIUS_SCALE.items()},
         "radius_scale_default": float(damage_decals.decal_radius_scale(-1)),
         "intensity_reference": float(
             damage_decals.INTENSITY_REFERENCE_DAMAGE),
         "smoke_roll": {codes[w]: int(n) for w, n
                        in hull_hit_smoke._HULL_SMOKE_ROLL.items()},
         "smoke_throttled": tuple(codes[w] for w
                                  in hull_hit_smoke._THROTTLED_WEAPONS),
         "smoke_interval": float(hull_hit_smoke.SMOKE_EMIT_INTERVAL),
         "effect_level": int(particles.EffectController_GetEffectLevel()),
         "effect_medium": int(particles.EffectController.MEDIUM),
         "reference_damage": float(hull_wear.REFERENCE_DAMAGE),
         "projectile_min": float(hull_wear.PROJECTILE_MIN),
         "projectile_max": float(hull_wear.PROJECTILE_MAX),
         "collision_max": float(hull_wear.COLLISION_MAX),
         "merge_factor": float(hull_wear.MERGE_FACTOR),
         "surface": int(hull_wear._SURFACE)},
        (Severity.SHIELD, Severity.HULL, Severity.CRITICAL),
        tuple(effect_queue._HIT_WEAPONS), TGPoint3, hull_wear,
        tuple(effect_queue._TRANSITIONS))


_install_native()
