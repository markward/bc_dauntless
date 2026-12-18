"""DamageDisplay subsystem-class → enum mapping.

BC's damage display picks a glyph per-subsystem at instantiation
time based on the subsystem's C++ type — see the comment in
``sdk/Build/scripts/Icons/DamageIcons.py:17`` ("Icon numbers should
match up with DamageIcon::DamageIcons enum"). We mirror that with
an explicit Python class table.
"""
from __future__ import annotations

from engine.appc import subsystems as ss


# Class → enum. First matching isinstance wins, so order subclasses
# before their superclasses if any are listed. The default fallback
# is 6 (System) per the SDK comment.
_CLASS_TABLE: tuple = (
    (ss.HullSubsystem,          0),
    (ss.ImpulseEngineSubsystem, 1),
    (ss.PhaserBank,             2),
    (ss.PowerSubsystem,         3),
    (ss.SensorSubsystem,        4),
    (ss.ShieldSubsystem,        5),
    (ss.TorpedoTube,            7),
    (ss.WarpEngineSubsystem,    8),
    (ss.PulseWeapon,            9),
)


ICON_SYSTEM_FALLBACK = 6  # SDK DamageIcons.System; default glyph for unknown / non-subsystem types


def icon_num_for_subsystem(sub) -> int:
    """Returns the BC DamageIcons enum value for a ShipSubsystem.
    Unknown / None / non-subsystem inputs fall back to 6 (System)."""
    if sub is None:
        return ICON_SYSTEM_FALLBACK
    for cls, num in _CLASS_TABLE:
        if isinstance(sub, cls):
            return num
    return ICON_SYSTEM_FALLBACK
