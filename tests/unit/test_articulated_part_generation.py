"""The rig snapshot store's generation (articulated_part.generation): bumped
wherever `_BY_LEAF` changes (snapshot_for_leaf, reset, restore).

The rigless memo that cached against it (`_rigless_key` / `_rigless_gen`)
is gone since native App layer Stage 3c Task 13: a ship with a row is
articulated natively (a rig-less leaf is a C++ lookup), and a spawn's bump
makes no ship run the Python tick_ship
(tests/unit/test_articulation_native_state.py
::test_spawn_does_not_tick_every_ship_in_python).
"""
import App
import pytest

from engine.appc import articulated_part

LEAF = "riglesscachetest"


@pytest.fixture(autouse=True)
def _clean():
    articulated_part.reset()
    yield
    articulated_part.reset()


def test_a_new_snapshot_bumps_the_generation():
    before = articulated_part.generation()
    p = articulated_part.ArticulatedPartProperty_Create("left wing")
    p.SetStateAngle("cruise", 10.0)
    App.g_kModelPropertyManager.RegisterLocalTemplate(p)
    articulated_part.snapshot_for_leaf(LEAF)
    assert articulated_part.generation() != before


def test_reset_is_seen():
    before = articulated_part.generation()
    articulated_part.reset()
    assert articulated_part.generation() != before


def test_a_stats_style_restore_is_seen():
    before = articulated_part.generation()
    snapshot = dict(articulated_part._BY_LEAF)
    articulated_part.restore(snapshot)
    assert articulated_part.generation() != before
