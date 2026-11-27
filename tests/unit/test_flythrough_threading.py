"""The flythrough registry's writers are main-thread only and refuse while
a compute is released (checkpoint A sweep M3, T15-2 F1).

warp_state.end_flythrough() (every ship), sync_flythrough and reset mutate
the C registry (native/src/host/travel_native.cc flythrough()) and, for the
first two, every registered ship's warp state, with no object of their own
to name: they refuse off the main thread FIRST, RuntimeError,
nothing written (the AB-2 pattern), and refuse while a released compute
runs (the compute tripwire, mirror.h). end_flythrough(ship) already
refused through the ship.
"""
from tests.helpers import main_thread
import threading
import time

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import warp_state
from engine.appc.subsystems import WarpEngineSubsystem

WARPING = WarpEngineSubsystem.WES_WARPING
NOT_WARPING = WarpEngineSubsystem.WES_NOT_WARPING


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    warp_state.reset()
    yield
    warp_state.reset()
    nc.reset()


def _flying(name="Flyer"):
    ship = App.ShipClass_Create(name)
    ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
    warp_state.set_state(ship, WARPING)
    warp_state.begin_flythrough(ship)
    return ship


def _snapshot(ships):
    return (list(warp_state.flythrough_ships()),
            [warp_state.get_state(s) for s in ships])


_DOORS = {
    "end_flythrough": lambda: warp_state.end_flythrough(),
    "sync_flythrough": lambda: warp_state.sync_flythrough(False),
    "reset": lambda: warp_state.reset(),
}


@pytest.mark.parametrize("door", sorted(_DOORS))
def test_off_the_main_thread_nothing_is_written(door, monkeypatch):
    ships = [_flying("A"), _flying("B")]
    before = _snapshot(ships)
    assert before == (ships, [WARPING, WARPING])
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)
    with pytest.raises(RuntimeError, match="main thread"):
        _DOORS[door]()
    monkeypatch.undo()
    assert _snapshot(ships) == before


@pytest.mark.parametrize("door", sorted(_DOORS))
def test_on_the_main_thread_the_door_still_works(door):
    ships = [_flying("A"), _flying("B")]
    _DOORS[door]()
    assert warp_state.flythrough_ships() == []
    want = WARPING if door == "reset" else NOT_WARPING
    assert [warp_state.get_state(s) for s in ships] == [want, want]


def _motion_ship():
    from engine.appc.subsystems import ImpulseEngineSubsystem
    ship = App.ShipClass_Create("Mover")
    ies = ImpulseEngineSubsystem("Impulse")
    ship.SetImpulseEngineSubsystem(ies)
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.7)
    ship.SetSpeed(1.0, App.TGPoint3(0.0, 1.0, 0.0), 0)
    return ship


@pytest.mark.parametrize("door", sorted(_DOORS))
def test_a_released_compute_refuses_the_door(door):
    """Another thread named the main thread (tests/helpers/main_thread.py) calls the
    door while the main thread's kernel M step is released: the compute
    tripwire refuses it, nothing written."""
    ships = [_flying("A"), _flying("B")]
    mover = _motion_ship()
    before = _snapshot(ships)
    out = {}

    def other():
        until = time.monotonic() + 10.0
        while (_h.combat_compute_depth() == 0
               and time.monotonic() < until):
            time.sleep(0.0005)
        out["depth"] = _h.combat_compute_depth()
        main_thread.set_ident(threading.get_ident())
        try:
            _DOORS[door]()
        except RuntimeError as e:
            out["error"] = str(e)
        finally:
            main_thread.set_ident(None)
        _h.combat_gil_probe_step()

    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    th = threading.Thread(target=other)
    _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
    try:
        th.start()
        _h.combat_motion_step_rows([_h.handle_of(mover)], -1, 1.0 / 60.0,
                                   0, False)
        th.join(10.0)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        _h.combat_compute_take(5)
    assert not th.is_alive()
    assert out.get("depth", 0) >= 1, out
    assert "released compute" in out.get("error", ""), out
    assert _snapshot(ships) == before
