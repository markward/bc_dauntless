"""TEST-ONLY `_dauntless_host.test_travel_store_flight(ship, flight)` (T20
slice 20-G5a commit C2): travel's own store_flight, the in-system warp
flight in the ship's instance dict and its presence on the Object row in ONE
call, for tests/helpers/death_schedule_diff.py's "transit" op (before: the
dict by hand and the row through the generic combat_set_i). THE MAIN-THREAD
RULE first."""
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _flight():
    return _h.warp_make_heading_flight((0.0, 1.0, 0.0), 0.0, {})


def _transit(ship):
    return _h.combat_dump(handle_of(ship))["_insystem_warp_transit"]


def test_it_writes_the_flight_and_the_row_together():
    ship = App.ShipClass_Create("Flight Ship")
    flight = _flight()
    _h.test_travel_store_flight(ship, flight)
    assert ship.__dict__["_insystem_warp_flight"] is flight
    assert _transit(ship) == 1
    _h.test_travel_store_flight(ship, None)
    assert "_insystem_warp_flight" not in ship.__dict__
    assert _transit(ship) == 0
    _h.test_travel_store_flight(ship, None)     # clearing none: nothing
    assert _transit(ship) == 0


def test_a_flight_that_is_no_warp_flight_is_refused_before_any_write():
    ship = App.ShipClass_Create("Flight Ship")
    with pytest.raises(RuntimeError, match="Unable to cast"):   # pybind's
        _h.test_travel_store_flight(ship, object())
    assert "_insystem_warp_flight" not in ship.__dict__
    assert _transit(ship) == 0


def test_off_the_main_thread_nothing_is_written():
    ship = App.ShipClass_Create("Flight Ship")
    flight = _flight()
    _h.test_travel_store_flight(ship, flight)
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^test_travel_store_flight: off the main thread"):
            _h.test_travel_store_flight(ship, None)
    finally:
        _h.test_set_main_ident(None)
    assert ship.__dict__["_insystem_warp_flight"] is flight
    assert _transit(ship) == 1


def test_the_thread_is_checked_before_configure():
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^test_travel_store_flight: off the main thread"):
            _h.test_travel_store_flight(object(), None)
    finally:
        _h.test_set_main_ident(None)
