"""MissionSession + reset_sdk_globals — backend for in-process mission swaps."""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).parent.parent.parent


def test_reset_sdk_globals_clears_state(monkeypatch):
    """After reset, SDK-mutable globals are cleared/reset to engine defaults.

    reset_sdk_globals() clears all broadcast handlers and then immediately
    re-registers the engine's own keyboard-dispatch handler, so after reset
    exactly one broadcast entry exists (ET_KEYBOARD_EVENT → keyboard binding).
    _next_event_type_id is NOT reset: the counter counts up for the whole
    process, so a number an SDK module took at import is never issued again
    (SDK lifetime fixes, 2026-11-17).
    """
    sys.path.insert(0, str(PROJECT_ROOT))
    from tools import mission_harness
    mission_harness.setup_sdk()

    import App
    from engine.appc.events import ET_KEYBOARD_EVENT
    from engine.appc.placement import _waypoint_registry
    from engine.host_loop import reset_sdk_globals

    # The managers' _timers are read views of native tables (Stage 8a):
    # a timer goes in through AddTimer.
    App.g_kTimerManager.AddTimer(App.TGTimer_Create())
    App.g_kRealtimeTimerManager.AddTimer(App.TGTimer_Create())
    # An int type: a non-int key would be recorded as an undefined type.
    App.g_kEventManager.AddBroadcastPythonFuncHandler(987654, object(), "m.f")
    # A real set: DeleteAllSets releases each deleted set's objects.
    App.g_kSetManager._sets["s"] = App.SetClass_Create()
    _waypoint_registry["w"] = object()
    # monkeypatch: put back after, or a later test is handed a number an
    # imported module holds (the counter is never reset between tests).
    monkeypatch.setattr(App, "_next_event_type_id", 999)

    reset_sdk_globals()

    assert App.g_kTimerManager._time == 0.0
    assert App.g_kTimerManager._timers == {}
    assert App.g_kRealtimeTimerManager._time == 0.0
    assert App.g_kRealtimeTimerManager._timers == {}
    # SDK-owned handlers are cleared; the engine re-registers one entry.
    assert list(App.g_kEventManager.GetBroadcastHandlers()) == [ET_KEYBOARD_EVENT]
    assert App.g_kSetManager._sets == {}
    assert _waypoint_registry == {}
    # Never reset: SDK modules keep the numbers they took at import.
    assert App._next_event_type_id == 999


def test_mission_session_teardown_drops_instances():
    """teardown destroys every renderer instance the session created, and
    empties the planet-atmosphere live registry (planet-atmosphere spec
    §4) -- a torn-down planet's live bookkeeping must not survive it."""
    from engine.host_loop import MissionSession
    from engine.planets import atmosphere as atmo

    destroyed: list[int] = []

    class FakeRenderer:
        def destroy_instance(self, iid):
            destroyed.append(iid)

    atmo.record_live(21, "planetA", "S", "N", "x.nif")
    sess = MissionSession(mission_name="x",
                          ship_instances={"shipA": 11, "shipB": 12},
                          planet_instances={"planetA": 21},
                          player=None)
    sess.teardown(FakeRenderer())
    assert sorted(destroyed) == [11, 12, 21]
    assert sess.ship_instances == {}
    assert sess.planet_instances == {}
    assert atmo.live() == ()


def test_host_controller_swap_is_deferred():
    """swap_mission() must NOT load synchronously — it sets pending_swap."""
    from engine.host_loop import HostController

    h = HostController()
    h.swap_mission("Some.Mission.Name")
    assert h.pending_swap == "Some.Mission.Name"


def test_host_controller_drain_clears_pending():
    """_drain_pending_swap loads then clears the latch."""
    from engine.host_loop import HostController, MissionSession

    loaded: list[str] = []

    class StubLoader:
        def load(self, name):
            loaded.append(name)
            return MissionSession(mission_name=name)

    class FakeRenderer:
        def destroy_instance(self, iid): pass

    h = HostController()
    h.renderer = FakeRenderer()
    h.loader = StubLoader()
    h.session = MissionSession(mission_name="prev")
    h.swap_mission("Next.Mission")
    h._drain_pending_swap()
    assert loaded == ["Next.Mission"]
    assert h.pending_swap is None
    assert h.session is not None
    assert h.session.mission_name == "Next.Mission"
