"""TimeSliceProcess / PythonMethodProcess / TimeSliceProcessManager, through
their public surface (native App layer Stage 8, Task 8b.4 rewrite).

Every test runs twice, under each implementation of
``tests.helpers.time_slice_diff.IMPLS``: ``live`` (engine/appc/time_slice.py,
the C record and table since Task 8b.3) and ``oracle`` (the frozen Python
manager, tests/helpers/time_slice_oracle.py). So each expectation below is
the oracle's too: a test that pins BC's measured spacing pins the rule the
differential (tests/unit/test_time_slice_differential.py) compares, not a
property of one implementation. Registration is read through ``count()``
(it compacts, as ``_live()`` does), never through a manager's private list.
When the oracle retires (8.end) the ``oracle`` parameter goes and these run
on the live engine alone.
"""
import random

import pytest

from tests.helpers import time_slice_diff as diff

# One 60 Hz frame. BC runs a process on the first frame PAST its delay since
# its last run, never on a frame landing exactly on it (stbc-oracle sched
# probe: 301 frames for a 5 s process at exact 60 Hz), so a tick meant to fire
# a process sits one frame past the delay.
F = 1.0 / 60.0


@pytest.fixture(params=sorted(diff.IMPLS))
def ts(request):
    """The implementation's module: TimeSliceProcess, PythonMethodProcess,
    TimeSliceProcessManager, g_kAIManager. Its default manager is emptied
    before and after (conftest clears the live one; the oracle's is its
    own)."""
    ns = diff.IMPLS[request.param]()
    ns.g_kAIManager.clear()
    yield ns
    ns.g_kAIManager.clear()


def _entries(mgr):
    """How many entries ``mgr`` holds, dead ones not yet compacted included:
    the C table's ``size``, or the oracle's list (an Add that walked the list
    would have compacted them)."""
    table = getattr(mgr, "_process_table", None)
    return len(mgr._procs) if table is None else table.size


def _pmp(ts, mgr, instance, method, delay, uses=1, prio=None):
    """A PythonMethodProcess registered with ``mgr`` only."""
    p = ts.PythonMethodProcess(manager=mgr)
    p.SetFunction(instance, method)
    p.SetDelay(delay)
    p.SetDelayUsesGameTime(uses)
    if prio is not None:
        p.SetPriority(prio)
    return p


class _Log:
    """An owner whose ``Go`` appends ``tag`` (or the given value) to a list."""

    def __init__(self, out, tag=1):
        self.out = out
        self.tag = tag

    def Go(self, _dt=0.0):
        self.out.append(self.tag)


# -- the fields --------------------------------------------------------------

def test_priority_constants_distinct(ts):
    p = {ts.TimeSliceProcess.UNSTOPPABLE, ts.TimeSliceProcess.CRITICAL,
         ts.TimeSliceProcess.NORMAL, ts.TimeSliceProcess.LOW}
    assert len(p) == 4
    assert ts.TimeSliceProcess.NORMAL < ts.TimeSliceProcess.LOW


def test_a_new_process_has_the_defaults(ts):
    proc = ts.TimeSliceProcess(manager=ts.TimeSliceProcessManager())
    assert proc.GetPriority() == ts.TimeSliceProcess.NORMAL
    assert proc.GetDelay() == 0.0
    assert proc.GetDelayUsesGameTime() == 1


def test_delay_round_trip(ts):
    proc = ts.TimeSliceProcess(manager=ts.TimeSliceProcessManager())
    proc.SetDelay(2.5)
    assert proc.GetDelay() == 2.5
    proc.SetDelay(3)                    # float()
    assert proc.GetDelay() == 3.0 and isinstance(proc.GetDelay(), float)


def test_priority_round_trip(ts):
    proc = ts.TimeSliceProcess(manager=ts.TimeSliceProcessManager())
    proc.SetPriority(ts.TimeSliceProcess.LOW)
    assert proc.GetPriority() == ts.TimeSliceProcess.LOW
    proc.SetPriority(2.7)               # int()
    assert proc.GetPriority() == 2


def test_delay_uses_game_time_round_trip(ts):
    proc = ts.TimeSliceProcess(manager=ts.TimeSliceProcessManager())
    proc.SetDelayUsesGameTime(1)
    assert proc.GetDelayUsesGameTime() == 1
    proc.SetDelayUsesGameTime(0)
    assert proc.GetDelayUsesGameTime() == 0
    proc.SetDelayUsesGameTime(2)        # 1 if int(v) else 0
    assert proc.GetDelayUsesGameTime() == 1


# -- registration (S1, S2, S12), read through count() -------------------------

def test_a_process_registers_itself_with_the_default_manager(ts):
    """S1: BC's constructor registers; the SDK never calls Add."""
    proc = ts.TimeSliceProcess()
    assert ts.g_kAIManager.count() == 1
    assert ts.g_kAIManager._live() == [proc]


def test_dropping_the_last_reference_unregisters(ts):
    """S2: the manager holds processes weakly (the SDK stops a process by
    dropping it: Conditions/ConditionFacingToward.py:100)."""
    mgr = ts.TimeSliceProcessManager()
    procs = [ts.TimeSliceProcess(manager=mgr) for _ in range(3)]
    assert mgr.count() == 3
    del procs[1]
    assert mgr.count() == 2
    procs.clear()
    assert mgr.count() == 0


def test_a_pmp_stops_when_its_owner_goes(ts):
    """S2: a PythonMethodProcess holds its instance weakly."""
    fired = []
    mgr = ts.TimeSliceProcessManager()
    owner = _Log(fired)
    p = _pmp(ts, mgr, owner, "Go", 0.1)
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=0.1 + F, real_time=0.0)
    assert fired == [1]
    del owner
    mgr.tick(game_time=0.2 + 2 * F, real_time=0.0)
    assert fired == [1]
    assert mgr.count() == 1             # the process itself is still held
    del p


def test_add_does_not_scan_the_process_list(ts):
    """Add used to walk every registered process twice (a liveness sweep and
    an identity scan), so a burst of timer starts cost the square of the
    queue: SDK ConditionIncomingTorps starts one per instance per torpedo
    launch. Counted, not timed: any walk compacts the dead entries, so dead
    entries surviving an Add show that it walked nothing."""
    mgr = ts.TimeSliceProcessManager()
    dead = [ts.TimeSliceProcess(manager=mgr) for _ in range(200)]
    del dead
    assert _entries(mgr) == 200
    extra = ts.TimeSliceProcess(manager=mgr)
    mgr.Add(extra)                     # a repeat Add stays a no-op
    assert _entries(mgr) == 201
    assert mgr.count() == 1
    assert _entries(mgr) == 1          # count() compacted


def test_add_after_remove_registers_again(ts):
    mgr = ts.TimeSliceProcessManager()
    proc = ts.TimeSliceProcess(manager=mgr)
    mgr.Remove(proc)
    assert mgr.count() == 0
    mgr.Add(proc)
    mgr.Add(proc)
    assert mgr.count() == 1


def test_clear_lets_a_surviving_process_register_again(ts):
    mgr = ts.TimeSliceProcessManager()
    proc = ts.TimeSliceProcess(manager=mgr)
    mgr.clear()
    assert mgr.count() == 0
    mgr.Add(proc)
    assert mgr.count() == 1


def test_one_mark_per_process_so_a_round_trip_duplicates(ts):
    """S12: a process holds ONE mark. Adding it to a second manager moves
    the mark there, so adding it back to the first appends again: two
    entries in one manager, and it is collected (and runs) once per entry."""
    a, b = ts.TimeSliceProcessManager(), ts.TimeSliceProcessManager()
    proc = ts.TimeSliceProcess(manager=a)
    b.Add(proc)
    a.Add(proc)
    assert a.count() == 2 and b.count() == 1
    a.Remove(proc)                      # removes every entry for it
    assert a.count() == 0 and b.count() == 1


# -- the tick ----------------------------------------------------------------

def test_python_method_process_set_function_invokes_method(ts):
    """SDK signature: pmp.SetFunction(instance, method_name). The manager
    calls getattr(instance, method_name)(dTimeAvailable) once due."""
    calls = []
    h = _Log(calls)
    pmp = ts.PythonMethodProcess()      # registers with the default manager
    pmp.SetFunction(h, "Go")
    pmp.SetDelay(0.1)
    pmp.SetDelayUsesGameTime(1)

    mgr = ts.TimeSliceProcessManager()
    mgr.Add(pmp)
    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=0.05, real_time=0.05)
    assert calls == []
    mgr.tick(game_time=0.11, real_time=0.11)
    assert calls == [1]


def test_priority_order_normal_runs_before_low(ts):
    order = []
    mgr = ts.TimeSliceProcessManager()
    hn, hl = _Log(order, "N"), _Log(order, "L")
    # LOW registered first, to show the order is the priority's.
    low = _pmp(ts, mgr, hl, "Go", 0.1, prio=ts.TimeSliceProcess.LOW)
    normal = _pmp(ts, mgr, hn, "Go", 0.1, prio=ts.TimeSliceProcess.NORMAL)
    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=0.11, real_time=0.11)
    assert order == ["N", "L"]
    del low, normal


def test_equal_priorities_run_in_registration_order(ts):
    """S8: a stable sort."""
    order = []
    mgr = ts.TimeSliceProcessManager()
    owners = [_Log(order, i) for i in range(6)]
    procs = [_pmp(ts, mgr, o, "Go", 0.1, prio=(3 if i % 2 else 2))
             for i, o in enumerate(owners)]
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=0.11, real_time=0.11)
    assert order == [0, 2, 4, 1, 3, 5]
    del procs


def test_game_time_vs_real_time_isolated(ts):
    """Only the game-time process fires when game_time advances; the
    real-time process is dormant until real_time catches up."""
    fired = []
    mgr = ts.TimeSliceProcessManager()
    hg, hr = _Log(fired, "G"), _Log(fired, "R")
    g = _pmp(ts, mgr, hg, "Go", 1.0, uses=1)
    r = _pmp(ts, mgr, hr, "Go", 1.0, uses=0)
    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=1.0 + F, real_time=0.0)
    assert fired == ["G"]
    mgr.tick(game_time=1.0 + F, real_time=1.0 + F)
    assert fired == ["G", "R"]
    del g, r


def test_reschedule_after_fire(ts):
    """After dispatch the process re-arms one delay after that run."""
    calls = []
    mgr = ts.TimeSliceProcessManager()
    h = _Log(calls)
    p = _pmp(ts, mgr, h, "Go", 1.0)
    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=1.0 + F, real_time=0.0)
    mgr.tick(game_time=1.5, real_time=0.0)  # not due yet
    mgr.tick(game_time=2.0 + 2 * F, real_time=0.0)
    assert len(calls) == 2
    del p


def test_a_one_shot_runs_once(ts):
    """S9: a delay <= 0 runs once and is spent; SetDelay does not re-arm."""
    calls = []
    mgr = ts.TimeSliceProcessManager()
    h = _Log(calls)
    p = _pmp(ts, mgr, h, "Go", 0.0)
    for i in range(4):
        mgr.tick(game_time=i * F, real_time=i * F)
    assert calls == [1]
    p.SetDelay(F)
    for i in range(4, 8):
        mgr.tick(game_time=i * F, real_time=i * F)
    assert calls == [1]


def test_remove_stops_dispatch(ts):
    fired = []
    mgr = ts.TimeSliceProcessManager()
    h = _Log(fired)
    p = _pmp(ts, mgr, h, "Go", 0.5)
    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.Remove(p)
    assert mgr.count() == 0
    mgr.tick(game_time=1.0, real_time=0.0)
    assert fired == []


def test_a_process_removed_mid_tick_still_runs_that_tick(ts):
    """S10: the due list holds what was due when the tick began, so a
    process another Update Removes (or clears) in the same tick still runs
    in it, and only then stops."""
    log = []
    mgr = ts.TimeSliceProcessManager()
    procs = {}

    class Owner:
        def __init__(self, tag):
            self.tag = tag

        def Go(self, _dt=0.0):
            log.append(self.tag)
            if self.tag == "A":
                mgr.Remove(procs["B"])

    a, b = Owner("A"), Owner("B")
    procs["A"] = _pmp(ts, mgr, a, "Go", 0.1, prio=1)
    procs["B"] = _pmp(ts, mgr, b, "Go", 0.1, prio=2)
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=0.11, real_time=0.11)
    assert log == ["A", "B"]
    assert mgr.count() == 1
    mgr.tick(game_time=0.22 + F, real_time=0.22 + F)
    assert log == ["A", "B", "A"]


def test_an_update_that_raises_aborts_the_tick(ts):
    """S11: the exception propagates, the rest of the tick does not run and
    the raiser is not restamped (it is due again next tick)."""
    log = []

    class Boom(Exception):
        pass

    class Owner:
        def __init__(self, tag, raises):
            self.tag, self.raises = tag, raises

        def Go(self, _dt=0.0):
            log.append(self.tag)
            if self.raises:
                self.raises -= 1
                raise Boom(self.tag)

    mgr = ts.TimeSliceProcessManager()
    first, second = Owner("A", 1), Owner("B", 0)
    pa = _pmp(ts, mgr, first, "Go", 0.1, prio=1)
    pb = _pmp(ts, mgr, second, "Go", 0.1, prio=2)
    mgr.tick(game_time=0.0, real_time=0.0)
    with pytest.raises(Boom):
        mgr.tick(game_time=0.11, real_time=0.11)
    assert log == ["A"]
    mgr.tick(game_time=0.12, real_time=0.12)
    assert log == ["A", "A", "B"]
    del pa, pb


def test_bare_time_slice_process_update_does_not_raise_when_ticked(ts):
    """A bare TimeSliceProcess (or any subclass that inherits Update rather
    than overriding it) self-registers at construction. The manager
    dispatches every live process as proc.Update(proc._delay); the base
    Update must accept that argument or GameLoop.tick() raises TypeError
    every frame for any such process left registered."""
    mgr = ts.TimeSliceProcessManager()
    p = ts.TimeSliceProcess(manager=mgr)
    p.SetDelay(0.1)
    p.SetDelayUsesGameTime(1)

    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=0.2, real_time=0.2)  # due: dispatches Update(0.1)


def test_sdk_convention_one_arg_form_receives_float_time_budget(ts):
    """BC SDK convention: SetInstance(obj) + SetFunction("MethodName") [1-arg form].

    ProcessFunc(self, dTimeAvailable) — as in HelmMenuHandlers.ProcessWrapper:74 —
    must receive a float positional arg on each dispatch.  The value passed is
    the process delay (the configured time-slice budget).
    """
    received = []

    class ProcessWrapper:
        def ProcessFunc(self, dTimeAvailable):
            received.append(dTimeAvailable)

    wrapper = ProcessWrapper()
    mgr = ts.TimeSliceProcessManager()
    pmp = ts.PythonMethodProcess(manager=mgr)
    pmp.SetInstance(wrapper)
    pmp.SetFunction("ProcessFunc")
    pmp.SetDelay(0.25)
    pmp.SetDelayUsesGameTime(1)

    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=0.25 + F, real_time=0.0)

    assert len(received) == 1
    assert isinstance(received[0], float)
    assert received[0] == 0.25  # delay is passed as dTimeAvailable


def test_sdk_convention_two_arg_form_receives_float_time_budget(ts):
    """2-arg SetFunction(instance, "MethodName") form also delivers the float."""
    received = []

    class Obj:
        def Update(self, dTimeAvailable):
            received.append(dTimeAvailable)

    obj = Obj()
    mgr = ts.TimeSliceProcessManager()
    pmp = _pmp(ts, mgr, obj, "Update", 0.5)
    mgr.tick(game_time=0.0, real_time=0.0)  # first tick just arms next_fire
    mgr.tick(game_time=0.5 + F, real_time=0.0)

    assert len(received) == 1
    assert isinstance(received[0], float)
    assert received[0] == 0.5
    del pmp


# -- BC's measured spacing (S5) ------------------------------------------------

def test_bc_spacing_at_exact_60hz_is_one_frame_past_the_delay(ts):
    """Measured on the original (stbc-oracle sched probe, native Windows,
    HelmMenuHandlers.CollisionAlertCheck, lockstep 1 and 2): a 5 s process
    runs every 301 frames at exact 60 Hz (5.0167 s, n=25), never catching up,
    so the collision alarm's "5 s since the last alarm" passes every check."""
    calls = []
    t = [0.0]

    class H:
        def Go(self, _dt=0.0):
            calls.append(t[0])

    mgr = ts.TimeSliceProcessManager()
    h = H()
    p = _pmp(ts, mgr, h, "Go", 5.0)
    for _ in range(60 * 31):            # summed 1/60 steps, as the game loop does
        mgr.tick(game_time=t[0], real_time=t[0])
        t[0] += 1.0 / 60.0
    gaps = [round((b - a) * 60.0) for a, b in zip(calls, calls[1:])]
    assert gaps and all(g == 301 for g in gaps)
    assert round(calls[0] * 60.0) == 301
    del p


def test_bc_spacing_under_uneven_frames_never_runs_early(ts):
    """In real time the original's 5 s process ran 5.000-5.012 s apart: the
    first frame past the delay, so never under it and less than a frame over."""
    rng = random.Random(7)
    calls = []
    now = [0.0]

    class H:
        def Go(self, _dt=0.0):
            calls.append(now[0])

    mgr = ts.TimeSliceProcessManager()
    h = H()
    p = _pmp(ts, mgr, h, "Go", 5.0)
    worst = 0.0
    while now[0] < 120.0:
        mgr.tick(game_time=now[0], real_time=now[0])
        step = rng.uniform(0.010, 0.020)
        worst = max(worst, step)
        now[0] += step
    gaps = [b - a for a, b in zip(calls, calls[1:])]
    assert gaps and min(gaps) > 5.0 and max(gaps) <= 5.0 + worst + 1e-9
    del p
