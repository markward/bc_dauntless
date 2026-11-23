"""The TEST-ONLY AddEvent post observer (Ruling OVR-5, OVR-1 slice 2b):
``_dauntless_host.event_set_post_observer`` and its helper
tests/helpers/event_posts.py, the seam recorders observe posts through.
"""
import pytest

import App
import _dauntless_host as _h
from tests.helpers import event_posts


def _event(et=App.ET_AI_DONE):
    evt = App.TGEvent_Create()
    evt.SetEventType(et)
    return evt


def test_the_observer_wraps_every_post_before_dispatch():
    """observer(manager, event, body) runs in place of the post; body runs
    it. The observer is cleared with None and refuses a non-callable."""
    seen = []

    def observer(em, evt, body):
        seen.append(("before", em, evt))
        r = body(em, evt)
        seen.append(("after", evt))
        return r
    evt = _event()
    _h.event_set_post_observer(observer)
    try:
        App.g_kEventManager.AddEvent(evt)
    finally:
        _h.event_set_post_observer(None)
    assert seen == [("before", App.g_kEventManager, evt), ("after", evt)]
    App.g_kEventManager.AddEvent(_event())
    assert len(seen) == 2
    with pytest.raises(TypeError):
        _h.event_set_post_observer(1)


def test_spies_stack_newest_outermost_and_go_with_their_monkeypatch(
        monkeypatch):
    order = []

    def older(evt, _orig):
        order.append("older")
        return _orig(evt)

    def newer(evt, _orig):
        order.append("newer")
        return _orig(evt)
    with pytest.MonkeyPatch.context() as mp:
        event_posts.observe(mp, older)
        event_posts.observe(mp, newer)
        App.g_kEventManager.AddEvent(_event())
        assert order == ["newer", "older"]
    assert event_posts._SPIES == ()
    App.g_kEventManager.AddEvent(_event())
    assert order == ["newer", "older"]


def test_a_spy_that_does_not_go_on_suppresses_the_post(monkeypatch):
    """A spy may intercept (the tick-queue and timer harnesses do): without
    ``_orig`` the event is not dispatched."""
    import sys
    import types
    delivered = []
    mod = types.ModuleType("_ovr5_post_handler")
    mod.on = lambda obj, evt: delivered.append(evt)
    monkeypatch.setitem(sys.modules, "_ovr5_post_handler", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_AI_DONE, None, "_ovr5_post_handler.on")
    try:
        with pytest.MonkeyPatch.context() as mp:
            event_posts.observe(mp, lambda evt, _orig: None)
            App.g_kEventManager.AddEvent(_event())
            assert delivered == []
        evt = _event()
        App.g_kEventManager.AddEvent(evt)
        assert delivered == [evt]
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_AI_DONE, None, "_ovr5_post_handler.on")


def test_a_spy_sees_only_its_own_manager():
    other = App.TGEventManager()
    seen = []
    with event_posts.observing(lambda evt, _orig: (seen.append(evt),
                                                   _orig(evt))[1]):
        other.AddEvent(_event())
        evt = _event()
        App.g_kEventManager.AddEvent(evt)
    assert seen == [evt]


def test_intercept_runs_in_place_of_the_post_for_its_monkeypatch(monkeypatch):
    """``intercept(mp, fn)``: the instance patch ``AddEvent = fn`` on the
    observer, for every post (native or Python): fn(evt) runs, the event is
    not dispatched, and fn's result is the post's."""
    import sys
    import types
    delivered = []
    mod = types.ModuleType("_ovr5_intercept_handler")
    mod.on = lambda obj, evt: delivered.append(evt)
    monkeypatch.setitem(sys.modules, "_ovr5_intercept_handler", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_AI_DONE, None, "_ovr5_intercept_handler.on")
    try:
        captured = []
        with pytest.MonkeyPatch.context() as mp:
            event_posts.intercept(mp, lambda evt: (captured.append(evt), 7)[1])
            evt = _event()
            assert App.g_kEventManager.AddEvent(evt) == 7
            assert captured == [evt] and delivered == []
        assert event_posts._SPIES == ()
        App.g_kEventManager.AddEvent(_event())
        assert len(captured) == 1 and len(delivered) == 1
    finally:
        App.g_kEventManager.RemoveBroadcastHandler(
            App.ET_AI_DONE, None, "_ovr5_intercept_handler.on")
