# engine/appc/splash_damage.py
"""Faithful death-explosion splash damage.

When a destructible object explodes, BC's engine deals its m_splashDamage
(+0x154) as collateral to every object within m_splashDamageRadius (+0x158) of
it — set on every ship by loadspacehelper.py:100 (MaxCondition*0.1 at radius*2)
and overridden by missions (E7M1 freighters at 1000, E3M2 probe at 1500).

`apply(ship)` is fired once at the death moment (ship_death.begin, and the
lifetime-expiry path). It reuses combat.apply_hit — an explosion damage
primitive, so it BYPASSES SHIELDS (like AddDamage) and applies to EVERY ship in
range with NO allegiance filter (an exploding hull does not pick sides). The
source ship is skipped.

The falloff curve (linear, death_splash_weight: damage.h splash_falloff) is
our best-effort model:
BC's exact application law lives in the DEFERRED DamageableObject::update()
(DamageableObject.md sec 4.4) and is not reconstructed, but the splash AMOUNT
and RADIUS are the ship's real authored values.

This replaces the earlier artistic AoE that hung off the warp-core breach; the
breach now only spawns its VFX (shockwave ring + hull wound records).

Plan 2 (system-frames spec §1/§6) moves this off the retired Plan-1 same-set
stopgap onto FRAMES: the blast centre is expressed in each TARGET's own
set-local frame via frames.offset_between before any distance/hit-trace math
runs, so the hull, the ray trace and the fallback point all agree with the
frame the target actually lives in. Same-set pairs get offset (0, 0, 0) --
byte-identical to the raw-coordinate arithmetic this replaces. Different
frames -> None -> the target is skipped.
"""
import _dauntless_host as _h

#: apply(ship, ship_instances=None): deal `ship`'s splash damage to every
#: other ship within its splash radius (no rock gives or takes one); a
#: no-op when the object carries no splash; each hit's Exception logged.
#: _impact_point(target, centre, ship_instances): the (point, normal) the
#: blast strikes. C since C runtime phase 2 Task 12 slice 3
#: (native/src/host/death_native.h THE THROES).
apply = _h.death_splash_apply
_impact_point = _h.death_impact_point
