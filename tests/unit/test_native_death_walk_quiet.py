"""The native ship death walk's quiet pin (native App layer Stage 9+10 Task
C1; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§11 "Quiet pins", §6.2 C1): native/src/host/death_walk.cc.

The behaviour (callout order, re-entrancy, the AI teardown, the lock scan)
is R6's (tests/unit/test_death_schedule_vectors.py). Here: ``death.ship``
(``ship_death.advance``) with dying ships and hulks but no blast, final
barrage or throes end due enters no Python at all; the probe sees the
Python a due blast enters; the walk pushes no native context (Stage 8
ruling: ship_death.advance was never a Stage 4 exit DRIVER); and the
readback answers the table's state."""
import functools
import sys

import pytest

import _dauntless_host as _h
from engine.appc import death_cascade, ship_death


def _python_frames(fn):
    """The Python functions entered while fn() runs (sys.setprofile sees
    every Python frame; a C call is a 'c_call', not counted)."""
    entered = []

    def prof(frame, event, _arg):
        if event == "call":
            entered.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return entered


class _Ship:
    """A dying ship's surface as the walk calls it."""

    def __init__(self, name):
        self.name = name
        self.calls = []

    def SetDead(self):
        self.calls.append(("SetDead", _h.native_context()))

    def GetRadius(self):
        return 1.0

    def GetRandomPointOnModel(self):
        return (0.0, 0.0, 0.0)


def _showing(n):
    """A blast's stream that never damages (9 of 10): the C blast then calls
    only the presentation callouts (death_native.h THE THROES)."""
    return 9


def _quiet_presentation(monkeypatch, blast=None):
    """The blast's Python callouts (death_cascade's SDK Effects / sounds,
    called by name from the C blast since Task 12 slice 3d)."""
    monkeypatch.setattr(death_cascade, "_debris_explosion",
                        blast or (lambda ship, point, size, rand=None: None))
    monkeypatch.setattr(death_cascade, "_light", lambda ship, size: None)
    monkeypatch.setattr(death_cascade, "_death_sound", lambda ship: None)


@pytest.fixture(autouse=True)
def _clean():
    ship_death.reset()
    yield
    ship_death.reset()


def _begin(ship, duration, blasts):
    _h.death_begin(ship, duration, blasts, _showing)


def test_dying_ships_and_hulks_with_nothing_due_walk_without_python(
        monkeypatch):
    fired = []
    _quiet_presentation(
        monkeypatch, lambda ship, point, size, rand=None: fired.append(ship))
    monkeypatch.setattr(death_cascade, "_fire_final",
                        lambda ship: fired.append(("final", ship)))
    hulk, a, b = _Ship("hulk"), _Ship("a"), _Ship("b")
    _begin(hulk, 0.1, [])
    _begin(a, 10.0, [0.0, 5.0])
    _begin(b, 12.0, [0.0, 6.0])
    ship_death.advance(0.25)          # the first blasts, the hulk dies
    assert [e["phase"] for e in ship_death.entries()] == [
        "hulk", "throes", "throes"]
    fired.clear()
    # A partial, not a lambda: the probe must not see a frame of its own.
    assert _python_frames(functools.partial(ship_death.advance, 0.25)) == []
    assert fired == []
    assert [e["time_left"] for e in ship_death.entries()][1:] == [
        10.0 - 0.25 - 0.25, 12.0 - 0.25 - 0.25]


def test_the_probe_sees_a_due_blast(monkeypatch):
    # The blast is C (Task 12 slice 3d); the probe sees the Python it calls
    # out to: the debris explosion (SDK Effects).
    def blast(ship, point, size, rand=None):
        pass
    _quiet_presentation(monkeypatch, blast)
    monkeypatch.setattr(death_cascade, "_fire_final", lambda ship: None)
    _begin(_Ship("a"), 10.0, [0.0])
    assert "test_the_probe_sees_a_due_blast.<locals>.blast" in \
        _python_frames(lambda: ship_death.advance(0.25))


def test_the_walk_pushes_no_native_context(monkeypatch):
    seen = []
    _quiet_presentation(
        monkeypatch, lambda ship, point, size, rand=None: seen.append(
            ("blast", _h.native_context())))
    monkeypatch.setattr(death_cascade, "_fire_final",
                        lambda ship: seen.append(("final", _h.native_context())))
    # ET_OBJECT_DESTROYED is the C broadcast (Task 12 slice 3d): seen at
    # the event manager it posts to.
    import App
    add = App.g_kEventManager.AddEvent

    def post(evt):
        if evt.GetEventType() == App.ET_OBJECT_DESTROYED:
            seen.append(("destroyed", _h.native_context()))
        return add(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", post)
    ship = _Ship("a")
    _begin(ship, 0.25, [0.0])
    ship_death.advance(0.25)
    plain = _h.native_context()
    assert seen == [("blast", plain), ("final", plain), ("destroyed", plain)]
    assert ship.calls == [("SetDead", plain)]


def test_the_readback_is_the_table():
    ship = _Ship("a")
    _h.death_begin(ship, 3.0, [0.0, 0.5], None)
    (e,) = ship_death.entries()
    assert e["ship"] is ship and e["phase"] == "throes"
    assert e["time_left"] == 3.0
    assert e["cascade"] == {
        "duration": 3.0, "elapsed": 0.0, "blasts": [0.0, 0.5],
        "next_index": 0, "last_sound_at": None, "final_fired": False,
        "rand": None}
    assert ship_death.is_targetable_wreck(ship) is True
    ship_death.forget(ship)
    assert ship_death.entries() == []
    assert ship_death.is_targetable_wreck(ship) is False
