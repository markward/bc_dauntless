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


def test_the_drains_push_no_native_context():
    """Controller ruling (8d.2 review I-1): the Python drains these replace
    were never Stage 4 exit DRIVERS, so what they enter must stay attributed
    as before; "delivery" is the timers' and processes' (8a, 8b) only."""
    seen = []

    class _Ship:
        def SetAlertLevel(self, level):
            seen.append(("alert", _h.native_context()))

    class _Mgr:
        def AddEvent(self, evt):
            seen.append(("cond", _h.native_context()))
            raise RuntimeError("logged")

    from engine.appc import ai
    from engine.appc.objects import ObjectGroup
    logged = []
    real_log = ai._log_condition_event_failure
    _h.tickq_install(lambda g: seen.append(("group", _h.native_context())),
                     lambda e: logged.append(_h.native_context()))
    real_mgr = App.g_kEventManager
    try:
        App.g_kEventManager = _Mgr()
        _h.tickq_post_alert(_Ship(), 2)
        _h.tickq_post_group(App.ObjectGroup())
        _h.tickq_post_condition(App.TGEvent_Create())
        _h.tickq_drain()
        _h.tickq_post_condition(App.TGEvent_Create())
        _h.tickq_drain_conditions()
    finally:
        App.g_kEventManager = real_mgr
        _h.tickq_install(ObjectGroup._post_changed, real_log)
    assert seen == [("alert", None), ("group", None), ("cond", None),
                    ("cond", None)]
    assert logged == [None, None]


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
