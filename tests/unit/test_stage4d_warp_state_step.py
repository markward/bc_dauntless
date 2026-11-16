"""Native App layer Stage 4d Task 5 (spec docs/superpowers/specs/
2026-11-16-native-app-stage4d-main-design.md section 2.5, R4-R6): the
per-tick warp-state step (warp_state.tick_warp_states: per ship,
WarpEngineSubsystem.step_dewarp_drive then tick_transition) against its
frozen oracle (tests/helpers/cloak_warp_oracle.py).

THE DIFFERENTIAL builds one seeded scene twice, ticks it with the engine's
walk and with the oracle's, applying the same between-tick operations to
both (death, dying, set removal mid-slide, SetWarpState(0) mid-transition,
a shuttle ending a slide mid-way, a later stage call, a new slide, a lost
parent), and compares every tick BIT FOR BIT (struct-packed doubles): each
ship's store position and rotation, every field the step writes
(``_velocity``, ``_angular_velocity`` and its frame, ``_current_speed``,
``_current_angular_velocity``, the row's ``arriving``) and each warp
engine's ``_warp_state``, ``_transition_remaining``, slide (16 doubles) and
``_placement`` identity. dt = 1/60 (the 120-tick landing epsilon) and
random dt; ships listed twice; transitions with no placement.
"""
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
from tests.helpers import cloak_warp_oracle as oracle

W = WarpEngineSubsystem
DT = 1.0 / 60.0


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
               _p(s._velocity), _p(s._angular_velocity),
               getattr(s, "_angular_space", "absent"),
               _d(s._current_speed), _p(s._current_angular_velocity),
               _h.combat_dump(s.__dict__["_nslot"])["arriving"]]
        sub = s.GetWarpEngineSubsystem()
        if sub is not None:
            drive = sub._dewarp_drive
            rem = sub._transition_remaining
            row += [sub._warp_state, None if rem is None else _d(rem),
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


def _differential(seed, fixed):
    ticks = 130 if fixed else 40
    dts = _dts(seed, ticks, fixed)
    new, _ = _run(warp_state.tick_warp_states, seed, ticks, dts)
    old, ops = _run(oracle.tick_warp_states, seed, ticks, dts)
    assert len(new) == len(old)
    for t, (a, b) in enumerate(zip(new, old)):
        assert a == b, "seed %d tick %d (ops %r)" % (seed, t, ops)
    return old, ops


@pytest.mark.parametrize("block", range(10))
def test_the_native_step_equals_the_oracle_at_a_60hz_tick(block):
    """dt = 1/60: a slide lands on its 120th tick (2.0 - 2e-15 >= 2.0 -
    1e-9), bit for bit as the oracle lands it."""
    for seed in range(block * 10, block * 10 + 10):
        _differential(seed, fixed=True)


@pytest.mark.parametrize("block", range(10))
def test_the_native_step_equals_the_oracle_at_random_dt(block):
    for seed in range(1000 + block * 10, 1000 + block * 10 + 10):
        _differential(seed, fixed=False)


def test_the_differential_reaches_every_case():
    """Non-vacuity, on the oracle alone: across the seeds slides land, slides
    are ended without landing (each between-tick operation is drawn),
    transitions expire, and ships are listed twice."""
    landed = released = expired = 0
    seen_ops = set()
    twice = False
    for seed in range(100):
        trace, ops = _run(oracle.tick_warp_states, seed, 130,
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
