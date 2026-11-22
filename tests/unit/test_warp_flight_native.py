"""In-system warp flight is C (C runtime phase 2 Task 15; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§3 "Pulled in", §10 "Synchronous SDK posts inside native walks"; recon r4
A1, A8, C1).

ShipClass.InSystemWarp and StopInSystemWarp are method-table C functions
(methods/ship.def); the flight is a native record (``_dauntless_host.
WarpFlight``, its public fields read-only) kept in the ship's instance dict,
its presence on the Object row for kernel M; the motion stage flies a warp
row inside its one binding call (travel_native.h flight_step: no Python
body). The deleted Python (engine/appc/warp_flight.py) is pinned by the
behaviour contract tests/fixtures/p2_warp_flight_vectors.json.gz and the
golden motion_branches scene.

THE STOP-AND-CALLOUT (spec §10, Review Focus 4): a flight's
ET_IN_SYSTEM_WARP post runs its SDK handlers at once, inside the walk, at
the warp row. A handler that RETARGETS the ship (a new InSystemWarp from
inside the END post) or DELETES it (from its set, its last reference
dropped) must not touch freed memory, and the rest of the walk sees what
it did.
"""
import gc
import sys
import threading
import types
import weakref

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import native_motion as nm
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass

DT = 1.0 / 60.0
MODEL = App.PhysicsObjectClass.DIRECTION_MODEL_SPACE


@pytest.fixture(autouse=True)
def _clean_sets():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


def _set(name):
    s = App.SetClass_Create()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    return s


def _ship(name, pSet=None, pos=(0.0, 0.0, 0.0)):
    s = ShipClass()
    s.SetName(name)
    s.SetTranslateXYZ(*pos)
    if pSet is not None:
        pSet.AddObjectToSet(s, name)
    return s


def _pose(ship):
    p = ship.GetTranslate()
    return (p.x, p.y, p.z)


def _row(ship):
    return _h.combat_dump(_h.handle_of(ship))


#: Handlers' actions, each called with (ship, active) at a post.
_actions = []
_posts = []


def _on_warp(_dest, event):
    ship = App.ShipClass_Cast(event.GetDestination())
    _posts.append((ship.GetName(), int(event.GetBool()), _pose(ship),
                   ship.IsDoingInSystemWarp()))
    for act in list(_actions):
        act(ship, bool(event.GetBool()))


@pytest.fixture
def handler(monkeypatch):
    """An SDK-shaped ET_IN_SYSTEM_WARP broadcast handler (a module
    function by name, as Bridge/ScienceMenuHandlers registers it)."""
    mod = types.ModuleType("_t15_warp_handler")
    mod.handler = _on_warp
    monkeypatch.setitem(sys.modules, "_t15_warp_handler", mod)
    del _actions[:]
    del _posts[:]
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_IN_SYSTEM_WARP, App.g_kEventManager, "_t15_warp_handler.handler")
    yield _actions
    App.g_kEventManager.RemoveBroadcastHandler(
        App.ET_IN_SYSTEM_WARP, App.g_kEventManager, "_t15_warp_handler.handler")
    del _actions[:]
    del _posts[:]


# ── the surface ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["InSystemWarp", "StopInSystemWarp",
                                  "IsDoingInSystemWarp"])
def test_the_warp_methods_are_the_method_table(name):
    d = vars(ShipClass).get(name)
    assert type(d).__name__ == "method_descriptor", (name, type(d))
    owner, installed_as, _reads = _h.method_getter_target(d)
    assert (owner, installed_as) == (ShipClass, name)


def test_no_python_flight_is_left():
    import importlib
    for mod in ("engine.appc.warp_flight", "engine.systems.warp_path"):
        with pytest.raises(ImportError):
            importlib.import_module(mod)
    for name in ("begin_warp_flight", "_end_in_system_warp",
                 "_post_in_system_warp", "IN_SYSTEM_WARP_SPEED_GUPS"):
        assert not hasattr(ShipClass, name), name


def test_the_flight_is_a_native_record_in_the_instance_dict():
    ship = _ship("W")
    target = _ship("T", pos=(0.0, 1000.0, 0.0))
    assert ship.InSystemWarp(target, 100.0) == 1
    flight = _h.warp_flight_of(ship)
    assert type(flight) is _h.WarpFlight
    assert ship.__dict__["_insystem_warp_flight"] is flight
    assert _row(ship)["_insystem_warp_transit"] == 1
    assert flight.target is target
    assert flight.__dict__["_flight_target"] is target   # GC-visible
    assert (flight.speed_policy, flight.exit_policy) == ("ai", "keep_pre_warp")
    assert flight.drop_distance == 100.0
    assert flight.ended_reason is None
    with pytest.raises(AttributeError):
        flight.speed_policy = "heading"            # read-only
    ship.StopInSystemWarp()
    assert flight.ended_reason == "aborted"
    assert "_insystem_warp_flight" not in ship.__dict__
    assert _row(ship)["_insystem_warp_transit"] == 0
    assert _h.warp_flight_of(ship) is None


def test_two_ships_warping_at_each_other_are_collected():
    """Ship -> flight -> target ship -> its flight -> the first ship: a
    cycle through the flights' instance dicts, which the collector sees."""
    pSet = _set("S")
    a = _ship("A", pSet, (0.0, 0.0, 0.0))
    b = _ship("B", pSet, (0.0, 2000.0, 0.0))
    b.AlignToVectors(TGPoint3(0.0, -1.0, 0.0), TGPoint3(0.0, 0.0, 1.0))
    assert a.InSystemWarp(b, 100.0) == 1
    assert b.InSystemWarp(a, 100.0) == 1
    refs = [weakref.ref(a), weakref.ref(b)]
    pSet.DeleteObjectFromSet("A")
    pSet.DeleteObjectFromSet("B")
    del a, b
    nc.drain()
    gc.collect()
    assert [r() for r in refs] == [None, None]


# ── the patch rule (programme spec §3.2) ────────────────────────────────────

def test_a_patched_app_method_changes_python_callers_only(monkeypatch):
    """The flight faces its path through AlignToVectors' C function and
    ends through travel's C end: patches of the App methods are not called
    by the stage (CompleteStop, C, still ends the flight)."""
    calls = []
    monkeypatch.setattr(ShipClass, "AlignToVectors",
                        lambda self, *a: calls.append("align"))
    monkeypatch.setattr(ShipClass, "StopInSystemWarp",
                        lambda self: calls.append("stop"))
    pSet = _set("S")
    ship = _ship("W", pSet)
    target = _ship("T", pos=(0.0, 5000.0, 0.0))
    assert ship.InSystemWarp(target, 100.0) == 1
    nm.tick_all_ship_motion(DT)
    assert _pose(ship)[1] > 0.0                  # the flight flew
    ship.CompleteStop()
    assert _h.warp_flight_of(ship) is None
    assert calls == []
    ship.StopInSystemWarp()                       # a Python caller: the patch
    assert calls == ["stop"]


# ── THE MAIN-THREAD RULE ─────────────────────────────────────────────────────

def _off_main(fn):
    out = []

    def run():
        try:
            fn()
            out.append(None)
        except BaseException as e:      # noqa: BLE001 - the answer
            out.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return out[0]


def test_every_write_refuses_off_the_main_thread_and_writes_nothing():
    ship = _ship("W")
    target = _ship("T", pos=(0.0, 1000.0, 0.0))
    e = _off_main(lambda: ship.InSystemWarp(target, 100.0))
    assert isinstance(e, RuntimeError), e
    assert _h.warp_flight_of(ship) is None and not _h.warp_consumed(ship)
    assert ship.InSystemWarp(target, 100.0) == 1
    flight = _h.warp_flight_of(ship)
    for write in (ship.StopInSystemWarp,
                  lambda: _h.warp_end_in_system_warp(ship, "aborted"),
                  lambda: _h.warp_start_flight(
                      ship, _h.warp_make_heading_flight((0.0, 1.0, 0.0), 0.0, {}))):
        e = _off_main(write)
        assert isinstance(e, RuntimeError), e
        assert _h.warp_flight_of(ship) is flight
        assert flight.ended_reason is None
    # A read answers anywhere: the live flight reports 1 off main.
    seen = []
    assert _off_main(lambda: seen.append(ship.InSystemWarp(target, 100.0))) is None
    assert seen == [1]


# ── THE STOP-AND-CALLOUT: re-entrancy (spec Review Focus 4) ─────────────────

def test_the_end_post_runs_inside_the_walk_at_the_warp_row(handler):
    """W arrives at its first tick: its END post runs the handler at W's
    row, after A (earlier) moved and before C (later) moves, with W at its
    arrival point."""
    pSet = _set("S")
    a = _ship("A", pSet, (100.0, 0.0, 0.0))
    w = _ship("W", pSet, (0.0, 0.0, 0.0))
    c = _ship("C", pSet, (-100.0, 0.0, 0.0))
    for s in (a, c):
        s.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    target = _ship("T", pos=(0.0, 13.0, 0.0))
    assert w.InSystemWarp(target, 10.0) == 1
    seen = []
    handler.append(lambda ship, active: None if active else seen.append(
        (_pose(a), _pose(c))))
    a0, c0 = _pose(a), _pose(c)
    nm.tick_all_ship_motion(DT)
    assert len(seen) == 1
    assert seen[0][0] != a0 and seen[0][1] == c0
    assert _pose(c) != c0
    assert _posts[-1] == ("W", 0, (0.0, 3.0, 0.0), 0)
    assert nm.counts()["motion_warp_rows"] == 1


def test_a_handler_retargets_the_ship_inside_its_end_post(handler):
    """The END post's handler starts a NEW flight on the same ship at
    another target (InSystemWarp inside the post: the latch is not yet set,
    as the deleted Python set it after the post). The ended flight's tail
    (the exit velocity, the latch) runs on the live ship, the new flight
    stays live and is flown from the next tick, and the walk goes on."""
    pSet = _set("S")
    w = _ship("W", pSet)
    later = _ship("L", pSet, (50.0, 0.0, 0.0))
    later.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    first = _ship("T1", pos=(0.0, 13.0, 0.0))
    second = _ship("T2", pos=(0.0, 3000.0, 0.0))
    assert w.InSystemWarp(first, 10.0) == 1
    old = _h.warp_flight_of(w)

    def retarget(ship, active):
        if not active and ship is w and _h.warp_flight_of(w) is None:
            assert ship.InSystemWarp(second, 10.0) == 1
    handler.append(retarget)
    l0 = _pose(later)
    nm.tick_all_ship_motion(DT)
    new = _h.warp_flight_of(w)
    assert new is not None and new is not old
    assert new.target is second
    assert old.ended_reason == "arrived"
    assert old.drop_point == (0.0, 3.0, 0.0)
    assert _h.warp_consumed(w)                   # set after the post, as before
    assert [p[:2] for p in _posts] == [("W", 1), ("W", 0), ("W", 1)]
    assert _pose(later) != l0                    # the walk went on
    y = _pose(w)[1]
    nm.tick_all_ship_motion(DT)
    assert _pose(w)[1] == pytest.approx(y + 400.0 * DT)
    assert _h.warp_flight_of(w) is new


def test_a_handler_deletes_the_warping_ship_inside_its_end_post(handler):
    """The END post's handler deletes the warping ship from its set and
    drops every reference it has: the flight's tail runs on the ship the
    stage holds, the ship is freed after the stage (nothing touched freed
    memory), and the later ship of the set still flies this tick."""
    pSet = _set("S")
    w = _ship("W", pSet)
    later = _ship("L", pSet, (50.0, 0.0, 0.0))
    later.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    target = _ship("T", pos=(0.0, 13.0, 0.0))
    assert w.InSystemWarp(target, 10.0) == 1
    flight = _h.warp_flight_of(w)
    gone = weakref.ref(w)

    def delete(ship, active):
        if not active:
            pSet.DeleteObjectFromSet("W")
    handler.append(delete)
    del w
    l0 = _pose(later)
    nm.tick_all_ship_motion(DT)
    del _posts[:]                    # the posts' records hold no ship, but tidy
    nc.drain()
    gc.collect()
    assert gone() is None
    assert flight.ended_reason == "arrived"
    assert _pose(later) != l0
    nm.tick_all_ship_motion(DT)      # and the next stage runs clean
    nc.audit_mirror()
    assert nc.audit_failures() == []


def test_a_raising_handler_is_the_event_buss_and_the_walk_goes_on(handler):
    """A handler that raises inside the flight's post is reported by the
    event bus (as every SDK handler's raise is) and the post returns: the
    flight's tail and the rest of the walk run."""
    pSet = _set("S")
    w = _ship("W", pSet)
    later = _ship("L", pSet, (50.0, 0.0, 0.0))
    later.SetSpeed(5.0, TGPoint3(0.0, 1.0, 0.0), MODEL)
    target = _ship("T", pos=(0.0, 13.0, 0.0))
    assert w.InSystemWarp(target, 10.0) == 1
    flight = _h.warp_flight_of(w)

    def boom(ship, active):
        if not active:
            raise ValueError("handler")
    handler.append(boom)
    l0 = _pose(later)
    nm.tick_all_ship_motion(DT)
    assert flight.ended_reason == "arrived"
    assert _h.warp_consumed(w)
    assert _pose(later) != l0


# ── the dash (travel_native.h "THE DASH") ────────────────────────────────────

def test_the_dash_is_c_and_its_glue_stays_python():
    from engine.appc import dash
    for name, fn in (("is_dashing", _h.dash_is_dashing), ("tick", _h.dash_tick),
                     ("drop_out", _h.dash_drop_out), ("abandon", _h.dash_abandon),
                     ("start_set_course", _h.dash_start_set_course),
                     ("start_heading", _h.dash_start_heading),
                     ("is_arrival_turning", _h.dash_is_arrival_turning),
                     ("cancel_arrival_turn", _h.dash_cancel_arrival_turn),
                     ("_state", _h.dash_state)):
        assert getattr(dash, name) is fn, name
    for name in ("_Dash", "_align", "_cruise", "_cancel", "_engage",
                 "_turn_to", "_rotation_to", "_step_arrival_turn",
                 "_begin_arrival_turn", "_turn_rate", "_parts_time",
                 "_begin_parts_hold", "_maybe_start_enter_warp"):
        assert not hasattr(dash, name), name
    # What the C calls, by module attribute (the recorder replaces some).
    for name in ("_on_engage_fx", "_on_drop_out_fx", "_on_cancel_fx",
                 "_start_enter_warp", "_take_conn", "_enable_helm_menu",
                 "_helm_sync", "_play_engage_queues", "_play_after_queue",
                 "_heading_standoffs", "_log_body_fallback"):
        assert callable(getattr(dash, name)), name


def test_the_heading_dash_calls_its_glue_by_module_attribute(monkeypatch):
    """The C dash looks its Python glue up at call time: a replaced hook is
    the one it calls (the contract recorder's seam)."""
    from engine.appc import dash
    calls = []
    monkeypatch.setattr(dash, "_take_conn", lambda p: calls.append("conn"))
    monkeypatch.setattr(dash, "_helm_sync", lambda p: calls.append("sync"))
    monkeypatch.setattr(dash, "_start_enter_warp",
                        lambda p: calls.append("enter") or None)
    monkeypatch.setattr(dash, "_heading_standoffs", lambda p: {})
    pSet = _set("S")
    player = _ship("P", pSet)
    assert dash.start_heading(player, {}) is True
    assert calls == ["conn", "enter", "sync"]
    assert dash.is_dashing(player)
    st = dash._state(player)
    assert type(st) is _h.Dash and player.__dict__["_dash"] is st
    assert st.pending is not None and st.flight is None
    dash.abandon(player)
    assert not dash.is_dashing(player)
    assert calls[-1] == "sync"


def test_the_dash_refuses_off_the_main_thread():
    pSet = _set("S")
    player = _ship("P", pSet)
    for write in (lambda: _h.dash_tick(player, DT),
                  lambda: _h.dash_start_heading(player, {}),
                  lambda: _h.dash_drop_out(player, "stopped"),
                  lambda: _h.dash_abandon(player)):
        e = _off_main(write)
        assert isinstance(e, RuntimeError), e
    assert "_dash" not in player.__dict__


def test_a_ship_with_no_native_record_raises():
    """Ruling T14-1 (the motion state is the ship's row and nothing else):
    travel's writers refuse a ship with no native record, before anything is
    written; nothing falls back to attributes."""
    from tests.helpers.rowless import forget_row
    pSet = _set("S")
    ship = _ship("W", pSet)
    target = _ship("T", pos=(0.0, 1000.0, 0.0))
    forget_row(ship)
    before = dict(ship.__dict__)
    for write in (lambda: ship.InSystemWarp(target, 100.0),
                  lambda: _h.warp_arrive_at_rest(ship),
                  lambda: _h.warp_start_flight(
                      ship, _h.warp_make_heading_flight((0.0, 1.0, 0.0), 0.0, {})),
                  lambda: _h.dash_start_heading(ship, {}),
                  lambda: _h.dash_tick(ship, DT)):
        with pytest.raises(RuntimeError, match="has no native record"):
            write()
    assert ship.__dict__ == before
