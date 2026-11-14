import sys
import types
import pytest
from engine.appc.events import TGEvent_Create, TGEventHandlerObject, TGEventManager
from engine.appc.timers import TGTimer, TGTimer_Create, TGTimerManager

TICK = 1.0 / 60.0  # 60 Hz game tick
ET_TEST = 8001


def _make_stack():
    """Return (event_manager, timer_manager, destination, event)."""
    em = TGEventManager()
    tm = TGTimerManager(em)
    dest = TGEventHandlerObject()
    ev = TGEvent_Create()
    ev.SetEventType(ET_TEST)
    ev.SetDestination(dest)
    return em, tm, dest, ev


def test_one_shot_fires_after_start():
    called = []
    mod = types.ModuleType("_tt1")
    mod.cb = lambda obj, ev: called.append(True)
    sys.modules["_tt1"] = mod

    em, tm, dest, ev = _make_stack()
    dest.AddPythonFuncHandlerForInstance(ET_TEST, "_tt1.cb")

    timer = TGTimer_Create()
    timer.SetTimerStart(3 * TICK)
    timer.SetDelay(0.0)
    timer.SetDuration(-1.0)
    timer.SetEvent(ev)
    tm.AddTimer(timer)

    # Tick twice — not yet
    tm.tick(TICK)
    tm.tick(TICK)
    assert called == []

    # Third tick crosses the 3-tick threshold
    tm.tick(TICK)
    assert called == [True]

    # One-shot: does not fire again
    tm.tick(TICK)
    tm.tick(TICK)
    assert len(called) == 1


def test_repeat_fires_multiple_times():
    called = []
    mod = types.ModuleType("_tt2")
    mod.cb = lambda obj, ev: called.append(True)
    sys.modules["_tt2"] = mod

    em, tm, dest, ev = _make_stack()
    dest.AddPythonFuncHandlerForInstance(ET_TEST, "_tt2.cb")

    timer = TGTimer_Create()
    timer.SetTimerStart(TICK)
    timer.SetDelay(TICK)
    timer.SetDuration(-1.0)
    timer.SetEvent(ev)
    tm.AddTimer(timer)

    for _ in range(5):
        tm.tick(TICK)

    assert len(called) == 5


def test_duration_stops_timer():
    called = []
    mod = types.ModuleType("_tt3")
    mod.cb = lambda obj, ev: called.append(True)
    sys.modules["_tt3"] = mod

    em, tm, dest, ev = _make_stack()
    dest.AddPythonFuncHandlerForInstance(ET_TEST, "_tt3.cb")

    timer = TGTimer_Create()
    timer.SetTimerStart(TICK)
    timer.SetDelay(TICK)
    timer.SetDuration(3 * TICK)  # stop after 3 ticks total elapsed
    timer.SetEvent(ev)
    tm.AddTimer(timer)

    for _ in range(10):
        tm.tick(TICK)

    assert len(called) == 3


def test_timer_manager_tracks_absolute_time():
    em = TGEventManager()
    tm = TGTimerManager(em)
    assert tm.get_time() == 0.0
    tm.tick(TICK)
    assert abs(tm.get_time() - TICK) < 1e-9
    tm.tick(TICK)
    assert abs(tm.get_time() - 2 * TICK) < 1e-9


def test_remove_timer_accepts_an_obj_id_int():
    """Real Appc's TGTimerManager::RemoveTimer takes the timer's object ID.
    Conditions/ConditionTimer.py:73 -- the only SDK call site -- calls
    App.g_kTimerManager.RemoveTimer(self.pTimer.GetObjID()), an int, not a
    TGTimer instance."""
    called = []
    mod = types.ModuleType("_tt5")
    mod.cb = lambda obj, ev: called.append(True)
    sys.modules["_tt5"] = mod

    em, tm, dest, ev = _make_stack()
    dest.AddPythonFuncHandlerForInstance(ET_TEST, "_tt5.cb")

    timer = TGTimer_Create()
    timer.SetTimerStart(TICK)
    timer.SetDelay(TICK)
    timer.SetDuration(-1.0)
    timer.SetEvent(ev)
    tm.AddTimer(timer)

    tm.RemoveTimer(timer.GetObjID())  # int, not the TGTimer object

    tm.tick(TICK)
    tm.tick(TICK)
    assert called == []  # removed before it ever fired


def test_delete_timer_stops_firing():
    called = []
    mod = types.ModuleType("_tt4")
    mod.cb = lambda obj, ev: called.append(True)
    sys.modules["_tt4"] = mod

    em, tm, dest, ev = _make_stack()
    dest.AddPythonFuncHandlerForInstance(ET_TEST, "_tt4.cb")

    timer = TGTimer_Create()
    timer.SetTimerStart(TICK)
    timer.SetDelay(TICK)
    timer.SetDuration(-1.0)
    timer.SetEvent(ev)
    tm.AddTimer(timer)

    tm.tick(TICK)  # fires once
    tm.tick(TICK)  # fires twice
    assert len(called) == 2

    tm.DeleteTimer(timer.GetObjID())

    tm.tick(TICK)
    tm.tick(TICK)
    assert len(called) == 2  # no more fires


# ── A timer deleted by cyclic GC while a pass walks the timers ──────────────

class _GCDeleter:
    """While armed, every cyclic-GC start deletes the next victim timer
    through `delete(obj_id)`, as the SDK's ConditionTimer.__del__ does
    (DeleteTimer) when the collector frees one mid-pass. The GC threshold
    is 1, so a collection runs inside any walk of the timer dict that
    allocates. `seq` orders deletions against `fire`s.

    The walks only allocate GC-tracked objects (2-tuples of a dict's items)
    once CPython's 2-tuple free list (at most 2000) is used up, so the
    tests below hold more timers than that."""

    def __init__(self, victims, delete):
        import gc
        import itertools
        self._gc = gc
        self.seq = itertools.count()
        self.victims = list(victims)
        self.deleted = {}            # obj_id -> seq of its deletion
        self.fired = {}              # obj_id -> seq of its first fire
        self.reached = {}            # obj_id -> seq the walk advanced it
        self._delete = delete
        self.armed = False

    def fire(self, obj_id):
        self.fired.setdefault(obj_id, next(self.seq))

    def reach(self, obj_id):
        self.reached.setdefault(obj_id, next(self.seq))

    def __call__(self, phase, info):
        if phase == "start" and self.armed and self.victims:
            obj_id = self.victims.pop(0)
            self.deleted[obj_id] = next(self.seq)
            self._delete(obj_id)

    def __enter__(self):
        self._threshold = self._gc.get_threshold()
        self._gc.callbacks.append(self)
        self._gc.set_threshold(1)
        self.armed = True
        return self

    def __exit__(self, *exc):
        self.armed = False
        self._gc.set_threshold(*self._threshold)
        self._gc.callbacks.remove(self)


_MANY = 2500     # past the 2-tuple free list (_GCDeleter)


def _due_timers(tm, n):
    """`n` one-shot timers due on the next tick, each with its own event,
    each telling `reach(obj_id)` when a walk advances it: {event id: timer
    obj id} and the timer ids in insertion order."""
    by_event, ids = {}, []
    reach = []
    for _ in range(n):
        ev = TGEvent_Create()
        ev.SetEventType(ET_TEST)
        t = TGTimer_Create()
        t.SetTimerStart(TICK)
        t.SetDelay(0.0)
        t.SetEvent(ev)
        tm.AddTimer(t)
        obj_id = t.GetObjID()

        def advance(abs_time, obj_id=obj_id, real=t._advance):
            reach[0](obj_id)
            real(abs_time)
        t._advance = advance
        by_event[id(ev)] = obj_id
        ids.append(obj_id)
    return by_event, ids, reach


def test_a_timer_deleted_by_gc_mid_tick_does_not_break_the_tick():
    """SDK ConditionTimer.__del__ calls DeleteTimer, and cyclic GC can run
    it while TGTimerManager.tick walks its timers: copying them with
    `list(self._timers.items())` raised "dictionary changed size during
    iteration" and broke the tick. The tick walks a C-level copy and skips
    a timer deleted before it is reached; the rest fire."""
    em, tm, _dest, _ev = _make_stack()
    by_event, ids, reach = _due_timers(tm, _MANY)
    victims = ids[1::4]
    deleter = _GCDeleter(victims, tm.DeleteTimer)
    reach.append(deleter.reach)
    em.AddEvent = lambda ev: deleter.fire(by_event[id(ev)])
    with deleter:
        tm.tick(TICK)
    assert deleter.deleted, "no collection ran during the tick"
    never = float("inf")
    for obj_id in ids:
        if obj_id not in deleter.deleted:
            assert obj_id in deleter.fired, obj_id      # the rest fire
        # A timer deleted before the walk reached it is skipped (one the
        # collector deletes while it is being advanced has been reached).
        if obj_id in deleter.reached:
            assert deleter.reached[obj_id] < deleter.deleted.get(
                obj_id, never), obj_id
    assert any(deleter.deleted[v] < deleter.reached.get(v, never)
               for v in deleter.deleted), "no deletion ahead of the walk"
    assert tm._timers == {}                             # one-shots: all gone


def test_a_timer_deleted_by_gc_mid_reset_does_not_break_the_reset():
    """host_loop._reset_timers(keep) walks the managers' timers the same
    way: a timer the collector deletes mid-walk neither breaks it (the dict
    changing size) nor raises KeyError when it is reached."""
    import App
    from engine.host_loop import _reset_timers
    tm = App.g_kTimerManager
    tm._timers.clear()
    App.g_kRealtimeTimerManager._timers.clear()
    keep_dest = TGEventHandlerObject()
    kept, dropped = [], []
    for i in range(_MANY):
        ev = TGEvent_Create()
        ev.SetEventType(ET_TEST)
        if i % 2:
            ev.SetDestination(keep_dest)
        t = TGTimer_Create()
        t.SetTimerStart(TICK)
        t.SetEvent(ev)
        tm.AddTimer(t)
        (kept if i % 2 else dropped).append(t.GetObjID())
    victims = (kept + dropped)[::5]
    deleter = _GCDeleter(victims, tm.DeleteTimer)
    with deleter:
        _reset_timers(keep={id(keep_dest)})
    assert deleter.deleted, "no collection ran during the reset"
    assert set(tm._timers) == set(kept) - set(deleter.deleted)
