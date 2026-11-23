"""A mission swap drops the group changes and condition events queued for the
next tick boundary (the native tick queues' "groups" and "conditions",
native/src/host/tick_queues.cc).

Both queues are process state that outlives a mission: an edit or a
condition flip in the old mission's last tick would otherwise be posted into
the new mission at its first boundary, and the queue would keep the old
mission's groups and events alive. reset_mission_state is the one list the
swap and the per-test reset share, so the queues are cleared there."""
import App
import _dauntless_host as _h
from engine import host_loop
from engine.appc.objects import ObjectGroup
from tests.helpers import event_posts


def _queue_a_group_change():
    group = App.ObjectGroup()
    group.SetEventFlag(ObjectGroup.GROUP_CHANGED)
    group.AddName("Swap Test Ship")
    assert any(g is group for g in _h.tickq_snapshot("groups"))
    return group


def _queue_a_condition_event():
    creator = App.ConditionEventCreator()
    evt = App.TGEvent_Create()
    evt.SetEventType(App.Mission_GetNextEventType())
    creator.SetEvent(evt)
    cond = App.TGCondition()
    creator.AddCondition(cond)
    cond.SetStatus(1)
    assert any(e is evt for e in _h.tickq_snapshot("conditions"))
    return evt


def test_reset_mission_state_drops_a_queued_group_change():
    _queue_a_group_change()
    host_loop.reset_mission_state(None)
    assert _h.tickq_snapshot("groups") == []


def test_reset_mission_state_drops_a_queued_condition_event():
    _queue_a_condition_event()
    host_loop.reset_mission_state(None)
    assert _h.tickq_snapshot("conditions") == []


def test_nothing_queued_before_the_swap_is_posted_after_it(monkeypatch):
    group = _queue_a_group_change()
    evt = _queue_a_condition_event()
    host_loop.reset_mission_state(None)
    posted = []
    event_posts.intercept(monkeypatch, posted.append)
    _h.tickq_drain()
    assert not any(e is evt for e in posted)
    assert not any(e.GetDestination() is group for e in posted)
