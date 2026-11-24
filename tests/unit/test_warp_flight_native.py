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


# ── Fix round 1 (ruling T15-1) ───────────────────────────────────────────────

def test_the_dash_calls_the_c_functions_and_a_patch_reaches_python_only(monkeypatch):
    """I2: the C dash reads IsDying / IsDead, GetAI and SetClass.GetObject
    through their C functions (method_table::resolve_fixed, the slot, the
    set's C GetObject): patches of the App methods change Python callers
    only."""
    from engine.appc import dash
    from engine.appc.sets import SetClass
    monkeypatch.setattr(dash, "_heading_standoffs", lambda p: {})
    pSet = _set("S")
    player = _ship("P", pSet)
    # IsDying / IsDead patched to "dying": the dash is not cancelled.
    monkeypatch.setattr(ShipClass, "IsDying", lambda self: 1)
    monkeypatch.setattr(ShipClass, "IsDead", lambda self: 1)
    assert player.IsDying() == 1 and player.IsDead() == 1     # Python callers
    assert dash.start_heading(player, {}) is True
    dash.tick(player, DT)
    assert dash.is_dashing(player)
    dash.abandon(player)
    # GetAI patched to "has an AI": the arrival turn is not cancelled.
    monkeypatch.setattr(ShipClass, "GetAI", lambda self: object())
    assert player.GetAI() is not None
    target = App.TGMatrix3()
    target.MakeRotation(1.0, TGPoint3(0.0, 0.0, 1.0))
    player.__dict__["_arrival_turn"] = (target, pSet)
    dash.tick(player, DT)
    assert dash.is_arrival_turning(player)
    # SetClass.GetObject patched to raise: the C asks its own GetObject.
    seen = []

    def get_object(self, name):
        seen.append(name)
        raise AssertionError("the patch was called")
    monkeypatch.setattr(SetClass, "GetObject", get_object)
    with pytest.raises(AssertionError):
        pSet.GetObject("x")                                   # Python caller
    assert dash.start_set_course(player, pSet, "Nowhere", {}) is False
    assert seen == ["x"]


def test_warp_flight_step_refuses_off_the_main_thread():
    ship = _ship("W", _set("S"))
    target = _ship("T", pos=(0.0, 1000.0, 0.0))
    assert ship.InSystemWarp(target, 100.0) == 1
    flight = _h.warp_flight_of(ship)
    p0 = _pose(ship)
    e = _off_main(lambda: _h.warp_flight_step(ship, DT))
    assert isinstance(e, RuntimeError), e
    assert _h.warp_flight_of(ship) is flight and _pose(ship) == p0
    assert flight._straight is None          # not a field written


def test_a_motion_stage_inside_a_warp_rows_callout_is_refused(handler):
    """Minor 2: a handler of the flight's post that runs a motion stage of
    its own clears the shared walk; the outer walk refuses to resume from
    it (RuntimeError), it never reads past its cursor."""
    pSet = _set("S")
    w = _ship("W", pSet)
    _ship("L", pSet, (50.0, 0.0, 0.0))
    target = _ship("T", pos=(0.0, 13.0, 0.0))
    assert w.InSystemWarp(target, 10.0) == 1
    handler.append(lambda ship, active: None if active
                   else nm.tick_all_ship_motion(DT))
    with pytest.raises(RuntimeError, match="no stop to resume"):
        nm.tick_all_ship_motion(DT)


def test_a_fresh_row_reads_the_live_flights_presence():
    """A ship given a fresh row while a flight sits in its dict reads row
    presence 1 (the bind derives it from the dict), so kernel M flies it --
    whether its record was parked (forget_row) or never had one."""
    from tests.helpers.rowless import forget_row
    pSet = _set("S")
    ship = _ship("W", pSet)
    target = _ship("T", pos=(0.0, 5000.0, 0.0))
    assert ship.InSystemWarp(target, 100.0) == 1
    forget_row(ship)
    nc.register(ship, "Object")
    assert _row(ship)["_insystem_warp_transit"] == 1
    y = _pose(ship)[1]
    nm.tick_all_ship_motion(DT)
    assert _pose(ship)[1] > y
    # A flight put in the dict of a ship whose parked record never had it.
    other = _ship("O", pSet, (100.0, 0.0, 0.0))
    other.__dict__["_insystem_warp_flight"] = _h.warp_make_heading_flight(
        (0.0, 1.0, 0.0), 0.0, {})
    forget_row(other)
    nc.register(other, "Object")
    assert _row(other)["_insystem_warp_transit"] == 1


def test_the_warp_engines_state_is_c_and_ignores_patches(monkeypatch):
    from engine.appc import warp_state
    from engine.appc.subsystems import WarpEngineSubsystem
    for name in ("GetWarpState", "SetWarpState", "IsWarping"):
        d = vars(WarpEngineSubsystem).get(name)
        assert type(d).__name__ == "method_descriptor", name
    ship = _ship("W", _set("S"))
    ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Drive"))
    we = ship.GetWarpEngineSubsystem()
    calls = []
    monkeypatch.setattr(WarpEngineSubsystem, "SetWarpState",
                        lambda self, s: calls.append(s))
    warp_state.set_state(ship, WarpEngineSubsystem.WES_WARPING)   # the C
    assert calls == []
    assert we.GetWarpState() == WarpEngineSubsystem.WES_WARPING
    assert warp_state.is_ship_warping(ship) and we.IsWarping()
    we.SetWarpState(0)                                            # the patch
    assert calls == [0] and we.GetWarpState() == WarpEngineSubsystem.WES_WARPING
    monkeypatch.undo()
    e = _off_main(lambda: we.SetWarpState(0))
    assert isinstance(e, RuntimeError), e
    assert we.GetWarpState() == WarpEngineSubsystem.WES_WARPING
    we.SetWarpState(2.7)                                          # int(state)
    assert we.GetWarpState() == 2
    # The flythrough registry: identity, order, release.
    other = _ship("X", _set("S2"))
    other.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Drive"))
    warp_state.reset()
    warp_state.begin_flythrough(ship)
    warp_state.begin_flythrough(other)
    warp_state.begin_flythrough(ship)
    assert warp_state.flythrough_ships() == [ship, other]
    assert warp_state.flythrough_ship() is other
    warp_state.end_flythrough(ship)
    assert warp_state.flythrough_ships() == [other]
    assert we.GetWarpState() == WarpEngineSubsystem.WES_NOT_WARPING
    warp_state.sync_flythrough(False)
    assert warp_state.flythrough_ships() == [] and not warp_state.is_flythrough(other)


def _old_align_duration(ship, heading):
    """The deleted warp._align_duration (frozen here: the C must equal it)."""
    import math
    try:
        fwd = ship.GetWorldRotation().GetCol(1)
        dot = fwd.x * heading[0] + fwd.y * heading[1] + fwd.z * heading[2]
    except Exception:
        return 0.5
    dot = -1.0 if dot < -1.0 else (1.0 if dot > 1.0 else dot)
    angle = math.acos(dot)
    omega = 0.0
    try:
        ies = ship.GetImpulseEngineSubsystem()
        if ies is not None:
            omega = ies.GetMaxAngularVelocity()
    except Exception:
        omega = 0.0
    if omega <= 1e-4:
        omega = 0.5
    t = 1.5 * angle / omega
    return 0.5 if t < 0.5 else (8.0 if t > 8.0 else t)


@pytest.mark.parametrize("max_av", [None, 0.0, 0.05, 0.3, 2.0, 1e4])
def test_the_align_duration_is_the_deleted_pythons(max_av):
    from engine.appc import warp
    from engine.appc.subsystems import ImpulseEngineSubsystem
    ship = _ship("W", _set("S"))
    if max_av is not None:
        ies = ImpulseEngineSubsystem("IES")
        ies.SetMaxAngularVelocity(max_av)
        ship.SetImpulseEngineSubsystem(ies)
    for h in ((0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, -1.0, 0.0),
              (0.3, 0.9, 0.1), (0, 0, 1)):
        assert warp._align_duration(ship, h).hex() == \
            _old_align_duration(ship, h).hex()


def test_the_align_duration_answers_off_the_main_thread(monkeypatch):
    """A pure read (15f-F2): it writes nothing, so a thread that is not
    native_combat._MAIN_IDENT gets the main thread's answer, no refusal."""
    from engine.appc import warp
    from engine.appc.subsystems import ImpulseEngineSubsystem
    ship = _ship("W", _set("S"))
    ies = ImpulseEngineSubsystem("IES")
    ies.SetMaxAngularVelocity(0.3)
    ship.SetImpulseEngineSubsystem(ies)
    heading = (0.3, 0.9, 0.1)
    want = warp._align_duration(ship, heading)
    assert 0.5 < want < 8.0
    monkeypatch.setattr(nc, "_MAIN_IDENT", threading.get_ident() + 1)
    got = warp._align_duration(ship, heading)
    monkeypatch.undo()
    assert got.hex() == want.hex()


# ── routed by TYPE (checkpoint A sweep A6-4c, Ruling CPA-17 OD-A1/A2/A5) ─────

class _DuckTarget:
    """What a test double of a target looked like: every method InSystemWarp
    used to ask a non-App target for."""

    def __init__(self):
        self.asked = []

    def GetWorldLocation(self):
        self.asked.append("GetWorldLocation")
        from engine.appc.math import TGPoint3
        return TGPoint3(0.0, 1000.0, 0.0)

    def GetContainingSet(self):
        self.asked.append("GetContainingSet")
        return None

    def GetRadius(self):
        self.asked.append("GetRadius")
        return 1.0


def test_in_system_warp_refuses_a_rowless_target_type():
    """A target that is no ObjectClass has no native record: RuntimeError
    "InSystemWarp: no native record (<type>)", nothing asked of it by
    attribute, nothing written -- and the thread is checked first."""
    ship = _ship("W")
    target = _DuckTarget()
    with pytest.raises(RuntimeError) as e:
        ship.InSystemWarp(target, 100.0)
    assert str(e.value) == "InSystemWarp: no native record (_DuckTarget)"
    assert target.asked == []
    assert _h.warp_flight_of(ship) is None and not _h.warp_consumed(ship)
    off = _off_main(lambda: ship.InSystemWarp(target, 100.0))
    assert isinstance(off, RuntimeError), off
    assert "main thread" in str(off) and "no native record" not in str(off)
    assert target.asked == []
    # A real target is flown at, as ever.
    assert ship.InSystemWarp(_ship("T", pos=(0.0, 1000.0, 0.0)), 100.0) == 1



class _DuckWaypoint:
    """A placement that is no ObjectClass, as a set will hold one."""


def test_a_travel_refusal_names_the_entry_that_was_called():
    """The "no native record" refusal of a target or body that is no
    ObjectClass names the entry it was raised under: a Set Course dash
    says dash.start_set_course, not "in-system warp" (fix round 1, M4);
    a refusal with no dash running keeps the in-system warp's name, also
    after a dash entry has raised."""
    dest = _set("Dest")
    player = _ship("P", dest)
    dest.AddObjectToSet(_DuckWaypoint(), "wp")
    with pytest.raises(RuntimeError) as e:
        _h.dash_start_set_course(player, dest, "wp", {}, None, None)
    assert str(e.value) == \
        "dash.start_set_course: no native record (_DuckWaypoint)"
    assert _h.dash_state(player) is None
    with pytest.raises(RuntimeError) as e:
        _h.warp_target_local(player, _DuckWaypoint())
    assert str(e.value) == "in-system warp: no native record (_DuckWaypoint)"
