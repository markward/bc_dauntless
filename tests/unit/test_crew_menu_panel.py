"""CrewMenuPanel snapshot/diff/dispatch. Pattern: engine/appc/sdk_mirror_panel.py."""
from tests.helpers import sub_members as _sm
import json

import App
from engine.appc.windows import TacticalControlWindow
from engine.appc.characters import STButton, STTopLevelMenu
from engine.appc.tg_ui.widgets import ensure_widget_id
from engine.ui.crew_menu_panel import CrewMenuPanel


def setup_function(_):
    TacticalControlWindow._instance = None


def _build_helm_with_button(event_type=None):
    tcw = TacticalControlWindow.GetInstance()
    helm = STTopLevelMenu("Helm")
    evt = App.TGIntEvent_Create()
    evt.SetEventType(event_type if event_type is not None else App.ET_ALL_STOP)
    evt.SetDestination(helm)
    btn = App.STButton_CreateW("All Stop", evt)
    helm.AddChild(btn)
    tcw.AddMenuToList(helm)
    return helm, btn


def test_payload_shape_and_ids():
    helm, btn = _build_helm_with_button()
    panel = CrewMenuPanel()
    payload = panel.render_payload()
    assert payload.startswith("setCrewMenus(")
    data = json.loads(payload[len("setCrewMenus("):-2])  # strip call + ");"
    assert len(data["menus"]) == 1
    root = data["menus"][0]
    assert root["label"] == "Helm"
    assert root["type"] == "menu"
    assert root["children"][0]["label"] == "All Stop"
    assert root["children"][0]["type"] == "button"
    assert isinstance(root["children"][0]["id"], int)
    assert root["children"][0]["enabled"] is True


def test_payload_dedups_until_state_changes():
    helm, btn = _build_helm_with_button()
    panel = CrewMenuPanel()
    assert panel.render_payload() is not None
    assert panel.render_payload() is None          # unchanged → no re-emit
    btn.SetDisabled()
    assert panel.render_payload() is not None      # change → re-emit


def test_invalidate_forces_reemission():
    _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    panel.invalidate()
    assert panel.render_payload() is not None


def test_panel_name():
    assert CrewMenuPanel().name == "crew-menu"


_clicks = []


def _record_all_stop(dest, event):
    _clicks.append((dest, event.GetEventType()))


def test_click_fires_buttons_stored_event_into_sdk_handler():
    _clicks.clear()
    helm, btn = _build_helm_with_button()
    helm.AddPythonFuncHandlerForInstance(
        App.ET_ALL_STOP, __name__ + "._record_all_stop")
    panel = CrewMenuPanel()
    panel.render_payload()                      # builds the id map
    wid = ensure_widget_id(btn)
    assert panel.dispatch_event(f"click:{wid}") is True
    assert _clicks == [(helm, App.ET_ALL_STOP)]


def test_click_also_fires_st_button_clicked_at_root_menu():
    _clicks.clear()
    helm, btn = _build_helm_with_button()
    helm.AddPythonFuncHandlerForInstance(
        App.ET_ST_BUTTON_CLICKED, __name__ + "._record_all_stop")
    panel = CrewMenuPanel()
    panel.render_payload()
    panel.dispatch_event(f"click:{ensure_widget_id(btn)}")
    assert (helm, App.ET_ST_BUTTON_CLICKED) in _clicks


def test_stale_click_id_is_dropped_not_raised():
    _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    assert panel.dispatch_event("click:999999") is True   # handled: dropped


def test_click_on_disabled_button_is_ignored():
    _clicks.clear()
    helm, btn = _build_helm_with_button()
    helm.AddPythonFuncHandlerForInstance(
        App.ET_ALL_STOP, __name__ + "._record_all_stop")
    btn.SetDisabled()
    panel = CrewMenuPanel()
    panel.render_payload()
    panel.dispatch_event(f"click:{ensure_widget_id(btn)}")
    assert _clicks == []


def test_quiescent_panel_emits_nothing_on_first_tick():
    panel = CrewMenuPanel()        # no menus registered
    assert panel.render_payload() is None
    panel.invalidate()             # CEF reload: empty state must fire once
    assert panel.render_payload() == 'setCrewMenus({"menus": []});'


def test_nested_submenu_snapshot_depth():
    from engine.appc.characters import STMenu
    helm, btn = _build_helm_with_button()
    warp = STMenu("Warp")
    warp.AddChild(App.STButton_CreateW("Engage", None))
    helm.AddChild(warp)
    panel = CrewMenuPanel()
    payload = panel.render_payload()
    import json as _json
    data = _json.loads(payload[len("setCrewMenus("):-2])
    nodes = data["menus"][0]["children"]
    warp_node = [n for n in nodes if n["label"] == "Warp"][0]
    assert warp_node["type"] == "menu"
    assert warp_node["children"][0]["label"] == "Engage"
    assert warp_node["children"][0]["type"] == "button"


def test_snapshot_reports_openable_state():
    from engine.appc.characters import STMenu
    helm, btn = _build_helm_with_button()

    # A populated-but-not-openable submenu (BC's initial Orbit/NavPoints state):
    # openable must be reported False so CEF never shows an expand affordance.
    closed = STMenu("Orbit Planet")
    closed.AddChild(App.STButton_CreateW("Earth", None))
    closed.SetNotOpenable()
    helm.AddChild(closed)

    # A populated openable submenu stays openable == True.
    open_menu = STMenu("Communicate")
    open_menu.AddChild(App.STButton_CreateW("Hail", None))
    helm.AddChild(open_menu)

    panel = CrewMenuPanel()
    payload = panel.render_payload()
    data = json.loads(payload[len("setCrewMenus("):-2])
    nodes = data["menus"][0]["children"]

    closed_node = [n for n in nodes if n["label"] == "Orbit Planet"][0]
    open_node = [n for n in nodes if n["label"] == "Communicate"][0]
    assert closed_node["openable"] is False
    assert open_node["openable"] is True


def test_menu_click_is_clean_noop():
    _clicks.clear()
    helm, btn = _build_helm_with_button()
    helm.AddPythonFuncHandlerForInstance(
        App.ET_ALL_STOP, __name__ + "._record_all_stop")
    helm.AddPythonFuncHandlerForInstance(
        App.ET_ST_BUTTON_CLICKED, __name__ + "._record_all_stop")
    panel = CrewMenuPanel()
    panel.render_payload()
    assert panel.dispatch_event(f"click:{ensure_widget_id(helm)}") is True
    assert _clicks == []           # no SDK event fired for a menu node


def test_toggle_menu_open_switch_close():
    helm, _ = _build_helm_with_button()
    from engine.appc.characters import STTopLevelMenu
    tactical = STTopLevelMenu("Tactical")
    TacticalControlWindow.GetInstance().AddMenuToList(tactical)
    panel = CrewMenuPanel()
    panel.render_payload()

    panel.toggle_menu(helm)
    assert panel.has_open_menu()
    payload = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    opens = {m["label"]: m["open"] for m in payload["menus"]}
    assert opens == {"Helm": True, "Tactical": False}

    panel.toggle_menu(tactical)            # switch: single-open invariant
    payload = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    opens = {m["label"]: m["open"] for m in payload["menus"]}
    assert opens == {"Helm": False, "Tactical": True}

    panel.toggle_menu(tactical)            # same again: close
    assert not panel.has_open_menu()


def test_close_open_menu_returns_whether_closed():
    helm, _ = _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    assert panel.close_open_menu() is False
    panel.toggle_menu(helm)
    assert panel.close_open_menu() is True
    assert panel.close_open_menu() is False


def test_dispatch_toggle_action():
    helm, _ = _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    wid = ensure_widget_id(helm)
    assert panel.dispatch_event(f"toggle:{wid}") is True
    assert panel.has_open_menu()
    assert panel.dispatch_event(f"toggle:{wid}") is True
    assert not panel.has_open_menu()
    assert panel.dispatch_event("toggle:999999") is True   # stale: dropped
    assert panel.dispatch_event("toggle:zap") is True      # malformed: dropped


def test_open_state_changes_force_reemit():
    helm, _ = _build_helm_with_button()
    panel = CrewMenuPanel()
    assert panel.render_payload() is not None
    assert panel.render_payload() is None
    panel.toggle_menu(helm)
    assert panel.render_payload() is not None   # open flag changed payload


def test_invalidate_clears_open_state():
    helm, _ = _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    panel.toggle_menu(helm)
    panel.invalidate()                      # CEF reload / mission swap
    assert not panel.has_open_menu()


def test_toggle_ignores_disabled_menu_and_buttons():
    helm, btn = _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    helm.SetDisabled()
    panel.toggle_menu(helm)
    assert not panel.has_open_menu()        # disabled menus stay closed
    helm.SetEnabled()
    panel.toggle_menu(btn)
    assert not panel.has_open_menu()        # buttons are not togglable


def _build_helm_with_submenu():
    """Helm top-level menu with a 'Set Course' submenu that has one child."""
    from engine.appc.characters import STTopLevelMenu, STMenu, STButton
    tcw = TacticalControlWindow.GetInstance()
    helm = STTopLevelMenu("Helm")
    setcourse = STMenu("Set Course")
    setcourse.AddChild(STButton("Sol System"))
    helm.AddChild(setcourse)
    tcw.AddMenuToList(helm)
    return helm, setcourse


def test_expand_toggles_node_and_flag():
    helm, setcourse = _build_helm_with_submenu()
    panel = CrewMenuPanel()
    panel.toggle_menu(helm)               # open Helm
    panel.render_payload()                # build _widgets_by_id
    sc_id = ensure_widget_id(setcourse)

    assert panel.dispatch_event(f"expand:{sc_id}") is True
    data = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    setcourse_node = data["menus"][0]["children"][0]
    assert setcourse_node["expanded"] is True
    assert setcourse_node["children"][0]["label"] == "Sol System"

    assert panel.dispatch_event(f"expand:{sc_id}") is True   # collapse
    data = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    assert data["menus"][0]["children"][0]["expanded"] is False


_opened = []


def _record_submenu_open(dest, event):
    _opened.append((dest, event.GetEventType()))


def test_expand_open_fires_submenu_activation_event():
    # BC broadcasts a submenu's activation event when it OPENS. E1M2 arms the
    # Orbit/Hail submenus this way, with the event destined for the PARENT Helm
    # menu that holds the handler.
    _opened.clear()
    helm, setcourse = _build_helm_with_submenu()
    evt = App.TGIntEvent_Create()
    evt.SetEventType(App.ET_ALL_STOP)
    evt.SetDestination(helm)
    setcourse.SetActivationEvent(evt)
    helm.AddPythonFuncHandlerForInstance(
        App.ET_ALL_STOP, __name__ + "._record_submenu_open")

    panel = CrewMenuPanel()
    panel.toggle_menu(helm)
    panel.render_payload()                # build _widgets_by_id
    sc_id = ensure_widget_id(setcourse)

    panel.dispatch_event(f"expand:{sc_id}")           # open -> fires
    assert _opened == [(helm, App.ET_ALL_STOP)]

    panel.dispatch_event(f"expand:{sc_id}")           # collapse -> no fire
    assert _opened == [(helm, App.ET_ALL_STOP)]


def test_expand_stale_and_malformed_dropped():
    helm, setcourse = _build_helm_with_submenu()
    panel = CrewMenuPanel()
    panel.toggle_menu(helm)
    panel.render_payload()
    assert panel.dispatch_event("expand:999999") is True   # stale
    assert panel.dispatch_event("expand:nope") is True      # malformed
    # expand: on a leaf-button id is a clean no-op (guarded by isinstance
    # STMenu) — must not pollute _expanded_ids.
    leaf = _sm.get(setcourse, '_children')[0]            # the "Sol System" STButton
    assert panel.dispatch_event(f"expand:{ensure_widget_id(leaf)}") is True
    assert ensure_widget_id(leaf) not in panel._expanded_ids


def test_closing_menu_clears_expanded():
    helm, setcourse = _build_helm_with_submenu()
    panel = CrewMenuPanel()
    panel.toggle_menu(helm)
    panel.render_payload()
    panel.dispatch_event(f"expand:{ensure_widget_id(setcourse)}")
    assert panel._expanded_ids
    panel.toggle_menu(helm)               # close → expansion resets
    assert not panel._expanded_ids


def test_invalidate_clears_expanded():
    helm, setcourse = _build_helm_with_submenu()
    panel = CrewMenuPanel()
    panel.toggle_menu(helm)
    panel.render_payload()
    panel.dispatch_event(f"expand:{ensure_widget_id(setcourse)}")
    panel.invalidate()
    assert not panel._expanded_ids


def test_close_open_menu_clears_expanded():
    helm, setcourse = _build_helm_with_submenu()
    panel = CrewMenuPanel()
    panel.toggle_menu(helm)
    panel.render_payload()
    panel.dispatch_event(f"expand:{ensure_widget_id(setcourse)}")
    assert panel._expanded_ids
    assert panel.close_open_menu() is True   # ESC path
    assert not panel._expanded_ids


def test_opening_menu_fires_acknowledgement():
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import STTopLevelMenu
    from engine.appc.windows import TacticalControlWindow
    from engine.ui.crew_menu_panel import CrewMenuPanel

    top_window.reset_for_tests()
    crew_speech.bus().reset()
    tcw = TacticalControlWindow.GetInstance()
    menu = STTopLevelMenu("Tactical")          # label == TGL-key fallback
    tcw.AddMenuToList(menu)

    panel = CrewMenuPanel()
    panel.toggle_menu(menu)                     # opens -> ack

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    snap = sub._snapshot(now=0.0)
    assert snap is not None
    assert snap["speaker"] == "Tactical"


def test_closing_menu_fires_no_acknowledgement():
    import App
    from engine.appc import top_window, crew_speech
    from engine.appc.characters import STTopLevelMenu
    from engine.appc.windows import TacticalControlWindow
    from engine.ui.crew_menu_panel import CrewMenuPanel

    top_window.reset_for_tests()
    crew_speech.bus().reset()
    tcw = TacticalControlWindow.GetInstance()
    menu = STTopLevelMenu("Tactical")
    tcw.AddMenuToList(menu)

    panel = CrewMenuPanel()
    panel.toggle_menu(menu)   # open (acks)
    crew_speech.bus().reset() # clear channel
    top_window.reset_for_tests()
    panel.toggle_menu(menu)   # close -> no ack

    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    assert sub._snapshot(now=0.0) is None


def test_clicking_command_button_fires_no_acknowledgement():
    # BC-faithful: clicking a bridge-menu button speaks nothing. The SDK's
    # BridgeMenus.ButtonClicked only turns the officer back (its SayLine acks
    # are commented out); officers greet only when a menu is opened. Buttons
    # that should speak do so via their own SDK handlers.
    from engine.appc import top_window, crew_speech
    top_window.reset_for_tests()
    crew_speech.bus().reset()
    helm, btn = _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()                          # builds the widget-id map
    panel.dispatch_event(f"click:{ensure_widget_id(btn)}")
    sub = App.TopWindow_GetTopWindow().FindMainWindow(App.MWT_SUBTITLE)
    assert sub._snapshot(now=0.0) is None


def test_stmenu_createw_returns_real_menu():
    # Regression: App.STMenu_CreateW / STMenu_Create must return a real STMenu,
    # not App.py's _NamedStub fall-through. The Helm "Orbit Planet"/"Nav Points"
    # items (HelmMenuHandlers.CreateMenus) depend on this.
    from engine.appc.characters import STMenu
    assert isinstance(App.STMenu_CreateW("Orbit Planet"), STMenu)
    assert isinstance(App.STMenu_Create("Tutorial"), STMenu)
    # Wide variant preserves its label.
    assert App.STMenu_CreateW("Orbit Planet").GetLabel() == "Orbit Planet"


def test_stmenu_createw_roundtrips_via_addchild():
    # AddChild only registers real STMenu children in _submenus (isinstance
    # check), so GetSubmenuW round-trips only when the factory returns a menu.
    parent = STTopLevelMenu("Helm")
    child = App.STMenu_CreateW("Orbit Planet")
    parent.AddChild(child)
    assert parent.GetSubmenuW("Orbit Planet") is child


def test_stmenu_createw_child_renders_as_menu_node():
    # The whole point of the fix: an empty STMenu child built via
    # STMenu_CreateW renders as a "menu" node, not dropped as unrecognised.
    tcw = TacticalControlWindow.GetInstance()
    helm = STTopLevelMenu("Helm")
    orbit = App.STMenu_CreateW("Orbit Planet")
    helm.AddChild(orbit)
    tcw.AddMenuToList(helm)

    panel = CrewMenuPanel()
    data = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    orbit_node = data["menus"][0]["children"][0]
    assert orbit_node["label"] == "Orbit Planet"
    assert orbit_node["type"] == "menu"
    assert orbit_node["children"] == []


_chosen_seen = []


def _record_chosen(dest, event):
    _chosen_seen.append(dest.GetButtonW("All Stop").IsChosen())


def test_click_on_auto_choose_button_flips_chosen_before_its_event():
    """BC order: an AutoChoose button toggles IsChosen() and THEN sends its
    activation event -- TacticalMenuHandlers.Fire reads the new state."""
    _chosen_seen.clear()
    helm, btn = _build_helm_with_button()
    btn.SetAutoChoose(1)
    helm.AddPythonFuncHandlerForInstance(App.ET_ALL_STOP, __name__ + "._record_chosen")
    panel = CrewMenuPanel()
    panel.render_payload()
    wid = ensure_widget_id(btn)
    panel.dispatch_event(f"click:{wid}")
    assert btn.IsChosen() == 1 and _chosen_seen == [1]
    panel.dispatch_event(f"click:{wid}")
    assert btn.IsChosen() == 0 and _chosen_seen == [1, 0]


def test_click_on_plain_button_never_touches_chosen():
    helm, btn = _build_helm_with_button()
    panel = CrewMenuPanel()
    panel.render_payload()
    panel.dispatch_event(f"click:{ensure_widget_id(btn)}")
    assert btn.IsChosen() == 0


def test_payload_carries_chosen_and_reemits_when_it_flips():
    helm, btn = _build_helm_with_button()
    panel = CrewMenuPanel()
    data = json.loads(panel.render_payload()[len("setCrewMenus("):-2])
    assert data["menus"][0]["children"][0]["chosen"] is False
    btn.SetChosen(1)
    assert panel.render_payload() is not None       # diff-gate re-emits
