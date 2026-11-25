"""The helm's hand-off and the warp-in hold are C (T20 slice 20-M1, Ruling
AUD-7; native/src/host/ship_motion_native.h).

`_PlayerControl._sync_ship_integrator_from_control`'s two ship writes are
`_dauntless_host.helm_seed_ship`, `_sync_control_from_ship`'s ship reads and
its two setpoint clears are `helm_sync_from_ship`, and
`WarpEngineSubsystem._hold_ship`'s two motion writes are `motion_hold`: the
five motion descriptors they wrote through are deleted. Pinned here: each
does what the deleted Python did, operand for operand (the speed on the
nose is the Python sum's bits); an unset body rate is skipped and an
unrepresentable one raises; each refuses off the main thread FIRST
(nothing converted, nothing written: the descriptors queued an off-main
write, Ruling T20-3 refuses it) and refuses an object with no native
record; and the seed's write lands on its row after an argument's
`__float__` moved it.
"""
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.objects import DamageableObject
from engine.host_loop import _PlayerControl
from tests.helpers import row_growth, ship_members

MODEL = 0


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _ship(name="Helm"):
    return App.ShipClass_Create(name)


def _dump(o):
    return _h.combat_dump(_h.handle_of(o))


def _cav(ship):
    p = ship_members.get(ship, '_current_angular_velocity')
    return (p.x, p.y, p.z)


def _unset_cav(ship):
    """The body rate's row state 0 (unset: the non-optional point reads
    AttributeError), as only a direct native write makes it."""
    _h.combat_set_fv(_h.handle_of(ship), nc._fid("_current_angular_velocity"), [])
    with pytest.raises(AttributeError):
        ship_members.get(ship, '_current_angular_velocity')


def _unrepresentable_cav(ship):
    _h.combat_set_fv(_h.handle_of(ship), nc._fid("_current_angular_velocity"),
                     [0.0, 0.0, 0.0, 0.0])
    assert _dump(ship)["_current_angular_velocity_state"] == 2


# ── helm_seed_ship: the manual -> AI seed ────────────────────────────────────

def test_the_seed_writes_the_speed_and_the_rate_as_pitch_minus_roll_minus_yaw():
    ship = _ship()
    _h.helm_seed_ship(ship, 4.5, 0.25, 0.5, -0.125)
    assert ship_members.get(ship, "_current_speed") == 4.5
    assert _cav(ship) == (0.25, 0.125, -0.5)
    # A zero roll and yaw negate to -0.0, as the Python's `-rate` did.
    _h.helm_seed_ship(ship, 0.0, 0.0, 0.0, 0.0)
    assert [str(c) for c in _cav(ship)] == ["0.0", "-0.0", "-0.0"]


def test_the_seed_skips_an_unset_rate_and_raises_on_an_unrepresentable_one():
    ship = _ship()
    _unset_cav(ship)
    _h.helm_seed_ship(ship, 3.0, 1.0, 1.0, 1.0)
    assert ship_members.get(ship, "_current_speed") == 3.0
    assert _dump(ship)["_current_angular_velocity_state"] == 0
    _unrepresentable_cav(ship)
    with pytest.raises(TypeError, match="unrepresentable"):
        _h.helm_seed_ship(ship, 5.0, 1.0, 1.0, 1.0)
    # The speed was written first, as `player._current_speed = ...` was.
    assert ship_members.get(ship, "_current_speed") == 5.0
    assert _dump(ship)["_current_angular_velocity_state"] == 2


def test_the_seed_lands_on_its_row_after_an_argument_moved_it():
    ship = _ship()
    roll = row_growth.Mover(0.75, _h.handle_of(ship), DamageableObject)
    _h.helm_seed_ship(ship, 2.0, 0.5, 0.25, roll)
    assert roll.moved
    assert ship_members.get(ship, "_current_speed") == 2.0
    assert _cav(ship) == (0.5, -0.75, -0.25)


def test_the_seed_reads_the_rate_from_the_row_as_it_is_after_the_arguments():
    """The row is fetched again after the conversions (each may run Python):
    a roll whose __float__ moves the row AND unsets the live body rate
    leaves the rate unset (`getattr(player, "_current_angular_velocity",
    None) is not None` read it after the arguments were evaluated). A read
    through the row pointer held from before would still see the old, set
    rate and write (pitch, -roll, -yaw) over the unset one."""
    ship = _ship()

    class UnsettingMover(row_growth.Mover):
        def __float__(self):
            value = super().__float__()
            _unset_cav(ship)
            return value

    roll = UnsettingMover(0.75, _h.handle_of(ship), DamageableObject)
    assert _dump(ship)["_current_angular_velocity_state"] == 1
    _h.helm_seed_ship(ship, 2.0, 0.5, 0.25, roll)
    assert roll.moved
    assert ship_members.get(ship, "_current_speed") == 2.0
    assert _dump(ship)["_current_angular_velocity_state"] == 0


# ── helm_sync_from_ship: the AI -> manual resume ─────────────────────────────

def _python_sync(ship):
    """The deleted `_sync_control_from_ship` reads (7e046f48b
    engine/host_loop.py), over the live ship: (speed, rates or None)."""
    mv = ship_members.get(ship, '_motion_vel')
    if type(mv) is tuple and len(mv) == 4:
        speed = mv[3]
    else:
        fwd = ship.GetWorldRotation().GetCol(1)
        v = ship.GetVelocity()
        speed = v.x * fwd.x + v.y * fwd.y + v.z * fwd.z
    try:
        cav = ship_members.get(ship, '_current_angular_velocity')
    except AttributeError:
        cav = None
    rates = None if cav is None else (cav.x, -cav.z, -cav.y)
    return speed, rates


def _steering(ship):
    ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.TurnTowardLocation(TGPoint3(50.0, 20.0, 5.0))
    assert ship_members.get(ship, "_speed_setpoint") is not None
    assert ship_members.get(ship, "_target_angular_velocity_setpoint") is not None
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True


@pytest.mark.parametrize("with_vector", [False, True])
def test_the_sync_reads_what_the_python_read_and_clears_both_setpoints(
        with_vector):
    ship = _ship()
    m = TGMatrix3()
    m.MakeYRotation(0.3)
    ship.SetMatrixRotation(m)
    ship.SetVelocity(TGPoint3(0.3, 2.7, -1.1))
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.01, -0.02, 0.03))
    ship_members.put(ship, _motion_vel=(0.1, 2.2, 0.3, 2.25) if with_vector else None)
    _steering(ship)
    want = _python_sync(ship)
    goal = ship_members.get(ship, "_turn_goal")
    got = _h.helm_sync_from_ship(ship)
    assert repr(got) == repr(want)            # the same bits
    assert ship_members.get(ship, "_speed_setpoint") is None
    assert ship_members.get(ship, "_target_angular_velocity_setpoint") is None
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is False
    assert repr(ship_members.get(ship, "_turn_goal")) == repr(goal)  # kept


def test_the_sync_answers_no_rates_for_an_unset_rate():
    ship = _ship()
    _unset_cav(ship)
    speed, rates = _h.helm_sync_from_ship(ship)
    assert rates is None and speed == 0.0


def test_the_helm_takes_the_sync_and_keeps_its_rates_with_none():
    """_PlayerControl._sync_control_from_ship assigns the C result: the
    speed always, the three rates only when the ship has a body rate."""
    ship = _ship()
    pc = _PlayerControl()
    pc._current_pitch_rate, pc._current_yaw_rate = 9.0, 8.0
    pc._current_roll_rate = 7.0
    _unset_cav(ship)
    pc._sync_control_from_ship(ship)
    assert (pc._current_pitch_rate, pc._current_yaw_rate,
            pc._current_roll_rate) == (9.0, 8.0, 7.0)
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.5, 0.25, 0.125))
    ship_members.put(ship, _motion_vel=(0.0, 1.5, 0.0, 1.5))
    pc._sync_control_from_ship(ship)
    assert pc._current_speed == 1.5
    assert (pc._current_pitch_rate, pc._current_yaw_rate,
            pc._current_roll_rate) == (0.5, -0.125, -0.25)


# ── motion_hold: the warp-in slide's hold ────────────────────────────────────

def test_the_hold_zeroes_the_speed_record_and_the_body_rate():
    ship = _ship()
    ship_members.put(ship, _current_speed=6.0)
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.1, 0.2, 0.3))
    _h.motion_hold(ship)
    assert ship_members.get(ship, "_current_speed") == 0.0
    assert _cav(ship) == (0.0, 0.0, 0.0)
    assert _dump(ship)["_current_angular_velocity_state"] == 1


# ── Refusals ──────────────────────────────────────────────────────────────────

class _Spy:
    """A number that records being converted."""

    def __init__(self, asked):
        self.asked = asked

    def __float__(self):
        self.asked.append("float")
        return 1.0


_CALLS = {
    "helm_seed_ship": lambda ship, spy: _h.helm_seed_ship(ship, spy, spy, spy, spy),
    "helm_sync_from_ship": lambda ship, spy: _h.helm_sync_from_ship(ship),
    "motion_hold": lambda ship, spy: _h.motion_hold(ship),
}


@pytest.mark.parametrize("name", sorted(_CALLS))
def test_off_the_main_thread_each_refuses_first_with_nothing_written(name):
    ship = _ship()
    ship_members.put(ship, _current_speed=4.0)
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    before = repr(sorted(_dump(ship).items()))
    asked, errors = [], []

    def off():
        try:
            _CALLS[name](ship, _Spy(asked))
        except RuntimeError as e:
            errors.append(str(e))

    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and "main thread only" in errors[0], errors
    assert errors[0].startswith("ShipClass.%s:" % name), errors
    assert asked == []
    nc.drain()                  # nothing was queued: the drain changes nothing
    assert repr(sorted(_dump(ship).items())) == before


@pytest.mark.parametrize("name", sorted(_CALLS))
def test_an_object_with_no_native_record_is_refused(name):
    class Duck:
        pass

    with pytest.raises(RuntimeError, match="no native record"):
        _CALLS[name](Duck(), 1.0)
