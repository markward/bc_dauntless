"""Kernel M commits the motion fields it writes to the C++ mirror row, and
nothing more (native App layer Stage 3c, Task 5; spec 2026-11-14 section
4.1). The row OWNS `_current_speed`, `_current_angular_velocity`,
`_velocity`, `_drift_velocity`, `_motion_vel`, `_acceleration`, the angular
setpoint, the keyboard turn fraction and the turn goal's ownership bit: no
write-back into a ship's `__dict__` exists any more (the C applier,
motion_write_apply.cc, and its Python reference were deleted), and every
Python read is the row's value through the descriptor.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import native_motion  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import ShipSubsystem  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

DT = 1.0 / 60.0
MODEL = 0

#: Every motion field the row owns.
OWNED = ("_current_speed", "_current_angular_velocity", "_velocity",
         "_drift_velocity", "_motion_vel", "_acceleration",
         "_target_angular_velocity_setpoint",
         "_target_angular_velocity_fraction", "_turn_goal_owns_setpoint")


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    saved = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    nm.reset()
    assert nc._h.combat_live()
    yield
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets.update(saved)
    nc.reset()
    _set_current_game(None)


def _galaxy(name, pSet):
    ship = ShipClass_Create(name)
    ies = ship.GetImpulseEngineSubsystem()
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    for i in range(3):
        pod = ShipSubsystem("pod%d" % i)
        pod.SetMaxCondition(2600.0)
        ies.AddChildSubsystem(pod)
    ship.SetTranslateXYZ(0.01, -0.02, 0.005)
    pSet.AddObjectToSet(ship, name)
    return ship


def _set():
    pSet = App.SetClass_Create()
    pSet.SetName("Owned")
    App.g_kSetManager._sets["Owned"] = pSet
    return pSet


def _slot(ship):
    return handle_of(ship)


def test_motion_fields_never_in_dict():
    """After ten motion ticks of a moving, steering ship (kernel M flew
    every one), none of the owned names is in its `__dict__`; their reads
    are the row's."""
    pSet = _set()
    ship = _galaxy("Mover", pSet)
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.TurnTowardLocation(TGPoint3(100.0, 40.0, -7.0))
    for _ in range(10):
        native_motion.tick_all_ship_motion(DT)
    assert nm.counts()["native_calls"] == 10, nm.counts()
    assert not any(nm.counts()["motion_refusals"].values()), nm.counts()
    present = [n for n in OWNED if n in ship.__dict__]
    assert present == []
    row = _h.combat_dump(_slot(ship))
    assert ship_members.get(ship, "_current_speed") == row["_current_speed"] > 0.0
    v = ship.GetVelocityTG()        # the object's record (Task 8)
    assert (v.x, v.y, v.z) == tuple(row["_velocity"])
    assert ship_members.get(ship, '_motion_vel') == tuple(row["_motion_vel"])
    assert ship_members.get(ship, '_acceleration') == tuple(row["_acceleration"])
    cav = ship_members.get(ship, '_current_angular_velocity')
    assert (cav.x, cav.y, cav.z) == tuple(row["_current_angular_velocity"])
    assert (cav.x, cav.y, cav.z) != (0.0, 0.0, 0.0)


def test_steering_owns_the_setpoint_through_the_row_bit():
    """The turn goal's "owns the setpoint" relation is the row bit
    `turn_goal_owns_setpoint` (Python's `goal[1] is setpoint` cannot survive
    fresh-copy reads): the goal's steering sets it, from Python
    (ShipClass._steer_turn_goal) and from C++ (kernel M's steer); any other
    write of the setpoint, and a new goal, clear it."""
    pSet = _set()
    ship = _galaxy("Steerer", pSet)
    ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is False
    ship.TurnTowardLocation(TGPoint3(100.0, 0.0, 0.0))
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True        # the API's steer (C)
    assert _h.combat_dump(_slot(ship))["turn_goal_owns_setpoint"] == 1
    before = ship_members.get(ship, "_target_angular_velocity_setpoint")
    for _ in range(30):
        native_motion.tick_all_ship_motion(DT)
    assert not any(nm.counts()["motion_refusals"].values()), nm.counts()
    after = ship_members.get(ship, "_target_angular_velocity_setpoint")
    assert (after.x, after.y, after.z) != (before.x, before.y, before.z)
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True        # the kernel's steer
    # A setpoint written from anywhere else is no goal's.
    ship_members.put(ship, _target_angular_velocity_setpoint=TGPoint3(0.0, 0.0, 0.1))
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is False
    assert _h.combat_dump(_slot(ship))["turn_goal_owns_setpoint"] == 0
    native_motion.tick_all_ship_motion(DT)
    sp = ship_members.get(ship, "_target_angular_velocity_setpoint")
    assert (sp.x, sp.y, sp.z) == (0.0, 0.0, 0.1)       # not steered
    # A new goal does not own the old setpoint until it steers.
    ship_members.put(ship, _turn_goal_owns_setpoint=True)
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True
    ship_members.put(ship, _turn_goal=[("loc", TGPoint3(5.0, 5.0, 5.0)), None])
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is False


def test_a_row_less_ship_keeps_its_fields_in_its_dict():
    """With no row the owned fields are plain attributes (Stage 3a's rule
    for an owned field), handed back when a row is forgotten (forget_rows, a
    test's mirror wipe; 3e Task 6). The speed record is no owned field
    since T20 slice 20-M1: it parks with the native record (copy_family),
    never in the dict."""
    pSet = _set()
    ship = _galaxy("Dropped", pSet)
    ship.SetSpeed(4.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    for _ in range(3):
        native_motion.tick_all_ship_motion(DT)
    speed = ship_members.get(ship, "_current_speed")
    forget_row(ship)
    assert handle_of(ship) is None
    assert "_current_speed" not in ship.__dict__
    assert ship_members.get(ship, "_current_speed") == speed
    assert ship_members.get(ship, '_drift_velocity') is None
