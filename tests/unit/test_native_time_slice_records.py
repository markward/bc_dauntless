"""The C TimeSlice records and process table (native App layer Stage 8, Task
8b.3; spec
docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
§2.3 and §3.2).

The frozen differential (tests/unit/test_time_slice_differential.py) is the
authority on behaviour; this file pins what only the C port can get wrong:

* lifetime: the table holds each process by a weakref, so a process freed by
  refcount or by a collection is gone (its entry compacted) at the next tick;
* S10: a process ``Remove``d while it is in this tick's due list still runs;
* S12: ``_next_fire`` lives on the process's record, so it survives
  ``clear`` and a re-Add;
* the record contract (8b.2 review): the record a due entry points at stays
  valid while the tick holds the process, even if an ``Update`` replaces or
  deletes it in ``__dict__``; a process with no record fails the tick with
  an AttributeError (never a SystemError); the record cannot be assigned or
  deleted through the attribute;
* refcounts: a tick, a ``_live()`` and a ``count()`` give back every
  reference they take;
* the clocks are the tick's arguments, read by value (the oracle's locals).
"""
import gc
import math
import sys
import weakref

import pytest

from engine.appc.time_slice import (
    PythonMethodProcess, TimeSliceProcess, TimeSliceProcessManager,
)

F = 1.0 / 60.0


class _Actor(TimeSliceProcess):
    """Logs each Update into ``log`` and then runs ``then(self)``."""

    def __init__(self, mgr, log, tag, delay=0.1, prio=None, then=None):
        super().__init__(mgr)
        self.log = log
        self.tag = tag
        self.then = then
        self.SetDelay(delay)
        if prio is not None:
            self.SetPriority(prio)

    def Update(self, dTimeAvailable=0.0):
        self.log.append(self.tag)
        if self.then is not None:
            self.then(self)


def _due(mgr, t0=0.0, step=0.1 + F):
    """Schedule (first sight), then tick once past a 0.1 s delay."""
    mgr.tick(game_time=t0, real_time=t0)
    mgr.tick(game_time=t0 + step, real_time=t0 + step)


# -- the native pieces ---------------------------------------------------

def test_record_and_table_are_native_objects():
    mgr = TimeSliceProcessManager()
    p = TimeSliceProcess(manager=mgr)
    rec = vars(p)["_process_record"]
    table = vars(mgr)["_process_table"]
    assert type(rec).__name__ == "ProcessRecord"
    assert type(table).__name__ == "ProcessTable"
    assert not gc.is_tracked(rec)       # holds no Python object
    assert gc.is_tracked(table)         # owns one weakref per entry
    assert "_procs" not in vars(mgr) and "_epoch" not in vars(mgr)
    assert "_manager" not in vars(p)


@pytest.mark.parametrize("cls, names", [
    (TimeSliceProcess, ("SetPriority", "GetPriority", "SetDelay", "GetDelay",
                        "SetDelayUsesGameTime", "GetDelayUsesGameTime",
                        "Update")),
    (PythonMethodProcess, ("Update",)),
    (TimeSliceProcessManager, ("Add", "Remove", "clear", "_live", "count",
                               "tick")),
])
def test_the_methods_are_c_method_descriptors(cls, names):
    for name in names:
        assert type(vars(cls)[name]).__name__ == "method_descriptor", name


def test_the_record_cannot_be_assigned_or_deleted_as_an_attribute():
    p = TimeSliceProcess(manager=TimeSliceProcessManager())
    rec = p._process_record
    with pytest.raises(AttributeError):
        p._process_record = None
    with pytest.raises(AttributeError):
        del p._process_record
    assert vars(p)["_process_record"] is rec


def test_fields_coerce_as_the_python_bodies_did():
    p = TimeSliceProcess(manager=TimeSliceProcessManager())
    assert (p.GetPriority(), p.GetDelay(), p.GetDelayUsesGameTime()) == (2, 0.0, 1)
    assert p._next_fire is None
    p.SetPriority(2.7)
    p.SetDelay(1)
    p.SetDelayUsesGameTime(2)
    assert p.GetPriority() == 2 and type(p.GetPriority()) is int
    assert p.GetDelay() == 1.0 and type(p.GetDelay()) is float
    assert p.GetDelayUsesGameTime() == 1
    p.SetPriority(True)
    p.SetDelayUsesGameTime(False)
    assert p.GetPriority() == 1 and type(p.GetPriority()) is int
    assert p.GetDelayUsesGameTime() == 0
    assert (p._priority, p._delay, p._delay_uses_game_time) == (1, 1.0, 0)
    with pytest.raises(ValueError):
        p.SetDelay("x")                     # float("x")
    with pytest.raises(TypeError):
        p.SetDelay(None)
    with pytest.raises(ValueError):
        p.SetPriority("x")
    with pytest.raises(OverflowError):
        p.SetPriority(1 << 70)
    assert p.GetPriority() == 1


# -- lifetime ------------------------------------------------------------

def test_a_process_freed_by_refcount_is_gone_at_the_next_tick():
    mgr = TimeSliceProcessManager()
    log = []
    p = _Actor(mgr, log, "P")
    keep = _Actor(mgr, log, "K")
    mgr.tick(game_time=0.0, real_time=0.0)
    assert mgr._process_table.size == 2
    del p
    assert mgr._process_table.size == 2     # nothing walked yet
    mgr.tick(game_time=0.1 + F, real_time=0.1 + F)
    assert log == ["K"]
    assert mgr._process_table.size == 1
    assert mgr._live() == [keep]


def test_a_process_freed_by_a_collection_is_gone_at_the_next_tick():
    mgr = TimeSliceProcessManager()
    log = []
    p = _Actor(mgr, log, "P")
    p.me = p                                # only a collection frees it
    ref = weakref.ref(p)
    mgr.tick(game_time=0.0, real_time=0.0)
    del p
    assert ref() is not None
    gc.collect()
    assert ref() is None
    mgr.tick(game_time=0.1 + F, real_time=0.1 + F)
    assert log == []
    assert mgr._process_table.size == 0
    assert mgr.count() == 0


def test_the_table_shows_the_collector_one_weakref_per_entry():
    mgr = TimeSliceProcessManager()
    a = TimeSliceProcess(manager=mgr)
    b = TimeSliceProcess(manager=mgr)
    got = gc.get_referents(mgr._process_table)
    assert [type(r) for r in got] == [weakref.ref, weakref.ref]
    assert [r() for r in got] == [a, b]


def test_a_cyclic_manager_is_collected():
    mgr = TimeSliceProcessManager()
    p = _Actor(mgr, [], "P")
    p.mgr = mgr                             # process -> manager -> (weak) process
    mgr.me = mgr
    ref = weakref.ref(mgr)
    del mgr, p
    gc.collect()
    assert ref() is None


# -- S10 / S12 -----------------------------------------------------------

def test_a_removed_process_still_runs_when_it_is_in_the_due_list():
    mgr = TimeSliceProcessManager()
    log = []
    b = _Actor(mgr, log, "B", prio=3)
    a = _Actor(mgr, log, "A", prio=2, then=lambda s: mgr.Remove(b))
    _due(mgr)
    assert log == ["A", "B"]
    assert mgr._live() == [a]
    assert b._process_record.mark is None


def test_a_process_dropped_in_the_due_list_still_runs():
    mgr = TimeSliceProcessManager()
    log = []
    held = {"b": None}
    held["b"] = _Actor(mgr, log, "B", prio=3)
    ref = weakref.ref(held["b"])
    a = _Actor(mgr, log, "A", prio=2, then=lambda s: held.clear())
    _due(mgr)
    assert log == ["A", "B"]
    assert ref() is None                    # given back once it ran
    assert mgr._live() == [a]


def test_next_fire_survives_clear_and_re_add():
    mgr = TimeSliceProcessManager()
    p = _Actor(mgr, [], "P", delay=0.5)
    mgr.tick(game_time=1.0, real_time=1.0)
    assert p._next_fire == 1.5
    mgr.clear()
    assert mgr.count() == 0 and p._next_fire == 1.5
    mgr.Add(p)
    assert mgr.count() == 1 and p._next_fire == 1.5
    mgr.Remove(p)
    mgr.Add(p)
    assert p._next_fire == 1.5


def test_the_mark_names_the_table_and_its_epoch():
    mgr = TimeSliceProcessManager()
    table = mgr._process_table
    p = TimeSliceProcess(manager=mgr)
    assert p._process_record.mark == (table.serial, table.epoch)
    mgr.clear()
    assert table.epoch == 1
    mgr.Add(p)
    assert p._process_record.mark == (table.serial, 1)
    TimeSliceProcessManager().Remove(p)     # any manager clears it
    assert p._process_record.mark is None


def test_add_does_not_walk_the_table():
    mgr = TimeSliceProcessManager()
    dead = [TimeSliceProcess(manager=mgr) for _ in range(200)]
    del dead
    table = mgr._process_table
    assert table.size == 200                # dead, not yet compacted
    kept = TimeSliceProcess(manager=mgr)
    mgr.Add(kept)                           # a repeat Add is a no-op
    assert table.size == 201                # a walk would have compacted
    assert mgr.count() == 1 and table.size == 1


def test_add_sets_the_mark_before_the_weakref():
    """As the Python body (``proc._manager = mark`` before
    ``weakref.ref(proc)``): an object that cannot be weakly referenced keeps
    the mark, so a second Add returns at once."""
    import _dauntless_host as _h

    class NoWeak:
        __slots__ = ("__dict__",)

    mgr = TimeSliceProcessManager()
    x = NoWeak()
    x.__dict__["_process_record"] = _h.time_slice_record()
    with pytest.raises(TypeError):
        mgr.Add(x)
    table = mgr._process_table
    assert vars(x)["_process_record"].mark == (table.serial, table.epoch)
    assert mgr.Add(x) is None
    assert table.size == 0


def test_add_of_an_object_with_no_record_raises_type_error():
    mgr = TimeSliceProcessManager()
    with pytest.raises(TypeError):
        mgr.Add(object())
    assert mgr._process_table.size == 0


# -- the record contract ---------------------------------------------------

def test_a_record_replaced_inside_update_is_memory_safe():
    mgr = TimeSliceProcessManager()
    old = {}

    def swap(s):
        old["rec"] = vars(s)["_process_record"]
        vars(s)["_process_record"] = _fresh_record()

    p = _Actor(mgr, [], "P", delay=0.5, then=swap)
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=1.0, real_time=1.0)
    # The tick restamped the record it collected (held for the tick).
    rec = old.pop("rec")
    assert rec.next_fire == 1.5
    n = sys.getrefcount(rec)
    assert n == 2                           # `rec` and the call's argument
    # The process now reads its new record (unscheduled, delay 0).
    assert p._next_fire is None and p.GetDelay() == 0.0


def _fresh_record():
    return vars(TimeSliceProcess(manager=TimeSliceProcessManager()))[
        "_process_record"]


def test_a_record_deleted_inside_update_fails_the_next_tick_cleanly():
    mgr = TimeSliceProcessManager()
    log = []
    refs = []

    def delete(s):
        rec = vars(s).pop("_process_record")
        refs.append(sys.getrefcount(rec))   # `rec`, the argument, the tick
        del rec                             # the tick restamps it after this

    p = _Actor(mgr, log, "P", then=delete)
    _due(mgr)
    assert log == ["P"]
    assert refs == [3]
    with pytest.raises(AttributeError):
        p.GetDelay()
    with pytest.raises(AttributeError):
        mgr.tick(game_time=5.0, real_time=5.0)
    with pytest.raises(AttributeError):
        p.SetDelay(1.0)
    mgr.Remove(p)                           # a record-less process can go
    mgr.tick(game_time=6.0, real_time=6.0)


def test_a_process_whose_init_never_ran_fails_the_tick_with_attribute_error():
    mgr = TimeSliceProcessManager()
    p = TimeSliceProcess(manager=mgr)
    vars(p).clear()
    with pytest.raises(AttributeError):
        mgr.tick(game_time=0.0, real_time=0.0)


# -- refcounts and clocks ----------------------------------------------------

def test_a_tick_gives_back_every_reference_it_takes():
    mgr = TimeSliceProcessManager()
    log = []
    owner = type("O", (), {"Run": lambda self, dt: log.append(dt)})()
    a = _Actor(mgr, log, "A")
    b = PythonMethodProcess(manager=mgr)
    b.SetFunction(owner, "Run")
    b.SetDelay(0.1)
    objs = (a, b, owner, mgr, a._process_record, b._process_record,
            mgr._process_table)
    before = [sys.getrefcount(o) for o in objs]
    for i in range(5):
        mgr.tick(game_time=i * 0.2, real_time=i * 0.2)
        mgr._live()
        mgr.count()
    assert log.count("A") == 4 and log.count(0.1) == 4
    assert [sys.getrefcount(o) for o in objs] == before


def test_a_raising_update_gives_back_every_reference():
    mgr = TimeSliceProcessManager()

    def boom(_s):
        raise RuntimeError("boom")

    a = _Actor(mgr, [], "A", prio=1, then=boom)
    b = _Actor(mgr, [], "B", prio=2)
    before = [sys.getrefcount(o) for o in (a, b)]
    mgr.tick(game_time=0.0, real_time=0.0)
    with pytest.raises(RuntimeError):
        mgr.tick(game_time=1.0, real_time=1.0)
    assert a._next_fire == 0.1 and b._next_fire == 0.1  # neither restamped
    assert [sys.getrefcount(o) for o in (a, b)] == before


def test_the_clocks_are_the_ticks_arguments():
    mgr = TimeSliceProcessManager()
    clock = [0.0]

    def advance(_s):
        clock[0] += 100.0

    a = _Actor(mgr, [], "A", prio=1, delay=0.5, then=advance)
    b = _Actor(mgr, [], "B", prio=2, delay=0.5)
    mgr.tick(clock[0], clock[0])            # positional, as the AI tests do
    clock[0] = 1.0
    mgr.tick(game_time=clock[0], real_time=clock[0])
    assert clock[0] == 101.0
    assert a._next_fire == 1.5 and b._next_fire == 1.5
    with pytest.raises(TypeError):
        mgr.tick(1.0)
    with pytest.raises(TypeError):
        mgr.tick(1.0, 1.0, game_time=1.0)


def test_a_spent_one_shot_reads_inf():
    mgr = TimeSliceProcessManager()
    p = _Actor(mgr, [], "P", delay=0.0)
    mgr.tick(game_time=0.0, real_time=0.0)
    mgr.tick(game_time=F, real_time=F)
    assert math.isinf(p._next_fire)


# -- PythonMethodProcess.Update ------------------------------------------------

def test_pmp_update_derefs_a_weakref_and_skips_a_dead_or_unnamed_one():
    calls = []

    class Owner:
        def Run(self, dt):
            calls.append(dt)

    o = Owner()
    p = PythonMethodProcess(manager=TimeSliceProcessManager())
    assert p.Update() is None               # no instance, no name
    p.SetFunction(o, "Run")
    assert isinstance(vars(p)["_instance"], weakref.ref)
    p.Update()
    p.Update(0.5)
    assert calls == [0.0, 0.5]
    del o
    assert p.Update(1.0) is None
    assert calls == [0.0, 0.5]


def test_pmp_update_uses_a_non_weakref_instance_as_is_and_passes_dt_through():
    got = []

    class Strong:
        __slots__ = ()

        def Run(self, dt):
            got.append(dt)

    s = Strong()
    p = PythonMethodProcess(manager=TimeSliceProcessManager())
    p.SetFunction(s, "Run")
    assert vars(p)["_instance"] is s
    marker = object()
    p.Update(marker)
    assert got == [marker]


def test_pmp_update_reads_missing_fields_through_getattr():
    p = PythonMethodProcess(manager=TimeSliceProcessManager())
    del vars(p)["_instance"]
    with pytest.raises(AttributeError):
        p.Update()
    p._instance = None
    assert p.Update() is None


@pytest.mark.parametrize("impl", ["live", "oracle"])
def test_pmp_update_holds_the_owner_until_its_method_returns(impl):
    """The oracle's ``instance`` local keeps the owner alive for the whole
    call (8b.3 review Minor 2). A bound method does that by itself; a
    callable that is NOT bound to the owner (here a plain function stored in
    the owner's instance dict) does not, so when it drops the owner's last
    strong reference the owner must still be alive until it returns."""
    from tests.helpers import time_slice_diff as diff
    ns = diff.IMPLS[impl]()

    class Owner:
        pass

    holder = [Owner()]
    seen = []
    life = weakref.ref(holder[0])

    def run(dt):
        holder.clear()                  # the owner's last strong reference
        seen.append(life() is not None)

    holder[0].Run = run
    p = ns.PythonMethodProcess(manager=ns.TimeSliceProcessManager())
    p.SetFunction(holder[0], "Run")     # held weakly
    p.Update(0.25)
    assert seen == [True]
    assert life() is None               # and freed once the call returns
