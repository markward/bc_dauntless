"""Native App layer Stage 4d Task 5 (spec docs/superpowers/specs/
2026-11-16-native-app-stage4d-main-design.md section 2.5, R4-R6): the
per-tick warp-state step (warp_state.tick_warp_states: per ship,
WarpEngineSubsystem.step_dewarp_drive then tick_transition) against its
frozen oracle (tests/helpers/cloak_warp_oracle.py, deleted since), whose runs
were recorded
as tests/fixtures/environment_step_vectors.json.gz (C runtime phase 2
hygiene slice 2.12: a scene per seed, laid out by tick, tests/helpers/
fight_vectors.py).

THE DIFFERENTIAL built one seeded scene twice, ticked it with the engine's
walk and with the oracle's, applying the same between-tick operations to
both (death, dying, set removal mid-slide, SetWarpState(0) mid-transition,
a shuttle ending a slide mid-way, a later stage call, a new slide, a lost
parent); the engine's run is held to the oracle's recorded one, every tick
BIT FOR BIT (struct-packed doubles, recorded by their hex): each
ship's store position and rotation, every field the step writes
(``_velocity``, ``_angular_velocity`` and its frame, ``_current_speed``,
``_current_angular_velocity``, the row's ``arriving``) and each warp
engine's ``_warp_state``, ``_transition_remaining``, slide (16 doubles) and
``_placement`` identity. dt = 1/60 (the 120-tick landing epsilon) and
random dt; ships listed twice; transitions with no placement.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random
import struct

import App
import pytest

import _dauntless_host as _h
from engine.appc import warp_state
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.placement import PlacementObject
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem
from tests.helpers import answer_stream as ans
from tests.helpers import beam_vectors as bv
from tests.helpers import fight_vectors as fv
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members
from tests.helpers import state_probe
from tests.helpers import sub_members as _sm

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_stage4d_warp_state_step.py::"
    "test_the_native_step_is_the_recorded_step_at_a_60hz_tick":
        "test_stage4d_warp_state_step.py::"
        "test_the_native_step_equals_the_oracle_at_a_60hz_tick",
    "test_stage4d_warp_state_step.py::"
    "test_the_native_step_is_the_recorded_step_at_random_dt":
        "test_stage4d_warp_state_step.py::"
        "test_the_native_step_equals_the_oracle_at_random_dt",
})

W = WarpEngineSubsystem
DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "environment_step", "warp")


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    warp_state.reset()
    yield
    App.g_kSetManager._sets.clear()
    warp_state.reset()


def _set(name):
    s = App.g_kSetManager.GetSet(name)
    if s is None:
        s = SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
    return s


def _rotation(rng):
    m = TGMatrix3()
    ax = TGPoint3(rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1))
    n = (ax.x * ax.x + ax.y * ax.y + ax.z * ax.z) ** 0.5 or 1.0
    m.MakeRotation(rng.uniform(-3.0, 3.0),
                   TGPoint3(ax.x / n, ax.y / n, ax.z / n))
    return m


def _point(rng, span=500.0):
    return (rng.uniform(-span, span), rng.uniform(-span, span),
            rng.uniform(-span, span))


# ── The scene ────────────────────────────────────────────────────────────────

class _Scene:
    """Ships (label -> ship), their set names, the placements by label."""

    def __init__(self):
        self.ships = {}
        self.names = {}         # label -> [(set name, object name)]
        self.labels = {}        # id(obj) -> label (ships and placements)
        self.keep = []


def _placement(scene, rng, label):
    p = PlacementObject()
    p.SetTranslateXYZ(*_point(rng))
    p.SetMatrixRotation(_rotation(rng))
    scene.labels[id(p)] = label
    scene.keep.append(p)
    return p


def _start_drive(scene, rng, s, label):
    sub = s.GetWarpEngineSubsystem()
    sub.SetPlacement(_placement(scene, rng, "P" + label))
    sub.SetWarpEffectTime(rng.choice((0.0, 0.5, 1.0, 3.0)))
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)


def _build(seed):
    rng = random.Random(seed)
    scene = _Scene()
    for i in range(rng.randint(1, 6)):
        label = "S%d" % i
        s = ShipClass()
        s.SetName(label)
        s.SetRadius(rng.uniform(0.5, 4.0))
        scene.labels[id(s)] = label
        if rng.random() < 0.9:
            s.SetWarpEngineSubsystem(W("Warp " + label))
        set_name = rng.choice("AB")
        _set(set_name).AddObjectToSet(s, label)
        scene.names[label] = [(set_name, label)]
        if rng.random() < 0.25:                 # listed twice
            other = rng.choice("AB")
            _set(other).AddObjectToSet(s, label + "x")
            scene.names[label].append((other, label + "x"))
        s.SetTranslateXYZ(*_point(rng))
        s.SetMatrixRotation(_rotation(rng))
        if rng.random() < 0.3:
            s.SetAngularVelocity(TGPoint3(0.1, -0.2, 0.3),
                                 rng.choice((0, 1)))
        scene.ships[label] = s
        scene.keep.append(s)
        sub = s.GetWarpEngineSubsystem()
        if sub is None:
            continue
        what = rng.choice(("drive", "drive", "trans", "noplace", "outbound",
                           "idle"))
        if what == "drive":
            _start_drive(scene, rng, s, label)
        elif what == "trans":
            sub.SetWarpEffectTime(rng.choice((0.0, 0.05, DT, 0.4, 1.3)))
            sub.TransitionToState(rng.choice((W.WES_DEWARP_BEGINNING,
                                              W.WES_DEWARP_ENDING)))
        elif what == "noplace":
            # A transition with no placement: no slide, the transition only.
            sub.SetWarpState(W.WES_WARPING)
            sub.TransitionToState(W.WES_DEWARP_INITIATED)
        elif what == "outbound":
            sub.TransitionToState(W.WES_WARPING)
    return scene, rng


_OPS = ("dead", "dying", "lifetime", "remove", "stop", "shuttle", "ending",
        "restart", "orphan")


def _schedule(seed, labels, ticks):
    rng = random.Random(seed * 7919 + 1)
    out = {}
    for _ in range(rng.randint(0, 6)):
        t = rng.randrange(ticks)
        out.setdefault(t, []).append((rng.choice(_OPS), rng.choice(labels)))
    return out


def _apply(scene, rng, op, label):
    s = scene.ships[label]
    sub = s.GetWarpEngineSubsystem()
    if op == "dead":
        s.SetDead(True)
    elif op == "dying":
        s.SetDying(True)
    elif op == "lifetime":
        s.SetLifeTime(0.5)
    elif op == "remove":
        for set_name, name in scene.names[label]:
            _set(set_name).RemoveObjectFromSet(name)
        scene.names[label] = []
    elif sub is None:
        return
    elif op == "stop":
        sub.SetWarpState(W.WES_NOT_WARPING)
    elif op == "shuttle":
        if sub.is_dewarp_driving():
            sub._end_dewarp_drive()             # shuttle_service's direct end
    elif op == "ending":
        sub.TransitionToState(W.WES_DEWARP_ENDING)
    elif op == "restart":
        _start_drive(scene, rng, s, label + "r")
    elif op == "orphan":
        sub.SetParentShip(None)


# ── The record ───────────────────────────────────────────────────────────────

def _d(x):
    return struct.pack("<d", x)


def _p(p):
    return None if p is None else _d(p.x) + _d(p.y) + _d(p.z)


def _record(scene):
    out = []
    for label in sorted(scene.ships):
        s = scene.ships[label]
        loc = s.GetWorldLocation()
        row = [label, _p(loc),
               b"".join(_d(v) for v in s.GetWorldRotation().as_tuple()),
               _p(obj_members.get(s, "_velocity")), _p(obj_members.get(s, "_angular_velocity")),
               getattr(s, "_angular_space", "absent"),
               _d(ship_members.get(s, "_current_speed")), _p(ship_members.get(s, '_current_angular_velocity')),
               _h.combat_dump(handle_of(s))["arriving"]]
        sub = s.GetWarpEngineSubsystem()
        if sub is not None:
            drive = state_probe.read(sub, "_dewarp_drive")
            rem = state_probe.read(sub, "_transition_remaining")
            row += [_sm.get(sub, "_warp_state"), None if rem is None else _d(rem),
                    None if drive is None else
                    (_p(drive.start), _p(drive.end),
                     b"".join(_d(v) for v in drive.rotation.as_tuple()),
                     _d(drive.elapsed)),
                    scene.labels.get(id(sub.GetPlacement()),
                                     sub.GetPlacement()),
                    sub.is_dewarp_driving()]
        out.append(tuple(row))
    return out


def _run(walk, seed, ticks, dts):
    App.g_kSetManager._sets.clear()
    warp_state.reset()
    scene, rng = _build(seed)
    ops = _schedule(seed, sorted(scene.ships), ticks)
    trace = [_record(scene)]
    for t in range(ticks):
        for op, label in ops.get(t, ()):
            _apply(scene, rng, op, label)
        walk(dts[t])
        trace.append(_record(scene))
    return trace, ops


def _dts(seed, ticks, fixed):
    if fixed:
        return [DT] * ticks
    rng = random.Random(seed * 31 + 5)
    return [rng.choice((DT, DT, 1.0 / 30.0, 0.0, rng.uniform(0.0, 0.3),
                        0.5, 2.0)) for _ in range(ticks)]


def _hexed(v):
    """A record with its packed doubles as hex text (the vector's form)."""
    if isinstance(v, bytes):
        return v.hex()
    if isinstance(v, (tuple, list)):
        return [_hexed(x) for x in v]
    return v


def _as_trace(trace):
    """A run's records laid out by tick (tick 0 the scene as built)."""
    t = fv.Trace()
    t.per_tick("record", [_hexed(r) for r in trace], first=0)
    return t


def _differential(seed, fixed):
    """The engine's run of `seed` held to the oracle's recorded one (case
    ``<node>/s<seed>``). Stored as per-tick digests (Ruling H-11: the
    file would pass 1 MB with these scenes in full): every tick's sha256,
    the first, the last and every 60th tick in full."""
    ticks = 130 if fixed else 40
    dts = _dts(seed, ticks, fixed)
    bv.hold("environment_step", bv.case_name("s%d" % seed),
            lambda: _as_trace(_run(warp_state.tick_warp_states, seed, ticks,
                                   dts)[0]), digested=True)


@pytest.mark.parametrize("block", range(10))
def test_the_native_step_is_the_recorded_step_at_a_60hz_tick(block):
    """dt = 1/60: a slide lands on its 120th tick (2.0 - 2e-15 >= 2.0 -
    1e-9), bit for bit as the oracle lands it."""
    for seed in range(block * 10, block * 10 + 10):
        _differential(seed, fixed=True)


@pytest.mark.parametrize("block", range(10))
def test_the_native_step_is_the_recorded_step_at_random_dt(block):
    for seed in range(1000 + block * 10, 1000 + block * 10 + 10):
        _differential(seed, fixed=False)


def test_the_differential_reaches_every_case():
    """Non-vacuity, on the engine's walk (held to the recorded oracle runs
    by the differential): across the seeds slides land, slides are ended
    without landing (each between-tick operation is drawn), transitions
    expire, and ships are listed twice."""
    landed = released = expired = 0
    seen_ops = set()
    twice = False
    for seed in range(100):
        trace, ops = _run(warp_state.tick_warp_states, seed, 130,
                          _dts(seed, 130, True))
        for t in range(1, len(trace)):
            for before, after in zip(trace[t - 1], trace[t]):
                if len(before) < 14:
                    continue            # no warp engine
                if before[11] is not None and after[11] is None:
                    if after[1] != before[1]:
                        landed += 1
                    else:
                        released += 1
                if before[10] is not None and after[10] is None:
                    expired += 1
        for lst in ops.values():
            seen_ops.update(op for op, _ in lst)
        App.g_kSetManager._sets.clear()
        scene, _ = _build(seed)
        twice = twice or any(len(v) > 1 for v in scene.names.values())
    assert landed > 10 and released > 3 and expired > 10 and twice
    assert seen_ops == set(_OPS)


# ── The port itself ──────────────────────────────────────────────────────────

def _slide(x=100.0, name="slider"):
    """One ship in set "A" sliding onto a placement at (x, 0, 0)."""
    s = ShipClass()
    s.SetName(name)
    s.SetRadius(2.0)
    s.SetWarpEngineSubsystem(W("Warp"))
    _set("A").AddObjectToSet(s, name)
    s.SetTranslateXYZ(-50.0, 20.0, 5.0)
    p = PlacementObject()
    p.SetTranslateXYZ(x, 0.0, 0.0)
    sub = s.GetWarpEngineSubsystem()
    sub.SetPlacement(p)
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    return s, sub, p


def _dump(obj):
    return _h.combat_dump(handle_of(obj))


def _refusals():
    from engine.appc import native_motion
    return native_motion.counts()["warp_refusals"]


def test_no_python_body_runs_per_ship(monkeypatch):
    """The stage and both methods run the native bodies: a Python body
    patched in after the class's flag was decided (at its first row) is
    never called, and the slide still advances."""
    s, sub, p = _slide()
    calls = []
    for name in ("step_dewarp_drive", "tick_transition",
                 "_end_dewarp_drive"):
        monkeypatch.setattr(W, name,
                            lambda self, *a, _n=name: calls.append(_n))
    warp_state.tick_warp_states(DT)
    assert calls == []
    assert state_probe.read(sub, "_dewarp_drive").elapsed == DT
    assert state_probe.read(sub, "_transition_remaining") == 2.0 - DT
    monkeypatch.undo()
    sub.step_dewarp_drive(DT)
    sub.tick_transition(DT)
    assert state_probe.read(sub, "_dewarp_drive").elapsed == DT + DT
    assert state_probe.read(sub, "_transition_remaining") == 2.0 - DT - DT
    assert hasattr(_h, "combat_warp_states_step")


def test_the_warp_fields_are_the_record_s():
    """`_warp_state`, `_transition_remaining`, `_dewarp_drive` and
    `_placement` are the engine's kind record's (T20 slice 20-WE: no
    descriptor, no __dict__ copy); the record read equals the row; the 4c
    presence facts are gone."""
    s, sub, p = _slide()
    d = vars(sub)
    for name in ("_warp_state", "_transition_remaining", "_dewarp_drive",
                 "_placement"):
        assert name not in d, name      # owned-guard: the test's subject
    row = _dump(sub)
    assert "dewarp_driving" not in row and "transition_pending" not in row
    assert row["_warp_state"] == W.WES_DEWARP_INITIATED
    assert row["_transition_remaining"] == [2.0]
    assert len(row["_dewarp_drive"]) == 16
    assert row["_dewarp_drive"][3:6] == [100.0, 0.0, 0.0]
    assert row["_dewarp_drive"][15] == 0.0
    assert row["_placement"] == handle_of(p)
    # The slide's START and rotation, against an independent truth (T20
    # slice 20-Xb; 20-WE review Y M-3: the reads compared before were two
    # readers of one record): the exit point is the placement pulled back
    # along its forward (identity: +Y) by slide_radii x the ship's warp-in
    # radius, the deleted `loc.x - fwd.x * d` per component; the rotation
    # is the placement's (identity, row-major).
    from engine.appc import warp_in_dials, warp_state as _ws
    d = warp_in_dials.get("slide_radii") * _ws.warp_in_radius(s)
    assert d > 0.0
    assert row["_dewarp_drive"][0:3] == [100.0 - 0.0 * d, 0.0 - 1.0 * d,
                                         0.0 - 0.0 * d]
    assert row["_dewarp_drive"][6:15] == [1.0, 0.0, 0.0, 0.0, 1.0, 0.0,
                                          0.0, 0.0, 1.0]
    assert _sm.get(sub, "_placement") is p


def test_the_slide_reads_as_a_fresh_read_only_view():
    s, sub, p = _slide()
    a, b = state_probe.read(sub, "_dewarp_drive"), state_probe.read(sub, "_dewarp_drive")
    assert a is not b
    assert (a.end.x, a.end.y, a.end.z) == (100.0, 0.0, 0.0)
    assert a.rotation.as_tuple() == p.GetWorldRotation().as_tuple()
    with pytest.raises(AttributeError):
        a.elapsed = 1.0
    with pytest.raises(TypeError):
        _sm.put(sub, _dewarp_drive=object())
    a.end.x = 7.0                           # a fresh point: nothing changes
    assert state_probe.read(sub, "_dewarp_drive").end.x == 100.0


def test_a_native_tick_is_what_python_reads():
    s, sub, p = _slide()
    warp_state.tick_warp_states(DT)
    row = _dump(sub)
    drive = state_probe.read(sub, "_dewarp_drive")
    assert row["_dewarp_drive"][15] == drive.elapsed == DT
    assert row["_transition_remaining"] == [state_probe.read(sub, "_transition_remaining")]
    assert state_probe.read(sub, "_transition_remaining") == 2.0 - DT


def test_a_slide_lands_on_its_120th_tick_at_60hz():
    s, sub, p = _slide()
    for _ in range(119):
        warp_state.tick_warp_states(DT)
    assert sub.is_dewarp_driving() is True
    assert sub.GetWarpState() == W.WES_DEWARP_INITIATED
    warp_state.tick_warp_states(DT)
    assert sub.is_dewarp_driving() is False
    assert sub.GetPlacement() is None
    assert sub.GetWarpState() == W.WES_NOT_WARPING
    loc = s.GetWorldLocation()
    assert (loc.x, loc.y, loc.z) == (100.0, 0.0, 0.0)
    assert _dump(s)["arriving"] == 0


def test_the_hold_makes_the_spin_frame_present():
    """Task 4's presence flag: the native hold writes `_angular_space`
    through Mirror::set_i, so an absent frame becomes present (WORLD), as
    Python's SetAngularVelocity made it."""
    s, sub, p = _slide()
    obj_members.put(s, _angular_space=None)
    assert not obj_members.has(s, "_angular_space")
    warp_state.tick_warp_states(DT)
    assert obj_members.get(s, "_angular_space") == 1
    assert _dump(s)["_angular_space_set"] == 1


def test_the_roster_admits_on_the_owned_rows():
    """warp_active admits a ship whose warp engine's row holds a slide or a
    transition, and passes over an idle one."""
    s, sub, p = _slide()
    idle = ShipClass()
    idle.SetWarpEngineSubsystem(W("Warp"))
    _set("A").AddObjectToSet(idle, "idle")
    trans = ShipClass()
    trans.SetWarpEngineSubsystem(W("Warp"))
    _set("A").AddObjectToSet(trans, "trans")
    trans.GetWarpEngineSubsystem().TransitionToState(W.WES_DEWARP_ENDING)
    got = [o for o, _ in _h.combat_roster_iter("warp_active")]
    assert got == [s, trans]
    sub._end_dewarp_drive()
    sub.SetWarpState(W.WES_NOT_WARPING)
    assert [o for o, _ in _h.combat_roster_iter("warp_active")] == [trans]


def test_a_ship_listed_twice_is_stepped_twice():
    """Review Focus 3: multiplicity kept, as iter_ships() kept it."""
    s = ShipClass()
    s.SetWarpEngineSubsystem(W("Warp"))
    _set("A").AddObjectToSet(s, "one")
    _set("A").AddObjectToSet(s, "two")
    sub = s.GetWarpEngineSubsystem()
    sub.SetWarpEffectTime(1.0)
    sub.TransitionToState(W.WES_DEWARP_ENDING)
    warp_state.tick_warp_states(0.25)
    assert state_probe.read(sub, "_transition_remaining") == 0.5


@pytest.mark.parametrize("how", ("dead", "dying", "lifetime", "removed",
                                 "orphan"))
def test_a_ship_lost_mid_slide_is_released_unmoved(how):
    """Review Focus 2: killed, dying or out of every set (or with no parent)
    mid-slide, the slide ends with the ship where it was; the transition
    still runs."""
    s, sub, p = _slide()
    if how == "removed":
        # Also in set "B", added last: removed from "B" it is still walked
        # (set "A" lists it) but its GetContainingSet() is None.
        _set("B").AddObjectToSet(s, "slider")
    for _ in range(30):
        warp_state.tick_warp_states(DT)
    {"dead": lambda: s.SetDead(True), "dying": lambda: s.SetDying(True),
     "lifetime": lambda: s.SetLifeTime(0.5),
     "removed": lambda: _set("B").RemoveObjectFromSet("slider"),
     "orphan": lambda: sub.SetParentShip(None)}[how]()
    assert (s.GetContainingSet() is None) == (how == "removed")
    before = s.GetWorldLocation()
    rem = state_probe.read(sub, "_transition_remaining")
    warp_state.tick_warp_states(DT)
    after = s.GetWorldLocation()
    assert (after.x, after.y, after.z) == (before.x, before.y, before.z)
    assert sub.is_dewarp_driving() is False and sub.GetPlacement() is None
    if how != "orphan":
        assert _dump(s)["arriving"] == 0
    assert state_probe.read(sub, "_transition_remaining") == rem - DT


def test_a_shuttle_ends_a_slide_midway_as_today():
    """shuttle_service's direct `_end_dewarp_drive` (Python, event-driven)
    clears the slide and the placement and drops the ship's arriving."""
    s, sub, p = _slide()
    for _ in range(40):
        warp_state.tick_warp_states(DT)
    assert _dump(s)["arriving"] == 1
    sub._end_dewarp_drive()
    assert state_probe.read(sub, "_dewarp_drive") is None and sub.GetPlacement() is None
    assert _dump(sub)["_placement"] == -1
    assert _dump(s)["arriving"] == 0
    loc = s.GetWorldLocation()
    warp_state.tick_warp_states(DT)
    after = s.GetWorldLocation()
    assert (after.x, after.y, after.z) == (loc.x, loc.y, loc.z)


def test_set_warp_state_zero_mid_transition_cancels_it():
    s, sub, p = _slide()
    warp_state.tick_warp_states(DT)
    sub.SetWarpState(W.WES_NOT_WARPING)
    assert state_probe.read(sub, "_transition_remaining") is None
    warp_state.tick_warp_states(DT)
    assert sub.GetWarpState() == W.WES_NOT_WARPING
    assert sub.is_dewarp_driving() is True      # the slide runs on


# ── Review Focus 4: R5, a type overriding a replaced method ─────────────────

_SUB_METHODS = ("step_dewarp_drive", "tick_transition",
                "_end_dewarp_drive", "GetParentShip", "_climb_to_ship")
_SUB_CONSTANTS = ("DEWARP_DRIVE_SECONDS", "_LAND_EPSILON", "WES_NOT_WARPING")
# The hold writes the velocity the way the Python hold does, through the
# engine's publish (_publish_velocity), not the SDK's SetVelocity.
_SHIP_METHODS = ("IsDead", "IsDying", "GetContainingSet", "SetTranslate",
                 "SetMatrixRotation", "_publish_velocity",
                 "SetAngularVelocity")


_OTHER_VALUE = {"DEWARP_DRIVE_SECONDS": 3.0, "_LAND_EPSILON": 1e-6,
                "WES_NOT_WARPING": 99}


def _odd(base, name):
    if name in _SUB_CONSTANTS:
        body = {name: _OTHER_VALUE[name]}           # another value
    else:
        real = getattr(base, name)
        body = {name: lambda self, *a, **k: real(self, *a, **k)}
    return type("Odd_" + name.lstrip("_"), (base,), body)


def _dewarp_state(cls, ship_cls=ShipClass, name="odd"):
    """A ship of `ship_cls` with a `cls` warp engine dewarping onto a
    placement in set "A", after two ticks: (the warp engine's state, its
    transition clock, the slide's elapsed or None, the ship's location),
    and the not_stock refusals the ticks added."""
    s = ship_cls()
    s.SetWarpEngineSubsystem(cls("Warp"))
    _set("A").AddObjectToSet(s, name)
    sub = s.GetWarpEngineSubsystem()
    sub.SetPlacement(PlacementObject())
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    n = _refusals()["not_stock"]
    warp_state.tick_warp_states(DT)
    warp_state.tick_warp_states(DT)
    loc = s.GetWorldLocation()
    drive = state_probe.read(sub, "_dewarp_drive")
    return ((_sm.get(sub, "_warp_state"), state_probe.read(sub, "_transition_remaining"),
             None if drive is None else drive.elapsed,
             (loc.x, loc.y, loc.z)), _refusals()["not_stock"] - n)


@pytest.mark.parametrize("name", _SUB_METHODS + _SUB_CONSTANTS)
def test_a_warp_engine_class_overriding_a_replaced_member_is_stepped_as_stock(
        name):
    """Ruling OVR-1 (Mark's option A; AUD-3 retired R5's `_warp_in_kind`
    override check): the native step ignores a WarpEngineSubsystem class's
    own member or constant -- the slide and the transition are the C
    body's and the C constants' -- so it steps exactly as a stock warp
    engine, nothing refused. A Python caller still sees the override.
    (Before: refused, counted, logged once.)"""
    stock, stock_refused = _dewarp_state(W, name="stock")
    cls = _odd(W, name)
    got, refused = _dewarp_state(cls)
    assert got == stock
    assert stock[2] == 2 * DT
    assert refused == stock_refused == 0
    if name in _SUB_CONSTANTS:
        assert getattr(cls, name) == _OTHER_VALUE[name]


@pytest.mark.parametrize("name", _SHIP_METHODS)
def test_a_parent_class_overriding_a_replaced_method_slides_as_stock(name):
    """Ruling OVR-3 (Mark's option A; R5's `_warp_hold_stock` retired):
    the native step ignores the parent ship class's own hold and guard
    methods -- it reads the record and writes the store -- so a ship of a
    class overriding one slides exactly as a stock ShipClass, nothing
    refused. (Before: refused while it slid, the slide left unmoved.)"""
    stock, stock_refused = _dewarp_state(W, name="stock")
    got, refused = _dewarp_state(W, ship_cls=_odd(ShipClass, name))
    assert got == stock
    assert stock[2] == 2 * DT
    assert refused == stock_refused == 0


def test_a_patch_of_a_parent_hold_method_is_not_consulted(monkeypatch):
    """Ruling OVR-3: a patch of ShipClass's IsDead changes Python callers
    only. A ship class first built under the patch (so no per-type verdict
    could predate it) still slides; the patch is never called by the step,
    and a Python caller still sees it."""
    called = []

    def dead(self):
        called.append(self)
        return True
    monkeypatch.setattr(ShipClass, "IsDead", dead)
    cls = type("Fresh_under_patch", (ShipClass,), {})
    stock, _n = _dewarp_state(W, name="stock")
    got, refused = _dewarp_state(W, ship_cls=cls)
    assert got == stock and stock[2] == 2 * DT
    assert refused == 0
    assert called == []
    s = cls()
    assert s.IsDead() is True and called == [s]


def test_a_parent_class_overriding_set_velocity_still_slides():
    """The hold never calls the SDK's SetVelocity (it is a hard set of the
    motion law's vector: ShipClass.SetVelocity), so a class overriding it
    is stepped, not refused."""
    cls = _odd(ShipClass, "SetVelocity")
    s = cls()
    s.SetWarpEngineSubsystem(W("Warp"))
    _set("A").AddObjectToSet(s, "odd")
    sub = s.GetWarpEngineSubsystem()
    sub.SetPlacement(PlacementObject())
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    n = _refusals()["not_stock"]
    warp_state.tick_warp_states(DT)
    assert _refusals()["not_stock"] == n


def test_a_rock_keeps_its_own_stock_set_angular_velocity():
    """A rock's SetAngularVelocity is the engine's own (rock-ness is a
    flag, C runtime phase 2 Task 12): a sliding rock is stepped, not
    refused."""
    s, sub, p = _slide()
    _h._test_set_rock(s, True)
    n = _refusals()["not_stock"]
    warp_state.tick_warp_states(DT)
    assert _refusals()["not_stock"] == n
    assert state_probe.read(sub, "_dewarp_drive").elapsed == DT


def test_a_ship_class_overriding_the_warp_engine_lookup_is_stepped():
    """Ruling OVR-1 (AUD-3 retired R5's `_warp_stock`): a ShipClass whose
    GetWarpEngineSubsystem answers None is stepped from its record (its
    warp engine's transition runs), nothing refused; a Python caller still
    sees the override. (Before: refused, the transition left at 2.0.)"""
    cls = type("Odd_lookup", (ShipClass,),
               {"GetWarpEngineSubsystem": lambda self: None})
    s = cls()
    w = W("Warp")
    s.SetWarpEngineSubsystem(w)
    _set("A").AddObjectToSet(s, "odd")
    w.TransitionToState(W.WES_DEWARP_ENDING)
    n = _refusals()["not_stock"]
    warp_state.tick_warp_states(DT)
    assert _refusals()["not_stock"] == n
    assert state_probe.read(w, "_transition_remaining") == 2.0 - DT
    assert s.GetWarpEngineSubsystem() is None


def test_a_patch_of_a_replaced_method_is_not_consulted(monkeypatch):
    """Ruling OVR-1 (AUD-3): a patch of WarpEngineSubsystem's own
    tick_transition changes Python callers only: the slide still advances
    natively, nothing refused. (Before: every warp engine refused.)"""
    called = []
    monkeypatch.setattr(W, "tick_transition",
                        lambda self, dt: called.append(dt))
    s, sub, p = _slide()
    n = _refusals()["not_stock"]
    warp_state.tick_warp_states(DT)
    assert _refusals()["not_stock"] == n
    assert state_probe.read(sub, "_dewarp_drive").elapsed == DT
    assert called == []
    sub.tick_transition(DT)
    assert called == [DT]


# ── Review Focus 5: R4, row-less ships and before configure() ──────────────

def test_a_row_less_ship_is_refused_and_counted():
    from tests.helpers.rowless import forget_row
    s, sub, p = _slide()
    other, osub, _p2 = _slide(-100.0, "other")
    forget_row(s)
    n = _refusals()["no_row"]
    warp_state.tick_warp_states(DT)
    assert _refusals()["no_row"] == n + 1
    assert state_probe.read(osub, "_dewarp_drive").elapsed == DT


def test_before_configure_the_stage_holds_the_ship():
    """Before configure() every object is row-less (Stage 7a D1; reached
    here through the test-only `_unconfigure()`, which forgets every row):
    the native step reads no row, never raises, the slide does not advance
    and the ship is held where it is (Task 5 review ruling, our design:
    warps run after configure in play)."""
    from engine.appc import native_combat as nc
    s, sub, p = _slide()
    nc._unconfigure()
    assert handle_of(s) is None and handle_of(sub) is None
    where = s.GetWorldLocation()
    warp_state.tick_warp_states(DT)
    sub.tick_transition(DT)
    sub.step_dewarp_drive(DT)
    assert state_probe.read(sub, "_dewarp_drive").elapsed == 0.0
    assert state_probe.read(sub, "_transition_remaining") == 2.0
    assert sub.is_dewarp_driving()
    now = s.GetWorldLocation()
    assert (now.x, now.y, now.z) == (where.x, where.y, where.z)


def test_the_native_constants_are_the_pythons():
    """warp_in_step.h's twins of the Python constants it stands in for."""
    from engine.appc import objects
    from engine.appc.objects import PhysicsObjectClass
    assert _h.combat_warp_in_constants() == (
        W.DEWARP_DRIVE_SECONDS, W._LAND_EPSILON, W.WES_NOT_WARPING,
        PhysicsObjectClass.DIRECTION_WORLD_SPACE, objects.DYING_THRESHOLD)
    ans.hold("the deleted Python's constants",
             _h.combat_warp_in_constants()[:3])


def test_the_slide_starts_back_along_a_rotated_placements_forward():
    """20-WE review Y M-3, closed (T20 slice 20-Xb fix round 1, Ruling
    T20-36 item 6; review Y I-3): the slide's START with a ROTATED placement
    (column 1, its forward, differs from row 1): the placement's location
    pulled back along GetCol(1) by slide_radii x warp-in radius, per
    component `loc - fwd * d`; the rotation the placement's, row-major."""
    from engine.appc import warp_in_dials, warp_state as _ws
    from engine.appc.math import TGMatrix3, TGPoint3
    s = ShipClass()
    s.SetName("rotated slider")
    s.SetRadius(2.0)
    s.SetWarpEngineSubsystem(W("Warp"))
    _set("A").AddObjectToSet(s, "rotated slider")
    s.SetTranslateXYZ(-50.0, 20.0, 5.0)
    rot = TGMatrix3()
    rot.MakeRotation(0.7, TGPoint3(0.3, -0.5, 0.8))
    fwd, row1 = rot.GetCol(1), rot.GetRow(1)
    assert (fwd.x, fwd.y, fwd.z) != (row1.x, row1.y, row1.z)
    p = PlacementObject()
    p.SetTranslateXYZ(30.0, -12.0, 7.0)
    p.SetMatrixRotation(rot)
    sub = s.GetWarpEngineSubsystem()
    sub.SetPlacement(p)
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    loc = p.GetWorldLocation()
    d = warp_in_dials.get("slide_radii") * _ws.warp_in_radius(s)
    row = _dump(sub)
    assert row["_dewarp_drive"][0:3] == [loc.x - fwd.x * d, loc.y - fwd.y * d,
                                         loc.z - fwd.z * d]
    r = p.GetWorldRotation()
    assert row["_dewarp_drive"][6:15] == [r.m00, r.m01, r.m02, r.m10, r.m11,
                                          r.m12, r.m20, r.m21, r.m22]
