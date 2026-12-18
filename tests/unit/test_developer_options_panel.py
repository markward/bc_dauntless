"""Tests for DeveloperOptionsPanel — the dev-only Combat cheats modal.
Mirrors test_configuration_panel.py: covers state, dispatch (which must
write through to engine.dev_combat_cheats), render_payload dedup, and
keyboard input. Dev mode is forced on so the cheats getters reflect set
values."""
from tests.helpers import sub_members as _sm
import json

import pytest
from engine.appc import effect_queue


@pytest.fixture
def panel():
    import _dauntless_host
    import engine.dev_combat_cheats as cheats
    from engine.ui.developer_options_panel import DeveloperOptionsPanel
    original_dev = getattr(_dauntless_host, "developer_mode", False)
    _dauntless_host.developer_mode = True
    cheats.reset()
    p = DeveloperOptionsPanel()
    try:
        yield p, cheats
    finally:
        cheats.reset()
        _dauntless_host.developer_mode = original_dev


def _body(payload):
    return json.loads(payload[len("setDeveloperOptions("):-2])


# ---- construction / open-close -------------------------------------------

def test_name_is_developer_options(panel):
    p, _ = panel
    assert p.name == "developer-options"


def test_initially_closed(panel):
    p, _ = panel
    assert p.is_open() is False


def test_open_close_round_trip(panel):
    p, _ = panel
    p.open()
    assert p.is_open() is True
    p.close()
    assert p.is_open() is False


def test_open_resyncs_from_cheats_module(panel):
    p, cheats = panel
    cheats.set_god_mode(True)
    p.open()
    body = _body(p.render_payload())
    assert body["settings"]["god_mode"] is True


# ---- dispatch_event writes through to the cheats module ------------------

def test_toggle_god_mode_sets_cheat(panel):
    p, cheats = panel
    p.open()
    assert p.dispatch_event("toggle:god_mode") is True
    assert cheats.god_mode_active() is True
    assert p.dispatch_event("toggle:god_mode") is True
    assert cheats.god_mode_active() is False


def test_toggle_double_weapons_sets_cheat(panel):
    p, cheats = panel
    p.open()
    assert p.dispatch_event("toggle:double_weapons") is True
    assert cheats.double_player_weapons_active() is True


def test_toggle_no_npc_shields_sets_cheat(panel):
    p, cheats = panel
    p.open()
    assert p.dispatch_event("toggle:no_npc_shields") is True
    assert cheats.disable_npc_shields_active() is True


def test_dispatch_cancel_closes(panel):
    p, _ = panel
    p.open()
    assert p.dispatch_event("cancel") is True
    assert p.is_open() is False


def test_dispatch_tab_combat_ok(panel):
    p, _ = panel
    p.open()
    assert p.dispatch_event("tab:combat") is True


def test_dispatch_unknown_tab_returns_false(panel):
    p, _ = panel
    p.open()
    assert p.dispatch_event("tab:nope") is False


def test_dispatch_unknown_returns_false(panel):
    p, _ = panel
    p.open()
    assert p.dispatch_event("bogus") is False


# ---- render_payload -------------------------------------------------------

def test_render_payload_shape(panel):
    p, _ = panel
    p.open()
    body = _body(p.render_payload())
    assert body["visible"] is True
    assert body["tabs"] == [
        {"id": "combat", "label": "Combat"},
        {"id": "lighting", "label": "Lighting"},
        {"id": "environments", "label": "Environments"},
        {"id": "hull_damage", "label": "Hull damage"},
        {"id": "diagnostics", "label": "Diagnostics"},
        {"id": "characters", "label": "Characters"},
    ]
    assert body["selected_tab"] == "combat"
    assert body["focused"] == -1  # nothing keyboard-focused on first paint
    assert body["settings"] == {
        "god_mode": False, "double_weapons": False, "no_npc_shields": False,
        "disable_collisions": False, "sensor_occlusion": True,
        "systems_damaged": False, "systems_disabled": False,
        "running_lights": True,
        "normal_maps": True, "normal_flip_g": True, "normal_strength": 1.0,
        "bridge_pbr": True,
        "bridge_debug_view": "Off",
        "profiler": False, "perf_monitor": False, "rock_catalogue": True, "dial_group": "nebula",
        "minor_rocks": True, "far_tier": True,
        "rock_specks": True, "rock_puffs": True,
        "planet_geosphere": True,
        "planet_atmosphere": True,
        "planet_surface": True,
        "surface_debug": False,
    }


def test_render_payload_dedups(panel):
    p, _ = panel
    p.open()
    assert p.render_payload() is not None
    assert p.render_payload() is None


def test_render_payload_re_emits_after_toggle(panel):
    p, _ = panel
    p.open()
    p.render_payload()
    p.dispatch_event("toggle:god_mode")
    body = _body(p.render_payload())
    assert body["settings"]["god_mode"] is True


def test_render_payload_close_emits_hide(panel):
    p, _ = panel
    p.open()
    p.render_payload()
    p.close()
    out = p.render_payload()
    assert _body(out) == {"visible": False}


def test_invalidate_re_emits(panel):
    p, _ = panel
    p.open()
    first = p.render_payload()
    assert p.render_payload() is None
    p.invalidate()
    assert p.render_payload() == first


# ---- keyboard input -------------------------------------------------------

class _Keys:
    KEY_UP = 1; KEY_DOWN = 2; KEY_LEFT = 3; KEY_RIGHT = 4
    KEY_SPACE = 5; KEY_ENTER = 6; KEY_ESCAPE = 7


class _Reader:
    def __init__(self):
        self.keys = _Keys()
        self._pressed = set()
    def press(self, key):
        self._pressed.add(key)
    def key_pressed(self, key):
        if key in self._pressed:
            self._pressed.discard(key)
            return True
        return False


def test_handle_input_when_closed_is_noop(panel):
    p, cheats = panel
    r = _Reader()
    r.press(r.keys.KEY_DOWN)
    p.handle_input(r)
    assert cheats.god_mode_active() is False


def test_focusables_order(panel):
    p, _ = panel
    assert p._focusables() == [
        ("tab", "combat"),
        ("tab", "lighting"),
        ("tab", "environments"),
        ("tab", "hull_damage"),
        ("tab", "diagnostics"),
        ("tab", "characters"),
        ("ctrl", "god_mode"),
        ("ctrl", "double_weapons"),
        ("ctrl", "no_npc_shields"),
        ("ctrl", "disable_collisions"),
        ("ctrl", "sensor_occlusion"),
        ("ctrl", "quick_repair"),
    ]


def test_space_on_god_mode_row_toggles(panel):
    p, cheats = panel
    p.open()
    r = _Reader()
    steps = p._focusables().index(("ctrl", "god_mode")) + 1
    for _ in range(steps):
        r.press(r.keys.KEY_DOWN); p.handle_input(r)
    r.press(r.keys.KEY_SPACE); p.handle_input(r)
    assert cheats.god_mode_active() is True


def test_handle_key_esc_when_open_closes(panel):
    p, _ = panel
    p.open()
    p.handle_key_esc()
    assert p.is_open() is False


# ---- disable_collisions toggle -------------------------------------------

def test_dispatch_disable_collisions_writes_through(panel):
    p, cheats = panel
    assert cheats.disable_collisions_active() is False
    assert p.dispatch_event("toggle:disable_collisions") is True
    assert cheats.disable_collisions_active() is True
    assert p.dispatch_event("toggle:disable_collisions") is True
    assert cheats.disable_collisions_active() is False


def test_render_payload_includes_disable_collisions(panel):
    p, _ = panel
    p.open()
    body = _body(p.render_payload())
    assert "disable_collisions" in body["settings"]
    assert body["settings"]["disable_collisions"] is False


def test_open_resyncs_disable_collisions(panel):
    p, cheats = panel
    cheats.set_disable_collisions(True)
    p.open()
    body = _body(p.render_payload())
    assert body["settings"]["disable_collisions"] is True


def test_focusables_include_disable_collisions(panel):
    p, _ = panel
    assert ("ctrl", "disable_collisions") in p._focusables()


# ---- Quick Repair action button ------------------------------------------
# Moved off the F9 dev keybinding, which BC needs for ET_INPUT_TOGGLE_CINEMATIC_MODE.
# Unlike every other control here this is a one-shot ACTION, not a toggle.

def test_quick_repair_action_repairs_the_current_player(panel, monkeypatch):
    """Uses a real ship (not a fake) so the button exercises the actual
    dispatch -> repair_ship_fully plumbing, as the old F9 test did."""
    import App
    from engine.appc.ships import ShipClass_Create
    from engine.appc.properties import RepairSubsystemProperty

    p, _ = panel
    ship = ShipClass_Create("DevOptPlayer")
    prop = RepairSubsystemProperty("Engineering")
    prop.SetMaxRepairPoints(50.0)
    prop.SetNumRepairTeams(3)
    ship.GetRepairSubsystem().SetProperty(prop)
    ship.GetSensorSubsystem().SetMaxCondition(8000.0)
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(100.0)              # damaged + auto-enqueued
    effect_queue.boundary()             # the tick boundary
    assert _sm.get(ship.GetRepairSubsystem(), "_queue")

    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: ship)
    assert p.dispatch_event("action:quick_repair") is True

    assert sensors.GetCondition() == sensors.GetMaxCondition()
    assert _sm.get(ship.GetRepairSubsystem(), "_queue") == ()     # owned: a tuple


def test_quick_repair_action_without_a_player_is_a_noop(panel, monkeypatch):
    import App
    p, _ = panel
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: None)
    assert p.dispatch_event("action:quick_repair") is True   # handled, no raise


def test_quick_repair_is_focusable_on_the_combat_tab(panel):
    p, _ = panel
    p.dispatch_event("tab:combat")
    assert ("ctrl", "quick_repair") in p._focusables()


def test_enter_on_quick_repair_row_runs_the_repair(panel, monkeypatch):
    """Keyboard activation must route the ACTION row to action:, not toggle:
    (a "toggle:quick_repair" dispatch is unhandled and silently does nothing)."""
    import App
    from engine.appc.ships import ShipClass_Create
    from engine.appc.properties import RepairSubsystemProperty

    p, _ = panel
    ship = ShipClass_Create("DevOptKeyPlayer")
    prop = RepairSubsystemProperty("Engineering")
    prop.SetMaxRepairPoints(50.0)
    prop.SetNumRepairTeams(3)
    ship.GetRepairSubsystem().SetProperty(prop)
    ship.GetSensorSubsystem().SetMaxCondition(8000.0)
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(100.0)
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: ship)

    p.open()
    r = _Reader()
    steps = p._focusables().index(("ctrl", "quick_repair")) + 1
    for _ in range(steps):
        r.press(r.keys.KEY_DOWN); p.handle_input(r)
    r.press(r.keys.KEY_ENTER); p.handle_input(r)

    assert sensors.GetCondition() == sensors.GetMaxCondition()


# ---- Normal-map tunables (Lighting tab) -----------------------------------

def test_lighting_tab_exposes_normal_map_rows(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    payload = _body(p.render_payload())["settings"]
    assert "normal_maps" in payload
    assert "normal_strength" in payload


def test_normal_strength_cycles_through_presets(panel, monkeypatch):
    """Starts from the shipped default (1.0, index 2 of (0, 0.5, 1, 2, 4)), so
    five presses walk 1.0 -> 2.0 -> 4.0 -> wrap -> 0.0 -> 0.5 -> back to 1.0,
    visiting every preset exactly once and confirming the wrap at both ends."""
    p, _ = panel
    seen = []
    monkeypatch.setattr(
        "engine.ui.developer_options_panel.renderer.set_normal_map_strength",
        lambda v: seen.append(v))
    p.open()
    p.dispatch_event("tab:lighting")
    for _ in range(5):
        p.dispatch_event("action:normal_strength")
    assert seen == [2.0, 4.0, 0.0, 0.5, 1.0], seen


def test_bridge_debug_view_cycles(monkeypatch):
    from engine import renderer
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    calls = []
    monkeypatch.setattr(renderer, "set_bridge_debug_view", calls.append)
    p = DeveloperOptionsPanel()
    for expected in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 0):
        assert p.dispatch_event("action:bridge_debug_view")
        assert calls[-1] == expected


def test_bridge_debug_view_cycles_through_the_pbr_views(panel):
    """The cycle list gains the bridge-PBR debug views as 6-10, in order,
    after the six existing (non-PBR) views."""
    p, _ = panel
    names = p.bridge_debug_view_names()
    assert names[6:11] == ["Roughness", "Metalness", "Specular only",
                           "Probe (mirror)", "Map normals"]


def test_bridge_debug_view_names_end_with_layers_then_overhead_shadow(panel):
    """View 11 (spec 2026-10-17-bridge-reflection-layers §4.8): the
    reflection layers alone. Views 12 and 13 (spec
    2026-12-16-bridge-overhead-shadow): the overhead shadow alone, and off."""
    p, _ = panel
    names = p.bridge_debug_view_names()
    assert len(names) == 14
    assert names[11] == "Reflection layers"
    assert names[12:] == ["Overhead shadow only", "Overhead shadow OFF"]


def test_bridge_pbr_toggle_defaults_on_and_calls_the_binding(panel, monkeypatch):
    """Developer-only A/B switch for bridge PBR: defaults ON, not persisted
    (no getter to resync from -- same shape as normal_maps), and the
    dispatch writes through to host_io.set_bridge_pbr_enabled."""
    p, _ = panel
    calls = []
    monkeypatch.setattr("engine.host_io.set_bridge_pbr_enabled", calls.append)
    p.open()
    assert _body(p.render_payload())["settings"]["bridge_pbr"] is True
    assert p.dispatch_event("toggle:bridge_pbr") is True
    assert calls == [False]
    assert p.dispatch_event("toggle:bridge_pbr") is True
    assert calls == [False, True]


def test_bridge_pbr_ctrl_is_a_lighting_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    assert ("ctrl", "bridge_pbr") in p._focusables()


def test_bridge_pbr_row_appears_in_lighting_settings(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    payload = _body(p.render_payload())["settings"]
    assert payload["bridge_pbr"] is True


def test_bridge_debug_view_ctrl_is_a_lighting_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    assert ("ctrl", "bridge_debug_view") in p._focusables()


def test_bridge_debug_view_row_appears_in_lighting_settings(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    payload = _body(p.render_payload())["settings"]
    assert payload["bridge_debug_view"] == "Off"


def test_normal_map_toggle_round_trips(panel, monkeypatch):
    p, _ = panel
    seen = []
    monkeypatch.setattr(
        "engine.ui.developer_options_panel.renderer.set_normal_map_enabled",
        lambda v: seen.append(v))
    p.open()
    p.dispatch_event("tab:lighting")
    p.dispatch_event("toggle:normal_maps")
    p.dispatch_event("toggle:normal_maps")
    assert seen == [False, True], seen


# ---- Rock catalogue toggle (Environments tab) ---------------------------------

def test_environments_tab_exposes_rock_catalogue_row(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    payload = _body(p.render_payload())["settings"]
    assert "rock_catalogue" in payload


def test_rock_catalogue_toggle_flips_the_real_flag(panel):
    """The panel must move the real engine.rocks.catalogue flag, not just a
    local mirror -- mirrors test_normal_map_toggle_round_trips."""
    from engine.rocks import catalogue as rock_catalogue

    p, _ = panel
    saved = rock_catalogue.enabled()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.dispatch_event("toggle:rock_catalogue")
        assert rock_catalogue.enabled() is (not saved)
        p.dispatch_event("toggle:rock_catalogue")
        assert rock_catalogue.enabled() is saved
    finally:
        rock_catalogue.set_enabled(saved)


def test_rock_catalogue_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "rock_catalogue") in p._focusables()


# ---- Minor rocks toggle (Environments tab; minor-rocks spec §2) --------------

def test_minor_rocks_toggle_flips_the_real_renderer_flag(panel):
    """Drives renderer.minors_set_enabled, not just a local mirror."""
    from engine import renderer

    p, _ = panel
    saved = renderer.minors_enabled()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.render_payload()
        assert p.dispatch_event("toggle:minor_rocks") is True
        assert renderer.minors_enabled() is (not saved)
        assert _body(p.render_payload())["settings"]["minor_rocks"] is (not saved)
        p.dispatch_event("toggle:minor_rocks")
        assert renderer.minors_enabled() is saved
    finally:
        renderer.minors_set_enabled(saved)


def test_minor_rocks_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "minor_rocks") in p._focusables()


def test_minor_rocks_defaults_on_when_the_renderer_is_unavailable(monkeypatch):
    from engine import renderer
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    def boom():
        raise RuntimeError("renderer not initialised")
    monkeypatch.setattr(renderer, "minors_enabled", boom)
    p = DeveloperOptionsPanel()
    p.open()
    assert _body(p.render_payload())["settings"]["minor_rocks"] is True


# ---- Far tier toggle (Environments tab; far-tier plan Task 10) --------------

def test_far_tier_toggle_flips_the_real_renderer_flag(panel):
    """Drives renderer.far_set_enabled, not just a local mirror."""
    from engine import renderer

    p, _ = panel
    saved = renderer.far_enabled()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.render_payload()
        assert p.dispatch_event("toggle:far_tier") is True
        assert renderer.far_enabled() is (not saved)
        assert _body(p.render_payload())["settings"]["far_tier"] is (not saved)
        p.dispatch_event("toggle:far_tier")
        assert renderer.far_enabled() is saved
    finally:
        renderer.far_set_enabled(saved)


def test_far_tier_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "far_tier") in p._focusables()


def test_far_tier_defaults_on_when_the_renderer_is_unavailable(monkeypatch):
    from engine import renderer
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    def boom():
        raise RuntimeError("renderer not initialised")
    monkeypatch.setattr(renderer, "far_enabled", boom)
    p = DeveloperOptionsPanel()
    p.open()
    assert _body(p.render_payload())["settings"]["far_tier"] is True


# ── Rock specks / puffs toggles (rock-fields cleanup, 2026-10-04) ─────────
# Independent of far_tier (which still gates both when off); ON by default.

_ROCK_TOGGLES = ("rock_specks", "rock_puffs")


@pytest.mark.parametrize("name", _ROCK_TOGGLES)
def test_rock_band_toggle_flips_the_real_renderer_flag(panel, name):
    """Drives renderer.<name>_set_enabled, not just a local mirror."""
    from engine import renderer

    get = getattr(renderer, name + "_enabled")
    set_ = getattr(renderer, name + "_set_enabled")
    p, _ = panel
    saved = get()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.render_payload()
        assert p.dispatch_event("toggle:" + name) is True
        assert get() is (not saved)
        assert _body(p.render_payload())["settings"][name] is (not saved)
        p.dispatch_event("toggle:" + name)
        assert get() is saved
    finally:
        set_(saved)


@pytest.mark.parametrize("name", _ROCK_TOGGLES)
def test_rock_band_ctrl_is_an_environments_tab_focusable(panel, name):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", name) in p._focusables()


# ---- Planet geosphere toggle (Environments tab; planet-geosphere §4.5) -----

def test_environments_tab_exposes_planet_geosphere_row(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    payload = _body(p.render_payload())["settings"]
    assert "planet_geosphere" in payload


def test_planet_geosphere_toggle_flips_the_real_flag(panel):
    """The panel must move the real engine.planet_geosphere flag, not just a
    local mirror -- mirrors test_rock_catalogue_toggle_flips_the_real_flag."""
    from engine import planet_geosphere

    p, _ = panel
    saved = planet_geosphere.enabled()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.dispatch_event("toggle:planet_geosphere")
        assert planet_geosphere.enabled() is (not saved)
        p.dispatch_event("toggle:planet_geosphere")
        assert planet_geosphere.enabled() is saved
    finally:
        planet_geosphere.set_enabled(saved)


def test_planet_geosphere_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "planet_geosphere") in p._focusables()


# ---- Planet atmosphere toggle + reload action (Environments tab;
# planet-atmosphere §4) ------------------------------------------------------

def test_environments_tab_exposes_planet_atmosphere_row(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    payload = _body(p.render_payload())["settings"]
    assert "planet_atmosphere" in payload


def test_planet_atmosphere_toggle_flips_the_real_flag(panel):
    """The panel must move the real engine.planet_atmosphere flag, not just
    a local mirror -- mirrors test_planet_geosphere_toggle_flips_the_real_flag."""
    from engine import planet_atmosphere

    p, _ = panel
    saved = planet_atmosphere.enabled()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.dispatch_event("toggle:planet_atmosphere")
        assert planet_atmosphere.enabled() is (not saved)
        p.dispatch_event("toggle:planet_atmosphere")
        assert planet_atmosphere.enabled() is saved
    finally:
        planet_atmosphere.set_enabled(saved)


def test_planet_atmosphere_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "planet_atmosphere") in p._focusables()


def test_reload_atmospheres_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "reload_atmospheres") in p._focusables()


def test_reload_atmospheres_action_calls_catalogue_reload(panel, monkeypatch):
    from engine.planets import atmosphere as atmo

    calls = []
    monkeypatch.setattr(atmo, "reload", lambda: calls.append(True))
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert p.dispatch_event("action:reload_atmospheres") is True
    assert calls == [True]


def test_reload_atmospheres_action_repushes_live_planets_after_reload(panel, monkeypatch):
    """Reload must re-apply the catalogue to planets already realized (and
    drop dial overrides from them), not only to planets realized later."""
    from engine.planets import atmosphere as atmo
    from engine.planets import atmosphere_dials as dials

    order = []
    monkeypatch.setattr(atmo, "reload", lambda: order.append("reload"))
    monkeypatch.setattr(dials, "repush_live", lambda: order.append("repush"),
                        raising=False)
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert p.dispatch_event("action:reload_atmospheres") is True
    assert order == ["reload", "repush"]


def test_reload_atmospheres_action_prints_to_stderr(panel, capsys):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    p.dispatch_event("action:reload_atmospheres")
    assert "[atmosphere] catalogue reloaded" in capsys.readouterr().err


# ---- Planet surface detail toggle + debug toggle + reload action
# (Environments tab; planet-surface-detail §7) ------------------------------

def test_environments_tab_exposes_planet_surface_and_surface_debug_rows(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    payload = _body(p.render_payload())["settings"]
    assert "planet_surface" in payload
    assert "surface_debug" in payload


def test_planet_surface_toggle_flips_the_real_flag(panel):
    """The panel must move the real engine.planet_surface flag, not just a
    local mirror -- mirrors test_planet_atmosphere_toggle_flips_the_real_flag."""
    from engine import planet_surface

    p, _ = panel
    saved = planet_surface.enabled()
    try:
        p.open()
        p.dispatch_event("tab:environments")
        p.dispatch_event("toggle:planet_surface")
        assert planet_surface.enabled() is (not saved)
        p.dispatch_event("toggle:planet_surface")
        assert planet_surface.enabled() is saved
    finally:
        planet_surface.set_enabled(saved)


def test_surface_debug_toggle_calls_the_native_debug_binding(panel, monkeypatch):
    from engine import renderer

    calls = []
    monkeypatch.setattr(renderer, "set_planet_detail_debug", lambda on: calls.append(on))
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    p.dispatch_event("toggle:surface_debug")
    assert calls == [True]
    p.dispatch_event("toggle:surface_debug")
    assert calls == [True, False]


def test_planet_surface_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "planet_surface") in p._focusables()


def test_surface_debug_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "surface_debug") in p._focusables()


def test_reload_surfaces_ctrl_is_an_environments_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert ("ctrl", "reload_surfaces") in p._focusables()


def test_reload_surfaces_action_leaves_an_atmosphere_override_intact(panel):
    """Fix round 1, I1: 'Reload Planet Surfaces' must not undo the
    'atmosphere' dial group's live tuning -- the two catalogue blocks share
    one JSON file / one memo, but their dial overrides are two independent
    dicts, and the two Reload actions must be independent too."""
    from engine.planets import atmosphere as atmo

    override = atmo.Atmosphere(color=(1.0, 0.0, 0.0), sunset_color=(1.0, 0.0, 0.0),
                               thickness=0.5, density=2.0, limb=2.0)
    atmo.set_override("iceplanet", override)
    try:
        p, _ = panel
        p.open()
        p.dispatch_event("tab:environments")
        assert p.dispatch_event("action:reload_surfaces") is True
        got = atmo.resolve("S", "N", "data/models/environment/iceplanet.nif")
        assert got is override
    finally:
        atmo.reload()


def test_reload_atmospheres_action_leaves_a_surface_override_intact(panel):
    """The reverse direction: 'Reload Planet Atmospheres' must not undo the
    'surface' dial group's live tuning either."""
    from engine.planets import surface as surf

    override = surf.Surface(type="ice", ocean=None, strength=2.5)
    surf.set_override("iceplanet", override)
    try:
        p, _ = panel
        p.open()
        p.dispatch_event("tab:environments")
        assert p.dispatch_event("action:reload_atmospheres") is True
        got = surf.resolve_surface("S", "N", "data/models/environment/iceplanet.nif")
        assert got is override
    finally:
        surf.reload()


def test_reload_surfaces_action_calls_surface_reload(panel, monkeypatch):
    from engine.planets import surface as surf

    calls = []
    monkeypatch.setattr(surf, "reload", lambda: calls.append("surf"))
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert p.dispatch_event("action:reload_surfaces") is True
    assert calls == ["surf"]


def test_reload_surfaces_action_repushes_live_planets_after_reload(panel, monkeypatch):
    from engine.planets import surface as surf
    from engine.planets import surface_dials as dials

    order = []
    monkeypatch.setattr(surf, "reload", lambda: order.append("surf_reload"))
    monkeypatch.setattr(dials, "repush_live", lambda: order.append("repush"),
                        raising=False)
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    assert p.dispatch_event("action:reload_surfaces") is True
    assert order == ["surf_reload", "repush"]


def test_reload_surfaces_action_prints_to_stderr(panel, capsys):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:environments")
    p.dispatch_event("action:reload_surfaces")
    assert "[surface] catalogue reloaded" in capsys.readouterr().err


@pytest.mark.parametrize("name", _ROCK_TOGGLES)
def test_rock_band_defaults_on_when_the_renderer_is_unavailable(monkeypatch, name):
    from engine import renderer
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    def boom():
        raise RuntimeError("renderer not initialised")
    monkeypatch.setattr(renderer, name + "_enabled", boom)
    p = DeveloperOptionsPanel()
    p.open()
    assert _body(p.render_payload())["settings"][name] is True


# ── Diagnostics tab: the frame profiler ─────────────────────────────────────
# The profiler used to be reachable only by the backtick key. Backtick sits
# next to Esc/1/Tab, there was no confirmation, and once on it printed a full
# report every 120 frames (~2 s) indefinitely -- so a stray keypress buried
# every other diagnostic in the terminal. Moving it here makes it a deliberate
# act with visible state.

def test_the_diagnostics_tab_exists():
    from engine.ui.developer_options_panel import DeveloperOptionsPanel
    panel = DeveloperOptionsPanel()
    assert "diagnostics" in [tid for tid, _ in panel._tabs]


def test_the_profiler_toggle_drives_the_real_profiler(monkeypatch):
    """The panel must move the actual profiler, not a local mirror -- the whole
    point is that this replaces the key that drove it directly."""
    from engine.core import frame_profiler
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    # native=False keeps the C++ timer (and a possibly-absent extension) out.
    monkeypatch.setattr(frame_profiler, "set_enabled",
                        lambda v, native=True: frame_profiler.__dict__.__setitem__("_enabled", v))
    frame_profiler.set_enabled(False)

    panel = DeveloperOptionsPanel()
    panel.open()
    assert panel.dispatch_event("toggle:profiler") is True
    assert frame_profiler.is_enabled() is True
    assert panel.dispatch_event("toggle:profiler") is True
    assert frame_profiler.is_enabled() is False


def test_reopening_shows_the_profilers_real_state(monkeypatch):
    """State can change behind the panel -- DAUNTLESS_PROFILE_FRAMES enables the
    profiler at startup. A cached mirror would show OFF while it was running."""
    from engine.core import frame_profiler
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    panel = DeveloperOptionsPanel()
    frame_profiler.__dict__["_enabled"] = True
    try:
        panel.open()
        assert panel._profiler is True, "panel did not re-read the live state"
    finally:
        frame_profiler.__dict__["_enabled"] = False


def test_the_diagnostics_tab_is_keyboard_reachable():
    from engine.ui.developer_options_panel import DeveloperOptionsPanel
    panel = DeveloperOptionsPanel()
    panel.open()
    panel.dispatch_event("tab:diagnostics")
    assert ("ctrl", "profiler") in panel._focusables(), (
        "diagnostics tab exposes no focusable profiler control")


def test_toggling_the_profiler_re_emits_the_payload(monkeypatch):
    """The row must actually REDRAW, not just change a field.

    render_payload snapshot-diffs and returns None when nothing changed. A
    setting absent from that snapshot tuple therefore toggles invisibly: the
    flag flips, the profiler really does turn on, and the button keeps saying
    "Off" forever because no new payload is ever pushed to CEF. Shipped exactly
    that way — the state tests passed because they asserted the mirror rather
    than the emission.
    """
    from engine.core import frame_profiler
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    monkeypatch.setattr(frame_profiler, "set_enabled",
                        lambda v, native=True: frame_profiler.__dict__.__setitem__("_enabled", v))
    frame_profiler.set_enabled(False)

    panel = DeveloperOptionsPanel()
    panel.open()
    first = panel.render_payload()
    assert first is not None
    assert panel.render_payload() is None, "unchanged panel should not re-emit"

    panel.dispatch_event("toggle:profiler")
    after = panel.render_payload()
    assert after is not None, (
        "toggling the profiler emitted no payload — the button will keep "
        "showing its old state; _profiler is missing from the snapshot tuple")
    assert '"profiler": true' in after.replace(" ", " ")


# ---- Dial-group picker (Diagnostics tab, moved from Lighting 2026-10-05) --

def test_dial_group_row_cycles_active_group():
    import engine.dev_dial_groups as g
    g.reset()
    g.register_group("nebula", ("veil",), lambda: {}, lambda n, d: None)
    g.register_group("minors", ("halo_outer",), lambda: {}, lambda n, d: None)
    from engine.ui.developer_options_panel import DeveloperOptionsPanel
    p = DeveloperOptionsPanel()
    p.open()
    assert p.dispatch_event("action:dial_group") is True
    assert g.active() == "minors"
    assert '"dial_group": "minors"' in p.render_payload()
    g.reset()


def test_dial_group_ctrl_is_a_diagnostics_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:diagnostics")
    assert ("ctrl", "dial_group") in p._focusables()


def test_dial_group_ctrl_is_no_longer_a_lighting_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    assert ("ctrl", "dial_group") not in p._focusables()


# ---- Environments tab (moved rock toggles, 2026-10-05) --------------------

def test_the_environments_tab_exists():
    from engine.ui.developer_options_panel import DeveloperOptionsPanel
    panel = DeveloperOptionsPanel()
    assert "environments" in [tid for tid, _ in panel._tabs]


def test_rock_toggles_are_no_longer_lighting_tab_focusables(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    foc = p._focusables()
    for name in ("rock_catalogue", "minor_rocks", "far_tier",
                 "rock_specks", "rock_puffs"):
        assert ("ctrl", name) not in foc


# ---- Sensor Occlusion toggle (Combat tab, sensor-continuity/occlusion) ----
# Occlusion ships default On (engine.appc.sensor_occlusion.DEFAULT_ENABLED)
# since sub-project 2 finished; this is the developer-only switch.

def test_combat_tab_includes_sensor_occlusion_focusable(panel):
    p, _ = panel
    p.open()
    assert ("ctrl", "sensor_occlusion") in p._focusables()


def test_sensor_occlusion_focusable_sits_before_quick_repair(panel):
    p, _ = panel
    p.open()
    foc = p._focusables()
    assert foc.index(("ctrl", "sensor_occlusion")) == foc.index(("ctrl", "quick_repair")) - 1


def test_toggle_sensor_occlusion_sets_cheat(panel):
    from engine.appc import sensor_occlusion

    p, _ = panel
    saved = sensor_occlusion.enabled()
    try:
        sensor_occlusion.set_enabled(False)
        p.open()
        assert p.dispatch_event("toggle:sensor_occlusion") is True
        assert sensor_occlusion.enabled() is True
        assert p.dispatch_event("toggle:sensor_occlusion") is True
        assert sensor_occlusion.enabled() is False
    finally:
        sensor_occlusion.set_enabled(saved)


def test_render_payload_includes_sensor_occlusion(panel):
    p, _ = panel
    p.open()
    body = _body(p.render_payload())
    assert body["settings"]["sensor_occlusion"] is True


def test_open_resyncs_sensor_occlusion(panel):
    from engine.appc import sensor_occlusion

    p, _ = panel
    saved = sensor_occlusion.enabled()
    try:
        sensor_occlusion.set_enabled(False)
        p.open()
        body = _body(p.render_payload())
        assert body["settings"]["sensor_occlusion"] is False
    finally:
        sensor_occlusion.set_enabled(saved)


def test_every_setting_is_in_the_render_snapshot():
    """Generic guard: whatever the payload reports, the snapshot must cover.

    Otherwise the next setting added repeats this bug — the panel is correct
    internally and simply never tells the UI.
    """
    import json
    from engine.ui.developer_options_panel import DeveloperOptionsPanel

    panel = DeveloperOptionsPanel()
    panel.open()
    payload = panel.render_payload()
    body = json.loads(payload[len("setDeveloperOptions("):-2])

    for key, value in body["settings"].items():
        if not isinstance(value, bool):
            continue                      # sliders are covered by their own tests
        attr = "_" + key
        assert hasattr(panel, attr), f"settings['{key}'] has no {attr} mirror"
        setattr(panel, attr, not getattr(panel, attr))
        assert panel.render_payload() is not None, (
            f"flipping {attr} produced no new payload — '{key}' is missing "
            "from render_payload's snapshot tuple, so the UI will never "
            "show it change")
        panel.render_payload()


def test_reload_bridge_panels_ctrl_is_a_lighting_tab_focusable(panel):
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    assert ("ctrl", "reload_bridge_panels") in p._focusables()


def test_reload_bridge_panels_action_calls_host_io(panel, monkeypatch, capsys):
    from engine import host_io

    calls = []
    monkeypatch.setattr(host_io, "reload_bridge_panels", lambda: calls.append(True))
    p, _ = panel
    p.open()
    p.dispatch_event("tab:lighting")
    assert p.dispatch_event("action:reload_bridge_panels") is True
    assert calls == [True]
    assert "[bridge_lottie] panels reloaded" in capsys.readouterr().err
