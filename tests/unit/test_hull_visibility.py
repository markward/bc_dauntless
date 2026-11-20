"""One rule for every ship-hull hide (Stage 2 spec §7).

A hull is visible only when no hide reason holds. The reasons are decided once
a frame and pushed once, so a later writer (the cloak push, formerly) can no
longer re-show a hull an earlier one hid."""
import pytest

import App  # noqa: F401  (loads the engine shim)
from engine import hull_visibility, host_loop
from engine.appc.subsystems import CloakingSubsystem
from tests.helpers import fake_instances, host_frame_source


class _R:
    def __init__(self):
        self.calls = []
        self.cloak_ships = None
        self.levels = None

    def set_visible(self, iid, vis):
        self.calls.append((iid, bool(vis)))

    def set_cloak_ships(self, ships):
        self.cloak_ships = list(ships)

    def set_running_light_levels(self, levels):
        self.levels = list(levels)

    def set_running_light_dials(self, *a):
        pass

    def set_emissive_scale(self, iid, s):
        pass

    def set_world_transform(self, iid, m):
        pass

    def nebula_lightning_enabled(self):
        return False

    def last(self, iid):
        return [v for (i, v) in self.calls if i == iid][-1]


@pytest.fixture(autouse=True)
def _clean():
    hull_visibility.clear()
    yield
    hull_visibility.clear()


def test_any_reason_hides():
    r = _R()
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "bridge")
    hull_visibility.flush(r, [5], set())
    assert r.calls == [(5, False)]


def test_scope_hidden_hides_without_a_reason():
    r = _R()
    hull_visibility.begin_frame()
    hull_visibility.flush(r, [5], {5})
    assert r.calls == [(5, False)]


def test_unknown_reason_is_refused():
    with pytest.raises(ValueError):
        hull_visibility.hide(5, "nonsense")


class _Ship:
    def __init__(self, cloak):
        self._cloak = cloak

    def GetCloakingSubsystem(self):
        return self._cloak


class _Session:
    def __init__(self, mapping):
        # The session map's owner (the render items walk its render roster,
        # native App layer Stage 11+12 Task D1).
        self.ship_instances = fake_instances.make(mapping)
        self.scope_hidden = set()
        self.ship_running_lights = {}
        self.ship_running_light_specs = {}
        self.warp_hidden_iids = set()


def test_cloak_decloaked_does_not_reshow_a_bridge_hidden_player():
    r = _R()
    player = _Ship(CloakingSubsystem("Cloak"))      # frac 0
    s = _Session({player: 3})
    hull_visibility.begin_frame()
    host_loop._apply_bridge_player_visibility(
        r, 3, is_bridge=True, spv_open=False)
    host_loop._push_cloak_refraction(r, s, player)
    hull_visibility.flush(r, [3], s.scope_hidden)
    assert r.last(3) is False


def test_warp_hidden_cloak_capable_npc_stays_hidden(monkeypatch):
    from engine import warp_vfx
    from engine.core.native_transform_buffer import NativeTransformBuffer

    class _Warp:
        def is_active(self): return True
        def streak_intensity(self): return 1.0

    monkeypatch.setattr(warp_vfx, "get", lambda: _Warp())
    monkeypatch.setattr(host_loop, "_warp_hidden", False)
    r = _R()
    npc = App.ShipClass_Create()
    npc.SetName("npc")
    s = host_loop.MissionSession(mission_name="t")
    s.ship_instances[npc] = 8
    monkeypatch.setattr(npc, "GetCloakingSubsystem",
                        lambda: CloakingSubsystem("Cloak"), raising=False)
    hull_visibility.begin_frame()
    host_loop._sync_instance_transforms(
        r, s, None, NativeTransformBuffer(), 1.0,
        game_time=1.0, model_scale=1.0)
    host_loop._push_cloak_refraction(r, s, None)
    hull_visibility.flush(r, [8], s.scope_hidden)
    assert r.last(8) is False


def test_cloaking_ship_is_hidden_by_the_cloak_reason():
    r = _R()
    c = CloakingSubsystem("Cloak")
    c.StartCloaking()
    # A real ShipClass holding the cloak: the cloak item reads its mirror
    # row, and a row-less stand-in is a refusal since native App layer
    # Stage 3e Task 6 (no shell, no hide).
    from tests.helpers.subsystem_stage import ship_for, tick_subsystem
    ship = ship_for(c)
    s = _Session({ship: 4})
    tick_subsystem(c, c._transition_duration * 0.5)
    hull_visibility.begin_frame()
    host_loop._push_cloak_refraction(r, s, None)
    assert hull_visibility.hidden_iids() == frozenset({4})
    hull_visibility.flush(r, [4], s.scope_hidden)
    assert r.last(4) is False


def test_push_only_on_change():
    r = _R()
    for _ in range(2):
        hull_visibility.begin_frame()
        hull_visibility.hide(5, "warp")
        hull_visibility.flush(r, [5], set())
    assert r.calls == [(5, False)]


def test_reasons_are_per_frame():
    r = _R()
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "warp")
    hull_visibility.flush(r, [5], set())
    hull_visibility.begin_frame()
    hull_visibility.flush(r, [5], set())
    assert r.calls == [(5, False), (5, True)]


def test_forgets_dead_iid():
    r = _R()
    hull_visibility.begin_frame()
    hull_visibility.flush(r, [5], set())
    hull_visibility.begin_frame()
    hull_visibility.flush(r, [], set())
    hull_visibility.begin_frame()
    hull_visibility.flush(r, [5], set())
    assert r.calls == [(5, True), (5, True)]


def test_running_lights_hidden_excludes_cloak():
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "cloak")
    assert hull_visibility.hidden_iids(exclude=("cloak",)) == frozenset()
    hull_visibility.hide(6, "bridge")
    assert hull_visibility.hidden_iids(exclude=("cloak",)) == frozenset({6})


def test_running_lights_of_a_cloaking_ship_follow_the_fraction():
    from tests.unit.test_running_lights_host_push import _Ship as _LitShip
    from tests.helpers.subsystem_stage import tick_subsystem
    c = CloakingSubsystem("Cloak")
    c.StartCloaking()
    tick_subsystem(c, c._transition_duration * 0.5)
    frac = c.GetTransitionFraction()
    r = _R()
    ship = _LitShip(2, cloak=c)
    s = _Session({ship: 4})
    s.ship_running_lights = {}
    host_loop._register_running_lights(_RL(), s, ship, 4)
    hull_visibility.begin_frame()
    host_loop._push_cloak_refraction(r, s, None)     # hides 4 for "cloak"
    host_loop._push_running_lights(r, s)
    assert r.levels[0][1] == pytest.approx(1.0 - frac)
    assert r.levels[0][1] > 0.0


class _RL:
    def set_running_lights(self, *a):
        pass


def test_spv_hull_hide_keeps_the_preview_lights():
    """OUR design: the SPV hides the solid hull for the hologram but its
    running-light preview must stay lit."""
    from tests.unit.test_running_lights_host_push import _Ship as _LitShip
    r = _R()
    ship = _LitShip(2)
    s = _Session({ship: 3})
    host_loop._register_running_lights(_RL(), s, ship, 3)
    hull_visibility.begin_frame()
    hull_visibility.hide(3, "spv")
    host_loop._push_running_lights(r, s)
    assert r.levels == [(3, 1.0)]


def test_flush_runs_every_rendered_frame():
    src = host_frame_source.run_source()
    flush = src.find("hull_visibility.flush(")
    mark = src.find('frame_profiler.mark("r.frame")')
    assert 0 <= flush < mark
    # Outside any sim_frozen / pause conditional: same indent as the mark.
    line = src[src.rfind("\n", 0, flush) + 1:flush]
    mline = src[src.rfind("\n", 0, mark) + 1:mark]
    assert len(line) == len(mline)
    import inspect
    assert "hull_visibility.begin_frame()" in inspect.getsource(
        host_loop._run_frame_sim)


def test_reset_mission_state_clears_hull_visibility():
    r = _R()
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "warp")
    hull_visibility.flush(r, [5], set())
    host_loop.reset_mission_state()
    assert hull_visibility.hidden_iids() == frozenset()
    hull_visibility.begin_frame()
    hull_visibility.flush(r, [5], set())
    assert r.calls == [(5, False), (5, True)]    # last-pushed was forgotten
