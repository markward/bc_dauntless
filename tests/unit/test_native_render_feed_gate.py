"""Scaffolding of the native render feed (native App layer, Stage 2, Task 3):
the path counts and no frames table (the Set rows' frames, Stage 11+12
Task A3). (The per-item getter gate was
removed 2026-11-13: SIG-235, the Appc-contract ruling.) A ship's path is
its render roster entry's since Stage 11+12 Task D1 (render_roster.h): the
ships here are keys of the session map's owner."""
import _dauntless_host as _h
import pytest

from engine.appc import native_combat, native_render_feed as nrf
from engine.appc.subsystems import CloakingSubsystem
from tests.helpers import fake_instances


class _Ship:
    """Duck-typed ship whose cloak subsystem is `cloak`."""

    def __init__(self, cloak):
        self._cloak = cloak

    def GetCloakingSubsystem(self):
        return self._cloak


@pytest.fixture(autouse=True)
def _fresh():
    nrf.reset_counts()
    yield
    nrf.reset_counts()


def _stock_cloak():
    return CloakingSubsystem.__new__(CloakingSubsystem)


def _entry(cloak=None):
    """A ship that is a render roster entry (a key of the owner map)."""
    ship = _Ship(cloak if cloak is not None else _stock_cloak())
    _owner[:] = [fake_instances.make({ship: 1})]
    return ship


_owner: list = []


def test_a_ship_outside_the_roster_is_counted_and_keeps_no_path():
    ship = _Ship(_stock_cloak())
    assert _h.render_roster_note_path(ship, "cloak", True) is False
    # no path kept
    assert _h.render_roster_note_path(ship, "cloak", False) is False
    assert nrf.counts()["cloak"] == {"native_ships": 1, "python_ships": 1,
                                     "path_changes": 0}


def test_no_frames_table_is_built_per_frame(monkeypatch):
    """The feeds read the Set rows' frames (Stage 11+12 Task A3): the frame
    builds no table and hands none to them, and the per-frame builder is
    gone."""
    from engine import host_loop
    assert not hasattr(native_combat, "_beam_frames")
    seen = {}
    monkeypatch.setattr(native_combat, "torpedo_feed",
                        lambda *a, **k: seen.setdefault("t", k))
    monkeypatch.setattr(native_combat, "beam_feed",
                        lambda *a, **k: seen.setdefault("b", k))
    monkeypatch.setattr(native_combat, "vfx_feed",
                        lambda *a, **k: seen.setdefault("v", (a, k)))
    host_loop._push_combat_render_data([], ship_instances={})
    assert "frames" not in seen["t"] and "frames" not in seen["b"]
    assert seen["v"] == ((), {})


def test_path_change_counted_once():
    ship = _entry()
    # first sight
    assert _h.render_roster_note_path(ship, "cloak", True) is False
    assert _h.render_roster_note_path(ship, "cloak", True) is False
    assert _h.render_roster_note_path(ship, "cloak", False) is True
    assert _h.render_roster_note_path(ship, "cloak", False) is False
    c = nrf.counts()
    assert c["cloak"]["path_changes"] == 1


def test_quiet_python_frames_are_not_path_changes(capsys):
    """Our design: a routine transient Python frame logs nothing and turns
    native with no counted change."""
    ship = _entry()
    assert _h.render_roster_note_path(ship, "emitters", False,
                                      quiet=True) is False
    assert _h.render_roster_note_path(ship, "emitters", False,
                                      quiet=True) is False
    assert _h.render_roster_note_path(ship, "emitters", True) is False
    assert _h.render_roster_note_path(ship, "emitters", True) is False
    assert capsys.readouterr().err == ""
    assert nrf.counts()["emitters"]["path_changes"] == 0


def test_real_change_after_a_quiet_frame_still_counts():
    ship = _entry()
    _h.render_roster_note_path(ship, "emitters", True)
    _h.render_roster_note_path(ship, "emitters", False, quiet=True)
    _h.render_roster_note_path(ship, "emitters", True)
    assert nrf.counts()["emitters"]["path_changes"] == 0
    assert _h.render_roster_note_path(ship, "emitters", False,
                                      reason="why") is True
    assert nrf.counts()["emitters"]["path_changes"] == 1


def test_loud_python_frame_logs_once_and_counts_once(capsys):
    ship = _entry()
    _h.render_roster_note_path(ship, "emitters", True)
    for _ in range(3):
        _h.render_roster_note_path(ship, "emitters", False)
    err = capsys.readouterr().err
    assert err.count("Python path for") == 1
    assert nrf.counts()["emitters"]["path_changes"] == 1


def test_counts_reset_per_mission():
    ship = _entry()
    _h.render_roster_note_path(ship, "cloak", False)
    nrf.counts()["cloak"]["native_ships"] = 9   # a copy: the roster's stay
    from engine import host_loop
    for _ in range(4):
        _h.render_roster_note_path(ship, "cloak", True)
    assert nrf.counts()["cloak"]["native_ships"] == 4
    host_loop.reset_mission_state()
    assert nrf.counts()["cloak"] == {"native_ships": 0, "python_ships": 0,
                                     "path_changes": 0}


def test_profiler_line():
    from engine.core import frame_profiler
    assert frame_profiler._render_feed_native_lines() == []
    ship = _entry()
    for _ in range(3):
        _h.render_roster_note_path(ship, "cloak", True)
    # 3 native, 1 Python, 1 change
    _h.render_roster_note_path(ship, "cloak", False)
    assert frame_profiler._render_feed_native_lines() == [
        "  render feed native: cloak 3/1 (1 changes)"]


def test_a_player_whose_row_is_of_another_kind_is_refused_as_row_less():
    """player_interp_mode reads the player's OBJECT row only (the deleted
    native_combat.slot's rule, kept inline since T20 slice 20-Z; review Y
    Z6b): a player whose row is of another kind (a subsystem's) answers
    True with nothing pushed, as a row-less one -- never the cache's path
    (an iid that is no InstanceId would answer False there)."""
    from engine.appc.subsystems import ShipSubsystem
    native_combat.configure({})
    sub = ShipSubsystem("Not an object")
    assert native_combat._h.handle_of(sub) is not None
    assert nrf.player_interp_mode(sub, object(), True, None) is True
