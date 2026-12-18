"""StarMapPanel — the CEF-facing half of the star map.

Satisfies the SAME contract as SettingCoursePanel: produce a destination
set-module, call on_course_set, close.
"""
from tests.helpers import sub_members as _sm
import json

import pytest

from engine.ui.star_map_panel import StarMapPanel


class _FakeMenu:
    def __init__(self, label, children=None, mission_name=""):
        self._label = label
        _sm.put(self, _children=children or [])
        self._mission_name = mission_name
    def GetLabel(self):
        return self._label
    def GetMissionName(self):
        return self._mission_name


def _payload(js):
    assert js.startswith("setStarMapPanel(") and js.endswith(");")
    return json.loads(js[len("setStarMapPanel("):-2])


def test_panel_name_is_the_routing_prefix():
    assert StarMapPanel().name == "star-map"


def test_opens_and_closes():
    p = StarMapPanel()
    assert p.is_open() is False
    p.open(set_name="Vesuvi6")
    assert p.is_open() is True
    p.close()
    assert p.is_open() is False


def test_esc_closes():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.handle_key_esc()
    assert p.is_open() is False


def test_render_payload_is_idempotent():
    """Panel contract: return None when nothing changed, or CEF re-rasters
    every frame — the documented cause of the HUD flicker bug."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert p.render_payload() is not None
    assert p.render_payload() is None


def test_invalidate_forces_a_re_emit():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.render_payload()
    p.invalidate()
    assert p.render_payload() is not None


def test_selecting_a_system_lists_its_warp_points():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert p.dispatch_event("select-system:vesuvi") is True
    data = _payload(p.render_payload())
    assert data["selected_system"] == "vesuvi"
    assert data["warp_points"], "vesuvi should have warp points"




def test_selecting_a_system_does_not_move_the_camera():
    """Anchor is fixed (spec §5)."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    before = p.cam.anchor
    p.dispatch_event("select-system:tevron")
    assert p.cam.anchor == before


def test_set_course_calls_back_with_the_module_and_stays_open():
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    data = _payload(p.render_payload())
    wp = next(w for w in data["warp_points"] if w["available"])
    assert p.dispatch_event("set-course:" + wp["id"]) is True
    assert len(seen) == 1 and seen[0]
    # The modal STAYS OPEN so the player can see the course they plotted and
    # then press Warp.
    assert p.is_open() is True


def test_unavailable_destination_does_not_fire_and_stays_open():
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    assert p.dispatch_event("set-course:definitely-not-a-warp-point") is False
    assert seen == []
    assert p.is_open() is True


def test_cancel_closes_without_setting_a_course():
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6")
    assert p.dispatch_event("cancel") is True
    assert seen == []
    assert p.is_open() is False


def test_mission_systems_are_the_ones_a_mission_named():
    """Was 'every system the menu offers', which tinted everything reachable
    blue and so meant *reachable*, not *objective*. E3M2.py:258 names Vesuvi;
    E3M2.py:254 explicitly clears Starbase 12."""
    p = StarMapPanel()
    p.open(set_name="Tevron1", course_menu=_FakeMenu("Set Course", [
        _FakeMenu("Vesuvi", [], mission_name="Maelstrom.Episode3.E3M2.E3M2"),
        _FakeMenu("Starbase 12", []),
    ]))
    data = _payload(p.render_payload())
    assert data["mission_systems"] == ["vesuvi"]


def test_no_mission_named_means_no_system_is_marked():
    """QuickBattle names nothing. Nothing should read as an objective."""
    p = StarMapPanel()
    p.open(set_name="Tevron1", course_menu=_FakeMenu("Set Course", [
        _FakeMenu("Vesuvi", []), _FakeMenu("Starbase 12", []),
    ]))
    assert _payload(p.render_payload())["mission_systems"] == []


# --- the destination row inside a system ----------------------------------

def _rows(payload):
    return {r["id"]: r for r in payload["warp_points"]}


def _e3m2_course_menu():
    """A REAL SortedRegionMenu tree shaped like E3M2's.

    Systems/Utils.CreateSystemMenuInternal builds one node per system the
    mission called CreateMenus() for, each carrying its regions as children.
    E3M2 creates exactly two (E3M2.py:249-260), which is the whole point:
    BC's Set Course list is the mission's offer, not the galaxy.

    Built from the real widget, not a double, so the panel is exercised
    against the tree it actually receives.
    """
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    sc = SortedRegionMenu_CreateW("Set Course")
    vesuvi = SortedRegionMenu_CreateW("Vesuvi", "Systems.Vesuvi.Vesuvi6")
    for label, mod in (("Vesuvi Dust Cloud", "Systems.Vesuvi.Vesuvi4"),
                       ("Geki Colony", "Systems.Vesuvi.Vesuvi5"),
                       ("Haven Colony", "Systems.Vesuvi.Vesuvi6")):
        vesuvi.AddChild(SortedRegionMenu_CreateW(label, mod), 0, 0, 0)
    sc.AddChild(vesuvi, 0, 0, 0)
    # Single-region system: no children, its own module IS the destination.
    sc.AddChild(SortedRegionMenu_CreateW("Starbase 12",
                                         "Systems.Starbase12.Starbase12"),
                0, 0, 0)
    return sc


def _menu_with_an_unbaked_region():
    """A Set Course tree offering a region the OFFLINE BAKE never saw.

    sector_model.json is baked from the stock SDK, so it cannot know about a
    region added by a mod or built by a mission's own Systems module. This is
    the case that separates "read the live menu" from "read the catalog and
    hope" — and the reason the catalog must be a fallback, not the source.
    """
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    sc = SortedRegionMenu_CreateW("Set Course")
    vesuvi = SortedRegionMenu_CreateW("Vesuvi", "Systems.Vesuvi.Vesuvi6")
    vesuvi.AddChild(SortedRegionMenu_CreateW("Vesuvi Deep Survey",
                                             "Systems.Vesuvi.Vesuvi7"), 0, 0, 0)
    sc.AddChild(vesuvi, 0, 0, 0)
    return sc


def test_rows_come_from_the_live_menu_when_one_is_attached():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    p.dispatch_event("select-system:vesuvi")
    rows = _rows(_payload(p.render_payload()))
    assert [r["label"] for r in rows.values()] == [
        "Vesuvi Dust Cloud", "Geki Colony", "Haven Colony"]


def test_a_region_absent_from_the_baked_catalog_still_lists():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_menu_with_an_unbaked_region())
    p.dispatch_event("select-system:vesuvi")
    rows = list(_rows(_payload(p.render_payload())).values())
    assert [r["label"] for r in rows] == ["Vesuvi Deep Survey"]


def test_a_system_the_mission_does_not_offer_still_lists_its_destinations():
    """E3M2 offers Vesuvi and Starbase 12. Riha is charted but unmentioned —
    and still warpable: the offer sets emphasis, not access. The baked catalog
    supplies rows for systems the live menu says nothing about."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    p.dispatch_event("select-system:riha")
    rows = _rows(_payload(p.render_payload()))
    assert rows, "an unoffered system must still be reachable"
    assert all(r["mission"] is False for r in rows.values())


def test_a_single_region_system_offers_its_own_module():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    p.dispatch_event("select-system:tauceti")     # "Starbase 12"
    rows = list(_rows(_payload(p.render_payload())).values())
    assert len(rows) == 1
    assert rows[0]["label"] == "Starbase 12"


def test_setting_course_from_a_live_row_yields_that_rows_module():
    """Resolved through the menu node, not by looking the id up in the bake —
    so a row the catalog has never heard of is still actionable."""
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6", course_menu=_menu_with_an_unbaked_region())
    p.dispatch_event("select-system:vesuvi")
    rid = _payload(p.render_payload())["warp_points"][0]["id"]
    assert p.dispatch_event("set-course:" + rid) is True
    assert seen == ["Systems.Vesuvi.Vesuvi7"]


def test_falls_back_to_the_baked_catalog_with_no_menu_attached():
    """QuickBattle attaches no Set Course menu. The map must still be usable,
    so the baked catalog remains the fallback — never the primary source."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")                    # no course_menu
    p.dispatch_event("select-system:vesuvi")
    rows = _rows(_payload(p.render_payload()))
    assert "vesuvi-dust-cloud" in rows


def test_the_missions_own_destination_row_is_marked(monkeypatch):
    """E3M2.py:2124 sets the warp button to Systems.Vesuvi.Vesuvi4, i.e.
    Vesuvi Dust Cloud. Selecting Vesuvi must show WHICH region that is."""
    _with_warp_button(monkeypatch, dest="Systems.Vesuvi.Vesuvi4")
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    p.dispatch_event("select-system:vesuvi")
    rows = _rows(_payload(p.render_payload()))
    assert rows["vesuvi-dust-cloud"]["mission"] is True


def test_other_rows_in_the_same_system_are_not_marked(monkeypatch):
    _with_warp_button(monkeypatch, dest="Systems.Vesuvi.Vesuvi4")
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    p.dispatch_event("select-system:vesuvi")
    rows = _rows(_payload(p.render_payload()))
    assert rows["geki-colony"]["mission"] is False
    assert rows["haven-colony"]["mission"] is False


def test_no_row_is_marked_when_no_mission_set_a_destination(monkeypatch):
    _with_warp_button(monkeypatch, dest=None)
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    p.dispatch_event("select-system:vesuvi")
    rows = _rows(_payload(p.render_payload()))
    assert all(r["mission"] is False for r in rows.values())


def test_browsing_to_another_row_keeps_the_mission_row_marked(monkeypatch):
    """The player clicking Geki Colony overwrites the live destination. If
    the mark were read from that, the mission's hint would be destroyed by
    the first click — the reason the latch exists."""
    import App
    _with_warp_button(monkeypatch, dest="Systems.Vesuvi.Vesuvi4")
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Tevron1")
    p.dispatch_event("select-system:vesuvi")
    p.dispatch_event("set-course:geki-colony")
    App.SortedRegionMenu_GetWarpButton().set_player_destination(seen[-1])
    p.dispatch_event("select-system:vesuvi")     # player re-opens the system
    rows = _rows(_payload(p.render_payload()))
    assert rows["vesuvi-dust-cloud"]["mission"] is True


def test_close_releases_the_sdk_menu_handle():
    """The panel outlives mission swaps; the SortedRegionMenu does not.
    Holding it past close() keeps the outgoing mission's menu (and everything
    it owns) alive — the failure shape this project has hit repeatedly."""
    p = StarMapPanel()
    menu = _FakeMenu("Set Course", [_FakeMenu("Vesuvi", [])])
    p.open(set_name="Vesuvi6", course_menu=menu)
    p.close()
    assert p._course_menu is None


def test_payload_carries_nebula_labels():
    """The baked nebula `name` had no consumer: it reached disc["label"] and
    stopped there. The payload must carry them so the JS can render them —
    subordinate to the system labels, but present."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    data = _payload(p.render_payload())
    assert data["disc_labels"], "no nebula labels in the payload"
    assert any("Nebula" in d["label"] or "Veil" in d["label"]
               for d in data["disc_labels"])
    assert set(data["disc_labels"][0]) == {"label", "x", "y", "visible"}


def test_disc_labels_are_empty_while_the_panel_is_closed():
    """Same rule the system labels follow: a closed panel projects nothing."""
    p = StarMapPanel()
    assert _payload(p.render_payload())["disc_labels"] == []


def test_here_marker_absent_when_the_set_is_unmapped():
    """A misplaced 'you are here' is worse than none (spec §5)."""
    p = StarMapPanel()
    p.open(set_name="SomewhereUnmapped")
    data = _payload(p.render_payload())
    assert data["here_system"] is None


def test_orbit_and_zoom_events_move_the_camera_not_the_anchor():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    anchor, dist = p.cam.anchor, p.cam.camera.distance
    assert p.dispatch_event("orbit:0.3,0.1") is True
    assert p.dispatch_event("zoom:-2") is True
    assert p.cam.anchor == anchor
    assert p.cam.camera.distance < dist


def test_headless_construction_without_a_callback_is_safe():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    data = _payload(p.render_payload())
    wp = next(w for w in data["warp_points"] if w["available"])
    assert p.dispatch_event("set-course:" + wp["id"]) is True  # no crash


def test_course_system_key_present_and_none_when_no_course_set():
    """Distinct from selected_system: the CEF layer (Task 6) needs three
    visually distinct states — here, course, and mission — so the payload
    must carry course_system even when nothing has been set yet."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    data = _payload(p.render_payload())
    assert "course_system" in data
    assert data["course_system"] is None


def test_course_system_resolves_from_the_sdk_warp_button(monkeypatch):
    import App

    class _FakeWarpButton:
        def GetDestination(self):
            return "Vesuvi6"

    monkeypatch.setattr(App, "SortedRegionMenu_GetWarpButton",
                         lambda: _FakeWarpButton())
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    data = _payload(p.render_payload())
    assert data["course_system"] == "vesuvi"


def test_rect_tracks_the_live_cef_view_size():
    """The CEF view tracks the host window's size in points, and the large
    modal is both sized from it (80vw x 80vh) and flex-centred in it, so a
    fixed rect only coincides with its own chrome at one size. set_view_size
    moves labels, picks and the GL scissor together — they all read
    self.rect."""
    from engine.ui.star_map_panel import MAP_RECT, rect_for_view

    p = StarMapPanel()
    assert p.rect == MAP_RECT == (435, 100, 717, 494)

    p.set_view_size(1512, 983)
    assert p.rect == rect_for_view(1512, 983)
    # Modal 1209.6 x 786.4, centred: content left 151.2, top 98.3 + 28; the
    # map is the right 70% of the body, from 151.2 + 362.88 to 1360.8.
    assert p.rect == (514, 126, 847, 704)


def test_the_rect_is_the_large_modal_body_at_its_size_floor():
    """Below 1125x700 the 80% rule would undercut the 900x560 floor, so the
    modal stops shrinking and the map keeps a usable 630x478 (70% of a
    900-wide body)."""
    from engine.ui.star_map_panel import rect_for_view

    # 1000x600: modal floored to 900x560, centred at (50, 20); the map starts
    # 270 in, past the info panel.
    assert rect_for_view(1000, 600) == (320, 48, 630, 478)
    # Smaller than the floor (live: a ~680-wide window): the modal shrinks to
    # 96% of the view, 652.8 x 480 at (13.6, 10), and the map stays inside it.
    assert rect_for_view(680, 500) == (209, 38, 457, 398)


def test_rect_origin_is_clamped_for_views_smaller_than_the_modal():
    """A negative origin would be rejected by the GL scissor and would
    mis-offset every pick."""
    p = StarMapPanel()
    p.set_view_size(640, 400)
    assert p.rect[0] >= 0 and p.rect[1] >= 0


def test_picking_follows_the_resized_rect():
    """Picking hit-tests in CEF-view coordinates against self.rect, so a
    click that lands on a star in the resized view must not be judged
    against the old rect."""
    from engine.ui import star_map

    p = StarMapPanel()
    p.set_view_size(1512, 983)
    p.open(set_name="Vesuvi6")
    rx, ry, _w, _h = p.rect
    labels = [l for l in star_map.project_points(p.scene, p.cam, p.rect)
              if l["visible"]]
    assert labels, "no projected systems to pick"
    hit = labels[0]
    assert p.dispatch_event("pick:%f,%f" % (rx + hit["x"], ry + hit["y"])) is True
    assert p._selected_system is not None


# --- the target popup is modal over the map -------------------------------



def test_the_map_stays_live_after_a_star_is_selected():
    """The destination popup used to freeze orbit, zoom and picking while it
    was up. It is gone, so selecting a star leaves the map fully usable."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    dist, yaw = p.cam.camera.distance, p.cam.camera.yaw

    assert p.dispatch_event("orbit:0.5,0.2") is True
    assert p.dispatch_event("zoom:-3") is True
    assert p.cam.camera.yaw != yaw
    assert p.cam.camera.distance != dist


def test_the_popup_payload_and_back_action_are_gone():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    data = _payload(p.render_payload())
    for key in ("targets_open", "targets_title", "description"):
        assert key not in data, key
    assert p.dispatch_event("back") is False


def test_map_input_resumes_after_back():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    p.dispatch_event("back")
    before = p.cam.camera.yaw
    assert p.dispatch_event("orbit:0.5,0.2") is True
    assert p.cam.camera.yaw != before


def test_set_course_still_works_from_the_popup():
    """The popup gates MAP actions only — choosing a target must still reach
    on_course_set, which is the whole point of the panel."""
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    wp = next(w for w in _payload(p.render_payload())["warp_points"]
              if w["available"])
    assert p.dispatch_event("set-course:" + wp["id"]) is True
    assert len(seen) == 1
    assert p.is_open() is True          # stays open; Warp closes it


# --- the in-modal Warp button ---------------------------------------------

def _with_warp_button(monkeypatch, dest=None):
    """Point App.SortedRegionMenu_GetWarpButton at a REAL STWarpButton.

    This was a two-method hand-rolled double. It could not see the mission
    latch, and a double that lags the real widget is how this codebase has
    hidden bugs before — so the panel is tested against the widget it
    actually talks to.
    """
    import App
    from engine.appc.tg_ui.st_widgets import STWarpButton
    btn = STWarpButton()
    if dest is not None:
        btn.SetDestination(dest)
    monkeypatch.setattr(App, "SortedRegionMenu_GetWarpButton",
                        lambda: btn, raising=False)
    return btn


def test_warp_is_disabled_until_a_course_is_set(monkeypatch):
    _with_warp_button(monkeypatch, dest=None)
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert _payload(p.render_payload())["warp_enabled"] is False


def test_warp_enables_once_the_warp_button_holds_a_destination(monkeypatch):
    """Read from the SDK warp button, not from a flag this panel sets — so a
    course plotted before the map opened, or from the old Set Course list,
    enables it too."""
    _with_warp_button(monkeypatch, dest="Systems.Vesuvi.Vesuvi4")
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert _payload(p.render_payload())["warp_enabled"] is True


def test_warp_engages_the_same_hook_as_the_helm_button_and_closes(monkeypatch):
    btn = _with_warp_button(monkeypatch, dest="Systems.Vesuvi.Vesuvi4")
    engaged = []
    p = StarMapPanel(on_warp_engage=engaged.append)
    p.open(set_name="Vesuvi6")

    assert p.dispatch_event("warp") is True
    assert engaged == [btn], "must hand the SDK warp button to the same hook"
    assert p.is_open() is False


def test_warp_without_a_course_is_refused(monkeypatch):
    """The greyed button is a hint, not the guard: dispatch re-checks, so a
    stale payload or a synthetic event cannot warp with no destination."""
    _with_warp_button(monkeypatch, dest=None)
    engaged = []
    p = StarMapPanel(on_warp_engage=engaged.append)
    p.open(set_name="Vesuvi6")

    assert p.dispatch_event("warp") is False
    assert engaged == []
    assert p.is_open() is True


def test_warp_label_falls_back_without_the_tgl(monkeypatch):
    """Headless (or game/ absent) must still render a usable button rather
    than an empty one."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert _payload(p.render_payload())["warp_label"]


def test_setting_a_course_enables_warp_in_the_same_payload(monkeypatch):
    """End to end: pick a target, and the button the player must press next
    is live without reopening anything."""
    btn = _with_warp_button(monkeypatch, dest=None)
    p = StarMapPanel(on_course_set=btn.SetDestination)
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:vesuvi")
    wp = next(w for w in _payload(p.render_payload())["warp_points"]
              if w["available"])
    p.dispatch_event("set-course:" + wp["id"])

    data = _payload(p.render_payload())
    assert data["warp_enabled"] is True
    assert p.is_open() is True


def test_labels_carry_whether_the_system_is_offered():
    """The dot dims in GL; the label is CEF and must dim with it, or a bright
    name sits over a dimmed star and still reads as a destination."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    labels = {l["id"]: l for l in _payload(p.render_payload())["labels"]}
    assert labels["vesuvi"]["offered"] is True
    assert any(l["offered"] is False for l in labels.values())


# --- BC's third marker: the pointer arrow ----------------------------------
# E1M1 never calls SetMissionName on Starbase 12 and never pre-sets the warp
# button. It says "go here" with MissionLib.ShowPointerArrow on the Set Course
# submenu node (E1M1.py:3607-3613), which engine.ui.ui_attention records.

@pytest.fixture
def no_arrows():
    from engine.ui import ui_attention
    ui_attention.hide_pointer_arrows()
    yield
    ui_attention.hide_pointer_arrows()


def _e1m1_course_menu():
    """Tau Ceti as the SDK folds it: two sibling nodes, one map system.

    Systems/Utils builds "Starbase 12" and "Dry Dock" as separate top-level
    entries (E1M1.py:669-670) that both resolve to tauceti.
    """
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    sc = SortedRegionMenu_CreateW("Set Course")
    sb = SortedRegionMenu_CreateW("Starbase 12", "Systems.Starbase12.Starbase12")
    dd = SortedRegionMenu_CreateW("Dry Dock", "Systems.DryDock.DryDock")
    sc.AddChild(sb, 0, 0, 0)
    sc.AddChild(dd, 0, 0, 0)
    return sc, sb, dd


def test_an_arrowed_system_is_marked_as_the_objective(no_arrows):
    from engine.ui import ui_attention
    menu, sb, _dd = _e1m1_course_menu()
    ui_attention.show_pointer_arrow(None, sb)      # E1M1's "go to Starbase 12"
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=menu)
    assert _payload(p.render_payload())["mission_systems"] == ["tauceti"]


def test_the_arrowed_row_marks_and_its_sibling_does_not(no_arrows):
    """Tau Ceti lists both folded nodes. Only the one BC pointed at is the
    objective — this is the distinction the whole feature exists to draw."""
    from engine.ui import ui_attention
    menu, sb, _dd = _e1m1_course_menu()
    ui_attention.show_pointer_arrow(None, sb)
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=menu)
    p.dispatch_event("select-system:tauceti")
    rows = {r["label"]: r for r in _payload(p.render_payload())["warp_points"]}
    assert rows["Starbase 12"]["mission"] is True
    assert rows["Dry Dock"]["mission"] is False


def test_hiding_the_arrows_clears_the_mark(no_arrows):
    """HidePointerArrows empties the set wholesale, so the objective mark must
    go with it — the tutorial has moved on.

    A SECOND system is offered here on purpose: with only one, the mark would
    survive by elimination and this would pass without the arrow ever being
    consulted."""
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    from engine.ui import ui_attention
    menu, sb, _dd = _e1m1_course_menu()
    menu.AddChild(SortedRegionMenu_CreateW("Vesuvi", "Systems.Vesuvi.Vesuvi6"),
                  0, 0, 0)
    ui_attention.show_pointer_arrow(None, sb)
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=menu)
    assert _payload(p.render_payload())["mission_systems"] == ["tauceti"]
    ui_attention.hide_pointer_arrows()
    p.invalidate()
    assert _payload(p.render_payload())["mission_systems"] == []


def test_an_arrow_on_a_system_with_regions_marks_its_default_region(no_arrows):
    """E1M1 points at "Vesuvi" itself (E1M1.py:3603), never a region inside
    it. The system node carries its own default — the region a click on it
    reaches (Systems/Utils.py:24) — so that row, Haven, is the objective."""
    from engine.ui import ui_attention
    menu = _e3m2_course_menu()
    vesuvi = _sm.get(menu, '_children')[0]
    ui_attention.show_pointer_arrow(None, vesuvi)
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=menu)
    p.dispatch_event("select-system:vesuvi")
    rows = {r["label"]: r for r in _payload(p.render_payload())["warp_points"]}
    assert rows["Haven Colony"]["mission"] is True
    assert rows["Geki Colony"]["mission"] is False
    assert rows["Vesuvi Dust Cloud"]["mission"] is False


# --- hidden labels + the "show all" escape hatch ---------------------------
# The offer decides which system NAMES are drawn. Unlisted stars keep their
# dot (and stay clickable), they just don't shout. A toggle restores the rest
# for a player who wants to navigate somewhere the mission has no opinion on.

def test_labels_are_hidden_by_default_for_unoffered_systems():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    data = _payload(p.render_payload())
    assert data["show_all_labels"] is False
    labels = {l["id"]: l for l in data["labels"]}
    assert labels["vesuvi"]["offered"] is True
    assert any(l["offered"] is False for l in labels.values())


def test_the_toggle_is_offered_only_when_something_is_hidden():
    """No menu attached (QuickBattle) means nothing is withheld, so a
    'show all' control would be a switch with nothing on the other side."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")                      # no course_menu
    assert _payload(p.render_payload())["has_hidden_labels"] is False

    q = StarMapPanel()
    q.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    assert _payload(q.render_payload())["has_hidden_labels"] is True


def test_toggling_show_all_flips_the_flag():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    assert p.dispatch_event("toggle-labels") is True
    assert _payload(p.render_payload())["show_all_labels"] is True
    assert p.dispatch_event("toggle-labels") is True
    assert _payload(p.render_payload())["show_all_labels"] is False


def test_show_all_resets_between_openings():
    """It is a transient look-around, not a preference: re-opening Set Course
    should present the mission's own shortlist again."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    p.dispatch_event("toggle-labels")
    p.close()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    assert _payload(p.render_payload())["show_all_labels"] is False


def test_a_menu_that_offers_nothing_leaves_the_map_fully_labelled():
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    p = StarMapPanel()
    p.open(set_name="Vesuvi6",
           course_menu=SortedRegionMenu_CreateW("Set Course"))   # no children
    data = _payload(p.render_payload())
    assert data["has_hidden_labels"] is False
    assert all(l["offered"] for l in data["labels"])


def test_the_system_you_are_in_keeps_its_label():
    p = StarMapPanel()
    p.open(set_name="Riha1", course_menu=_e3m2_course_menu())   # Riha unoffered
    labels = {l["id"]: l for l in _payload(p.render_payload())["labels"]}
    assert labels["riha"]["offered"] is True


# --- the you-are-here arrow ------------------------------------------------

def test_the_payload_locates_the_here_arrow():
    """CEF draws the arrow, so it needs the star's projected position — the
    same projection the labels use, so arrow and label cannot disagree."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    data = _payload(p.render_payload())
    assert data["here_system"] == "vesuvi"
    marker = data["here_marker"]
    label = next(l for l in data["labels"] if l["id"] == "vesuvi")
    assert (marker["x"], marker["y"]) == (label["x"], label["y"])
    assert marker["visible"] is label["visible"]


def test_no_here_arrow_when_the_players_system_is_unknown():
    """Deep space / an unmapped set resolves to no system. A marker at the
    origin would claim the player is somewhere they are not."""
    p = StarMapPanel()
    p.open(set_name="SomewhereUnmapped")
    data = _payload(p.render_payload())
    assert data["here_system"] is None
    assert data["here_marker"] is None


# --- objective by elimination ---------------------------------------------
# When the Set Course menu offers exactly ONE system, that system is where the
# mission is sending you: there is nowhere else to go, so saying so cannot
# mislead. Covers E1M1's and E8M1's opening stretch, where BC raises no
# objective signal of its own until a scripted beat fires.

def _single_system_menu():
    """E1M1's shape: two menu nodes, both folding onto Tau Ceti."""
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    sc = SortedRegionMenu_CreateW("Set Course")
    sc.AddChild(SortedRegionMenu_CreateW("Starbase 12",
                                         "Systems.Starbase12.Starbase12"),
                0, 0, 0)
    sc.AddChild(SortedRegionMenu_CreateW("Dry Dock",
                                         "Systems.DryDock.DryDock"), 0, 0, 0)
    return sc


def test_a_sole_offered_system_is_the_objective():
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=_single_system_menu())
    assert _payload(p.render_payload())["mission_systems"] == ["tauceti"]


def test_elimination_needs_the_offer_to_be_unambiguous():
    """E3M2 offers two systems and names one. With a choice available,
    elimination must not guess — the real signal decides."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=_e3m2_course_menu())
    assert _payload(p.render_payload())["mission_systems"] == []


def test_a_named_system_still_wins_over_elimination():
    from engine.appc.tg_ui.st_widgets import SortedRegionMenu_CreateW
    menu = _e3m2_course_menu()
    _sm.get(menu, '_children')[0].SetMissionName("Maelstrom.Episode3.E3M2.E3M2")
    p = StarMapPanel()
    p.open(set_name="Vesuvi6", course_menu=menu)
    assert _payload(p.render_payload())["mission_systems"] == ["vesuvi"]


def test_no_menu_means_no_elimination():
    """QuickBattle attaches no Set Course menu. 'Nothing offered' is not
    'one thing offered' — nothing may be marked."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert _payload(p.render_payload())["mission_systems"] == []


def test_elimination_marks_the_system_not_a_row():
    """Tau Ceti lists Starbase 12 and Dry Dock. Elimination says WHICH SYSTEM
    the mission means, never which region of it — same rule as a pointer arrow
    aimed at a system that has regions."""
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=_single_system_menu())
    p.dispatch_event("select-system:tauceti")
    rows = _rows(_payload(p.render_payload()))
    assert all(r["mission"] is False for r in rows.values())


def test_the_map_takes_70_percent_at_every_size():
    """No breakpoint: the info panel takes the left 30% at every size."""
    from engine.ui.star_map_panel import rect_for_view

    # 1024x768: modal floored to 900 wide (80% would be 819.2), map = its
    # right 70% (630 of 900).
    assert rect_for_view(1024, 768) == (332, 105, 630, 532)
    assert rect_for_view(1000, 600) == (320, 48, 630, 478)


def _info(p):
    p.invalidate()                    # render_payload is diff-gated
    return json.loads(p.render_payload()[len("setStarMapPanel("):-2])["info"]


def test_the_info_panel_opens_on_the_players_system():
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    info = _info(p)
    assert info["system"] == "tevron"
    assert info["is_here"] is True
    assert info["name"]


def test_clicking_a_star_moves_the_info_panel_and_setting_a_course_keeps_it():
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    p.dispatch_event("select-system:vesuvi")
    info = _info(p)
    assert info["system"] == "vesuvi" and info["is_here"] is False
    assert info["detail"], "Vesuvi has a written description"
    # Setting a course clears the selection, not the panel: it keeps
    # describing what the player last looked at.
    p.invalidate()
    wp = next(w for w in _payload(p.render_payload())["warp_points"]
              if w["available"])
    p.dispatch_event("set-course:" + wp["id"])
    assert _info(p)["system"] == "vesuvi"


def test_reopening_the_map_returns_the_info_panel_home():
    p = StarMapPanel()
    p.open(set_name="Tevron1")
    p.dispatch_event("select-system:vesuvi")
    p.close()
    p.open(set_name="Tevron1")
    assert _info(p)["system"] == "tevron"


def test_no_info_outside_charted_space():
    p = StarMapPanel()
    p.open(set_name="NoSuchSet")
    assert _info(p) is None


def test_the_map_opens_on_the_cluster_centre_not_the_player():
    """Wherever the player is, the camera looks at the middle of the chart;
    the player's system is still known, for the arrow and the info panel."""
    from engine.ui import star_map

    centre = star_map.cluster_centre()
    for set_name in ("Vesuvi6", "Tevron1", "NoSuchSet"):
        p = StarMapPanel()
        p.open(set_name=set_name)
        assert p.cam.anchor == centre, set_name
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert _payload(p.render_payload())["here_system"] == "vesuvi"


def _dest_rows(p):
    p.invalidate()                    # render_payload is diff-gated
    return _payload(p.render_payload())["warp_points"]


def test_the_info_panel_lists_its_own_systems_destinations_on_open():
    """No click needed: the panel opens on the player's system, and lists
    where in it they can go — the in-system dash case."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    from engine.appc import sector_model as sm
    ids = [r["id"] for r in _dest_rows(p)]
    assert ids and ids == [w["id"] for w in sm.warp_points_for("vesuvi")], ids


def test_the_destination_list_follows_the_star_clicked():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    p.dispatch_event("select-system:tevron")
    from engine.appc import sector_model as sm
    ids = [r["id"] for r in _dest_rows(p)]
    assert ids and ids == [w["id"] for w in sm.warp_points_for("tevron")], ids


def test_a_crosshair_sets_the_course_and_marks_its_row(monkeypatch):
    btn = _with_warp_button(monkeypatch, dest=None)
    p = StarMapPanel(on_course_set=btn.SetDestination)
    p.open(set_name="Vesuvi6")
    row = next(r for r in _dest_rows(p) if r["available"])
    assert row["course"] is False

    assert p.dispatch_event("set-course:" + row["id"]) is True
    assert btn.GetDestination()
    rows = _dest_rows(p)
    assert [r["course"] for r in rows if r["id"] == row["id"]] == [True]
    assert sum(r["course"] for r in rows) == 1
    # The list stays where it was: setting a course does not move the panel.
    assert [r["id"] for r in rows] == [r["id"] for r in _dest_rows(p)]


def _click_xy(p, system_id):
    """CEF-view coordinates of a visible system's star."""
    from engine.ui import star_map
    rx, ry, _w, _h = p.rect
    for l in star_map.project_points(p.scene, p.cam, p.rect):
        if l["id"] == system_id and l["visible"]:
            return rx + l["x"], ry + l["y"]
    pytest.skip(system_id + " is not on screen from the opening view")


@pytest.mark.parametrize("system_id, outermost", [
    ("vesuvi", "Systems.Vesuvi.Vesuvi6"),
    ("tevron", "Systems.Tevron.Tevron2"),
    ("riha", "Systems.Riha.Riha1"),
])
def test_double_clicking_a_star_sets_course_to_its_outermost_region(
        system_id, outermost):
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6")
    x, y = _click_xy(p, system_id)
    assert p.dispatch_event("pick-course:%f,%f" % (x, y)) is True
    assert seen == [outermost]
    # ...and the info panel follows the star, as a single click would.
    assert _info(p)["system"] == system_id


def test_tau_ceti_with_no_default_takes_its_last_destination():
    """Tau Ceti folds Starbase 12 and Dry Dock onto one star and has no
    system default of its own."""
    p = StarMapPanel()
    assert p._outermost_module("tauceti") == "Systems.Starbase12.Starbase12"


def test_the_outermost_module_follows_a_missions_set_region_name():
    """Episode4.py:187 moves Nepenthe's default; the double-click must land
    where a click on the Set Course system row would — the live menu, not
    the offline bake."""
    menu = _e3m2_course_menu()
    _sm.get(menu, '_children')[0].SetRegionName("Systems.Vesuvi.Vesuvi4")
    p = StarMapPanel()
    p.open(set_name="Starbase12", course_menu=menu)
    assert p._outermost_module("vesuvi") == "Systems.Vesuvi.Vesuvi4"


def test_double_clicking_empty_space_sets_nothing():
    seen = []
    p = StarMapPanel(on_course_set=seen.append)
    p.open(set_name="Vesuvi6")
    rx, ry, _w, _h = p.rect
    assert p.dispatch_event("pick-course:%f,%f" % (rx + 1, ry + 1)) is True
    assert seen == []


def _search(p, query):
    p.dispatch_event("search:" + query)
    p.invalidate()
    return _payload(p.render_payload())["search_results"]


def test_search_finds_a_star_by_name_case_insensitively():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    hits = _search(p, "vEsU")
    assert hits[0] == {"system": "vesuvi", "name": hits[0]["name"], "via": None}


def test_search_finds_the_star_a_destination_is_in():
    """Searching a region name ("starbase 12") yields the star it orbits."""
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    hits = _search(p, "starbase%2012")          # URL-encoded, as the JS sends
    assert [h["system"] for h in hits] == ["tauceti"]
    assert hits[0]["via"] == "Starbase 12"


def test_search_ranks_name_prefix_then_name_then_destination():
    from engine.ui.star_map_panel import StarMapPanel as P
    p = P()
    p.open(set_name="Vesuvi6")
    hits = _search(p, "a")
    ranks = [0 if h["name"].lower().startswith("a") else
             1 if h["via"] is None else 2 for h in hits]
    assert ranks == sorted(ranks)


def test_search_is_capped_and_empty_for_no_query():
    from engine.ui.star_map_panel import SEARCH_MAX_RESULTS
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert len(_search(p, "e")) <= SEARCH_MAX_RESULTS
    assert _search(p, "") == []
    assert _search(p, "%20%20") == []
    assert _search(p, "zzzz-no-such-star") == []


def test_reopening_the_map_clears_the_search():
    p = StarMapPanel()
    p.open(set_name="Vesuvi6")
    assert _search(p, "vesuvi")
    p.close()
    p.open(set_name="Vesuvi6")
    p.invalidate()
    data = _payload(p.render_payload())
    assert data["search_query"] == "" and data["search_results"] == []


# --- faction icons (Mark, 2026-10-25) --------------------------------------
# A faction's emblem sits between the star and its name for every system
# holding one of its standing home stations. Presence is stations only.

def _insignia_uri(name):
    from engine.ship_catalog import insignia_path
    return insignia_path(name).resolve().as_uri()


def _labels(p):
    p.invalidate()                    # render_payload is diff-gated
    return {l["id"]: l for l in _payload(p.render_payload())["labels"]}


def test_labels_carry_the_emblem_of_each_faction_with_a_station():
    from engine.systems import home_stations
    home_stations.reset()
    p = StarMapPanel()
    p.open(set_name="Starbase12")
    labels = _labels(p)
    assert labels["tauceti"]["icons"] == [_insignia_uri("Federation")]
    assert labels["prendel"]["icons"] == [_insignia_uri("Cardassian")]
    assert labels["biranu"]["icons"] == []
    assert labels["vesuvi"]["icons"] == []


def test_a_faction_without_an_emblem_gets_no_icon(monkeypatch):
    from engine.systems import station_factions
    monkeypatch.setattr(station_factions, "factions_by_system",
                        lambda: {"tauceti": ("Federation", "Kessok")})
    p = StarMapPanel()
    p.open(set_name="Starbase12")
    assert _labels(p)["tauceti"]["icons"] == [_insignia_uri("Federation")]


def test_icons_are_read_again_each_time_the_map_opens(monkeypatch):
    """A station destroyed since the last opening loses its icon next time."""
    from engine.systems import station_factions
    p = StarMapPanel()
    monkeypatch.setattr(station_factions, "factions_by_system",
                        lambda: {"prendel": ("Cardassian",)})
    p.open(set_name="Starbase12")
    assert _labels(p)["prendel"]["icons"] == [_insignia_uri("Cardassian")]
    p.close()
    monkeypatch.setattr(station_factions, "factions_by_system", lambda: {})
    p.open(set_name="Starbase12")
    assert _labels(p)["prendel"]["icons"] == []


def test_a_broken_faction_lookup_leaves_the_map_working(monkeypatch):
    from engine.systems import station_factions
    def boom():
        raise RuntimeError("no catalog")
    monkeypatch.setattr(station_factions, "factions_by_system", boom)
    p = StarMapPanel()
    p.open(set_name="Starbase12")
    labels = _labels(p)
    assert labels and all(l["icons"] == [] for l in labels.values())


def _available_rows(p):
    data = _payload(p.render_payload())
    return [w for w in data["warp_points"] if w["available"]], data


def test_deep_space_offers_the_quick_battle_arena_once_loaded():
    """#44: after warping out of a Quick Battle, Deep Space showed on the map
    but had no destination, so there was no way back to the fight. Deep Space
    has no charted warp point and no system module; the arena is the loaded
    QuickBattleRegion set (sector_model maps it onto "deepspace"), which
    carries its region module."""
    import App
    arena = App.SetClass_Create()
    App.g_kSetManager.AddSet(arena, "QuickBattleRegion")
    arena.SetRegionModule("Systems.QuickBattle.QuickBattleRegion")
    try:
        seen = []
        p = StarMapPanel(on_course_set=seen.append)
        p.open(set_name="Starbase12")
        p.dispatch_event("select-system:deepspace")
        rows, data = _available_rows(p)
        assert [w["id"] for w in rows] == [
            "Systems.QuickBattle.QuickBattleRegion"]
        assert rows[0]["label"] == "Deep Space"
        assert data["warp_note"] is None
        assert p.dispatch_event("set-course:" + rows[0]["id"]) is True
        assert seen == ["Systems.QuickBattle.QuickBattleRegion"]
        # A double-click on the Deep Space star lands in the arena too.
        assert (p._outermost_module("deepspace")
                == "Systems.QuickBattle.QuickBattleRegion")
    finally:
        App.g_kSetManager.RemoveSet("QuickBattleRegion")


def test_deep_space_without_a_loaded_arena_is_still_unavailable():
    p = StarMapPanel()
    p.open(set_name="Starbase12")
    p.dispatch_event("select-system:deepspace")
    rows, _ = _available_rows(p)
    assert rows == []


def test_loaded_sets_never_replace_a_charted_systems_rows():
    """The loaded-set row is a fallback for a system with nothing else: a
    loaded region set in a charted system (and the transit set "warp") adds
    no row of its own."""
    import App
    extra = App.SetClass_Create()
    App.g_kSetManager.AddSet(extra, "Vesuvi4")
    extra.SetRegionModule("Systems.Vesuvi.Vesuvi4")
    warp = App.SetClass_Create()
    App.g_kSetManager.AddSet(warp, "warp")
    warp.SetRegionModule("Systems.QuickBattle.QuickBattleRegion")
    try:
        p = StarMapPanel()
        p.open(set_name="Starbase12")
        p.dispatch_event("select-system:vesuvi")
        ids = [w["id"] for w in _available_rows(p)[0]]
        assert ids and all(not i.startswith("Systems.") for i in ids)
        p.dispatch_event("select-system:deepspace")
        assert _available_rows(p)[0] == []
    finally:
        App.g_kSetManager.RemoveSet("Vesuvi4")
        App.g_kSetManager.RemoveSet("warp")


def test_the_sdk_deep_space_set_adds_no_deep_space_row():
    """Campaign missions (E7M1 and others) load the SDK's own DeepSpace set.
    Only Quick Battle's arena stands in for Deep Space's missing destinations,
    so a mission gets no destination it never offered, and the arena never
    shares the system with a second "Deep Space" row."""
    import App
    deep = App.SetClass_Create()
    App.g_kSetManager.AddSet(deep, "DeepSpace")
    deep.SetRegionModule("Systems.DeepSpace.DeepSpace")
    try:
        p = StarMapPanel()
        p.open(set_name="Starbase12")
        p.dispatch_event("select-system:deepspace")
        assert _available_rows(p)[0] == []
        assert p._outermost_module("deepspace") is None
        arena = App.SetClass_Create()
        App.g_kSetManager.AddSet(arena, "QuickBattleRegion")
        arena.SetRegionModule("Systems.QuickBattle.QuickBattleRegion")
        p.invalidate()
        assert [w["id"] for w in _available_rows(p)[0]] == [
            "Systems.QuickBattle.QuickBattleRegion"]
    finally:
        App.g_kSetManager.RemoveSet("DeepSpace")
        App.g_kSetManager.RemoveSet("QuickBattleRegion")
