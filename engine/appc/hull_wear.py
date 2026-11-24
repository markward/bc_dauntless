"""Plating wear from the hull damage a hit actually dealt.

Every weapon's real hull damage becomes wear in the instance's
HullDamageStore. Projectile and collision wear is sent on EVERY hit
(`host_io.hull_damage_add`): the C++ store merges co-located hits, so nothing
is gained by summing here and a volley spread over the hull lands where each
shot struck. Only phaser ticks accumulate (a beam deposits a few hull per
tick, every tick): the pending entry is kept in the ship's BODY frame,
converted once when the tick lands, so a ship that moves or turns before the
flush still gets the wear where the beam touched it. A pending entry is sent
on the scorch-throttle emit, by `drain` once the window elapses, and early
when a new tick lands farther from it than the store would merge.

On an articulated (posed) ship the wear bindings attribute each point to the
part it lies on, by geometry, and store it in that part's REST frame, so the
damage moves with the part (layered damage phase 4 §2.1). Nothing here names
a part: a pending phaser entry holds a POSED body point and is attributed
when it is sent, with the pose the part has then (the window is
DECAL_EMIT_INTERVAL, 0.2 s), so the per-tick path pays nothing for it.
Visible damage only: nothing here touches hull, subsystem or shield health.

The table and its walk are HIT_PRESENT's native body's since Stage 9+10
Task D5 (native/src/host/hit_present.h, THE PENDING TABLE: per ship row,
insertion order, the ship held strongly until the entry is sent); each send
runs the part check, hull_breakup.after_wear's C body, called directly
(isolated: a failure there never costs the hit its wear). The constants
are plain module values pushed at hit_feedback's import, except
PHASER_RATE and COLLISION_MIN_HULL_DAMAGE, which the body reads from this
module at use: Developer Options -> "Hull damage"
(engine/dev_hull_damage_tuning) cycles them, and its reset restores the
DEFAULT_* constants, never a re-read of the live value.
"""
import _dauntless_host as _h

REFERENCE_DAMAGE = 500.0       # stock photon hull damage == 1 wear
PROJECTILE_MIN = 0.25
PROJECTILE_MAX = 1.5
DEFAULT_PHASER_RATE = 1.0      # x hull damage / REFERENCE_DAMAGE, per tick
PHASER_RATE = DEFAULT_PHASER_RATE
DEFAULT_COLLISION_MIN_HULL_DAMAGE = 100.0
COLLISION_MIN_HULL_DAMAGE = DEFAULT_COLLISION_MIN_HULL_DAMAGE
COLLISION_MAX = 1.5
# Mirrors HullDamageStore::kMergeFactor: a tick farther than this x reach from
# the pending point would not merge in the store, so it flushes the pending.
MERGE_FACTOR = 0.5

_SURFACE = 1


def wear_for_hit(weapon_type, absorbed_hull, decal_dent=0.0):
    """The wear a hit's real hull damage lands: the native body's rule
    (hit_present.h), PHASER_RATE / COLLISION_MIN_HULL_DAMAGE read at use."""
    from engine.appc import effect_queue
    return _h.hit_present_wear_for_hit(
        effect_queue._HIT_WEAPON_CODES.get(weapon_type,
                                           effect_queue.HIT_WEAPON_NONE),
        float(absorbed_hull), float(decal_dent))


#: drain(now=None): per frame, send every pending entry whose throttle
#: window (hit_feedback.DECAL_EMIT_INTERVAL) has elapsed, so wear held after
#: a beam stops is never stranded. Native (THE PENDING TABLE).
drain = _h.hull_wear_drain

#: reset(): drop every pending entry (a mission swap, tests).
reset = _h.hull_wear_reset


def pending() -> list:
    """TEST READBACK: [(ship, iid, body_point, body_normal, radius,
    model_per_gu, wear, since)], in insertion order."""
    return _h.hull_wear_pending()
