"""The articulation piece of the native subsystem stage (native App layer
Stage 3c, Task 12; subsystem_step.h THE ARTICULATION PIECE,
articulation_step.h): ``articulation.tick_ship`` ported to C++, run as each
ship's last piece. A ship with a row never runs the Python tick_ship: a
rigged ship's parts swing natively (its pose state owned by its C++ row
since Task 13, read through the getters), a rigless one costs nothing, and
a rig that
appears or goes at runtime (a generation bump, as every ship spawn makes)
is picked up or dropped with no Python step. Bit-exactness against the
frozen oracle: tests/integration/test_native_articulation_differential.py.
"""
import random

import App
import pytest

from engine.appc import articulated_part, articulation, effect_queue
from engine.appc import native_combat as nc
from engine.appc import native_subsystems
from engine.appc.ship_iter import iter_non_rock_ships
from engine.core import loop as game_loop
from tests.helpers import bc_assets, headless_mission

SHIPS = 3


@pytest.fixture(autouse=True)
def _clean():
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    nc.reset()
    yield
    nc.reset()


def _world(mp):
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", "2")
    App.g_kTimerManager._time = 0.0
    random.seed(0)
    headless_mission.clear_in_flight()
    headless_mission.load("engine.dev_missions.combat_stress")
    nc.configure({})
    ships = list(iter_non_rock_ships())
    assert len(ships) == SHIPS
    return ships


def _spy(mp):
    calls = []
    real = articulation.tick_ship

    def tick_ship(ship, dt, _real=real):
        calls.append(ship.GetName())
        return _real(ship, dt)
    mp.setattr(articulation, "tick_ship", tick_ship)
    return calls


def _tick(n=1):
    for _ in range(n):
        App.g_kTimerManager._time += game_loop.TICK_DELTA
        game_loop._update_ship_subsystems()
        effect_queue.boundary()


def _add_rig(leaf):
    part = articulated_part.ArticulatedPartProperty_Create("test wing")
    part.SetStateAngle("cruise", 10.0)
    part.SetStateAngle("red", 40.0)
    articulated_part.restore({**articulated_part._BY_LEAF, leaf: (part,)})


def _rigged(ship):
    return bool(articulation.rig_for(articulation.leaf_for(ship)))


def test_rigged_ships_swing_natively_and_rigless_ones_cost_nothing(
        monkeypatch):
    ships = _world(monkeypatch)
    calls = _spy(monkeypatch)
    snap = dict(articulated_part._BY_LEAF)
    leaves = [articulation.leaf_for(s) for s in ships]
    assert len(set(leaves)) >= 2, leaves
    _add_rig(leaves[0])
    try:
        rigged = [s for s in ships if _rigged(s)]
        rigless = [s for s in ships if not _rigged(s)]
        assert rigged and rigless, "the scene needs both kinds of ship"
        native_subsystems.reset_counts()
        _tick(4)
        counts = native_subsystems.counts()
        assert calls == []      # no Python tick_ship for a ship with a row
        assert counts["articulation"] == 4 * len(rigged), counts
        for ship in rigged:
            # Its part is on its way (the getters read the owned native
            # state), and the mirror's table says so.
            assert "test wing" in ship._articulation_poses
            assert "test wing" in ship._articulation_transitions
            assert _h_row(ship)["has_posed_parts"] == 1
        for ship in rigless:
            # Never stepped (tick_ship's "no parts" return): the row's
            # state has neither dict, and no pose table.
            import _dauntless_host as _h
            poses_set, trs_set, bad, poses, trs = _h.combat_art_state(
                ship.__dict__["_nslot"])
            assert (poses_set, trs_set, bad, poses, trs) == (
                False, False, False, [], []), ship.GetName()
            assert _h_row(ship)["has_posed_parts"] == 0
    finally:
        articulated_part.restore(snap)


def _h_row(ship):
    import _dauntless_host as _h
    return _h.combat_dump(ship.__dict__["_nslot"])


def test_a_rig_added_or_removed_at_runtime_needs_no_python_step(
        monkeypatch):
    ships = _world(monkeypatch)
    calls = _spy(monkeypatch)
    ship = next(s for s in ships if not _rigged(s))
    _tick(3)
    leaf = articulation.leaf_for(ship)
    snap = dict(articulated_part._BY_LEAF)
    try:
        _add_rig(leaf)          # a generation bump, as a ship spawn makes
        assert _rigged(ship)
        _tick(2)
        assert "test wing" in ship._articulation_poses
        moving = dict(ship._articulation_poses)
    finally:
        articulated_part.restore(snap)
    # The rig is gone again: the part holds where it was, as tick_ship's
    # "no parts" return left it.
    _tick(3)
    assert ship._articulation_poses == moving
    assert calls == []
