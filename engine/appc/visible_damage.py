# engine/appc/visible_damage.py
"""BC visible-damage API -> Internal hull-damage records.

The SDK's pre-wreck `Damage*.py` scripts (authored by the original DamageTool)
call `pShip.AddObjectDamageVolume(x, y, z, influRad, strength)` — a body-frame
damage sphere — and `Effects.DeathExplosionDamage` calls the runtime sibling
`pShip.AddDamage(pEmitPos, fRadius, fDamage)`. `DamageableObject` routes both
here, and each becomes ONE Internal record in the hull's HullDamageStore
(`host_io.hull_damage_add`, kind 3): the plating fails inside-out around it,
torn through at the core with members and stripped plating around.

The record needs the ship->instance-id map, which only exists in the
host-loop tick. But the authored calls arrive during a mission's
`Initialize`, BEFORE the set's render instances are realized (the ship has no
`iid` yet). So we QUEUE each request and DRAIN it per-tick from `advance()`
once the ship's instance is realized — the same deferred pattern as the
warp-core breach's records (`engine/appc/warp_core_breach.py`). Authored
damage bypasses the combat path's eligibility gate (it is content, not beam
clutter) and emits all of a ship's volumes at once, within the frame budget.

The hole is sized by the volume's radius (floored at MIN_HOLE_RADIUS_GU, times
BC's DamageRadMod) under a cap that scales with `strength`; see ADD_DAMAGE_*.

The queue is NATIVE (native App layer Stage 9+10 Task C3;
native/src/host/damage_queues.h): the queue_* functions keep their checks
and conversions here and append to it; ``clear_for``, ``reset`` and
``advance`` ARE the C bindings, which resolve each entry in the ship body
frame, probe the hull (``ray_trace_mesh``), lay the record
(``hull_damage_add`` / ``damage_decal_add``) through the host's own binding
bodies and call ``hull_breakup.after_wear`` (looked up at each call).
``entries()`` is a readback. The budget is wall clock (steady_clock, spec
2026-11-19 §14 Q1); ``advance``'s `clock` (seconds) replaces it for tests.
"""
import _dauntless_host as _h

# The native advance reads internal_blast's constants and the plating dials'
# wear: both modules push theirs at import.
from engine.appc import internal_blast, plating_dials  # noqa: F401

# Pending requests linger at most this long (game seconds) waiting for the
# ship's render instance to be realized, then drop — so a headless run, a culled
# ship, or a failed spawn never leaks an un-emittable entry.
MAX_PENDING_AGE = 5.0

# Per-frame time budget for emitting queued volumes (ms). A dying ship's SDK
# cascade can land 2-6 in one frame (when each was a voxel carve brush pass,
# ~5.7 ms each in Debug for a Sovereign: perf-register P-4, SIG-044; each is
# now a mesh probe plus a record). advance() always emits at least one, so the
# queue drains; the rest wait a frame or two, which the cascade's ~0.2 s blast
# spacing hides. Only the visible hole waits -- AddDamage's gameplay damage is
# applied when called.
CARVE_BUDGET_MS = 3.0

# Standoff (GU) for the surface-normal probe in `_mesh_normal`: the ray starts
# this far outside the sample point along the radial and casts twice as far
# back inward. Small and local on purpose -- a long cast from outside the
# bounding sphere would hit whatever hull piece happens to be in front (a
# nacelle occluding the saucer) rather than the surface actually being damaged.
NORMAL_PROBE_MARGIN_GU = 0.5

# Hole-radius floor (GU) for a volume: authored wrecks carry their own size,
# so a tiny influRad still leaves a visible hole (before DamageRadMod).
MIN_HOLE_RADIUS_GU = 0.25

# AddDamage hole size and wear (Ruling 5, 2026-10-21) -- a DELIBERATE
# departure from BC's fixed fRadius x 0.25 / 600, at Mark's request: death
# explosions read "all very even in size", and every 600 hole wore past deck
# break, so a dead hull showed straight through to its nacelles. The hole cap
# scales with strength / 600 inside [MIN, MAX]; below BLOW_THROUGH strength
# the wear tears into the rooms (ROOM_FRACTION of the way from breach to deck
# break, read from the live plating dials) and the decks hold; at or above it
# (the cascade's big tier, m >= 1.8 at 600) it is internal_blast.STRENGTH.
ADD_DAMAGE_HOLE_SCALE_MIN = 0.5
ADD_DAMAGE_HOLE_SCALE_MAX = 3.0
ADD_DAMAGE_ROOM_FRACTION = 0.7
ADD_DAMAGE_BLOW_THROUGH_STRENGTH = 1080.0

# Size multiplier on the VISIBLE half of AddDamage (queue_world_hole) while
# a `hole_scale` block is active -- the death cascade's blast size tier.
# AddDamage's gameplay half (combat.apply_hit) never sees it.
_hole_scale = 1.0


class hole_scale:
    """`with hole_scale(m): ship.AddDamage(...)` scales the queued visible
    radius and strength by m; gameplay damage is untouched."""

    def __init__(self, m):
        self._m = float(m)
        self._prev = 1.0

    def __enter__(self):
        global _hole_scale
        self._prev = _hole_scale
        _hole_scale = self._m
        return self

    def __exit__(self, *exc):
        global _hole_scale
        _hole_scale = self._prev
        return False


def current_hole_scale() -> float:
    return _hole_scale


# The native queue reads these (pushed once; their only home is here).
_h.dq_vd_configure(MAX_PENDING_AGE, CARVE_BUDGET_MS, NORMAL_PROBE_MARGIN_GU,
                   MIN_HOLE_RADIUS_GU, ADD_DAMAGE_HOLE_SCALE_MIN,
                   ADD_DAMAGE_HOLE_SCALE_MAX, ADD_DAMAGE_ROOM_FRACTION,
                   ADD_DAMAGE_BLOW_THROUGH_STRENGTH)


def queue_body_volume(ship, x, y, z, influRad, strength=0.0) -> None:
    """Queue an authored body-frame damage sphere (SDK AddObjectDamageVolume).
    `influRad` is the metaball influence radius (merge proximity + size floor);
    `strength` is the BC field strength (300/600) that also accumulates with
    nearby combat damage."""
    if ship is None:
        return
    _h.dq_vd_queue_body(ship, float(x), float(y), float(z), float(influRad),
                        float(strength))


def queue_world_hole(ship, pEmitPos, fRadius, fDamage=0.0) -> None:
    """Queue AddDamage's visible hole (DamageableObject.AddDamage, e.g.
    Effects.DeathExplosionDamage): once the ship's render instance exists it
    becomes ONE Internal hull-damage record at the world-space point, sized
    and worn by the native advance (ADD_DAMAGE_*), posed-frame. `pEmitPos` is
    a point object (NiPoint3/TGPoint3 with .x/.y/.z); `fRadius` and `fDamage`
    are BC's radius and field strength, both scaled by an active
    `hole_scale`."""
    if ship is None or pEmitPos is None:
        return
    try:
        wp = (float(pEmitPos.x), float(pEmitPos.y), float(pEmitPos.z))
    except (AttributeError, TypeError):
        return
    _h.dq_vd_queue_world(ship, wp[0], wp[1], wp[2],
                         float(fRadius) * _hole_scale,
                         float(fDamage) * _hole_scale)


def queue_body_scuff(ship, x, y, z, radius_gu, tangent_body=(1.0, 0.0, 0.0),
                     intensity=1.0, dent=0.0) -> None:
    """Queue a collision-scuff DECAL (no damage record) at a body-frame point. Used by
    the developer Damage Preview mission to seed known scuffs for live tuning.
    `tangent_body` is the slip direction in the body frame; `dent` is the
    impact weight (1 crumples, 0 scrapes); realised through
    host_io.damage_decal_add's body once the ship's render instance exists."""
    if ship is None:
        return
    pt = (float(x), float(y), float(z))
    radius, inten = float(radius_gu), float(intensity)
    # Stored as given: a tangent not of length 3 fails at advance's unpack
    # (logged and dropped there), as the deleted Python's did.
    tangent = tuple(float(c) for c in tangent_body)
    _h.dq_vd_queue_scuff(ship, pt[0], pt[1], pt[2], radius, inten, tangent,
                         float(dent))


#: ``clear_for(ship)``: drop a ship's not-yet-emitted volumes
#: (DamageableObject.RemoveVisibleDamage). Clears only PENDING volumes:
#: clearing already-emitted records needs a native HullDamageStore clear
#: binding (not yet implemented).
clear_for = _h.dq_vd_clear_for
#: ``reset()``: clear the queue (mission swap / test teardown).
reset = _h.dq_vd_reset
#: ``advance(dt=0.0, ship_instances=None, budget_ms=None, clock=None)``:
#: emit queued volumes for any ship whose render instance is now realized,
#: in queue order, until `budget_ms` (None: CARVE_BUDGET_MS) is spent (always
#: at least one); keep the rest -- unrealized ones age out after
#: MAX_PENDING_AGE, budget-held ones never age. Raise-safe per entry.
advance = _h.dq_vd_advance


def entries() -> list:
    """The queue as fresh dicts, in order (a readback): {"ship", "kind",
    "pt", "influ", "strength", "age"} for "body" / "world", {"ship", "kind",
    "pt", "radius", "intensity", "tangent", "dent", "age"} for "scuff"."""
    return _h.dq_vd_rows()
