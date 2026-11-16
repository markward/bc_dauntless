"""The per-tick ship list (host_loop._all_ships_for_tick, sim.ship_list) is
the native Ships roster, equal to list(iter_ships()) in order and
multiplicity (native App layer Stage 4c Task 2; spec
docs/superpowers/specs/2026-11-15-native-app-stage4c-rosters-design.md R1,
R4: iter_ships stays as the frozen oracle).

A combat_stress build with the cases the roster must keep: a rock (a ship
kind, listed), a _NamedStub member (never listed), a ship under a second
name in its own set and in another set (listed per entry), a ship with no
mirror row (R3: listed, handle -1). The door-op scenes are in
tests/unit/test_set_index.py.
"""
import pytest

import _dauntless_host as _native_host
import App

from engine import host_loop
from engine.appc import effect_queue, set_index, ship_iter
from engine.core.loop import GameLoop
from tests.helpers import bc_assets, headless_mission
from tests.helpers.rowless import forget_row

MISSION = "engine.dev_missions.combat_stress"


def _tick_list(monkeypatch):
    """_all_ships_for_tick() with iter_ships made to raise, and the oracle
    read just before it."""
    want = list(ship_iter.iter_ships())

    def _no_python_walk(*_a, **_k):
        raise AssertionError("the tick list walked iter_ships")
    with monkeypatch.context() as mp:
        mp.setattr(ship_iter, "iter_ships", _no_python_walk)
        mp.setattr(host_loop, "_iter_ships", _no_python_walk, raising=False)
        got = host_loop._all_ships_for_tick()
    assert type(got) is list
    # Built in C (Stage 4d Task 8): the roster's own read, objects only --
    # the (object, handle) pairs' objects, same order and multiplicity.
    pairs = _native_host.combat_roster_objects("ships")
    assert [id(o) for o in got] == [id(o) for o, _h in pairs]
    return got, want


@pytest.fixture
def stress(monkeypatch):
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "4")
    headless_mission.clear_in_flight()
    headless_mission.load(MISSION)
    return App.g_kSetManager.GetSet("QuickBattleRegion")


def test_the_tick_ship_list_is_iter_ships_in_a_combat_stress_build(
        stress, monkeypatch):
    from engine.appc.ships import ShipClass, ShipClass_Create
    from engine.appc.sets import SetClass
    from engine.rocks.rock import RockClass_Create
    pset = stress
    rock = RockClass_Create(1.0, name="Stress Rock")
    pset.AddObjectToSet(rock, "Stress Rock")
    pset.AddObjectToSet(App._NamedStub("Stress Stub"), "Stress Stub")
    ships = [o for o in pset._objects.values() if isinstance(o, ShipClass)]
    assert len(ships) >= 3
    pset.AddObjectToSet(ships[0], "Second Name")
    other = SetClass()
    other.SetName("Stress Other")
    App.g_kSetManager._sets["Stress Other"] = other
    other.AddObjectToSet(ships[1], "Third Name")
    rowless = ShipClass_Create("Rowless")
    other.AddObjectToSet(rowless, "Rowless")
    effect_queue.boundary()  # the load's queued entries first
    forget_row(rowless)  # row-less via forget_rows (3e Task 6): R3
    try:
        got, want = _tick_list(monkeypatch)
        assert [id(o) for o in got] == [id(o) for o in want]
        assert rock in got
        assert sum(o is ships[0] for o in got) == 2
        assert sum(o is ships[1] for o in got) == 2
        assert not any(isinstance(o, App._NamedStub) for o in got)
        assert set_index._handle(rowless) == -1 and rowless in got
        # And after the sim has ticked (deaths, spawns and reclassifications
        # all go through the doors).
        loop = GameLoop(owns_boundary=False)
        for _ in range(3):
            loop.tick()
            got, want = _tick_list(monkeypatch)
            assert [id(o) for o in got] == [id(o) for o in want]
    finally:
        App.g_kSetManager._sets.pop("Stress Other", None)
