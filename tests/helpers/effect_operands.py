"""WEAPON_HIT's operand encoder, for a test that posts the kind itself.

The damage entry posts WEAPON_HIT natively (native/src/combat/src/damage.cc,
native/src/host/combat_effect_queue.h); no engine code builds these operands
any more, so the encoder moved here out of engine/appc/effect_queue.py
(hygiene Task 5, unchanged).
"""
from engine.appc.effect_queue import _xyz


def weapon_hit_operands(*, ship, source, damage, hit_point, normal, radius,
                        subsystem, weapon_type, is_hull_hit) -> tuple:
    """WEAPON_HIT's operands (14, in this order): the encoding the native
    delivery decodes. `weapon_type` is the WeaponHitEvent id
    (WEAPON_HIT_*)."""
    return ((ship, source, float(damage)) + _xyz(hit_point)
            + (normal is not None,) + _xyz(normal)
            + (float(radius), subsystem, int(weapon_type), bool(is_hull_hit)))
