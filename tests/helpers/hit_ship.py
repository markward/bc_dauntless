"""A real ship for a damage test: a hull and up to four plain subsystems
placed where the test says (hygiene slice 2.7).

THE DAMAGE ENTRY (combat.apply_hit) is native and refuses a duck-typed
fake (damage_refusals no_row), so a test of the hit's model builds its
target here: a bare ShipClass (never ShipClass_Create, whose ten default
subsystems all sit at the origin with radius 0 and overlap any splash
there), its hull, and each subsystem in a ship slot, in the order given,
which is the hit's walk order (the sensor, impulse, warp and repair slots:
none is a weapon system with banks, a shield generator or a power plant).
No shields unless the test adds a generator. A TEST helper; our design.
"""
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import (HullSubsystem, ImpulseEngineSubsystem,
                                    RepairSubsystem, SensorSubsystem,
                                    WarpEngineSubsystem)
from tests.helpers import sub_members as _sm

_SLOTS = (("SetSensorSubsystem", SensorSubsystem),
          ("SetImpulseEngineSubsystem", ImpulseEngineSubsystem),
          ("SetWarpEngineSubsystem", WarpEngineSubsystem),
          ("SetRepairSubsystem", RepairSubsystem))


def ship(subsystems=(), hull_max=1000.0, loc=None):
    """A ship with a hull of `hull_max` and one subsystem per
    ``(name, (x, y, z), radius[, max_condition])`` entry of `subsystems`
    (max 1000 unless given), at `loc` (x, y, z; the origin when None).
    Returns ``(ship, hull, [subsystem, ...])``."""
    if len(subsystems) > len(_SLOTS):
        raise AssertionError("hit_ship: at most %d subsystems" % len(_SLOTS))
    s = ShipClass()
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(float(hull_max))
    s.SetHull(hull)
    subs = []
    for (setter, cls), entry in zip(_SLOTS, subsystems):
        name, pos, radius = entry[:3]
        sub = cls(name)
        sub.SetMaxCondition(float(entry[3]) if len(entry) > 3 else 1000.0)
        sub.SetRadius(float(radius))
        _sm.put(sub, _position=TGPoint3(*(float(c) for c in pos)))
        getattr(s, setter)(sub)
        subs.append(sub)
    if loc is not None:
        s.SetTranslateXYZ(*(float(c) for c in loc))
    return s, hull, subs


def conditions(s) -> dict:
    """{name: condition} for the hull and every subsystem of `s`'s slots."""
    out = {}
    for sub in s.GetSubsystems():
        out[sub.GetName()] = sub.GetCondition()
    return out


def taken(before: dict, after: dict) -> dict:
    """{name: damage taken} for every subsystem whose condition fell."""
    return {n: before[n] - after[n] for n in before if after[n] < before[n]}
