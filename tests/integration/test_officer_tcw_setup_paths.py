"""Each officer's SDK TacticalControlWindow Setup/Resize path runs clean.

SDK Tactical/Interface/TacticalControlWindow.Refresh (:298) asks
GetTacticalControlWindowCharacterName (:1758) whose menu is open, through
App.CharacterClass_GetCharacterFromMenu(pMenu), and runs that officer's
Setup<Bridge|Tactical><Officer> (kSetupFunctions, :48). While that App call
was a _NamedStub the name never matched and every Refresh ran Setup*None;
with it real, each officer's own layout code runs, and that code walks the
menu's containing window (GetConceptualParent / GetContainingWindow), the
orders-status panes, the engineering display pane and the radar pane.

Live callers of Refresh: E1M2's DamageDisplay (the tactical tutorial,
E1M2.py:5432/5437), DockWithStarbase.FinishedUndocking on tactical (:264;
E1M1, E6M2), BridgeHandlers.GotFocus (:297). HandleMinimized (:208) has no
SDK registrant, but runs the same Resize functions, so it is driven too.
"""
import pytest

import App
from tests.helpers import headless_mission

OFFICERS = ["Helm", "Tactical", "XO", "Science", "Engineer"]
SETUP = {
    "bridge": {"Helm": "SetupBridgeHelm", "Tactical": "SetupBridgeTactical",
               "XO": "SetupBridgeXO", "Science": "SetupBridgeScience",
               "Engineer": "SetupBridgeEngineer"},
    "tactical": {"Helm": "SetupTacticalHelm",
                 "Tactical": "SetupTacticalTactical",
                 "XO": "SetupTacticalXO", "Science": "SetupTacticalScience",
                 "Engineer": "SetupTacticalEngineer"},
}


def _tcw_module():
    import Tactical.Interface.TacticalControlWindow as T
    return T


def _reset_layout_globals():
    # The SDK module outlives a mission (as in BC); a failed test must not
    # hand the next one an open-menu id.
    T = _tcw_module()
    T.g_idMenuIsUp = App.NULL_ID
    T.g_bIsInRefresh = 0
    T.g_bIsInTacticalEngineering = 0
    T.g_bIsInBridgeTactical = 0
    T.g_sLastSetupFunc = ""       # each test proves its own Refresh ran


def _load(mission):
    _reset_layout_globals()
    headless_mission.load(mission)
    from engine.ui import crew_menu_hotkeys
    from engine.ui.crew_menu_panel import CrewMenuPanel
    tcw = App.TacticalControlWindow_GetTacticalControlWindow()
    crew_menu_hotkeys.wire(tcw, CrewMenuPanel())
    return App.g_kSetManager.GetSet("bridge")


@pytest.fixture
def e1m2():
    yield _load("Maelstrom.Episode1.E1M2.E1M2")
    _reset_layout_globals()


def _show(view):
    from engine.appc.top_window import TopWindow_GetTopWindow
    top = TopWindow_GetTopWindow()
    if view == "bridge":
        top.ForceBridgeVisible()
    else:
        top.ForceTacticalVisible()


# ── Every officer, both views ────────────────────────────────────────────────

@pytest.mark.parametrize("view", ["bridge", "tactical"])
@pytest.mark.parametrize("name", OFFICERS)
def test_refresh_runs_the_open_officers_setup(e1m2, view, name):
    T = _tcw_module()
    _show(view)
    officer = App.CharacterClass_GetObject(e1m2, name)
    officer.MenuUp()
    assert T.GetTacticalControlWindowCharacterName() == name

    T.Refresh()

    assert T.g_sLastSetupFunc == SETUP[view][name]
    assert T.g_bIsInRefresh == 0
    assert T.g_idMenuIsUp == officer.GetMenu().GetObjID()
    assert T.g_bIsInTacticalEngineering == (
        1 if (view, name) == ("tactical", "Engineer") else 0)
    assert T.g_bIsInBridgeTactical == (
        1 if (view, name) == ("bridge", "Tactical") else 0)


@pytest.mark.parametrize("view", ["bridge", "tactical"])
@pytest.mark.parametrize("name", OFFICERS)
def test_handle_minimized_runs_the_open_officers_resize(e1m2, view, name):
    T = _tcw_module()
    _show(view)
    officer = App.CharacterClass_GetObject(e1m2, name)
    officer.MenuUp()
    T.Refresh()

    T.HandleMinimized(None, None)       # Resize<View><Officer>, ResizeUI, RepositionUI


@pytest.mark.parametrize("view", ["bridge", "tactical"])
@pytest.mark.parametrize("name", OFFICERS)
def test_closing_the_menu_returns_to_none(e1m2, view, name):
    T = _tcw_module()
    _show(view)
    officer = App.CharacterClass_GetObject(e1m2, name)
    officer.MenuUp()
    T.Refresh()
    officer.MenuDown()

    T.Refresh()

    assert T.g_idMenuIsUp == App.NULL_ID
    assert T.g_sLastSetupFunc == "Setup%sNone" % view.capitalize()


# ── The player paths ─────────────────────────────────────────────────────────

def _e1m2_damage_display():
    import Maelstrom.Episode1.E1M2.E1M2 as E1M2
    E1M2.g_bMissionTerminate = 1
    E1M2.g_iTacticalTutorialState = E1M2.DAMAGE_DISPLAY
    return E1M2.DamageDisplay(None)


@pytest.mark.parametrize("open_officer", [None, "Helm", "Engineer"])
def test_e1m2_tactical_tutorial_damage_display(e1m2, open_officer, monkeypatch):
    """E1M2's tactical tutorial runs DamageDisplay as a script action
    (E1M2.py:5387), which un-minimizes the displays (:5434-5435), Refreshes
    the TCW on tactical (:5437), then plays and registers the step's own
    sequence -- info box, two arrows, Picard's TacticalBrief10/10b, then
    ManualFire (:5439-5460)."""
    registered = []
    monkeypatch.setattr(App, "TGActionManager_RegisterAction",
                        lambda action, name: registered.append(name))
    T = _tcw_module()
    _show("tactical")
    if open_officer:
        App.CharacterClass_GetObject(e1m2, open_officer).MenuUp()

    assert _e1m2_damage_display() == 0

    assert registered == ["TacticalTutorial"]       # the whole step ran
    assert T.g_sLastSetupFunc == (SETUP["tactical"][open_officer]
                                  if open_officer else "SetupTacticalNone")


def _player_and_starbase():
    player = App.Game_GetCurrentPlayer()
    sb_set = App.g_kSetManager.GetSet("Starbase12")
    assert player is not None and sb_set is not None
    if player.GetContainingSet() is not sb_set:
        player.GetContainingSet().RemoveObjectFromSet(player.GetName())
        sb_set.AddObjectToSet(player, player.GetName())
    assert App.ShipClass_GetObject(sb_set, "Starbase 12") is not None
    return player


@pytest.mark.parametrize("mission", ["Maelstrom.Episode1.E1M1.E1M1",
                                     "Maelstrom.Episode6.E6M2.E6M2"])
@pytest.mark.parametrize("open_officer", [None, "Helm", "Tactical"])
def test_undocking_in_tactical_view(mission, open_officer):
    """DockWithStarbase.FinishedUndocking with the tactical view up forces
    tactical and Refreshes the TCW (:258-264): E1M1's and E6M2's Starbase 12
    undock."""
    bridge = _load(mission)
    try:
        import AI.Compound.DockWithStarbase as Dock
        player = _player_and_starbase()
        # The docking AI's own start (DockWithStarbase.SetupCutscene:19-40):
        # FinishedUndocking ends the "DockingCam" this begins.
        Dock.SetupCutscene(player, "Starbase 12")
        _show("tactical")
        if open_officer:
            App.CharacterClass_GetObject(bridge, open_officer).MenuUp()

        Dock.FinishedUndocking(player, "Starbase 12", 0, 1)

        T = _tcw_module()
        assert T.g_sLastSetupFunc == (SETUP["tactical"][open_officer]
                                      if open_officer else "SetupTacticalNone")
    finally:
        _reset_layout_globals()
