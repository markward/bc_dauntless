"""A freed condition's broadcast handlers go with it, whatever their type.

SDK classes keep their TGPythonInstanceWrapper on themselves
(`self.pEventHandler = wrapper; wrapper.SetPyWrapper(self)`), and the
wrapper holds such an owner weakly. Once the owner was freed its handler
entries could never run, but they were dropped only when their event type
was next dispatched or its list doubled past the prune floor. Types that
rarely fire (StartedOrbit, Entered/ExitedSet, Entered/ExitedNebula,
GroupChanged, ObjectDeleted) kept every dead wrapper: ~11 a Quick Battle,
from the previous battle's DynamicMusic and helm-orbit conditions.

Now (OUR design: BC drops handlers with their destination object, in C++
we cannot read) the owner's death is recorded and the next event posted
prunes the lists it was registered in. Recorded, not pruned in the weakref
callback: that can run mid-GC, inside code walking a handler list by index.
A list of more than _SWEEP_SMALL entries is pruned only once half of it is
dead, so one AI teardown costs amortised O(1) per death, never a scan of a
thousand-entry list per condition.
"""
import gc
import weakref

from engine.appc import events
from engine.appc.events import (
    TGEvent_Create, TGEventManager, TGPythonInstanceWrapper,
)

_RARE = 42          # a type nothing posts in these tests
_OTHER = 43


class _Owner:
    """The SDK idiom: the owner keeps its own wrapper."""

    def __init__(self, mgr, event_type=_RARE):
        self.pEventHandler = TGPythonInstanceWrapper()
        self.pEventHandler.SetPyWrapper(self)
        mgr.AddBroadcastPythonMethodHandler(
            event_type, self.pEventHandler, "Hit")

    def Hit(self, evt):
        pass


def _post(mgr, event_type=_OTHER):
    evt = TGEvent_Create()
    evt.SetEventType(event_type)
    mgr.AddEvent(evt)


def _wrappers(mgr, event_type=_RARE):
    return [h[0] for h in mgr.GetBroadcastMethodHandlers().get(event_type, [])]


def test_a_freed_owners_handler_is_dropped_by_the_next_event():
    mgr = TGEventManager()
    keep = _Owner(mgr)
    gone = _Owner(mgr)
    wrapper = weakref.ref(gone.pEventHandler)
    del gone
    gc.collect()
    _post(mgr)                  # any event: _RARE itself never fires
    assert _wrappers(mgr) == [keep.pEventHandler]
    gc.collect()
    assert wrapper() is None


def test_nothing_is_pruned_inside_the_weakref_callback():
    """The death is only recorded: a list walked by index (as
    RemoveBroadcastHandler does) must not shift under a collection."""
    mgr = TGEventManager()
    _Owner(mgr)                 # freed at once (refcount)
    gc.collect()
    assert len(mgr.GetBroadcastMethodHandlers()[_RARE]) == 1
    _post(mgr)
    assert mgr.GetBroadcastMethodHandlers()[_RARE] == []


def test_a_large_list_is_pruned_once_half_of_it_is_dead(monkeypatch):
    monkeypatch.setattr(events, "_SWEEP_SMALL", 4)
    mgr = TGEventManager()
    owners = [_Owner(mgr) for _ in range(10)]
    for _ in range(4):          # 4 of 10 dead: under half, kept for now
        owners.pop()
    gc.collect()
    _post(mgr)
    assert len(mgr.GetBroadcastMethodHandlers()[_RARE]) == 10
    owners.pop()                # 5 of 10: pruned
    gc.collect()
    _post(mgr)
    assert _wrappers(mgr) == [o.pEventHandler for o in owners]


def test_a_live_owners_handlers_are_never_dropped():
    mgr = TGEventManager()
    owners = [_Owner(mgr, et) for et in (_RARE, _OTHER)]
    _Owner(mgr)
    gc.collect()
    _post(mgr)
    assert _wrappers(mgr) == [owners[0].pEventHandler]
    assert _wrappers(mgr, _OTHER) == [owners[1].pEventHandler]
