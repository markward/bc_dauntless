"""The timer walk is C (native App layer Stage 8, Task 8a.3; spec docs/
superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-
design.md §3.0, §3.1).

A manager's ``tick`` over timers none of which is due enters no Python frame
at all; a due timer's ``AddEvent`` is the only Python it runs, and it runs
under the ``"delivery"`` native context (the label the Stage 4 exit probe
maps to its delivery DRIVER).
"""
from __future__ import annotations

import sys

import _dauntless_host as _h
from engine.appc.events import TGEvent_Create, TGEventManager
from engine.appc.timers import TGTimer_Create, TGTimerManager
from tests.helpers import event_posts

TICK = 1.0 / 60.0


def _manager_with(n, start):
    mgr = TGTimerManager(TGEventManager())
    timers = []
    for _ in range(n):
        t = TGTimer_Create()
        t.SetTimerStart(start)
        t.SetDelay(TICK)
        t.SetEvent(TGEvent_Create())
        mgr.AddTimer(t)
        timers.append(t)
    return mgr, timers


def _frames_during(fn, *args):
    """The Python frames entered while ``fn(*args)`` runs (a C callable:
    no frame of its own)."""
    calls = []

    def prof(frame, event, _arg):
        if event == "call":
            calls.append((frame.f_code.co_filename, frame.f_code.co_name))

    sys.setprofile(prof)
    try:
        fn(*args)
    finally:
        sys.setprofile(None)
    return calls


def test_a_tick_with_nothing_due_runs_no_python():
    mgr, _timers = _manager_with(300, start=100.0)
    assert _frames_during(mgr.tick, TICK) == []
    assert mgr.get_time() == TICK


def test_a_due_delivery_runs_under_the_delivery_label():
    mgr, timers = _manager_with(3, start=100.0)
    timers[1].SetTimerStart(0.0)                 # the only one due
    seen = []

    def add_event(ev, _orig):
        seen.append((ev, _h.native_context()))

    with event_posts.observing(add_event, mgr._event_manager):
        calls = _frames_during(mgr.tick, TICK)
    assert seen == [(timers[1].GetEvent(), "delivery")]
    # The post reaches the spy through the TEST-ONLY post observer (Ruling
    # OVR-5): its own frames are the test seam's, not the walk's.
    assert [name for f, name in calls
            if f != event_posts.__file__] == ["add_event"]
    assert _h.native_context() is None           # popped after the delivery


def test_the_label_is_popped_when_a_delivery_raises():
    mgr, timers = _manager_with(1, start=0.0)

    def add_event(_ev):
        raise RuntimeError("handler")

    with event_posts.observing(lambda ev, _orig: add_event(ev),
                               mgr._event_manager):
        try:
            mgr.tick(TICK)
        except RuntimeError:
            pass
        else:
            raise AssertionError("the handler's raise must propagate")
    assert _h.native_context() is None
