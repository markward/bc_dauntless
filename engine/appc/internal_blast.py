"""SPIKE (damage redesign): internal explosions.

A destroyed subsystem blows out from INSIDE the hull, but only where its blast
reaches the hull (Mark, 2026-10-20: a subsystem buried too deep shows
nothing). The native condition chain (damage.cc condition_changed) queues
every DESTROYED transition here; the host loop drains the queue per tick, because the emitters need the
ship -> render-instance map that only exists there. For each blast:

1. The sphere: the subsystem's world mount, radius = GetRadius() *
   RADIUS_SCALE (GU).
2. Exit points: rays cast from OUTSIDE the sphere back toward its centre find
   the hull surface along EXIT_DIRS; hits inside the sphere are where the
   blast breaks out. None -> contained: nothing is drawn at all.
3. At up to MAX_EXITS spread-out exit points: a persistent INTERNAL damage
   record (weapon class 3) ON THE HULL, whose wear is STRENGTH, so the
   plating shader fails the layers inside-out around it (opaque.frag
   plating_internal), plus a critical hit flash with torpedo sparks and a
   breach burst (debris + venting). The blast breaks out through the nearest
   hull with full force: the hole is larger the deeper the hull sits inside
   the sphere (hole_radius), never below HOLE_MIN of the blast. A record at
   the subsystem's centre was tried first and only ever grazed the hull --
   the hull sits near the sphere's edge, where its falloff is ~0.
Gameplay is untouched -- the subsystem is already destroyed.

The queue is NATIVE (native App layer Stage 9+10 Task C3;
native/src/host/damage_queues.h): ``queue`` keeps its checks here and
appends to it (the cap evicting the OLDEST entry); ``advance``, ``reset`` and
``hole_radius`` ARE the C bindings, which find the exits with the host's own
``ray_trace_mesh`` body, lay the records, call ``hit_vfx.spawn``,
``hull_breakup.after_wear`` and ``print`` by name at each call. ``entries()``
is a readback.
"""

import _dauntless_host as _h

RADIUS_SCALE = 1.4        # blast sphere = hardpoint radius x this
STRENGTH = 10.0           # wear at the hole centre: torn through out to ~0.6 of it (breach 4.5)
MAX_EXITS = 3
HOLE_K = 1.1              # hole radius = blast radius x HOLE_K x sqrt(1 - d/R)...
HOLE_MIN = 0.35           # ...but never below this fraction of the blast radius
ADD_DAMAGE_MAX_HOLE_GU = 0.35  # AddDamage holes (death cascade, missions) cap here,
                               # near BC's 0.30 GU kHullCarveRadiusMaxGu
MAX_PENDING = 64
MAX_PENDING_AGE = 5.0     # s a blast waits for its ship's render instance

# The native queue reads these (pushed once; their only home is here).
_h.dq_ib_configure(STRENGTH, MAX_EXITS, HOLE_K, HOLE_MIN,
                   ADD_DAMAGE_MAX_HOLE_GU, MAX_PENDING, MAX_PENDING_AGE)

#: ``reset()``: clear the queue (mission swap / test teardown).
reset = _h.dq_ib_reset
#: ``advance(dt=0.0, ship_instances=None)``: blast every queued entry whose
#: ship is realised (dropped after its blast, raise-safe); age the rest,
#: dropping them at MAX_PENDING_AGE.
advance = _h.dq_ib_advance
#: ``hole_radius(blast_radius, dist)``: the hole opened at an exit point
#: `dist` from the blast centre (GU).
hole_radius = _h.dq_ib_hole_radius


def queue(sub) -> None:
    """Called on a subsystem's transition to DESTROYED."""
    ship = sub._climb_to_ship() if hasattr(sub, "_climb_to_ship") else None
    if ship is None:
        return
    if hasattr(ship, "GetHull") and ship.GetHull() is sub:
        return                                   # hull = ship death, not a blast
    if hasattr(ship, "IsDying") and ship.IsDying():
        return
    try:
        radius = float(sub.GetRadius()) * RADIUS_SCALE
    except Exception:
        return
    if radius <= 0.0:
        return
    _h.dq_ib_queue(ship, sub, radius)


def entries() -> list:
    """The queue as fresh dicts {"ship", "sub", "radius", "age"}, in order
    (a readback)."""
    return _h.dq_ib_rows()
