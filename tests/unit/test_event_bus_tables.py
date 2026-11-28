"""The event handler tables are C++'s (native App layer Stage 4d, Task 5;
spec docs/superpowers/specs/2026-11-15-native-app-stage4d-event-bus-design.md
R1).

The tables (an object's instance handlers and in-flight dispatch frames, a
wrapper's instance method handlers, the manager's func and method broadcast
handlers with the method lists' dedupe index) live in native/src/host/
event_bus.cc and are reached only through public calls. Each call here is
pinned against the in-place mutation of the old Python tables it replaces
(the engine's own shapes: mission_change, ai_teardown, warp_button,
bridge_officers, host_loop, station_hostility); the differential
(tests/unit/test_event_bus_differential.py) holds the same calls to the
frozen oracle's recorded fuzz traces.
"""
from __future__ import annotations

import gc
import os
import subprocess
import sys
import types
import weakref
from pathlib import Path

import pytest

from engine.appc import events
from engine.appc.events import (
    TGEvent, TGEventHandlerObject, TGEventManager, TGPythonInstanceWrapper,
)
from engine.core.ids import unregister

_MOD = "_t5_tables_h"


@pytest.fixture(autouse=True)
def _freed_records_restored():
    """Owners freed here record their wrappers' event types in events'
    module-global _freed_types (for the next AddEvent's sweep, which these
    fresh managers never get): put both records back as they were."""
    saved = (dict(events._freed_types), dict(events._freed_carry))
    yield
    events._freed_types = saved[0]
    events._freed_carry.clear()
    events._freed_carry.update(saved[1])


@pytest.fixture
def handlers():
    """A module of named handlers (late-bound, as SDK modules are)."""
    mod = types.ModuleType(_MOD)
    mod.log = []
    for name in ("a", "b", "c", "d"):
        def h(obj, ev, _n=name):
            mod.log.append(_n)
        setattr(mod, name, h)
    sys.modules[_MOD] = mod
    yield mod
    sys.modules.pop(_MOD, None)


def _n(name):
    return "%s.%s" % (_MOD, name)


class Owner:
    def m0(self, ev):
        pass

    def m1(self, ev):
        pass


def _event(et, dest=None):
    ev = TGEvent()
    ev.SetEventType(et)
    ev.SetDestination(dest)
    return ev


# -- no Python table is left ---------------------------------------------

def test_the_tables_are_not_python_attributes():
    obj = TGEventHandlerObject()
    wrapper = TGPythonInstanceWrapper()
    mgr = TGEventManager()
    obj.AddPythonFuncHandlerForInstance(1, "m.f")
    wrapper.AddPythonMethodHandlerForInstance(1, "m0")
    mgr.AddBroadcastPythonFuncHandler(1, None, "m.f")
    mgr.AddBroadcastPythonMethodHandler(1, wrapper, "m0")
    for o, names in ((obj, ("_handlers", "_dispatch_stack")),
                     (wrapper, ("_handlers", "_dispatch_stack",
                                "_method_handlers")),
                     (mgr, ("_broadcast_handlers", "_method_handlers"))):
        for name in names:
            assert name not in vars(o), name
            with pytest.raises(AttributeError):
                getattr(o, name)
    for name in ("_HandlerList", "_reindex", "_handler_key"):
        assert not hasattr(events, name), name


# -- instance handlers ---------------------------------------------------

def test_instance_listing_is_a_copy_in_registration_order():
    obj = TGEventHandlerObject()
    assert obj.GetAllInstanceHandlers() == {}
    assert obj.GetInstanceHandlers(5) == []
    obj.AddPythonFuncHandlerForInstance(5, "m.a")
    obj.AddPythonFuncHandlerForInstance(6, "m.b")
    obj.AddPythonFuncHandlerForInstance(5, "m.c")
    assert obj.GetAllInstanceHandlers() == {5: ["m.a", "m.c"], 6: ["m.b"]}
    assert list(obj.GetAllInstanceHandlers()) == [5, 6]
    names = obj.GetInstanceHandlers(5)
    assert names == ["m.a", "m.c"]
    names.append("m.z")                       # a copy: the table is unchanged
    obj.GetAllInstanceHandlers()[6].append("m.z")
    assert obj.GetAllInstanceHandlers() == {5: ["m.a", "m.c"], 6: ["m.b"]}
    obj.RemoveHandlerForInstance(5, "m.a")
    assert obj.GetInstanceHandlers(5) == ["m.c"]
    obj.RemoveHandlerForInstance(5, "m.c")
    # The type stays, with an empty list (as the old dict's did).
    assert obj.GetAllInstanceHandlers() == {5: [], 6: ["m.b"]}
    obj.RemoveAllInstanceHandlers()
    assert obj.GetAllInstanceHandlers() == {}


def test_oldest_instance_handler_is_inserted_first_and_runs_last(handlers):
    """warp_button.ensure_engine_step's shape: `chain.remove(name)` when
    present, then `chain.insert(0, name)` -- the OLDEST handler, which the
    LIFO chain runs last."""
    btn = TGEventHandlerObject()
    btn.AddOldestPythonFuncHandlerForInstance(7, _n("a"))       # none yet
    assert btn.GetInstanceHandlers(7) == [_n("a")]
    btn.AddPythonFuncHandlerForInstance(7, _n("b"))
    btn.AddPythonFuncHandlerForInstance(7, _n("c"))
    btn.AddOldestPythonFuncHandlerForInstance(7, _n("c"))        # moved
    assert btn.GetInstanceHandlers(7) == [_n("c"), _n("a"), _n("b")]
    btn.AddOldestPythonFuncHandlerForInstance(7, _n("c"))        # in place
    assert btn.GetInstanceHandlers(7) == [_n("c"), _n("a"), _n("b")]
    handlers.b = lambda obj, ev: (handlers.log.append("b"),
                                  obj.CallNextHandler(ev))
    handlers.a = lambda obj, ev: (handlers.log.append("a"),
                                  obj.CallNextHandler(ev))
    btn.ProcessEvent(_event(7, btn))
    assert handlers.log == ["b", "a", "c"]


def test_dispatch_depth_counts_the_frames_in_flight(handlers):
    obj = TGEventHandlerObject()
    seen = []

    def outer(o, ev):
        seen.append(o.GetDispatchDepth())
        if len(seen) == 1:
            o.ProcessEvent(_event(8, o))
    handlers.a = outer
    obj.AddPythonFuncHandlerForInstance(8, _n("a"))
    assert obj.GetDispatchDepth() == 0
    obj.ProcessEvent(_event(8, obj))
    assert seen == [1, 2]
    assert obj.GetDispatchDepth() == 0


def test_wrapper_method_listing():
    wrapper = TGPythonInstanceWrapper()
    assert wrapper.GetAllInstanceMethodHandlers() == {}
    wrapper.AddPythonMethodHandlerForInstance(3, "m0")
    wrapper.AddPythonMethodHandlerForInstance(3, "m1")
    listed = wrapper.GetAllInstanceMethodHandlers()
    assert listed == {3: ["m0", "m1"]}
    listed[3].clear()
    assert wrapper.GetAllInstanceMethodHandlers() == {3: ["m0", "m1"]}
    # Its own table, apart from the func-handler one it inherits.
    assert wrapper.GetAllInstanceHandlers() == {}


def test_instance_handlers_helper_duck_types():
    """events.instance_handlers: the public listing for anything that has
    one (a test double may define its own), [] for anything else."""
    obj = TGEventHandlerObject()
    obj.AddPythonFuncHandlerForInstance(9, "m.a")
    assert events.instance_handlers(obj, 9) == ["m.a"]
    assert events.instance_handlers(obj, 10) == []
    assert events.instance_handlers(object(), 9) == []
    assert events.instance_handlers(None, 9) == []

    class Double:
        def GetInstanceHandlers(self, et):
            return ["d.%d" % et]
    assert events.instance_handlers(Double(), 4) == ["d.4"]


# -- broadcast handlers --------------------------------------------------

def test_broadcast_listing_holds_the_stored_entries():
    mgr = TGEventManager()
    target = Owner()
    nowk = 5                          # not weakly referenceable: held as is
    w = TGPythonInstanceWrapper()
    mgr.AddBroadcastPythonFuncHandler(1, None, "m.a")
    mgr.AddBroadcastPythonFuncHandler(1, w, "m.b", target)
    mgr.AddBroadcastPythonFuncHandler(2, None, "m.c", nowk)
    funcs = mgr.GetBroadcastHandlers()
    assert list(funcs) == [1, 2]
    assert funcs[1][0] == (None, "m.a", None)
    dest, name, filt = funcs[1][1]
    assert dest is w and name == "m.b"
    assert type(filt) is weakref.ref and filt() is target
    assert funcs[2] == [(None, "m.c", 5)]
    funcs[1].clear()                                  # a copy
    assert len(mgr.GetBroadcastHandlers()[1]) == 2
    mgr.AddBroadcastPythonMethodHandler(1, w, "m0")
    mgr.AddBroadcastPythonMethodHandler(1, w, "m1", target)
    methods = mgr.GetBroadcastMethodHandlers()
    assert [(e[0], e[1]) for e in methods[1]] == [(w, "m0"), (w, "m1")]
    assert methods[1][0][2] is None and methods[1][1][2]() is target


def test_method_index_listing():
    mgr = TGEventManager()
    w = TGPythonInstanceWrapper()
    target = Owner()
    assert mgr.GetBroadcastMethodIndex(1) is None
    mgr.AddBroadcastPythonMethodHandler(1, w, "m0")
    mgr.AddBroadcastPythonMethodHandler(1, w, "m1", target)
    length, index, pruned = mgr.GetBroadcastMethodIndex(1)
    entries = mgr.GetBroadcastMethodHandlers()[1]
    assert length == 2 and pruned == 0
    assert index == {(id(w), "m0", None): entries[0],
                     (id(w), "m1", id(target)): entries[1]}
    index.clear()                                     # a copy
    assert len(mgr.GetBroadcastMethodIndex(1)[1]) == 2


def test_remove_all_broadcast_handlers():
    mgr = TGEventManager()
    w = TGPythonInstanceWrapper()

    def fill():
        for et in (1, 2):
            mgr.AddBroadcastPythonFuncHandler(et, None, "m.a")
            mgr.AddBroadcastPythonMethodHandler(et, w, "m0")
    fill()
    mgr.RemoveAllBroadcastHandlers()
    assert mgr.GetBroadcastHandlers() == {}
    assert mgr.GetBroadcastMethodHandlers() == {}
    fill()
    mgr.RemoveAllBroadcastHandlers(funcs=False)       # the method table only
    assert list(mgr.GetBroadcastHandlers()) == [1, 2]
    assert mgr.GetBroadcastMethodHandlers() == {}
    fill()
    mgr.RemoveAllBroadcastHandlers(methods=False)     # the func table only
    assert mgr.GetBroadcastHandlers() == {}
    assert list(mgr.GetBroadcastMethodHandlers()) == [1, 2]
    fill()
    # Given types: those keys go (the old `.pop(et, None)`), absent ones
    # are fine, the rest stay.
    mgr.RemoveAllBroadcastHandlers(1, 99)
    assert list(mgr.GetBroadcastHandlers()) == [2]
    assert list(mgr.GetBroadcastMethodHandlers()) == [2]
    assert mgr.GetBroadcastMethodIndex(1) is None
    with pytest.raises(TypeError):
        mgr.RemoveAllBroadcastHandlers(bogus=True)


def test_remove_broadcast_handlers_if_filters_in_place():
    """mission_change._drop_event_handlers / ai_teardown's shape:
    `handlers[:] = [h for h in handlers if not test(h)]` over every list
    of the table, the predicate called with (owner, name) in table order."""
    mgr = TGEventManager()
    a, b = TGEventHandlerObject(), TGEventHandlerObject()
    wa, wb = TGPythonInstanceWrapper(), TGPythonInstanceWrapper()
    mgr.AddBroadcastPythonFuncHandler(1, a, "m.a")
    mgr.AddBroadcastPythonFuncHandler(1, b, "m.b")
    mgr.AddBroadcastPythonFuncHandler(2, a, "m.c")
    mgr.AddBroadcastPythonMethodHandler(1, wa, "m0")
    mgr.AddBroadcastPythonMethodHandler(1, wb, "m1")
    asked = []

    def drop_a(owner, name):
        asked.append(name)
        return owner is a
    mgr.RemoveBroadcastHandlersIf(funcs=drop_a)
    assert asked == ["m.a", "m.b", "m.c"]
    assert mgr.GetBroadcastHandlers() == {1: [(b, "m.b", None)], 2: []}
    assert len(mgr.GetBroadcastMethodHandlers()[1]) == 2   # untouched
    mgr.RemoveBroadcastHandlersIf(methods=lambda w, m: w is wb)
    assert [e[0] for e in mgr.GetBroadcastMethodHandlers()[1]] == [wa]
    assert len(mgr.GetBroadcastHandlers()[1]) == 1         # untouched


def test_remove_if_leaves_the_dedupe_index_to_be_rebuilt():
    """The filter does not touch the index: out of step with the shorter
    list, it is rebuilt on the next registration, exactly as after the old
    outside in-place filter."""
    mgr = TGEventManager()
    w0, w1 = TGPythonInstanceWrapper(), TGPythonInstanceWrapper()
    mgr.AddBroadcastPythonMethodHandler(1, w0, "m0")
    mgr.AddBroadcastPythonMethodHandler(1, w1, "m0")
    mgr.RemoveBroadcastHandlersIf(methods=lambda w, m: w is w1)
    length, index, pruned = mgr.GetBroadcastMethodIndex(1)
    assert (length, len(index), pruned) == (2, 2, 0)      # stale, as before
    mgr.AddBroadcastPythonMethodHandler(1, w0, "m0")      # rebuilt: deduped
    length, index, pruned = mgr.GetBroadcastMethodIndex(1)
    assert (length, len(index), pruned) == (1, 1, 1)
    assert len(mgr.GetBroadcastMethodHandlers()[1]) == 1


def test_remove_if_predicate_error_leaves_that_list_and_propagates():
    mgr = TGEventManager()
    a = TGEventHandlerObject()
    mgr.AddBroadcastPythonFuncHandler(1, a, "m.a")
    mgr.AddBroadcastPythonFuncHandler(2, a, "m.b")
    mgr.AddBroadcastPythonFuncHandler(2, a, "m.c")

    def boom(owner, name):
        if name == "m.c":
            raise KeyError(name)
        return True
    with pytest.raises(KeyError):
        mgr.RemoveBroadcastHandlersIf(funcs=boom)
    # Type 1 was filtered before type 2 raised; type 2 is as it was.
    assert mgr.GetBroadcastHandlers() == {
        1: [], 2: [(a, "m.b", None), (a, "m.c", None)]}


# -- the tables and the cyclic GC ----------------------------------------

def test_a_cycle_through_the_tables_is_collected():
    """manager -> its method table -> wrapper -> (strong) owner -> manager:
    every edge the C++ tables hold is visible to the cyclic GC, so the
    cycle goes with gc.collect (a table the GC could not see would keep it
    alive for good)."""
    gc_was = gc.isenabled()
    gc.disable()
    try:
        mgr = TGEventManager()
        unregister(mgr.GetObjID())          # the id registry holds it strongly
        owner = Owner()
        owner.mgr = mgr                     # the owner holds the manager ...
        wrapper = TGPythonInstanceWrapper()
        wrapper.SetPyWrapper(owner)         # ... strongly held by the wrapper
        mgr.AddBroadcastPythonMethodHandler(1, wrapper, "m0", owner)
        mgr.AddBroadcastPythonFuncHandler(1, wrapper, "m.a")
        obj = TGEventHandlerObject()
        unregister(obj.GetObjID())
        obj.AddPythonFuncHandlerForInstance(1, "m.a")
        obj.me = obj
        refs = [weakref.ref(x) for x in (mgr, owner, wrapper, obj)]
        del mgr, owner, wrapper, obj
        assert all(r() is not None for r in refs)     # only the cycle holds
        gc.collect()
        assert [r() for r in refs] == [None] * 4
    finally:
        if gc_was:
            gc.enable()


def test_a_frame_cycle_during_dispatch_is_collected(handlers):
    """An event held by its own handler object while a frame is on that
    object's stack: once the dispatch returns, the cycle is collectable."""
    gc_was = gc.isenabled()
    gc.disable()
    try:
        obj = TGEventHandlerObject()
        unregister(obj.GetObjID())
        handlers.a = lambda o, ev: setattr(o, "held", ev)
        obj.AddPythonFuncHandlerForInstance(1, _n("a"))
        ev = _event(1, obj)
        unregister(ev.GetObjID())
        obj.ProcessEvent(ev)
        refs = [weakref.ref(obj), weakref.ref(ev)]
        del obj, ev
        gc.collect()
        assert [r() for r in refs] == [None, None]
    finally:
        if gc_was:
            gc.enable()


def test_no_leak_over_many_registrations():
    """Registration churn on a fresh manager and handler objects frees all
    of them (a leak probe: refcounts the C++ tables take are given back)."""
    gc.collect()
    before = len(gc.get_objects())
    for _ in range(300):
        mgr = TGEventManager()
        unregister(mgr.GetObjID())
        obj = TGEventHandlerObject()
        unregister(obj.GetObjID())
        w = TGPythonInstanceWrapper()
        o = Owner()
        o.pEventHandler = w
        w.SetPyWrapper(o)
        for et in (1, 2, 3):
            mgr.AddBroadcastPythonFuncHandler(et, obj, "m.a", o)
            mgr.AddBroadcastPythonMethodHandler(et, w, "m0", obj)
            obj.AddPythonFuncHandlerForInstance(et, "m.b")
            obj.AddOldestPythonFuncHandlerForInstance(et, "m.c")
            w.AddPythonMethodHandlerForInstance(et, "m1")
        mgr.GetBroadcastHandlers()
        mgr.GetBroadcastMethodIndex(1)
        mgr.RemoveBroadcastHandler(1, w, "m0", obj)
        mgr.RemoveBroadcastHandlersIf(funcs=lambda d, n: d is obj)
        mgr.RemoveAllBroadcastHandlers(2)
        del mgr, obj, w, o
    gc.collect()
    assert len(gc.get_objects()) - before < 50


_UNREGISTERED = """
import _dauntless_host as h

class M:
    pass

h.install_fixed_getter(M, "AddBroadcastPythonFuncHandler",
                       "TGEventManager.AddBroadcastPythonFuncHandler", "t")
try:
    M().AddBroadcastPythonFuncHandler(1, None, "m.a")
except SystemError as e:
    print("before event_bus_register" in str(e))
"""


def test_a_registration_before_the_bus_is_registered_raises():
    """A bus call that reads events' globals before event_bus_register
    (events.py registers at its own import, so unreachable in the engine)
    raises SystemError, as AddEvent does, instead of dereferencing the
    missing namespace (final review 2: load_global's null check). In a
    child interpreter that never imports events."""
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root / "build" / "python")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    r = subprocess.run([sys.executable, "-X", "faulthandler", "-c", _UNREGISTERED],
                       cwd=root, env=env, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    assert r.stdout.strip().splitlines()[-1] == "True"
