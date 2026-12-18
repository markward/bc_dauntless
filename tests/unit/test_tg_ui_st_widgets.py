"""ST stylized widgets used by Bridge/*MenuHandlers.CreateMenus().
Call shapes from sdk/Build/scripts/Bridge/HelmMenuHandlers.py:136-260."""
from tests.helpers import sub_members as _sm
from engine.appc.characters import STButton, STMenu
from engine.appc.tg_ui.st_widgets import (
    STCharacterMenu, STCharacterMenu_CreateW,
    STWarpButton, STWarpButton_CreateW,
    SortedRegionMenu, SortedRegionMenu_CreateW,
    SortedRegionMenu_SetWarpButton, SortedRegionMenu_GetWarpButton,
    SortedRegionMenu_SetPauseSorting, SortedRegionMenu_ClearSetCourseMenu,
    SortedRegionMenu_IsSortingPaused,
    STRoundedButton, STRoundedButton_CreateW, STRoundedButton_Cast,
    STSubPane, STSubPane_Create, STSubPane_Cast,
    STButton_Cast, STStylizedWindow_Cast, STToggle_Cast,
    STWarpButton_Cast, SortedRegionMenu_Cast,
    _reset_module_state,
)
from engine.appc.windows import STStylizedWindow_CreateW


def setup_function(_):
    _reset_module_state()


def test_character_menu_is_an_stmenu():
    m = STCharacterMenu_CreateW("Hail")
    assert isinstance(m, STMenu)
    assert m.GetLabel() == "Hail"


def test_character_menu_sibling_traversal_terminates():
    # Bug found by Sub-step 3a's widget-construction probe (Task 3 brief):
    # TacticalMenuHandlers.UpdateOrderMenus/CallFuncOnMenuAndChildren walk
    # g_pTacticsStatusUIMenu/g_pManeuversStatusUIMenu with a `while pChild:`
    # loop over GetFirstChild()/GetNextChild(). Before STCharacterMenu had
    # real overrides, those names fell through TGObject.__getattr__'s
    # truthy _Stub and the walk never reached None -> infinite loop live.
    m = STCharacterMenu_CreateW("Tactics")
    assert m.GetFirstChild() is None  # empty menu: no infinite loop trigger
    b1, b2, b3 = STButton("A"), STButton("B"), STButton("C")
    m.AddChild(b1)
    m.AddChild(b2)
    m.AddChild(b3)
    assert m.GetFirstChild() is b1
    assert m.GetLastChild() is b3
    assert m.GetNextChild(b1) is b2
    assert m.GetNextChild(b2) is b3
    assert m.GetNextChild(b3) is None  # walk terminates
    assert m.GetPrevChild(b2) is b1
    assert m.GetPrevChild(b1) is None
    # Full CallFuncOnMenuAndChildren-shaped walk must terminate.
    seen = []
    child = m.GetFirstChild()
    for _ in range(len(_sm.get(m, '_children'))):
        seen.append(child)
        child = m.GetNextChild(child)
    assert seen == [b1, b2, b3]
    assert child is None


def test_warp_button_holds_warp_time_and_course_menu():
    b = STWarpButton_CreateW("Warp")
    course = SortedRegionMenu_CreateW("Set Course")
    b.SetWarpTime(5)
    b.SetCourseMenu(course)
    assert b.GetWarpTime() == 5.0
    assert b.GetCourseMenu() is course


def test_sorted_region_menu_module_registry():
    b = STWarpButton_CreateW("Warp")
    SortedRegionMenu_SetWarpButton(b)
    assert SortedRegionMenu_GetWarpButton() is b
    SortedRegionMenu_SetPauseSorting(1)       # state sink, must not raise
    SortedRegionMenu_ClearSetCourseMenu()     # state sink, must not raise


def test_module_state_resets():
    SortedRegionMenu_SetWarpButton(STWarpButton_CreateW("Warp"))
    _reset_module_state()
    assert SortedRegionMenu_GetWarpButton() is None


def test_casts():
    btn = STButton("X")
    assert STButton_Cast(btn) is btn
    assert STButton_Cast(None) is None
    assert STButton_Cast("nope") is None
    win = STStylizedWindow_CreateW("StylizedWindow", "RightBorder", "Helm")
    assert STStylizedWindow_Cast(win) is win
    rb = STRoundedButton_CreateW("OK")
    assert STRoundedButton_Cast(rb) is rb
    sp = STSubPane_Create()
    assert STSubPane_Cast(sp) is sp
    assert STToggle_Cast(btn) is None


def test_warp_button_destination_default_falsy():
    b = STWarpButton_CreateW("Warp")
    assert not b.GetDestination()          # SDK truth-branch must not fire
    b.SetDestination("Systems.Artrus.Artrus3")
    assert b.GetDestination() == "Systems.Artrus.Artrus3"


def test_toggle_state_and_factory():
    from engine.appc.tg_ui.st_widgets import STToggle, STToggle_CreateW
    t = STToggle_CreateW("Cloak", 1, "On", None, "Off", None)
    assert t.IsToggled() == 1
    t.SetNotToggled()
    assert t.IsToggled() == 0
    assert t.GetToggleState() == 0


def test_sorting_paused_reflects_flag():
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_IsSortingPaused
    assert SortedRegionMenu_IsSortingPaused() == 0
    SortedRegionMenu_SetPauseSorting(1)
    assert SortedRegionMenu_IsSortingPaused() == 1


def test_new_casts():
    from engine.appc.tg_ui.st_widgets import STWarpButton_Cast, SortedRegionMenu_Cast
    b = STWarpButton_CreateW("Warp")
    m = SortedRegionMenu_CreateW("Set Course")
    assert STWarpButton_Cast(b) is b
    assert STWarpButton_Cast(m) is None
    assert SortedRegionMenu_Cast(m) is m
    assert SortedRegionMenu_Cast(None) is None
    # Lenient pass-through (STMenu_Cast pattern): non-matching objects flow
    # through and answer their own class's BC names (no catch-all since
    # Stage 4d).
    assert SortedRegionMenu_Cast(b) is b


def test_sorted_region_menu_clear_info_is_noop():
    m = SortedRegionMenu_CreateW("Set Course")
    m.ClearInfo()  # must not raise


def test_subpane_get_button_w_returns_the_real_button():
    # QuickBattle.py:1587 builds the AI Level selector as an STSubPane, adds
    # Low/Medium/High STButtons, then drives the radio state through
    # g_pAIMenu.GetButtonW(label).SetChosen(n) (:2485-2487, :2545-2555).
    # STSubPane extends TGPane, which has no label lookup, so GetButtonW fell
    # through TGObject.__getattr__ to a truthy _Stub and every SetChosen was a
    # silent no-op -- the AI Level radio stayed on whatever CreateAIMenu chose.
    # SWIG declares GetButtonW on STSubPane itself (sdk/.../App.py:7781).
    pane = STSubPane_Create(10.0, 10.0, 1)
    low, medium = STButton("Low"), STButton("Medium")
    pane.AddChild(low)
    pane.AddChild(medium)
    assert pane.GetButtonW("Medium") is medium
    assert pane.GetButtonW("Low") is low


def test_subpane_get_button_w_returns_none_when_absent():
    # `if val: val = STButtonPtr(val)` in the SWIG wrapper (App.py:7781-7784)
    # means a NULL button stays falsy. None-when-absent is the faithful
    # contract, matching STMenu.GetButtonW.
    pane = STSubPane_Create(10.0, 10.0, 1)
    pane.AddChild(STButton("Low"))
    assert pane.GetButtonW("High") is None


def test_subpane_get_button_w_ignores_non_button_children():
    # STStylizedWindow.AddChild(g_pAIMenu) style nesting means a subpane's
    # children are not all buttons; a submenu sharing a label must not be
    # returned where the SDK expects an STButton to SetChosen on.
    pane = STSubPane_Create(10.0, 10.0, 1)
    pane.AddChild(STCharacterMenu_CreateW("Low"))
    assert pane.GetButtonW("Low") is None


def test_character_menu_nth_child_indexes_children():
    # SWIG puts GetNthChild on TGPane (sdk/.../App.py:1352), the common
    # ancestor of STCharacterMenu via STMenu->TGWindow->TGPane. Our STMenu
    # descends from ObjectClass instead, so the whole child-traversal family
    # is hand-added here -- GetFirstChild/GetNextChild already were,
    # GetNthChild was not, and fell through to a truthy _Stub.
    m = STCharacterMenu_CreateW("Tactics")
    b0, b1, b2 = STButton("At Will"), STButton("Left"), STButton("Right")
    m.AddChild(b0)
    m.AddChild(b1)
    m.AddChild(b2)
    assert m.GetNthChild(0) is b0
    assert m.GetNthChild(2) is b2


def test_character_menu_nth_child_out_of_range_is_none():
    # TacticalMenuHandlers.GetOrderString dereferences the result directly
    # (`pButton.IsEnabled()`), so an out-of-range index must be a real None
    # the caller can crash on visibly, not a truthy stub that silently lies.
    m = STCharacterMenu_CreateW("Tactics")
    m.AddChild(STButton("At Will"))
    assert m.GetNthChild(1) is None
    assert m.GetNthChild(-1) is None
