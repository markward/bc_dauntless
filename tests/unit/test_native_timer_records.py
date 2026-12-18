"""The native timer records and the manager's table (native App layer Stage 8,
Task 8a.3; spec docs/superpowers/specs/2026-11-18-native-app-stage8-timers-
timeslice-proximity-design.md §3.1).

A TGTimer's numbers live in a non-GC ``TimerRecord`` in its ``__dict__``; its
event stays a plain attribute, so the collector still sees the cycles an SDK
condition makes through it. A manager's timers live in a GC-tracked
``TimerTable``; ``_timers`` is a live read view of it whose ``clear()`` clears
the table. The behaviour against the frozen oracle is the differential's
(tests/unit/test_timer_differential.py); here, the surface and the lifetimes.
"""
from __future__ import annotations

import copy
import gc
import pickle
import weakref

import pytest

import _dauntless_host as _h
from engine.appc import c_getters
from engine.appc.events import TGEvent_Create, TGEventManager, \
    TGPythonInstanceWrapper
from engine.appc.timers import TGTimer, TGTimer_Create, TGTimerManager
from tests.helpers import event_posts

ET_TEST = 8101


def _manager():
    return TGTimerManager(TGEventManager())


def _timer(start=1.0, delay=-1.0, duration=-1.0):
    t = TGTimer_Create()
    t.SetTimerStart(start)
    t.SetDelay(delay)
    t.SetDuration(duration)
    return t


# -- the record ---------------------------------------------------------------

def test_the_numbers_are_a_non_gc_record():
    t = TGTimer_Create()
    rec = t.__dict__["_trec"]
    assert type(rec) is type(_h.timer_record())
    assert not gc.is_tracked(rec)
    assert "_start" not in t.__dict__ and "_done" not in t.__dict__
    assert t.__dict__["_event"] is None          # the event stays Python


def test_the_setters_coerce_with_float_and_the_getters_return_floats():
    t = TGTimer_Create()
    assert (t.GetTimerStart(), t.GetDelay(), t.GetDuration()) == \
        (0.0, -1.0, -1.0)                        # TGTimer.__init__'s defaults
    t.SetTimerStart(3)
    t.SetDelay(True)
    t.SetDuration(7)
    for got, want in ((t.GetTimerStart(), 3.0), (t.GetDelay(), 1.0),
                      (t.GetDuration(), 7.0)):
        assert type(got) is float and got == want
    assert t._start == 3.0 and t._next_fire == 3.0   # SetTimerStart sets both
    assert t._delay == 1.0 and t._duration == 7.0 and t._done is False
    with pytest.raises(TypeError):
        t.SetDelay(object())
    with pytest.raises(TypeError):
        t.SetTimerStart(None)


def test_every_number_in_takes_a_real_number_and_nothing_else():
    """One coercion for every number a timer or a manager takes (8a.3 review
    M2): the setters, the ``_time`` setter and ``tick(delta)`` accept what
    has ``__float__`` or ``__index__`` and raise TypeError for anything else
    -- a str or bytes included, numeric or not (no parsing). Our design: the
    SDK passes numbers only."""
    import decimal
    import fractions

    class Indexed:
        def __index__(self):
            return 4

    t = TGTimer_Create()
    mgr = _manager()
    takers = (t.SetTimerStart, t.SetDelay, t.SetDuration, mgr.tick,
              lambda v: setattr(mgr, "_time", v))
    for take in takers:
        for bad in ("1.5", "abc", b"2", bytearray(b"2"), None, object(), []):
            with pytest.raises(TypeError):
                take(bad)
        for good, want in ((decimal.Decimal("0.5"), 0.5),
                           (fractions.Fraction(1, 4), 0.25),
                           (Indexed(), 4.0), (True, 1.0)):
            take(good)
    assert (t.GetTimerStart(), t.GetDelay(), t.GetDuration()) == \
        (1.0, 1.0, 1.0)
    assert mgr.get_time() == 1.0                 # the last write: _time = True


def test_the_sdk_methods_are_c_method_descriptors():
    for cls, names in ((TGTimer, ("SetTimerStart", "GetTimerStart",
                                  "SetDelay", "GetDelay", "SetDuration",
                                  "GetDuration")),
                       (TGTimerManager, ("AddTimer", "RemoveTimer",
                                         "DeleteTimer", "tick", "get_time"))):
        for name in names:
            assert type(vars(cls)[name]).__name__ == "method_descriptor", name
    for name in ("_advance", "_fire_pending"):
        assert not hasattr(TGTimer, name), name


def test_get_time_is_the_fixed_getter():
    assert (TGTimerManager, "get_time", "fixed:TGTimerManager.get_time") \
        in c_getters.INSTALLED
    assert not any(cls is TGTimerManager and reads == "_time"
                   for cls, _m, reads in c_getters.INSTALLED)


def test_copy_and_pickle_raise():
    t = _timer()
    for fn in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            fn(t)
    with pytest.raises(TypeError):
        pickle.dumps(t.__dict__["_trec"])


# -- the manager --------------------------------------------------------------

def test_add_timer_needs_a_timer_record():
    mgr = _manager()
    with pytest.raises(TypeError):
        mgr.AddTimer(object())
    t = _timer()
    del t.__dict__["_trec"]
    with pytest.raises(TypeError):
        mgr.AddTimer(t)
    assert len(mgr._timers) == 0


def test_time_is_a_property_over_the_table():
    mgr = _manager()
    assert mgr._time == 0.0 and mgr.get_time() == 0.0
    mgr.tick(0.25)
    assert mgr._time == 0.25 and mgr.get_time() == 0.25
    mgr._time = 2
    assert mgr.get_time() == 2.0 and type(mgr.get_time()) is float
    assert "_time" not in vars(mgr)


def test_delete_timer_keys_follow_dict_semantics():
    mgr = _manager()
    t = _timer()
    tid = mgr.AddTimer(t)
    mgr.DeleteTimer(None)                      # matches nothing
    mgr.DeleteTimer("x")
    mgr.DeleteTimer(tid + 0.5)
    assert tid in mgr._timers
    with pytest.raises(TypeError):
        mgr.DeleteTimer([])                    # unhashable
    assert tid in mgr._timers
    mgr.DeleteTimer(float(tid))                # a float equal to the id
    assert tid not in mgr._timers
    mgr.AddTimer(t)
    mgr.RemoveTimer(t)                         # the object: asked GetObjID
    assert tid not in mgr._timers
    mgr.AddTimer(t)
    mgr.RemoveTimer(tid)                       # the int
    assert tid not in mgr._timers


def test_the_timers_view_is_live_and_read_only_but_clear():
    mgr = _manager()
    view = mgr._timers
    a, b = _timer(), _timer()
    ia, ib = mgr.AddTimer(a), mgr.AddTimer(b)
    assert len(view) == 2 and list(view) == [ia, ib]
    assert view[ia] is a and view.get(ib) is b and view.get(-5) is None
    assert view.get(-5, "d") == "d"
    assert ia in view and -5 not in view
    assert view.keys() == [ia, ib] and view.values() == [a, b]
    assert view.items() == [(ia, a), (ib, b)]
    assert view == {ia: a, ib: b} and view != {}
    with pytest.raises(KeyError):
        view[-5]
    for mutate in (lambda: view.__setitem__(ia, a),
                   lambda: view.__delitem__(ia),
                   lambda: view.pop(ia), lambda: view.pop(ia, None),
                   lambda: view.popitem(), lambda: view.setdefault(ia, a),
                   lambda: view.update({})):
        with pytest.raises(TypeError):
            mutate()
    assert list(view) == [ia, ib]
    view.clear()
    assert len(mgr._timers) == 0 and view == {}
    a.SetTimerStart(0.0)
    fired = []
    a.SetEvent(TGEvent_Create())
    with event_posts.observing(lambda ev, _orig: fired.append(ev),
                               mgr._event_manager):
        mgr.tick(1.0)
    assert fired == []                         # cleared: nothing walks


# -- lifetimes ----------------------------------------------------------------

class _Condition:
    """An SDK condition's shape: it keeps its timer (pTimer) and the
    manager it added it to; its wrapper holds it strongly."""

    def __init__(self, timer, manager):
        self.pTimer = timer
        self.manager = manager


def test_a_timer_event_wrapper_condition_cycle_is_collected():
    """The leak guard: TGTimer -> event -> destination wrapper -> condition
    -> TGTimer, and condition -> manager -> table -> TGTimer, are cycles
    only the collector frees. A record that hid the event from it, or a table
    that did not traverse its timers, would keep all of it alive."""
    mgr = _manager()
    t = _timer(start=5.0)
    ev = TGEvent_Create()
    ev.SetEventType(ET_TEST)
    wrapper = TGPythonInstanceWrapper()
    cond = _Condition(t, mgr)
    wrapper.SetPyWrapper(cond)                 # strong: cond does not keep it
    ev.SetDestination(wrapper)
    t.SetEvent(ev)
    mgr.AddTimer(t)
    refs = [weakref.ref(o) for o in (t, ev, wrapper, cond, mgr)]
    del t, ev, wrapper, cond, mgr
    gc.collect()
    assert [r() is None for r in refs] == [True] * 5


def test_a_table_drops_its_timers_with_its_manager():
    mgr = _manager()
    t = _timer(start=5.0)
    mgr.AddTimer(t)
    ref = weakref.ref(t)
    del t
    assert ref() is not None                   # the table holds it
    del mgr
    assert ref() is None                       # refcount: no collection
