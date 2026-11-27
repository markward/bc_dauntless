"""The test helpers that make a fresh world -- `tests/helpers/fresh_world.
_fresh_world` and the collision differential's `collision_diff.fresh_world`
-- release the previous world's sets, as a mission swap does (native App
layer Stage 4d, Task 9; found in Task 8; collision_diff in the final fix
wave).

It used to drop the sets (`_sets.clear()`) without deleting them, so every
object of a test's first load stayed in the strong id registry -- with its
AI tree, native combat row and part slots -- through the second load
(headless_mission.load calls it; a differential's two arms load twice).
The load's own reset_sdk_globals then ran DeleteAllSets on an empty set
manager, releasing nothing. A swap deletes them
(SetManager.DeleteAllSets: forget_deleted_with_sets releases every id).
"""
import gc
import weakref

import pytest

import App

from engine.core import ids
from tests.helpers import collision_diff
from tests.helpers.fresh_world import _fresh_world

#: Every helper that makes a fresh world (a differential arm's or a load's).
_HELPERS = pytest.mark.parametrize(
    "fresh", [_fresh_world, collision_diff.fresh_world],
    ids=["fresh_world", "collision_diff"])


@_HELPERS
def test_a_fresh_world_releases_the_previous_worlds_ships(fresh):
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "FreshWorldOld")
    ship = App.ShipClass_Create("Old Ship")
    pSet.AddObjectToSet(ship, "Old Ship")
    sid = ship.GetObjID()
    assert ids.get_object_by_id(sid) is ship

    fresh()

    assert App.g_kSetManager.GetSet("FreshWorldOld") is None
    assert ids.get_object_by_id(sid) is None   # released, as a swap does
    import _dauntless_host
    assert _dauntless_host.object_is_deleted(ship)
    ref = weakref.ref(ship)
    del ship, pSet
    gc.collect()
    assert ref() is None


class _Finaliser:
    """A cycle with the ship and a __del__, as an SDK condition script of
    the ship's AI is (ConditionSingleShieldBelow.__del__ looks its ship up
    BY NAME and acts on whatever ship has that name when it runs)."""

    def __init__(self, ship, log):
        self.ship = ship
        self.log = log
        ship.__dict__["_fresh_world_probe"] = self

    def __del__(self):
        self.log.append("finalised")


@_HELPERS
def test_the_previous_worlds_finalisers_run_in_the_fresh_world_call(fresh):
    """Collected while the fresh world is made, before the next load builds
    ships with the same names, never by a later cyclic collection inside
    that world."""
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "FreshWorldOld")
    ship = App.ShipClass_Create("Old Ship")
    pSet.AddObjectToSet(ship, "Old Ship")
    log = []
    _Finaliser(ship, log)
    del ship, pSet
    gc.disable()            # no automatic collection can do it for us
    try:
        fresh()
        assert log == ["finalised"]
    finally:
        gc.enable()


@_HELPERS
def test_a_fresh_world_forgets_the_mission_scoped_state(fresh):
    """What a swap forgets (host_loop.reset_mission_state) is forgotten:
    here a condition event the old world queued for the next tick
    boundary, which must not be posted into the new one."""
    import _dauntless_host as _h
    _h.tickq_post_condition(("stale", "old world"))
    fresh()
    assert _h.tickq_snapshot("conditions") == []
