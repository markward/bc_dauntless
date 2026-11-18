"""The frozen Python timer managers: a TEST ORACLE, not engine code.

Native App layer Stage 8, Task 8a.1 (spec docs/superpowers/specs/
2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md §2.2 and
§4). Two verbatim copies, as of 6e4659d1b:

* ``TGTimer``, ``TGTimer_Create`` and ``TGTimerManager``:
  engine/appc/timers.py:9-121 (everything but the imports and line 125's
  ``_c_getters.install(TGTimerManager)``);
* ``_reset_timers``: engine/host_loop.py:4609-4645.

Later Stage 8a tasks move the timer records, the manager table and the walk
into C++; this file keeps today's Python, and the differential
(tests/helpers/timer_diff.py) proves the live managers against it. A PORT
never edits a body here. A change to the timers' BEHAVIOUR changes this
oracle in the same commit (the rule tests/helpers/event_bus_oracle.py keeps).

Imports: nothing this oracle replaces. ``TGObject`` / ``hold_weakly``
(engine/core/ids.py) and ``TGEvent`` / ``TGEventManager``
(engine/appc/events.py, read only by annotations that are evaluated) stay
engine code through Stage 8.

NOT verbatim, and labelled where they stand:

* ``TGTimerManager.get_time``: today a C method descriptor installed over
  ``_time`` (engine/appc/c_getters.py:102); here the Python equivalent, so
  ``UtopiaModule.GetGameTime`` (a C global call to
  ``App.g_kTimerManager.get_time()``, looked up at call time) reads the
  oracle's clock while the oracle is installed;
* ``_stop_orphaned_actions``: a forwarder to engine/host_loop.py's, which
  ``_reset_timers`` calls and Stage 8 does not replace.
"""
import gc

from engine.appc.events import TGEvent, TGEventManager
from engine.core.ids import TGObject
from engine.core.ids import hold_weakly as _hold_weakly


def _stop_orphaned_actions(keep=None) -> None:
    """NOT verbatim: forwards to engine/host_loop.py's (not replaced)."""
    from engine.host_loop import _stop_orphaned_actions as stop
    stop(keep)


# -- engine/appc/timers.py:9-121, verbatim (6e4659d1b) ----------------------

class TGTimer(TGObject):
    def __init__(self):
        super().__init__()
        # Held weakly, like TGEvent: a pending timer is kept alive by its
        # manager's _timers dict, which also drops it once it has fired, so
        # a fired timer nothing else holds is freed and leaves the registry.
        # Held strongly, every timer ever fired (ConditionTimer, sequence
        # step timers, HelmMenuHandlers.ShipIdentified) stayed registered for
        # the session. Nothing in the SDK looks a timer up by id: DeleteTimer
        # and RemoveTimer work on the manager's dict.
        _hold_weakly(self)
        self._start: float = 0.0
        self._delay: float = -1.0
        self._duration: float = -1.0
        self._event: TGEvent | None = None
        self._next_fire: float = 0.0
        self._done: bool = False
        self._fire_pending: bool = False

    def SetTimerStart(self, start: float) -> None:
        self._start = start
        self._next_fire = start

    def GetTimerStart(self) -> float:
        return self._start

    def SetDelay(self, delay: float) -> None:
        self._delay = delay

    def GetDelay(self) -> float:
        return self._delay

    def SetDuration(self, duration: float) -> None:
        self._duration = duration

    def GetDuration(self) -> float:
        return self._duration

    def SetEvent(self, event: TGEvent) -> None:
        self._event = event

    def GetEvent(self) -> TGEvent | None:
        return self._event

    def _advance(self, abs_time: float) -> None:
        """Fire if abs_time has reached or passed _next_fire."""
        if self._done:
            return
        while abs_time >= self._next_fire:
            self._fire_pending = True
            if self._delay <= 0:
                self._done = True
                return
            self._next_fire += self._delay
        # _duration > 0: stop when total manager time reaches the duration limit
        if self._duration > 0 and abs_time >= self._duration:
            self._done = True


def TGTimer_Create() -> TGTimer:
    return TGTimer()


class TGTimerManager:
    def __init__(self, event_manager: TGEventManager):
        self._event_manager = event_manager
        self._timers: dict[int, TGTimer] = {}
        self._time: float = 0.0

    # get_time is a C method descriptor: engine/appc/c_getters.py.

    def AddTimer(self, timer: TGTimer) -> int:
        """Returns the timer's object id. Conditions/ConditionAttacked.py:105
        keys its forgiveness timers on this return value and deletes them
        through DeleteTimer(id); a None return silently disabled cancel."""
        timer._fire_pending = False
        self._timers[timer.GetObjID()] = timer
        return timer.GetObjID()

    def RemoveTimer(self, timer: "TGTimer | int") -> None:
        # Real Appc's RemoveTimer accepts either a TGTimer object or its
        # GetObjID() int. Conditions/ConditionTimer.py:73 -- the only SDK call
        # site -- passes the int; internal engine callers pass the object.
        obj_id = timer if isinstance(timer, int) else timer.GetObjID()
        self._timers.pop(obj_id, None)

    def DeleteTimer(self, obj_id: int) -> None:
        self._timers.pop(obj_id, None)

    def tick(self, delta: float) -> None:
        self._time += delta
        # SDK ConditionTimer.__del__ calls DeleteTimer, and cyclic GC can
        # run it in the middle of list(items()), which builds a 2-tuple per
        # timer ("dictionary changed size during iteration"; dict.copy()
        # races the same way on CPython 3.11). So the snapshot is taken with
        # the collector paused (platform). The walk itself is today's: every
        # timer in the snapshot is stepped, including one an earlier timer's
        # handler deleted this tick (SDK-visible order; like for like).
        timers = self._timers
        was = gc.isenabled()
        gc.disable()
        try:
            snapshot = list(timers.items())
        finally:
            if was:
                gc.enable()
        for obj_id, timer in snapshot:
            timer._fire_pending = False
            timer._advance(self._time)
            if timer._fire_pending and timer._event is not None:
                self._event_manager.AddEvent(timer._event)
            if timer._done:
                self._timers.pop(obj_id, None)

    # -- NOT verbatim: the C getter (c_getters.py:102) in Python ------------
    def get_time(self) -> float:
        return self._time


# -- engine/host_loop.py:4609-4645, verbatim (6e4659d1b) --------------------

def _reset_timers(keep=None) -> None:
    """Drop the game- and realtime-manager timers and the deferred-playing
    registry. `keep` (a set of object ids) spares every timer whose event is
    addressed to one of those objects -- TGTimer records no owner; its event's
    destination IS the owner (a TGSequence for its step delays, the action
    itself for a _complete_after deferral). None drops everything. Clocks are
    the caller's business."""
    import App
    for mgr in (App.g_kTimerManager, App.g_kRealtimeTimerManager):
        if keep is None:
            mgr._timers.clear()
            continue
        # The keys copied (no allocation while it walks), and a timer gone
        # before it is reached skipped: a timer cyclic GC deletes mid-walk
        # (SDK ConditionTimer.__del__ -> DeleteTimer) must not break the walk
        # (TGTimerManager.tick).
        timers = mgr._timers
        for obj_id in list(timers):
            timer = timers.get(obj_id)
            if timer is None:
                continue
            ev = timer.GetEvent()
            dest = ev.GetDestination() if ev is not None else None
            if dest is None or id(dest) not in keep:
                timers.pop(obj_id, None)
    # Deferred-completion timers just died with the managers above; drop the
    # matching skip-candidate registry so Backspace can't "skip" stale actions
    # from the prior mission.
    from engine.appc import actions as _appc_actions
    _appc_actions.reset_launched_sequences(keep)
    if keep is None:
        _appc_actions.reset_deferred_playing()
    else:
        for action in list(_appc_actions._deferred_playing):
            if id(action) not in keep:
                _appc_actions._deferred_playing.discard(action)
    _stop_orphaned_actions(keep)
