"""OVR-1 fix round 1, F2 (Ruling END-1 crash class): no C++ exception may
escape a raw CPython entry point that OVR-1 added or made a direct C call.

Before AUD-4, SetAI / ClearAI ended the in-system flight through the pybind
binding, whose dispatcher turned every C++ exception into a Python error.
Since AUD-4 the raw METH_FASTCALL SetAI / ClearAI call travel's C end
directly, so a C++ exception thrown in it (a cast_error for a flight slot
that holds no Flight, a type_error, a bad_alloc) must be translated there,
not reach std::terminate.
"""
import pytest

import App
import _dauntless_host as _h
from engine.appc.ai import PlainAI_Create
from engine.appc.ships import ShipClass
from tests.helpers import ship_members


@pytest.fixture(autouse=True)
def _clean_sets():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


# travel_native.cc flight_key(): the ship's in-system flight slot.
_FLIGHT_KEY = "_insystem_warp_flight"


@pytest.mark.parametrize("how", ["SetAI", "ClearAI"])
def test_a_cxx_exception_in_the_flight_end_is_a_python_error(how):
    """A flight slot holding no Flight makes travel's C end throw a pybind
    cast_error (travel_native.cc flight_of). SetAI / ClearAI raise it as
    a Python RuntimeError (pybind's own mapping of cast_error) instead of
    aborting the process, and the ship stays usable."""
    ship = ShipClass()
    ship.SetName("Bad")
    ship.__dict__[_FLIGHT_KEY] = object()
    with pytest.raises(RuntimeError):
        if how == "SetAI":
            ship.SetAI(PlainAI_Create(ship, "New"))
        else:
            ship.ClearAI()
    del ship.__dict__[_FLIGHT_KEY]
    ship.SetAI(PlainAI_Create(ship, "Again"))
    ship.ClearAI()
    assert ship.GetAI() is None


def test_a_cxx_exception_in_complete_stops_flight_end_is_a_python_error():
    """Checkpoint A sweep A7-X1: CompleteStop (ship_motion_native.cc, a raw
    CPython method) ends the in-system flight through the same C body, so
    the same bad flight slot is a RuntimeError, not std::terminate. The
    stop's own writes have landed; the ship stops cleanly after."""
    ship = ShipClass()
    ship.SetName("Bad")
    ship_members.put(ship, _current_speed=3.0)
    ship.__dict__[_FLIGHT_KEY] = object()
    with pytest.raises(RuntimeError):
        ship.CompleteStop()
    assert ship_members.get(ship, "_current_speed") == 0.0
    del ship.__dict__[_FLIGHT_KEY]
    ship_members.put(ship, _current_speed=2.0)
    assert ship.CompleteStop() is None
    assert ship_members.get(ship, "_current_speed") == 0.0


# ── THE FAULT SEAM: each guarded raw entry point (cxx_errors.h) ─────────────
#
# `_h.cxx_set_fault(name)` (TEST ONLY) arms one fault point: the next one
# reached throws std::bad_alloc, once. Each test proves that point's guard:
# without it the process aborts (the mutation table, OVR-1 report).

@pytest.fixture
def fault():
    def arm(name):
        _h.cxx_set_fault(name)
    yield arm
    _h.cxx_set_fault(None)


class _Owner:
    def Event(self, _evt):
        pass


def _watched_owner():
    """An owner whose wrapper holds a broadcast method handler, so the
    silence's C filter calls its `teardown` test."""
    from engine.appc.events import TGPythonInstanceWrapper
    owner = _Owner()
    w = TGPythonInstanceWrapper()
    owner.pEventHandler = w
    w.SetPyWrapper(owner)
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_OBJECT_DESTROYED, w, "Event")
    return owner, w


def _handlers(w):
    return [e for e in App.g_kEventManager.GetBroadcastMethodHandlers().get(
        App.ET_OBJECT_DESTROYED, []) if e[0] is w]


def test_the_fault_seam_fires_once_and_only_where_armed(fault):
    """The seam itself: an armed name that no point reaches changes
    nothing; a fired fault disarms."""
    fault("no.such.point")
    assert _h.ai_teardown_silence([_Owner()]) is None
    fault("ai_teardown.silence")
    with pytest.raises(MemoryError):
        _h.ai_teardown_silence([_Owner()])
    assert _h.ai_teardown_silence([_Owner()]) is None   # one shot
    with pytest.raises(TypeError):
        _h.cxx_set_fault(1)


def test_a_cxx_exception_in_silence_is_a_memory_error(fault):
    owner, w = _watched_owner()
    fault("ai_teardown.silence")
    with pytest.raises(MemoryError):
        _h.ai_teardown_silence([owner])
    assert w.GetPyWrapper() is owner and len(_handlers(w)) == 1
    _h.ai_teardown_silence([owner])
    assert w.GetPyWrapper() is None and _handlers(w) == []


def test_a_cxx_exception_in_the_filter_test_leaves_the_list_as_it_was(fault):
    """The silence's `teardown` test runs inside event_bus's C filter: a
    C++ exception there is a -1 from the test (the filter keeps that list
    as it was and propagates), never an unwind through the filter."""
    import sys
    owner, w = _watched_owner()
    entry = _handlers(w)[0]
    held = sys.getrefcount(entry)
    fault("ai_teardown.teardown")
    with pytest.raises(MemoryError):
        _h.ai_teardown_silence([owner])
    assert _handlers(w) == [entry]
    assert sys.getrefcount(entry) == held    # the filter's refs released
    _h.ai_teardown_silence([owner])
    assert _handlers(w) == []


def test_a_cxx_exception_in_release_tree_is_a_memory_error(fault):
    ship = ShipClass()
    root = PlainAI_Create(ship, "Root")
    fault("ai_teardown.release_tree")
    with pytest.raises(MemoryError):
        _h.ai_teardown_release_tree(root)
    _h.ai_teardown_release_tree(root)


def test_a_cxx_exception_in_the_release_tree_observers_body(fault):
    """The release observer's body (a PyCFunction) is guarded too."""
    ship = ShipClass()
    root = PlainAI_Create(ship, "Root")
    seen = []

    def observe(r, spare, body):
        seen.append(r)
        return body(r, spare)
    _h.ai_set_release_tree_observer(observe)
    try:
        fault("ai_teardown.release_tree")
        with pytest.raises(MemoryError):
            _h.ai_teardown_release_tree(root)
    finally:
        _h.ai_set_release_tree_observer()
    assert seen == [root]


def _repair_chain(monkeypatch):
    """A RepairSubsystem whose own (C) priority handler passes the event to
    an older Python handler through call_native's C CallNextHandler
    (subsystems_native.cc): a raw C path with no other C++ guard."""
    import sys
    import types
    from engine.appc.subsystems import RepairSubsystem
    seen = []
    mod = types.ModuleType("_cxx_older_handler")
    mod.older = lambda obj, evt: seen.append(evt)
    monkeypatch.setitem(sys.modules, "_cxx_older_handler", mod)
    bay = RepairSubsystem("Repair")
    bay.AddOldestPythonFuncHandlerForInstance(
        App.ET_REPAIR_INCREASE_PRIORITY, "_cxx_older_handler.older")
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_REPAIR_INCREASE_PRIORITY)
    evt.SetDestination(bay)
    return bay, evt, seen


@pytest.mark.parametrize("path", ["direct", "observer"])
def test_a_cxx_exception_in_call_native_is_a_memory_error(
        fault, monkeypatch, path):
    """call_native's body (method_table.cc), by the direct path and by the
    App-call observer's body (a PyCFunction): a MemoryError out of the
    handler, the older handler not reached; the chain works after."""
    bay, evt, seen = _repair_chain(monkeypatch)
    names = []

    def observe(obj, name, args, body):
        names.append(name)
        return body(obj, *args)
    if path == "observer":
        _h.method_table_set_call_observer(observe)
    try:
        fault("method_table.call_native")
        with pytest.raises(MemoryError):
            bay.ProcessEvent(evt)
        assert seen == []
        bay.ProcessEvent(evt)
    finally:
        _h.method_table_set_call_observer(None)
    assert seen == [evt]
    assert names == ([] if path == "direct"
                     else ["CallNextHandler", "CallNextHandler"])


def test_a_cxx_exception_in_retire_is_a_memory_error(fault):
    from engine.appc.objects import DamageableObject
    a = DamageableObject()
    fault("death.retire")
    with pytest.raises(MemoryError):
        _h.death_retire(a)
    assert a.IsDead() == 0
    _h.death_retire(a)
    assert a.IsDead() == 1


def _swallowed(monkeypatch):
    from tests.helpers import swallow_observer
    seen = []
    swallow_observer.intercept(
        monkeypatch, lambda context, exc: seen.append((context, type(exc))))
    return seen


def test_a_cxx_exception_in_the_final_barrage_is_swallowed(fault, monkeypatch):
    """The final barrage swallows an Exception (`except Exception`): a
    C++ exception in its body is a MemoryError, swallowed the same way."""
    seen = _swallowed(monkeypatch)
    ship = ShipClass()
    fault("death.fire_final")
    assert _h.death_fire_final(ship) is None
    assert seen == [("death cascade final barrage", MemoryError)]


def test_a_cxx_exception_in_an_expiry_is_swallowed(fault, monkeypatch):
    from engine.appc import object_lifetime
    from engine.appc.objects import DamageableObject
    seen = _swallowed(monkeypatch)
    a = DamageableObject()
    a.SetLifeTime(0.25)
    fault("death.expire")
    object_lifetime.advance(0.25)
    assert seen == [("expire lifetime object", MemoryError)]
    assert object_lifetime.entries() == []


def test_a_cxx_exception_in_the_swallow_summary_is_a_memory_error(
        fault, monkeypatch):
    """The summary's one C++ allocation (dev_log.cc summary_lines), with a
    swallow counted so the summary has lines to rank."""
    from engine import dev_mode
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    dev_mode.reset_swallowed()
    try:
        _h.dev_log_swallowed("cxx fault", RuntimeError("x"))
        fault("dev_log.summary")
        with pytest.raises(MemoryError):
            _h.dev_swallowed_summary_lines()
        lines = _h.dev_swallowed_summary_lines()
    finally:
        dev_mode.reset_swallowed()
    assert len(lines) == 2 and "cxx fault" in lines[1]


def test_a_cxx_exception_in_a_promotion_entry_is_a_memory_error(fault):
    """T19b S7a, X2: rock promotion's raw entries (promotion_native.cc) run
    inside THE GUARD (cxx_errors.h; its own file-local guard and its
    "promotion.entry" point were absorbed, checkpoint A sweep A7b C3): a
    METH_O entry's trampoline point is "entry.cfunction"."""
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        _h.promotion_field_name(1)
    assert _h.promotion_field_name(1) == "Field Rock 0001"


def test_a_cxx_exception_in_a_shuttle_entry_is_a_memory_error(fault):
    """T19b S7a, D7-11: the shuttle service's raw entries
    (shuttle_native.cc) run inside THE GUARD (cxx_errors.h; the file-local
    guard and "shuttle.entry" were absorbed, checkpoint A sweep A7b C3):
    `shuttle_bands` is METH_O, so its trampoline point is
    "entry.cfunction"."""
    from engine.systems import shuttle_service  # noqa: F401 (installed)
    bands = _h.shuttle_bands
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        bands("Dry Dock")
    assert bands("Dry Dock") == []      # no DryDock set here


def test_a_cxx_exception_in_the_shuttle_tick_is_its_tick_failure(fault, capsys):
    """T19b S7d (Ruling T19b-3): the shuttle tick is NOT under the plain
    guard. A C++ error in its frame takes the Python's `except Exception`
    path (fault point "shuttle.tick"): one "tick failed" line, no raise,
    no abort. The MemoryError carries pybind's text, std::bad_alloc's
    what(): "std::bad_alloc" (libc++ / libstdc++) or "bad allocation"
    (MSVC) (checkpoint A sweep A7b C1b: THE PATTERN is pybind's
    translation)."""
    from engine.systems import shuttle_service as ss
    ss.reset()
    try:
        fault("shuttle.tick")
        assert ss.tick(1.0 / 60.0) is None
        out = capsys.readouterr().out
        lines = {"[shuttles] tick failed: MemoryError: " + w
                 for w in ("std::bad_alloc", "bad allocation")}
        line = out[:-1]
        assert line in lines and out == line + "\n"
        assert set(_h.shuttle_tick_errors()) == {line}
        ss.tick(1.0 / 60.0)                 # one shot: disarmed
        assert capsys.readouterr().out == ""
    finally:
        ss.reset()


def test_the_fault_seam_can_throw_a_non_memory_exception(fault):
    """`cxx_set_fault(name, what)` arms the point to throw
    std::runtime_error(what) instead (one shot too): the probe for a
    guard that catches std::bad_alloc only."""
    _h.cxx_set_fault("ai_teardown.silence", "a probe")
    with pytest.raises(RuntimeError, match="^a probe$"):
        _h.ai_teardown_silence([_Owner()])
    assert _h.ai_teardown_silence([_Owner()]) is None
    with pytest.raises(TypeError):
        _h.cxx_set_fault("ai_teardown.silence", 1)


def test_the_fault_seam_can_skip_hits_before_it_fires(fault):
    """`cxx_set_fault(name, what, kind, after)` lets the armed point be
    reached `after` times first: it fires on the next one, once."""
    _h.cxx_set_fault("ai_teardown.silence", "third", None, 2)
    assert _h.ai_teardown_silence([_Owner()]) is None
    assert _h.ai_teardown_silence([_Owner()]) is None
    with pytest.raises(RuntimeError, match="^third$"):
        _h.ai_teardown_silence([_Owner()])
    assert _h.ai_teardown_silence([_Owner()]) is None   # one shot
    # Arming again starts the count again; clearing forgets it.
    _h.cxx_set_fault("ai_teardown.silence", "second", None, 1)
    _h.cxx_set_fault("ai_teardown.silence", "now")
    with pytest.raises(RuntimeError, match="^now$"):
        _h.ai_teardown_silence([_Owner()])
    for bad in (-1, "1", 1.0, True):
        with pytest.raises(TypeError):
            _h.cxx_set_fault("ai_teardown.silence", "x", None, bad)
    _h.cxx_set_fault(None)
    assert _h.ai_teardown_silence([_Owner()]) is None


def test_a_cxx_exception_in_the_lost_focus_body_is_a_python_error(fault):
    """Checkpoint A sweep A7-X4: `_dispatch_lost_focus`'s C body (the
    lost-focus observer's second argument, a PyCFunction) translates EVERY
    C++ exception (its guard caught std::bad_alloc only)."""
    from engine.appc import ai_driver
    node = PlainAI_Create(ShipClass(), "Lost")
    bodies = []
    _h.aitree_set_lost_focus_observer(lambda n, body: bodies.append(body))
    try:
        ai_driver._dispatch_lost_focus(node)
    finally:
        _h.aitree_set_lost_focus_observer(None)
    (body,) = bodies
    _h.cxx_set_fault("aitree.lost_focus_body", "lost focus probe")
    with pytest.raises(RuntimeError, match="^lost focus probe$"):
        body(node)
    fault("aitree.lost_focus_body")
    with pytest.raises(MemoryError):
        body(node)
    assert body(node) is None


def test_a_cxx_exception_in_a_breakdown_kind_handler_is_a_python_error(
        fault, monkeypatch):
    """Checkpoint A sweep A7-X4: a stock kind's C handler (handed to
    `_timed_dispatch` with DAUNTLESS_AI_BREAKDOWN on, a PyCFunction)
    translates EVERY C++ exception (it caught std::bad_alloc only)."""
    from engine.appc import ai_driver
    seen = []
    monkeypatch.setattr(ai_driver, "_AI_BREAKDOWN", {})
    monkeypatch.setattr(ai_driver, "_timed_dispatch",
                        lambda h, ai, t: seen.append(h) or ai_driver.US_ACTIVE)
    node = PlainAI_Create(ShipClass(), "Timed")
    ai_driver.tick_ai(node, 1.0)
    (handler,) = seen
    _h.cxx_set_fault("aitree.kind_handler", "kind handler probe")
    with pytest.raises(RuntimeError, match="^kind handler probe$"):
        handler(node, 2.0)
    fault("aitree.kind_handler")
    with pytest.raises(MemoryError):
        handler(node, 2.0)
    handler(node, 3.0)


# ── Checkpoint A sweep A7-X9: the thread check comes before the fault point
#
# AB-2 (thread check first): off the main thread each entry refuses with
# its RuntimeError before its fault point is reached, so an armed fault
# stays armed for the next on-main call.

def _off_main(fn):
    """fn() on another thread: the exception it raised, or None."""
    import threading
    out = []

    def run():
        try:
            fn()
            out.append(None)
        except BaseException as e:      # noqa: BLE001  the answer
            out.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return out[0]


def test_retire_refuses_off_main_before_its_fault_point(fault):
    from engine.appc.objects import DamageableObject
    a = DamageableObject()
    fault("death.retire")
    err = _off_main(lambda: _h.death_retire(a))
    assert isinstance(err, RuntimeError) and "main thread" in str(err)
    assert a.IsDead() == 0
    with pytest.raises(MemoryError):     # still armed
        _h.death_retire(a)
    _h.death_retire(a)
    assert a.IsDead() == 1


def test_silence_refuses_off_main_before_anything(fault):
    """The silence's own thread check (it had none: reached off the main
    thread it walked and wrote the manager's handler lists), before its
    fault point."""
    owner, w = _watched_owner()
    err = _off_main(lambda: _h.ai_teardown_silence([owner]))
    assert isinstance(err, RuntimeError) and "main thread" in str(err)
    assert w.GetPyWrapper() is owner and len(_handlers(w)) == 1
    fault("ai_teardown.silence")
    err = _off_main(lambda: _h.ai_teardown_silence([owner]))
    assert isinstance(err, RuntimeError) and "main thread" in str(err)
    with pytest.raises(MemoryError):     # still armed
        _h.ai_teardown_silence([owner])
    _h.ai_teardown_silence([owner])
    assert w.GetPyWrapper() is None and _handlers(w) == []


class _Timed:
    """Not a DamageableObject: the countdown reads its own `_life_time`
    attribute and writes no record (its expiry has its own thread check;
    the walk's binding checks first since the hygiene phase's slice 1.3)."""

    def __init__(self, life):
        self._life_time = life


def test_an_expiry_refuses_off_main_before_its_fault_point(fault, monkeypatch):
    from engine.appc import object_lifetime
    seen = _swallowed(monkeypatch)
    obj = _Timed(0.25)
    object_lifetime.register(obj)
    fault("death.expire")
    # Off the main thread the walk refuses at its door: the expiry, its
    # fault point and the swallow are never reached; the entry is kept.
    err = _off_main(lambda: object_lifetime.advance(0.25))
    assert isinstance(err, RuntimeError), err
    assert str(err).startswith("lifetime_advance: off the main thread"), err
    assert seen == [] and obj._life_time == 0.25
    obj2 = _Timed(0.25)
    object_lifetime.register(obj2)
    object_lifetime.advance(0.25)        # still armed: on the main thread
    assert seen == [("expire lifetime object", MemoryError)]
