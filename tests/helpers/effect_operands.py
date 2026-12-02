"""HIT_PRESENT's and WEAPON_HIT's operand encoders, for a test that posts
the kind itself.

The damage entry posts both kinds natively (native/src/combat/src/damage.cc,
native/src/host/combat_effect_queue.h); no engine code builds these operands
any more, so the encoders moved here out of engine/appc/effect_queue.py
(hygiene Task 5, unchanged: weapon_hit_operands in slice 5L-3,
hit_present_operands in slice 5L-4).
"""
from engine.appc.effect_queue import (_HIT_WEAPON_CODES, _TRANSITIONS,
                                      HIT_WEAPON_NONE)

_TRANSITION_CODES = {t: i for i, t in enumerate(_TRANSITIONS)}


def _xyz(p):
    return (0.0, 0.0, 0.0) if p is None else (float(p.x), float(p.y),
                                               float(p.z))


def hit_present_operands(*, ship, source, point, normal, damage, subsystem,
                         absorbed_shields, absorbed_subsystem, absorbed_hull,
                         sub_transition, has_instances, weapon_type, radius,
                         persist_decal, allow_structural_wear, shield_point,
                         tangent, decal_radius, decal_dent, single_impact,
                         shield_radius) -> tuple:
    """HIT_PRESENT's operands (35, in this order) from a hit's inputs: the
    encoding the native body (hit_present.h) decodes. `has_instances`: the
    hit was given an instances map (delivery reads the ship row's obj_iid,
    not a carried map). A weapon type with no code is HIT_WEAPON_NONE: the
    body only ever compares it with "phaser", "torpedo" and "collision", so
    any other string acts as None does (as WEAPON_HIT's id makes it
    NON_WEAPON)."""
    weapon = _HIT_WEAPON_CODES.get(weapon_type, HIT_WEAPON_NONE)
    return ((ship, source, bool(has_instances)) + _xyz(point)
            + (normal is not None,) + _xyz(normal)
            + (float(damage), subsystem, float(absorbed_shields),
               float(absorbed_subsystem), float(absorbed_hull),
               _TRANSITION_CODES[sub_transition], weapon, float(radius),
               bool(persist_decal), bool(allow_structural_wear),
               shield_point is not None,
               shield_point is not None and shield_point is point)
            + _xyz(shield_point)
            + (tangent is not None,) + _xyz(tangent)
            + (decal_radius is not None,
               0.0 if decal_radius is None else float(decal_radius),
               float(decal_dent), bool(single_impact),
               shield_radius is not None,
               0.0 if shield_radius is None else float(shield_radius)))


def weapon_hit_operands(*, ship, source, damage, hit_point, normal, radius,
                        subsystem, weapon_type, is_hull_hit) -> tuple:
    """WEAPON_HIT's operands (14, in this order): the encoding the native
    delivery decodes. `weapon_type` is the WeaponHitEvent id
    (WEAPON_HIT_*)."""
    return ((ship, source, float(damage)) + _xyz(hit_point)
            + (normal is not None,) + _xyz(normal)
            + (float(radius), subsystem, int(weapon_type), bool(is_hull_hit)))
