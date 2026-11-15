import gc

from engine.appc import c_getters as _c_getters
from engine.core.ids import TGObject
from engine.core.ids import hold_weakly as _hold_weakly
from engine.appc.events import TGEvent, TGEventManager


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


# The table's getters for TGTimerManager, from the moment the class exists (Stage 4a).
_c_getters.install(TGTimerManager)
