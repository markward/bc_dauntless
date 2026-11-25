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


def test_names_are_the_27_retired_attributes_and_none_is_a_class_attribute():
    """20-S's 22 bridge names and 20-M1's five motion descriptors'."""
    assert len(ship_members.NAMES) == 27
    assert len(set(ship_members.NAMES)) == 27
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


# ── The five motion names (T20 slice 20-M1) ──────────────────────────────────
# `_current_speed`, `_speed_setpoint`, `_target_angular_velocity_setpoint`,
# `_turn_goal` and `_turn_goal_owns_setpoint` were owned descriptors; the
# record's read and write (ship_motion_native.h member_get / member_set)
# answer what they answered and write what they wrote, side effect included.

_MOTION = ("_current_speed", "_speed_setpoint",
           "_target_angular_velocity_setpoint", "_turn_goal",
           "_turn_goal_owns_setpoint")


def _dump(ship):
    return _h.combat_dump(_h.handle_of(ship))


def test_a_fresh_ship_reads_the_record_defaults():
    ship = ShipClass_Create("Probe")
    assert [ship_members.get(ship, n) for n in _MOTION] == [
        0.0, None, None, None, False]
    assert not set(_MOTION) & set(vars(ship))


def test_the_motion_reads_answer_what_the_motion_api_wrote():
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Probe")
    ship.SetSpeed(2.5, TGPoint3(0.0, 1.0, 0.0), 1)
    assert repr(ship_members.get(ship, "_speed_setpoint")) == repr(
        ship.GetSpeedSetpoint())
    ship.TurnTowardLocation(TGPoint3(10.0, -2.0, 0.5))
    goal = ship_members.get(ship, "_turn_goal")
    assert goal[0][0] == "loc" and goal[1] is None
    p = goal[0][1]
    assert (p.x, p.y, p.z) == (10.0, -2.0, 0.5)
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True
    av = ship_members.get(ship, "_target_angular_velocity_setpoint")
    want = ship.GetTargetAngularVelocitySetpoint()
    assert (av.x, av.y, av.z) == (want.x, want.y, want.z)


def test_put_writes_each_motion_member_and_a_setpoint_or_goal_clears_the_flag():
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Probe")
    ship_members.put(ship, _current_speed=3)
    assert ship_members.get(ship, "_current_speed") == 3.0
    assert _dump(ship)["_current_speed"] == 3.0
    ship_members.put(ship, _turn_goal_owns_setpoint=True)
    assert _dump(ship)["turn_goal_owns_setpoint"] == 1
    ship_members.put(ship, _target_angular_velocity_setpoint=TGPoint3(0, 0, 1))
    d = _dump(ship)
    assert (d["_target_angular_velocity_setpoint_state"],
            tuple(d["_target_angular_velocity_setpoint"])) == (
                1, (0.0, 0.0, 1.0))
    assert d["turn_goal_owns_setpoint"] == 0
    ship_members.put(ship, _turn_goal_owns_setpoint=1,
                     _turn_goal=[("loc", TGPoint3(1.0, 2.0, 3.0)), None])
    assert _dump(ship)["_turn_goal"] == [1.0, 1.0, 2.0, 3.0]
    assert _dump(ship)["turn_goal_owns_setpoint"] == 0
    ship_members.put(ship, _speed_setpoint=(1.5, TGPoint3(0, 1, 0), 2))
    # The value written, in the record's own encoding (speed, direction,
    # frame), never a second reader of the same record.
    assert _dump(ship)["_speed_setpoint"] == [1.5, 0.0, 1.0, 0.0, 2.0]
    ship_members.put(ship, _speed_setpoint=None, _turn_goal=None,
                     _target_angular_velocity_setpoint=None)
    d = _dump(ship)
    assert (d["_speed_setpoint"], d["_turn_goal"],
            d["_target_angular_velocity_setpoint_state"]) == ([], [], 0)
    assert [ship_members.get(ship, n) for n in _MOTION[1:4]] == [None] * 3
    assert not set(_MOTION) & set(vars(ship))


@pytest.mark.parametrize("name,bad", [
    ("_current_speed", "1.5"), ("_current_speed", b"1"),
    ("_speed_setpoint", (1, None, 0)), ("_turn_goal", (("loc", None), None)),
    ("_target_angular_velocity_setpoint", (0.0, 0.0, 1.0)),
])
def test_a_motion_value_the_record_cannot_hold_raises_and_writes_nothing(
        name, bad):
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Probe")
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), 1)
    ship.TurnTowardLocation(TGPoint3(10.0, 0.0, 0.0))
    before = (repr([ship_members.get(ship, n) for n in _MOTION]),
              repr(sorted(_dump(ship).items())))
    with pytest.raises(TypeError, match="cannot hold"):
        ship_members.put(ship, **{name: bad})
    assert (repr([ship_members.get(ship, n) for n in _MOTION]),
            repr(sorted(_dump(ship).items()))) == before


def test_a_keyboard_interrupt_in_a_conversion_is_never_a_refusal():
    class Interrupts:
        def __float__(self):
            raise KeyboardInterrupt

    ship = ShipClass_Create("Probe")
    with pytest.raises(KeyboardInterrupt):
        ship_members.put(ship, _current_speed=Interrupts())
    assert ship_members.get(ship, "_current_speed") == 0.0


def test_a_motion_write_lands_on_its_row_after_the_value_moved_it():
    """The value's `__float__` runs Python that grows the object table and
    moves the row: the record is fetched after the conversion."""
    from engine.appc.objects import DamageableObject
    from tests.helpers import row_growth
    ship = ShipClass_Create("Probe")
    speed = row_growth.Mover(6.5, _h.handle_of(ship), DamageableObject)
    ship_members.put(ship, _current_speed=speed)
    assert speed.moved
    assert ship_members.get(ship, "_current_speed") == 6.5
    assert _dump(ship)["_current_speed"] == 6.5


def test_the_motion_members_park_with_the_record_and_come_back():
    """A forgotten row parks the five (objects_native.cc copy_family), and
    the row made again takes them back (the deleted descriptors' hand back
    and push)."""
    from engine.appc.math import TGPoint3
    from tests.helpers.rowless import forget_row
    ship = ShipClass_Create("Probe")
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), 1)
    ship.TurnTowardLocation(TGPoint3(10.0, 5.0, 0.0))
    ship_members.put(ship, _current_speed=4.25)
    before = repr([ship_members.get(ship, n) for n in _MOTION])
    forget_row(ship)
    assert _h.handle_of(ship) is None
    assert repr([ship_members.get(ship, n) for n in _MOTION]) == before
    native_combat.register(ship, "Object")
    assert _h.handle_of(ship) is not None
    assert repr([ship_members.get(ship, n) for n in _MOTION]) == before
    assert _dump(ship)["_current_speed"] == 4.25


@pytest.mark.parametrize("name", ["_current_speed", "_turn_goal",
                                  "_turn_goal_owns_setpoint"])
def test_an_off_main_motion_write_refuses_before_reading_the_value(name):
    asked = []

    class Spy:
        def __float__(self):
            asked.append("float")
            return 1.0

        def __bool__(self):
            asked.append("bool")
            return True

    ship = ShipClass_Create("Probe")
    before = repr(sorted(_dump(ship).items()))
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
    if name != "_turn_goal":
        # (A goal's conversion never asks the value for a number or a
        # truth: for it the unchanged record below is the whole pin.)
        assert asked == []
    native_combat.drain()
    assert repr(sorted(_dump(ship).items())) == before
