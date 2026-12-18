"""The wear a hit's real hull damage lands, asked of the native body's rule
by weapon-type string (moved out of engine/appc/hull_wear.py in hygiene
Task 5, unchanged: the hit-present path calls the C directly).
"""
import _dauntless_host as _h


def wear_for_hit(weapon_type, absorbed_hull, decal_dent=0.0):
    """The wear a hit's real hull damage lands: the native body's rule
    (hit_present.h), hull_wear.PHASER_RATE / COLLISION_MIN_HULL_DAMAGE read
    at use."""
    from engine.appc import effect_queue
    return _h.hit_present_wear_for_hit(
        effect_queue._HIT_WEAPON_CODES.get(weapon_type,
                                           effect_queue.HIT_WEAPON_NONE),
        float(absorbed_hull), float(decal_dent))
