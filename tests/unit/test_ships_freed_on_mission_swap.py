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
import _dauntless_host as _h_obj  # the native record (C runtime phase 2 Task 8)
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
from tests.helpers import ai_fields
from tests.helpers import event_posts


@pytest.fixture(autouse=True)
def _clean():
    yield
    _forget_world()
    App.g_kSetManager._sets.clear()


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

    def spy(evt, _orig):
        posted.append(evt.GetEventType())
        return _orig(evt)
    event_posts.observe(monkeypatch, spy)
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


# ── SDK DeleteSet mid-mission (E8M2.py:1613-1615: "we won't be returning") ──

def _mid_mission():
    """The player in a live set, and a second set the mission deletes."""
    App.g_kSetManager._sets.clear()
    here = SetClass_Create()
    App.g_kSetManager.AddSet(here, "Here")
    player = _ship(here, "player")
    away = SetClass_Create()
    App.g_kSetManager.AddSet(away, "Away")
    return player, away


def test_a_mid_mission_delete_set_drops_a_queued_effect_for_its_ship():
    """No swap: the effect queue is not reset. A ship deleted with its set is
    gone (THE GONE-OBJECT RULE, the C drain's: effect_drain.h), so what its last
    tick queued -- here the death check of a zeroed critical hull -- is not
    delivered at the next boundary."""
    from engine.appc import effect_queue, ship_death, subsystem_cascade
    from engine.appc.subsystems import HullSubsystem
    _player, away = _mid_mission()
    ship = _ship(away, "Doomed")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    hull.SetCritical(1)
    ship.SetHull(hull)
    hull.SetCondition(0.0)
    assert not ship.IsDying()
    try:
        App.g_kSetManager.DeleteSet("Away")
        effect_queue.boundary()
        assert not ship.IsDying()
    finally:
        effect_queue.reset()
        subsystem_cascade.reset()
        ship_death.reset()


def test_a_released_ship_stays_listed_in_its_dead_set():
    """Released (id gone, marked gone), but -- unlike DeleteObjectFromSet --
    still listed in the dead set with that set as its containing set: a
    deleted set keeps answering like its dict (test_set_index ruling) and
    `_objects` has one writer, so the two stay consistent."""
    _player, away = _mid_mission()
    ship = _ship(away, "Gone")
    App.g_kSetManager.DeleteSet("Away")
    assert ids.get_object_by_id(ship.GetObjID()) is None
    assert _h_obj.object_is_deleted(ship) is True
    assert away.GetObject("Gone") is ship
    assert ship.GetContainingSet() is away


def test_a_ship_moved_to_another_set_is_not_released_with_the_old_one():
    """Left in the old set's list under its old name but contained by
    another set: not this set's to delete."""
    _player, away = _mid_mission()
    ship = _ship(away, "Mover")
    other = SetClass_Create()
    App.g_kSetManager.AddSet(other, "Other")
    other.AddObjectToSet(ship, "Mover")
    assert away.GetObject("Mover") is ship
    App.g_kSetManager.DeleteSet("Away")
    assert ids.get_object_by_id(ship.GetObjID()) is ship
    assert ship in ship_lifecycle._live
    assert ship.GetContainingSet() is other


def _dest_module(name):
    import sys
    import types

    def init():
        s = SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
        wp = App.Waypoint_Create("Player Start", name, None)
        wp.SetTranslateXYZ(10.0, 20.0, 30.0)
        wp.Update(0)
    mod = types.ModuleType("FakeSys." + name)
    mod.Initialize = init
    sys.modules["FakeSys." + name] = mod
    return "FakeSys." + name


class _Leaf:
    def Update(self):
        return 0

    def GotFocus(self):
        pass

    def LostFocus(self):
        pass


def test_a_ship_warping_out_when_its_set_is_deleted_arrives_intact(
        monkeypatch):
    """E8M2: Matan's Keldon is given WarpToOD1AI (E8M2.py:2892); if the
    player reaches OD1 while it is still departing, its set is deleted under
    it. Its playing WarpSequence owns it -- it is in transit, and arrives as
    before, with its AI and its id. A ship of the same set that is not
    warping is released."""
    import sys
    from engine.appc import warp
    from engine.appc.ai import PlainAI_Create
    player, away = _mid_mission()
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: player)
    keldon = _ship(away, "Keldon")
    ai = PlainAI_Create(keldon, "Leaf")
    ai_fields.set(ai, "_script_instance", _Leaf())
    keldon.SetAI(ai)
    bystander = _ship(away, "Bystander")
    dest = _dest_module("OD1Like")
    # The timed flythrough holds the warp open (as in the game).
    warp.configure_warp_vfx(
        enabled=lambda: True, start=lambda *a, **k: None, stop=lambda: None,
        vantage_of=lambda key: None)
    try:
        warp.WarpSequence_Create(keldon, dest, 0.0, "Player Start").Play()
        assert away.GetObject("Keldon") is keldon      # still aligning
        App.g_kSetManager.DeleteSet("Away")
        assert ids.get_object_by_id(bystander.GetObjID()) is None
        assert ids.get_object_by_id(keldon.GetObjID()) is keldon
        step = 1.0 / 60.0
        for _ in range(int((_h_obj.WARP_T_ALIGN_MAX + warp._T_BASE + 1.0)
                           / step)):
            App.g_kTimerManager.tick(step)
        arrived = App.g_kSetManager.GetSet("OD1Like")
        assert arrived.GetObject("Keldon") is keldon
        assert keldon.GetContainingSet() is arrived
        assert keldon.GetAI() is ai
        assert ids.get_object_by_id(keldon.GetObjID()) is keldon
        assert keldon in ship_lifecycle._live
    finally:
        warp.configure_warp_vfx(start=None, stop=None, enabled=None,
                                vantage_of=None)
        sys.modules.pop(dest, None)


# ── Sequences still playing at a swap (fix wave, final review) ──────────────

@pytest.fixture
def held_warps():
    """The timed flythrough, so a warp stays playing (as in the game)."""
    import sys
    from engine.appc import warp
    warp.configure_warp_vfx(
        enabled=lambda: True, start=lambda *a, **k: None, stop=lambda: None,
        vantage_of=lambda key: None)
    made = []

    def start(ship, name):
        dest = _dest_module(name)
        made.append(dest)
        seq = warp.WarpSequence_Create(ship, dest, 0.0, "Player Start")
        seq.Play()
        assert seq.IsPlaying()
        return seq
    yield start
    warp.configure_warp_vfx(start=None, stop=None, enabled=None,
                            vantage_of=None)
    for dest in made:
        sys.modules.pop(dest, None)


def test_the_dev_swap_stops_an_npcs_warp_and_frees_it(held_warps):
    """A sequence playing when the dev swap drops every timer is dead: it
    leaves the id registry, and no longer keeps its ship alive."""
    App.g_kSetManager._sets.clear()
    region = SetClass_Create()
    App.g_kSetManager.AddSet(region, "Region")
    npc = _ship(region, "Leaver")
    seq = held_warps(npc, "Elsewhere")
    seq_id = seq.GetObjID()
    refs = [weakref.ref(npc), weakref.ref(seq)]
    del npc, seq, region
    _dev_swap()
    _set_current_game(None)
    assert ids.get_object_by_id(seq_id) is None
    _collect()
    assert [r() for r in refs if r() is not None] == []


def test_a_mission_change_stops_an_npcs_warp_and_keeps_the_players(
        held_warps):
    """The campaign change keeps the player's warp (the one carrying it
    across, mission_change._survivor_ids) and stops every other: an NPC
    warping out of a deleted set is freed with its sequence."""
    _game, player, _bridge = _world()
    _install("_t.Old", Terminate=lambda m: None)
    _install("_t.New", Initialize=lambda m: None)
    old = App.g_kSetManager.GetSet("Beol4")
    npc = _ship(old, "Leaver")
    npc_seq = held_warps(npc, "Elsewhere")
    player_seq = held_warps(player, "Next")
    npc_seq_id = npc_seq.GetObjID()
    refs = [weakref.ref(npc), weakref.ref(npc_seq)]
    mcf._ADDED_SETS[:] = [s for s in mcf._ADDED_SETS if s is not old]
    del npc, npc_seq, old
    assert mission_change.change(mission="_t.New") is True
    assert ids.get_object_by_id(npc_seq_id) is None
    assert player_seq.IsPlaying()
    assert ids.get_object_by_id(player_seq.GetObjID()) is player_seq
    assert ids.get_object_by_id(player.GetObjID()) is player
    _collect()
    assert [r() for r in refs if r() is not None] == []


def test_a_spared_ship_whose_warp_aborts_is_released(held_warps):
    """Spared because its warp owned it; the warp aborts before it leaves
    the deleted set, so nothing will ever carry it out: released then, as
    it would have been at the delete."""
    _player, away = _mid_mission()
    keldon = _ship(away, "Keldon")
    seq = held_warps(keldon, "OD1Like")
    App.g_kSetManager.DeleteSet("Away")
    assert ids.get_object_by_id(keldon.GetObjID()) is keldon
    seq.Abort()
    assert ids.get_object_by_id(keldon.GetObjID()) is None
    assert _h_obj.object_is_deleted(keldon) is True
    assert keldon not in ship_lifecycle._live


def test_the_dev_loader_lets_the_old_game_go(monkeypatch):
    """The dev loader (the picker's swap, the headless harness:
    host_loop._init_mission) builds a new Game, Episode and Mission. The
    old ones left the id registry with nothing else: the old Game still
    held its player, and through the player's dead set the whole old world
    lived on."""
    from engine import host_loop
    old_game, player, _bridge = _world()
    old_ep = old_game.GetCurrentEpisode()
    old_mis = old_ep.GetCurrentMission()
    region = App.g_kSetManager.GetSet("Beol4")
    npc = _ship(region, "Old NPC")
    player_set = SetClass_Create()
    App.g_kSetManager.AddSet(player_set, "Home")
    App.WarpSequence_GetWarpSet().RemoveObjectFromSet("player")
    player_set.AddObjectToSet(player, "player")
    _install("_t.New", Initialize=lambda m: None)
    gone_ids = [o.GetObjID() for o in (old_game, old_ep, old_mis)]
    refs = [weakref.ref(o) for o in (old_game, old_ep, old_mis, player, npc)]
    mcf._ADDED_SETS[:] = []
    del old_game, old_ep, old_mis, player, npc, region, player_set, _bridge
    host_loop._init_mission("_t.New")
    for oid in gone_ids:
        assert ids.get_object_by_id(oid) is None
    _set_current_game(None)
    _collect()
    assert [type(r()).__name__ for r in refs if r() is not None] == []
