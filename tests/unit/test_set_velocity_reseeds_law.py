"""SetVelocity is a hard set of the velocity the motion law flies.

The SDK stops and places ships with ``SetVelocity`` (``DockWithStarbase.
SetupDockPositions``: ``SetVelocity(0)``, ``SetAngularVelocity(0)``,
``PlaceObjectByName``; the SDK's ``StopShip`` "so the ship doesn't drift").
In BC the impulse law acts on the velocity vector itself, so that write IS
the law's vector (SDK-forced). Ours keeps the vector in ``_motion_vel`` and
trusts it while ``_current_speed == _motion_vel[3]`` (the re-seed contract,
the motion law's step_vector_velocity): a ``SetVelocity`` that wrote only
``_velocity`` left the law flying its old vector, and a ship docked at
speed slid sideways out of the bay (E1M1's first dock at Starbase 12).

``ShipClass.SetVelocity`` now makes the written vector the law's
(``_motion_vel = (v, _current_speed)``, so it is trusted) unless it already
is the law's own start; the speed record is left for the law's next step to
re-derive (our design: the no-op stays bit exact, and a drifter's speed
record is unchanged). The engine's own velocity publishes (kernel M, the
helm, warp flights, dashes) never go through it.

Stage scenes run with kernel M and with the frozen oracle installed
(tests/helpers/oracle_motion.py); the field contract also with no mirror
(before configure) and on a row-less ship.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math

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
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.objects import PhysicsObjectClass  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem,
)
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers import oracle_motion  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

DT = 1.0 / 60.0
MODEL = PhysicsObjectClass.DIRECTION_MODEL_SPACE
WORLD = PhysicsObjectClass.DIRECTION_WORLD_SPACE
ON, OFF = "native", "python"
ARMS = pytest.mark.parametrize("env", [ON, OFF], ids=["native", "python"])

_MP = []


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    _MP[:] = [monkeypatch]
    yield
    del _MP[:]
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


def _set(name="S"):
    pSet = App.SetClass_Create()
    pSet.SetName(name)
    App.g_kSetManager._sets[name] = pSet
    return pSet


def _ship(name, pSet):
    """Galaxy-like limits: MaxSpeed 6.3, MaxAccel 1.5, turn 0.28 rad/s."""
    ship = ShipClass()
    ship.SetName(name)
    ies = ImpulseEngineSubsystem("Impulse Engines")
    ship.SetImpulseEngineSubsystem(ies)
    _sm.put(ies, _max_condition=100.0)
    _sm.put(ies, _condition=100.0)
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    ies.TurnOn()
    for i in range(3):
        pod = ShipSubsystem("pod%d" % i)
        pod.SetMaxCondition(2600.0)
        ies.AddChildSubsystem(pod)
    pSet.AddObjectToSet(ship, name)
    return ship


def _arm(env):
    nm.reset()
    if env == OFF:
        oracle_motion.install(_MP[0])


def _vec(p):
    return (p.x, p.y, p.z)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _ticks(n):
    for _ in range(n):
        native_motion.tick_all_ship_motion(DT)


def _cruise_turning(*ships):
    """Full impulse with a held yaw: the course lags the nose, so the law's
    vector is NOT the nose times its speed."""
    for ship in ships:
        ship.SetImpulse(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _ticks(8 * 60)
    for ship in ships:
        ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.2))
    _ticks(4 * 60)
    for ship in ships:
        mv = ship_members.get(ship, '_motion_vel')
        assert mv is not None and ship_members.get(ship, "_current_speed") == mv[3]
        lat = _vec(ship.GetWorldRotation().GetCol(0))
        assert abs(_dot(mv[:3], lat)) > 0.1, "no course lag to pin"


# ── The slide: SDK hard stop + teleport ─────────────────────────────────────

@ARMS
def test_hard_stop_then_teleport_flies_down_the_new_nose(env):
    """DockWithStarbase.SetupDockPositions at speed: SetVelocity(0),
    SetAngularVelocity(0), placed facing the bay, then FollowWaypoints'
    forward setpoint. The next tick's velocity is along the new nose: no
    sideways slide on the pre-dock course."""
    ship = _ship("Galaxy", _set())
    _arm(env)
    ship.SetImpulse(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _ticks(8 * 60)
    assert ship_members.get(ship, "_current_speed") > 6.0
    ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    ship.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.0), WORLD)
    R = TGMatrix3()
    R.MakeZRotation(-math.pi / 2.0)          # nose +Y -> +X
    ship.SetTranslateXYZ(100.0, 0.0, 0.0)
    ship.SetMatrixRotation(R)
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _ticks(1)
    v = _vec(ship.GetVelocityTG())
    Rw = ship.GetWorldRotation()
    lat = _dot(v, _vec(Rw.GetCol(0)))
    along = _dot(v, _vec(Rw.GetCol(1)))
    assert abs(lat) < 1e-9, "slid sideways: lateral %r" % lat
    # From rest: one tick of MaxAccel along the nose, not the old 6.3 GU/s.
    assert 0.0 < along <= 1.5 * DT + 1e-12, along
    # The law's step re-derived the speed record from the written vector.
    assert ship_members.get(ship, "_current_speed") == ship_members.get(ship, '_motion_vel')[3]
    assert abs(ship_members.get(ship, "_current_speed") - along) < 1e-12


@ARMS
def test_a_written_sideways_velocity_is_what_the_law_damps(env):
    """SetVelocity sets the velocity (SDK-forced): a sideways push on a ship
    holding still is eased off by the law, not discarded on the next tick
    for the nose times the stale speed."""
    ship = _ship("Galaxy", _set())
    _arm(env)
    ship.SetSpeed(0.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _ticks(2)
    ship.SetVelocity(TGPoint3(1.0, 0.0, 0.0))
    _ticks(1)
    v = _vec(ship.GetVelocityTG())
    assert 0.9 < v[0] < 1.0, v
    assert v[1] == 0.0 and v[2] == 0.0, v


# ── The no-op: the law's own vector changes nothing (bit exact) ─────────────

@ARMS
def test_writing_the_laws_own_vector_changes_nothing(env):
    """The helm and the law publish exactly ``_motion_vel[:3]`` after a
    step: writing it back leaves the vector, the speed and the next tick
    bit-identical to a twin left alone (the course lag survives)."""
    pSet = _set()
    a, b = _ship("A", pSet), _ship("B", pSet)
    _arm(env)
    _cruise_turning(a, b)
    mv0, cs0 = ship_members.get(a, '_motion_vel'), ship_members.get(a, "_current_speed")
    assert (ship_members.get(b, '_motion_vel'), ship_members.get(b, "_current_speed")) == (mv0, cs0)
    a.SetVelocity(TGPoint3(mv0[0], mv0[1], mv0[2]))
    assert [x.hex() for x in ship_members.get(a, '_motion_vel')] == [x.hex() for x in mv0]
    assert ship_members.get(a, "_current_speed").hex() == cs0.hex()
    _ticks(1)
    assert [x.hex() for x in ship_members.get(a, '_motion_vel')] == [
        x.hex() for x in ship_members.get(b, '_motion_vel')]
    assert _vec(a.GetVelocityTG()) == _vec(b.GetVelocityTG())


def test_stopping_a_ship_at_rest_changes_nothing():
    """SetVelocity(0) on a ship the law has never flown (no vector, speed
    0): the law already starts from zero, so nothing is re-seeded."""
    ship = _ship("Galaxy", _set())
    ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    assert ship_members.get(ship, '_motion_vel') is None
    assert ship_members.get(ship, "_current_speed") == 0.0


# ── The field contract, on the ship's native record ─────────────────────────
#
# Ruling T14-1 (C runtime phase 2 Task 14 fix round 1): SetVelocity is C over
# the ship's native record and nothing else. Ruling T13-2 (T20 slice 20-M2):
# a ship with no row (before configure, or a test's forget_rows) answers
# from its PARKED record, so the contract runs on a ship with its row
# ("row") and on the two parked kinds (the attribute modes are gone).

MODES = pytest.mark.parametrize("mode", ["row", "preconfigure", "rowless"])


def _ship_in(mode):
    if mode == "preconfigure":
        nc._unconfigure()             # the autouse reset configures again
        ship = App.ShipClass_Create("Galaxy")
    else:
        ship = _ship("Galaxy", _set())
        if mode == "rowless":
            forget_row(ship)
    assert (handle_of(ship) is None) == (mode != "row")
    return ship


@MODES
def test_set_velocity_reseeds_the_vector_and_keeps_the_speed(mode):
    """A write that differs from the law's vector becomes it. The speed
    record stays the law's last output (our design) and ``[3]`` copies it,
    so the law trusts the written vector on its next step."""
    ship = _ship_in(mode)
    ship_members.put(ship, _motion_vel=(0.5, 6.0, 0.0, 6.02))
    ship_members.put(ship, _current_speed=6.02)
    ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    assert ship_members.get(ship, '_motion_vel') == (0.0, 0.0, 0.0, 6.02)
    assert ship_members.get(ship, "_current_speed") == 6.02
    assert _vec(ship.GetVelocityTG()) == (0.0, 0.0, 0.0)
    ship.SetVelocity(TGPoint3(3.0, -4.0, 0.0))
    assert ship_members.get(ship, '_motion_vel') == (3.0, -4.0, 0.0, 6.02)
    if mode == "row":
        assert list(_h.combat_dump(handle_of(ship))[
            "_motion_vel"]) == [3.0, -4.0, 0.0, 6.02]


@MODES
def test_set_velocity_of_the_trusted_vector_is_a_no_op(mode):
    ship = _ship_in(mode)
    ship_members.put(ship, _motion_vel=(0.5, 6.0, 0.0, 6.02))
    ship_members.put(ship, _current_speed=6.02)
    ship.SetVelocity(TGPoint3(0.5, 6.0, 0.0))
    assert ship_members.get(ship, '_motion_vel') == (0.5, 6.0, 0.0, 6.02)
    assert ship_members.get(ship, "_current_speed") == 6.02


@MODES
def test_set_velocity_replaces_an_untrusted_vector(mode):
    """A vector the law no longer trusts (a direct speed write broke the
    match) would re-seed along the nose at that speed: the write wins
    instead, even when it equals the stale vector's own components."""
    ship = _ship_in(mode)
    ship_members.put(ship, _motion_vel=(0.5, 6.0, 0.0, 6.02))
    ship_members.put(ship, _current_speed=2.0)
    ship.SetVelocity(TGPoint3(0.5, 6.0, 0.0))
    assert ship_members.get(ship, '_motion_vel') == (0.5, 6.0, 0.0, 2.0)
    assert ship_members.get(ship, "_current_speed") == 2.0


@MODES
def test_set_velocity_seeds_a_vector_where_none_stands(mode):
    """No vector (a warp end dropped it) at a non-zero speed: the law would
    re-seed along the nose at that speed, so a hard stop must stand in."""
    ship = _ship_in(mode)
    ship_members.put(ship, _motion_vel=None)
    ship_members.put(ship, _current_speed=6.0)
    ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    assert ship_members.get(ship, '_motion_vel') == (0.0, 0.0, 0.0, 6.0)


@ARMS
def test_a_drifters_speed_record_is_untouched(env):
    """A setpoint-less drifter (a launched probe, E1M2's falling station)
    flies its written velocity by the drift step, never by the law: its
    speed record stays 0, as before (the golden motion_branches drifters)."""
    ship = _ship("Drifter", _set())
    _arm(env)
    ship.SetVelocity(TGPoint3(1.0, 0.0, 0.5))
    _ticks(3)
    assert ship_members.get(ship, "_current_speed") == 0.0
    p = _vec(ship.GetTranslate())
    assert abs(p[0] - 3.0 * DT) < 1e-12 and abs(p[2] - 1.5 * DT) < 1e-12, p


# ── The hand-flown player (review I1, M1) ───────────────────────────────────
#
# The helm (host_loop._PlayerControl) flies the player with its own speed.
# It keeps the ship's speed record equal to the law's vector speed after
# every step it flies (our design), so SetVelocity's trust test reads a live
# value and a hard stop lands whatever the frame order.

def _hand_flown(seconds=10.0):
    from engine.host_loop import _NO_INPUT, _PlayerControl
    ship = _ship("player", _set())
    pc = _PlayerControl()
    pc.impulse_level = 9
    for _ in range(int(seconds * 60)):
        pc.apply(ship, DT, _NO_INPUT)
    assert pc._current_speed > 6.0
    return ship, pc, _NO_INPUT


def _dock_placement(ship):
    """SetupDockPositions after the hard stop: placed facing +X, then
    FollowWaypoints' forward setpoint."""
    R = TGMatrix3()
    R.MakeZRotation(-math.pi / 2.0)          # nose +Y -> +X
    ship.SetTranslateXYZ(100.0, 0.0, 0.0)
    ship.SetMatrixRotation(R)
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)


def _lateral_along(ship):
    v = _vec(ship.GetVelocityTG())
    Rw = ship.GetWorldRotation()
    return _dot(v, _vec(Rw.GetCol(0))), _dot(v, _vec(Rw.GetCol(1)))


def test_the_helm_keeps_the_ships_speed_record():
    """Hand-flown, the ship's speed record is the helm's speed and the
    law's vector speed (GetImpulse reads it live)."""
    ship, pc, _ = _hand_flown()
    assert ship_members.get(ship, "_current_speed") == pc._current_speed == ship_members.get(ship, '_motion_vel')[3]
    assert ship.GetImpulse() > 0.9


@ARMS
@pytest.mark.parametrize("order", ["stop_then_hand_over",
                                   "hand_over_then_stop"])
def test_a_hard_stop_lands_whatever_the_frame_order(env, order):
    """SetPlayerAI, then the SDK's hard stop and placement: whether the
    helm's next apply() (the manual-to-AI hand-off) runs before or after
    the stop, the next step starts from rest down the new nose."""
    ship, pc, no_input = _hand_flown()
    _arm(env)
    ship.SetAI(object())
    if order == "hand_over_then_stop":
        pc.apply(ship, DT, no_input)
    ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    ship.SetAngularVelocity(TGPoint3(0.0, 0.0, 0.0), WORLD)
    _dock_placement(ship)
    if order == "stop_then_hand_over":
        pc.apply(ship, DT, no_input)
    assert pc._ai_owned
    _ticks(1)
    lat, along = _lateral_along(ship)
    assert abs(lat) < 1e-9, "slid sideways: lateral %r" % lat
    assert 0.0 < along <= 1.5 * DT + 1e-12, along


def test_a_push_on_a_moving_hand_flown_player_is_flown():
    """A script's push on a hand-flown player at speed is where the helm's
    next step starts (it used to be dropped unless the ship's stale speed
    record happened to equal the helm's)."""
    ship, pc, no_input = _hand_flown()
    v0 = _vec(ship.GetVelocityTG())
    ship.SetVelocity(TGPoint3(v0[0] + 2.0, v0[1], v0[2]))
    pc.apply(ship, DT, no_input)
    lat, _along = _lateral_along(ship)
    assert 1.9 < lat < 2.0, lat

# ── Every impulse pod out: the drift snapshot (review I2) ───────────────────

def _drifting(env):
    """Cruising at full impulse, then every pod destroyed: the law flies
    the frozen drift snapshot (_drift_velocity)."""
    ship = _ship("Galaxy", _set())
    _arm(env)
    ship.SetImpulse(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _ticks(8 * 60)
    ies = ship.GetImpulseEngineSubsystem()
    for i in range(ies.GetNumChildSubsystems()):
        ies.GetChildSubsystem(i).SetCondition(0.0)
    _ticks(2)
    assert ship_members.get(ship, '_drift_velocity') is not None
    return ship


@ARMS
def test_a_hard_stop_stops_a_ship_with_every_pod_out(env):
    """SDK-forced: SetVelocity sets the velocity, engines or not."""
    ship = _drifting(env)
    ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    p0 = _vec(ship.GetTranslate())
    _ticks(30)
    assert _vec(ship.GetTranslate()) == p0
    assert _vec(ship.GetVelocityTG()) == (0.0, 0.0, 0.0)


@ARMS
def test_a_push_moves_a_ship_with_every_pod_out(env):
    """E2M1's tractor push on the Karoon (engines disabled): the written
    vector is what the ship drifts on."""
    ship = _drifting(env)
    ship.SetVelocity(TGPoint3(1.0, -2.0, 0.5))
    p0 = _vec(ship.GetTranslate())
    _ticks(60)
    p1 = _vec(ship.GetTranslate())
    for a, b, v in zip(p1, p0, (1.0, -2.0, 0.5)):
        assert abs((a - b) - v) < 1e-9, (p0, p1)


@MODES
def test_set_velocity_replaces_a_standing_drift_snapshot(mode):
    ship = _ship_in(mode)
    ship_members.put(ship, _drift_velocity=TGPoint3(0.0, 6.0, 0.0))
    ship.SetVelocity(TGPoint3(1.0, 2.0, 3.0))
    assert _vec(ship_members.get(ship, '_drift_velocity')) == (1.0, 2.0, 3.0)


@MODES
def test_set_velocity_takes_no_drift_snapshot_where_none_stands(mode):
    """Only an engines-out ship has a snapshot: a powered ship's next step
    would read one as 'engines back' and re-seed its speed from it."""
    ship = _ship_in(mode)
    assert ship_members.get(ship, '_drift_velocity') is None
    ship.SetVelocity(TGPoint3(1.0, 2.0, 3.0))
    assert ship_members.get(ship, '_drift_velocity') is None
