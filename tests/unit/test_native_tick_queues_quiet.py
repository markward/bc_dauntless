"""The native tick queues' own surface (native App layer Stage 8d, Task 2;
spec 2026-11-18 §3.4): native/src/host/tick_queues.cc.

The behaviour (drain orders, exception rules, lifetimes, clears) is the
differential's (tests/unit/test_tick_queue_differential.py). Here: with all
three queues empty a drain runs no Python at all; the drains push no native
context; the snapshot and clear kinds; the post-side dedupe (groups by
identity, conditions not at all)."""
import sys

import pytest

import App
import _dauntless_host as _h
from tests.helpers import event_posts

KINDS = ("alerts", "groups", "conditions")


def _python_frames(fn):
    """The Python functions entered while fn() runs (sys.setprofile sees
    every Python frame; a C call is a 'c_call', not counted)."""
    entered = []

    def prof(frame, event, _arg):
        if event == "call":
            entered.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return entered


@pytest.fixture(autouse=True)
def _empty_queues():
    for kind in KINDS:
        _h.tickq_clear(kind)
    yield
    for kind in KINDS:
        _h.tickq_clear(kind)


def test_empty_queues_drain_without_entering_python():
    assert [_h.tickq_snapshot(k) for k in KINDS] == [[], [], []]
    assert _python_frames(_h.tickq_drain) == []
    assert _python_frames(_h.tickq_drain_conditions) == []


def test_a_queued_group_does_enter_python():
    """The probe above can see a drain's Python: a queued group's delivery
    (the C body object_group_post_changed since C runtime phase 2 Task 8)
    posts through the SDK-facing event creation, which is Python."""
    group = App.ObjectGroup()
    _h.tickq_post_group(group)
    assert "TGEvent_Create" in _python_frames(_h.tickq_drain)
    assert _h.tickq_snapshot("groups") == []


def test_the_drains_push_no_native_context(monkeypatch):
    """Controller ruling (8d.2 review I-1): the Python drains these replace
    were never Stage 4 exit DRIVERS, so what they enter must stay attributed
    as before; "delivery" is the timers' and processes' (8a, 8b) only. The
    group drain's body is the C object_group_post_changed, called directly
    (checkpoint A sweep A8c-3, H15): its ET_OBJECT_GROUP_CHANGED post is
    what the post observer sees."""
    seen = []

    class _Ship:
        def SetAlertLevel(self, level):
            seen.append(("alert", _h.native_context()))

    def cond_post(evt):
        seen.append(("cond", _h.native_context()))
        raise RuntimeError("logged")

    def spy(evt, orig):
        if evt.GetEventType() == App.ET_OBJECT_GROUP_CHANGED:
            seen.append(("group", _h.native_context()))
        return orig(evt)

    from engine.appc import ai
    logged = []
    real_log = ai._log_condition_event_failure
    _h.tickq_install(lambda e: logged.append(_h.native_context()))
    real_mgr = App.g_kEventManager
    try:
        event_posts.observe(monkeypatch, spy)
        group = App.ObjectGroup()
        _h.tickq_post_alert(_Ship(), 2)
        _h.tickq_post_group(group)
        _h.tickq_drain()
        # a real manager, its posts recorded in place (CPA-80, T20 slice
        # 20-Z2: native code posts to an App event manager only)
        App.g_kEventManager = event_posts.recording_manager(
            monkeypatch, cond_post)
        _h.tickq_post_condition(App.TGEvent_Create())
        _h.tickq_drain()
        _h.tickq_post_condition(App.TGEvent_Create())
        _h.tickq_drain_conditions()
    finally:
        App.g_kEventManager = real_mgr
        _h.tickq_install(real_log)
    assert seen == [("alert", None), ("group", None), ("cond", None),
                    ("cond", None)]
    assert logged == [None, None]


def test_the_condition_drains_failure_log_is_the_c_log(monkeypatch):
    """Hygiene T5-31 (H4 A10): an Exception from a queued condition event's
    AddEvent is logged by the C swallow log (dev_log.h) with no Python frame
    entered: the installed callout is a C partial over it, never a Python
    wrapper. As every native swallow (Ruling OVR-1 slice 4f), the swallow
    observer sees it and a patch of dev_mode.log_swallowed does not."""
    from engine import dev_mode
    from tests.helpers import swallow_observer
    patched, seen = [], []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda what, e: patched.append(what))
    swallow_observer.intercept(
        monkeypatch, lambda what, e: seen.append((what, str(e))))
    real_mgr = App.g_kEventManager

    def post(evt):
        raise RuntimeError("planted")
    App.g_kEventManager = event_posts.recording_manager(monkeypatch, post)
    try:
        _h.tickq_post_condition(App.TGEvent_Create())
        entered = _python_frames(_h.tickq_drain_conditions)
    finally:
        App.g_kEventManager = real_mgr
    assert seen == [("AI add activation event", "planted")]
    assert patched == []
    assert "_log_condition_event_failure" not in entered, entered
    assert _h.tickq_snapshot("conditions") == []


def test_the_group_drain_calls_the_c_body_not_a_python_name(monkeypatch):
    """H15 (checkpoint A sweep A8c-3, Ruling OVR-1 option A): the drain
    posts each group's ET_OBJECT_GROUP_CHANGED through the C body; a patch
    of `_dauntless_host.object_group_post_changed` is not called."""
    patched = []
    monkeypatch.setattr(_h, "object_group_post_changed", patched.append)
    posted = []

    def spy(evt, orig):
        if evt.GetEventType() == App.ET_OBJECT_GROUP_CHANGED:
            posted.append(evt.GetDestination())
        return orig(evt)
    event_posts.observe(monkeypatch, spy)
    a, b = App.ObjectGroup(), App.ObjectGroup()
    _h.tickq_post_group(a)
    _h.tickq_post_group(b)
    _h.tickq_drain()
    assert len(posted) == 2 and posted[0] is a and posted[1] is b
    assert patched == []
    assert _h.tickq_snapshot("groups") == []


def test_snapshot_is_a_copy_and_clear_is_per_kind():
    class _Ship:
        def SetAlertLevel(self, level):
            pass
    ship, group, evt = _Ship(), App.ObjectGroup(), App.TGEvent_Create()
    _h.tickq_post_alert(ship, 1)
    _h.tickq_post_group(group)
    _h.tickq_post_condition(evt)
    snap = _h.tickq_snapshot("alerts")
    assert snap == [(ship, 1)]
    snap.clear()
    assert _h.tickq_snapshot("alerts") == [(ship, 1)]
    _h.tickq_clear("alerts")
    assert _h.tickq_snapshot("alerts") == []
    assert _h.tickq_snapshot("groups") == [group]
    assert _h.tickq_snapshot("conditions") == [evt]


def test_groups_dedupe_by_identity_conditions_do_not():
    a, b = App.ObjectGroup(), App.ObjectGroup()
    evt = App.TGEvent_Create()
    for g in (a, b, a, b, a):
        _h.tickq_post_group(g)
    _h.tickq_post_condition(evt)
    _h.tickq_post_condition(evt)
    groups = _h.tickq_snapshot("groups")
    assert len(groups) == 2 and groups[0] is a and groups[1] is b
    assert _h.tickq_snapshot("conditions") == [evt, evt]


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        _h.tickq_clear("alert")
    with pytest.raises(ValueError):
        _h.tickq_snapshot("everything")
