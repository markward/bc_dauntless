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
that writes then asserts on behaviour pass vacuously); `put` refuses what is
no ShipClass and a name the record does not answer; a referent the mirror
cannot name is kept and answered; a tuple member's read is the record as it
was before any Python ran (CPA-66).
"""
import gc
import sys
import threading

import pytest

import _dauntless_host as _h

from engine.appc import native_combat
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
from tests.helpers import ship_members


def test_names_are_the_34_retired_attributes_and_none_is_a_class_attribute():
    """20-S's 22 bridge names, 20-M1's five motion descriptors' and
    20-M2's seven (the law's five, the hull box, the AI due stamp)."""
    assert len(ship_members.NAMES) == 34
    assert len(set(ship_members.NAMES)) == 34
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
    assert len(errors) == 1 and "off the main thread" in errors[0], errors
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
    assert len(errors) == 1 and "off the main thread" in errors[0], errors
    assert asked == []


def test_put_writes_a_ship_and_leaves_no_attribute():
    ship = ShipClass_Create("Probe")
    hull = HullSubsystem("Hull")
    ship_members.put(ship, _hull=hull, _stationary=1)
    assert ship.GetHull() is hull
    assert ship.IsStationary()
    assert "_hull" not in vars(ship) and "_stationary" not in vars(ship)


def test_put_refuses_what_is_no_ship_and_writes_nothing():
    """`put` writes a ShipClass's record and nothing else: an attribute of a
    record member's name on a double would read as a record write and is
    none (the camera doubles' `_shield_hull_box`, T20 slice 20-M2 fix 1).
    `get` still reads another object's attribute."""
    class Duck:
        pass

    duck = Duck()
    with pytest.raises(TypeError, match="no ShipClass"):
        ship_members.put(duck, _hull="h")
    with pytest.raises(TypeError, match="no ShipClass"):
        ship_members.put(HullSubsystem("Hull"), POWER_MODE=1)
    assert vars(duck) == {}
    duck._hull = "h"
    assert ship_members.get(duck, "_hull") == "h"
    assert ship_members.get(duck, "_ai", "absent") == "absent"


def test_put_of_an_unknown_name_on_a_ship_raises_and_leaves_no_attribute():
    ship = ShipClass_Create("Probe")
    with pytest.raises(AttributeError, match="no row-backed ship field"):
        ship_members.put(ship, _not_a_member=1)
    assert "_not_a_member" not in vars(ship)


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
#: T20 slice 20-M2's five (the body rate, the drift snapshot, the keyboard
#: turn fraction, the law's velocity vector and its commanded acceleration).
_MOTION2 = ("_current_angular_velocity", "_drift_velocity",
            "_target_angular_velocity_fraction", "_motion_vel",
            "_acceleration")


def _text(v):
    """A member's value as comparable text (a point its three floats)."""
    from engine.appc.math import TGPoint3
    if isinstance(v, TGPoint3):
        return "P(%r, %r, %r)" % (v.x, v.y, v.z)
    return repr(v)


def _texts(ship, names=_MOTION + _MOTION2):
    return [_text(ship_members.get(ship, n)) for n in names]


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
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.5, -0.25, 2.0),
                     _drift_velocity=TGPoint3(1.0, 2.0, 3.0),
                     _target_angular_velocity_fraction=TGPoint3(0.0, 1.0, 0.0),
                     _motion_vel=(1.0, 2.0, 3.0, 4.0),
                     _acceleration=(0.5, 0.25, 0.125))
    before = repr([ship_members.get(ship, n) for n in _MOTION])
    before2 = _texts(ship)
    assert "None" not in before2[len(_MOTION):]
    forget_row(ship)
    assert _h.handle_of(ship) is None
    assert repr([ship_members.get(ship, n) for n in _MOTION]) == before
    assert _texts(ship) == before2
    # A parked write is the record's too, and comes back with the row.
    ship_members.put(ship, _drift_velocity=None,
                     _motion_vel=(4.0, 3.0, 2.0, 1.0))
    after2 = _texts(ship)
    assert after2 != before2
    native_combat.register(ship, "Object")
    assert _h.handle_of(ship) is not None
    assert repr([ship_members.get(ship, n) for n in _MOTION]) == before
    assert _texts(ship) == after2
    d = _dump(ship)
    assert d["_current_speed"] == 4.25
    assert (d["_drift_velocity_state"], d["_motion_vel"]) == (
        0, [4.0, 3.0, 2.0, 1.0])
    assert (d["_current_angular_velocity_state"],
            tuple(d["_current_angular_velocity"]), d["_acceleration"]) == (
                1, (0.5, -0.25, 2.0), [0.5, 0.25, 0.125])
    assert (d["_target_angular_velocity_fraction_state"],
            tuple(d["_target_angular_velocity_fraction"])) == (
                1, (0.0, 1.0, 0.0))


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
    assert len(errors) == 1 and "off the main thread" in errors[0], errors
    if name != "_turn_goal":
        # (A goal's conversion never asks the value for a number or a
        # truth: for it the unchanged record below is the whole pin.)
        assert asked == []
    native_combat.drain()
    assert repr(sorted(_dump(ship).items())) == before


# ── T20 slice 20-M2: the body rate, the drift, the fraction, the law's vector
# and its acceleration (the deleted OwnedPoint / OwnedOptTuple descriptors') ──

def test_a_fresh_ships_motion_law_state_is_the_deleted_inits():
    """`ShipClass.__init__` assigned no vector, no acceleration, no fraction
    and a body rate of TGPoint3(0, 0, 0); the drift was never written (reads
    None). object_init writes the same into the record: the body rate SET
    (state 1), which kernel M requires of a ship it steps."""
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Probe")
    cav = ship_members.get(ship, "_current_angular_velocity")
    assert type(cav) is TGPoint3 and (cav.x, cav.y, cav.z) == (0.0, 0.0, 0.0)
    assert [ship_members.get(ship, n) for n in _MOTION2[1:]] == [None] * 4
    d = _dump(ship)
    assert (d["_current_angular_velocity_state"], d["_drift_velocity_state"],
            d["_target_angular_velocity_fraction_state"], d["_motion_vel"],
            d["_acceleration"]) == (1, 0, 0, [], [])
    assert not set(_MOTION2) & set(vars(ship))


def test_put_writes_each_law_member_into_the_record():
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Probe")
    ship_members.put(ship, _turn_goal_owns_setpoint=True)
    ship_members.put(ship, _current_angular_velocity=TGPoint3(1, -2.5, True))
    d = _dump(ship)
    assert (d["_current_angular_velocity_state"],
            tuple(d["_current_angular_velocity"])) == (1, (1.0, -2.5, 1.0))
    ship_members.put(ship, _drift_velocity=TGPoint3(0.5, 0.25, -0.0))
    d = _dump(ship)
    assert (d["_drift_velocity_state"],
            [str(c) for c in d["_drift_velocity"]]) == (
                1, ["0.5", "0.25", "-0.0"])
    ship_members.put(ship,
                     _target_angular_velocity_fraction=TGPoint3(0.0, 0.0, 1.0))
    d = _dump(ship)
    assert (d["_target_angular_velocity_fraction_state"],
            tuple(d["_target_angular_velocity_fraction"])) == (
                1, (0.0, 0.0, 1.0))
    ship_members.put(ship, _motion_vel=[1, 2.5, True, -4.0],
                     _acceleration=(0.5, 2, -0.0))
    d = _dump(ship)
    assert d["_motion_vel"] == [1.0, 2.5, 1.0, -4.0]
    assert [str(c) for c in d["_acceleration"]] == ["0.5", "2.0", "-0.0"]
    # No side effect: the goal's ownership of the setpoint stands.
    assert d["turn_goal_owns_setpoint"] == 1
    # The reads: a fresh point each time, a tuple of floats.
    a = ship_members.get(ship, "_drift_velocity")
    a.x = 99.0
    assert ship_members.get(ship, "_drift_velocity").x == 0.5
    mv = ship_members.get(ship, "_motion_vel")
    assert type(mv) is tuple and mv == (1.0, 2.5, 1.0, -4.0)
    assert [type(c) for c in mv] == [float] * 4
    assert ship_members.get(ship, "_acceleration") == (0.5, 2.0, -0.0)
    # None unsets the optional ones.
    ship_members.put(ship, _drift_velocity=None,
                     _target_angular_velocity_fraction=None,
                     _motion_vel=None, _acceleration=None)
    d = _dump(ship)
    assert (d["_drift_velocity_state"],
            d["_target_angular_velocity_fraction_state"], d["_motion_vel"],
            d["_acceleration"]) == (0, 0, [], [])
    assert [ship_members.get(ship, n) for n in _MOTION2[1:]] == [None] * 4
    assert not set(_MOTION2) & set(vars(ship))


def _law_bad_values():
    from engine.appc.math import TGPoint3

    class TextPoint(TGPoint3):
        pass

    text = TextPoint(0.0, 0.0, 0.0)
    text.y = "1.0"
    return [
        ("_current_angular_velocity", None),
        ("_current_angular_velocity", (0.0, 0.0, 1.0)),
        ("_current_angular_velocity", text),
        ("_drift_velocity", [1.0, 2.0, 3.0]),
        ("_drift_velocity", text),
        ("_target_angular_velocity_fraction", 1.0),
        ("_motion_vel", (1.0, 2.0, 3.0)),
        ("_motion_vel", (1.0, 2.0, 3.0, "4.0")),
        ("_motion_vel", (1.0, 2.0, 3.0, None)),
        ("_motion_vel", iter((1.0, 2.0, 3.0, 4.0))),
        ("_motion_vel", (1.0, 2.0, 3.0, 10 ** 400)),
        ("_acceleration", (1.0, 2.0, 3.0, 4.0)),
        ("_acceleration", [1.0, b"2", 3.0]),
        ("_acceleration", "abc"),
    ]


@pytest.mark.parametrize("case", range(14))
def test_a_law_value_the_record_cannot_hold_raises_and_writes_nothing(case):
    from engine.appc.math import TGPoint3
    name, bad = _law_bad_values()[case]
    ship = ShipClass_Create("Probe")
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.5, -0.25, 2.0),
                     _drift_velocity=TGPoint3(1.0, 2.0, 3.0),
                     _target_angular_velocity_fraction=TGPoint3(0.0, 1.0, 0.0),
                     _motion_vel=(1.0, 2.0, 3.0, 4.0),
                     _acceleration=(0.5, 0.25, 0.125))
    before = (_texts(ship), repr(sorted(_dump(ship).items())))
    with pytest.raises(TypeError, match="%s cannot hold" % name):
        ship_members.put(ship, **{name: bad})
    assert (_texts(ship), repr(sorted(_dump(ship).items()))) == before


# (test_an_unset_body_rate_reads_attribute_error_and_an_odd_point_type_error
# retired, T20 slice 20-G5b: only the deleted generic combat_set_fv made
# those row states; no writer makes them for a ship -- its row starts the
# rate set, its member write refuses None for the rate and anything the
# record cannot hold for every point -- so the reads' refusals are
# unreachable.)


def test_a_law_write_lands_on_its_row_after_the_value_moved_it():
    """The record is fetched after the value's conversions: an int whose
    __float__ grows the Object table (the row moves) still lands."""
    from engine.appc.objects import DamageableObject
    from tests.helpers import row_growth
    ship = ShipClass_Create("Probe")
    mover = row_growth.Mover(0, _h.handle_of(ship), DamageableObject)

    class MovingInt(int):
        def __float__(self):
            mover._move()
            return 3.5

    ship_members.put(ship, _motion_vel=(1.0, 2.0, MovingInt(3), 4.0))
    assert mover.moved
    assert _dump(ship)["_motion_vel"] == [1.0, 2.0, 3.5, 4.0]


def test_what_is_no_object_class_has_no_motion_record():
    """The C members answer an ObjectClass's record and nothing else (the
    real type decides): another native kind is refused, read and write."""
    from engine.appc.subsystems import HullSubsystem
    hull = HullSubsystem("Hull")
    for name in ("_current_speed", "_motion_vel"):
        with pytest.raises(TypeError, match="no native record"):
            _h.ship_members(hull, name)
        with pytest.raises(TypeError, match="no native record"):
            _h.ship_set_members(hull, **{name: None})
    # Every other member too (T20 slice 20-Xa; 20-M2 review X m3): routed by
    # the real type before the row is cast, so no stray Object record is
    # made on a subsystem.
    dump = repr(_h.combat_dump(_h.handle_of(hull)))
    # (Fix round 1, 20-Xa review Y m-4 and its probe: the slot, consumer,
    # target, target-subsystem and AI branches sit above rrow / wrow too.)
    for name, value in (("_ai_next_walk_due", 1.0),
                        ("_shield_hull_box", None), ("_hurtable", 1),
                        ("_stationary", 1), ("_alert_level", 1),
                        ("_sensor_subsystem", None),
                        ("_powered_consumers", None), ("_target", None),
                        ("_target_subsystem", None), ("_ai", None)):
        with pytest.raises(TypeError, match="no native record"):
            _h.ship_members(hull, name)
        with pytest.raises(TypeError, match="no native record"):
            _h.ship_set_members(hull, **{name: value})
    assert repr(_h.combat_dump(_h.handle_of(hull))) == dump


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
@pytest.mark.parametrize("name,was,now", [
    ("_motion_vel", (1.0, 2.0, 3.0, 4.0), (9.0, 8.0, 7.0, 6.0)),
    ("_acceleration", (1.0, 2.0, 3.0), (9.0, 8.0, 7.0)),
])
def test_a_tuple_member_read_is_the_record_before_any_python_runs(
        name, was, now):
    """CPA-66: the read copies the record's floats before it allocates the
    tuple it answers. On 3.11 that allocation (no free-list tuple left) runs
    a collection, whose callbacks and finalizers are Python: one that writes
    the member meanwhile must not leak into the answer, which is the record
    as it was when the read began."""
    ship = ShipClass_Create("Probe")
    ship_members.put(ship, **{name: was})
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.ship_set_members(ship, **{name: now})

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        # Every free-list tuple of this size taken: the read's tuple is a
        # fresh GC allocation, which collects (threshold 1, enabled).
        hold = [tuple([float(i)] * len(was)) for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.ship_members(ship, name)
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
    del hold
    assert ran == ["start"]
    assert got == was
    assert ship_members.get(ship, name) == now


# ── the motion scalars refuse what the record cannot hold (moved from the
# retired tests/unit/test_native_owned_points.py, T20 slice 20-G1) ─────────

class _BadBool:
    def __bool__(self):
        raise ValueError("no truth value")


class _BadFloat:
    def __float__(self):
        raise ValueError("no float value")


@pytest.mark.parametrize("name, good, bads", [
    ("_current_speed", 2.5, ("fast", b"1", "1.5", object(), _BadFloat(),
                             10 ** 400)),
    ("_ai_next_walk_due", 3.0, ("soon", "1.5", None, object(), _BadFloat())),
    ("_turn_goal_owns_setpoint", True, (_BadBool(),)),
])
def test_a_motion_scalar_bad_write_raises_and_keeps_the_row(
        name, good, bads):
    """A motion scalar raises TypeError at the record's raw write for a
    value it cannot hold, with a row or parked: the row and the value are
    kept (a dropped row would stop the ship)."""
    native_combat.reset()
    native_combat.configure({})
    try:
        ship = ShipClass()
        assert _h.handle_of(ship) is not None
        ship_members.put(ship, **{name: good})
        for bad in bads:
            with pytest.raises(TypeError):
                ship_members.put(ship, **{name: bad})
            assert _h.handle_of(ship) is not None, bad   # the row is kept
            assert ship_members.get(ship, name) == good, bad
        native_combat.forget_rows()                 # row-less: raises too
        assert _h.handle_of(ship) is None
        for bad in bads:
            with pytest.raises(TypeError):
                ship_members.put(ship, **{name: bad})
            assert ship_members.get(ship, name) == good, bad
    finally:
        native_combat.reset()
