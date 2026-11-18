"""The frozen Python TimeSlice process manager: a TEST ORACLE, not engine code.

Native App layer Stage 8, Task 8b.1 (spec docs/superpowers/specs/
2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md sections
2.3, 3.2 and 4). The code below is engine/appc/time_slice.py VERBATIM as of
6e4659d1b (last change to that file: eab3b01cf), in three pieces:

* ``time_slice.py:24-27``: ``import weakref`` and ``_EXCEED``;
* ``time_slice.py:30-220``: ``TimeSliceProcess``, ``PythonMethodProcess`` and
  ``TimeSliceProcessManager``, whole;
* ``time_slice.py:223-224``: the module's own ``g_kAIManager``.

It imports nothing but weakref, so it is a standalone module: its classes
and its ``g_kAIManager`` are its own, and a ``TimeSliceProcess()`` built from
here registers with THIS module's default manager (the body reads the
module global, as it did in time_slice.py). The differential
(tests/helpers/time_slice_diff.py) runs the same op stream against these
classes and against engine/appc/time_slice.py's, and compares the traces.

EVOLUTION RULE (as tests/helpers/event_bus_oracle.py): a change to the
manager's BEHAVIOUR changes this oracle in the same commit. A PORT never
edits the text below: when an 8b task replaces a live class or constant with
C, it adds its name to :data:`PORTED` (so ``time_slice_diff.
compare_with_live`` stops comparing it) and leaves the text here as it is.
While a name in :data:`FROZEN` is still Python in time_slice.py and not
PORTED, the differential's test file fails on any drift between the two.

Retired at 8.end (spec section 4): this file is deleted and the differential
replays recorded vectors.
"""
# ruff: noqa
# flake8: noqa

#: The top-level names below that are frozen copies of time_slice.py's.
FROZEN = ("_EXCEED", "TimeSliceProcess", "PythonMethodProcess",
          "TimeSliceProcessManager", "g_kAIManager")

#: Names of FROZEN whose time_slice.py definition a port has replaced.
#: Task 8b.3: the record, the table and every method body are C
#: (native/src/host/time_slice_bindings.h); _EXCEED is the core's kExceed
#: (time_slice_table.h). g_kAIManager's line is unchanged and still checked.
PORTED = frozenset(("_EXCEED", "TimeSliceProcess", "PythonMethodProcess",
                    "TimeSliceProcessManager"))

# -- engine/appc/time_slice.py:24-27, verbatim ----------------------------
import weakref

# A frame within this of a process's delay is ON the delay, not past it.
_EXCEED = 1e-6


# -- engine/appc/time_slice.py:30-220, verbatim ---------------------------
class TimeSliceProcess:
    UNSTOPPABLE = 0
    CRITICAL = 1
    NORMAL = 2
    LOW = 3
    NUM_PRIORITIES = 4

    def __init__(self, manager=None):
        self._priority: int = TimeSliceProcess.NORMAL
        self._delay: float = 0.0
        self._delay_uses_game_time: int = 1
        # None = "not yet scheduled". The manager computes the first fire
        # time on the first tick that sees this process, because the SDK
        # calls SetDelay AFTER construction (Conditions/ConditionFacingToward.py:118).
        self._next_fire = None
        self._manager = None            # (manager, epoch) once registered
        # Real Appc's C++ ctor registers the process with the scheduler; SDK
        # scripts never call Add() themselves. The manager holds a weak ref, so
        # dropping the last Python reference (the SDK's way of stopping a
        # process: `self.pTimerProcess = None`) unregisters it.
        (manager if manager is not None else g_kAIManager).Add(self)

    def SetPriority(self, p) -> None:
        self._priority = int(p)

    def GetPriority(self) -> int:
        return self._priority

    def SetDelay(self, d) -> None:
        self._delay = float(d)

    def GetDelay(self) -> float:
        return self._delay

    def SetDelayUsesGameTime(self, v) -> None:
        self._delay_uses_game_time = 1 if int(v) else 0

    def GetDelayUsesGameTime(self) -> int:
        return self._delay_uses_game_time

    def Update(self, dTimeAvailable: float = 0.0) -> None:
        """Default Update — overridden by PythonMethodProcess.

        Signature must match PythonMethodProcess.Update: the manager
        dispatches every registered process (base class included, since
        construction now self-registers) as proc.Update(proc._delay).
        """
        pass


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

    def Update(self, dTimeAvailable: float = 0.0) -> None:
        instance = self._resolve_instance()
        if instance is None or not self._method_name:
            return
        # BC passes the process delay as the time-available budget.  The
        # original Appc.dll uses the configured delay as the representative
        # slice length (HelmMenuHandlers.ProcessWrapper.ProcessFunc confirms
        # the signature: def ProcessFunc(self, dTimeAvailable)).  We mirror
        # that here so SDK callbacks receive a meaningful float, not zero.
        getattr(instance, self._method_name)(dTimeAvailable)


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
    """
    def __init__(self):
        self._procs: list = []          # list[weakref.ref[TimeSliceProcess]]
        self._epoch: int = 0            # bumped by clear(); see Add

    def _live(self) -> list:
        """Deref, dropping dead entries. The only way to read the queue."""
        live = []
        keep = []
        for ref in self._procs:
            proc = ref()
            if proc is not None:
                live.append(proc)
                keep.append(ref)
        self._procs = keep
        return live

    def count(self) -> int:
        return len(self._live())

    def Add(self, proc: TimeSliceProcess) -> None:
        """Register `proc` once. Constant time: the process remembers its
        manager, so nothing walks the queue (SDK ConditionIncomingTorps
        starts a timer per instance per torpedo launch, and a walk per start
        cost the square of the queue). Dead entries go at the next tick."""
        mark = (self, self._epoch)
        if getattr(proc, "_manager", None) == mark:
            return
        proc._manager = mark
        self._procs.append(weakref.ref(proc))

    def clear(self) -> None:
        """Forget every process. One that outlives this can be added again
        (its mark is from an older epoch)."""
        self._procs = []
        self._epoch += 1

    def Remove(self, proc: TimeSliceProcess) -> None:
        self._procs = [r for r in self._procs if r() is not None and r() is not proc]
        proc._manager = None

    def tick(self, game_time: float, real_time: float) -> None:
        """Fire every due process in priority order."""
        due = []
        for proc in self._live():
            t = game_time if proc._delay_uses_game_time else real_time
            if proc._next_fire is None:
                # First tick that sees this process: SetDelay has run by now.
                proc._next_fire = t + proc._delay
                continue
            # BC's rule, measured on the original (stbc-oracle sched probe,
            # native Windows, HelmMenuHandlers.CollisionAlertCheck's 5 s
            # process): a process runs on the first frame whose time since its
            # last run EXCEEDS its delay -- a frame landing exactly on it does
            # not count -- and its clock restarts at that run. At exact 60 Hz
            # (lockstep 1 and 2) every gap was 301 frames (5.0167 s, n=25);
            # in real time 5.000-5.012 s, never under 5. _EXCEED absorbs the
            # float sum of 1/60 ticks landing a hair over the delay.
            if t > proc._next_fire + _EXCEED:
                due.append((proc._priority, proc, t))
        due.sort(key=lambda entry: entry[0])
        for _prio, proc, t in due:
            proc.Update(proc._delay)
            if proc._delay > 0:
                # Restamp from this run, not the grid (the measured 301-frame
                # gaps never catch up).
                proc._next_fire = t + proc._delay
            else:
                # One-shot: never fires again unless SetDelay re-arms it.
                proc._next_fire = float("inf")


# -- engine/appc/time_slice.py:223-224, verbatim --------------------------
# Module-level scheduler instance — App.py re-exports as g_kAIManager.
g_kAIManager = TimeSliceProcessManager()
