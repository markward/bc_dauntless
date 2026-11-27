"""The shuttle service's C module entry points refuse off the main thread
FIRST (Ruling T19b-2, D7-4; native/src/host/shuttle_native.h THREADS):
`tick`, `reset`, `set_enabled` and `on_region_built` raise RuntimeError
off the main thread before any read or write, so the roster,
its records and the service's flags are as they were.

`tick` never raises an Exception on the main thread (Ruling T19b-3), but
the refusal is not one of its `except Exception` paths: the deleted
Python tick had no thread check, and its swallow covered only its `try`
body, after the `enabled` early-out. The check sits before both, so the
refusal propagates (nothing printed, nothing recorded)."""
from tests.helpers import main_thread
import threading

import pytest

import App
from engine.appc import native_combat as nc
from engine.systems import shuttle_service as ss
from tests.unit.test_shuttle_service import (  # noqa: F401 - the fixture
    _only_the_first, _sets_holding_shuttles, _sim, world)


def _snapshot():
    rows = []
    for o in ss.roster():
        held = None if o.ship is None else o.ship.GetContainingSet()
        rows.append((o, o.phase, o.leg, o.timer, o.ship,
                     None if held is None else held.GetName()))
    return (rows, ss.enabled(), sorted(ss._tick_errors),
            sorted(_sets_holding_shuttles()))


def _off_main(monkeypatch):
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)


def _flying(world):
    s = _only_the_first()
    _sim(5.0)
    assert s.phase is ss.Phase.UNDOCKING
    return s


def test_off_main_tick_refuses_first(world, monkeypatch, capsys):
    _flying(world)
    capsys.readouterr()
    before = _snapshot()
    _off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="main thread"):
        ss.tick(1.0)
    monkeypatch.undo()
    assert _snapshot() == before
    assert capsys.readouterr().out == ""


def test_off_main_tick_refuses_even_switched_off(world, monkeypatch):
    """Before the `enabled` early-out: the thread is checked first."""
    try:
        ss.set_enabled(False)
        _off_main(monkeypatch)
        with pytest.raises(RuntimeError, match="main thread"):
            ss.tick(1.0)
        monkeypatch.undo()
    finally:
        ss.set_enabled(True)


def test_off_main_reset_refuses_first(world, monkeypatch):
    _flying(world)
    before = _snapshot()
    assert before[0] and before[3]
    _off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="main thread"):
        ss.reset()
    monkeypatch.undo()
    assert _snapshot() == before


def test_off_main_set_enabled_refuses_first(world, monkeypatch):
    _flying(world)
    before = _snapshot()
    _off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="main thread"):
        ss.set_enabled(False)
    monkeypatch.undo()
    assert ss.enabled() is True
    assert _snapshot() == before


def test_off_main_on_region_built_refuses_first(world, monkeypatch):
    """After a reset the service is not started; on the main thread the
    rebuilt region starts it (ten records), off it nothing happens."""
    ss.reset()
    assert ss.roster() == []
    pSet = App.g_kSetManager.GetSet("Starbase12")
    _off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="main thread"):
        ss.on_region_built(pSet, "Starbase12")
    monkeypatch.undo()
    assert ss.roster() == []
    ss.on_region_built(pSet, "Starbase12")
    assert len(ss.roster()) == 10
