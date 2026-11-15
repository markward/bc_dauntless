"""A mission swap releases the ships of the sets it deletes (native App layer
Stage 4c fixes, Task 4; found in Task 3).

Neither swap deleted a set's objects: the campaign change
(mission_change._clear_for_next_mission) DeleteSets every set it does not
carry over, the dev swap (reset_sdk_globals) empties the set manager, and
both only dropped the set. So every ship of the old mission stayed in the
strong id registry (GetObjectByID still found it, with its AI tree), and a
campaign change also left it in ship_lifecycle._live. An object deleted with
its set is now released as DeleteObjectFromSet releases it (forget_deleted:
AI torn down, id released, every engine registry dropped) -- without the
delete notice: the swap posts no events, as before.

The campaign change carries the player in the persistent "warp" set and the
bridge set over: those are untouched.
"""
import gc
import weakref

import pytest

import App

from engine.appc import ship_lifecycle
from engine.appc.sets import SetClass_Create
from engine.core import ids, mission_change
from engine.core.game import _set_current_game
from tests.helpers import mission_change_fixtures as mcf
from tests.helpers.mission_change_fixtures import (
    _forget_world, _install, _world)


@pytest.fixture(autouse=True)
def _clean():
    yield
    _forget_world()


def _collect():
    from engine.appc import native_combat as nc
    gc.collect()
    nc.drain()
    gc.collect()


def _ship(pSet, name):
    ship = App.ShipClass_Create(name)
    pSet.AddObjectToSet(ship, name)
    return ship


def _events(monkeypatch):
    """Every event type posted from here on."""
    posted = []
    real = App.g_kEventManager.AddEvent

    def spy(evt):
        posted.append(evt.GetEventType())
        return real(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", spy)
    return posted


def test_a_mission_change_releases_the_deleted_sets_ships(monkeypatch):
    _game, player, bridge = _world()
    _install("_t.Old", Terminate=lambda m: None)
    _install("_t.New", Initialize=lambda m: None)
    old = App.g_kSetManager.GetSet("Beol4")
    gone = [_ship(old, "Beol A"), _ship(old, "Beol B")]
    officer = _ship(bridge, "Bridge Thing")
    gone_ids = [s.GetObjID() for s in gone] + [old.GetObjID()]
    assert all(s in ship_lifecycle._live for s in gone)
    refs = [weakref.ref(o) for o in gone + [old]]
    # The fixture's own list of the sets it added holds the old set.
    mcf._ADDED_SETS[:] = [s for s in mcf._ADDED_SETS if s is not old]
    del old, gone
    posted = _events(monkeypatch)
    assert mission_change.change(mission="_t.New") is True
    for oid in gone_ids:
        assert ids.get_object_by_id(oid) is None
    _collect()
    assert [r() for r in refs if r() is not None] == []
    # Carried over: the player in "warp", the bridge set's objects.
    assert ids.get_object_by_id(player.GetObjID()) is player
    assert ids.get_object_by_id(officer.GetObjID()) is officer
    assert player in ship_lifecycle._live and officer in ship_lifecycle._live
    assert player.GetContainingSet() is App.WarpSequence_GetWarpSet()
    assert officer.GetContainingSet() is bridge
    assert ids.get_object_by_id(bridge.GetObjID()) is bridge
    assert App.ET_DELETE_OBJECT_PUBLIC not in posted


def _dev_swap():
    from engine.host_loop import HostController, MissionSession

    class _StubLoader:
        def load(self, name):
            return MissionSession(mission_name=name)

    class _FakeRenderer:
        def destroy_instance(self, iid):
            pass

    h = HostController()
    h.renderer = _FakeRenderer()
    h.loader = _StubLoader()
    h.session = MissionSession(mission_name="prev")
    h.swap_mission("Next.Mission")
    h._drain_pending_swap()


def test_the_dev_mission_swap_releases_every_sets_ships(monkeypatch):
    """The dev swap deletes every set: every ship in one is released."""
    App.g_kSetManager._sets.clear()
    region = SetClass_Create()
    App.g_kSetManager.AddSet(region, "Region")
    gone = [_ship(region, "R A"), _ship(region, "R B"),
            _ship(App.WarpSequence_GetWarpSet(), "Warping")]
    gone_ids = [s.GetObjID() for s in gone] + [region.GetObjID()]
    refs = [weakref.ref(o) for o in gone + [region]]
    del region, gone
    posted = _events(monkeypatch)
    _dev_swap()
    _set_current_game(None)
    for oid in gone_ids:
        assert ids.get_object_by_id(oid) is None
    _collect()
    assert [r() for r in refs if r() is not None] == []
    assert App.ET_DELETE_OBJECT_PUBLIC not in posted
