"""Bridge Editor dev panel (spec 2026-10-08-bridge-emitters §4, §7, §8)."""
import json

import pytest

from engine.bridge_editor import lighting_doc as ld
from engine.ui import bridge_emitters_panel as bep

HASH = "0123456789abcdef"
INFO = {
    "source": "/abs/Dbridge.NIF", "content_hash": HASH,
    "meshes": [
        {"mesh": 0, "block": 3, "name": "floor", "node_chain": ["Scene Root"],
         "textures": [], "material": 0},
        {"mesh": 1, "block": 7, "name": "redalertpanel",
         "node_chain": ["Scene Root", "Red On GlowAlpha"],
         "textures": ["redalertpanel.tga"], "material": 1,
         # One `_orm` map drives both channels: they are always equal.
         "maps": {"roughness": True, "metalness": True, "normal": False}},
        # Stock DBridge: every shape is unnamed; the owning node names it.
        {"mesh": 2, "block": 11, "name": "",
         "node_chain": ["", "Gamma", "wall side pnls 11"],
         "textures": ["Map 20.tga"], "material": 2},
    ],
}
POSE = ((0.0, 0.0, 50.0), (0.0, 1.0, 50.0), (0.0, 0.0, 1.0), 0.785398)


class FakeIO:
    """`layers` = the meshes stacked front-to-back under the cursor."""

    def __init__(self, hit_mesh=1):
        self.layers = [hit_mesh]
        self.highlights = []
        self.traces = []

    @property
    def hit_mesh(self):
        return self.layers[0] if self.layers else None

    @hit_mesh.setter
    def hit_mesh(self, mesh):
        self.layers = [] if mesh is None else [mesh]

    def model_identity(self, iid):
        return INFO

    def ray_trace_mesh_pick(self, iid, origin, direction, max_dist, exclude=()):
        self.traces.append((origin, direction, tuple(exclude)))
        mesh = next((m for m in self.layers if m not in exclude), None)
        if mesh is None:
            return None
        return ((0, 10, 50), (0, -1, 0), 10.0, mesh, 0)

    def set_bridge_highlight(self, iid, selected, hover):
        self.highlights.append((iid, selected, hover))


class FakeKeys:
    MOUSE_BUTTON_LEFT, MOUSE_BUTTON_RIGHT = 0, 1
    KEY_W, KEY_S, KEY_A, KEY_D, KEY_Q, KEY_E = 10, 11, 12, 13, 14, 15
    KEY_LEFT_SHIFT, KEY_RIGHT_SHIFT, KEY_LEFT_ALT, KEY_RIGHT_ALT = 20, 21, 22, 23


class FakeH:
    keys = FakeKeys

    def __init__(self):
        self.buttons = set()
        self.held = set()
        self.cursor = (400.0, 300.0)
        self.delta = (0.0, 0.0)
        self.locked = []
        self.scroll = 0.0

    def consume_scroll_y(self):
        v, self.scroll = self.scroll, 0.0
        return v

    def mouse_button_state(self, b):
        return b in self.buttons

    def key_state(self, k):
        return k in self.held

    def cursor_pos(self):
        return self.cursor

    def framebuffer_size(self):
        return (1600, 1200)

    def window_size(self):
        return (800, 600)          # dsf 2

    def consume_mouse_delta(self):
        d, self.delta = self.delta, (0.0, 0.0)
        return d

    def set_cursor_locked(self, on):
        self.locked.append(bool(on))


class FakeHDsf1(FakeH):
    """Same as FakeH but window_size == framebuffer_size (dsf 1), so the
    dock's CSS-pixel width maps 1:1 onto framebuffer pixels."""

    def window_size(self):
        return self.framebuffer_size()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ld.paths, "game_asset_dirs", lambda rel: [tmp_path / "stock" / rel])
    monkeypatch.setattr(ld.paths, "project_asset_root", lambda: tmp_path)
    t = [0.0]
    io = FakeIO()
    p = bep.BridgeEmittersPanel(pose_provider=lambda: POSE,
                                instance_provider=lambda: "iid",
                                in_bridge_provider=lambda: True,
                                clock=lambda: t[0], io=io)
    return p, io, FakeH(), t, tmp_path


def click(p, h, xy, alt=False):
    h.cursor = xy
    if alt:
        h.held.add(FakeKeys.KEY_LEFT_ALT)
    h.buttons.add(FakeKeys.MOUSE_BUTTON_LEFT)
    p.handle_input(h)
    h.buttons.discard(FakeKeys.MOUSE_BUTTON_LEFT)
    p.handle_input(h)
    h.held.discard(FakeKeys.KEY_LEFT_ALT)


def payload(p):
    js = p.render_payload()
    assert js.startswith("setBridgeEmitters(") and js.endswith(");")
    return json.loads(js[len("setBridgeEmitters("):-2])


class FakeRuntime:
    def __init__(self):
        self.pushes = []
        self.last_warnings = []

    def push(self, doc, matched=None):
        self.pushes.append((json.dumps(doc, sort_keys=True), dict(matched or {})))
        self.last_warnings = []
        return []


@pytest.fixture
def env_rt(env):
    p, io, h, t, tmp = env
    rt = FakeRuntime()
    p._runtime = rt
    return p, io, h, t, tmp, rt


def test_material_edit_pushes_overrides_and_requests_capture(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    doc, matched = rt.pushes[-1]
    assert '"metalness": 0.8' in doc
    assert matched.get("7:redalertpanel") == 1


def test_map_wins_and_is_reported(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")          # a stored value loses to the map
    mat = payload(p)["selected"]["material_data"]["finish"]
    assert mat["roughness"] == {"value": 1.0, "source": "map"}
    assert mat["metalness"] == {"value": 0.0, "source": "map"}


def test_light_add_places_at_the_hit_facing_the_normal(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    light = payload(p)["selected"]["lights"][0]
    assert light["position"] == [0, 10, 50]       # FakeIO's hit point
    assert light["direction"] == [0, -1, 0]       # FakeIO's hit normal
    assert (light["inner_deg"], light["outer_deg"], light["range"], light["intensity"]) == (30, 60, 200, 2000)


def test_light_fields_clamp_and_keep_inner_le_outer(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    p.dispatch_event("light:0:inner_deg:80")        # above outer 60 -> outer follows
    light = payload(p)["selected"]["lights"][0]
    assert light["inner_deg"] == 80 and light["outer_deg"] == 80
    p.dispatch_event("light:0:range:-5")
    assert payload(p)["selected"]["lights"][0]["range"] > 0


def test_light_remove_and_undo_both_push(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    n = len(rt.pushes)
    p.dispatch_event("light-remove:0")
    assert payload(p)["selected"]["lights"] == []
    p.dispatch_event("undo")
    assert payload(p)["selected"]["lights"] != []
    assert len(rt.pushes) == n + 2


def test_saved_lights_validate(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    p.dispatch_event("save")
    saved = json.loads((tmp / "bridge_lighting" / f"{HASH}.json").read_text(encoding="utf-8"))
    assert saved["objects"]["7:redalertpanel"]["lights"][0]["range"] == 200


class FakeConstantWarningRuntime:
    """A runtime whose push() always reports the SAME warning -- pins that a
    persistent condition (too many spot lights, a non-finite value) is shown
    once, not re-announced and concatenated on every later edit."""
    def __init__(self, warning):
        self._warning = warning
        self.last_warnings = []

    def push(self, doc, matched=None):
        self.last_warnings = [self._warning]
        return self.last_warnings


class FakeToggleWarningRuntime:
    def __init__(self):
        self.on = True
        self.last_warnings = []

    def push(self, doc, matched=None):
        self.last_warnings = ["too many bridge lights"] if self.on else []
        return self.last_warnings


def test_a_runtime_replan_s_warnings_reach_the_status_line(env):
    """Spec 2026-10-17 §4.4: a bridge-quality re-plan happens in
    BridgeRuntime.tick, not through the panel; its warnings replace the
    status line's push warnings all the same."""
    p, io, h, *_ = env
    rt = FakeToggleWarningRuntime()
    rt.on = False
    p._runtime = rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    assert "layer cap" not in payload(p)["status"]
    rt.last_warnings = ["bridge reflections: red wave on m2 dropped past the layer cap of 2"]
    assert "layer cap of 2" in payload(p)["status"]
    rt.last_warnings = []
    assert "layer cap" not in payload(p)["status"]


def test_push_warnings_replace_not_accumulate(env):
    p, io, h, *_ = env
    p._runtime = FakeConstantWarningRuntime("too many bridge lights")
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.1")
    p.dispatch_event("finish:metalness:0.2")
    p.dispatch_event("finish:metalness:0.3")
    status = payload(p)["status"]
    assert status.count("too many bridge lights") == 1


def test_push_warnings_disappear_once_a_later_push_stops_reporting_them(env):
    p, io, h, *_ = env
    rt = FakeToggleWarningRuntime()
    p._runtime = rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    assert "too many bridge lights" in payload(p)["status"]
    rt.on = False
    p.dispatch_event("finish:metalness:0.1")
    assert "too many bridge lights" not in payload(p)["status"]


def test_light_field_noop_pushes_no_undo_entry(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    n = len(p._undo)
    p.dispatch_event("light:0:inner_deg:30")        # already 30 (the default) -> no-op
    assert len(p._undo) == n
    assert payload(p)["selected"]["lights"][0]["inner_deg"] == 30


def test_closed_panel_has_no_camera_and_hides(env):
    p, *_ = env
    assert p.camera_pose() is None
    assert payload(p)["visible"] is False


def test_open_seeds_the_fly_camera_from_the_bridge_camera(env):
    p, io, h, *_ = env
    p.open()
    p.handle_input(h)
    eye, target, up, fov = p.camera_pose()
    assert eye == POSE[0]
    assert abs(target[1] - 1.0) < 1e-6


def test_click_selects_and_highlights_the_shape(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    st = payload(p)
    assert st["selected"]["key"] == "7:redalertpanel"
    assert st["selected"]["node_chain"] == ["Scene Root", "Red On GlowAlpha"]
    assert st["selected"]["textures"] == ["redalertpanel.tga"]
    assert st["selected"]["display_name"] == "redalertpanel"
    assert st["hover"] == "redalertpanel"
    assert io.highlights[-1] == ("iid", 1, 1)


def test_pick_uses_the_fly_camera_pose(env):
    p, io, h, t, _ = env
    p.open()
    p.handle_input(h)
    h.held.add(FakeKeys.KEY_LEFT_SHIFT)
    h.held.add(FakeKeys.KEY_W)
    p.handle_input(h)                      # Shift edge: lock
    t[0] = 1.0
    p.handle_input(h)                      # fly 1 s forward
    h.buttons.clear(); h.held.clear()
    p.handle_input(h)
    click(p, h, (800.0, 600.0))
    origin = io.traces[-1][0]
    assert origin[1] > 1.0                 # traced from where we flew to (eye started at y = 0)


def test_click_over_the_dock_does_not_pick(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))                       # select mesh 1: the dock shows
    io.layers = [0]
    # dsf 2: the dock covers the right DOCK_CSS_PX*2 = 720 framebuffer pixels
    # (x >= 880). x=1000 is inside that *scaled* dock but OUTSIDE the
    # unscaled 360 band -- pins the `* dsf` factor.
    click(p, h, (1000.0, 300.0))
    assert payload(p)["selected"]["key"] == "7:redalertpanel"
    # dsf 1: the dock is only 360 px wide, so x=1000 reaches the 3D view.
    click(p, FakeHDsf1(), (1000.0, 300.0))
    assert payload(p)["selected"]["key"] == "3:floor"


def test_with_nothing_selected_the_dock_area_picks(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (1000.0, 300.0))                      # no dock without a selection
    assert payload(p)["selected"]["key"] == "7:redalertpanel"


def test_click_over_the_bar_does_not_pick(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (100.0, 50.0))                        # dsf 2: the bar is 1120 x 128
    assert payload(p)["selected"] is None


def test_clicking_empty_space_deselects(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    io.layers = []
    click(p, h, (400.0, 300.0))
    assert payload(p)["selected"] is None


def test_drag_is_not_a_click(env):
    p, io, h, *_ = env
    p.open()
    h.cursor = (400.0, 300.0)
    h.buttons.add(FakeKeys.MOUSE_BUTTON_LEFT)
    p.handle_input(h)
    h.cursor = (450.0, 300.0)
    p.handle_input(h)
    h.buttons.clear()
    p.handle_input(h)
    assert payload(p)["selected"] is None


def test_alt_click_picks_the_surface_behind(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    io.layers = [1, 0]                      # mesh 0 lies behind mesh 1
    click(p, h, (400.0, 300.0), alt=True)
    assert io.traces[-1][2] == (1,)
    assert payload(p)["selected"]["key"] == "3:floor"


def test_first_alt_click_at_a_fresh_spot_skips_the_front_surface(env):
    # The selection (mesh 1) is unrelated to what is under the cursor now
    # (mesh 2 in front of mesh 0): seeding the exclusion with the selection
    # returned the FRONT surface. The first Alt+click must step past it.
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    assert payload(p)["selected"]["key"] == "7:redalertpanel"
    io.layers = [2, 0]
    click(p, h, (600.0, 300.0), alt=True)
    assert payload(p)["selected"]["key"] == "3:floor"


def test_repeated_alt_clicks_at_one_spot_step_deeper(env):
    p, io, h, *_ = env
    p.open()
    io.layers = [2, 0, 1]
    click(p, h, (600.0, 300.0), alt=True)
    assert payload(p)["selected"]["key"] == "3:floor"
    click(p, h, (601.0, 300.0), alt=True)
    assert payload(p)["selected"]["key"] == "7:redalertpanel"


def test_an_unnamed_shape_keys_on_its_block_and_displays_its_node(env):
    p, io, h, *_ = env
    p.open()
    io.layers = [2]
    click(p, h, (400.0, 300.0))
    st = payload(p)
    assert st["selected"]["key"] == "11:"
    assert st["selected"]["name"] == ""
    assert st["selected"]["display_name"] == "(node) wall side pnls 11"
    assert st["selected"]["textures"] == ["Map 20.tga"]
    assert st["hover"] == "(node) wall side pnls 11"


def test_an_unnamed_shape_round_trips_through_save_and_revert(env):
    p, io, h, t, tmp = env
    p.open()
    io.layers = [2]
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.75")
    p.dispatch_event("save")
    saved = json.loads((tmp / "bridge_lighting" / f"{HASH}.json").read_text(encoding="utf-8"))
    assert saved["objects"]["11:"] == {"block": 11, "name": "", "material": "Map 20 2"}
    assert saved["materials"]["Map 20 2"] == {"metalness": 0.75, "texture": "map 20.tga"}
    p.dispatch_event("finish:metalness:0.1")
    p.dispatch_event("revert")
    st = payload(p)
    assert st["status"] == ""                 # loaded cleanly, matched, no warning
    assert st["selected"]["material_data"]["finish"]["metalness"] == {"value": 0.75, "source": "material"}
    p.close()                                 # a fresh session reads it back too
    p.open()
    click(p, h, (400.0, 300.0))
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["value"] == 0.75


def test_material_override_edit_and_sources(env):
    # mesh 2 (Map 20) has no maps (mesh 1's ORM map always reports "map": see
    # test_map_wins_and_is_reported), so it exercises the plain
    # default -> override -> clear flow.
    p, io, h, *_ = env
    p.open()
    io.layers = [2]
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    st = payload(p)["selected"]["material_data"]["finish"]
    assert st == {"roughness": {"value": 1.0, "source": "default"},
                  "metalness": {"value": 0.0, "source": "default"},
                  "emission": {"value": 0.0, "source": "default"}}
    assert p.dispatch_event("finish:metalness:0.35")
    st = payload(p)
    assert st["selected"]["material_data"]["finish"]["metalness"] == {"value": 0.35, "source": "material"}
    assert st["dirty"] is True
    assert p.dispatch_event("finish-clear:metalness")
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["source"] == "default"


def test_material_value_is_clamped_and_garbage_ignored(env):
    p, io, h, *_ = env
    p.open()
    io.layers = [2]                           # no maps: the stored value shows
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:7")
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["value"] == 1.0
    assert p.dispatch_event("finish:metalness:abc") is True    # handled, no change
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["value"] == 1.0
    assert p.dispatch_event("finish:shine:0.5") is True
    assert "shine" not in payload(p)["selected"]["material_data"]["finish"]


def test_undo_restores_the_previous_document(env):
    # mesh 2, not mesh 1: mesh 1's ORM map (see test_map_wins_and_is_reported)
    # always reports "map" regardless of any stored override.
    p, io, h, *_ = env
    p.open()
    io.layers = [2]
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.2")
    p.dispatch_event("finish:metalness:0.4")
    p.dispatch_event("undo")
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["value"] == 0.2
    p.dispatch_event("undo")
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["source"] == "default"


def test_save_writes_the_project_file_and_revert_reloads(env):
    # mesh 2: mesh 1's ORM map always reports "map" (its stored value never
    # surfaces in the live state -- see test_map_wins_and_is_reported), so the
    # round-trip-through-value check needs a mesh with no maps.
    p, io, h, t, tmp = env
    p.open()
    io.layers = [2]
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.25")
    p.dispatch_event("save")
    path = tmp / "bridge_lighting" / f"{HASH}.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["materials"][saved["objects"]["11:"]["material"]] == {
        "metalness": 0.25, "texture": "map 20.tga"}
    assert payload(p)["dirty"] is False
    p.dispatch_event("finish:metalness:0.9")
    p.dispatch_event("revert")
    assert payload(p)["selected"]["material_data"]["finish"]["metalness"]["value"] == 0.25


def test_save_is_refused_when_the_file_failed_to_load(env):
    p, io, h, t, tmp = env
    (tmp / "bridge_lighting").mkdir()
    bad = tmp / "bridge_lighting" / f"{HASH}.json"
    bad.write_text("{broken")
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    st = payload(p)
    assert st["can_save"] is False
    assert st["status"]
    p.dispatch_event("finish:roughness:0.5")
    p.dispatch_event("save")
    assert bad.read_text(encoding="utf-8") == "{broken"


def test_close_while_flying_unlocks_cursor_and_clears_highlight(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    h.held.add(FakeKeys.KEY_LEFT_SHIFT)
    p.handle_input(h)
    assert h.locked[-1] is True
    p.dispatch_event("close")
    assert h.locked[-1] is False
    assert io.highlights[-1] == (None, -1, -1)
    assert p.camera_pose() is None
    assert p.is_open() is False


def test_outside_the_bridge_view_the_panel_says_so_and_does_nothing(env):
    p, io, h, *_ = env
    p._in_bridge = lambda: False
    p.open()
    click(p, h, (400.0, 300.0))
    st = payload(p)
    assert st["in_bridge"] is False and st["selected"] is None
    assert p.camera_pose() is None


def test_a_swapped_bridge_reattaches_and_drops_the_selection(env):
    p, io, h, *_ = env
    iid = ["iid"]
    p._iid = lambda: iid[0]
    p.open()
    click(p, h, (400.0, 300.0))
    assert payload(p)["selected"] is not None
    iid[0] = "other"
    p.handle_input(h)
    assert payload(p)["selected"] is None
    assert io.highlights[-1][0] == "other"


def test_esc_closes(env):
    p, *_ = env
    p.open()
    p.handle_key_esc()
    assert p.is_open() is False


def test_leaving_the_bridge_while_flying_unlocks_the_cursor(env):
    p, io, h, *_ = env
    p.open()
    p.handle_input(h)
    h.held.add(FakeKeys.KEY_LEFT_SHIFT)
    p.handle_input(h)                      # Shift edge: lock
    assert h.locked[-1] is True
    p._in_bridge = lambda: False
    p.handle_input(h)                      # the view leaves the bridge mid-fly
    assert h.locked[-1] is False


def test_the_instance_vanishing_while_flying_unlocks_the_cursor(env):
    p, io, h, *_ = env
    iid = ["iid"]
    p._iid = lambda: iid[0]
    p.open()
    p.handle_input(h)
    h.held.add(FakeKeys.KEY_LEFT_SHIFT)
    p.handle_input(h)                      # Shift edge: lock
    assert h.locked[-1] is True
    iid[0] = None
    p.handle_input(h)                      # the instance disappears mid-fly
    assert h.locked[-1] is False


def test_revert_without_an_instance_does_not_raise(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    assert payload(p)["selected"] is not None
    p._iid = lambda: None
    assert p.dispatch_event("revert") is True
    # Must not raise: _attach_reload has no instance to re-attach to, so it
    # must leave _info (and therefore the document/selection) intact rather
    # than nulling it out and leaving render_payload's _can_save() to index
    # into None.
    st = payload(p)
    assert st["selected"] is not None


# ── Final-review fix wave, finding 6: closing the editor with UNSAVED edits
# must not leave them rendered (they would stay until the editor reopened or
# the bridge reloaded). close() re-pushes the last saved/loaded document.

def test_close_with_unsaved_edits_repushes_the_saved_doc(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    loaded = rt.pushes[-1]                       # the attach push: the loaded doc
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    assert '"metalness": 0.8' in rt.pushes[-1][0]
    p.close()
    assert rt.pushes[-1] == loaded


def test_close_after_save_repushes_the_saved_not_the_loaded_doc(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    p.dispatch_event("save")
    saved = rt.pushes[-1]
    p.dispatch_event("finish:metalness:0.3")
    p.close()
    assert rt.pushes[-1] == saved
    assert '"metalness": 0.8' in rt.pushes[-1][0]


def test_close_with_nothing_unsaved_pushes_nothing(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    p.dispatch_event("save")
    n = len(rt.pushes)
    p.close()
    assert len(rt.pushes) == n


# ── Object / Material tabs, five states, Shift fly (spec §13) ──────────────

def _sel(env_rt):
    p, io, h, *_, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))          # mesh 1, block 7 "redalertpanel"
    return p, h, rt


def test_nothing_selected_hides_the_dock_payload(env_rt):
    p, io, h, *_ , rt = env_rt
    p.open()
    st = payload(p)
    assert st["selected"] is None and st["state"] == "green" and st["playing"] is True


def test_material_new_link_duplicate_and_library(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("material-new")
    sel = payload(p)["selected"]
    assert sel["material"] == "redalertpanel 2"
    assert sel["library"] == [{"name": "redalertpanel 2", "used_by": 1, "texture": False}]
    assert sel["linked"] is True
    p.dispatch_event("material-duplicate")
    assert payload(p)["selected"]["material"] == "redalertpanel 2 copy"
    p.dispatch_event("material-link:redalertpanel 2")
    p.dispatch_event("material-rename:alcove")
    assert payload(p)["selected"]["material"] == "alcove"
    p.dispatch_event("material-link:")
    assert payload(p)["selected"]["material"] is None


def test_an_unlinked_object_edits_its_texture_material(env_rt):
    """Each TGA is a material (Mark 2026-10-11): with no link, the Material
    tab is the texture's material -- made on the first edit, never a link."""
    p, h, rt = _sel(env_rt)
    sel = payload(p)["selected"]
    assert sel["material"] is None and sel["linked"] is False
    assert sel["texture_material"] == "redalertpanel"
    assert (sel["material_data"]["name"], sel["material_data"]["kind"]) == ("redalertpanel", "texture")
    p.dispatch_event("finish:roughness:0.2")
    assert "7:redalertpanel" not in p._doc["objects"]          # no link made
    assert p._doc["textures"] == {"redalertpanel.tga": "redalertpanel"}
    assert p._doc["materials"]["redalertpanel"] == {"roughness": 0.2, "texture": "redalertpanel.tga"}
    p.dispatch_event("tab:material")
    p.dispatch_event("state:red")
    p.dispatch_event("mod-add:state")
    sel = payload(p)["selected"]
    assert sel["material"] == "redalertpanel" and sel["material_data"]["used_by"] == 1
    assert sel["material_data"]["modifiers"][0]["scope"] == ["red"]   # the preview state
    assert {"name": "redalertpanel", "used_by": 1, "texture": True} in sel["library"]


def test_duplicate_splits_one_object_off_its_texture_material(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("finish:roughness:0.2")
    p.dispatch_event("material-duplicate")
    sel = payload(p)["selected"]
    assert (sel["material"], sel["linked"]) == ("redalertpanel copy", True)
    assert p._doc["materials"]["redalertpanel copy"] == {"roughness": 0.2,
                                                         "texture": "redalertpanel.tga"}
    p.dispatch_event("material-link:")                          # back to the texture's
    assert payload(p)["selected"]["material"] == "redalertpanel"


def test_rename_of_a_texture_material_keeps_the_texture_on_it(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("material-rename:red panels")              # before any edit: makes it
    assert p._doc["textures"] == {"redalertpanel.tga": "red panels"}
    assert payload(p)["selected"]["material"] == "red panels"


def test_finish_source_reports_map_material_default(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    fin = payload(p)["selected"]["material_data"]["finish"]
    assert fin["roughness"]["source"] == "map"           # mesh 1 has an ORM map
    assert fin["metalness"]["source"] == "map"           # ...for both channels
    io = env_rt[1]
    io.layers = [2]                                      # mesh 2: no maps
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    fin = payload(p)["selected"]["material_data"]["finish"]
    assert fin["metalness"] == {"value": 0.8, "source": "material"}
    assert fin["roughness"] == {"value": 1.0, "source": "default"}


def test_every_edit_is_one_undo_step(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("material-new")
    n = len(p._undo)
    p.dispatch_event("finish:emission:0.5")              # sets it: one step
    p.dispatch_event("finish:emission:0.5")              # unchanged: none
    assert len(p._undo) == n + 1
    p.dispatch_event("undo")
    assert "emission" not in p._doc["materials"]["redalertpanel 2"]


def test_lights_are_indexed(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("light-add")
    p.dispatch_event("light-add")
    p.dispatch_event("light:1:intensity:-5")
    lights = payload(p)["selected"]["lights"]
    assert len(lights) == 2 and lights[1]["intensity"] == 0.0
    p.dispatch_event("light-remove:0")
    assert len(payload(p)["selected"]["lights"]) == 1


def test_state_and_expand_are_not_document_edits(env_rt):
    p, h, rt = _sel(env_rt)
    n = len(p._undo)
    p.dispatch_event("state:offline")
    p.dispatch_event("expand:mod:0")
    p.dispatch_event("state:purple")
    st = payload(p)
    assert st["state"] == "offline" and st["selected"]["expanded"] == ["mod:0"]
    assert p.preview_alert() == 3 and len(p._undo) == n


def test_preview_is_none_and_dt_is_the_players_when_closed(env):
    p, *_ = env
    assert p.preview_alert() is None
    assert p.preview_dt(0.02, 0.016) == 0.02


def test_open_starts_on_the_bridge_state(tmp_path, monkeypatch):
    monkeypatch.setattr(ld.paths, "game_asset_dirs", lambda rel: [tmp_path / "stock" / rel])
    monkeypatch.setattr(ld.paths, "project_asset_root", lambda: tmp_path)
    p = bep.BridgeEmittersPanel(pose_provider=lambda: POSE, instance_provider=lambda: "iid",
                                in_bridge_provider=lambda: True, io=FakeIO(),
                                alert_provider=lambda: 3)
    p.open()
    assert p.preview_alert() == 3


def test_deselect_and_clicking_empty_space_clear_the_selection(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("deselect")
    assert payload(p)["selected"] is None


def test_shift_flies_and_scroll_sets_the_speed(env):
    p, io, h, t, _ = env
    p.open()
    p.handle_input(h)                                   # attach + camera
    before = p._camera.speed
    h.held.add(FakeKeys.KEY_LEFT_SHIFT)
    h.scroll = 2.0
    t[0] += 0.05
    p.handle_input(h)
    assert p._camera.speed == pytest.approx(before * 1.25 ** 2)
    assert h.locked[-1] is True
    h.held.discard(FakeKeys.KEY_LEFT_SHIFT)
    p.handle_input(h)
    assert h.locked[-1] is False


def test_clicks_on_the_hint_and_status_lines_under_the_bar_do_not_pick(env):
    # Review M1: .be-top holds the bar + hint + hover/status rows (~90 CSS px).
    p, io, h, *_ = env
    p.open()
    click(p, h, (100.0, 200.0))                       # dsf 2 -> 100 CSS px down
    assert payload(p)["selected"] is None


def test_the_library_lists_only_this_textures_materials(env_rt):
    """A material belongs to one texture (Mark 2026-10-11): the library
    offers the selected object's texture's materials, nothing else."""
    p, h, rt = _sel(env_rt)
    p._doc["materials"]["Map 20"] = {"texture": "map 20.tga"}
    p._doc["materials"]["loose"] = {}                         # upgraded: no texture yet
    p.dispatch_event("material-new")
    names = [m["name"] for m in payload(p)["selected"]["library"]]
    assert names == ["loose", "redalertpanel 2"]


def test_linking_another_textures_material_is_refused(env_rt):
    p, h, rt = _sel(env_rt)
    p._doc["materials"]["Map 20"] = {"texture": "map 20.tga"}
    p.dispatch_event("material-link:Map 20")
    assert "7:redalertpanel" not in p._doc["objects"]
    assert "Map 20" in payload(p)["status"]



# ── emission is a Finish row; State / Animation / Transition (spec §14) ─────

def test_emission_is_a_finish_row_with_default_map_and_material_sources(env_rt):
    p, h, rt = _sel(env_rt)                    # redalertpanel.tga: no emission map
    fin = payload(p)["selected"]["material_data"]["finish"]
    assert fin["emission"] == {"value": 0.0, "source": "default"}
    p.dispatch_event("finish:emission:3")
    fin = payload(p)["selected"]["material_data"]["finish"]
    assert fin["emission"] == {"value": 3.0, "source": "material"}
    assert p._doc["materials"]["redalertpanel"]["emission"] == 3.0   # the texture's material
    p.dispatch_event("finish-clear:emission")
    assert payload(p)["selected"]["material_data"]["finish"]["emission"]["source"] == "default"


def test_on_a_mapped_texture_the_emission_default_is_the_map(env_rt):
    p, h, rt = _sel(env_rt)
    p._info = json.loads(json.dumps(p._info))   # INFO is shared: edit a copy
    p._info["meshes"][1]["maps"]["emissive"] = True
    fin = payload(p)["selected"]["material_data"]["finish"]
    assert fin["emission"] == {"value": 1.0, "source": "map"}
    p.dispatch_event("finish:emission:0.4")    # dims the map: still editable
    assert payload(p)["selected"]["material_data"]["finish"]["emission"] == {
        "value": 0.4, "source": "material"}


def test_emission_source_and_the_new_modifiers(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("emission-source:flat")
    assert payload(p)["selected"]["material_data"]["emission_source"] == "flat"
    p.dispatch_event("state:red")
    for kind in ("state", "animation", "transition"):
        p.dispatch_event(f"mod-add:{kind}")
    p.dispatch_event("mod:2:seconds:0.2")
    mods = payload(p)["selected"]["material_data"]["modifiers"]
    assert [m["type"] for m in mods] == ["state", "animation", "transition"]
    assert mods[2] == {"type": "transition", "scope": ["red"], "seconds": 0.2}


# ── Bridge Settings: the cog, bottom right (Mark 2026-10-12) ────────────────

def _rooms(p):
    p._last_pushed = None                 # render_payload dedupes an unchanged push
    return {r["state"]: (r["value"], r["source"]) for r in payload(p)["settings"]["room_light"]}


def test_bridge_settings_toggle_and_list_every_states_room_light(env):
    p, io, h, *_ = env
    p.open()
    assert payload(p)["settings"]["open"] is False
    p.dispatch_event("settings-toggle")
    st = payload(p)["settings"]
    assert st["open"] is True and st["has_lights"] is False
    assert [r["state"] for r in st["room_light"]] == list(ld.STATES)
    assert _rooms(p)["green"] == (1.5, "default") and _rooms(p)["red"] == (1.0, "default")


def test_room_light_edits_need_no_selection_and_are_one_undo_step(env):
    p, io, h, *_ = env
    p.open()
    p.handle_input(h)                                 # attaches the bridge's document
    assert p._selected is None
    p.dispatch_event("room:red:0.2")
    assert p._doc["room_light"] == {"red": 0.2} and _rooms(p)["red"] == (0.2, "bridge")
    p.dispatch_event("undo")
    assert "room_light" not in p._doc
    p.dispatch_event("room:red:0.2")
    p.dispatch_event("room-clear:red")
    assert "room_light" not in p._doc


def test_a_bridge_with_lights_defaults_its_room_light_to_off(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    assert payload(p)["settings"]["has_lights"] is True
    assert _rooms(p)["green"] == (0.0, "default")


def test_clicks_on_the_cog_or_the_open_settings_do_not_pick(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (1560.0, 1160.0))                     # dsf 2: the cog, bottom right
    assert payload(p)["selected"] is None
    click(p, h, (1100.0, 800.0))                      # closed: this is the 3D view
    assert payload(p)["selected"] is not None
    p.dispatch_event("deselect")
    p.dispatch_event("settings-toggle")
    click(p, h, (1100.0, 800.0))                      # open: the settings panel
    assert payload(p)["selected"] is None


# ── Room colour per status (spec 2026-12-16-bridge-ambient-colour) ──────────

def _colours(p):
    p._last_pushed = None
    return {r["state"]: (r["colour"], r["colour_source"])
            for r in payload(p)["settings"]["room_light"]}


def test_every_room_light_row_carries_a_colour_white_until_the_bridge_sets_one(env):
    p, io, h, *_ = env
    p.open()
    assert _colours(p) == {s: ([1.0, 1.0, 1.0], "default") for s in ld.STATES}   # no doc yet
    p.handle_input(h)
    assert _colours(p) == {s: ([1.0, 1.0, 1.0], "default") for s in ld.STATES}


def test_room_colour_edits_need_no_selection_and_are_one_undo_step(env):
    p, io, h, *_ = env
    p.open()
    p.handle_input(h)
    assert p._selected is None
    n = len(p._undo)
    p.dispatch_event("room-colour:offline:1.0000,0.1000,0.1000")
    assert p._doc["room_colour"] == {"offline": [1.0, 0.1, 0.1]}
    assert "room_light" not in p._doc                 # the colour is not the level
    assert len(p._undo) == n + 1
    cols = _colours(p)
    assert cols["offline"] == ([1.0, 0.1, 0.1], "bridge")
    assert cols["green"] == ([1.0, 1.0, 1.0], "default")
    assert _rooms(p)["offline"][1] == "default"       # the level stays the default
    p.dispatch_event("undo")
    assert "room_colour" not in p._doc


def test_room_colour_clear_is_one_undo_step_back_to_white(env):
    p, io, h, *_ = env
    p.open()
    p.handle_input(h)
    p.dispatch_event("room:red:0.2")
    p.dispatch_event("room-colour:red:1,0,0")
    n = len(p._undo)
    p.dispatch_event("room-colour-clear:red")
    assert "room_colour" not in p._doc and p._doc["room_light"] == {"red": 0.2}
    assert len(p._undo) == n + 1
    assert _colours(p)["red"] == ([1.0, 1.0, 1.0], "default")
    p.dispatch_event("undo")
    assert p._doc["room_colour"] == {"red": [1.0, 0.0, 0.0]}


@pytest.mark.parametrize("action", [
    "room-colour:red:abc", "room-colour:red:1,1", "room-colour:red:", "room-colour:red",
    "room-colour:purple:1,1,1", "room-colour:", "room-colour-clear:purple",
    "room-colour-clear:green"])
def test_a_malformed_room_colour_event_changes_nothing(env, action):
    p, io, h, *_ = env
    p.open()
    p.handle_input(h)
    p.dispatch_event("room-colour:offline:1,0,0")
    before, n = json.loads(json.dumps(p._doc)), len(p._undo)
    assert p.dispatch_event(action) is True           # ours, and ignored
    assert p._doc == before and len(p._undo) == n


def test_room_colour_events_before_the_document_loads_are_swallowed(env):
    p, io, h, *_ = env
    p.open()
    assert p._doc is None
    assert p.dispatch_event("room-colour:red:1,0,0") is True
    assert p.dispatch_event("room-colour-clear:red") is True
    assert p._doc is None


def test_the_open_settings_region_covers_a_row_s_open_colour_wheel(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (900.0, 400.0))                       # closed: this is the 3D view
    assert payload(p)["selected"] is not None
    p.dispatch_event("deselect")
    p.dispatch_event("settings-toggle")
    click(p, h, (900.0, 400.0))                       # open: inside 360 x 420 CSS px
    assert payload(p)["selected"] is None
    click(p, h, (860.0, 400.0))                       # left of it: the 3D view again
    assert payload(p)["selected"] is not None


def test_with_the_dock_open_the_cog_sits_left_of_it(env):
    p, io, h, *_ = env
    p.open()
    click(p, h, (400.0, 300.0))                       # the dock: x >= 880
    io.layers = [0]
    click(p, h, (840.0, 1160.0))                      # the cog, just left of the dock
    assert payload(p)["selected"]["key"] == "7:redalertpanel"


def test_light_add_strip_and_panel_need_no_hit(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add:strip")
    p.dispatch_event("light-add:panel")
    shapes = [l["shape"] for l in payload(p)["selected"]["lights"]]
    assert shapes == ["strip", "panel"]


def test_strip_fields_edit_through_light_actions(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add:strip")
    p.dispatch_event("light:0:edge:bottom")
    p.dispatch_event("light:0:start:0.9")
    p.dispatch_event("light:0:end:0.4")
    light = payload(p)["selected"]["lights"][0]
    assert (light["edge"], light["start"], light["end"]) == ("bottom", 0.4, 0.4)


def test_place_and_aim_do_nothing_to_an_area_light(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add:panel")
    before = payload(p)["selected"]["lights"]
    p.dispatch_event("light-place:0")
    p.dispatch_event("light-aim-click:0")
    lights = payload(p)["selected"]["lights"]
    assert "position" not in lights[0] and "direction" not in lights[0]
    assert lights == before
    # Nothing was armed: the next click is an ordinary selecting click.
    io.hit_mesh = 2
    click(p, h, (400.0, 300.0))
    p.invalidate()
    assert payload(p)["selected"]["block"] == 11
    assert p._doc["objects"]["7:redalertpanel"]["lights"] == before


def test_saved_area_lights_validate(env_rt):
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add:strip")
    p.dispatch_event("light-add:panel")
    p.dispatch_event("light:1:x1:0.3")
    doc, _matched = rt.pushes[-1]
    ld.validate(json.loads(doc))


def test_snap_sets_the_strips_anchor_from_the_last_click_and_unsnap_clears_it(env_rt):
    """Snap to edge here stores the last clicked point (spec §16.8)."""
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add:strip")
    p.dispatch_event("light-snap:0")
    assert payload(p)["selected"]["lights"][0]["anchor"] == [0, 10, 50]   # FakeIO's hit point
    p.dispatch_event("light-unsnap:0")
    assert "anchor" not in payload(p)["selected"]["lights"][0]


def test_add_strip_snaps_at_the_selecting_click(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add:strip")
    assert payload(p)["selected"]["lights"][0]["anchor"] == [0, 10, 50]   # FakeIO's hit point


def test_add_strip_with_no_click_on_record_is_unsnapped(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    p._last_hit = None
    p.dispatch_event("light-add:strip")
    light = payload(p)["selected"]["lights"][0]
    assert "anchor" not in light and light["edge"] == "top"


# ── Aim at next click (spec 2026-12-14-bridge-spot-texture-projection) ──────

def _state(p):
    """The panel's current payload, whether or not it changed since the last."""
    p.invalidate()
    return payload(p)


def _armed_spot(env_rt, lights=1):
    """Open, select the red alert panel, add `lights` spots there and arm the
    aim on light 0. FakeIO's hit is (0, 10, 50), so a light at (0, 10, 60)
    aims straight down, [0, 0, -1]; an untouched one keeps its hit normal."""
    p, io, h, t, tmp, rt = env_rt
    p.open()
    click(p, h, (400.0, 300.0))
    for _ in range(lights):
        p.dispatch_event("light-add")
    for light in p._object()["lights"]:
        light["position"] = [0, 10, 60]
    p.dispatch_event("light-aim-click:0")
    return p, io, h, rt


def _directions(p):
    return [light["direction"] for light in p._doc["objects"]["7:redalertpanel"]["lights"]]


def test_aim_at_next_click_points_the_spot_at_the_clicked_point(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    before = _state(p)["selected"]
    assert _state(p)["status"]                      # the armed prompt shows
    pushes = len(rt.pushes)
    io.hit_mesh = 2                                  # the target is another object
    click(p, h, (400.0, 300.0))
    # The click itself re-pushes to the renderer: no further event needed.
    assert len(rt.pushes) == pushes + 1
    sel = _state(p)["selected"]
    assert [round(c, 6) for c in sel["lights"][0]["direction"]] == [0.0, 0.0, -1.0]
    assert sel["block"] == before["block"]             # the selection did not move
    assert _state(p)["can_undo"]
    # One click only: the next is an ordinary selecting click again.
    p._object()["lights"][0]["position"] = [0, 60, 50]
    click(p, h, (400.0, 300.0))
    assert _state(p)["selected"]["block"] == 11
    assert [round(c, 6) for c in _directions(p)[0]] == [0.0, 0.0, -1.0]


def test_an_armed_aim_is_cancelled_by_a_click_on_nothing(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    io.hit_mesh = None
    click(p, h, (400.0, 300.0))
    assert _directions(p) == [[0, -1, 0]]
    assert _state(p)["selected"]["block"] == 7       # a cancel keeps the selection
    io.hit_mesh = 1
    click(p, h, (400.0, 300.0))                      # disarmed
    assert _directions(p) == [[0, -1, 0]]


def test_deselecting_drops_an_armed_aim(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    p.dispatch_event("deselect")
    assert not _state(p)["status"]
    click(p, h, (400.0, 300.0))                      # selects the same object again
    assert _state(p)["selected"]["block"] == 7
    assert _directions(p) == [[0, -1, 0]]


def test_a_bridge_swap_drops_an_armed_aim(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    p._iid = lambda: "other"
    p.handle_input(h)                                # re-attaches: nothing selected
    assert _state(p)["selected"] is None
    click(p, h, (400.0, 300.0))
    assert _state(p)["selected"]["block"] == 7       # an ordinary selecting click


def test_closing_the_editor_drops_an_armed_aim(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    p.close()
    p.open()
    click(p, h, (400.0, 300.0))
    assert _state(p)["selected"]["block"] == 7       # an ordinary selecting click


def test_revert_drops_an_armed_aim(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    p.dispatch_event("save")                         # the light survives the revert
    p.dispatch_event("light-aim-click:0")
    p.dispatch_event("revert")
    click(p, h, (400.0, 300.0))
    assert _directions(p) == [[0, -1, 0]]


def test_undo_drops_an_armed_aim_so_a_new_light_is_not_re_aimed(env_rt):
    p, io, h, rt = _armed_spot(env_rt)
    p.dispatch_event("undo")                         # the armed light is gone
    assert "7:redalertpanel" not in p._doc["objects"] or not _directions(p)
    p.dispatch_event("light-add")                    # a different light, same index
    p._object()["lights"][0]["position"] = [0, 10, 60]
    click(p, h, (400.0, 300.0))
    assert _directions(p) == [[0, -1, 0]]


def test_removing_a_light_drops_an_armed_aim(env_rt):
    p, io, h, rt = _armed_spot(env_rt, lights=2)
    p.dispatch_event("light-remove:0")               # light 1 is now light 0
    assert not _state(p)["status"]
    click(p, h, (400.0, 300.0))
    assert _directions(p) == [[0, -1, 0]]


def test_a_stale_armed_aim_never_reaches_another_objects_light(env_rt):
    """Belt and braces: the armed aim names its object, so even if the
    selection moved without disarming it, the click cannot aim another
    object's light of the same index."""
    p, io, h, rt = _armed_spot(env_rt)
    armed = p._aim_pending
    p.dispatch_event("deselect")
    io.hit_mesh = 2
    click(p, h, (400.0, 300.0))
    p.dispatch_event("light-add")
    p._object()["lights"][0]["position"] = [0, 10, 60]
    p._aim_pending = armed
    click(p, h, (400.0, 300.0))
    assert p._object()["lights"][0]["direction"] == [0, -1, 0]


# ── Refresh (spec 2026-12-14-bridge-editor-refresh) ─────────────────────────
# The bar's Refresh rebuilds the bridge model from the files on disk, under
# the same instance. The editor's session survives it.

import copy as _copy
import re as _re
from pathlib import Path as _Path


class RefreshIO(FakeIO):
    """FakeIO whose model can be reloaded: `after` is the identity the
    renderer reports once reload_bridge_model has run."""

    def __init__(self):
        super().__init__()
        self.info = INFO
        self.after = INFO
        self.result = {"textures": 12, "failed": [], "error": ""}
        self.reloads = []
        self.log = []

    def model_identity(self, iid):
        return self.info

    def reload_bridge_model(self, iid):
        self.reloads.append(iid)
        self.log.append("reload")
        if self.result is not None and not self.result["error"]:
            self.info = self.after
        return self.result


class RefreshRuntime(FakeRuntime):
    def __init__(self, log):
        super().__init__()
        self._log = log
        self.reloaded = 0

    def model_reloaded(self):
        self.reloaded += 1
        self._log.append("model_reloaded")

    def push(self, doc, matched=None):
        self._log.append("push")
        return super().push(doc, matched)


@pytest.fixture
def env_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(ld.paths, "game_asset_dirs", lambda rel: [tmp_path / "stock" / rel])
    monkeypatch.setattr(ld.paths, "project_asset_root", lambda: tmp_path)
    io = RefreshIO()
    rt = RefreshRuntime(io.log)
    p = bep.BridgeEmittersPanel(pose_provider=lambda: POSE,
                                instance_provider=lambda: "iid",
                                in_bridge_provider=lambda: True,
                                clock=lambda: 0.0, io=io, runtime=rt)
    return p, io, FakeH(), rt, tmp_path


def _files(root):
    return sorted(str(f.relative_to(root)) for f in root.rglob("*") if f.is_file())


def test_refresh_reloads_the_attached_bridge_once(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    p.handle_input(h)
    assert p.dispatch_event("refresh") is True
    assert io.reloads == ["iid"]
    assert rt.reloaded == 1


def test_refresh_keeps_the_selection_tab_and_unsaved_edits(env_refresh):
    p, io, h, rt, tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")          # unsaved
    p.dispatch_event("tab:material")
    before = payload(p)
    files = _files(tmp)

    p.dispatch_event("refresh")

    st = payload(p)
    assert st["selected"]["key"] == before["selected"]["key"] == "7:redalertpanel"
    assert st["selected"]["tab"] == "material"
    assert st["selected"]["material_data"] == before["selected"]["material_data"]
    assert st["dirty"] is True and st["can_undo"] is True
    assert _files(tmp) == files                       # Refresh writes nothing
    # ...and Undo still steps back through the edits made before it.
    p.dispatch_event("undo")
    assert "0.8" not in json.dumps(payload(p)["selected"]["material_data"]["finish"])


def test_refresh_pushes_the_unsaved_document_to_the_reloaded_model(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    p.dispatch_event("finish:metalness:0.8")
    del io.log[:]
    p.dispatch_event("refresh")
    # The model is rebuilt, the runtime reads its identity again, and only
    # then is the document applied.
    assert io.log == ["reload", "model_reloaded", "push"]
    doc, matched = rt.pushes[-1]
    assert '"metalness": 0.8' in doc
    assert matched.get("7:redalertpanel") == 1


def test_refresh_follows_the_selection_to_its_new_mesh_index(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))                       # mesh 1, block 7
    p.dispatch_event("material-new")                  # the document names it
    moved = _copy.deepcopy(INFO)
    moved["meshes"][1]["mesh"], moved["meshes"][2]["mesh"] = 2, 1
    io.after = moved
    p.dispatch_event("refresh")
    p.handle_input(h)
    assert payload(p)["selected"]["key"] == "7:redalertpanel"
    assert io.highlights[-1][1] == 2                  # the highlight follows
    assert rt.pushes[-1][1].get("7:redalertpanel") == 2


def test_refresh_deselects_a_shape_that_is_gone(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))
    gone = _copy.deepcopy(INFO)
    del gone["meshes"][1]
    io.after = gone
    p.dispatch_event("refresh")
    assert payload(p)["selected"] is None


def test_refresh_shows_a_map_created_since_the_bridge_loaded(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))
    assert payload(p)["selected"]["has_emission_map"] is False
    mapped = _copy.deepcopy(INFO)
    mapped["meshes"][1]["maps"] = {"roughness": True, "metalness": True,
                                   "normal": True, "emissive": True}
    io.after = mapped
    p.dispatch_event("refresh")
    assert payload(p)["selected"]["has_emission_map"] is True


def test_refresh_keeps_the_fly_camera_and_the_previewed_state(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    p.handle_input(h)
    p.dispatch_event("state:red")
    h.held.add(FakeKeys.KEY_LEFT_SHIFT)
    h.held.add(FakeKeys.KEY_W)
    p._clock = iter([1.0, 1.05, 1.1, 1.15, 1.2]).__next__
    p.handle_input(h)
    p.handle_input(h)                                 # the camera has flown
    pose = p.camera_pose()
    assert pose != POSE
    p.dispatch_event("refresh")
    assert p.camera_pose() == pose
    assert payload(p)["state"] == "red"


def test_refresh_status_gives_the_count(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    p.handle_input(h)
    p.dispatch_event("refresh")
    assert "12" in payload(p)["status"]


def test_refresh_status_names_the_files_that_did_not_decode(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    p.handle_input(h)
    io.result = {"textures": 12, "failed": ["Map 3_orm.tga", "floor_normal.tga"], "error": ""}
    p.dispatch_event("refresh")
    status = payload(p)["status"]
    assert "Map 3_orm.tga" in status and "floor_normal.tga" in status
    # The rest of the bridge was refreshed all the same.
    assert io.log[-1] == "push"


def test_refresh_replaces_its_own_status_on_the_next_press(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    p.handle_input(h)
    io.result = {"textures": 12, "failed": ["Map 3_orm.tga"], "error": ""}
    p.dispatch_event("refresh")
    io.result = {"textures": 12, "failed": [], "error": ""}
    p.dispatch_event("refresh")
    assert "Map 3_orm.tga" not in payload(p)["status"]


def test_refresh_that_cannot_load_the_model_leaves_the_session_alone(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))
    p.dispatch_event("material-new")
    io.result = {"textures": 0, "failed": [], "error": "nif parse error at 12"}
    del io.log[:]
    assert p.dispatch_event("refresh") is True
    st = payload(p)
    assert "nif parse error at 12" in st["status"]
    assert st["selected"]["key"] == "7:redalertpanel" and st["dirty"] is True
    assert io.log == ["reload"]                       # nothing re-read, nothing pushed


def test_refresh_of_a_bridge_that_cannot_be_reloaded_says_so(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    click(p, h, (400.0, 300.0))
    io.result = None                                  # headless, or not an interior
    del io.log[:]
    assert p.dispatch_event("refresh") is True
    st = payload(p)
    assert st["status"] and st["selected"] is not None
    assert io.log == ["reload"]


def test_refresh_with_no_bridge_attached_does_nothing(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()                                          # no frame yet: nothing attached
    assert p.dispatch_event("refresh") is True
    assert io.reloads == [] and rt.pushes == []
    p.handle_input(h)
    p._iid = lambda: None                             # the bridge went away
    assert p.dispatch_event("refresh") is True
    assert io.reloads == []


def test_refresh_does_not_reload_a_bridge_the_editor_is_not_attached_to(env_refresh):
    p, io, h, rt, _tmp = env_refresh
    p.open()
    p.handle_input(h)                                 # attached to "iid"
    p._iid = lambda: "another"                        # swapped; not attached yet
    p.dispatch_event("refresh")
    assert io.reloads == []


def test_refresh_without_a_runtime_does_not_raise(env):
    p, io, h, *_ = env
    io.reload_bridge_model = lambda iid: {"textures": 3, "failed": [], "error": ""}
    p.open()
    click(p, h, (400.0, 300.0))
    assert p.dispatch_event("refresh") is True
    assert payload(p)["selected"] is not None


def test_the_bar_width_matches_the_stylesheet():
    """Clicks over the bar belong to the page: the panel's rectangle and the
    stylesheet's must be the same size."""
    css = (_Path(__file__).resolve().parents[2]
           / "native/assets/ui-cef/css/bridge_emitters.css").read_text()
    m = _re.search(r"\.be-top\s*\{[^}]*max-width:\s*(\d+)px", css)
    assert m and int(m.group(1)) == bep.BAR_CSS_W


# ── Overhead shadow (spec 2026-12-16-bridge-overhead-shadow §5.4) ───────────

def _shadow(p):
    p._last_pushed = None
    st = payload(p)["settings"]
    return st["shadow"], st["shadow_set"]


def _attached(env_rt):
    p, io, h, *_, rt = env_rt
    p.open()
    p.handle_input(h)                                 # attaches the bridge's document
    return p, h, rt


def test_the_settings_payload_carries_the_shadow_strength_default_until_set(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    assert _shadow(p) == (ld.DEFAULT_SHADOW, False)   # no doc yet
    p.handle_input(h)
    assert _shadow(p) == (ld.DEFAULT_SHADOW, False)


def test_shadow_strength_needs_no_selection_pushes_and_is_one_undo_step(env_rt):
    p, h, rt = _attached(env_rt)
    assert p._selected is None
    n, pushes = len(p._undo), len(rt.pushes)
    assert p.dispatch_event("shadow:0.4") is True
    assert p._doc["shadow"] == 0.4 and len(p._undo) == n + 1
    assert len(rt.pushes) == pushes + 1
    assert json.loads(rt.pushes[-1][0])["shadow"] == 0.4
    assert _shadow(p) == (0.4, True)
    p.dispatch_event("undo")
    assert "shadow" not in p._doc and _shadow(p) == (ld.DEFAULT_SHADOW, False)


def test_shadow_strength_takes_both_ends_of_its_range(env_rt):
    p, h, rt = _attached(env_rt)
    p.dispatch_event("shadow:0")
    assert p._doc["shadow"] == 0.0
    p.dispatch_event(f"shadow:{ld.MAX_SHADOW}")
    assert p._doc["shadow"] == ld.MAX_SHADOW


def test_the_default_shadow_strength_is_not_stored(env_rt):
    p, h, rt = _attached(env_rt)
    p.dispatch_event("shadow:0.4")
    p.dispatch_event(f"shadow:{ld.DEFAULT_SHADOW}")
    assert "shadow" not in p._doc and _shadow(p) == (ld.DEFAULT_SHADOW, False)


def test_shadow_clear_is_one_undo_step_back_to_the_default(env_rt):
    p, h, rt = _attached(env_rt)
    p.dispatch_event("shadow:1.5")
    n, pushes = len(p._undo), len(rt.pushes)
    assert p.dispatch_event("shadow-clear") is True
    assert "shadow" not in p._doc and len(p._undo) == n + 1
    assert len(rt.pushes) == pushes + 1 and "shadow" not in json.loads(rt.pushes[-1][0])
    p.dispatch_event("undo")
    assert p._doc["shadow"] == 1.5


@pytest.mark.parametrize("action", [
    "shadow:abc", "shadow:9", "shadow:-0.5", "shadow:2.01", "shadow:nan", "shadow:inf",
    "shadow:", "shadow", "no-shadow:x", "no-shadow:", "no-shadow", "no-shadow:2",
    "no-shadow:1", "no-shadow:0"])
def test_a_bad_shadow_event_or_one_with_nothing_selected_changes_nothing(env_rt, action):
    p, h, rt = _attached(env_rt)
    p.dispatch_event("shadow:0.4")
    assert p._selected is None
    before, n = json.loads(json.dumps(p._doc)), len(p._undo)
    assert p.dispatch_event(action) is True           # ours, and ignored
    assert p._doc == before and len(p._undo) == n


@pytest.mark.parametrize("action", ["no-shadow:x", "no-shadow:", "no-shadow", "no-shadow:2"])
def test_a_malformed_no_shadow_event_changes_nothing_with_a_selection(env_rt, action):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("no-shadow:1")
    before, n = json.loads(json.dumps(p._doc)), len(p._undo)
    assert p.dispatch_event(action) is True
    assert p._doc == before and len(p._undo) == n


def test_shadow_events_before_the_document_loads_are_swallowed(env_rt):
    p, io, h, *_ = env_rt
    p.open()
    assert p._doc is None
    for action in ("shadow:0.4", "shadow-clear", "no-shadow:1"):
        assert p.dispatch_event(action) is True
    assert p._doc is None


def _no_shadow(p):
    p._last_pushed = None
    return payload(p)["selected"]["no_shadow"]


def test_no_shadow_marks_the_selected_object_pushes_and_is_one_undo_step(env_rt):
    p, h, rt = _sel(env_rt)
    assert _no_shadow(p) is False and "7:redalertpanel" not in p._doc["objects"]
    n, pushes = len(p._undo), len(rt.pushes)
    assert p.dispatch_event("no-shadow:1") is True
    assert p._doc["objects"]["7:redalertpanel"]["no_shadow"] is True
    assert len(p._undo) == n + 1 and len(rt.pushes) == pushes + 1
    assert _no_shadow(p) is True
    p.dispatch_event("undo")
    assert "7:redalertpanel" not in p._doc["objects"] and _no_shadow(p) is False


def test_no_shadow_on_an_unlisted_object_reaches_the_runtime_matched(env_rt):
    """The runtime turns `no_shadow` into mesh indices through `matched`: a
    newly made object entry must be in the map pushed with that edit."""
    p, h, rt = _sel(env_rt)
    assert "7:redalertpanel" not in rt.pushes[-1][1]
    p.dispatch_event("no-shadow:1")
    doc, matched = rt.pushes[-1]
    assert matched == {"7:redalertpanel": 1}
    assert ld.shadow_excluded(json.loads(doc), matched) == [1]


def test_unticking_no_shadow_returns_the_document_to_its_old_shape(env_rt):
    p, h, rt = _sel(env_rt)
    before = json.loads(json.dumps(p._doc))
    p.dispatch_event("no-shadow:1")
    n = len(p._undo)
    p.dispatch_event("no-shadow:0")
    assert p._doc == before and len(p._undo) == n + 1
    assert rt.pushes[-1][1] == {}
    p.dispatch_event("no-shadow:0")                   # already off: no step
    assert len(p._undo) == n + 1


def test_no_shadow_keeps_the_objects_lights_and_saves_valid(env_rt):
    p, h, rt = _sel(env_rt)
    p.dispatch_event("light-add")
    p.dispatch_event("no-shadow:1")
    p.dispatch_event("shadow:0.4")
    p.dispatch_event("no-shadow:0")
    assert len(p._doc["objects"]["7:redalertpanel"]["lights"]) == 1
    p.dispatch_event("no-shadow:1")
    assert p._doc["shadow"] == 0.4
    assert p._doc["objects"]["7:redalertpanel"]["no_shadow"] is True
    p.dispatch_event("save")
    assert p._status.startswith("Saved")
    assert ld.load(HASH, INFO["source"]).doc == p._doc


# ── The dock follows the CEF dsf, not framebuffer / window (#46) ──────────

def test_dock_hit_test_uses_the_published_cef_scale_on_windows_150(env, monkeypatch):
    # Windows at 150%: framebuffer == window (FakeHDsf1), so framebuffer /
    # window says 1, but CEF lays the page out at 1.5 (engine/ui/ui_scale).
    # The dock covers DOCK_CSS_PX * 1.5 = 540 px (x >= 1060).
    from engine.ui import ui_scale
    p, io, _h, *_ = env
    h = FakeHDsf1()
    p.open()
    click(p, h, (400.0, 300.0))                       # select: the dock shows
    io.layers = [0]
    monkeypatch.setattr(ui_scale, "_cef_view", (1067, 800, 1.5))
    click(p, h, (1100.0, 300.0))                      # inside the scaled dock
    assert payload(p)["selected"]["key"] == "7:redalertpanel"
    monkeypatch.setattr(ui_scale, "_cef_view", None)  # the old ratio: 360 px
    click(p, h, (1100.0, 300.0))
    assert payload(p)["selected"]["key"] == "3:floor"


def test_dock_hit_test_on_retina_is_unchanged(env, monkeypatch):
    # Retina: CEF's published dsf is framebuffer / window (2), as before.
    from engine.ui import ui_scale
    p, io, h, *_ = env
    monkeypatch.setattr(ui_scale, "_cef_view", (800, 600, 2.0))
    p.open()
    click(p, h, (400.0, 300.0))
    io.layers = [0]
    click(p, h, (1000.0, 300.0))                      # inside the 720 px dock
    assert payload(p)["selected"]["key"] == "7:redalertpanel"
