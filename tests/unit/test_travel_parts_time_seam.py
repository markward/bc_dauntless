"""The travel's TEST-ONLY parts-time observer (checkpoint A sweep A8b, Ruling
CPA-3 D2; native/src/host/travel_native.cc THE PARTS-TIME OBSERVER).

``articulation.time_to_reach`` is C (articulation_native.h time_to_reach).
Its two C callers in the travel -- a flight's or dash's parts hold
(``parts_time``) and ``warp._parts_warp_time`` (``_h.warp_parts_warp_time``)
-- ask the observer first: set, its ``fn(ship, state, body)`` answers in
place of time_to_reach, ``body`` being the binding (``_h.art_time_to_reach``),
and the callers' own rules (one sim tick, the boost, fail-open 0.0) apply to
that answer as they did to time_to_reach's. tests/helpers/parts_time.py sets
it.
"""
import pytest

import _dauntless_host as _h
from engine.appc import articulation
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem
from engine.core.loop import TICK_DELTA
from tests.helpers import parts_time
from tests.helpers.headless_mission import clear_in_flight


def _boost():
    import engine.warp_vfx as warp_vfx
    return float(warp_vfx._T_ENTER_BOOST)


def _npc_and_target(dy=10000.0):
    ship = ShipClass()
    ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Drive"))
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)          # identity: nose on +Y
    target = ShipClass()
    target.SetTranslateXYZ(0.0, dy, 0.0)
    return ship, target


def _flight_hold(ship, target):
    assert ship.InSystemWarp(target, 100.0) == 1
    return _h.warp_flight_of(ship)._parts_hold


def test_the_parts_time_observer_answers_for_both_travel_functions():
    calls = []

    def observer(ship, state, body):
        calls.append((ship, state, body))
        return 2.5

    _h.travel_set_parts_time_observer(observer)
    try:
        ship, target = _npc_and_target()
        assert _flight_hold(ship, target) == 2.5 + TICK_DELTA
        assert _h.warp_parts_warp_time(ship) == 2.5 + TICK_DELTA + _boost()
    finally:
        _h.travel_set_parts_time_observer()
    assert len(calls) == 2
    for s, state, body in calls:
        assert s is ship
        assert state == "warp"
        # The C time_to_reach as a callable (the binding's own row; never
        # fetched off the module by name: checkpoint A sweep A8c-3).
        assert body.__name__ == "art_time_to_reach"
        assert body(ship, "warp") == _h.art_time_to_reach(ship, "warp")


def test_the_observer_can_run_the_body():
    """body(ship, state) is the C time_to_reach: 0.0 on a rig-less ship, so
    no hold."""
    seen = []

    def observer(ship, state, body):
        seen.append(body(ship, state))
        return seen[-1]

    _h.travel_set_parts_time_observer(observer)
    try:
        ship, target = _npc_and_target()
        assert _flight_hold(ship, target) == 0.0
        assert _h.warp_parts_warp_time(ship) == 0.0
    finally:
        _h.travel_set_parts_time_observer(None)
    assert seen == [0.0, 0.0]


def test_a_raising_observer_is_fail_open_as_time_to_reach_was():
    def observer(ship, state, body):
        raise RuntimeError("parts")

    _h.travel_set_parts_time_observer(observer)
    try:
        ship, target = _npc_and_target()
        assert _flight_hold(ship, target) == 0.0
        assert _h.warp_parts_warp_time(ship) == 0.0
    finally:
        _h.travel_set_parts_time_observer()


@pytest.mark.parametrize("off", [(), (None,)])
def test_the_seam_clears_with_no_argument_and_with_none(off):
    calls = []
    _h.travel_set_parts_time_observer(lambda s, st, b: calls.append(1) or 3.0)
    _h.travel_set_parts_time_observer(*off)
    ship, _ = _npc_and_target()
    assert _h.warp_parts_warp_time(ship) == 0.0
    assert calls == []


def test_a_non_callable_is_refused():
    with pytest.raises(TypeError):
        _h.travel_set_parts_time_observer(3)
    ship, _ = _npc_and_target()
    assert _h.warp_parts_warp_time(ship) == 0.0


def test_the_knob_reaches_c_and_python_callers_and_undoes(monkeypatch):
    mp = pytest.MonkeyPatch()
    parts_time.knob(mp, lambda ship, state: 4.0 if state == "warp" else 0.0)
    ship, target = _npc_and_target()
    assert _h.warp_parts_warp_time(ship) == 4.0 + TICK_DELTA + _boost()
    assert articulation.time_to_reach(ship, "warp") == 4.0
    assert articulation.time_to_reach(ship, "cruise") == 0.0
    mp.undo()
    assert articulation.time_to_reach is _h.art_time_to_reach
    assert _h.warp_parts_warp_time(ship) == 0.0


def test_clear_in_flight_clears_the_seam_and_the_slot():
    mp = pytest.MonkeyPatch()
    try:
        parts_time.install(mp, lambda ship, state, body: 6.0)
        ship, _ = _npc_and_target()
        assert _h.warp_parts_warp_time(ship) == 6.0 + TICK_DELTA + _boost()
        clear_in_flight()
        ship, _ = _npc_and_target()
        assert _h.warp_parts_warp_time(ship) == 0.0
        assert parts_time._PARTS_TIME.fn is None
    finally:
        mp.undo()
    ship, _ = _npc_and_target()
    assert _h.warp_parts_warp_time(ship) == 0.0
