"""E1M2's tactical tutorial shows the target list during its cutscene.

E1M2.TacticalSelectTarget (:4858-4912) plays: StartCutscene -> ChangeToBridge
-> Felix AT_MENU_UP -> ReturnControl -> the Target List help box and three
arrows at the target list, then waits for the player to pick a target. The
letterbox stays up the whole time.

BC hides the tactical HUD in a cutscene by hiding the TacticalControlWindow
(MissionLib.StartCutscene:751-754 SetNotVisible); opening a menu afterwards
re-shows it (the Refresh rule, engine.appc.windows.refresh_visibility), and
everything in it draws again. Our host hid the HUD on cutscene MODE instead,
so the help box (which follows the TCW) showed and the list it points at did
not: the player could not proceed (Mark, live, 2026-12-03).
"""
import App
import MissionLib
from engine import host_loop
from engine.appc.windows import TacticalControlWindow
from tests.helpers import headless_mission


def _gates():
    top = App.TopWindow_GetTopWindow()
    tcw_visible = host_loop._tcw_visible()
    hud = host_loop._tactical_hud_visible(
        is_exterior=False, spv_open=False, tcw_visible=tcw_visible,
        bridge_tactical_active=True)
    orders = host_loop._tactical_orders_visible(
        tactical_menu_open=True, spv_open=False, tcw_visible=tcw_visible)
    return top.IsCutsceneMode(), tcw_visible, hud, orders


def test_target_list_shows_in_the_select_target_step():
    headless_mission.load("Maelstrom.Episode1.E1M2.E1M2")
    import Maelstrom.Episode1.E1M2.E1M2 as E1M2
    from engine.ui import crew_menu_hotkeys
    from engine.ui.crew_menu_panel import CrewMenuPanel
    crew_menu_hotkeys.wire(App.TacticalControlWindow_GetTacticalControlWindow(),
                           CrewMenuPanel())

    E1M2.TacticalSelectTarget()

    box = App.TGObject_GetTGObjectPtr(E1M2.g_idTargetListHelpBox)
    headless_mission.tick_until(lambda: box.IsVisible(), bound_s=120.0)
    felix_menu = E1M2.g_pFelix.GetMenu()
    assert App.TacticalControlWindow_GetTacticalControlWindow().GetOpenMenu() \
        is felix_menu
    assert _gates() == (True, True, True, True)


def test_a_cutscene_still_hides_the_hud_in_tactical_view():
    headless_mission.load("Maelstrom.Episode1.E1M2.E1M2")
    top = App.TopWindow_GetTopWindow()
    top.ForceTacticalVisible()
    assert top.IsCutsceneMode()           # E1M2 opens in a cutscene ...
    assert host_loop._tactical_hud_visible(
        is_exterior=True, spv_open=False,
        tcw_visible=host_loop._tcw_visible()) is False
    MissionLib.EndCutscene(None)          # ... and its end shows the HUD
    assert host_loop._tactical_hud_visible(
        is_exterior=True, spv_open=False, tcw_visible=host_loop._tcw_visible())

    MissionLib.StartCutscene(None, 1.0, 0.125, 0)
    assert host_loop._tactical_hud_visible(
        is_exterior=True, spv_open=False,
        tcw_visible=host_loop._tcw_visible()) is False

    MissionLib.EndCutscene(None)
    assert host_loop._tactical_hud_visible(
        is_exterior=True, spv_open=False, tcw_visible=host_loop._tcw_visible())


def test_no_tcw_yet_counts_as_visible():
    TacticalControlWindow._instance = None
    assert host_loop._tcw_visible() is True
