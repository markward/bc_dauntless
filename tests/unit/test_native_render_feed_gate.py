"""Scaffolding of the native render feed (native App layer, Stage 2, Task 3):
the per-item getter gate, the path counts, and one frames table a frame."""
import pytest

from engine.appc import native_combat, native_render_feed as nrf
from engine.appc.subsystems import CloakingSubsystem


class _Ship:
    """Duck-typed ship whose cloak subsystem is `cloak`. Its own
    GetCloakingSubsystem is a test's method, so the gate (which checks the
    ship's class too) sends it to Python."""

    def __init__(self, cloak):
        self._cloak = cloak

    def GetCloakingSubsystem(self):
        return self._cloak


def _stock_ship(cloak):
    """A real ShipClass (every getter the engine's own) carrying `cloak`."""
    from engine.appc.ships import ShipClass
    ship = ShipClass.__new__(ShipClass)
    ship.__dict__["_cloaking_subsystem"] = cloak
    return ship


@pytest.fixture(autouse=True)
def _fresh():
    nrf.reset_counts()
    nrf.reset_seen()
    yield
    nrf.reset_counts()
    nrf.reset_seen()


def _stock_cloak():
    return CloakingSubsystem.__new__(CloakingSubsystem)


def test_frames_table_built_once_per_frame(monkeypatch):
    from engine import host_loop
    calls = []
    monkeypatch.setattr(native_combat, "_beam_frames",
                        lambda: calls.append(1) or {})
    monkeypatch.setattr(native_combat, "_feed_ready", lambda: host_loop)
    seen = {}
    monkeypatch.setattr(native_combat, "torpedo_feed",
                        lambda *a, frames=None, **k: seen.setdefault("t", frames))
    monkeypatch.setattr(native_combat, "beam_feed",
                        lambda *a, frames=None, **k: seen.setdefault("b", frames))
    for n in ("_build_shockwave_render_data", "_build_warp_in_flash_render_data",
              "_build_hit_vfx_render_data", "_build_particle_render_data"):
        monkeypatch.setattr(host_loop, n, lambda *a, **k: [])
    monkeypatch.setattr(host_loop, "_warp_in_flash_params", lambda: None)
    for n in ("set_shockwaves", "set_warp_in_flashes",
              "set_warp_in_flash_params", "set_hit_vfx",
              "set_particle_emitters"):
        monkeypatch.setattr(host_loop.host_io, n, lambda *a, **k: None)
    host_loop._push_combat_render_data([], ship_instances={})
    assert len(calls) == 1
    assert seen["t"] is seen["b"] is not None


def test_stock_ship_is_native():
    assert nrf.python_ships("cloak", [_stock_ship(_stock_cloak())]) == set()


def test_ship_class_overriding_the_cloak_getter_runs_python():
    """The ship side of the gate: GetCloakingSubsystem itself (Task 3
    review)."""
    duck = _Ship(_stock_cloak())
    assert nrf.python_ships("cloak", [duck]) == {duck}
    assert nrf.python_ships("running_lights", [duck]) == {duck}


def test_running_lights_gate_reads_the_power_plant(monkeypatch):
    from engine.appc.subsystems import PowerSubsystem

    class ModPlant(PowerSubsystem):
        def IsDisabled(self):
            return 1

    ship = _stock_ship(None)
    ship.__dict__["_power_subsystem"] = ModPlant.__new__(ModPlant)
    assert nrf.python_ships("running_lights", [ship]) == {ship}
    assert nrf.python_ships("cloak", [ship]) == set()


def test_mod_override_runs_python():
    class ModCloak(CloakingSubsystem):
        def GetTransitionFraction(self):
            return 0.5

    mod = _stock_ship(ModCloak.__new__(ModCloak))
    stock = _stock_ship(_stock_cloak())
    assert nrf.python_ships("cloak", [stock, mod]) == {mod}


def test_patched_after_first_seen_runs_python(monkeypatch):
    ship = _stock_ship(_stock_cloak())
    assert nrf.python_ships("cloak", [ship]) == set()
    monkeypatch.setattr(CloakingSubsystem, "GetTransitionFraction",
                        lambda self: 1.0)
    assert nrf.python_ships("cloak", [ship]) == {ship}


def test_path_change_counted_once():
    ship = _Ship(_stock_cloak())
    assert nrf.note_path(ship, "cloak", True) is False      # first sight
    assert nrf.note_path(ship, "cloak", True) is False
    assert nrf.note_path(ship, "cloak", False) is True
    assert nrf.note_path(ship, "cloak", False) is False
    c = nrf.counts()
    assert c["cloak"]["path_changes"] == 1


def test_quiet_python_frames_are_not_path_changes(capsys):
    """Our design: a routine transient Python frame logs nothing and turns
    native with no counted change."""
    ship = _Ship(_stock_cloak())
    assert nrf.note_path(ship, "emitters", False, quiet=True) is False
    assert nrf.note_path(ship, "emitters", False, quiet=True) is False
    assert nrf.note_path(ship, "emitters", True) is False
    assert nrf.note_path(ship, "emitters", True) is False
    assert capsys.readouterr().err == ""
    assert nrf.counts()["emitters"]["path_changes"] == 0


def test_real_change_after_a_quiet_frame_still_counts():
    ship = _Ship(_stock_cloak())
    nrf.note_path(ship, "emitters", True)
    nrf.note_path(ship, "emitters", False, quiet=True)
    nrf.note_path(ship, "emitters", True)
    assert nrf.counts()["emitters"]["path_changes"] == 0
    assert nrf.note_path(ship, "emitters", False, reason="why") is True
    assert nrf.counts()["emitters"]["path_changes"] == 1


def test_loud_python_frame_logs_once_and_counts_once(capsys):
    ship = _Ship(_stock_cloak())
    nrf.note_path(ship, "emitters", True)
    for _ in range(3):
        nrf.note_path(ship, "emitters", False)
    err = capsys.readouterr().err
    assert err.count("Python path for") == 1
    assert nrf.counts()["emitters"]["path_changes"] == 1


def test_counts_reset_per_mission():
    nrf.note_path(_Ship(None), "cloak", False)
    nrf.counts()
    from engine import host_loop
    nrf._counts["cloak"]["native_ships"] = 4
    host_loop.reset_mission_state()
    assert nrf.counts()["cloak"] == {"native_ships": 0, "python_ships": 0,
                                     "path_changes": 0}


def test_enabled_switch(monkeypatch):
    monkeypatch.delenv("DAUNTLESS_NATIVE_RENDER_FEED", raising=False)
    assert nrf.enabled()
    monkeypatch.setenv("DAUNTLESS_NATIVE_RENDER_FEED", "0")
    assert not nrf.enabled()


def test_profiler_line():
    from engine.core import frame_profiler
    assert frame_profiler._render_feed_native_lines() == []
    nrf._counts["cloak"]["native_ships"] = 3
    nrf._counts["cloak"]["python_ships"] = 1
    nrf._counts["cloak"]["path_changes"] = 1
    assert frame_profiler._render_feed_native_lines() == [
        "  render feed native: cloak 3/1 (1 changes)"]
