"""The decal mappings the hit-present path makes natively
(native/src/host/hit_present.cc), kept as the tests' independent reference
(moved out of engine/appc/damage_decals.py in hygiene Task 5, unchanged).

Twin-only: no test holds these against the C. test_damage_decals.py checks
the twins alone, and test_decal_emission.py checks only that the C path's
intensity lies in (0, 1].
"""
from engine.appc.damage_decals import (
    INTENSITY_REFERENCE_DAMAGE, WEAPON_CLASS_HEAT_GLOW, WEAPON_CLASS_SCORCH,
    WEAPON_CLASS_SCUFF)


def weapon_class_for(weapon_type):
    """Map a weapon_type string ("phaser" / "torpedo" / "collision" / ...) to a
    decal class.

    "phaser" -> transient heat-glow; "collision" -> scuff (a scrape never
    inherits the torpedo ember); everything else (torpedo, disruptor, None,
    unknown) -> persistent scorch.
    """
    if weapon_type == "phaser":
        return WEAPON_CLASS_HEAT_GLOW
    if weapon_type == "collision":
        return WEAPON_CLASS_SCUFF
    return WEAPON_CLASS_SCORCH


def decal_intensity(absorbed_hull: float) -> float:
    """Map hull damage actually dealt to a clamped [0,1] decal intensity.

    Monotonic in absorbed_hull, saturating at INTENSITY_REFERENCE_DAMAGE.
    """
    if absorbed_hull <= 0.0:
        return 0.0
    return min(1.0, float(absorbed_hull) / INTENSITY_REFERENCE_DAMAGE)
