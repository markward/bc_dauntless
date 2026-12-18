"""
Integration test: M2Objects ship-creation and affiliation setup.

Verifies:
  1. CreateStartingObjects places real ShipClass objects in the Biranu1 set.
  2. Mission.GetFriendlyGroup() and GetEnemyGroup() contain the expected names.
  3. ShipClass_GetObject can retrieve a created ship from the set.
"""
import sys
import pytest
import App
from engine.core.game import Game, Episode, Mission, _set_current_game
from engine.appc.ships import ShipClass, ShipClass_GetObject

_M2_PREFIXES = ("Custom.Tutorial",)


@pytest.fixture(autouse=True)
def game_context():
    mission = Mission()
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    App.g_kTimerManager._time = 0.0
    App.g_kTimerManager._timers.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
    App.g_kSetManager._sets.clear()
    yield game, episode, mission
    _set_current_game(None)
    App.g_kTimerManager._time = 0.0
    App.g_kTimerManager._timers.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
    App.g_kSetManager._sets.clear()
    _purge_tutorial_modules()


def _purge_tutorial_modules():
    """Drop the tutorial fixture's own modules so each test re-imports
    M2Objects. Only those: shared SDK modules (MissionLib, loadspacehelper,
    the Biranu system, ships.Galaxy) stay. Purging MissionLib split it in
    two for the rest of the process -- every module imported before kept
    the old object (Bridge.HelmMenuHandlers, WarpSequence, ...) -- and the
    per-test reset clears g_dConditionEventTriggers only on the one in
    sys.modules, so a later scene's condition triggers, registered through
    the old one, kept its ships and AI trees alive for good
    (tests/unit/test_ai_freed_after_scene.py failed after this file)."""
    for key in [k for k in sys.modules if k.startswith(_M2_PREFIXES)]:
        del sys.modules[key]


def test_teardown_purge_keeps_shared_sdk_modules():
    import MissionLib
    import loadspacehelper
    before = (MissionLib, loadspacehelper)
    _purge_tutorial_modules()
    assert (sys.modules["MissionLib"], sys.modules["loadspacehelper"]) == before


def test_create_starting_objects_places_ships(game_context):
    _, _, mission = game_context
    import Custom.Tutorial.Episode.M2Objects.M2Objects as M2
    # Pre-create the set (normally done by CreateRegions/SetupSpaceSet)
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Biranu1")

    M2.CreateStartingObjects(mission)

    # Player and two Galaxy ships should be in the set
    player_ship = pSet.GetObject("player")
    galaxy1 = pSet.GetObject("Galaxy 1")
    galaxy2 = pSet.GetObject("Galaxy 2")
    assert isinstance(player_ship, ShipClass)
    assert isinstance(galaxy1, ShipClass)
    assert isinstance(galaxy2, ShipClass)


def test_friendly_group_populated(game_context):
    _, _, mission = game_context
    import Custom.Tutorial.Episode.M2Objects.M2Objects as M2
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Biranu1")

    M2.CreateStartingObjects(mission)

    friendlies = mission.GetFriendlyGroup()
    assert friendlies.IsNameInGroup("player")
    assert friendlies.IsNameInGroup("Galaxy 1")


def test_enemy_group_populated(game_context):
    _, _, mission = game_context
    import Custom.Tutorial.Episode.M2Objects.M2Objects as M2
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Biranu1")

    M2.CreateStartingObjects(mission)

    enemies = mission.GetEnemyGroup()
    assert enemies.IsNameInGroup("Galaxy 2")


def test_ship_class_get_object_finds_ships(game_context):
    _, _, mission = game_context
    import Custom.Tutorial.Episode.M2Objects.M2Objects as M2
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Biranu1")

    M2.CreateStartingObjects(mission)

    pShip = ShipClass_GetObject(pSet, "Galaxy 1")
    assert isinstance(pShip, ShipClass)
    assert pShip.GetName() == "Galaxy 1"


def test_create_regions_creates_biranu1_set(game_context):
    import Custom.Tutorial.Episode.M2Objects.M2Objects as M2
    # CreateRegions -> Biranu.CreateMenus -> Systems.Utils.CreateSystemMenu walks
    # pTacticalControlWindow.FindMenu("Helm").GetSubmenuW("Set Course"). GetSubmenuW
    # is STRICT (returns None for an absent submenu — it does NOT auto-vivify), so
    # build the real Helm > Set Course tree the way production does, by running the
    # SDK's HelmMenuHandlers.CreateMenus(), rather than hand-rolling a bare menu.
    from engine.appc.windows import TacticalControlWindow
    from engine.appc.target_menu import _reset_target_menu_singleton
    TacticalControlWindow._instance = None
    _reset_target_menu_singleton()
    sys.modules.pop("Bridge.HelmMenuHandlers", None)
    sys.modules.pop("HelmMenuHandlers", None)
    import Bridge.HelmMenuHandlers as helm
    helm.CreateMenus()

    M2.CreateRegions()

    pSet = App.g_kSetManager.GetSet("Biranu1")
    assert pSet is not None


def test_setup_ai_does_not_raise(game_context):
    _, _, mission = game_context
    import Custom.Tutorial.Episode.M2Objects.M2Objects as M2
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Biranu1")
    M2.CreateStartingObjects(mission)

    M2.SetupAI()  # must not raise
