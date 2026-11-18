import _dauntless_host as _h

from engine.appc import c_getters as _c_getters
from engine.core.ids import TGObject
from engine.core.ids import hold_weakly as _hold_weakly
from engine.appc.events import TGEvent, TGEventManager

# Native App layer Stage 8a (spec docs/superpowers/specs/2026-11-18-native-
# app-stage8-timers-timeslice-proximity-design.md §3.1): a timer's numbers
# are a native record and a manager's timers a native table, stepped by a C
# walk (native/src/host/timer_bindings.h). The SDK methods are C method
# descriptors (engine/appc/c_getters.py, _timers()); the frozen Python
# bodies they replaced (the oracle, retired at Stage 8.end) live on as
# recorded vectors (tests/fixtures/timer_vectors.json.gz), which
# tests/unit/test_timer_differential.py replays.


def _record_field(name: str, doc: str) -> property:
    return property(lambda self: getattr(self._trec, name), doc=doc)


class TGTimer(TGObject):
    def __init__(self):
        super().__init__()
        # Held weakly, like TGEvent: a pending timer is kept alive by its
        # manager's table, which also drops it once it has fired, so a fired
        # timer nothing else holds is freed and leaves the registry. Held
        # strongly, every timer ever fired (ConditionTimer, sequence step
        # timers, HelmMenuHandlers.ShipIdentified) stayed registered for the
        # session. Nothing in the SDK looks a timer up by id: DeleteTimer and
        # RemoveTimer work on the manager's table.
        _hold_weakly(self)
        # The numbers (start, delay, duration, next fire, done): a non-GC
        # native record. The event is NOT in it: a plain attribute, so the
        # collector sees the cycle timer -> event -> destination wrapper ->
        # SDK condition -> pTimer (our design).
        self._trec = _h.timer_record()
        self._event: TGEvent | None = None

    # SetTimerStart / GetTimerStart / SetDelay / GetDelay / SetDuration /
    # GetDuration are C method descriptors: engine/appc/c_getters.py.

    def SetEvent(self, event: TGEvent) -> None:
        self._event = event

    def GetEvent(self) -> TGEvent | None:
        return self._event

    # Tests only: the record's numbers (no engine code reads them).
    _start = _record_field("start", "SetTimerStart's value (tests only).")
    _delay = _record_field("delay", "SetDelay's value (tests only).")
    _duration = _record_field("duration", "SetDuration's value (tests only).")
    _next_fire = _record_field("next_fire", "When it next fires (tests only).")
    _done = _record_field("done", "Finished; sticky (tests only).")

    def __reduce_ex__(self, protocol):
        # A shallow copy would share one native record between two timers;
        # nothing in production pickles a timer (save_load.py is JSON). Its
        # pickling comes with the save system (spec §2 rulings).
        raise TypeError(
            "a TGTimer cannot be copied or pickled: its numbers are a native "
            "record (the save system will add TGTimer pickling)")


def TGTimer_Create() -> TGTimer:
    return TGTimer()


class TGTimerManager:
    def __init__(self, event_manager: TGEventManager):
        self._event_manager = event_manager
        # The timers {obj_id: TGTimer} in insertion order, and the clock:
        # native, GC-tracked (it traverses the timers it holds).
        self._timer_table = _h.timer_table()

    # AddTimer / RemoveTimer / DeleteTimer / tick / get_time are C method
    # descriptors: engine/appc/c_getters.py.

    @property
    def _timers(self):
        """A live read view of the timers: len, iteration over the ids,
        ``[]``, ``get``, ``keys`` / ``values`` / ``items`` (lists), ``in``
        and ``==``. ``clear()`` empties the table; any other mutation raises
        TypeError (AddTimer / RemoveTimer / DeleteTimer change it)."""
        return self._timer_table

    @property
    def _time(self) -> float:
        """The clock, in seconds (settable: mission resets write it)."""
        return self._timer_table.time

    @_time.setter
    def _time(self, value) -> None:
        self._timer_table.time = value


# The table's methods for TGTimer, from the moment the class exists.
_c_getters.install(TGTimer)

# The table's getters for TGTimerManager, from the moment the class exists (Stage 4a).
_c_getters.install(TGTimerManager)
