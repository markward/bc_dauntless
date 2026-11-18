"""TimeSliceProcess + PythonMethodProcess shim + scheduler.

Mirrors sdk/Build/scripts/App.py:4468-4511 — the per-tick scheduler the C++
engine uses to drive Python callbacks at game-time or real-time delays
with NORMAL/LOW priority bands (CRITICAL/UNSTOPPABLE are C++-internal,
exposed as constants for SDK code that references them).

Phase 1 model: a single TimeSliceProcessManager owns every registered
process. GameLoop.tick() calls manager.tick(game_time, real_time) once
per 60 Hz frame; the manager fires every process whose delay since its
last run has been exceeded (BC's measured rule, see tick), in priority order (UNSTOPPABLE=0 first, LOW=3 last —
lower int == higher priority, matching SDK enum order).

Real Appc's C++ TimeSliceProcess ctor self-registers with the scheduler
and its dtor unregisters. SDK scripts rely on both: they construct a
process, call SetDelay AFTER construction, never call Add() themselves,
and stop the process by dropping the reference. TimeSliceProcess.__init__
mirrors that self-registration here; the manager holds weak references so
dropping the last Python reference unregisters the process. A
PythonMethodProcess also stops when its owner goes: it holds its instance
weakly, so the SDK's owner <-> process cycle (Bridge/PowerDisplay.py:73-98)
ends the moment the owner is dropped, as in BC (Python 1.5, no cyclic gc).

Native App layer Stage 8, Task 8b.3 (spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
§3.2): the scheduler is C. A process's fields (priority, delay, clock flag,
next fire time, the manager's dedupe mark) live in its ProcessRecord
(``_process_record``), the manager's registration list in its ProcessTable
(``_process_table``), and the methods are C method descriptors
(engine/appc/c_getters.py ``_time_slice()``, native/src/host/
time_slice_bindings.h). The frozen Python bodies it replaced (the oracle,
retired at Stage 8.end) live on as recorded vectors
(tests/fixtures/time_slice_vectors.json.gz), which
tests/unit/test_time_slice_vectors.py replays against the C scheduler.
"""
import weakref

import _dauntless_host as _h

from engine.appc import c_getters


def _record(proc):
    """``proc``'s ProcessRecord (the read-only ``_process_record``)."""
    try:
        return proc.__dict__["_process_record"]
    except KeyError:
        raise AttributeError(
            "%r object has no attribute '_process_record'"
            % type(proc).__name__) from None


class TimeSliceProcess:
    UNSTOPPABLE = 0
    CRITICAL = 1
    NORMAL = 2
    LOW = 3
    NUM_PRIORITIES = 4

    def __init__(self, manager=None):
        # The record: priority NORMAL, delay 0.0, the game clock, and "not
        # yet scheduled" -- the manager computes the first fire time on the
        # first tick that sees this process, because the SDK calls SetDelay
        # AFTER construction (Conditions/ConditionFacingToward.py:118).
        # Written through __dict__ (the attribute is read-only), which also
        # builds the instance dict the C tick reads without building it.
        self.__dict__["_process_record"] = _h.time_slice_record()
        # Real Appc's C++ ctor registers the process with the scheduler; SDK
        # scripts never call Add() themselves. The manager holds a weak ref, so
        # dropping the last Python reference (the SDK's way of stopping a
        # process: `self.pTimerProcess = None`) unregisters it.
        (manager if manager is not None else g_kAIManager).Add(self)

    # Read-only: a tick in progress points into the record (time_slice_
    # bindings.h, "THE RECORD CONTRACT").
    _process_record = property(_record, doc="The process's ProcessRecord.")
    # The record's fields, for tests (the methods are the API).
    _priority = property(lambda self: _record(self).priority)
    _delay = property(lambda self: _record(self).delay)
    _delay_uses_game_time = property(lambda self: _record(self).uses_game_time)
    _next_fire = property(
        lambda self: _record(self).next_fire,
        doc="None until the first tick that sees the process; inf once a "
            "one-shot has run.")


c_getters.install(TimeSliceProcess)


class PythonMethodProcess(TimeSliceProcess):
    """SDK signature: pmp.SetFunction(instance, method_name) [2-arg]
    or pmp.SetInstance(instance); pmp.SetFunction(method_name) [1-arg].

    On dispatch, getattr(instance, method_name)(dTimeAvailable) is invoked.
    The instance is held WEAKLY (strongly only if it cannot be weakly
    referenced): the SDK keeps the process on its owner and passes the owner
    as the instance, so a strong hold would keep a dropped owner firing until
    the cyclic collector ran. Once the instance is gone, Update does nothing.
    The two-arg form matches sdk/.../AI/Setup.py; the one-arg + SetInstance
    form is used by HelmMenuHandlers.ProcessWrapper (py:56-70).
    """
    def __init__(self, manager=None):
        super().__init__(manager)
        self._instance = None
        self._method_name: str = ""

    def SetInstance(self, instance) -> None:
        # HelmMenuHandlers.ProcessWrapper:69 — separate instance setter used
        # with the 1-arg SetFunction form.
        self._set_instance(instance)

    def _set_instance(self, instance) -> None:
        if instance is None:
            self._instance = None
            return
        try:
            self._instance = weakref.ref(instance)
        except TypeError:
            self._instance = instance       # not weakly referenceable

    def _resolve_instance(self):
        inst = self._instance
        if isinstance(inst, weakref.ref):
            return inst()
        return inst

    def SetFunction(self, instance_or_name, method_name: str = "") -> None:
        if method_name:
            # 2-arg form: SetFunction(instance, "MethodName")
            self._set_instance(instance_or_name)
            self._method_name = method_name
        else:
            # 1-arg form: SetFunction("MethodName") after SetInstance()
            self._method_name = str(instance_or_name)


c_getters.install(PythonMethodProcess)


class TimeSliceProcessManager:
    """Module-level scheduler. One instance lives as g_kAIManager.

    GameLoop ticks the manager once per frame with the current game-time and
    real-time absolute clocks. The manager dispatches every process whose
    next_fire has been reached, lowest priority-int first.

    Processes are held WEAKLY. Real Appc unregisters a process in its C++
    destructor, and SDK scripts rely on that: they stop a periodic check by
    dropping the reference (`self.pTimerProcess = None`,
    Conditions/ConditionFacingToward.py:100). A strong list would keep every
    condition's process firing forever. A PythonMethodProcess likewise stops
    when its owner is dropped (it holds the instance weakly).

    The registration list is the C ProcessTable ``_process_table`` (one
    weakref per entry, visible to the cyclic GC); Add, Remove, clear,
    _live, count and tick are its C methods.
    """
    def __init__(self):
        self._process_table = _h.time_slice_table()


c_getters.install(TimeSliceProcessManager)


# Module-level scheduler instance — App.py re-exports as g_kAIManager.
g_kAIManager = TimeSliceProcessManager()
