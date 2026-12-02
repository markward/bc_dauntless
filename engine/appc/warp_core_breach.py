# engine/appc/warp_core_breach.py
"""Warp-core breach: the dramatic VFX layer when a ship's Warp Core
(PowerSubsystem) condition crosses from >0 to 0.

Armed once per ship by the objects.py zero-crossing hook (direct core kill,
hull-death cascade, or a neighbour's breach). The detonation -- driven from
advance() -- spawns a shockwave ring and starts the hull wound: three Internal
hull-damage records growing at the core (t = 0, 0.5, 1.0 s; 0.4, 0.7, 1.0 x
R, R = clamp(0.25 x GetRadius(), 0.1, 1.2) GU, wear 10), then the part check.
The core sits inside the hull, so they tear it open from within -- the
self-destruction the breach AoE skips (it skips the source ship). Each ship
detonates at most once; chains from further arms resolve in the same tick via
the non-recursive drain loop.

It deals NO damage: BC has no special warp-core AoE. Collateral damage on death
is BC's faithful m_splashDamage (loadspacehelper sets it on every ship),
applied by engine.appc.splash_damage from ship_death.begin -- which fires on
this same warp-core death (subsystems.py calls both arm() and ship_death.begin).
The earlier artistic AoE (centre damage = core max condition over 40 GU) was
removed in favour of that faithful mechanism.

The queue, the breached set and the wounds are NATIVE (native App layer
Stage 9+10 Task C3; native/src/host/damage_queues.h): ``arm``, ``advance``
and ``reset`` ARE the C bindings (no Python frame); the detonation is
``_dauntless_host.dq_breach_detonate`` (no Python name). The drain calls
the C detonate directly (Ruling OVR-1 option A); the part check is
``hull_breakup.after_wear``'s C body, called directly, too; the
shockwave goes into the native VFX table (shockwaves.py). ``armed()``,
``breached()`` and ``growing()`` are readbacks.

See docs/superpowers/specs/2026-06-20-warp-core-breach-design.md.
"""
import _dauntless_host as _h

BREACH_RADIUS_GU       = 40.0  # shockwave ring max radius; tuned to the dramatic
                               # visual (was 1.3, then 4.0, then 20.0). ~7 km.

# The hull wound: (seconds after detonation, fraction of R) per Internal
# record. R is a fraction of the ship's BOUNDING-SPHERE radius (GetRadius(),
# ~4 GU for a Galaxy): a big wound, not the whole ship.
CORE_RECORDS = ((0.0, 0.4), (0.5, 0.7), (1.0, 1.0))
CORE_RADIUS_SHIP_FRACTION = 0.25
CORE_RADIUS_MIN_GU = 0.1       # a tiny hull still shows a wound
CORE_RADIUS_MAX_GU = 1.2       # never the whole hull, whatever its size
CORE_WEAR = 10.0               # torn through at the core (internal_blast.STRENGTH)
_INTERNAL = 3                  # HullDamageStore kind: Internal

# The native queue reads these (pushed once; their only home is here).
_h.dq_breach_configure(BREACH_RADIUS_GU, list(CORE_RECORDS),
                       CORE_RADIUS_SHIP_FRACTION, CORE_RADIUS_MIN_GU,
                       CORE_RADIUS_MAX_GU, CORE_WEAR, _INTERNAL)

#: ``arm(ship)``: queue `ship` to detonate. Idempotent: a ship already
#: queued or already breached (by identity) is ignored, and None. This is
#: the single-fire guarantee.
arm = _h.dq_breach_arm
#: ``advance(dt, ship_instances=None)``: grow every wound already open by
#: `dt` (laying the records now due, the part check after the last), then
#: drain the armed queue FIFO, detonating each ship through the C
#: ``detonate`` (a fresh wound lays its first record at once). A detonation
#: may arm further ships (chains), drained in the same call; the breached set
#: guarantees termination.
advance = _h.dq_breach_advance
#: The detonation (``dq_breach_detonate(ship, ship_instances=None)``, no
#: Python name): the shockwave ring at the core's world position and the
#: hull wound. No damage (splash_damage owns collateral). Raise-safe.
#: ``reset()``: clear the armed queue, breached set and open wounds (mission
#: swap / test teardown).
reset = _h.dq_breach_reset


def armed() -> list:
    """The ships queued to detonate, in drain order (a readback)."""
    return _h.dq_breach_rows()[0]


def breached() -> list:
    """The ships already detonated, in detonation order (a readback)."""
    return _h.dq_breach_rows()[1]


def growing() -> list:
    """The open wounds as fresh dicts {"ship", "age", "next"} (a
    readback)."""
    return _h.dq_breach_rows()[2]
