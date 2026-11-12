"""Python side of the native collision walk (native App layer, Stage 1).

So far: the per-call set-frame table and the constants the native
geometry reads; the driver arrives later.
"""
from __future__ import annotations

from engine.systems import frames


def set_frames(sets) -> dict:
    """{set mirror handle: (system id, ax, ay, az)} for the mapped `sets`.

    A twin input of ``frames.offset_between``: both come from
    ``frames.frame_of``, so the anchor is exactly the one it subtracts. The
    system id is the index of ``frame.key`` in a per-call key list, so two sets
    share an id exactly when their frame keys are equal. An unmapped set (its own
    one-set frame), a set with no mirror handle or no frame is left out (C++ reads that as 'never interacts')."""
    keys: dict = {}
    table: dict = {}
    for s in sets:
        h = s.__dict__.get("_nslot")
        f = frames.frame_of(s)
        if h is None or f is None or f.key[0] != "system":
            continue
        sid = keys.setdefault(f.key, len(keys))
        ax, ay, az = f.anchor_gu
        table[h] = (sid, ax, ay, az)
    return table


def constants() -> dict:
    """The module constants the native collision code reads, by their Python
    names, read from their one home each time (never typed twice)."""
    from engine.appc import collisions as C
    from engine.appc.combat import SHIELD_ELLIPSOID_AXIS_SCALE
    from engine.appc.hit_feedback import SHIELD_SPLASH_REACH_PER_RADIUS
    return {
        "COLLISION_RESTITUTION": C.COLLISION_RESTITUTION,
        "COLLISION_DAMAGE_COEFF": C.COLLISION_DAMAGE_COEFF,
        "COLLISION_DECAY_TAU": C.COLLISION_DECAY_TAU,
        "COLLISION_FALLBACK_MASS": C.COLLISION_FALLBACK_MASS,
        "COLLISION_GRIND_COEFF": C.COLLISION_GRIND_COEFF,
        "kGrindMinDamageRate": C.kGrindMinDamageRate,
        "COLLISION_RADIUS_SCALE": C.COLLISION_RADIUS_SCALE,
        "SCUFF_RADIUS_MIN_GU": C.SCUFF_RADIUS_MIN_GU,
        "SCUFF_RADIUS_MAX_GU": C.SCUFF_RADIUS_MAX_GU,
        "SHIELD_ELLIPSOID_AXIS_SCALE": SHIELD_ELLIPSOID_AXIS_SCALE,
        "SHIELD_SPLASH_REACH_PER_RADIUS": SHIELD_SPLASH_REACH_PER_RADIUS,
    }
