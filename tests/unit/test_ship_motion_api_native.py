"""The ship motion API and the player helm's law are C (C runtime phase 2
Task 14; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-
objects-design.md §5.5 "Phase 1 R3: ShipClass turn math" and the
``ship_motion.py`` row; recon r1 §1.7 "Control", r4 A6).

ShipClass's control methods (SetSpeed, SetImpulse, the setpoint getters,
SetTargetAngularVelocityDirect / Fraction, GetImpulse, IsReverse,
SetVelocity, CompleteStop, TurnDirectionsToDirections and the four
TurnToward*) are method-table C functions (methods/ship.def) over the
ship's motion state; the turn math is kernel M's own steer
(native/src/combat motion_step.h ``motion_law``), which also hands back the
primary and roll angles the ETA is made of. The Python copies are gone
(the motion law's frozen reference is tests/helpers/ship_motion_oracle.py;
the steer's, tests/helpers/oracle_motion.py). The helm
(host_loop._PlayerControl) flies through the same C law
(``_dauntless_host.helm_fly``); its key reading stays Python.

A patch of one of these App methods changes Python callers only: the C
methods call each other's C functions (programme spec §3.2). Every write
refuses off the main thread, checked first, nothing written.

The behaviour contracts are tests/fixtures/p2_ship_motion_api_vectors and
p2_helm_vectors (tests/unit/test_p2_contracts_b.py), and the motion
differential (tests/unit/test_native_motion_differential.py).
"""
import importlib
import math
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import ships as ships_mod
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ImpulseEngineSubsystem
from tests.helpers import ship_members

MODEL = App.PhysicsObjectClass.DIRECTION_MODEL_SPACE

#: The ShipClass motion methods the method table serves.
MOTION_API = (
    "SetSpeed", "SetImpulse", "GetSpeedSetpoint",
    "SetTargetAngularVelocityDirect", "SetTargetAngularVelocityFraction",
    "GetTargetAngularVelocitySetpoint", "GetImpulse", "IsReverse",
    "SetVelocity", "CompleteStop", "TurnDirectionsToDirections",
    "TurnTowardOrientation", "TurnTowardDirection", "TurnTowardLocation",
    "TurnTowardDifference",
)


def _engined(max_av=0.28, max_aa=0.12, max_speed=6.3, max_accel=1.5):
    ship = ShipClass()
    ies = ImpulseEngineSubsystem("IES")
    ies.SetMaxSpeed(max_speed)
    ies.SetMaxAccel(max_accel)
    ies.SetMaxAngularVelocity(max_av)
    ies.SetMaxAngularAccel(max_aa)
    ship.SetImpulseEngineSubsystem(ies)
    return ship, ies


@pytest.mark.parametrize("name", MOTION_API)
def test_the_motion_api_is_the_method_table(name):
    d = vars(ShipClass).get(name)
    assert type(d).__name__ == "method_descriptor", (name, type(d))
    owner, installed_as, _reads = _h.method_getter_target(d)
    assert (owner, installed_as) == (ShipClass, name)


def test_no_python_turn_math_or_law_is_left():
    for name in ("_steer_turn_goal", "_turn_rotation", "_begin_turn_goal",
                 "_turn_goal_vectors"):
        assert not hasattr(ShipClass, name), name
    for name in ("_frame_rotation", "_to_body"):
        assert not hasattr(ships_mod, name), name
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("engine.appc.ship_motion")
    from engine import host_loop
    for name in ("step_vector_velocity", "law_step_vector",
                 "_effective_motion", "_cap_keep"):
        assert not hasattr(host_loop, name), name
    assert callable(_h.helm_fly)


def test_the_eta_is_the_steers_angles_over_the_live_rate():
    """TurnTowardDirection from rest, +Y onto +X: the primary angle is
    acos(0) and there is no roll, so the ETA is acos(0) / MaxAngularVelocity
    (the live rate: an undamaged engine at full power)."""
    ship, ies = _engined()
    eta = ship.TurnTowardDirection(TGPoint3(1.0, 0.0, 0.0))
    assert eta == math.acos(0.0) / ies.GetMaxAngularVelocity()
    # TurnTowardLocation returns None, the others an ETA.
    assert ship.TurnTowardLocation(TGPoint3(0.0, -50.0, 0.0)) is None
    assert ship.TurnTowardOrientation(TGPoint3(1.0, 0.0, 0.0),
                                      TGPoint3(0.0, 0.0, 1.0)) is None


def test_native_callers_ignore_a_patched_app_method(monkeypatch):
    """SetImpulse writes its setpoint without SetSpeed's Python attribute,
    and the TurnToward* without TurnDirectionsToDirections': a patch of
    either reaches Python callers only (programme spec §3.2)."""
    ship, _ies = _engined()
    calls = []
    monkeypatch.setattr(ShipClass, "SetSpeed",
                        lambda self, *a: calls.append("SetSpeed"))
    monkeypatch.setattr(ShipClass, "TurnDirectionsToDirections",
                        lambda self, *a: calls.append("TDTD") or 0.0)
    ship.SetImpulse(0.5, TGPoint3(0.0, 1.0, 0.0), MODEL)
    assert ship.GetSpeedSetpoint()[0] == 0.5 * 6.3
    ship.TurnTowardDirection(TGPoint3(1.0, 0.0, 0.0))
    ship.TurnTowardLocation(TGPoint3(10.0, 0.0, 0.0))
    ship.TurnTowardOrientation(TGPoint3(1.0, 0.0, 0.0),
                               TGPoint3(0.0, 0.0, 1.0))
    ship.TurnTowardDifference(TGPoint3(0.0, 0.0, 0.5))
    assert calls == []
    assert ship.GetTargetAngularVelocitySetpoint() is not None
    # A Python caller of the patched method sees the patch.
    ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    assert calls == ["SetSpeed"]


def _on_thread(fn):
    out = {}

    def run():
        try:
            fn()
            out["ok"] = True
        except BaseException as e:  # noqa: BLE001 - reported to the test
            out["error"] = e

    th = threading.Thread(target=run)
    th.start()
    th.join(10.0)
    return out


_WRITES = {
    "SetSpeed": lambda s: s.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), MODEL),
    "SetImpulse": lambda s: s.SetImpulse(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL),
    "SetTargetAngularVelocityDirect":
        lambda s: s.SetTargetAngularVelocityDirect(TGPoint3(0.1, 0.0, 0.0)),
    "SetTargetAngularVelocityFraction":
        lambda s: s.SetTargetAngularVelocityFraction(TGPoint3(0.0, 1.0, 0.0)),
    "SetVelocity": lambda s: s.SetVelocity(TGPoint3(1.0, 2.0, 3.0)),
    "CompleteStop": lambda s: s.CompleteStop(),
    "TurnDirectionsToDirections":
        lambda s: s.TurnDirectionsToDirections(TGPoint3(0.0, 1.0, 0.0),
                                               TGPoint3(1.0, 0.0, 0.0)),
    "TurnTowardLocation":
        lambda s: s.TurnTowardLocation(TGPoint3(30.0, 0.0, 0.0)),
    "TurnTowardDirection":
        lambda s: s.TurnTowardDirection(TGPoint3(1.0, 0.0, 0.0)),
    "TurnTowardOrientation":
        lambda s: s.TurnTowardOrientation(TGPoint3(1.0, 0.0, 0.0),
                                          TGPoint3(0.0, 0.0, 1.0)),
    "TurnTowardDifference":
        lambda s: s.TurnTowardDifference(TGPoint3(0.0, 0.0, 0.5)),
}


def _dump(ship):
    """The ship's row as text (its NaN stamps compare equal as text)."""
    return repr(sorted(_h.combat_dump(_h.handle_of(ship)).items()))


@pytest.mark.parametrize("name", sorted(_WRITES))
def test_a_write_refuses_off_the_main_thread_and_writes_nothing(name):
    ship, _ies = _engined()
    ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    before = _dump(ship)
    out = _on_thread(lambda: _WRITES[name](ship))
    err = out.get("error")
    assert isinstance(err, RuntimeError), out
    assert str(err).startswith("ShipClass.%s: " % name), str(err)
    assert "nothing was written" in str(err)
    assert _dump(ship) == before


#: Every motion entry, called on `s`.
_ENTRIES = dict(_WRITES, **{
    "GetSpeedSetpoint": lambda s: s.GetSpeedSetpoint(),
    "GetTargetAngularVelocitySetpoint":
        lambda s: s.GetTargetAngularVelocitySetpoint(),
    "GetImpulse": lambda s: s.GetImpulse(),
    "IsReverse": lambda s: s.IsReverse(),
    "GetAngularVelocity": lambda s: s.GetAngularVelocity(),
    "GetAngularVelocity(MODEL)": lambda s: s.GetAngularVelocity(MODEL),
    "GetAngularVelocityTG": lambda s: s.GetAngularVelocityTG(),
    "helm_fly": lambda s: _h.helm_fly(s, 1.0 / 60.0, 1, 0.0, 0.0, 0.0, 0.0,
                                      None, 0),
    "helm_target_speed": lambda s: _h.helm_target_speed(s, 3),
    "motion_limits": lambda s: _h.motion_limits(s),
    "motion_no_thrust": lambda s: _h.motion_no_thrust(s, True),
    "motion_body_rate": lambda s: _h.motion_body_rate(s),
    "motion_hold": lambda s: _h.motion_hold(s),
    "helm_seed_ship": lambda s: _h.helm_seed_ship(s, 2.0, 0.1, 0.2, 0.3),
    "helm_sync_from_ship": lambda s: _h.helm_sync_from_ship(s),
})

#: The ship's motion record members, by their ship_members names.
_MEMBERS = (
    "_current_speed", "_speed_setpoint", "_target_angular_velocity_setpoint",
    "_turn_goal", "_turn_goal_owns_setpoint", "_current_angular_velocity",
    "_drift_velocity", "_target_angular_velocity_fraction", "_motion_vel",
    "_acceleration")


def _plain(v):
    """A value as text-comparable data: a point its three floats' hex."""
    if isinstance(v, TGPoint3):
        return ("point", float(v.x).hex(), float(v.y).hex(), float(v.z).hex())
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, (list, tuple)):
        return (type(v).__name__,) + tuple(_plain(x) for x in v)
    return v


def _whole_state(ship):
    loc, vel = ship.GetWorldLocation(), ship.GetVelocityTG()
    return ([(n, _plain(ship_members.get(ship, n))) for n in _MEMBERS]
            + [_plain(loc), _plain(vel),
               _plain(tuple(ship.GetWorldRotation().as_tuple()))])


def _flying(engined):
    """A ship mid-flight: a speed command, a stored turn, a body rate and a
    speed record; with an impulse engine when `engined`."""
    ship = _engined()[0] if engined else ShipClass()
    ship.SetSpeed(0.75, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.TurnTowardLocation(TGPoint3(40.0, 10.0, -5.0))
    ship_members.put(ship, _current_speed=1.5,
                     _current_angular_velocity=TGPoint3(0.01, -0.02, 0.03))
    return ship


#: The entries that read the impulse engine's LIVE limits: the derating walk
#: (native/src/combat impulse.h impulse_fractions) follows the engine's
#: `_parent_ship` to the ship's ROW, so with an engine and no ship row it
#: refuses (the combat library's RuntimeError), as kernel M's own read would.
#: The turn entries (each stores its goal first, then reads the live limits).
_TURN_ENTRIES = frozenset({
    "TurnDirectionsToDirections", "TurnTowardDifference",
    "TurnTowardDirection", "TurnTowardLocation", "TurnTowardOrientation"})

_NEEDS_THE_SHIP_ROW = frozenset({
    "SetImpulse", "TurnDirectionsToDirections", "TurnTowardDifference",
    "TurnTowardDirection", "TurnTowardLocation", "TurnTowardOrientation",
    "helm_fly", "helm_target_speed", "motion_limits"})


@pytest.mark.parametrize("engined", [False, True])
@pytest.mark.parametrize("name", sorted(_ENTRIES))
def test_a_ship_with_no_row_answers_from_its_parked_record(name, engined):
    """Ruling T13-2 (T20 slice 20-M2; it replaces T14-1's refusal for a real
    ship): the motion state is the ship's native record, and a ship whose
    row was taken back (only a test's forget_rows; every ShipClass has a row
    while the mirror is live) answers from its PARKED record: each entry
    returns what it returns for a twin that kept its row and leaves the same
    motion state, pose and velocity; no Python attribute is consulted or
    made; and the state is the row's when the row returns. The one limit:
    an entry that needs the engine's live limits (above) raises for an
    ENGINED ship with no row, naming itself."""
    from engine.appc import native_combat as nc
    from tests.helpers.rowless import forget_row
    rowed, parked = _flying(engined), _flying(engined)
    forget_row(parked)
    assert _h.handle_of(parked) is None
    assert _whole_state(parked) == _whole_state(rowed)
    before = dict(parked.__dict__)
    if engined and name in _NEEDS_THE_SHIP_ROW:
        with pytest.raises(RuntimeError) as e:
            _ENTRIES[name](parked)
        assert name in str(e.value) and "no native record" not in str(e.value)
        # The operation's own words (T20 slice 20-Xb; 20-M2 review X m2:
        # not the shared sensor kernel's "combat sensor_detect").
        assert "live limits are read through its ship's native row" in str(e.value)
        assert "sensor_detect" not in str(e.value)
        if name in _TURN_ENTRIES:
            # CC-5: the goal is stored, then the call raises -- the deleted
            # _begin_turn_goal's order (its write came first): the goal is
            # the rowed twin's, nothing past it ran.
            _ENTRIES[name](rowed)
            assert _plain(ship_members.get(parked, "_turn_goal")) == \
                _plain(ship_members.get(rowed, "_turn_goal"))
            assert ship_members.get(parked, "_turn_goal_owns_setpoint") is False \
                or ship_members.get(parked, "_turn_goal_owns_setpoint") == 0
        return
    want = _plain(_ENTRIES[name](rowed))
    got = _plain(_ENTRIES[name](parked))
    assert got == want
    assert _whole_state(parked) == _whole_state(rowed)
    assert parked.__dict__ == before
    nc.register(parked, "Object")
    assert _h.handle_of(parked) is not None
    assert _whole_state(parked) == _whole_state(rowed)


def test_the_parked_entries_change_the_state_they_are_compared_on():
    """The twin comparison above is not two ships that never moved: each
    writing entry leaves a state its ship did not start in."""
    for name in sorted(_WRITES) + ["helm_fly", "motion_hold", "helm_seed_ship",
                                   "helm_sync_from_ship", "motion_no_thrust"]:
        from tests.helpers.rowless import forget_row
        parked = _flying(False)
        forget_row(parked)
        ship_members.put(parked, _motion_vel=(0.0, 1.5, 0.0, 1.5),
                         _acceleration=(0.0, 0.25, 0.0))
        before = _whole_state(parked)
        _ENTRIES[name](parked)
        assert _whole_state(parked) != before, name


@pytest.mark.parametrize("name", [
    "helm_fly", "helm_target_speed", "motion_limits", "motion_no_thrust",
    "motion_body_rate", "motion_hold", "helm_seed_ship",
    "helm_sync_from_ship"])
def test_what_is_no_object_class_has_no_native_record(name):
    """Ruling T14-1 still holds for what is no ObjectClass (the real type
    decides): a module entry handed one raises RuntimeError naming the
    entry, before anything is read or written."""
    class Duck:
        pass

    duck = Duck()
    with pytest.raises(RuntimeError) as e:
        _ENTRIES[name](duck)
    assert str(e.value) == "Duck.%s: the ship has no native record" % name
    assert duck.__dict__ == {}


def test_helm_fly_moves_a_real_ship_by_the_law():
    """The helm's C law on a ship with no impulse engine: the legacy
    IMPULSE_UNIT fallback snaps to the commanded speed and translates
    along the nose (the host test's 5 x 50 GU/s for one second)."""
    from engine.host_loop import _PlayerControl
    ship = ShipClass()
    pc = _PlayerControl()
    pc.impulse_level = 5
    for _ in range(60):
        pc.apply(ship, 1.0 / 60.0, _NoKeys())
    p = ship.GetTranslate()
    assert (p.x, p.z) == (0.0, 0.0)
    assert p.y == pytest.approx(250.0)
    assert pc.GetCurrentSpeed() == 250.0
    assert ship_members.get(ship, "_current_speed") == 250.0


def test_the_helm_fallbacks_are_the_control_classes():
    """The C law's no-limits fallbacks are _PlayerControl's published
    constants (dash's arrival turn reads TURN_RATE_RAD_PER_S): held yaw on
    a ship with no impulse engine snaps to TURN_RATE_RAD_PER_S, throttle 1
    to IMPULSE_UNIT, reverse to REVERSE_LEVEL x IMPULSE_UNIT."""
    from engine.host_loop import _PlayerControl
    ship = ShipClass()
    yaw_right = 1 << 3
    speed, pitch, yaw, roll, drift = _h.helm_fly(
        ship, 1.0 / 60.0, 1, 0.0, 0.0, 0.0, 0.0, None, yaw_right)
    assert yaw == _PlayerControl.TURN_RATE_RAD_PER_S
    assert speed == _PlayerControl.IMPULSE_UNIT
    assert (pitch, roll, drift) == (0.0, 0.0, None)
    assert _h.helm_target_speed(ship, _PlayerControl.REVERSE_LEVEL) == \
        _PlayerControl.REVERSE_LEVEL * _PlayerControl.IMPULSE_UNIT


class _NoKeys:
    class keys:
        KEY_1, KEY_2, KEY_3, KEY_4, KEY_5 = 49, 50, 51, 52, 53
        KEY_6, KEY_7, KEY_8, KEY_9 = 54, 55, 56, 57
        KEY_LEFT_SUPER = 343
        KEY_LEFT_SHIFT, KEY_RIGHT_SHIFT = 340, 344
        KEY_LEFT_ALT, KEY_RIGHT_ALT = 342, 346
        KEY_LEFT_CONTROL, KEY_RIGHT_CONTROL = 341, 345

    def key_state(self, key):
        return False

    def key_pressed(self, key):
        return False


# ── The ship's row read again after Python ran (OD-R7, checkpoint A sweep
# A6-1 R-t8-2): a point's attribute read or a truth test may run Python that
# grows the object table (moving every row) and writes the ship's row; the
# reads after it see the moved row, not the freed one.

from engine.appc import native_combat as _nc
from engine.appc.objects import DamageableObject
from tests.helpers import row_growth


class _MovesThenWrites:
    """Its first `x` read (or truth test) moves the ship's row, then runs
    `write()` on the moved row."""

    def __init__(self, ship, write, xyz=(0.0, 0.0, 0.0), truth=True):
        self.mover = row_growth.Mover(0, _h.handle_of(ship),
                                      DamageableObject)
        self.write = write
        self.xyz = xyz
        self.truth = truth
        self.done = False

    def _once(self):
        if not self.done:
            self.done = True
            self.mover._move()
            self.write()

    @property
    def x(self):
        self._once()
        return self.xyz[0]

    @property
    def y(self):
        return self.xyz[1]

    @property
    def z(self):
        return self.xyz[2]

    def __bool__(self):
        self._once()
        return self.truth


def test_set_velocity_reads_the_drift_of_the_moved_row():
    ship = ShipClass()
    h = _h.handle_of(ship)
    v = _MovesThenWrites(ship, lambda: ship_members.put(
        ship, _drift_velocity=TGPoint3(9.0, 9.0, 9.0)), xyz=(1.0, 2.0, 3.0))
    ship.SetVelocity(v)
    assert v.mover.moved and _h.handle_of(ship) == h
    # The drift snapshot stood (written after the move): it takes the vector.
    assert _h.combat_dump(h)["_drift_velocity"] == (1.0, 2.0, 3.0)


def _put_seen(ship, **members):
    """ship_members.put, each member then read back from the row: a write
    the put skipped would leave the re-fetch it serves unseen."""
    ship_members.put(ship, **members)
    row = _h.combat_dump(_h.handle_of(ship))
    for k, v in members.items():
        got = row[k]
        want = list(v) if k == "_motion_vel" else (v.x, v.y, v.z)
        assert (list(got) if k == "_motion_vel" else got) == want, (k, got)


def test_no_thrust_drops_the_motion_vector_of_the_moved_row():
    ship = ShipClass()
    h = _h.handle_of(ship)
    drop = _MovesThenWrites(ship, lambda: _put_seen(
        ship, _motion_vel=(1.0, 0.0, 0.0, 1.0)))
    _h.motion_no_thrust(ship, drop)
    assert drop.mover.moved
    assert _h.combat_dump(h)["_motion_vel"] == []


# ── A6-1 fix round 1 (I1, I3): every re-fetch site of ship_motion_native.cc
# has a test that moves the row from Python mid-call and then writes it;
# each fails with its re-fetch removed. The write switches the ship to a
# slower impulse engine (and, where the read follows, sets its turn rate or
# motion vector); the result must equal a TWIN ship set up that way before
# the call.

_SLOW = dict(max_av=0.1, max_aa=0.05, max_speed=2.0, max_accel=0.5)


class _HookedShip(ShipClass):
    """A ship whose `_xform` is a property (so read_xform's GetAttr runs
    Python): the `hook_at`-th read runs `hook()`. helm_fly reads it first in
    pose(), second in the rotation's write."""

    @property
    def _xform(self):
        d = self.__dict__
        d["_reads"] = d.get("_reads", 0) + 1
        hook = d.get("_hook")
        if hook is not None and d["_reads"] == d.get("_hook_at"):
            hook()
        return d["_xform"]

    @_xform.setter
    def _xform(self, v):
        self.__dict__["_xform"] = v


def _engine(max_av, max_aa, max_speed, max_accel):
    ies = ImpulseEngineSubsystem("IES")
    ies.SetMaxSpeed(max_speed)
    ies.SetMaxAccel(max_accel)
    ies.SetMaxAngularVelocity(max_av)
    ies.SetMaxAngularAccel(max_aa)
    return ies


def _hooked():
    ship = _HookedShip()
    ship.SetImpulseEngineSubsystem(_engine(0.28, 0.12, 6.3, 1.5))
    return ship


def _twin(cav=None, motion_vel=None):
    ship = ShipClass()
    ship.SetImpulseEngineSubsystem(_engine(**_SLOW))
    if cav is not None:
        _put_seen(ship, _current_angular_velocity=TGPoint3(*cav))
    if motion_vel is not None:
        _put_seen(ship, _motion_vel=tuple(motion_vel))
    return ship


def _moving_write(ship, cav=None, motion_vel=None, switch=True):
    """The hook: the ship's row moved (the object table grown), then the
    moved row written."""
    mover = row_growth.Mover(0, _h.handle_of(ship), DamageableObject)

    def hook():
        mover._move()
        if switch:
            ship.SetImpulseEngineSubsystem(_engine(**_SLOW))
        if cav is not None:
            _put_seen(ship, _current_angular_velocity=TGPoint3(*cav))
        if motion_vel is not None:
            _put_seen(ship, _motion_vel=tuple(motion_vel))
    return mover, hook


def _motion_state(ship):
    row = _h.combat_dump(_h.handle_of(ship))
    return (row["_current_angular_velocity"], row["_motion_vel"])


_CAV = (0.01, 0.0, 0.0)
_FLY = (9, 0.5, 0.05, 0.0, 0.0, None, 2)  # level, speed, p, y, r, drift, keys


class _Float:
    """A dt whose float() runs `hook` first."""

    def __init__(self, value, hook):
        self.value, self.hook = value, hook

    def __float__(self):
        self.hook()
        return self.value


def test_helm_fly_reads_the_moved_row_after_its_argument_conversions():
    ship = _hooked()
    mover, hook = _moving_write(ship, cav=_CAV)
    out = _h.helm_fly(ship, _Float(1.0 / 60.0, hook), *_FLY)
    assert mover.moved
    twin = _twin(cav=_CAV)
    assert out == _h.helm_fly(twin, 1.0 / 60.0, *_FLY)
    assert _motion_state(ship) == _motion_state(twin)


def test_helm_fly_reads_the_moved_rows_after_pose():
    """I1: pose()'s `_xform` read runs Python; the ship's row and the
    impulse engine are taken after it."""
    ship = _hooked()
    mover, hook = _moving_write(ship, cav=_CAV)
    ship.__dict__.update(_hook=hook, _hook_at=1, _reads=0)
    out = _h.helm_fly(ship, 1.0 / 60.0, *_FLY)
    assert mover.moved
    twin = _twin(cav=_CAV)
    assert out == _h.helm_fly(twin, 1.0 / 60.0, *_FLY)
    assert _motion_state(ship) == _motion_state(twin)


def test_helm_fly_reads_the_moved_motion_vector_after_the_rotation_write():
    ship = _hooked()
    mv = (0.3, 0.4, 0.0, 0.5)   # its speed is _FLY's: the law steps from it
    mover, hook = _moving_write(ship, motion_vel=mv, switch=False)
    ship.__dict__.update(_hook=hook, _hook_at=2, _reads=0)
    out = _h.helm_fly(ship, 1.0 / 60.0, *_FLY)
    assert mover.moved
    twin = ShipClass()
    twin.SetImpulseEngineSubsystem(_engine(0.28, 0.12, 6.3, 1.5))
    _put_seen(twin, _motion_vel=tuple(mv))
    assert out == _h.helm_fly(twin, 1.0 / 60.0, *_FLY)
    assert _motion_state(ship) == _motion_state(twin)


class _Index:
    def __init__(self, value, hook):
        self.value, self.hook = value, hook

    def __index__(self):
        self.hook()
        return self.value


def test_helm_target_speed_reads_the_moved_row_after_int():
    ship = _hooked()
    mover, hook = _moving_write(ship)
    got = _h.helm_target_speed(ship, _Index(3, hook))
    assert mover.moved
    assert got == _h.helm_target_speed(_twin(), 3)


def test_a_turn_reads_the_moved_row_after_its_point_conversion():
    """begin_turn_goal's entry re-fetch: TurnTowardDirection's direction
    `.x` moves the row and switches the engine; the ETA is the slow
    engine's."""
    ship = _hooked()
    mover, hook = _moving_write(ship)

    class _Dir:
        done = False

        @property
        def x(self):
            if not _Dir.done:
                _Dir.done = True
                hook()
            return 1.0
        y = 0.0
        z = 0.0
    eta = ship.TurnTowardDirection(_Dir())
    assert mover.moved
    assert eta == _twin().TurnTowardDirection(TGPoint3(1.0, 0.0, 0.0))
    assert eta == math.acos(0.0) / _SLOW["max_av"]


@pytest.mark.parametrize("getter", ["GetMaxSpeed", "GetMaxAccel",
                                    "GetMaxAngularVelocity",
                                    "GetMaxAngularAccel"])
def test_the_live_getters_refusal_names_the_ship_row(getter):
    """T20 slice 20-Xb fix round 1 (Ruling T20-36 item 9; review Y m-6):
    the impulse engine's live getters (subsystems_native.cc ie_live) refuse
    an engine whose ship has no row in the operation's own words, never the
    shared sensor kernel's "combat sensor_detect" text."""
    from tests.helpers.rowless import forget_row
    ship = _flying(True)
    forget_row(ship)
    ies = ship.GetImpulseEngineSubsystem()
    assert _h.handle_of(ies) is not None             # the engine's own row
    with pytest.raises(RuntimeError) as e:
        getattr(ies, getter)()
    assert str(e.value) == (
        "%s: the impulse engine's live limits are read through its ship's "
        "native row, and the ship has none" % getter)
