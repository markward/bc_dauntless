"""FloatRangeWatcher is a native type (T20 slice 20-W; Ruling T10-2 M1,
CPA-2; native/src/host/watcher_native.h).

Pins: the Python accessor layer (`_WatchedValue`, `_maybe_adopted`,
`_guard`) and the Python crossing logic (`_update_queued`, `_fire_crossed`,
`_crossed`, `_fire`, `_resolve_manager`) are gone; the class derives the C
base `_dauntless_host.FloatRangeWatcherBase` and its SDK methods are the
method table's C functions (AddRangeCheck, RemoveRangeCheck,
GetWatchedVariable; `_update` an EXTENSION); the checks, the id counter,
the event manager, the owner and the adoption are the C struct's
(tests/helpers/watcher_members.py reads and writes them); a crossing walks
a snapshot of the checks in insertion order, stamps the NEW value and posts
through the watcher's manager (else App.g_kEventManager), and on the
non-deferred path writes the value only after the fire; every write checks
the main thread first; the TEST-ONLY fire observer stands in for the walk.
"""
import gc
import sys
import threading
import weakref

import pytest

import App
import _dauntless_host as _h

from engine.appc import effect_queue as eq
from engine.appc import float_range_watcher as frw_mod
from engine.appc.events import TGEventManager, TGPythonInstanceWrapper
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.subsystems import ShieldSubsystem
from tests.helpers import event_posts, watcher_members


class _Evt:
    def __init__(self, name):
        self.name = name
        self.v = None

    def SetFloat(self, v):
        self.v = v


class _Mgr:
    def __init__(self):
        self.fired = []

    def AddEvent(self, evt):
        self.fired.append((evt.name, evt.v))


class _Rec:
    """A real TGEventManager (`.em`) whose posts are recorded in `.fired`
    IN PLACE of delivery, as `_Mgr`'s AddEvent recorded them (CPA-80, T20
    slice 20-Z2: a crossing posts to an App event manager only; `_Mgr`
    stays where a manager is only stored and read back). `on_post(evt)`
    runs after the record."""

    def __init__(self, mp, on_post=None):
        self.fired = []
        self._on_post = on_post
        self.em = TGEventManager()
        self.arm(mp)

    def arm(self, mp):
        event_posts.intercept(mp, self._post, self.em)

    def _post(self, evt):
        self.fired.append((evt.name, evt.v))
        if self._on_post is not None:
            self._on_post(evt)


def _off_main(fn):
    errs = []

    def run():
        try:
            fn()
        except Exception as e:      # noqa: BLE001 (the thread reports it)
            errs.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return errs


# ── The Python layer is gone ────────────────────────────────────────────────

def test_the_python_accessor_layer_is_gone():
    for name in ("_WatchedValue", "_maybe_adopted", "_guard"):
        assert not hasattr(frw_mod, name), name
    for name in ("_update_queued", "_fire_crossed", "_crossed", "_fire",
                 "_resolve_manager", "_value", "_owner", "_cond_owner",
                 "_cond_which", "_watch_owner", "_watch_index"):
        assert not hasattr(FloatRangeWatcher, name), name


def test_the_class_derives_the_native_base():
    assert issubclass(FloatRangeWatcher, _h.FloatRangeWatcherBase)
    assert App.FloatRangeWatcher is FloatRangeWatcher
    assert (FloatRangeWatcher.FRW_ABOVE, FloatRangeWatcher.FRW_BELOW,
            FloatRangeWatcher.FRW_BOTH) == (1, 2, 3)


@pytest.mark.parametrize("name", ["AddRangeCheck", "RemoveRangeCheck",
                                  "GetWatchedVariable", "_update"])
def test_each_method_is_the_tables_c_function(name):
    d = vars(FloatRangeWatcher)[name]
    assert type(d).__name__ == "method_descriptor", name
    assert _h.method_getter_target(d) == (
        FloatRangeWatcher, name, "fixed:FloatRangeWatcher." + name)


def test_a_fresh_watcher_is_its_struct():
    mgr = _Mgr()
    w = FloatRangeWatcher(0.5, event_manager=mgr)
    assert watcher_members.get(w) == {
        "value": 0.5, "has_value": True, "checks": {}, "next_id": 1,
        "event_manager": mgr, "owner": None, "cond_owner": None,
        "cond_which": None, "watch_owner": None, "watch_index": None}
    assert "_value" not in vars(w) and "_checks" not in vars(w)


def test_the_constructor_keywords_and_conversions():
    owner = object()
    w = FloatRangeWatcher(initial_value="0.25", owner=owner)
    m = watcher_members.get(w)
    assert m["value"] == 0.25 and m["owner"] is owner
    assert m["event_manager"] is None
    assert FloatRangeWatcher().GetWatchedVariable() == 0.0
    with pytest.raises((TypeError, ValueError)):
        FloatRangeWatcher("nope")


# ── AddRangeCheck / RemoveRangeCheck ────────────────────────────────────────

def test_add_range_check_numbers_its_checks_in_order():
    w = FloatRangeWatcher(1.0)
    e1, e2 = _Evt("a"), _Evt("b")
    assert w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, e1) == 1
    assert w.AddRangeCheck("0.25", 1.9, e2) == 2
    m = watcher_members.get(w)
    assert m["checks"] == {1: (0.5, 2, e1), 2: (0.25, 1, e2)}
    assert list(m["checks"]) == [1, 2] and m["next_id"] == 3


def test_a_bad_threshold_still_takes_an_id():
    """`check_id = self._next_id; self._next_id += 1` ran before the
    tuple's float(threshold): a refused check still used its id."""
    w = FloatRangeWatcher(1.0)
    with pytest.raises(ValueError):
        w.AddRangeCheck("x", 1, None)
    with pytest.raises(ValueError):
        w.AddRangeCheck(0.5, "x", None)
    assert watcher_members.get(w)["next_id"] == 3
    assert watcher_members.get(w)["checks"] == {}
    assert w.AddRangeCheck(0.5, 1, None) == 3


def test_remove_range_check_pops_by_key_and_ignores_an_absent_one():
    w = FloatRangeWatcher(1.0)
    a = w.AddRangeCheck(0.5, 1, None)
    b = w.AddRangeCheck(0.6, 1, None)
    c = w.AddRangeCheck(0.7, 1, None)
    w.RemoveRangeCheck(99)
    w.RemoveRangeCheck("1")
    w.RemoveRangeCheck(float(b))          # 2.0 == 2: the dict's key
    assert list(watcher_members.get(w)["checks"]) == [a, c]
    w.RemoveRangeCheck(True)              # True == 1
    assert list(watcher_members.get(w)["checks"]) == [c]
    with pytest.raises(TypeError):
        w.RemoveRangeCheck([c])           # unhashable, as dict.pop
    assert list(watcher_members.get(w)["checks"]) == [c]


def test_the_methods_take_no_keywords():
    w = FloatRangeWatcher(1.0)
    with pytest.raises(TypeError):
        w.AddRangeCheck(threshold=0.5, direction=1, pEvent=None)


# ── The crossing ────────────────────────────────────────────────────────────

def test_a_crossing_stamps_the_new_value_and_posts_through_the_manager(
        monkeypatch):
    mgr = _Rec(monkeypatch)
    w = FloatRangeWatcher(1.0, event_manager=mgr.em)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("below"))
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_ABOVE, _Evt("above"))
    w.AddRangeCheck(0.5, 7, _Evt("other"))          # unknown: either way
    w._update(0.25)
    w._update(0.25)                                 # no crossing
    w._update(0.75)
    assert mgr.fired == [("below", 0.25), ("other", 0.25),
                         ("above", 0.75), ("other", 0.75)]


def test_no_manager_posts_through_the_global_one(monkeypatch):
    mgr = _Rec(monkeypatch)
    monkeypatch.setattr(App, "g_kEventManager", mgr.em)
    w = FloatRangeWatcher(1.0)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, _Evt("e"))
    w._update(0.0)
    assert mgr.fired == [("e", 0.0)]
    monkeypatch.setattr(App, "g_kEventManager", None)
    evt = _Evt("quiet")
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, evt)
    w._update(1.0)                                  # stamped, no post
    assert evt.v == 1.0 and mgr.fired == [("e", 0.0)]


def test_a_real_event_reaches_its_handler():
    captured = []

    class Spy:
        def OnCross(self, pEvent):
            captured.append(pEvent.GetFloat())
    spy = Spy()
    dest = TGPythonInstanceWrapper()
    dest.SetPyWrapper(spy)
    dest.AddPythonMethodHandlerForInstance(777, "OnCross")
    w = FloatRangeWatcher(0.5, event_manager=TGEventManager())
    ev = App.TGFloatEvent_Create()
    ev.SetEventType(777)
    ev.SetDestination(dest)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, ev)
    w._update(0.4)
    assert captured == [0.4]


def test_the_fire_walks_a_snapshot_of_the_checks(monkeypatch):
    """A handler that removes a later check (or adds one) mid-fire does not
    change the walk: every check registered when the fire began is tested,
    a new one is not (the deleted `list(self._checks.values())`)."""
    w = FloatRangeWatcher(1.0)

    def on_post(evt):
        if evt.name == "first":
            w.RemoveRangeCheck(second)
            w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, _Evt("late"))
    mgr = _Rec(monkeypatch, on_post)
    watcher_members.put(w, event_manager=mgr.em)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, _Evt("first"))
    second = w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, _Evt("second"))
    w._update(0.0)
    assert [name for name, _v in mgr.fired] == ["first", "second"]


def test_a_handler_reads_the_old_value_during_the_fire(monkeypatch):
    """The non-deferred path fires THEN writes the value: a handler asking
    GetWatchedVariable() mid-fire reads the old value."""
    w = FloatRangeWatcher(1.0)
    seen = []
    mgr = _Rec(monkeypatch, lambda evt: seen.append(w.GetWatchedVariable()))
    watcher_members.put(w, event_manager=mgr.em)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))
    w._update(0.25)
    assert seen == [1.0] and w.GetWatchedVariable() == 0.25


def test_a_handler_error_propagates_and_the_value_is_not_written(
        monkeypatch):
    w = FloatRangeWatcher(1.0)

    def boom(evt):
        raise RuntimeError("handler boom")
    watcher_members.put(w, event_manager=_Rec(monkeypatch, boom).em)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))
    with pytest.raises(RuntimeError, match="handler boom"):
        w._update(0.25)
    assert w.GetWatchedVariable() == 1.0


def test_an_owned_watcher_defers_inside_the_scope(monkeypatch):
    mgr = _Rec(monkeypatch)
    w = FloatRangeWatcher(1.0, event_manager=mgr.em, owner=object())
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("below"))
    with eq.scope():
        w._update(0.25)
        assert w.GetWatchedVariable() == 0.25 and mgr.fired == []
        taken = _h.combat_effect_take()
        assert [(k, ops) for k, _n, ops in taken] == [(eq.WATCH, (w, 1.0, 0.25))]
        eq.post(eq.WATCH, w, 1.0, 0.25)
    assert mgr.fired == [("below", 0.25)]


def test_an_unvalued_watcher_with_checks_raises_on_update():
    w = FloatRangeWatcher(1.0)
    watcher_members.put(w, has_value=False)
    with pytest.raises(AttributeError, match="_value"):
        w.GetWatchedVariable()
    w._update(0.5)                         # no checks: the write only
    assert w.GetWatchedVariable() == 0.5
    watcher_members.put(w, has_value=False)
    w.AddRangeCheck(0.25, 1, None)
    with pytest.raises(AttributeError, match="_value"):
        w._update(0.5)


# ── Option A: native callers call the C body ───────────────────────────────

def test_set_current_shields_calls_the_c_update_not_a_patch(monkeypatch):
    gen = ShieldSubsystem("Shields")
    gen.SetMaxShields(0, 100.0)
    calls = []
    monkeypatch.setattr(FloatRangeWatcher, "_update",
                        lambda self, v: calls.append(v))
    gen.SetCurrentShields(0, 50.0)
    assert calls == []
    assert gen.GetShieldWatcher(0).GetWatchedVariable() == \
        gen.GetSingleShieldPercentage(0)
    gen.SetCurrentShields(0, 25.0)
    assert calls == []
    assert gen.GetShieldWatcher(0).GetWatchedVariable() == \
        gen.GetSingleShieldPercentage(0)


def test_a_crossing_makes_no_observed_app_call():
    """CPA-55 / CPA-66(1): the deleted `mgr.AddEvent(pEvent)` was a plain
    attribute call the TEST-ONLY App-call observer never saw; the C walk
    calls the manager's C AddEvent directly (call_fixed), so an observed AI
    walk records what it did."""
    captured = []

    class Spy:
        def OnCross(self, pEvent):
            captured.append(pEvent.GetFloat())
    spy = Spy()
    dest = TGPythonInstanceWrapper()
    dest.SetPyWrapper(spy)
    dest.AddPythonMethodHandlerForInstance(778, "OnCross")
    w = FloatRangeWatcher(1.0, event_manager=TGEventManager())
    ev = App.TGFloatEvent_Create()
    ev.SetEventType(778)
    ev.SetDestination(dest)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, ev)
    seen = []

    def observer(obj, name, args, body):
        seen.append(name)
        return body(obj, *args)
    _h.method_table_set_call_observer(observer)
    try:
        w._update(0.25)
    finally:
        _h.method_table_set_call_observer(None)
    assert captured == [0.25] and seen == []


def test_a_watch_delivery_of_no_watcher_raises():
    """WATCH names a watcher, or a cannon whose `_charge_watcher` slot is
    read now: a slot holding no watcher raises TypeError (its attribute is
    never asked)."""
    class Cannon:
        pass
    cannon = Cannon()
    cannon._charge_watcher = type("Duck", (), {
        "_fire_crossed": lambda self, o, n: None})()
    with pytest.raises(TypeError, match="FloatRangeWatcher"):
        _h.effect_deliver_now(eq.WATCH, cannon, 1.0, 0.0)
    with pytest.raises(AttributeError, match="_charge_watcher"):
        _h.effect_deliver_now(eq.WATCH, object(), 1.0, 0.0)


# ── The fire observer seam (TEST ONLY) ─────────────────────────────────────

def test_the_fire_observer_stands_in_for_the_walk(monkeypatch):
    mgr = _Rec(monkeypatch)
    w = FloatRangeWatcher(1.0, event_manager=mgr.em)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))
    seen = []
    _h.watcher_set_fire_observer(
        lambda ww, o, n, body: seen.append((ww, o, n)))
    try:
        w._update(0.25)
        assert seen == [(w, 1.0, 0.25)] and mgr.fired == []
        _h.watcher_set_fire_observer(
            lambda ww, o, n, body: (seen.append("body"), body()))
        w._update(1.0)
        w._update(0.1)
    finally:
        _h.watcher_set_fire_observer(None)
    assert seen[1:] == ["body", "body"] and mgr.fired == [("e", 0.1)]


def test_the_fire_observer_can_raise():
    w = FloatRangeWatcher(1.0, event_manager=_Mgr())
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))

    def boom(ww, o, n, body):
        raise RuntimeError("watcher boom")
    _h.watcher_set_fire_observer(boom)
    try:
        with pytest.raises(RuntimeError, match="watcher boom"):
            w._update(0.25)
    finally:
        _h.watcher_set_fire_observer(None)


def test_the_fire_observer_is_a_cleared_test_seam(monkeypatch):
    """The seam clear between tests disarms it: armed, cleared, a crossing
    then delivers with no observer (T20 slice 20-Xa; 20-W review Y M-4:
    the list-membership check alone never saw a clear)."""
    from tests.helpers import in_flight
    mgr = _Rec(monkeypatch)
    w = FloatRangeWatcher(1.0, event_manager=mgr.em)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))
    seen = []
    _h.watcher_set_fire_observer(lambda ww, o, n, body: seen.append(n))
    try:
        in_flight.clear_test_seams()
        mgr.arm(monkeypatch)        # the clear took the post observer too
        w._update(0.25)
    finally:
        _h.watcher_set_fire_observer(None)
    assert seen == [] and mgr.fired == [("e", 0.25)]


# ── The main-thread rule ────────────────────────────────────────────────────

@pytest.mark.parametrize("write", ["add", "remove", "update", "put"])
def test_an_off_main_write_of_any_watcher_is_refused_first(write):
    w = FloatRangeWatcher(1.0)
    cid = w.AddRangeCheck(0.5, 1, None)
    before = watcher_members.get(w)
    calls = {"add": lambda: w.AddRangeCheck(0.3, 1, None),
             "remove": lambda: w.RemoveRangeCheck(cid),
             "update": lambda: w._update(0.9),
             "put": lambda: watcher_members.put(w, value=0.9)}
    errs = _off_main(calls[write])
    assert [type(e) for e in errs] == [RuntimeError], errs
    assert "nothing was written" in str(errs[0])
    assert watcher_members.get(w) == before


def test_reads_are_allowed_off_main():
    w = FloatRangeWatcher(0.75)
    got = []
    errs = _off_main(lambda: got.append(w.GetWatchedVariable()))
    assert errs == [] and got == [0.75]


# ── The TEST-ONLY raw writer ────────────────────────────────────────────────

def test_put_refuses_the_checks_and_the_adoption():
    w = FloatRangeWatcher(1.0)
    for key in ("checks", "cond_owner", "cond_which", "watch_owner",
                "watch_index", "nonsense"):
        with pytest.raises(TypeError):
            watcher_members.put(w, **{key: 1})


def test_put_counts_a_value_it_cannot_hold():
    from engine.appc import native_combat as nc
    w = FloatRangeWatcher(1.0)
    before = nc.setter_refusals().get("value", 0)
    with pytest.raises(TypeError, match="value cannot hold 'str'"):
        watcher_members.put(w, value="0.5")
    with pytest.raises(TypeError, match="next_id cannot hold 'float'"):
        watcher_members.put(w, next_id=1.5)
    assert nc.setter_refusals().get("value", 0) == before + 1
    assert watcher_members.get(w)["value"] == 1.0


def test_put_writes_no_side_effect():
    mgr = _Mgr()
    w = FloatRangeWatcher(1.0, event_manager=mgr)
    w.AddRangeCheck(0.5, 1, _Evt("e"))
    watcher_members.put(w, value=0.0, next_id=40, owner=None)
    assert mgr.fired == []
    assert watcher_members.get(w)["next_id"] == 40
    assert w.AddRangeCheck(0.5, 1, None) == 40


# ── GC (W-7) ────────────────────────────────────────────────────────────────

def test_a_cycle_through_the_struct_is_collected():
    class Owner:
        pass
    o = Owner()
    w = FloatRangeWatcher(1.0, owner=o, event_manager=o)
    ev = _Evt("e")
    ev.w = w
    w.AddRangeCheck(0.5, 1, ev)
    o.w = w
    ref = weakref.ref(w)
    del o, w, ev
    gc.collect()
    assert ref() is None


def test_the_struct_holds_its_event():
    w = FloatRangeWatcher(1.0)
    ev = _Evt("e")
    r = weakref.ref(ev)
    w.AddRangeCheck(0.5, 1, ev)
    del ev
    gc.collect()
    assert r() is not None
    w.RemoveRangeCheck(1)
    gc.collect()
    assert r() is None


def test_copy_and_pickle_are_refused():
    import copy
    import pickle
    w = FloatRangeWatcher(1.0)
    with pytest.raises(TypeError):
        copy.copy(w)
    with pytest.raises(TypeError):
        pickle.dumps(w)


# ── CPA-66: the read copies the struct before it allocates ─────────────────

@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_read_is_the_struct_before_any_python_runs():
    w = FloatRangeWatcher(1.0)
    first, second = _Evt("first"), _Evt("second")
    w.AddRangeCheck(0.5, 1, first)
    w.AddRangeCheck(0.25, 2, second)
    was_mgr, now_mgr = _Mgr(), _Mgr()
    watcher_members.put(w, event_manager=was_mgr)
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            w.RemoveRangeCheck(1)
            for _ in range(64):
                w.AddRangeCheck(0.75, 3, None)
            watcher_members.put(w, event_manager=now_mgr, value=9.0)

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_lists = [[i] for i in range(5000)]
        hold_tuples = [(float(i), i, None) for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.watcher_members(w)
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
    del hold, hold_lists, hold_tuples
    assert ran == ["start"]
    assert got["checks"] == {1: (0.5, 1, first), 2: (0.25, 2, second)}
    assert got["event_manager"] is was_mgr and got["value"] == 1.0
    now = watcher_members.get(w)
    assert 1 not in now["checks"] and len(now["checks"]) == 65
    assert now["event_manager"] is now_mgr


def test_re_calling_init_on_a_live_watcher_is_refused_off_main_first():
    """`w.__init__(...)` again on a live watcher would empty its checks and
    rewrite its owner and manager: off the main thread it is refused FIRST,
    nothing written (T20 slice 20-Xa; 20-W review X m1). A fresh watcher's
    first __init__ writes only the new object."""
    for mgr in (_Mgr(), None):
        w = FloatRangeWatcher(1.0, event_manager=mgr)
        w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))
        before = watcher_members.get(w)
        errs = _off_main(lambda: w.__init__(0.25))
        assert [type(e) for e in errs] == [RuntimeError], errs
        assert "main thread" in str(errs[0])
        assert watcher_members.get(w) == before
    # With an owner passed: the body's FIRST write (the owner) must not
    # land either (pre-value: no owner; 20-Xa fix round 1, reviews X I-4 /
    # Y I-3 (b), Y's probe).
    class _Owner:
        pass
    w = FloatRangeWatcher(1.0, event_manager=_Mgr())
    before = watcher_members.get(w)
    assert before["owner"] is None
    errs = _off_main(lambda: w.__init__(0.25, None, _Owner()))
    assert [type(e) for e in errs] == [RuntimeError], errs
    assert watcher_members.get(w) == before
    fresh = []
    assert _off_main(lambda: fresh.append(FloatRangeWatcher(2.0))) == []
    w.__init__(0.25)                        # the main thread still can
    assert w.GetWatchedVariable() == 0.25


# ── CPA-80: a crossing posts to an App event manager only ──────────────────

def test_a_crossing_refuses_a_manager_no_app_class_declares():
    """CPA-80 (T20 slice 20-Z2 A2): the FloatRangeWatcher post's stand-in
    arm is gone. A crossing whose manager no App class declares AddEvent on
    is a TypeError naming the manager's type; its AddEvent is never called
    and (the non-deferred path fires, then writes) the value is not
    written."""
    mgr = _Mgr()
    w = FloatRangeWatcher(1.0, event_manager=mgr)
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _Evt("e"))
    with pytest.raises(TypeError, match="_Mgr"):
        w._update(0.25)
    assert mgr.fired == [] and w.GetWatchedVariable() == 1.0
