"""HIT_PRESENT's and WEAPON_HIT's operand encoders, for a test that posts
the kind itself, and every kind's frozen layout (OPERANDS).

The damage entry posts both kinds natively (native/src/combat/src/damage.cc,
native/src/host/combat_effect_queue.h); no engine code builds these operands
any more, so the encoders moved here out of engine/appc/effect_queue.py
(hygiene Task 5, unchanged: weapon_hit_operands in slice 5L-3,
hit_present_operands in slice 5L-4).
"""
from engine.appc import effect_queue as _eq
from engine.appc.effect_queue import (_HIT_WEAPON_CODES, _TRANSITIONS,
                                      HIT_WEAPON_NONE)

_TRANSITION_CODES = {t: i for i, t in enumerate(_TRANSITIONS)}

#: Each damage or stage kind's frozen layout (combat_effect_queue.h
#: effect_kind_operands; effect_queue.py's THE DAMAGE KINDS): R a reference
#: (handle), H a held object, D float, I int, B bool. No engine code reads
#: it, so it moved here out of engine/appc/effect_queue.py (hygiene Task 5,
#: slice 5L-5, unchanged); test_damage_entry_contract.py holds it to
#: _dauntless_host.combat_effect_operands().
OPERANDS = {
    _eq.SHIELD_CROSS: "RIDD",   # generator, shield index 0-6, old, new
    _eq.BATTERY_CROSS: "RIDD",  # plant, 0 main / 1 backup, old, new
    _eq.BREACH: "R",            # plant
    _eq.DECLOAK: "RB",          # cloak, was cloaked
    _eq.CLOAK_DONE: "RB",       # cloak, 1 cloaked / 0 decloaked
    _eq.REPAIR_CANNOT: "RR",    # bay, member
    _eq.REPAIR_DONE: "RR",      # bay, item
    _eq.NEB_ENTER: "RRBDD",     # nebula, ship, first sighting, hull, shield
    _eq.NEB_ENV: "RR",          # nebula, ship
    _eq.NEB_EXIT: "RR",         # nebula, ship
    _eq.NEB_RESTORE: "R",       # ship
    _eq.RAD_ENV: "RDD",         # ship, r, m
    _eq.CLOAK_BEGIN: "R",       # cloak
    _eq.DECLOAK_BEGIN: "R",     # cloak
    _eq.DEF_LOG: "RID",         # ship, defensive_cloak.h DefensiveLog, hull
    _eq.COND_WATCH: "RIDD",
    _eq.SUBSYS_EVENT: "RI",
    _eq.REPAIR_ADD: "R",
    _eq.ZERO_CROSS: "RRBH",
    _eq.SPLASH: "R",
    _eq.HIT_PRESENT: "RHBDDDBDDDDRDDDIIDBBBBDDDBDDDBDDBBD",
    _eq.WEAPON_HIT: "RHDDDDBDDDDRIB",
}


#: HIT_PRESENT's operands, in order (hit_present_operands below; the native
#: body's decode, hit_present.h): points spelled as xyz behind a presence
#: flag. test_damage_entry_contract.py and test_damage_effect_queue.py read
#: it.
HIT_PRESENT_FIELDS = (
    "ship", "source", "has_instances",
    "point_x", "point_y", "point_z",
    "has_normal", "normal_x", "normal_y", "normal_z",
    "damage", "subsystem",
    "absorbed_shields", "absorbed_subsystem", "absorbed_hull",
    "sub_transition", "weapon_type", "radius",
    "persist_decal", "allow_structural_wear",
    "has_shield_point", "shield_point_is_point",
    "shield_point_x", "shield_point_y", "shield_point_z",
    "has_tangent", "tangent_x", "tangent_y", "tangent_z",
    "has_decal_radius", "decal_radius", "decal_dent", "single_impact",
    "has_shield_radius", "shield_radius")
#: WEAPON_HIT's operands, in order: the WeaponHitEvent combat.apply_hit
#: posts (weapon_hit_operands below).
WEAPON_HIT_FIELDS = (
    "ship", "source", "damage", "hit_x", "hit_y", "hit_z",
    "has_normal", "normal_x", "normal_y", "normal_z", "radius",
    "subsystem", "weapon_type", "is_hull_hit")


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
