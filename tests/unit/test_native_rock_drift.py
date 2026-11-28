"""Rock drift in kernel M (native App layer Stage 3c, Task 8; spec
docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-design.md
section 4.5).

``rocks.motion.tick_all`` (``gl.rock_motion``) steps every rock through
``native_motion.drift_rocks``: kernel M's ``drift_step`` over the native Rocks
roster, one kernel call per set segment. A ROW-LESS rock is a refusal
(native App layer Stage 3e Task 6, our design; before, the live
Python drift step ran for it), counted ``motion_refusals["no_row"]``: it holds
still. The frozen oracle's ``drift_step``
(tests/helpers/oracle_motion.py) is the reference the poses are compared to.
"""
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
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.objects import PhysicsObjectClass  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from engine.rocks import motion as rock_motion  # noqa: E402
from engine.rocks.rock import RockClass_Create  # noqa: E402
from tests.helpers import oracle_motion  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402

DT = 1.0 / 60.0
MODEL, WORLD = 0, 1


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


def _set(name):
    pSet = App.SetClass_Create()
    pSet.SetName(name)
    App.g_kSetManager._sets[name] = pSet
    return pSet


def _scene():
    """Three drifting rocks in two sets: one scaled, one spinning in model
    space, one drifting and spinning in world space."""
    s1, s2 = _set("S1"), _set("S2")
    a = RockClass_Create(1.0, name="A")
    a.SetScale(3.0)
    a.SetTranslateXYZ(1.0, 2.0, 3.0)
    a.SetVelocity(TGPoint3(0.5, -0.25, 0.125))
    s1.AddObjectToSet(a, "A")
    b = RockClass_Create(1.0, name="B")
    b.SetTranslateXYZ(-4.0, 0.5, 0.0)
    b.SetAngularVelocity(TGPoint3(0.1, 0.05, 0.2), MODEL)
    s2.AddObjectToSet(b, "B")
    c = RockClass_Create(1.0, name="C")
    c.SetVelocity(TGPoint3(0.0, 1.0, -0.5))
    c.SetAngularVelocity(TGPoint3(-0.3, 0.2, 0.1), WORLD)
    s1.AddObjectToSet(c, "C")
    return [a, b, c]


def _hx(v):
    return float(v).hex()


def _pose(rock):
    p = rock.GetTranslate()
    return ((_hx(p.x), _hx(p.y), _hx(p.z)),
            tuple(_hx(v) for v in rock.GetWorldRotation().as_tuple()))


def test_rock_drift_native():
    """60 ticks of three drifting rocks (one scaled, one spinning) equal the
    oracle's drift step bit for bit (there is no Python drift step to call:
    Stage 3e Task 11 deleted it)."""
    rocks = _scene()
    nm.reset()
    native = []
    for _ in range(60):
        rock_motion.tick_all(DT)
        native.append([_pose(r) for r in rocks])
    counts = nm.counts()
    assert not any(counts["motion_refusals"].values()), counts
    assert counts["native_calls"] == 120    # two sets' segments, 60 ticks

    python = None
    if bv.recording("motion_kernel"):
        App.g_kSetManager._sets.clear()
        nc.reset()
        nc.configure({})
        rocks = _scene()
        python = []
        for t in range(60):
            for r in rocks:
                oracle_motion.drift_step(r, DT)
            python.append([_pose(r) for r in rocks])
            assert python[t] == native[t], "tick %d" % t

    def trace(rows):
        t = fv.Trace()
        t.per_tick("poses", rows)
        return t
    bv.hold("motion_kernel", bv.case_name(), lambda: trace(native),
            None if python is None else (lambda: trace(python)),
            digested=True)
    assert native[-1] != native[0]


def test_row_less_rock_holds_still():
    """A rock with no row (row-less via forget_rows (3e Task 6)) is a
    refusal every tick, counted motion_refusals["no_row"] (Stage 3e Task
    6): it holds still (no Python drift step exists: Stage 3e Task 11); the
    other rocks stay native."""
    a, b, c = _scene()
    forget_row(b)
    nm.reset()
    p0, pa = _pose(b), _pose(a)
    for _ in range(10):
        rock_motion.tick_all(DT)
    assert _pose(b) == p0
    assert _pose(a) != pa
    refusals = nm.counts()["motion_refusals"]
    assert {k: n for k, n in refusals.items() if n} == {"no_row": 10}


def test_rock_walk_leaves_ships_alone():
    """The Rocks roster holds rocks only, set order."""
    from engine.appc.ships import ShipClass
    rocks = _scene()
    s = App.g_kSetManager._sets["S1"]
    ship = ShipClass()
    ship.SetName("Ship")
    s.AddObjectToSet(ship, "Ship")
    got = [o for o, _hd in _h.combat_roster("rocks")]
    assert got == [rocks[0], rocks[2], rocks[1]]


def test_immobile_rock_stays():
    a, b, c = _scene()
    a.SetStatic(1)
    p0 = _pose(a)
    nm.reset()
    rock_motion.tick_all(DT)
    assert _pose(a) == p0
    assert _pose(c) != _pose(a)
