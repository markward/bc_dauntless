from tests.helpers import sub_members as _sm
import App
from engine.appc import warp
from engine.appc.sets import SetClass_Create
from tests.helpers import ship_members


def _make_set(name, with_player_start=True):
    """Build a registered set with a 'Player Start' waypoint."""
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    if with_player_start:
        wp = App.Waypoint_Create("Player Start", name, None)
        wp.SetTranslateXYZ(10.0, 20.0, 30.0)
        wp.Update(0)
    return s


def setup_function(_):
    # fresh set manager + registry per test
    App.g_kSetManager._sets.clear()
    warp.configure_warp_hooks(realize=None, teardown=None)
    # Reset VFX config so these instant-path tests aren't affected by a
    # flythrough configured in another test module (module-level singletons).
    warp.configure_warp_vfx(start=None, stop=None, enabled=None, vantage_of=None)


def test_change_rendered_set_loads_and_switches(monkeypatch):
    # A fake destination module that registers a set on Initialize().
    import types, sys
    mod = types.ModuleType("FakeSys.Dest")
    def Initialize():
        _make_set("Dest")
    mod.Initialize = Initialize
    sys.modules["FakeSys.Dest"] = mod
    act = warp.ChangeRenderedSetAction_Create("FakeSys.Dest")
    act.Play()
    assert App.g_kSetManager.GetSet("Dest") is not None
    assert App.g_kSetManager.GetRenderedSet().GetName() == "Dest"


def test_warp_sequence_moves_player_and_leaves_source_standing(monkeypatch):
    import types, sys
    src = _make_set("Source")
    player = App.ShipClass_Create()
    player.SetName("player")
    src.AddObjectToSet(player, "player")
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: player)

    mod = types.ModuleType("FakeSys.Dest2")
    mod.Initialize = lambda: _make_set("Dest2")
    sys.modules["FakeSys.Dest2"] = mod

    seq = warp.WarpSequence_Create(player, "FakeSys.Dest2", 5.0, "Player Start")
    seq.Play()

    assert App.g_kSetManager.GetSet("Source") is src           # source stands
    assert src.GetObject("player") is None                     # but empty of us
    dest = App.g_kSetManager.GetSet("Dest2")
    assert dest.GetObject("player") is player                  # player moved in
    assert App.g_kSetManager.GetRenderedSet().GetName() == "Dest2"
    # placed at Player Start
    loc = player.GetWorldLocation()
    assert abs(loc.x - 10.0) < 1e-3


def _player_in_set(name):
    src = _make_set(name)
    player = App.ShipClass_Create()
    player.SetName("player")
    src.AddObjectToSet(player, "player")
    return player, src


def test_none_destination_is_noop():
    # A None warp destination => harmless no-op: no exception, player stays in
    # its current set, no rendered-set crash. Mirrors BC's pcDestModule guard.
    player, src = _player_in_set("Home")
    warp.WarpSequence_Create(player, None).Play()
    assert App.g_kSetManager.GetSet("Home") is src        # source intact
    assert src.GetObject("player") is player              # player unmoved


def test_empty_destination_is_noop():
    player, src = _player_in_set("Home2")
    warp.WarpSequence_Create(player, "").Play()
    assert App.g_kSetManager.GetSet("Home2") is src
    assert src.GetObject("player") is player


def test_whitespace_destination_is_noop():
    player, src = _player_in_set("Home3")
    warp.WarpSequence_Create(player, "   ").Play()
    assert App.g_kSetManager.GetSet("Home3") is src
    assert src.GetObject("player") is player


def test_bad_module_still_raises():
    # Fail loud: a non-empty but unimportable module must still raise.
    player, _ = _player_in_set("Home4")
    import pytest
    with pytest.raises(Exception):
        warp.WarpSequence_Create(player, "FakeSys.DoesNotExist").Play()


def test_warp_silences_looping_weapon_sfx():
    # A phaser bank firing at the moment of warp must be StopFiring()'d so its
    # looped SFX doesn't carry into the new system. (T20 slice 20-G5a fix
    # round 1: the silence is C and, by option A, walks only a real
    # ShipSubsystem's banks -- travel_native.h silence_ship_weapons; the
    # duck system this test used to install was skipped, so the test was
    # re-anchored on a real PhaserSystem with a real PhaserBank, its stop
    # seen as the bank's firing state.)
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    import types, sys
    src = _make_set("SrcW")
    player = App.ShipClass_Create()
    player.SetName("player")
    src.AddObjectToSet(player, "player")
    system = PhaserSystem("Phasers")
    bank = PhaserBank("Phaser bank")
    system.AddChildSubsystem(bank)
    ship_members.put(player, _phaser_system=system)
    _sm.put(bank, _firing=True)
    assert bank.IsFiring()

    mod = types.ModuleType("FakeSys.DestW")
    mod.Initialize = lambda: _make_set("DestW")
    sys.modules["FakeSys.DestW"] = mod

    warp.WarpSequence_Create(player, "FakeSys.DestW", 0.0, "Player Start").Play()
    assert not bank.IsFiring()  # phaser loop silenced on warp out


def test_depart_parks_player_in_transit_and_leaves_source_standing(monkeypatch):
    # At burst, _WarpDepartAction must: move the player into the empty transit
    # set, make it the rendered set, and drop the source system's render
    # instances (so its sun stops lighting the scene during transit) without
    # deleting the source set itself.
    src = _make_set("SrcDepart")
    player = App.ShipClass_Create()
    player.SetName("player")
    src.AddObjectToSet(player, "player")
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: player)
    enemy = App.ShipClass_Create()
    enemy.SetName("enemy")
    src.AddObjectToSet(enemy, "enemy")

    warp._WarpDepartAction(src, player).Play()

    assert App.g_kSetManager.GetSet("SrcDepart") is src        # source stands
    assert src.GetObject("enemy") is enemy                     # and keeps its ships
    transit = App.g_kSetManager.GetSet(warp._WARP_TRANSIT_SET_NAME)
    assert transit is not None                                 # transit set made
    assert transit.GetObject("player") is player               # player parked here
    assert App.g_kSetManager.GetRenderedSet() is transit       # and it's rendered


def test_depart_then_arrive_leaves_the_warp_set_standing_and_empty():
    # The full flythrough chain: after the destination swap + placement, the
    # arrive-finalize must NOT delete the (persistent, BC-owned) warp set --
    # only the player leaves it, empty or not depending on what a mission
    # parked there -- and must not double-tear the already-gone source.
    import types, sys
    src = _make_set("SrcFull")
    player = App.ShipClass_Create()
    player.SetName("player")
    src.AddObjectToSet(player, "player")

    mod = types.ModuleType("FakeSys.DestFull")
    mod.Initialize = lambda: _make_set("DestFull")
    sys.modules["FakeSys.DestFull"] = mod

    warp._WarpDepartAction(src, player).Play()
    warp.ChangeRenderedSetAction_Create("FakeSys.DestFull").Play()
    warp._PlacePlayerAction(player, "DestFull", "Player Start").Play()
    warp._ArriveFinalizeAction(src, player).Play()

    transit = App.g_kSetManager.GetSet(warp._WARP_TRANSIT_SET_NAME)
    assert transit is not None                                    # warp set stands
    assert transit.GetObject("player") is None                    # player left it
    dest = App.g_kSetManager.GetSet("DestFull")
    assert dest.GetObject("player") is player                            # player arrived


def test_warp_clears_all_targets(monkeypatch):
    # Engaging warp must drop the player's current target + subsystem lock and
    # the persistent hint — nothing to target once we leave the system.
    #
    # Warp does NOT clear the target-list ROWS any more, and must not: list
    # membership is derived from the player's containing set every frame, so
    # it empties in transit and refills from the destination on its own. What
    # is asserted here instead is that the derived ANSWER has changed — the
    # enemy left behind is no longer a contact. The list-emptying itself is
    # covered by tests/integration/test_target_list_follows_player_system.py.
    import types, sys
    from engine.appc import target_menu
    from engine.appc.perception import Contact, contacts_for

    def _listed(*ships):
        """set_contacts takes perception.Contact records, not bare ships — the
        menu derives the listing from the record's `targetable`."""
        return [Contact(ship=s, surface_gu=0.0,
                        perceivable=True, targetable=True) for s in ships]

    menu = target_menu.STTargetMenu_CreateW("targets")
    src = _make_set("SrcT")
    player = App.ShipClass_Create()
    player.SetName("player")
    src.AddObjectToSet(player, "player")
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: player)

    enemy = App.ShipClass_Create()
    enemy.SetName("enemy")
    src.AddObjectToSet(enemy, "enemy")
    player.SetTarget(enemy)
    player.SetTargetSubsystem(object())
    menu.set_contacts(_listed(enemy))
    menu._persistent_target_name = "enemy"
    assert len(_sm.get(menu, '_children')) == 1

    mod = types.ModuleType("FakeSys.DestT")
    mod.Initialize = lambda: _make_set("DestT")
    sys.modules["FakeSys.DestT"] = mod

    warp.WarpSequence_Create(player, "FakeSys.DestT", 0.0, "Player Start").Play()

    assert player.GetTarget() is None            # current target dropped
    assert player.GetTargetSubsystem() is None   # subsystem lock dropped
    assert contacts_for(player) == ()            # enemy left behind is no contact
    # Persistent hint cleared — warp.py calls the published
    # ClearPersistentTarget(); the unpublished Set/Get accessors are gone, so
    # the slot is seeded and read directly here.
    assert menu._persistent_target_name is None
