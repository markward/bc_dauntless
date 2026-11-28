"""Kernel M (native motion phase 2, Task 4) against Python's
``ship_motion._step_ship_motion`` (its frozen copy, the oracle; the law's
acceleration included), one branch per test.

Each differential takes a snapshot of the ships (pose, `_current_speed`,
`_current_angular_velocity`, `_velocity`, `_drift_velocity`, the motion
law's `_motion_vel` and its commanded `_acceleration`, the angular setpoint
and turn fraction, and whether the turn goal owns the setpoint), runs the
kernel through its explicit-rows binding (``combat_motion_step_rows``; the
stage's ``combat_motion_step`` walks the native roster: it commits to the
mirror rows, which own these fields since Stage 3c), reads the result
through the
descriptors, restores the snapshot through the real setters, runs the
Python step, and compares. Every float compares by ``float.hex()``, never a
tolerance: a mismatch is a bug in the port.

The Python step is the frozen oracle's (tests/helpers/oracle_motion.py,
native App layer Stage 3c). A row the kernel cannot answer is a REFUSAL
(spec 2026-11-14 section 4.3): passed over with nothing written, returned
with its reason; a row-less ship is one too (NoRow, native App layer
Stage 3e Task 6): the walk stops only at a warp row (WARP_ROW).

These call the binding directly; the driver is
tests/unit/test_native_motion_driver.py. What the kernel commits, field by
field, is pinned in C++ (native/tests/combat/motion_step_test.cc, traced).
"""
from tests.helpers import main_thread
from tests.helpers import sub_members as _sm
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
from tests.helpers import ship_motion_oracle  # noqa: E402
from tests.helpers import oracle_motion  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem, WarpEngineSubsystem,
)
from engine.core.game import Game, _set_current_game  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402

DT = 1.0 / 60.0
MODEL, WORLD = 0, 1
NAN = float("nan")


@pytest.fixture(autouse=True)
def _switch():
    _set_current_game(None)
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    yield
    nc.reset()
    _set_current_game(None)


# ── Building ships ───────────────────────────────────────────────────────────

def _slot(obj):
    return handle_of(obj)


def _hexed(v):
    """`v` with every float as float.hex, nested: bit-exact, and a NaN
    (an unstamped ai_next_walk_due, Stage 3c Task 9) equals itself."""
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, (list, tuple)):
        return type(v)(_hexed(x) for x in v)
    if isinstance(v, dict):
        return {k: _hexed(x) for k, x in v.items()}
    return v


def _row_dump(obj):
    """The object's mirror row, comparable with == (`_hexed`)."""
    return _hexed(_h.combat_dump(_slot(obj)))


def _rotate(ship, angle=0.7, axis=(0.267, 0.534, 0.801)):
    R = TGMatrix3()
    R.MakeRotation(angle, TGPoint3(*axis))
    ship.SetMatrixRotation(R)


def _ship(name="Ship", pods=2, max_speed=6.3, accel=1.7, ang=0.31,
          ang_accel=0.11, on=True, slider=1.0):
    """A ShipClass with a healthy impulse engine of `pods` pods, rotated
    off the identity and placed just off the origin: a position of the
    same magnitude as a tick's step, so the step's last bits survive the
    add (at 10 GU they would round away and hide a mis-ordered product)."""
    ship = App.ShipClass_Create(name)
    ies = ImpulseEngineSubsystem("Impulse")
    ship.SetImpulseEngineSubsystem(ies)
    _sm.put(ies, _max_condition=100.0)
    _sm.put(ies, _condition=100.0)
    _sm.put(ies, _disabled_percentage=0.25)
    ies.SetMaxSpeed(max_speed)
    ies.SetMaxAccel(accel)
    ies.SetMaxAngularVelocity(ang)
    ies.SetMaxAngularAccel(ang_accel)
    if on:
        ies.TurnOn()
    else:
        ies.TurnOff()
    ies.SetPowerPercentageWanted(slider)
    for i in range(pods):
        pod = ShipSubsystem("Pod%d" % i)
        _sm.put(pod, _max_condition=100.0)
        _sm.put(pod, _condition=100.0)
        _sm.put(pod, _disabled_percentage=0.25)
        ies.AddChildSubsystem(pod)
    ship.SetTranslateXYZ(0.01, -0.02, 0.005)
    _rotate(ship)
    return ship, ies


def _kill_pods(ies):
    for i in range(ies.GetNumChildSubsystems()):
        _sm.put(ies.GetChildSubsystem(i), _condition=0.0)


# ── Snapshot, state, the two runs ────────────────────────────────────────────

def _hx(v):
    return float(v).hex()


def _vec(p):
    if p is None:
        return None
    if isinstance(p, TGPoint3):
        return (_hx(p.x), _hx(p.y), _hx(p.z))
    return ("unrepresentable", repr(p))


def _state(ship):
    """Every motion field, read through its descriptor (the row's value)."""
    p = ship.GetTranslate()
    goal = ship_members.get(ship, "_turn_goal")
    return {
        "pos": (_hx(p.x), _hx(p.y), _hx(p.z)),
        "rot": tuple(_hx(v) for v in ship.GetWorldRotation().as_tuple()),
        "_current_speed": _hx(ship_members.get(ship, "_current_speed")),
        "_current_angular_velocity": _vec(ship_members.get(ship, '_current_angular_velocity')),
        "_velocity": _vec(obj_members.get(ship, "_velocity")),
        "_drift_velocity": _vec(ship_members.get(ship, '_drift_velocity')),
        "_motion_vel": _floats(ship_members.get(ship, '_motion_vel')),
        "_acceleration": _floats(ship_members.get(ship, '_acceleration')),
        "_target_angular_velocity_setpoint": _vec(
            ship_members.get(ship, "_target_angular_velocity_setpoint")),
        "_target_angular_velocity_fraction": _vec(
            ship_members.get(ship, '_target_angular_velocity_fraction')),
        "goal_owns_setpoint": (None if goal is None
                               else ship_members.get(ship, "_turn_goal_owns_setpoint")),
    }


def _floats(t):
    return None if t is None else tuple(_hx(v) for v in t)


def _copy(p):
    return None if p is None else TGPoint3(p.x, p.y, p.z)


class _Snap:
    """A ship's motion state, restorable through the real setters (the
    owned fields' rows, and the pushed inputs' mirror copies, with them)."""

    def __init__(self, ship):
        self.ship = ship
        p = ship.GetTranslate()
        self.pos = (p.x, p.y, p.z)
        self.rot = ship.GetWorldRotation()
        self.speed = ship_members.get(ship, "_current_speed")
        self.cav = _copy(ship_members.get(ship, '_current_angular_velocity'))
        self.vel = _copy(obj_members.get(ship, "_velocity"))
        self.drift = _copy(ship_members.get(ship, '_drift_velocity'))
        self.motion_vel = ship_members.get(ship, '_motion_vel')
        self.accel = ship_members.get(ship, '_acceleration')
        self.av = _copy(ship_members.get(ship, "_target_angular_velocity_setpoint"))
        self.frac = _copy(ship_members.get(ship, '_target_angular_velocity_fraction'))
        self.goal = ship_members.get(ship, "_turn_goal")
        self.owns = ship_members.get(ship, "_turn_goal_owns_setpoint")
        self.state = _state(ship)

    def restore(self):
        s = self.ship
        s.SetTranslateXYZ(*self.pos)
        s.SetMatrixRotation(self.rot)
        ship_members.put(s, _current_speed=self.speed)
        ship_members.put(s, _current_angular_velocity=self.cav)
        obj_members.put(s, _velocity=self.vel)
        ship_members.put(s, _drift_velocity=self.drift)
        ship_members.put(s, _motion_vel=self.motion_vel)
        ship_members.put(s, _acceleration=self.accel)
        ship_members.put(s, _target_angular_velocity_setpoint=self.av)
        ship_members.put(s, _target_angular_velocity_fraction=self.frac)
        ship_members.put(s, _turn_goal=self.goal)
        # Last: the setpoint and goal writes above clear it.
        ship_members.put(s, _turn_goal_owns_setpoint=self.owns)
        assert _state(s) == self.state


def _native(ships, player=None, dt=DT, begin=0, resume=False):
    """(stop, at, [(row, refusal reason), ...]), reasons by name."""
    handles = [_slot(s) for s in ships]
    ph = -1 if player is None else _slot(player)
    stop, at, refused = _h.combat_motion_step_rows(
        handles, ph, dt, begin, resume)
    return (stop, at, [(i, nm.REASONS[r]) for i, r in refused])


_OWNED = ("_current_speed", "_current_angular_velocity", "_velocity",
          "_drift_velocity", "_motion_vel", "_acceleration",
          "_target_angular_velocity_setpoint",
          "_target_angular_velocity_fraction", "_turn_goal_owns_setpoint",
          "_speed_setpoint", "_turn_goal", "_stationary",
          "_insystem_warp_transit")


def _goal_floats(goal):
    """A `[spec, None]` turn goal (or None) as the row encodes it (the
    deleted native_combat._goal_row's encoding, T20 slice 20-M1)."""
    if goal is None:
        return []
    spec = goal[0]
    if spec[0] == "loc":
        p = spec[1]
        return [1.0, p.x, p.y, p.z]
    _kind, pf, pt, sf, st = spec
    out = [2.0, pf.x, pf.y, pf.z, pt.x, pt.y, pt.z]
    if sf is None:
        return out + [0.0]
    return out + [1.0, sf.x, sf.y, sf.z, st.x, st.y, st.z]


def _assert_mirror(ship):
    """The row owns what the kernel reads and writes (no copy in
    __dict__), and the row's turn goal spec is the goal's encoding (the
    goal read back through the record's test-only read, ship_members)."""
    assert [n for n in _OWNED if n in ship.__dict__] == []
    row = _h.combat_dump(_slot(ship))
    goal = [_hx(v) for v in row["_turn_goal"]]
    assert goal == [_hx(v) for v in _goal_floats(
        ship_members.get(ship, "_turn_goal"))]


def _trace(log):
    """A differential's per-tick states as a vector trace."""
    trace = fv.Trace()
    trace.per_tick("states", log)
    return trace


def _differential(ships, ticks=1, player=None, dt=DT, begin=0, resume=False,
                  python=None):
    """Run the kernel for `ticks` ticks and hold its states, tick by tick,
    to the recorded Python step's (tests/fixtures/
    motion_kernel_vectors.json.gz, this test's case). Returns the kernel's
    states per tick (one list of _state per tick).

    Recording (the oracle live): each tick the Python step also runs from
    the same snapshot (continuing from its result, which equals the
    kernel's), and its states are recorded."""
    recording = bv.recording("motion_kernel")
    if recording:
        python = python or oracle_motion._step_ship_motion
    case = bv.case_name()
    log, want = [], []
    for t in range(ticks):
        snaps = [_Snap(s) for s in ships] if recording else None
        got = _native(ships, player, dt, begin, resume)
        assert got == (nm.DONE, len(ships), []), t
        got = [_state(s) for s in ships]
        for s in ships:
            _assert_mirror(s)
        if recording:
            for sn in reversed(snaps):
                sn.restore()
            for s in ships[begin:]:
                python(s, dt)
            want.append([_state(s) for s in ships])
            assert got == want[-1], "tick %d" % t
        log.append(got)
    bv.hold("motion_kernel", case, lambda: _trace(log),
            (lambda: _trace(want)) if recording else None, digested=True)
    return log


def _motion(ship):
    """_state without the acceleration: what a row the kernel passes over
    keeps (it still records a zero acceleration, _no_thrust)."""
    st = _state(ship)
    del st["_acceleration"]
    return st


def _steered(log, i=0):
    """Ship `i`'s goal owned the setpoint after every tick: the kernel
    steered it each tick (the differential pins the setpoint to Python's
    steering)."""
    return all(tick[i]["goal_owns_setpoint"] is True for tick in log)


def _moved(before, ship):
    now = _state(ship)
    return now["pos"] != before["pos"], now["rot"] != before["rot"]


# ── Powered flight ───────────────────────────────────────────────────────────

def test_powered_ramp_model_space():
    ship, _ies = _ship()
    ship.SetSpeed(5.0, TGPoint3(0.3, 1.0, -0.2), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.05, -0.1, 0.2))
    before = _state(ship)
    _differential([ship], ticks=40)
    assert _moved(before, ship) == (True, True)


def test_powered_ramp_world_space():
    ship, _ies = _ship()
    ship.SetSpeed(4.0, TGPoint3(1.0, 2.0, -0.5), WORLD)
    ship.SetTargetAngularVelocityDirect(TGPoint3(-0.07, 0.02, 0.11))
    before = _state(ship)
    _differential([ship], ticks=40)
    assert _moved(before, ship) == (True, True)


def test_cap_keep_does_not_brake():
    ship, _ies = _ship()
    ship_members.put(ship, _current_speed=9.0)           # above max 6.3
    ship.SetSpeed(12.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _differential([ship], ticks=5)
    assert ship_members.get(ship, "_current_speed") == 9.0


def test_reverse():
    ship, _ies = _ship()
    ship.SetSpeed(-3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _differential([ship], ticks=30)
    assert ship_members.get(ship, "_current_speed") < 0.0


def test_switched_off_engine_snaps_down():
    ship, ies = _ship()
    ship_members.put(ship, _current_speed=4.0)
    ies.TurnOff()
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    # Output 0: the cap keeps 4.0 (it does not brake), the commanded 2.0
    # is under it, and the zeroed accel falls back to FALLBACK_MAX_ACCEL,
    # so the closure rate alone brings the speed down toward 2.0.
    _differential([ship], ticks=3)
    assert 2.0 < ship_members.get(ship, "_current_speed") < 4.0


def test_angular_caps():
    ship, _ies = _ship()
    ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(1.0, -2.0, 3.0))
    # Each axis capped at 0.31; the law then closes the rate vector's gap
    # at 0.11/s, then with tau = 1 s: within 1e-6 after 20 s.
    _differential([ship], ticks=1200)
    cav = ship_members.get(ship, '_current_angular_velocity')
    for got, want in zip((cav.x, cav.y, cav.z), (0.31, -0.31, 0.31)):
        assert abs(got - want) < 1e-6


# ── The motion law ───────────────────────────────────────────────────────────

def test_turning_at_speed_the_course_lags_the_nose():
    """The law on the velocity vector: turning at speed, the velocity trails
    the nose and the speed bleeds; the acceleration has a sideways part."""
    ship, _ies = _ship()
    ship.SetSpeed(6.3, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship_members.put(ship, _current_speed=6.3)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.31))
    log = _differential([ship], ticks=240)
    assert all(tick[0]["_motion_vel"] is not None for tick in log)
    nose = ship.GetWorldRotation().GetCol(1)
    v = obj_members.get(ship, "_velocity")
    along = v.x * nose.x + v.y * nose.y + v.z * nose.z
    assert along < v.Length() - 1e-6            # off the nose
    assert ship_members.get(ship, "_current_speed") < 6.3            # the speed bled
    ax, ay, az = ship_members.get(ship, '_acceleration')
    assert (ax * ax + ay * ay + az * az) > 0.0


def test_a_set_speed_reseeds_the_vector():
    ship, _ies = _ship()
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.2))
    _differential([ship], ticks=30)
    ship_members.put(ship, _current_speed=2.0)       # someone set the speed directly
    _differential([ship], ticks=30)


def test_keyboard_turn_fraction_of_the_live_rate():
    ship, ies = _ship(slider=0.8)
    ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.SetTargetAngularVelocityFraction(TGPoint3(0.707, 0.0, -0.707))
    assert _h.combat_dump(_slot(ship))[
        "_target_angular_velocity_fraction_state"] == 1
    _differential([ship], ticks=60)
    cav = ship_members.get(ship, '_current_angular_velocity')
    assert cav.x > 0.0 > cav.z


def test_a_loc_goal_is_steered_natively():
    """A stored TurnTowardLocation goal is the kernel's (kernel M ports
    ShipClass._steer_turn_goal): each tick re-plans the setpoint, the goal
    still owning it, bit-exact with Python's step -- at speed, so the
    direction to the point is re-taken from the moved ship."""
    ship, _ies = _ship()
    ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.TurnTowardLocation(TGPoint3(100.0, 0.0, 0.0))
    assert _h.combat_dump(_slot(ship))["_turn_goal"] == [1.0, 100.0, 0.0,
                                                         0.0]
    log = _differential([ship], ticks=240)
    assert _steered(log)
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True
    # Another angular command ends the goal: no more steering.
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.1))
    assert _h.combat_dump(_slot(ship))["_turn_goal"] == []
    log = _differential([ship], ticks=3)
    assert all(tick[0]["goal_owns_setpoint"] is None for tick in log)
    sp = ship_members.get(ship, "_target_angular_velocity_setpoint")
    assert (sp.x, sp.y, sp.z) == (0.0, 0.0, 0.1)


def test_an_about_face_is_steered_natively():
    """A point exactly astern: the collinear-opposite branch turns about
    the ship's own up."""
    ship, _ies = _ship()
    R = ship.GetWorldRotation()
    f, p = R.GetCol(1), ship.GetWorldLocation()
    ship.SetSpeed(0.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.TurnTowardLocation(TGPoint3(p.x - 50.0 * f.x, p.y - 50.0 * f.y,
                                     p.z - 50.0 * f.z))
    log = _differential([ship], ticks=120)
    assert _steered(log)


def test_dirs_goals_are_steered_natively():
    """TurnDirectionsToDirections without and with secondaries (the
    TurnTowardOrientation roll constraint, and TurnTowardDirection's zero
    secondaries), and the bare ship's no-accel branch."""
    cases = (
        lambda s: s.TurnDirectionsToDirections(
            TGPoint3(0.0, 1.0, 0.0), TGPoint3(0.3, -0.2, 0.9)),
        lambda s: s.TurnTowardOrientation(TGPoint3(-0.6, 0.7, 0.1),
                                          TGPoint3(0.1, 0.0, 1.0)),
        lambda s: s.TurnTowardDirection(TGPoint3(1.0, 1.0, -1.0)),
        lambda s: s.TurnDirectionsToDirections(
            TGPoint3(1.0, 0.0, 0.0), TGPoint3(0.0, 0.0, 1.0),
            TGPoint3(0.0, 1.0, 0.0), TGPoint3(-1.0, 0.0, 0.0)),
    )
    for k, turn in enumerate(cases):
        ship, _ies = _ship("Dirs%d" % k)
        ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        turn(ship)
        assert _h.combat_dump(_slot(ship))["_turn_goal"][0] == 2.0, k
        log = _differential([ship], ticks=150)
        assert _steered(log), k
    bare = App.ShipClass_Create("Bare")
    bare.SetTranslateXYZ(0.01, -0.02, 0.005)
    _rotate(bare)
    bare.TurnTowardOrientation(TGPoint3(-0.6, 0.7, 0.1),
                               TGPoint3(0.1, 0.0, 1.0))
    _differential([bare], ticks=20)


def test_a_half_turn_frame_is_steered_natively():
    """TurnTowardOrientation onto the frame turned 180 degrees about the
    ship's up: _frame_rotation's angle-pi branch (the axis from the
    symmetric part), then the turn as it eases off pi."""
    ship, _ies = _ship()
    # An orthonormal rotation (a unit axis), so the goal frame is the
    # half turn to rounding: _ship's own axis is not quite unit.
    axis = TGPoint3(0.267, 0.534, 0.801)
    axis.Unitize()
    _rotate(ship, 0.7, (axis.x, axis.y, axis.z))
    R = ship.GetWorldRotation()
    f, u = R.GetCol(1), R.GetCol(2)
    ship.TurnTowardOrientation(TGPoint3(-f.x, -f.y, -f.z), u)
    log = _differential([ship], ticks=60)
    assert _steered(log)


def test_patched_steering_is_ignored(monkeypatch):
    """A patch of the turn API was never seen by BC's engine (the Appc
    contract, Stage 3c): kernel M steers the stored goal itself, the patch
    is never called, and no row goes to Python. (The steer is C since C
    runtime phase 2 Task 14, so the API is the Python surface left to
    patch.)"""
    saved = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    pSet = App.SetClass_Create()
    pSet.SetName("Steer")
    App.g_kSetManager._sets["Steer"] = pSet
    try:
        ship, _ies = _ship("Steerer")
        other, _ = _ship("Other")
        pSet.AddObjectToSet(ship, "Steerer")
        pSet.AddObjectToSet(other, "Other")
        ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        other.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        ship.TurnTowardLocation(TGPoint3(100.0, 0.0, 0.0))
        nm.reset()
        calls = []
        for name in ("TurnDirectionsToDirections", "TurnTowardLocation"):
            monkeypatch.setattr(
                ShipClass, name,
                lambda self, *a, _n=name: calls.append((_n, self.GetName())))
        for _ in range(3):
            native_motion.tick_all_ship_motion(DT)
        assert calls == []
        counts = nm.counts()
        assert counts["native_calls"] == 3, counts
        assert not any(counts["motion_refusals"].values()), counts
        assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True
    finally:
        App.g_kSetManager._sets.clear()
        App.g_kSetManager._sets.update(saved)


def test_a_turn_goal_without_a_setpoint_is_flown():
    """`steering` needs a setpoint: with it cleared the goal cannot own it,
    and the row is the kernel's."""
    ship, _ies = _ship()
    ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.TurnTowardLocation(TGPoint3(100.0, 0.0, 0.0))
    ship_members.put(ship, _target_angular_velocity_setpoint=None)
    _differential([ship], ticks=3)


def test_odd_acceleration_and_motion_vel_are_normalised_or_refused():
    """Owned since Stage 3c: `_acceleration` / `_motion_vel` take None or a
    tuple or list of ints and floats, stored as a float tuple (so no
    unrepresentable value reaches the row: the kernel flies it), and refuse
    anything else with TypeError, changing nothing."""
    for odd in ((1, 2, 3), [0.0, 0.0, 0.0]):
        ship, _ies = _ship()
        ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        ship_members.put(ship, _acceleration=odd)
        assert ship_members.get(ship, '_acceleration') == tuple(float(v) for v in odd)
        assert len(_h.combat_dump(_slot(ship))["_acceleration"]) == 3
        _differential([ship], ticks=2)
    ship, _ies = _ship()
    ship.SetSpeed(3.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship_members.put(ship, _motion_vel=(1, 2, 3, 4))
    assert ship_members.get(ship, '_motion_vel') == (1.0, 2.0, 3.0, 4.0)
    _differential([ship], ticks=2)
    for bad in ((1.0, 2.0), ("1", 2.0, 3.0), 7):
        with pytest.raises(TypeError):
            ship_members.put(ship, _acceleration=bad)
    with pytest.raises(TypeError):
        ship_members.put(ship, _motion_vel=(1.0, 2.0, 3.0))
    assert handle_of(ship) is not None


# ── Every pod out: inertial drift ────────────────────────────────────────────

def test_total_loss_snapshot_then_hold():
    ship, ies = _ship()
    ship.SetSpeed(3.0, TGPoint3(0.2, 1.0, 0.1), MODEL)
    ship_members.put(ship, _current_speed=3.0)
    ship_members.put(ship, _current_angular_velocity=TGPoint3(0.01, 0.02, -0.03))
    _kill_pods(ies)
    assert ship_members.get(ship, '_drift_velocity') is None
    log = _differential([ship], ticks=3)
    # The snapshot is taken on the first tick, then held; the velocity is
    # it and the acceleration zero throughout.
    drifts = [tick[0]["_drift_velocity"] for tick in log]
    assert drifts[0] is not None and drifts == [drifts[0]] * 3
    assert all(tick[0]["_velocity"] == drifts[0] for tick in log)
    assert all(tick[0]["_acceleration"] == (_hx(0.0),) * 3 for tick in log)
    assert isinstance(ship_members.get(ship, '_drift_velocity'), TGPoint3)


def test_total_loss_with_no_speed_setpoint_drifts_world_y():
    ship, ies = _ship()
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.1))
    assert ship_members.get(ship, "_speed_setpoint") is None
    ship_members.put(ship, _current_speed=2.5)
    _kill_pods(ies)
    _differential([ship], ticks=2)
    d = ship_members.get(ship, '_drift_velocity')
    assert (d.x, d.y, d.z) == (0.0, 2.5, 0.0)


def test_repair_reseeds_speed_from_drift_length():
    ship, _ies = _ship()
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship_members.put(ship, _drift_velocity=TGPoint3(1.0, 2.0, 2.0))      # length 3
    log = _differential([ship], ticks=2)
    # The first tick clears the snapshot and re-seeds the speed from its
    # length (3), then the law ramps it toward 5.
    assert log[0][0]["_drift_velocity"] is None
    assert 3.0 < ship_members.get(ship, "_current_speed") <= 5.0
    assert ship_members.get(ship, '_drift_velocity') is None


# ── No real limits: the FALLBACK_MAX_ACCEL snap ──────────────────────────────

def test_fallback_limits_bare_ship():
    # ShipClass_Create attaches an empty impulse engine (authored limits
    # 0, no pods); a ShipClass built bare has none at all.
    ship = ShipClass()
    assert ship.GetImpulseEngineSubsystem() is None
    _rotate(ship)
    ship.SetSpeed(7.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.5, 0.0, -0.25))
    _differential([ship], ticks=3)
    assert ship_members.get(ship, "_current_speed") == 7.0
    cav = ship_members.get(ship, '_current_angular_velocity')
    assert (cav.x, cav.y, cav.z) == (0.5, 0.0, -0.25)


def test_fallback_limits_zero_authored():
    # Every authored limit 0: no real limits at all.
    ship, _ies = _ship(max_speed=0.0, accel=0.0, ang=0.0, ang_accel=0.0)
    ship.SetSpeed(7.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.5, 0.0, -0.25))
    _differential([ship], ticks=3)
    assert ship_members.get(ship, "_current_speed") == 7.0
    # Real speed and rate caps, but accelerations 0: each falls back to
    # FALLBACK_MAX_ACCEL.
    ship2, _ies2 = _ship("Ship2", accel=0.0, ang_accel=0.0)
    ship2.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship2.SetTargetAngularVelocityDirect(TGPoint3(0.5, 0.0, -0.25))
    _differential([ship2], ticks=3)
    assert ship_members.get(ship2, '_current_angular_velocity').x == 0.31


# ── No setpoints ─────────────────────────────────────────────────────────────

def test_setpointless_drift_model_and_world_spin():
    for space in (MODEL, WORLD):
        ship = App.ShipClass_Create("Drifter%d" % space)
        _rotate(ship)
        ship.SetVelocity(TGPoint3(1.0, 2.0, -3.0))
        ship.SetAngularVelocity(TGPoint3(0.1, 0.2, 0.3), space)
        before = _state(ship)
        log = _differential([ship], ticks=5)
        # drift.step sets no attribute: only the zero acceleration (the
        # mirror's was None), the pose moving.
        for tick in log:
            assert {k: v for k, v in tick[0].items()
                    if k not in ("pos", "rot", "_acceleration")} == \
                {k: v for k, v in before.items()
                 if k not in ("pos", "rot", "_acceleration")}
            assert tick[0]["_acceleration"] == (_hx(0.0),) * 3
        assert before["_acceleration"] is None
        assert _moved(before, ship) == (True, True)


def test_setpointless_player_is_untouched():
    g = Game()
    _set_current_game(g)
    player = App.ShipClass_Create("Player")
    App.Game_SetCurrentPlayer(player)
    assert App.Game_GetCurrentPlayer() is player
    player.SetVelocity(TGPoint3(0.0, 10.0, 0.0))
    player.SetAngularVelocity(TGPoint3(0.0, 0.0, 1.0), WORLD)
    before = _state(player)
    log = _differential([player], ticks=2, player=player)
    # Its helm owns the acceleration: nothing written, not even zeros.
    assert log == [[before]] * 2
    assert _state(player) == before
    assert ship_members.get(player, '_acceleration') is None


# ── Rows the kernel passes over ──────────────────────────────────────────────

def test_immobile_skips():
    a, _ = _ship("Static")
    a.SetStatic(1)
    b, _ = _ship("Stationary")
    b.SetStationary(1)
    for s in (a, b):
        s.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        s.SetTargetAngularVelocityDirect(TGPoint3(0.1, 0.0, 0.0))
        s.SetVelocity(TGPoint3(1.0, 0.0, 0.0))
    before = [_motion(a), _motion(b)]
    _differential([a, b], ticks=2)
    assert [_motion(a), _motion(b)] == before
    assert ship_members.get(a, '_acceleration') == ship_members.get(b, '_acceleration') == (0.0, 0.0, 0.0)


def test_arriving_skips():
    ship, _ = _ship("Arriver")
    wes = WarpEngineSubsystem("Warp")
    ship.SetWarpEngineSubsystem(wes)
    _sm.put(wes, _dewarp_drive=(0.0,) * 6 + (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
            + (0.0,))                               # the slide is under way
    nc.push_arriving(ship)
    assert _h.combat_dump(_slot(ship))["arriving"] == 1
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    before = _motion(ship)
    _differential([ship], ticks=2)
    assert _motion(ship) == before
    assert ship_members.get(ship, '_acceleration') == (0.0, 0.0, 0.0)


# ── Odd values ───────────────────────────────────────────────────────────────

def test_nan_setpoint_takes_pythons_branch():
    """Review Focus 4: a NaN commanded speed, direction component or
    angular setpoint takes the branch Python's comparisons take (a NaN
    compares False everywhere) and gives the same bits."""
    cases = (
        lambda s: s.SetSpeed(NAN, TGPoint3(0.0, 1.0, 0.0), MODEL),
        lambda s: s.SetSpeed(2.0, TGPoint3(NAN, 1.0, 0.0), MODEL),
        lambda s: s.SetSpeed(2.0, TGPoint3(0.0, NAN, 0.0), WORLD),
        lambda s: s.SetTargetAngularVelocityDirect(TGPoint3(NAN, 0.1, 0.0)),
        lambda s: ship_members.put(s, _current_speed=NAN),
    )
    for i, case in enumerate(cases):
        ship, _ = _ship("Nan%d" % i)
        ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.05))
        case(ship)
        _differential([ship], ticks=3)


def test_rows_python_raises_on_are_refused_untouched():
    """Review Focus 4: math.cos(inf) raises ValueError (an infinite spin
    angle), and a spin whose squares underflow divides by a zero rate
    (ZeroDivisionError). The kernel refuses each such row (FallBack) with
    nothing written (spec section 8 item 1), where Python raises."""
    # A ship with no angular limits keeps the per-axis ramp, so an infinite
    # rate stays infinite (under the law's vector step it becomes a NaN).
    spinner = ShipClass()
    spinner.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship_members.put(spinner, _current_angular_velocity=TGPoint3(float("inf"), 0.0, 0.0))
    drifter = App.ShipClass_Create("Tiny")
    drifter.SetAngularVelocity(TGPoint3(1e-200, 0.0, 0.0), WORLD)
    for ship, exc in ((spinner, ValueError), (drifter, ZeroDivisionError)):
        before = _state(ship)
        row = _row_dump(ship)
        assert _native([ship]) == (nm.DONE, 1, [(0, "FallBack")])
        assert _state(ship) == before
        assert _row_dump(ship) == row
        with pytest.raises(exc):
            oracle_motion._step_ship_motion(ship, DT)


def _dropped_impulse_ref(ship):
    """The ship's impulse engine row-less (via forget_rows: native App layer
    Stage 3e Task 6), so its slot reads -2: kernel M's DroppedRef refusal.
    (T20 slice 20-G5b: the refused row these tests used, an unrepresentable
    body rate, was made only by the deleted generic combat_set_fv; no writer
    makes one, so test_unrepresentable_angular_velocity_is_refused_and_
    writes_nothing is retired: the branch is unreachable.)"""
    from tests.helpers.rowless import forget_row
    forget_row(ship.GetImpulseEngineSubsystem())
    assert _h.combat_dump(_slot(ship))["_impulse_engine_subsystem"] == \
        nc.REF_UNREPRESENTABLE


def test_warp_row_stops_and_resume_past_warp_runs_it(monkeypatch):
    ship, _ = _ship("Warper")
    ship.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.05))
    _h.warp_start_flight(ship, _h.warp_make_heading_flight((0.0, 1.0, 0.0),
                                                           0.0, {}))
    assert _h.combat_dump(_slot(ship))["_insystem_warp_transit"] == 1
    before = _state(ship)
    assert _native([ship]) == (nm.WARP_ROW, 0, [])
    assert _state(ship) == before
    # Resumed past the warp check (the flight step returned False: an AI
    # flight holding for its parts): the rest of the row is the ordinary
    # step.
    _differential([ship], ticks=3, resume=True,
                  python=oracle_motion._step_after_warp)
    assert _moved(before, ship)[0]
    # resume_past_warp covers only the row it resumes at.
    other, _ = _ship("Warper2")
    other.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _h.warp_start_flight(other, _h.warp_make_heading_flight((0.0, 1.0, 0.0),
                                                            0.0, {}))
    before = _state(ship)
    before_other = _state(other)
    assert _native([ship, other], resume=True) == (nm.WARP_ROW, 1,
                                                   [])
    assert _state(ship) != before               # committed
    assert _state(other) == before_other


def test_a_refused_row_is_passed_over_and_the_walk_goes_on():
    """A refusal stops nothing: the rows before and after it are the
    kernel's, each equal to Python's; the refused row is untouched."""
    a, _ = _ship("A")
    b, _ = _ship("B")
    c, _ = _ship("C")
    for s in (a, b, c):
        s.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
        s.SetTargetAngularVelocityDirect(TGPoint3(0.0, 0.0, 0.05))
    _dropped_impulse_ref(b)
    snap_a, snap_c = _Snap(a), _Snap(c)
    row_b = _row_dump(b)
    assert _native([a, b, c]) == (nm.DONE, 3,
                                  [(1, "DroppedRef")])
    got = [_state(a), _state(c)]
    assert got[0] != snap_a.state and got[1] != snap_c.state  # committed
    assert _row_dump(b) == row_b
    want = None
    if bv.recording("motion_kernel"):
        snap_a.restore()
        snap_c.restore()
        oracle_motion._step_ship_motion(a, DT)
        oracle_motion._step_ship_motion(c, DT)
        want = [_state(a), _state(c)]
    bv.answers("motion_kernel", bv.case_name(), got, want)


def test_a_no_row_ship_is_refused_and_the_walk_goes_on():
    """A row-less ship (handle -1) is a refusal (NoRow; native App layer
    Stage 3e Task 6, before it stopped the walk for Python): the rows
    before and after it are committed, and the walk is done."""
    a, _ = _ship("A")
    c, _ = _ship("C")
    for s in (a, c):
        s.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    snap_a, before_c = _Snap(a), _state(c)
    stop, at, refused = _h.combat_motion_step_rows(
        [_slot(a), -1, _slot(c)], -1, DT, 0, False)
    assert (stop, at, [(i, nm.REASONS[r]) for i, r in refused]) == (
        nm.DONE, 3, [(1, "NoRow")])
    assert _state(a) != snap_a.state
    assert _state(c) != before_c


def test_handles_out_of_range_begin_raises():
    ship, _ = _ship()
    with pytest.raises(ValueError):
        _h.combat_motion_step_rows([_slot(ship)], -1, DT, 2, False)


def test_constants():
    assert (nm.DONE, nm.WARP_ROW) == (0, 1)
    assert not hasattr(nm, "PYTHON_ROW")        # Stage 3e Task 6
    # TurnGoal is gone since Stage 7c (no row holds a goal the kernel
    # cannot steer; spec 2026-11-18 stage 7c §10.4).
    assert nm.REASONS == ("None", "NoRow", "DroppedRef", "Unrepresentable",
                          "FallBack", "BadTransform")


def test_compute_runs_with_the_gil_released_and_is_timed_as_kernel_m():
    """The binding's one released_compute (its source is guarded by
    test_native_k1_holds_gil.py): the probe sees the call at the Motion
    site (index 5) with the GIL released, and the compute timer counts it
    as kernel 5."""
    ship, _ = _ship()
    ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    _h.combat_compute_take(5)
    _h.combat_gil_probe_arm(True)
    try:
        _native([ship])
    finally:
        _h.combat_gil_probe_arm(False)
    got = _h.combat_gil_probe_take()
    # Index 6 is the subsystem stage's walk (Stage 3d Task 5), 7-14 the
    # Stage 11+12 sites (host_bindings.cc ComputeSite): not run.
    assert got["calls"] == [0, 0, 0, 0, 0, 1] + [0] * 9, got
    assert got["released"] == got["calls"], got
    assert _h.combat_compute_take(5)[1] == 1


def test_the_new_writer_doors_refuse_during_a_released_compute():
    """THE COMPUTE TRIPWIRE on T20 slice 20-G5b's two writer doors
    (TEST-ONLY test_set_row_put, the SDK fire routes' combat_k1_clear_depleted;
    fix round 1, review Y m-1, its probe P3) and T20 slice 20-J's
    (combat_coll_reset_refusals, the collision refusal counters' reset): a
    released kernel M compute held open, another thread named the main
    thread calls each door, which refuses "while a released compute",
    nothing written."""
    import threading
    import time
    from engine.appc.weapon_subsystems import PhaserBank
    from tests.helpers import collision_refusal_scene
    collision_refusal_scene.refuse(pair_frames=1, snapshot_frames=1)
    refusals = _h.combat_coll_refusals()
    assert refusals[0] == 1 and refusals[1]
    ship, _ = _ship()
    ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    s = App.SetClass_Create()
    bank = PhaserBank("Latched")
    _sm.put(bank, _depleted=True)
    row_before = _h.combat_dump(handle_of(s))
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        main_thread.restore()
        _h.test_set_main_ident(threading.get_ident())
        try:
            for name, call in (
                    ("test_set_row_put",
                     lambda: _h.test_set_row_put(s, set_in_manager=1)),
                    ("combat_k1_clear_depleted",
                     lambda: _h.combat_k1_clear_depleted(handle_of(bank))),
                    ("combat_coll_reset_refusals",
                     lambda: _h.combat_coll_reset_refusals())):
                try:
                    call()
                    out[name] = None
                except RuntimeError as e:
                    out[name] = str(e)
        finally:
            _h.test_set_main_ident(None)
        _h.combat_gil_probe_step()

    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        _native([ship])
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_compute_take(5)
    assert out.get("depth", 0) >= 1, out
    for door in ("test_set_row_put", "combat_k1_clear_depleted",
                 "combat_coll_reset_refusals"):
        msg = out.get(door) or ""
        assert door in msg and "while a released compute" in msg, (door, out)
    assert _h.combat_dump(handle_of(s)) == row_before
    assert _h.combat_dump(handle_of(bank))["_depleted"] == 1
    assert _h.combat_coll_refusals() == refusals


def test_store_doors_refuse_and_an_effect_post_lands_during_a_compute():
    """THE COMPUTE TRIPWIRE on the transform store's alloc, free and set
    doors (native App layer Stage 11+12 Task A1, spec 2026-11-20 §4.2 A1):
    kernel M reads and writes the store with the GIL released, so another
    thread's call meanwhile is refused (RuntimeError naming the door) and
    changes nothing. The probe holds the compute; the thread holds the GIL
    and is in no NoPythonScope (the scope is the computing thread's), so no
    Debug guard fires on it.

    Since Task A2 (store_offmain.h) a store door called off
    the main thread never reaches the store (the writes and the
    free queue for the drain; test_store_offmain.py), so the tripwire guards
    the doors' MAIN-thread halves: the thread here is named the main thread
    (tests/helpers/main_thread.py) for its calls, so they take those halves.

    The effect queue's object append is NOT refused (Track A+B fix round 1,
    ruling AB-1, overruling A1's tripwire there): no released compute reads
    the queue's entries, so another thread's post during a compute is
    accepted, as it was before A1 (GIL-serialised), and lands in order:
    after the main thread's earlier post, before anything appended after
    the compute."""
    import sys
    import threading
    import time

    ship, _ = _ship()
    ship.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    xi, xg = _h.transform_alloc()
    _h.transform_set_position(xi, xg, 1.0, 2.0, 3.0)
    before, sentinel, after = object(), object(), object()
    refs = sys.getrefcount(sentinel)
    kind = _h.combat_effect_kinds()["FIRE_SOUND"]
    _h.combat_effect_take()
    _h.combat_effect_post(kind, before)
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        main_thread.set_ident(threading.get_ident())
        try:
            _calls()
        finally:
            main_thread.set_ident(None)
        _h.combat_gil_probe_step()

    def _calls():
        for name, call in (
                ("transform_alloc", _h.transform_alloc),
                ("transform_free", lambda: _h.transform_free(xi, xg)),
                ("transform_set_position",
                 lambda: _h.transform_set_position(xi, xg, 7.0, 8.0, 9.0)),
                ("transform_set_rotation",
                 lambda: _h.transform_set_rotation(
                     xi, xg, (0.0, 1.0, 0.0, 1.0, 0.0, 0.0,
                              0.0, 0.0, 1.0))),
                ("EffectQueue::append_objects",
                 lambda: _h.combat_effect_post(kind, sentinel))):
            try:
                call()
                out[name] = None
            except RuntimeError as e:
                out[name] = str(e)

    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        _native([ship])
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_compute_take(5)
    assert out.get("depth", 0) >= 1, out
    for door in ("transform_alloc", "transform_free",
                 "transform_set_position", "transform_set_rotation"):
        msg = out.get(door) or ""
        assert door in msg and "while a released compute" in msg, (door, out)
    # The post was accepted, and holds its reference until taken.
    assert out.get("EffectQueue::append_objects", "missing") is None, out
    assert sys.getrefcount(sentinel) == refs + 1
    _h.combat_effect_post(kind, after)
    posted = [e[2][0] for e in _h.combat_effect_take()
              if e[0] == kind and e[2] and e[2][0] in (before, sentinel,
                                                       after)]
    assert posted == [before, sentinel, after], posted
    del posted                      # the take handed the queue's ref over
    assert sys.getrefcount(sentinel) == refs
    # The store unchanged, and its doors work again once the compute is over.
    assert _h.combat_compute_depth() == 0
    assert tuple(_h.transform_get_position(xi, xg)) == (1.0, 2.0, 3.0)
    assert _h.transform_offmain_pending() == 0
    _h.transform_set_position(xi, xg, 4.0, 5.0, 6.0)
    assert tuple(_h.transform_get_position(xi, xg)) == (4.0, 5.0, 6.0)
    _h.transform_free(xi, xg)


# ── Review fix round 1 ───────────────────────────────────────────────────────

def test_tuple_velocity_is_refused():
    """`_velocity` is owned since Stage 3c: a tuple raises TypeError at the
    setter (the row keeps its TGPoint3). (Its state-2 half, a drifter whose
    row velocity is unrepresentable, went with the generic row writer that
    made it, T20 slice 20-G5b: no writer makes state 2, so kernel M's
    refusal of one is unreachable.)"""
    drifter = App.ShipClass_Create("TupleV")
    with pytest.raises(AttributeError):     # the setter's point reads
        drifter.SetVelocity((1.0, 2.0, 3.0))
    assert _h.combat_dump(_slot(drifter))["_velocity_state"] == 1


def test_large_angle_drift_differential():
    """Big per-tick angles about an axis on no coordinate axis, in both
    frames: every Rodrigues term (t*x*y, s*z, ...) carries its own bits.
    The small-rate tests cannot see an association change there."""
    for space in (MODEL, WORLD):
        for dt, w in ((0.7, (1.1, -0.6, 0.45)), (0.85, (-2.3, 1.7, 0.9)),
                      (0.9, (0.31, 2.6, -1.4))):
            ship = App.ShipClass_Create("Big%d" % space)
            _rotate(ship, 1.3, (0.6, -0.2, 0.77))
            ship.SetVelocity(TGPoint3(0.4, -0.3, 0.2))
            ship.SetAngularVelocity(TGPoint3(*w), space)
            _differential([ship], ticks=6, dt=dt)


def test_far_out_high_speed_powered_with_large_rates():
    ship, _ = _ship("Far", max_speed=60.0, accel=25.0, ang=2.5,
                    ang_accel=1.9)
    ship.SetTranslateXYZ(5012.375, -4987.25, 3001.0625)
    ship.SetSpeed(55.0, TGPoint3(0.31, 1.0, -0.47), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(2.2, -1.6, 2.4))
    before = _state(ship)
    _differential([ship], ticks=30, dt=0.25)
    assert _moved(before, ship) == (True, True)


def test_setpointless_drift_with_angular_space_absent():
    """No SetAngularVelocity ever ran, so `_angular_space` is absent:
    drift.step's getattr default (world space) and the row's default (1)
    agree."""
    ship = App.ShipClass_Create("NoSpace")
    _rotate(ship)
    obj_members.put(ship, _angular_velocity=TGPoint3(0.4, -0.2, 0.9))
    ship.SetVelocity(TGPoint3(0.1, 0.0, -0.3))
    assert "_angular_space" not in ship.__dict__  # owned-guard: absent, never written
    assert _h.combat_dump(_slot(ship))["_angular_space"] == 1
    before = _state(ship)
    _differential([ship], ticks=4, dt=0.5)
    assert _moved(before, ship) == (True, True)


def test_twin_constants_equal_pythons():
    """motion_step.h's kFallbackMaxAccel / kBcImpulseTau are twins of
    the frozen law's FALLBACK_MAX_ACCEL / BC_IMPULSE_TAU: pinned by value."""
    fallback, tau = _h.combat_motion_constants()
    want = None
    if bv.recording("motion_kernel"):
        want = [_hx(ship_motion_oracle.FALLBACK_MAX_ACCEL),
                _hx(ship_motion_oracle.BC_IMPULSE_TAU)]
    bv.answers("motion_kernel", bv.case_name(), [_hx(fallback), _hx(tau)],
               want)
