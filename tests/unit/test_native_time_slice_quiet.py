"""The C TimeSlice tick enters no Python when nothing is due (native App
layer Stage 8, Task 8b.3; spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
§3.2).

Our design: the manager's tick is C (native/src/host/time_slice_bindings.cc
over the Python-free core, time_slice_table.h). A tick over 200 registered
processes, none due, therefore runs no Python frame at all: ``sys.setprofile``
sees the tick's own ``c_call`` and ``c_return`` and nothing between. A due
process's ``Update`` runs under the ``"delivery"`` native context (spec 3.0),
and the stack is empty again once the tick returns.
"""
import sys

import _dauntless_host as _h

from engine.appc.time_slice import (
    PythonMethodProcess, TimeSliceProcess, TimeSliceProcessManager,
)

F = 1.0 / 60.0


class _Owner:
    def __init__(self):
        self.calls = 0

    def Run(self, dTimeAvailable):
        self.calls += 1


def _frames_during(fn):
    """Python frames entered while ``fn`` runs (names, in order)."""
    seen = []

    def prof(frame, event, arg):
        if event == "call" and frame.f_code is not fn.__code__:
            seen.append(frame.f_code.co_name)

    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


def test_two_hundred_processes_none_due_enter_no_python():
    mgr = TimeSliceProcessManager()
    owner = _Owner()
    procs = []
    for i in range(200):
        if i % 2:
            p = PythonMethodProcess(manager=mgr)
            p.SetFunction(owner, "Run")
        else:
            p = TimeSliceProcess(manager=mgr)
        p.SetDelay(5.0)
        p.SetDelayUsesGameTime(i % 3 != 0)
        procs.append(p)
    # First sight schedules (S6) and runs nothing either.
    assert _frames_during(lambda: mgr.tick(game_time=0.0, real_time=0.0)) == []
    t = [0.0]

    def ticks():
        for _ in range(60):
            t[0] += F
            mgr.tick(game_time=t[0], real_time=t[0])

    assert _frames_during(ticks) == []
    assert owner.calls == 0
    assert mgr.count() == 200


def test_a_due_update_runs_under_the_delivery_label():
    mgr = TimeSliceProcessManager()
    seen = []

    class Probe(TimeSliceProcess):
        def Update(self, dTimeAvailable=0.0):
            seen.append(_h.native_context())

    p = Probe(manager=mgr)
    p.SetDelay(0.1)
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=0.1 + F, real_time=0.1 + F)
    assert seen == ["delivery"]
    assert _h.native_context() is None
    del p


def test_a_pmp_owner_method_runs_under_the_delivery_label():
    mgr = TimeSliceProcessManager()
    seen = []

    class Owner:
        def Run(self, dTimeAvailable):
            seen.append((_h.native_context(), dTimeAvailable))

    owner = Owner()
    p = PythonMethodProcess(manager=mgr)
    p.SetFunction(owner, "Run")
    p.SetDelay(0.25)
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=0.25 + F, real_time=0.0)
    assert seen == [("delivery", 0.25)]
    assert _h.native_context() is None
