"""A fired TGTimer nothing else holds leaves the id registry; a pending one
stays findable by id.

TGTimer was a strong registry entry: the manager drops a timer once it has
fired, but nothing unregistered it, so every ConditionTimer, sequence step
timer and HelmMenuHandlers.ShipIdentified timer stayed alive for the session.
It is held weakly now, like TGEvent.
"""
from tests.helpers import obj_ids  # noqa: E402
import gc

from engine.appc.events import TGEventManager
from engine.appc.timers import TGTimer, TGTimerManager
from engine.core import ids


def _manager():
    return TGTimerManager(TGEventManager())


def _one_shot(at):
    t = TGTimer()
    t.SetTimerStart(at)
    t.SetDelay(-1.0)
    return t


def test_a_fired_timer_with_no_other_holder_is_freed():
    mgr = _manager()
    t = _one_shot(1.0)
    tid = mgr.AddTimer(t)
    del t
    assert not obj_ids.is_strong(tid)           # never a strong entry
    assert ids.get_object_by_id(tid) is not None
    mgr.tick(2.0)                             # fires, manager drops it
    gc.collect()
    assert not obj_ids.is_weak(tid)
    assert ids.get_object_by_id(tid) is None


def test_a_pending_timer_stays_findable_by_id():
    mgr = _manager()
    t = _one_shot(10.0)
    tid = mgr.AddTimer(t)
    del t
    mgr.tick(1.0)
    gc.collect()
    found = ids.get_object_by_id(tid)
    assert found is not None and found.GetObjID() == tid
    mgr.DeleteTimer(tid)
    del found
    gc.collect()
    assert ids.get_object_by_id(tid) is None


def test_a_held_fired_timer_stays_findable():
    """ConditionTimer keeps its own pTimer: while something holds the
    timer it is still found by id."""
    mgr = _manager()
    t = _one_shot(1.0)
    tid = mgr.AddTimer(t)
    mgr.tick(2.0)
    gc.collect()
    assert ids.get_object_by_id(tid) is t
