"""A rock's drift and spin: kernel M's drift step over the native rock
roster (``rocks.motion.tick_all``, ``gl.rock_motion``; native App layer
Stage 3e Task 11 retargeted these from the deleted Python step)."""
import math

import pytest

import App
from engine.appc import native_motion as nm
from engine.appc.math import TGPoint3
from engine.appc.objects import PhysicsObjectClass
from engine.rocks import motion as rock_motion
from tests.unit.test_rock_class import _make


@pytest.fixture(autouse=True)
def _sets():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


def _step(rock, dt):
    """One rock drift stage of `dt` with `rock` in a set of its own; the
    rock is never refused (it would hold still)."""
    if not App.g_kSetManager._sets:
        pSet = App.SetClass_Create()
        pSet.SetName("Rocks")
        pSet.AddObjectToSet(rock, "Rock")
        App.g_kSetManager._sets["Rocks"] = pSet
    nm.reset()
    rock_motion.tick_all(dt)
    refusals = nm.counts()["motion_refusals"]
    assert not any(refusals.values()), refusals


def test_rock_drifts_by_velocity():
    rock = _make(App.GENUS_ASTEROID)
    rock.SetTranslateXYZ(0.0, 0.0, 0.0)
    rock.SetVelocity(TGPoint3(5.0, 0.0, 0.0))
    for _ in range(60):
        _step(rock, 1.0 / 60.0)
    assert abs(rock.GetTranslate().x - 5.0) < 1e-6


def test_static_rock_never_moves():
    rock = _make(App.GENUS_ASTEROID)
    rock.SetStatic(1)
    rock.SetVelocity(TGPoint3(5.0, 0.0, 0.0))
    _step(rock, 1.0)
    assert rock.GetTranslate().x == 0.0


def test_model_space_spin_is_about_body_axis():
    rock = _make(App.GENUS_ASTEROID)
    # Pitch the rock 90 deg about world X, so body-Z points along world -Y.
    R = App.TGMatrix3(); R.MakeRotation(math.pi / 2, TGPoint3(1, 0, 0))
    rock.SetMatrixRotation(R)
    rock.SetAngularVelocity(TGPoint3(0.0, 0.0, 1.0),
                            PhysicsObjectClass.DIRECTION_MODEL_SPACE)
    _step(rock, 0.5)
    # Spinning about BODY Z leaves body Z (the column) unchanged.
    z = rock.GetWorldRotation().GetCol(2)
    assert abs(z.y - R.GetCol(2).y) < 1e-6
    assert abs(z.z - R.GetCol(2).z) < 1e-6


def test_world_space_spin_is_about_world_axis():
    rock = _make(App.GENUS_ASTEROID)
    R = App.TGMatrix3(); R.MakeRotation(math.pi / 2, TGPoint3(1, 0, 0))
    rock.SetMatrixRotation(R)
    rock.SetAngularVelocity(TGPoint3(0.0, 0.0, 1.0))   # default world space
    _step(rock, 0.5)
    # Spinning about WORLD Z moves body-Y (which pointed along world +Z) nowhere.
    y = rock.GetWorldRotation().GetCol(1)
    assert abs(y.z - R.GetCol(1).z) < 1e-6
