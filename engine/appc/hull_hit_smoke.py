# engine/appc/hull_hit_smoke.py
"""SDK-faithful hull-hit smoke puffs.

Reproduces stock BC's `Effects.TorpedoHullHit` / `PhaserHullHit` smoke: a small,
transient smoke puff at a weapon's hull-impact point, emitted probabilistically
and gated on graphics-detail level. This is deliberately NOT continuous,
subsystem-state-driven, or ship-centred — that was the removed
`subsystem_emitters` plume system.

Constants are copied verbatim from `sdk/Build/scripts/Effects.py`
(`CreateWeaponSmoke` -> `CreateSmokeHigh`). See
docs/superpowers/specs/2026-07-09-hull-hit-smoke-faithful-design.md.
"""
import _dauntless_host as _h

from engine.appc import presentation_rng

# Stock rolls (Effects.py): torpedo 20% (rand(10) < 2), phaser 30% (rand(10) < 3).
_HULL_SMOKE_ROLL = {"torpedo": 2, "phaser": 3}

# ── Beam throttle ──────────────────────────────────────────────────────────
# Stock's PhaserHullHit is an ET_WEAPON_HIT handler, so it rolls once per
# hull-hit EVENT. BC's beams apply damage in 0.5 s pulses (stbc_reference
# spec/ShieldFacingDamage.md, graded reviewed-not-tested), giving ~2 rolls/s
# per firing beam. Our beams apply damage -- and therefore present a hit --
# every tick, so the same 30% roll ran 60x/s: 18 emitters/s where stock gets
# 0.3. Each one lives 10.3 s emitting 30 concurrent puffs, so ~210 emitters
# pile up and -- being world-space (see _emit_smoke) -- smear into a
# permanent gas stream along the ship's flight path.
#
# Restore stock's EVENT rate by rolling at most once per interval per
# (target, attacker) pair, BEFORE the roll (a throttled tick consumes no
# draw: rolling first and throttling after would emit on nearly every
# interval). Per-pair, not per-target: each attacker's beam is its own pulse
# train in stock, so five ships beaming one hull must produce five times the
# smoke. Torpedoes are NOT throttled -- they already present once per
# discrete impact, which is exactly stock's event rate.
#
# The gates (a weapon with a roll, not a rock, detail level >= MEDIUM, a
# normal, this throttle, the roll on P, an instance, the body anchor) are
# HIT_PRESENT's native body's since Stage 9+10 Task D5 (native/src/host/
# hit_present.h), its stamps keyed by row handle; they read the constants
# below, pushed at hit_feedback's import. Only _emit_smoke stays Python: the
# callout on a passing roll.
SMOKE_EMIT_INTERVAL = 0.5   # game-time seconds between rolls per (target, source)
_THROTTLED_WEAPONS = ("phaser",)


def reset() -> None:
    """Drop the per-pair throttle state (mission swap / tests)."""
    _h.hit_present_reset_smoke()


def _emit_smoke(ship, body_point, body_normal) -> None:
    """Fire the SDK CreateSmokeHigh recipe (Effects.py fSize=0.3 hull puff).

    The emitter is body-frame anchored to the ship, so it tracks the impact point
    on the moving hull; the puffs themselves are released into WORLD space, so a
    moving ship leaves a trail rather than carrying the cloud with it.

    Stock expresses that split by emitting from the ship node (`pEmitFrom`) while
    attaching the particle geometry to the set's world-space effect root
    (`pAttachTo = pSet.GetEffectRoot()`). Our particle pass has no attach-root
    concept: it encodes "particle lives in world space" as `inherit == 0`, which
    enables the `- emit_vel_world * (1 - inherit) * age` back-projection in
    particle_pass.cc. CreateSmokeHigh's own `SetInheritsVelocity(1)` cancels that
    term and pins every puff to the ship's current transform, so override it.
    """
    import Effects
    fLife = 2.0 + presentation_rng.rand(30) / 10.0
    # The SDK recipe draws GetRandomNumber too: in the scope, from P. Start()
    # runs outside it, so nothing it dispatches inline draws from P.
    with presentation_rng.scope():
        action = Effects.CreateSmokeHigh(
            0.2, fLife, 0.3, ship, body_point, body_normal, ship)
    action.GetController().SetInheritsVelocity(0)
    action.Start()
