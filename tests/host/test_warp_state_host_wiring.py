"""Host wiring for warp state: the per-frame sync must run BEFORE collisions
(a dewarp that completes this frame is collidable this frame), and a mission
swap must not strand a mid-warp ship as permanently non-collidable."""
import inspect

import App
import _dauntless_host as _h
import pytest
from engine.appc import warp_state
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem
from tests.helpers import host_frame_source


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    warp_state.reset()
    yield
    App.g_kSetManager._sets.clear()
    warp_state.reset()


def test_warp_state_is_ticked_in_the_sim_tick_before_ship_motion():
    # Warp-in spec 6.1 "Timing": the warp FSM and the warp-in slide advance on
    # GAME time inside GameLoop.tick, so the headless harness runs them too
    # and they freeze under pause. Before motion: an arriving ship's pose is
    # the drive's, and motion skips it.
    from engine.core import loop
    body = inspect.getsource(loop.GameLoop.tick)
    i_warp = body.index("warp_state.tick_warp_states(TICK_DELTA)")
    i_motion = body.index("tick_all_ship_motion(TICK_DELTA)")
    assert i_warp < i_motion


def test_warp_state_is_ticked_before_collisions_in_the_host_loop():
    # The host reaches tick_warp_states only through its sim ticks
    # (advance_ticks -> _whole_tick -> _tick_gameloop -> loop.tick()), which
    # must run before collision resolution, or a ship that leaves warp this
    # frame stays non-collidable for one extra frame. It must not tick warp
    # states a second time on its own (that was the old wall-clock
    # _player_dt call).
    import engine.host_loop as hl
    src = host_frame_source.run_source()
    assert "tick_warp_states(" not in src
    i_ticks = src.index("_sim_ticks_this_frame, _whole_tick)")
    i_coll = src.index("collisions.tick_collisions(")
    assert i_ticks < i_coll, (
        "warp state must be advanced before collision resolution, or a ship "
        "that leaves warp this frame stays non-collidable for one extra frame")
    assert "warp_state.sync_flythrough(" in src


def test_mission_swap_clears_a_mid_warp_ship():
    # C-2: the design's "Leak safety" section requires that a mission swap
    # mid-warp leaves the ship at WES_NOT_WARPING. warp_state.reset() only
    # drops the registration WITHOUT touching the ship's own warp state —
    # it survived only by the coincidence that reset_sdk_globals() also
    # clears App.g_kSetManager._sets, making the ship (usually) unreachable.
    # Any path that keeps a reference to the ship across a swap (as this
    # test itself does) re-opens the leak. Drive the REAL swap teardown
    # (HostController._drain_pending_swap) and assert on the ACTUAL mid-warp
    # ship, not a freshly constructed stand-in.
    s = ShipClass()
    s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Engines"))
    warp_state.begin_flythrough(s)
    warp_state.set_state(s, WarpEngineSubsystem.WES_WARPING)

    import engine.host_loop as hl
    assert "warp_state.end_flythrough()" in inspect.getsource(hl)

    class _StubLoader:
        def load(self, name):
            return None

    hc = hl.HostController()
    hc.loader = _StubLoader()
    hc.pending_swap = "SomeMission"
    hc._drain_pending_swap()

    assert warp_state.get_state(s) == WarpEngineSubsystem.WES_NOT_WARPING
    assert _h.warp_flythrough_ship() is None
    # A fresh ship in the new mission is collidable.
    from tests.helpers.collision_twins import collisions_enabled
    fresh = ShipClass()
    fresh.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Engines"))
    assert collisions_enabled(fresh) is True


def test_sync_flythrough_releases_the_ship_when_the_animator_stops():
    from tests.helpers.collision_twins import collisions_enabled
    s = ShipClass()
    s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Engines"))
    warp_state.begin_flythrough(s)
    warp_state.set_state(s, WarpEngineSubsystem.WES_DEWARP_ENDING)
    assert collisions_enabled(s) is False

    warp_state.sync_flythrough(False)       # what the host loop calls each frame
    assert collisions_enabled(s) is True
