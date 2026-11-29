"""WarpEngineSubsystem's placement, transition and dewarp slide are C (T20
slice 20-WE; native/src/host/travel_native.h, methods/subsystem.def).

SetPlacement / GetPlacement, GetWarpExitLocation / GetWarpExitRotation,
TransitionToState, is_dewarp_driving and _end_dewarp_drive are C functions
over the engine's kind record (SubsystemWarp); the slide's begin (the hold,
the arriving push, the weapons' stop) is C inside TransitionToState; the
ship row's `arriving` flag is `_dauntless_host.warp_push_arriving` /
`warp_arriving_flag` (native_combat.push_arriving is its alias). No
descriptor holds the four members. Option A: native code ignores a Python
override; a Python caller still sees a patch."""
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import warp_state
from engine.appc.math import TGPoint3
from engine.appc.placement import PlacementObject
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem
from tests.helpers import sub_members as _sm

W = WarpEngineSubsystem
NAMES = ("_warp_state", "_transition_remaining", "_dewarp_drive",
         "_placement")
METHODS = ("SetPlacement", "GetPlacement", "GetWarpExitLocation",
           "GetWarpExitRotation", "TransitionToState", "is_dewarp_driving",
           "_end_dewarp_drive")
IDENT = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    warp_state.reset()
    yield
    App.g_kSetManager._sets.clear()
    warp_state.reset()


def _arrival():
    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "S")
    s = ShipClass()
    sub = W("Warp Engines")
    s.SetWarpEngineSubsystem(sub)
    s.SetRadius(2.0)
    pSet.AddObjectToSet(s, "npc")
    s.SetTranslateXYZ(-500.0, 40.0, 7.0)
    p = PlacementObject()
    p.SetTranslateXYZ(100.0, 0.0, 0.0)
    return pSet, s, sub, p


def _row(obj):
    return _h.combat_dump(_h.handle_of(obj))


def _off_main(fn):
    errors = []

    def run():
        try:
            fn()
        except Exception as e:
            errors.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return errors


@pytest.mark.parametrize("name", METHODS)
def test_each_method_is_c(name):
    attr = W.__dict__[name]
    assert type(attr).__name__ != "function", name


@pytest.mark.parametrize("name", NAMES)
def test_no_member_is_a_descriptor_or_an_attribute(name):
    for klass in W.__mro__:
        assert name not in vars(klass), (klass.__name__, name)
    _, s, sub, p = _arrival()
    sub.SetPlacement(p)
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    assert name not in sub.__dict__


def test_the_python_slide_bodies_are_gone():
    from engine.appc import subsystems
    assert not hasattr(subsystems, "_DewarpDrive")
    for name in ("_begin_dewarp_drive", "_hold_ship", "_stop_ship_weapons"):
        assert not hasattr(W, name), name
    assert not hasattr(nc, "_arriving_flag")
    assert nc.push_arriving is _h.warp_push_arriving


def test_a_fresh_engine_holds_the_init_defaults():
    w = W("Warp")
    row = _row(w)
    assert row["_warp_state"] == 0
    assert row["_transition_remaining"] == []
    assert row["_transition_remaining_set"] == 1
    assert row["_dewarp_drive"] == []
    assert row["_placement"] == -1


# ── The placement ──────────────────────────────────────────────────────────

def test_set_placement_names_a_row_object_and_keeps_another():
    w = W("Warp")
    p = App.PlacementObject_Create("Arrive", "", None)
    w.SetPlacement(p)
    assert _row(w)["_placement"] == _h.handle_of(p)
    assert w.GetPlacement() is p
    plain = object()
    w.SetPlacement(plain)
    assert _row(w)["_placement"] == -2
    assert w.GetPlacement() is plain
    w.SetPlacement(None)
    assert _row(w)["_placement"] == -1
    assert w.GetPlacement() is None


def test_a_subclass_placement_property_is_never_called():
    calls = []

    class Odd(W):
        @property
        def _placement(self):
            calls.append("get")
            return "odd"

        @_placement.setter
        def _placement(self, v):
            calls.append("set")

    w = Odd("Odd")
    p = App.PlacementObject_Create("Arrive", "", None)
    w.SetPlacement(p)
    assert w.GetPlacement() is p
    assert _row(w)["_placement"] == _h.handle_of(p)
    assert calls == []


def test_set_placement_off_main_is_refused_and_writes_nothing():
    w = W("Warp")
    p = App.PlacementObject_Create("Arrive", "", None)
    w.SetPlacement(p)
    errors = _off_main(lambda: w.SetPlacement(None))
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert w.GetPlacement() is p


# ── TransitionToState ──────────────────────────────────────────────────────

def test_transition_writes_the_state_and_the_deadline():
    w = W("Warp")
    w.SetWarpEffectTime(3.0)
    w.TransitionToState(W.WES_DEWARP_BEGINNING)
    assert _row(w)["_warp_state"] == W.WES_DEWARP_BEGINNING
    assert _row(w)["_transition_remaining"] == [3.0]
    w.TransitionToState(W.WES_WARPING)
    assert _row(w)["_transition_remaining"] == []
    assert _row(w)["_transition_remaining_set"] == 1
    w.TransitionToState(6.9)                    # int(): truncates
    assert w.GetWarpState() == 6
    with pytest.raises(ValueError):
        w.TransitionToState("x")


def test_transition_honours_a_get_warp_effect_time_override():
    class Slow(W):
        def GetWarpEffectTime(self):
            return 7.5
    w = Slow("Slow")
    w.TransitionToState(W.WES_DEWARP_ENDING)
    assert _row(w)["_transition_remaining"] == [7.5]


def test_transition_off_main_is_refused_and_writes_nothing():
    w = W("Warp")
    row = repr(_row(w))
    errors = _off_main(lambda: w.TransitionToState(W.WES_DEWARP_ENDING))
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert repr(_row(w)) == row


def test_the_exit_location_callouts_run_before_the_slide_is_written(
        monkeypatch):
    from engine.appc import warp_in_dials
    _, s, sub, p = _arrival()
    sub.SetPlacement(p)

    def boom(name):
        raise LookupError("dial " + name)
    monkeypatch.setattr(warp_in_dials, "get", boom)
    with pytest.raises(LookupError):
        sub.TransitionToState(W.WES_DEWARP_INITIATED)
    assert _row(sub)["_dewarp_drive"] == []
    assert _row(s)["arriving"] == 0
    loc = s.GetWorldLocation()
    assert (loc.x, loc.y, loc.z) == (-500.0, 40.0, 7.0)


def test_the_begin_ignores_a_python_override_of_the_hold_calls():
    calls = []

    class Odd(ShipClass):
        def SetTranslate(self, p):
            calls.append("SetTranslate")

    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "S")
    s = Odd()
    sub = W("Warp Engines")
    s.SetWarpEngineSubsystem(sub)
    s.SetRadius(2.0)
    pSet.AddObjectToSet(s, "npc")
    p = PlacementObject()
    p.SetTranslateXYZ(100.0, 0.0, 0.0)
    sub.SetPlacement(p)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    assert calls == []
    loc = s.GetWorldLocation()
    assert (loc.x, loc.y, loc.z) == pytest.approx((100.0, -20.0, 0.0),
                                                  abs=1e-5)
    assert _row(s)["arriving"] == 1


# ── is_dewarp_driving / _end_dewarp_drive ──────────────────────────────────

def test_end_clears_the_slide_and_the_placement_and_pushes_arriving():
    _, s, sub, p = _arrival()
    sub.SetPlacement(p)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    assert sub.is_dewarp_driving() is True
    assert _row(s)["arriving"] == 1
    sub._end_dewarp_drive()
    assert sub.is_dewarp_driving() is False
    assert sub.GetPlacement() is None
    assert _row(sub)["_placement"] == -1
    assert _row(s)["arriving"] == 0


def test_end_off_main_is_refused():
    _, s, sub, p = _arrival()
    sub.SetPlacement(p)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    errors = _off_main(sub._end_dewarp_drive)
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert sub.is_dewarp_driving() is True


# ── The arriving flag ──────────────────────────────────────────────────────

def test_the_arriving_flag_reads_the_slot_never_a_patched_getter():
    ship = App.ShipClass_Create("Arriver")
    warp = W("Warp")
    ship.SetWarpEngineSubsystem(warp)
    _sm.put(warp, _dewarp_drive=(0.0,) * 6 + IDENT + (0.0,))
    ship.GetWarpEngineSubsystem = lambda: None     # instance patch
    assert _h.warp_arriving_flag(ship) == 1
    nc.push_arriving(ship)
    assert _row(ship)["arriving"] == 1


def test_the_arriving_flag_is_zero_for_what_is_no_ship():
    assert _h.warp_arriving_flag(App.ObjectClass()) == 0
    assert _h.warp_arriving_flag(None) == 0


def test_the_arriving_flag_reads_the_ships_real_type_not_the_module_name():
    """A ship built as a subclass while `engine.appc.ships.ShipClass` is
    rebound (tests/helpers/built_as.py), then a plain ShipClass: both are
    ships to the flag. The C once captured the module attribute at its
    first call, so a first call inside the rebind made every later plain
    ShipClass no ship (its `arriving` never pushed: hygiene slice 2.4 fix
    round 1)."""
    from engine.appc import ships
    from tests.helpers import built_as

    class _Sub(ShipClass):
        pass

    def arriving(name):
        ship = App.ShipClass_Create(name)
        warp = W("Warp")
        ship.SetWarpEngineSubsystem(warp)
        _sm.put(warp, _dewarp_drive=(0.0,) * 6 + IDENT + (0.0,))
        return ship

    with built_as.constructing(ships, "ShipClass", _Sub):
        sub = arriving("Sub")
        assert type(sub) is _Sub
        assert _h.warp_arriving_flag(sub) == 1
    plain = arriving("Plain")
    assert type(plain) is ShipClass
    assert _h.warp_arriving_flag(plain) == 1
    nc.push_arriving(plain)
    assert _row(plain)["arriving"] == 1


def test_push_arriving_of_none_is_a_no_op_on_any_thread():
    nc.push_arriving(None)
    assert _off_main(lambda: nc.push_arriving(None)) == []


def test_push_arriving_off_main_is_refused_and_queues_nothing():
    ship = App.ShipClass_Create("Arriver")
    warp = W("Warp")
    ship.SetWarpEngineSubsystem(warp)
    _sm.put(warp, _dewarp_drive=(0.0,) * 6 + IDENT + (0.0,))
    errors = _off_main(lambda: nc.push_arriving(ship))
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert _row(ship)["arriving"] == 0
    assert nc.pending_pushes() == []


def test_push_arriving_refuses_what_is_no_object():
    with pytest.raises(RuntimeError):
        nc.push_arriving(W("Warp"))


# ── The slide's weapon stop ─────────────────────────────────────────────────

def _armed_arrival():
    from engine.appc.weapon_subsystems import (PhaserSystem,
                                               TractorBeamSystem)
    pSet, s, sub, p = _arrival()
    phasers, tractors = PhaserSystem("Phasers"), TractorBeamSystem("Tractors")
    s.SetPhaserSystem(phasers)
    s.SetTractorBeamSystem(tractors)
    return pSet, s, sub, p, phasers, tractors


def test_the_slide_stops_each_weapon_system_through_its_c_function(
        monkeypatch):
    """Option A: the systems' StopFiring is the C function (an instance
    patch is never called), each system in the deleted order."""
    pSet, s, sub, p, phasers, tractors = _armed_arrival()
    patched = []
    phasers.StopFiring = lambda: patched.append("phasers")
    seen = []

    def observer(obj, name, args, body):
        if name == "StopFiring":
            seen.append(obj)
        return body(obj, *args)
    _h.method_table_set_call_observer(observer)
    try:
        sub.SetPlacement(p)
        sub.TransitionToState(W.WES_DEWARP_INITIATED)
    finally:
        _h.method_table_set_call_observer(None)
    assert patched == []
    assert seen == [phasers, tractors]


def test_a_raising_stop_is_swallowed_and_the_next_system_still_stops(
        monkeypatch):
    from tests.helpers import swallow_observer
    pSet, s, sub, p, phasers, tractors = _armed_arrival()
    seen, swallowed = [], []
    swallow_observer.intercept(
        monkeypatch, lambda ctx, exc: swallowed.append((ctx, repr(exc))))

    def observer(obj, name, args, body):
        if name == "StopFiring":
            seen.append(obj)
            if obj is phasers:
                raise ValueError("phasers jammed")
        return body(obj, *args)
    _h.method_table_set_call_observer(observer)
    try:
        sub.SetPlacement(p)
        sub.TransitionToState(W.WES_DEWARP_INITIATED)
    finally:
        _h.method_table_set_call_observer(None)
    assert seen == [phasers, tractors]
    assert swallowed == [("dewarp weapons stop",
                          "ValueError('phasers jammed')")]
    assert sub.is_dewarp_driving() is True


def test_the_hold_runs_after_the_slide_is_written_and_arriving_pushed():
    """The deleted begin's order: the slide written, the ship's arriving
    flag pushed, THEN the hold (SetTranslate at the slide's start, ...),
    THEN the weapons' stop. Seen at the App-call observer: at the hold's
    first call the record holds the slide and the row the flag."""
    pSet, s, sub, p, phasers, tractors = _armed_arrival()
    at_hold, order = [], []

    def observer(obj, name, args, body):
        if obj is s and name == "SetTranslate":
            at_hold.append((len(_row(sub)["_dewarp_drive"]),
                            _row(s)["arriving"]))
        if name in ("SetTranslate", "SetMatrixRotation", "_publish_velocity",
                    "SetAngularVelocity", "StopFiring"):
            order.append(name)
        return body(obj, *args)
    sub.SetPlacement(p)
    _h.method_table_set_call_observer(observer)
    try:
        sub.TransitionToState(W.WES_DEWARP_INITIATED)
    finally:
        _h.method_table_set_call_observer(None)
    assert at_hold == [(16, 1)]
    assert order == ["SetTranslate", "SetMatrixRotation", "_publish_velocity",
                     "SetAngularVelocity", "StopFiring", "StopFiring"]


# ── Ruling CPA-74: the state's three methods answer a row-less engine ──────
# from its PARKED record (as T13-2), the thread checked first; __init__
# parked a record, so "has no native record" was false.

def _parked_engine():
    from tests.helpers.rowless import forget_row
    import engine.appc.native_combat as nc_
    nc_.configure({})
    w = W("Parked")
    w.SetWarpEffectTime(3.0)
    w.TransitionToState(W.WES_DEWARP_BEGINNING)    # a pending transition
    forget_row(w)
    assert _h.handle_of(w) is None and _h.subsystem_has_parked(w)
    return w


def test_a_parked_engine_reads_its_state():
    w = _parked_engine()
    assert w.GetWarpState() == W.WES_DEWARP_BEGINNING
    assert w.IsWarping() is True


def test_a_parked_engine_writes_its_state_and_takes_it_to_its_row():
    import engine.appc.native_combat as nc_
    w = _parked_engine()
    w.SetWarpState(W.WES_WARPING)
    assert w.GetWarpState() == W.WES_WARPING and w.IsWarping() is True
    assert _sm.get(w, "_transition_remaining") == 3.0   # kept: not 0
    w.SetWarpState(W.WES_NOT_WARPING)                   # clears it
    assert w.GetWarpState() == 0 and w.IsWarping() is False
    assert _sm.get(w, "_transition_remaining") is None
    w.SetWarpState(5.7)                                  # int()
    nc_.register(w, "Subsystem")
    row = _row(w)
    assert row["_warp_state"] == 5
    assert row["_transition_remaining"] == []
    assert row["_transition_remaining_set"] == 1
    assert w.GetWarpState() == 5


def test_a_parked_engines_state_write_refuses_off_main_first():
    w = _parked_engine()
    errors = _off_main(lambda: w.SetWarpState("not a number"))
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert w.GetWarpState() == W.WES_DEWARP_BEGINNING


def test_a_rowed_engines_state_write_refuses_off_main_first():
    w = W("Rowed")
    errors = _off_main(lambda: w.SetWarpState("not a number"))
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert w.GetWarpState() == 0


# ── Ruling CPA-75: the recorded exemption, a quiet return for what is no
# ObjectClass (the silence's and the arriving flag's)

def test_the_arriving_flag_of_what_is_no_object_class_is_a_quiet_zero():
    for odd in (W("NotAnObject"), object(), 7, "ship"):
        assert _h.warp_arriving_flag(odd) == 0


def test_the_silence_of_what_is_no_object_class_returns_quietly():
    from engine.appc import warp
    for odd in (W("NotAnObject"), object(), 7, "ship", None):
        assert warp._silence_ship_weapons(odd) is None
