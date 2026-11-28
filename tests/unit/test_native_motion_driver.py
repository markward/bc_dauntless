"""Kernel M drives the motion stage (native motion phase 2, Task 5; native
App layer Stage 3c, Task 6).

``native_motion.tick_all_ship_motion`` runs ``native_motion.step_all`` every
tick (there is no switch since Stage 3c): kernel M flies each set's ships in
segments, a warp row's in-system warp flight is flown natively inside the
same binding call (C runtime phase 2 Task 15: travel_native.h; the stop-and-
callout of spec 2026-11-21 section 10: its ET_IN_SYSTEM_WARP post runs its
SDK handlers there), and the kernel resumes at the next row, so every ship sees earlier ships moved and later ones not, exactly as
the Python loop does. A row the kernel cannot answer is a counted REFUSAL:
the ship does not move that tick (section 4.3); since native App layer
Stage 3e Task 6 so is a ROW-LESS ship (no_row) and one whose impulse engine
or pod has no row (dropped_ref). Each test that compares runs
one scene twice, fresh: native, and with the frozen oracle installed
(tests/helpers/oracle_motion.py: the stage all in Python), and compares
every state by ``float.hex()``.

Review Focus:
  1. (Appc contract) a subclass, instance attribute or patch of the motion
     surface is ignored: the kernel reads the engine's own state;
  3. an ET_IN_SYSTEM_WARP handler inside a warp row deletes a later ship,
     retargets one, or changes the player: later rows see it;
  4. odd values (an angular space of 0.5 or "0"; since Stage 7c a string
     or int speed and a frame "0" too) are refused at the setter, counted;
     a row-less ship (Stage 3e Task 6) is refused and holds still; the
     audit stays clean.
"""
from tests.helpers import ship_members
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pathlib

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import once_log
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import native_motion  # noqa: E402
from engine.appc.ship_iter import iter_non_rock_ships  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.objects import PhysicsObjectClass  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem,
)
from engine.core.game import _set_current_game  # noqa: E402
from engine.core.loop import TICK_DELTA  # noqa: E402
from tests.helpers import oracle_motion  # noqa: E402
from tests.helpers.attr_view import AttrView  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402

DT = 1.0 / 60.0
MODEL, WORLD = 0, 1
NO_ROW = {"no_row": 0, "dropped_ref": 0}


def _no_row(counts) -> dict:
    """The row-less refusals (Stage 3e Task 6), as NO_ROW's keys."""
    r = counts["motion_refusals"]
    return {k: r[k] for k in NO_ROW}


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


# ── The scenes ───────────────────────────────────────────────────────────────

def _set(name):
    pSet = App.SetClass_Create()
    pSet.SetName(name)
    App.g_kSetManager._sets[name] = pSet
    return pSet


def _rotate(ship, angle, axis):
    R = TGMatrix3()
    R.MakeRotation(angle, TGPoint3(*axis))
    ship.SetMatrixRotation(R)


def _engine(ship, ies_cls=ImpulseEngineSubsystem, pod_cls=ShipSubsystem,
            pods=3):
    ies = ies_cls("Impulse Engines")
    ship.SetImpulseEngineSubsystem(ies)
    _sm.put(ies, _max_condition=100.0)
    _sm.put(ies, _condition=100.0)
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    ies.TurnOn()
    for i in range(pods):
        pod = pod_cls("pod%d" % i)
        pod.SetMaxCondition(2600.0)
        ies.AddChildSubsystem(pod)
    return ies


def _ship(name, pSet, pos, cls=ShipClass, ies_cls=ImpulseEngineSubsystem,
          pod_cls=ShipSubsystem, engine=True):
    ship = cls()
    ship.SetName(name)
    if engine:
        _engine(ship, ies_cls, pod_cls)
    ship.SetTranslateXYZ(*pos)
    _rotate(ship, 0.4 + 0.1 * len(name), (0.267, 0.534, 0.801))
    pSet.AddObjectToSet(ship, name)
    return ship


def _fly(ship, speed=3.0, spin=(0.05, -0.1, 0.2)):
    ship.SetSpeed(speed, TGPoint3(0.2, 1.0, -0.1), MODEL)
    ship.SetTargetAngularVelocityDirect(TGPoint3(*spin))


def _drifting(ship):
    ship.SetVelocity(TGPoint3(0.5, -0.25, 0.125))
    ship.SetAngularVelocity(TGPoint3(0.1, 0.05, 0.2), MODEL)


def _hx(v):
    return float(v).hex()


def _vec(p):
    if p is None:
        return None
    if isinstance(p, TGPoint3):
        return (type(p.x).__name__, _hx(p.x), _hx(p.y), _hx(p.z))
    return repr(p)


def _state(ship):
    """The motion fields, read through their descriptors: kernel M's are
    owned by the row (Stage 3c) and live in no __dict__ while it has one."""
    a = AttrView(ship)
    p = ship.GetTranslate()
    speed = a.get("_current_speed")
    goal = a.get("_turn_goal")
    return (ship.GetName(), (_hx(p.x), _hx(p.y), _hx(p.z)),
            tuple(_hx(v) for v in ship.GetWorldRotation().as_tuple()),
            (type(speed).__name__, repr(speed)),
            _vec(a.get("_current_angular_velocity")),
            _vec(a.get("_velocity")),
            _vec(a.get("_drift_velocity")),
            _floats(a.get("_motion_vel")), _floats(a.get("_acceleration")),
            _vec(a.get("_target_angular_velocity_setpoint")),
            _vec(a.get("_target_angular_velocity_fraction")),
            None if goal is None else a.get("_turn_goal_owns_setpoint"))


def _floats(t):
    if t is None or type(t) is not tuple:
        return repr(t)
    return tuple(_hx(v) for v in t)


def _refusals(counts) -> dict:
    return {k: n for k, n in counts["motion_refusals"].items() if n}


def _run(build, ticks, oracle, beat=None, dt=DT):
    """Build a scene fresh, run `ticks` motion stages (kernel M, or the
    frozen oracle installed), and return (every tick's states of every ship
    built, the counts)."""
    with pytest.MonkeyPatch.context() as mp:
        if oracle:
            oracle_motion.install(mp)
        App.g_kSetManager._sets.clear()
        _set_current_game(None)
        ships = build()
        nm.reset()
        rows = []
        for t in range(ticks):
            if beat is not None:
                beat(t, ships)
            native_motion.tick_all_ship_motion(dt)
            rows.append([_state(s) for s in ships])
        return rows, nm.counts()


def _trace(rows):
    """A run's per-tick states as a vector trace."""
    trace = fv.Trace()
    trace.per_tick("states", rows)
    return trace


def _hold(native, python, case=None):
    """Hold the native run's states to the recorded oracle stage's (this
    test's case of tests/fixtures/motion_kernel_vectors.json.gz); `python`
    (the oracle arm's) only at record time."""
    bv.hold("motion_kernel", bv.case_name() if case is None else case,
            lambda: _trace(native),
            None if python is None else (lambda: _trace(python)),
            digested=True)


def _both(build, ticks=5, beat=None, dt=DT):
    """Run the scene with kernel M and hold its states to the recorded
    oracle stage's; recording, the oracle arm also runs (fresh) and must
    equal it tick by tick."""
    native, n_counts = _run(build, ticks, False, beat, dt)
    python = None
    if bv.recording("motion_kernel"):
        python, p_counts = _run(build, ticks, True, beat, dt)
        assert p_counts["native_calls"] == 0
        for t, (a, b) in enumerate(zip(native, python)):
            assert a == b, "tick %d" % t
    _hold(native, python)
    return n_counts


# ── Segments around a warp row ───────────────────────────────────────────────

#: The targets of the scenes' AI warps (setless ships: a target in no set
#: is compared by its raw position), kept alive for the flights.
_targets = []


def _warp(ship, ahead):
    """A real AI in-system warp (InSystemWarp) on `ship` at a setless target
    `ahead` GU along its nose, 10 GU standoff: `ahead` 13 arrives at the
    flight's first tick (its END post, ET_IN_SYSTEM_WARP False, inside the
    walk); a far one flies on."""
    f = ship.GetWorldRotation().GetCol(1)
    p = ship.GetWorldLocation()
    t = ShipClass()
    t.SetTranslateXYZ(p.x + f.x * ahead, p.y + f.y * ahead, p.z + f.z * ahead)
    _targets.append(t)
    assert ship.InSystemWarp(t, 10.0) == 1


def _warp_scene(ahead=13.0, flight=True):
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.02, -0.005))
    w = _ship("W", pSet, (0.3, -0.1, 0.05))
    c = _ship("C", pSet, (-0.02, 0.01, 0.03))
    for s in (a, w, c):
        _fly(s)
    if flight:
        _warp(w, ahead)
    return [a, w, c]


def _pose(ship):
    p = ship.GetTranslate()
    return (_hx(p.x), _hx(p.y), _hx(p.z))


def test_warp_row_sees_earlier_rows_moved_and_later_not(_warp_handler):
    """The flight's END post (its arrival at the first tick) runs its SDK
    handler inside the walk, at the warp row: the earlier row has moved,
    the later one not yet (the stop-and-callout keeps the post's place)."""
    seen = []

    def spy():
        ships = _scene[0]
        seen.append(("W", _pose(ships[0]), _pose(ships[2])))

    _handler_actions.append(spy)
    _scene = [None]
    starts = {}

    def build():
        ships = _warp_scene()
        _scene[0] = ships
        starts[len(starts)] = (_pose(ships[0]), _pose(ships[2]))
        return ships

    counts = _both(build, ticks=1)
    native_seen = seen[0]
    python_seen = None
    if bv.recording("motion_kernel"):
        assert seen[1] == native_seen
        python_seen = [seen[1]]
    bv.answers("motion_kernel", bv.case_name(), [native_seen], python_seen)
    name, a_pose, c_pose = native_seen
    assert name == "W"
    assert a_pose != starts[0][0]       # A, earlier: already moved
    assert c_pose == starts[0][1]       # C, later: not yet
    assert counts["motion_warp_rows"] == 1
    assert counts["native_calls"] == 2
    assert _no_row(counts) == NO_ROW


def test_warp_step_false_runs_the_row_natively_from_arriving(monkeypatch):
    """An "ai" flight holding for its parts (the flight step False): the
    row's impulse orders fly, natively -- the kernel resumes AT the row,
    past its warp check."""
    from tests.helpers import parts_time
    parts_time.knob(monkeypatch, lambda ship, state: 1.0 if state == "warp" else 0.0)
    built = []

    def build():
        built.append(_warp_scene(ahead=5000.0))
        return built[-1]
    counts = _both(build, ticks=6)
    assert counts["motion_warp_rows"] == 6
    assert counts["native_calls"] == 12
    assert _no_row(counts) == NO_ROW
    # W is still holding (1 s of parts > 6 ticks; the oracle arm's too,
    # recording): the knob is live, so the walk ran the hold, not a
    # warp-speed flight.
    assert len(built) == (2 if bv.recording("motion_kernel") else 1)
    for ships in built:
        assert _h.warp_flight_of(ships[1])._parts_hold == 1.0 + TICK_DELTA


# ── Review Focus 1: overrides and patches are ignored (Appc contract) ────────

_calls = []


class _ModShip(ShipClass):
    def SetVelocity(self, v):
        _calls.append("mod SetVelocity")
        ShipClass.SetVelocity(self, v)


class _ModEngine(ImpulseEngineSubsystem):
    def IsOn(self):
        _calls.append("mod IsOn")
        return ImpulseEngineSubsystem.IsOn(self)


class _ModPod(ShipSubsystem):
    def GetConditionPercentage(self):
        _calls.append("mod GetConditionPercentage")
        return ShipSubsystem.GetConditionPercentage(self)


def _surface_scene(cls=ShipClass, ies_cls=ImpulseEngineSubsystem,
                   pod_cls=ShipSubsystem):
    pSet = _set("S")
    ships = [_ship("Stock0", pSet, (0.01, 0.0, 0.0)),
             _ship("Odd", pSet, (0.0, 0.02, 0.0), cls=cls, ies_cls=ies_cls,
                   pod_cls=pod_cls),
             _ship("Stock1", pSet, (0.0, 0.0, 0.03))]
    for s in ships:
        _fly(s)
    return ships


def _wrap(owner, name, mp):
    orig = getattr(owner, name)

    def wrapper(*a, **kw):
        _calls.append(name)
        return orig(*a, **kw)
    mp.setattr(owner, name, wrapper)


def _odd(ships):
    return ships[1]


_OVERRIDES = {
    # (scene kwargs, patch(ships, mp) applied after the build)
    "mod_ship_subclass": (dict(cls=_ModShip), None),
    "mod_engine_subclass": (dict(ies_cls=_ModEngine), None),
    "mod_pod_subclass": (dict(pod_cls=_ModPod), None),
    "base_ShipClass_SetVelocity": (
        {}, lambda s, mp: _wrap(ShipClass, "SetVelocity", mp)),
    "base_PhysicsObjectClass_SetVelocity": (
        {}, lambda s, mp: _wrap(PhysicsObjectClass, "SetVelocity", mp)),
    "base_ShipClass_IsImmobile": (
        {}, lambda s, mp: _wrap(ShipClass, "IsImmobile", mp)),
    "base_engine_IsOn": (
        {}, lambda s, mp: _wrap(ImpulseEngineSubsystem, "IsOn", mp)),
    "base_pod_GetConditionPercentage": (
        {}, lambda s, mp: _wrap(ShipSubsystem, "GetConditionPercentage",
                                mp)),
    "instance_ship_SetVelocity": (
        {}, lambda s, mp: _wrap(_odd(s), "SetVelocity", mp)),
    "instance_ship_GetTranslate": (
        {}, lambda s, mp: _wrap(_odd(s), "GetTranslate", mp)),
    "instance_engine_IsOn": (
        {}, lambda s, mp: _wrap(_odd(s).GetImpulseEngineSubsystem(), "IsOn",
                                mp)),
}


@pytest.mark.parametrize("case", sorted(_OVERRIDES))
def test_overrides_and_patches_are_not_called(monkeypatch, case):
    """Review Focus 1, Appc contract (spec section 4.3): a subclass, a
    base-class or instance patch, or a patched module function of the motion
    surface was never seen by BC's engine. Kernel M never calls it, and the
    stage's result is the stock scene's, bit for bit; no row goes to
    Python."""
    kwargs, patch = _OVERRIDES[case]
    stock, _c = _run(_surface_scene, 4, False)
    with monkeypatch.context() as mp:
        App.g_kSetManager._sets.clear()
        ships = _surface_scene(**kwargs)
        if patch is not None:
            patch(ships, mp)
        nm.reset()
        rows, calls = [], []
        for _ in range(4):
            del _calls[:]
            native_motion.tick_all_ship_motion(DT)
            calls.extend(_calls)        # the stage's calls, not the reads
            rows.append([_state(s) for s in ships])
        counts = nm.counts()
    assert calls == []
    assert rows == stock
    assert counts["native_calls"] == 4, counts
    assert _no_row(counts) == NO_ROW, counts
    assert _refusals(counts) == {}, counts


# ── Review Focus 3: the roster changes mid-stage ─────────────────────────────

_handler_actions = []


def _on_in_system_warp(_dest, event):
    if event.GetBool():
        return
    for action in _handler_actions:
        action()


_HANDLER = __name__ + "._on_in_system_warp"


@pytest.fixture
def _warp_handler(monkeypatch):
    del _handler_actions[:]
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_IN_SYSTEM_WARP, App.g_kEventManager, _HANDLER)
    yield
    App.g_kEventManager.RemoveBroadcastHandler(
        App.ET_IN_SYSTEM_WARP, App.g_kEventManager, _HANDLER)
    del _handler_actions[:]


def test_handler_deletes_a_later_ship_mid_stage(_warp_handler):
    """The handler deletes a later ship of the same set (Python stepped its
    set's snapshot, so it still moves this tick), retargets another, and in
    a later set deletes one ship and creates one (Python takes that set's
    snapshot only when it gets there). The native stage does the same."""
    def build():
        s1, s2 = _set("S1"), _set("S2")
        a = _ship("A", s1, (0.01, 0.0, 0.0))
        w = _ship("W", s1, (0.0, 0.01, 0.0))
        l1 = _ship("L1", s1, (0.0, 0.0, 0.01))
        l2 = _ship("L2", s1, (0.02, 0.0, 0.0))
        m = _ship("M", s2, (0.0, 0.02, 0.0))
        n = _ship("N", s2, (0.0, 0.0, 0.02))
        for s in (a, w, l1, l2, m, n):
            _fly(s)
        _warp(w, 13.0)
        made = []

        def act():
            s1.DeleteObjectFromSet("L2")
            l1.SetSpeed(-4.0, TGPoint3(1.0, 0.0, 0.0), WORLD)
            s2.DeleteObjectFromSet("M")
            new = _ship("New", s2, (0.03, 0.0, 0.0))
            _fly(new, speed=2.0)
            made.append(new)
        del _handler_actions[:]
        _handler_actions.append(act)
        ships = [a, w, l1, l2, m, n]

        class _Roster(list):
            pass
        out = _Roster(ships)
        out.made = made
        return out

    def beat(t, ships):
        if t == 1:
            # The made ship, compared from the tick after it appeared.
            ships.extend(ships.made)

    counts = _both(build, ticks=4, beat=beat)
    assert counts["motion_warp_rows"] == 1
    assert _no_row(counts) == NO_ROW


def test_handler_changes_the_player_mid_stage(_warp_handler):
    """The handler makes a later setpoint-less ship the player: Python does
    not drift it this tick, and neither does the native stage (the player's
    handle is read before every kernel call)."""
    def build():
        pSet = _set("S")
        p0 = _ship("P0", pSet, (0.01, 0.0, 0.0))
        w = _ship("W", pSet, (0.0, 0.01, 0.0))
        d1 = _ship("D1", pSet, (0.0, 0.0, 0.01))
        d2 = _ship("D2", pSet, (0.02, 0.0, 0.0))
        for s in (p0, d1, d2):
            _drifting(s)
        _fly(w)
        _warp(w, 13.0)
        App.Game_SetCurrentPlayer(p0)
        del _handler_actions[:]
        _handler_actions.append(lambda: App.Game_SetCurrentPlayer(d1))
        return [p0, w, d1, d2]

    def beat(t, ships):
        assert App.Game_GetCurrentPlayer() is (ships[0] if t == 0
                                               else ships[2])

    counts = _both(build, ticks=3, beat=beat)
    assert counts["motion_warp_rows"] == 1
    assert counts["native_calls"] == 4
    assert _no_row(counts) == NO_ROW


def test_handler_reclassifies_a_later_ship_mid_stage(_warp_handler):
    """The handler turns a later ship of the same set into a rock: Python's
    re-scan of the set's tail leaves it out from that row on, and so does
    the native walk (Stage 3c Task 7: the set index's rock flag, pushed by
    the rock flag's writer, read again when the tail is re-scanned)."""

    def build():
        pSet = _set("S")
        a = _ship("A", pSet, (0.01, 0.0, 0.0))
        w = _ship("W", pSet, (0.0, 0.01, 0.0))
        l1 = _ship("L1", pSet, (0.0, 0.0, 0.01))
        l2 = _ship("L2", pSet, (0.02, 0.0, 0.0))
        for s in (a, w, l1, l2):
            _fly(s)
        _warp(w, 13.0)

        def act():
            _h._test_set_rock(l1, True)
        del _handler_actions[:]
        _handler_actions.append(act)
        return [a, w, l1, l2]

    counts = _both(build, ticks=3)
    assert counts["motion_warp_rows"] == 1
    assert counts["native_calls"] == 4
    assert _no_row(counts) == NO_ROW


# ── Review Focus 4: odd values are refused ───────────────────────────────────

def _odd_scene(write):
    def build():
        pSet = _set("S")
        ships = [_ship("Before", pSet, (0.01, 0.0, 0.0)),
                 _ship("Odd", pSet, (0.0, 0.01, 0.0)),
                 _ship("After", pSet, (0.0, 0.0, 0.01))]
        for s in ships:
            _fly(s)
        write(ships[1])
        return ships
    return build


# The `_ODD` cases (a str frame, an int or bool speed, an int speed on a bare
# ship) and test_odd_values_are_refused are gone since Stage 7c Task 2 (spec
# 2026-11-18 stage 7c §10.4): the speed setpoint is owned and its setter
# refuses those values, so no row can hold one for kernel M to refuse. They
# moved to setter-refusal tests in tests/unit/test_stage7c_control_fields.py.


# The odd-`_angular_space` setter test is retired with its descriptor (C
# runtime phase 2 Task 8): the frame is a member of the native record, set
# by SetAngularVelocity's int(space) (objects_native.h).


def test_odd_value_encodings():
    """What the mirror holds: `_angular_space` is the exact int written
    through SetAngularVelocity's int(space) (the native record's since C
    runtime phase 2 Task 8; a bool or an integral float as its int).
    (The speed setpoint half is gone since Stage 7c Task 2: its setter
    refuses an odd value, tests/unit/test_stage7c_control_fields.py.) The
    audit agrees."""
    pSet = _set("S")
    ship = _ship("Enc", pSet, (0.0, 0.0, 0.0))

    def dump():
        return _h.combat_dump(handle_of(ship))

    spin = TGPoint3(0.0, 0.0, 0.0)
    for value, held in ((0, 0), (1, 1), (False, 0), (True, 1), (5, 5),
                        (-3, -3), (2 ** 62, 2 ** 62), (0.0, 0), (7.0, 7)):
        PhysicsObjectClass.SetAngularVelocity(ship, spin, value)
        assert dump()["_angular_space"] == held, value
        assert obj_members.get(ship, "_angular_space") == held and \
            type(obj_members.get(ship, "_angular_space")) is int, value


def test_nan_speed_flies_natively_with_pythons_bits():
    def build():
        pSet = _set("S")
        ship = _ship("Nan", pSet, (0.01, 0.0, 0.0))
        ship.SetSpeed(float("nan"), TGPoint3(0.0, 1.0, 0.0), MODEL)
        ship.SetTargetAngularVelocityDirect(TGPoint3(float("nan"), 0.1, 0.0))
        return [ship]
    counts = _both(build, ticks=4)
    assert _no_row(counts) == NO_ROW
    assert _refusals(counts) == {}


# ── The oracle, the audit ────────────────────────────────────────────────────

def _mixed_scene():
    pSet = _set("S")
    ships = []
    for i, pos in enumerate(((0.01, 0.02, 0.0), (3000.0, -2000.0, 15.0),
                             (0.0, -0.03, 0.01), (-4500.0, 10.0, 800.0))):
        s = _ship("M%d" % i, pSet, pos)
        _fly(s, speed=2.0 + i, spin=(0.3 * i, -0.2, 0.1))
        ships.append(s)
    d = _ship("Drift", pSet, (0.0, 0.0, 0.02))
    _drifting(d)
    ships.append(d)
    return ships


def test_the_oracle_runs_the_stage_in_python(monkeypatch):
    """oracle_motion.install: kernel M is never called, and the oracle's
    stage equals kernel M's, bit for bit, on the mixed scene (30 ticks)."""
    calls = []
    real = _h.combat_motion_step

    def spy(*a, **kw):
        calls.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(_h, "combat_motion_step", spy)
    python = None
    if bv.recording("motion_kernel"):
        python, counts = _run(_mixed_scene, 30, True)
        assert not calls
        assert counts["native_calls"] == 0
    native, _n = _run(_mixed_scene, 30, False)
    assert len(calls) == 30
    _hold(native, python)


def test_native_motion_flies_combat_stress(monkeypatch, tmp_path):
    """120 GameLoop ticks of combat_stress: the kernel flew the stage,
    nothing went to Python and nothing was refused."""
    from tests.helpers import bc_assets, headless_mission
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "8")
    nc.reset()
    App.g_kTimerManager._time = 0.0
    import random
    random.seed(0)
    headless_mission.load("engine.dev_missions.combat_stress")
    from engine import host_loop
    from engine.core import step_memo
    from engine.core.loop import GameLoop
    host_loop._reset_sensor_state()
    step_memo.forget()
    loop = GameLoop()
    for _ in range(120):
        loop.tick()
    counts = nm.counts()
    assert counts["native_calls"] >= 120, counts
    assert _no_row(counts) == NO_ROW, counts
    assert _refusals(counts) == {}, counts


# ── A raise out of the kernel ────────────────────────────────────────────────

def test_a_compute_raise_propagates_and_runs_nothing_more(_warp_handler):
    """A raise out of the kernel that is not its stop (the GIL probe's throw
    stands in for a bad_alloc) propagates: the rows the kernel committed
    stay committed (the rows own their fields), nothing more runs this tick,
    and the next tick flies on; the mirror audits clean. The throw is armed
    by the handler of W's END post (its arrival on the second tick), so it
    lands on the kernel call after W's warp row."""
    ships = _warp_scene(ahead=20.0)     # arrives on the second tick
    nm.reset()
    native_motion.tick_all_ship_motion(DT)
    before = [_state(s) for s in ships]
    _handler_actions.append(
        lambda: _h.combat_gil_probe_arm(True, throw_site=5))
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            native_motion.tick_all_ship_motion(DT)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        del _handler_actions[:]
    after = [_state(s) for s in ships]
    assert after[0] != before[0]        # A: flown in the first segment
    assert after[1] != before[1]        # W: its warp row flew (and arrived)
    assert after[2] == before[2]        # C: never run, natively or not
    native_motion.tick_all_ship_motion(DT)
    assert [_state(s) for s in ships][2] != before[2]


def test_kernel_time_is_recorded_as_motion_kernel_under_gl_motion():
    """The compute timer's kernel M (combat_compute_take(5)) is reported to
    the frame profiler as `motion.kernel`, a child of `gl.motion`, its calls
    the stage's kernel calls; the accumulator is empty after the stage."""
    from engine.core import frame_profiler as fp
    ships = _warp_scene(flight=False)
    nm.reset()
    fp.set_enabled(True, native=False)
    try:
        for _ in range(3):
            fp.begin_frame()
            fp.mark("sim")
            with fp.scope("gl.motion"):
                native_motion.tick_all_ship_motion(DT)
            fp.end_frame()
            assert fp.calls().get("motion.kernel") == 1, fp.calls()
            assert fp.parents()["motion.kernel"] == "gl.motion"
            assert _h.combat_compute_take(5) == (0.0, 0)
    finally:
        fp.set_enabled(False, native=False)
        fp.reset()
    assert nm.counts()["native_calls"] == 3


def _roster_scene():
    """Three sets whose ``_sets`` order is not the order the set index first
    saw them; a ship under two identifiers of one set and in a second set; a
    rock made before its set held it, a ship reclassified to a rock while
    held; a member that is not a ship."""
    from engine.rocks.rock import RockClass_Create
    s3 = _set("S3")                     # first in _sets, filled last
    s1, s2 = _set("S1"), _set("S2")
    a = _ship("A", s1, (0.0, 0.0, 0.0))
    b = _ship("B", s2, (1.0, 0.0, 0.0))
    rock = RockClass_Create(1.0, name="Rock")
    s1.AddObjectToSet(rock, "Rock")
    c = _ship("C", s1, (2.0, 0.0, 0.0))
    s1.AddObjectToSet(a, "A2")           # A under two identifiers
    s3.AddObjectToSet(b, "B3")           # B in a second set
    thing = PhysicsObjectClass()
    s3.AddObjectToSet(thing, "Thing")
    d = _ship("D", s3, (3.0, 0.0, 0.0))
    turned = _ship("Turned", s2, (4.0, 0.0, 0.0))
    _h._test_set_rock(turned, True)
    # S1 popped and re-added: last in _sets; S2 overwritten: keeps its slot.
    App.g_kSetManager._sets.pop("S1")
    App.g_kSetManager._sets["S1"] = s1
    App.g_kSetManager._sets["S2"] = s2
    return a, b, c, d, rock, turned


def _carried(obj):
    h = handle_of(obj)
    return -1 if h is None else h


def test_roster_matches_python_order():
    """The native rosters (combat_roster) are iter_ships' and
    iter_non_rock_ships' own: g_kSetManager._sets order, then each set's
    _objects slot order with multiplicity, rocks and non-ships left out by
    the set index's per-object flags (spec 2026-11-14 section 4.5), each
    row's handle the one its native base carries."""
    from engine.appc.ship_iter import iter_ships
    a, b, c, d, rock, turned = _roster_scene()
    want = list(iter_non_rock_ships())
    assert want == [b, d, b, a, c, a]   # S3, S2, S1: the scene is what it says
    got = _h.combat_roster("non_rock_ships")
    assert [o for o, _h_ in got] == want
    assert [h for _o, h in got] == [_carried(o) for o in want]
    every = list(iter_ships())
    assert rock in every and turned in every
    got = _h.combat_roster("ships")
    assert [o for o, _h_ in got] == every
    assert [h for _o, h in got] == [_carried(o) for o in every]


def test_motion_walk_follows_the_native_roster(monkeypatch):
    """The motion stage's rows are the non-rock roster's, in its order:
    every ship of the roster scene stepped (a ship listed twice, twice),
    the rocks never, bit-equal to the oracle's stage."""
    def build():
        ships = list(_roster_scene()[:4])
        for i, s in enumerate(ships):
            _fly(s, speed=1.0 + i, spin=(0.1 * i, -0.2, 0.05))
        return ships

    counts = _both(build, ticks=3)
    assert counts["native_calls"] == 9, counts       # one per set, per tick


def test_stage_rows_split_the_driver_cost():
    """gl.motion's children name where the driver's time goes: the binding
    (motion.step: the native roster walk and the kernel calls), the
    kernel's compute, the tractor step and the publish. The Python prep walk
    (motion.prep) is gone with the Python roster (Stage 3c, Task 7)."""
    from engine.core import frame_profiler as fp
    _warp_scene(flight=False)
    nm.reset()
    fp.set_enabled(True, native=False)
    try:
        fp.begin_frame()
        fp.mark("sim")
        with fp.scope("gl.motion"):
            native_motion.tick_all_ship_motion(DT)
        fp.end_frame()
        parents = fp.parents()
    finally:
        fp.set_enabled(False, native=False)
        fp.reset()
    for row in ("motion.step", "motion.kernel", "motion.tractors",
                "motion.publish"):
        assert parents.get(row) == "gl.motion", (row, parents)
    assert "motion.check" not in parents
    assert "motion.prep" not in parents


def test_a_refusal_says_so_once(capsys):
    """The first refusal of a reason logs once; later ones stay quiet and
    are counted. (A reason that can still happen since Stage 7c Task 2:
    DroppedRef, the impulse engine row-less via forget_rows; the str frame
    it used is refused at the setter now.)"""
    def odd(ship):
        forget_row(ship.GetImpulseEngineSubsystem())
    _odd_scene(odd)()
    nm.reset()
    once_log.forget()
    capsys.readouterr()
    for _ in range(3):
        native_motion.tick_all_ship_motion(DT)
    err = capsys.readouterr().err
    assert err.count("kernel M: refused 'Odd' (DroppedRef)") == 1, err
    assert _refusals(nm.counts()) == {"dropped_ref": 3}


# ── No switch; refusals; row-less rows (Stage 3c, Task 6) ────────────────────

def test_no_switch():
    """DAUNTLESS_NATIVE_MOTION is gone (spec 2026-11-14 §4.3): no configure
    or enabled, and no engine module names the variable."""
    assert not hasattr(nm, "configure")
    assert not hasattr(nm, "enabled")
    root = pathlib.Path(__file__).resolve().parents[2] / "engine"
    named = [str(p) for p in sorted(root.rglob("*.py"))
             if "DAUNTLESS_NATIVE_MOTION" in p.read_text(encoding="utf-8")]
    assert named == []


def test_row_less_ship_holds_still():
    """Review Focus 4, Stage 3e Task 6: a ship with no row (row-less via
    forget_rows (3e Task 6)) is refused every tick (motion_refusals
    no_row): it holds still (there is no Python motion body to run: Stage
    3e Task 11 deleted it); the other ships fly natively."""
    pSet = _set("S")
    ship = _ship("NoRow", pSet, (0.01, 0.0, 0.0))
    _fly(ship)
    other = _ship("Other", pSet, (0.0, 0.02, 0.0))
    _fly(other)
    forget_row(ship)
    assert handle_of(ship) is None
    nm.reset()
    p0 = _pose(ship)
    r0 = ship.GetWorldRotation().as_tuple()
    o0 = _pose(other)
    for _ in range(30):
        native_motion.tick_all_ship_motion(DT)
    assert _pose(ship) == p0
    assert ship.GetWorldRotation().as_tuple() == r0
    assert _pose(other) != o0
    counts = nm.counts()
    assert _refusals(counts) == {"no_row": 30}, counts
    assert "motion_python_rows" not in counts


def test_fallback_refused():
    """Where Python's row would raise (a spin whose squares underflow to a
    zero rate; an infinite spin under a turn goal: math.cos(inf)), the
    kernel refuses the row (spec §8 item 1): counted under
    motion_refusals["fall_back"], the ship's pose and fields unchanged that
    tick, and the stage goes on."""
    pSet = _set("S")
    drifter = _ship("Tiny", pSet, (0.01, 0.0, 0.0))
    drifter.SetAngularVelocity(TGPoint3(1e-200, 0.0, 0.0), WORLD)
    spinner = _ship("Spinner", pSet, (0.0, 0.02, 0.0), engine=False)
    spinner.SetSpeed(1.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    spinner.TurnTowardLocation(TGPoint3(100.0, 0.0, 0.0))
    ship_members.put(spinner, _current_angular_velocity=TGPoint3(float("inf"), 0.0, 0.0))
    after = _ship("After", pSet, (0.0, 0.0, 0.03))
    _fly(after)
    nm.reset()
    before = [_state(s) for s in (drifter, spinner, after)]
    native_motion.tick_all_ship_motion(DT)
    got = [_state(s) for s in (drifter, spinner, after)]
    assert got[0] == before[0]
    assert got[1] == before[1]
    assert got[2] != before[2]              # the stage went on
    counts = nm.counts()
    assert counts["motion_refusals"]["fall_back"] == 2, counts
    assert _no_row(counts) == NO_ROW, counts
    # Python's reference row raises on each (what the refusal stands for).
    with pytest.raises(ZeroDivisionError):
        oracle_motion._step_ship_motion(drifter, DT)
    with pytest.raises(ValueError):
        oracle_motion._step_ship_motion(spinner, DT)


def test_patched_motion_method_ignored(monkeypatch):
    """Appc contract (spec §4.3): a patch of a motion method kernel M stands
    in for (ShipClass.GetWorldRotation) was never seen by BC's engine, and
    does not change the native step's output."""
    def run(patch):
        App.g_kSetManager._sets.clear()
        ships = _mixed_scene()
        nm.reset()
        with monkeypatch.context() as mp:
            if patch:
                mp.setattr(ShipClass, "GetWorldRotation",
                           lambda self: TGMatrix3())
            for _ in range(5):
                native_motion.tick_all_ship_motion(DT)
        return [_state(s) for s in ships], nm.counts()

    stock, _c = run(False)
    patched, counts = run(True)
    assert patched == stock
    assert counts["native_calls"] == 5, counts
    assert _no_row(counts) == NO_ROW, counts


# ── Fix round 1 (Stage 3e Task 6): dropped impulse refs; a row-less ship
# mid-set ──────────────────────────────────────────────────────────────────

def _held_still(ship, ticks=30):
    """`ticks` stages; asserts `ship` did not move; the counts."""
    nm.reset()
    p0 = _pose(ship)
    r0 = ship.GetWorldRotation().as_tuple()
    for _ in range(ticks):
        native_motion.tick_all_ship_motion(DT)
    assert _pose(ship) == p0
    assert ship.GetWorldRotation().as_tuple() == r0
    return nm.counts()


@pytest.mark.parametrize("what", ["engine", "pod"])
def test_dropped_impulse_ref_is_refused(what):
    """A ship whose impulse engine (or one of its pods) has no row
    (row-less via forget_rows (3e Task 6): the ref pushes as -2) is a
    refusal every tick, motion_refusals["dropped_ref"] (Stage 3e Task 6;
    before, the live Python row flew it): it holds still."""
    pSet = _set("S")
    ship = _ship("Dropped", pSet, (0.01, 0.0, 0.0))
    _fly(ship)
    ies = ship.GetImpulseEngineSubsystem()
    forget_row(ies if what == "engine" else ies.GetChildSubsystem(1))
    assert handle_of(ship) is not None
    counts = _held_still(ship)
    assert _refusals(counts) == {"dropped_ref": 30}, counts


def test_dropped_pod_property_is_refused():
    """Final fix wave (M-5), Stage 3e Task 6: a pod whose `_property` the
    mirror cannot name (it pushes as -2) is met inside impulse_fractions,
    past ies_of's engine and pod checks. It is the same case as a row-less
    engine or pod ref: a dropped_ref refusal, the ship held still. Since C
    runtime phase 2 Task 7 a property template always has its record (a
    native object: forget_rows keeps it), so the -2 is a `_property` that is
    no template at all."""
    pSet = _set("S")
    ship = _ship("PodProp", pSet, (0.01, 0.0, 0.0))
    _fly(ship)
    pod = ship.GetImpulseEngineSubsystem().GetChildSubsystem(1)

    class _NoTemplate:
        """A `_property` that is no property template (a mod's object)."""

    pod.SetProperty(_NoTemplate())
    assert _h.combat_dump(handle_of(pod))["_property"] \
        == nc.REF_UNREPRESENTABLE
    counts = _held_still(ship)
    assert _refusals(counts) == {"dropped_ref": 30}, counts


def test_row_less_ship_mid_set():
    """A row-less ship between two native rows: refused (no_row), and the
    walk goes on past it in the same kernel call, so the ship after it is
    stepped natively exactly once that tick, bit-equal to the oracle's
    stage over the other ships."""
    def build():
        ships = _odd_scene(lambda s: None)()
        forget_row(ships[1])        # row-less via forget_rows (3e Task 6)
        return ships

    ships = build()
    nm.reset()
    gone = _state(ships[1])
    native = []
    for _ in range(5):
        native_motion.tick_all_ship_motion(DT)
        native.append([_state(s) for k, s in enumerate(ships) if k != 1])
    counts = nm.counts()
    assert _refusals(counts) == {"no_row": 5}, counts
    assert counts["native_calls"] == 5, counts          # one segment a tick
    assert _state(ships[1]) == gone
    # The oracle over the same scene, the row-less ship left out (what the
    # refusal stands for: it holds still), recorded.
    python = None
    if bv.recording("motion_kernel"):
        App.g_kSetManager._sets.clear()
        nc.reset()
        nc.configure({})
        ships = build()
        python = []
        for t in range(5):
            for k, s in enumerate(ships):
                if k != 1:
                    oracle_motion._step_ship_motion(s, DT)
            python.append([_state(s) for k, s in enumerate(ships) if k != 1])
            assert python[t] == native[t], "tick %d" % t
    _hold(native, python)
    # One tick: one kernel call, no stop.
    seen = []
    real = _h.combat_motion_step

    def spy(player_of, dt):
        out = real(player_of, dt)
        _refused, calls, warp_rows, collected = out
        seen.append((calls, warp_rows, collected))
        return out

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_h, "combat_motion_step", spy)
        native_motion.tick_all_ship_motion(DT)
    assert seen == [(1, 0, 0)], seen


def test_the_stages_check_the_set_manager_natively(monkeypatch):
    """Review M-9: the motion, rock drift, tractor and publish stages check
    that App.g_kSetManager is the registered manager with dict reads in
    C++ (as the AI roster does), so a tick whose manager is current makes
    no Python call of sets.current_manager_sync; a replaced manager is
    still registered before the walk, which then flies the new manager's
    ships."""
    from engine.appc import sets as sets_mod
    from engine.appc.sets import SetManager
    from engine.rocks import motion as rock_motion
    calls = []
    real = sets_mod.current_manager_sync

    def spy():
        calls.append(1)
        return real()
    monkeypatch.setattr(sets_mod, "current_manager_sync", spy)
    pSet = _set("S")
    ship = _ship("Here", pSet, (0.01, 0.0, 0.0))
    _fly(ship)
    real()                                  # the current manager registered
    native_motion.tick_all_ship_motion(DT)
    rock_motion.tick_all(DT)
    assert calls == []
    old = App.g_kSetManager
    try:
        monkeypatch.setattr(App, "g_kSetManager", SetManager())
        other = _ship("There", _set("N"), (0.02, 0.0, 0.0))
        _fly(other)
        p0 = _pose(other)
        native_motion.tick_all_ship_motion(DT)
        assert calls, "a replaced manager was not synced"
        assert sets_mod._current_manager is App.g_kSetManager
        assert _pose(other) != p0           # the new manager's ship flew
    finally:
        monkeypatch.setattr(App, "g_kSetManager", old)
        sets_mod.register_current_manager(old)
