"""A menu or pane inside an STStylizedWindow knows its window.

SDK-forced. Every officer menu is built as `pPane =
App.STStylizedWindow_CreateW(...); pPane.AddChild(pMenu)` (HelmMenuHandlers
:174-175, XOMenuHandlers:57-58, ScienceMenuHandlers:69-70,
TacticalMenuHandlers:346-348, EngineerMenuHandlers:76/100), and the SDK reads
the window back from the menu:

- TacticalControlWindow.ResizeUI:419-427 `STStylizedWindow_Cast(
  pMenu.GetConceptualParent())`, then `.GetHeight()` with no None guard;
- Setup<View><Officer> `pMenu.GetContainingWindow().SetUseFocusGlass(...)`;
- Resize<View>Engineer `STStylizedWindow_Cast(pMenu.GetConceptualParent())
  .GetParent()` (the engineering display pane, :1549/:1701), and
  SetupBridgeEngineer `pWindow.GetParent().GetNextChild(pWindow)` (the power
  window beside it, :789).

The orders panes are the other form: TacticalMenuHandlers.
CreateOrdersStatusDisplay:592 passes the content pane as the window's sixth
argument (`STStylizedWindow_CreateW(..., 0.0, 0.0, g_pOrdersStatusUIPane)`),
and :671/:685 AddChild the tactics/maneuvers STSubPanes; SetupBridgeTactical
:619-623 and SetupTacticalTactical:1002-1006 cast each pane's
GetConceptualParent() to that window and call SetVisible on it.

Before: STMenu/TGPane GetConceptualParent and STMenu GetContainingWindow were
explicit App stubs (docs/stub_heatmap.md: STTopLevelMenu.GetContainingWindow,
1166 hits), so every cast above was None.
"""
import App
from engine.appc.characters import STTopLevelMenu_CreateW
from engine.appc.tg_ui.st_widgets import STSubPane
from engine.appc.tg_ui.widgets import TGPane
from engine.appc.windows import STStylizedWindow_CreateW


def _window(title="W"):
    return STStylizedWindow_CreateW("StylizedWindow", "NoMinimize", title, 0.0, 0.0)


def test_a_menu_added_to_a_window_reports_it_as_conceptual_parent():
    window = _window("Helm")
    menu = STTopLevelMenu_CreateW("Helm")
    window.AddChild(menu, 0.0, 0.0, 0)
    assert menu.GetConceptualParent() is window
    assert App.STStylizedWindow_Cast(menu.GetConceptualParent()) is window


def test_a_menu_added_to_a_window_reports_it_as_containing_window():
    window = _window("Helm")
    menu = STTopLevelMenu_CreateW("Helm")
    window.AddChild(menu, 0.0, 0.0, 0)
    assert menu.GetContainingWindow() is window


def test_an_unparented_menu_has_no_window():
    menu = STTopLevelMenu_CreateW("Loose")
    assert menu.GetConceptualParent() is None
    assert menu.GetContainingWindow() is None


def test_the_content_pane_argument_becomes_the_windows_child():
    pane = TGPane(0.2, 0.1)
    window = STStylizedWindow_CreateW("StylizedWindow", "NoMinimize", "Orders",
                                      0.0, 0.0, pane)
    assert window.GetFirstChild() is pane
    assert pane.GetConceptualParent() is window


def test_a_sub_pane_added_to_a_window_reports_it():
    window = _window("Tactics")
    sub = STSubPane()
    window.AddChild(sub, 0.0, 0.0, 0)
    assert App.STStylizedWindow_Cast(sub.GetConceptualParent()) is window


def test_a_pane_in_a_pane_reports_its_pane():
    outer = TGPane(1.0, 1.0)
    inner = TGPane(0.5, 0.5)
    outer.AddChild(inner, 0.0, 0.0, 0)
    assert inner.GetConceptualParent() is outer


def test_engineering_layout_chain():
    # EngineerMenuHandlers.CreateMenus:44-104: the engineering pane holds the
    # menu's window, then the power window. ResizeBridgeEngineer:1548-1549 and
    # SetupBridgeEngineer:786-789 walk menu -> window -> pane -> next child.
    engineering_pane = TGPane(1.0, 0.5)
    power_window = _window("Power Transmission Grid")
    menu = STTopLevelMenu_CreateW("Engineering")
    menu_window = _window("Engineering")
    menu_window.AddChild(menu, 0.0, 0.0, 0)
    engineering_pane.AddChild(menu_window, 0.0, 0.0, 0)
    engineering_pane.AddChild(power_window, 0.0, 0.0, 0)

    window = App.STStylizedWindow_Cast(App.TGPane_Cast(menu.GetConceptualParent()))
    assert window is menu_window
    assert window.GetParent() is engineering_pane
    assert App.STStylizedWindow_Cast(
        window.GetParent().GetNextChild(window)) is power_window


def test_removing_a_child_forgets_the_window():
    window = _window()
    menu = STTopLevelMenu_CreateW("M")
    pane = TGPane()
    window.AddChild(menu)
    window.AddChild(pane)
    window.DeleteChild(menu)
    assert menu.GetConceptualParent() is None
    window.KillChildren()
    assert pane.GetConceptualParent() is None


def test_a_button_in_a_menu_reports_the_menu():
    # HelmMenuHandlers.FSTH_CheckDisabled:2118 reads the commanded ship's
    # submenu as `STMenu_Cast(pButton.GetConceptualParent())`;
    # mainmenu.py:4323 walks a radio button's siblings the same way. A button
    # derives TGPane, so without the menu's record it would answer None.
    menu = App.STMenu_CreateW("USS Geronimo")
    button = App.STButton_CreateW("Defend Target")
    menu.AddChild(button)
    assert App.STMenu_Cast(button.GetConceptualParent()) is menu
    menu.DeleteChild(button)
    assert button.GetConceptualParent() is None


def test_a_submenu_finds_its_window_through_its_menu():
    window = _window("Helm")
    top = STTopLevelMenu_CreateW("Helm")
    sub = App.STMenu_CreateW("Set Course")
    top.AddChild(sub)
    window.AddChild(top)
    assert sub.GetConceptualParent() is top
    assert sub.GetContainingWindow() is window
    top.KillChildren()
    assert sub.GetConceptualParent() is None
