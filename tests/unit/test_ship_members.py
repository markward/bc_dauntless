"""A ship's row-backed state through the TEST-ONLY read / write (C runtime
phase 2 T20 slice 20-S, Rulings AUD-5, T13-1; native/src/host/ships_native.h).

The 22 ShipClass class attributes that bridged the ship's slots, consumers,
target, lock, manual offset, AI root and flags to its native record
(ships._ShipField) are deleted. A test reads and writes that state through
tests/helpers/ship_members.py over `_dauntless_host.ship_members` /
`ship_set_members`: the same raw read and write the bridge made (no attach,
no event), refused off the main thread. Pins: the bindings answer and
write the record; an off-main write refuses, first, with nothing written or
queued; `put` on a ShipClass really writes (a no-op `put` would let a test
that writes then asserts on behaviour pass vacuously); another object keeps
its attribute; a referent the mirror cannot name is kept and answered.
"""
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
from tests.helpers import ship_members


def test_names_are_the_22_retired_attributes_and_none_is_a_class_attribute():
    assert len(ship_members.NAMES) == 22
    assert len(set(ship_members.NAMES)) == 22
    assert ship_members.names() == frozenset(ship_members.NAMES)
    for name in ship_members.NAMES:
        for cls in ShipClass.__mro__:
            assert name not in vars(cls), (cls.__name__, name)


def test_the_read_answers_the_record():
    ship = ShipClass_Create("Probe")
    hull = HullSubsystem("Hull")
    ship.SetHull(hull)
    assert _h.ship_members(ship, "_hull") is hull
    assert ship_members.get(ship, "_hull") is hull
    ship.SetAlertLevel(2)
    assert _h.ship_members(ship, "_alert_level") == 2
    ship.SetHurtable(0)
    assert _h.ship_members(ship, "_hurtable") is False
    assert _h.ship_members(ship, "_ai") is None


def test_the_write_is_raw_and_the_getter_sees_it():
    ship = ShipClass_Create("Probe")
    shields = ShieldSubsystem("Shield Generator")
    _h.ship_set_members(ship, _shield_subsystem=shields, _alert_level=1,
                        _invincible=True)
    assert ship.GetShieldSubsystem() is shields
    assert ship.GetAlertLevel() == 1
    assert ship.IsInvincible()
    # Raw: no attach (the setter would make the ship the parent).
    assert shields.GetParentShip() is None


def test_an_unknown_name_raises():
    ship = ShipClass_Create("Probe")
    with pytest.raises(AttributeError, match="no row-backed ship field"):
        _h.ship_members(ship, "_no_such")
    with pytest.raises(AttributeError, match="no row-backed ship field"):
        _h.ship_set_members(ship, _no_such=1)


@pytest.mark.parametrize("name,value", [
    ("_hull", None), ("_target", None), ("_ai", None),
    ("_hurtable", False), ("_alert_level", 1), ("_powered_consumers", ()),
])
def test_an_off_main_write_refuses_and_queues_nothing(name, value):
    """(The retired tests/unit/test_ship_owned_fields_engine_guard.py's
    off-main pin, moved onto the binding the bridge called.)"""
    ship = ShipClass_Create("Probe")
    h = _h.handle_of(ship)
    before = repr((sorted(_h.combat_dump(h).items()), ship.__dict__))
    errors = []

    def off():
        try:
            _h.ship_set_members(ship, **{name: value})
        except RuntimeError as e:
            errors.append(str(e))

    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and "main thread only" in errors[0], errors
    assert errors[0].startswith("ShipClass.ship_set_members:"), errors
    native_combat.drain()       # nothing was queued: the drain changes nothing
    assert repr((sorted(_h.combat_dump(h).items()), ship.__dict__)) == before


@pytest.mark.parametrize("name", ["_target", "_alert_level", "_hurtable"])
def test_the_off_main_refusal_comes_before_any_argument_is_read(name):
    """Main thread first (AB-2): off the main thread no value is converted
    (its truth value or int() never asked) before the refusal."""
    asked = []

    class Spy:
        def __bool__(self):
            asked.append("bool")
            return True

        def __index__(self):
            asked.append("index")
            return 1

        def __int__(self):
            asked.append("int")
            return 1

    ship = ShipClass_Create("Probe")
    errors = []

    def off():
        try:
            _h.ship_set_members(ship, **{name: Spy()})
        except RuntimeError as e:
            errors.append(str(e))

    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and "main thread only" in errors[0], errors
    assert asked == []


def test_put_writes_a_ship_and_leaves_no_attribute():
    ship = ShipClass_Create("Probe")
    hull = HullSubsystem("Hull")
    ship_members.put(ship, _hull=hull, _stationary=1)
    assert ship.GetHull() is hull
    assert ship.IsStationary()
    assert "_hull" not in vars(ship) and "_stationary" not in vars(ship)


def test_another_object_keeps_its_attribute():
    class Duck:
        pass

    duck = Duck()
    ship_members.put(duck, _hull="h", _target="t")
    assert vars(duck) == {"_hull": "h", "_target": "t"}
    assert ship_members.get(duck, "_hull") == "h"
    assert ship_members.get(duck, "_ai", "absent") == "absent"


def test_a_referent_the_mirror_cannot_name_is_kept_and_answered():
    """The collision vectors' duck shield (tests/helpers/collision_diff.py
    _VDuckShields): the record stores the unrepresentable reference and
    keeps the object, as the bridge's write did."""
    class Duck:
        pass

    ship = ShipClass_Create("Probe")
    duck = Duck()
    ship_members.put(ship, _shield_subsystem=duck)
    assert ship.GetShieldSubsystem() is duck
    assert ship_members.get(ship, "_shield_subsystem") is duck
