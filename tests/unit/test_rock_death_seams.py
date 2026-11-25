"""The rock death's and the chunk spawn's TEST-ONLY observers (T20 slice
20-R0; prepass plan §4.3): each stands in for its callee at the call, the
body is never run unless the observer runs it, and None turns it off.

- the break-up observer (rocks_native.h THE ROCK-DEATH OBSERVERS):
  ``fn(rock, pSet, name, killer, body)`` at the rock death's break-up;
- the ghost observer: ``fn(objs, body)`` at the break-up's ghosting;
- the chunk-spawn observer (breakup_native.h THE PART-CHECK OBSERVERS):
  ``fn(args, body)`` at the split's chunk spawn.
"""
import pytest

import _dauntless_host as _h

import App
from engine import host_io
from tests.helpers import chunk_spawn, rock_breakup_seam
from tests.unit.test_rock_class import _make


@pytest.fixture(autouse=True)
def _fresh_sets():
    yield
    if App.g_kSetManager.GetSet("SeamTest") is not None:
        App.g_kSetManager.DeleteSet("SeamTest")


def _big_rock_in_set(name="Seam Rock"):
    from engine.rocks import death
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(6.0)
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "SeamTest")
    pSet.AddObjectToSet(rock, name)
    return death, rock, pSet


def test_the_breakup_observer_stands_in_at_the_rock_death(monkeypatch):
    death, rock, pSet = _big_rock_in_set()
    seen = []
    monkeypatch.setattr(rock_breakup_seam._BREAKUP, "fn",
                        lambda *a: seen.append(a))
    killer = _make(App.GENUS_ASTEROID)
    death.begin(rock, killer)
    assert len(seen) == 1
    got_rock, got_set, got_name, got_killer, body = seen[0]
    assert (got_rock, got_set, got_name, got_killer) == (
        rock, pSet, "Seam Rock", killer)
    assert callable(body)
    # The body did not run: no piece joined the set.
    assert pSet.GetObject("Seam Rock - Remnant") is None
    assert death.is_dying_rock(rock)


def test_the_breakup_observer_body_runs_the_break_up(monkeypatch):
    death, rock, pSet = _big_rock_in_set()
    monkeypatch.setattr(rock_breakup_seam._BREAKUP, "fn",
                        lambda r, s, n, k, body: body(r, s, n, k))
    death.begin(rock)
    assert pSet.GetObject("Seam Rock - Remnant") is not None


def test_the_ghost_observer_stands_in_at_the_break_up(monkeypatch):
    death, rock, pSet = _big_rock_in_set()
    seen = []
    monkeypatch.setattr(rock_breakup_seam._GHOST, "fn",
                        lambda objs, body: seen.append((list(objs), body)))
    death.begin(rock)
    assert len(seen) == 1
    objs, body = seen[0]
    assert objs[0] is rock and len(objs) > 1
    assert callable(body)
    # The body did not run: nothing was ghosted.
    assert death.ghost_entries() == []


def test_the_ghost_observer_body_ghosts(monkeypatch):
    death, rock, pSet = _big_rock_in_set()
    monkeypatch.setattr(rock_breakup_seam._GHOST, "fn",
                        lambda objs, body: body(objs))
    death.begin(rock)
    assert death.ghost_entries() != []


def test_the_helpers_intercept_and_ghost_stand_in(monkeypatch):
    death, rock, pSet = _big_rock_in_set()
    seen = []
    rock_breakup_seam.intercept(monkeypatch, lambda *a: seen.append(a))
    death.begin(rock)
    assert [a[:3] for a in seen] == [(rock, pSet, "Seam Rock")]


def test_the_ghost_helper_stands_in_at_the_break_up(monkeypatch):
    death, rock, pSet = _big_rock_in_set()
    seen = []
    rock_breakup_seam.ghost(monkeypatch, lambda objs: seen.append(list(objs)))
    death.begin(rock)
    # The break-up ran (its pieces joined) and its ghosting was the helper's.
    remnant = pSet.GetObject("Seam Rock - Remnant")
    assert remnant is not None
    assert len(seen) == 1 and seen[0][0] is rock and remnant in seen[0]
    assert death.ghost_entries() == []


def _rig_split(monkeypatch):
    from engine.appc import debris_chunk, hull_breakup
    from tests.unit.test_hull_breakup_parts import _Ship, _part
    debris_chunk.clear(True)
    hull_breakup.reset()
    monkeypatch.setattr(
        host_io, "hull_split_parts",
        lambda iid: [_part(1, 21, 600, (1.0, -.5, -.5), (2.0, .5, .5))])
    return hull_breakup, _Ship(radius=3.5)


def test_the_chunk_spawn_observer_stands_in_at_the_split(monkeypatch):
    hull_breakup, ship = _rig_split(monkeypatch)
    seen = []

    def obs(args, body):
        seen.append((args, body))
        return ("stood in", args[0])
    monkeypatch.setattr(chunk_spawn._SPAWN, "fn", obs)
    try:
        out = hull_breakup.after_wear(ship, 11, now=10.0)
        assert out == [("stood in", 21)]
        (args, body), = seen
        assert args[0] == 21 and args[1] is ship and args[2] == 600
        assert args[3] == pytest.approx((1.5, 0.0, 0.0))
        assert args[4] == pytest.approx(0.75)
        assert args[5] == pytest.approx(120.0) and args[6] == 4000
        assert callable(body)
        # The body did not run: no chunk is live.
        assert _h.chunks_live() == []
    finally:
        from engine.appc import debris_chunk
        debris_chunk.clear(True)
        hull_breakup.reset()


def test_the_chunk_spawn_observer_body_spawns(monkeypatch):
    hull_breakup, ship = _rig_split(monkeypatch)
    monkeypatch.setattr(chunk_spawn._SPAWN, "fn",
                        lambda args, body: body(*args))
    try:
        (chunk,) = hull_breakup.after_wear(ship, 11, now=10.0)
        assert _h.chunks_live() == [chunk]
    finally:
        from engine.appc import debris_chunk
        debris_chunk.clear(True)
        hull_breakup.reset()


def test_the_helpers_intercept_the_chunk_spawn(monkeypatch):
    hull_breakup, ship = _rig_split(monkeypatch)
    calls = []
    chunk_spawn.intercept(monkeypatch,
                          lambda *a, **k: calls.append(a) or ("x", a[0]))
    try:
        assert hull_breakup.after_wear(ship, 11, now=10.0) == [("x", 21)]
        assert [a[0] for a in calls] == [21]
    finally:
        hull_breakup.reset()


@pytest.mark.parametrize("setter", [
    "rock_death_set_breakup_observer", "rock_death_set_ghost_observer",
    "rock_death_set_plan_observer", "breakup_set_chunk_spawn_observer"])
def test_a_non_callable_observer_is_refused(setter):
    with pytest.raises(TypeError):
        getattr(_h, setter)(3)
    getattr(_h, setter)()          # no argument: off
    getattr(_h, setter)(None)


def test_the_clear_turns_the_observers_off(monkeypatch):
    """The slots AND the C observers: after clear() a rock death breaks up,
    plans and ghosts for real, and the split spawns a real chunk, none of
    them asking the observer that was set."""
    asked = []

    def fn(*a):
        asked.append(a)
        return None
    rock_breakup_seam._BREAKUP.fn = fn
    rock_breakup_seam._GHOST.fn = fn
    rock_breakup_seam._PLAN.fn = fn
    chunk_spawn._SPAWN.fn = fn
    rock_breakup_seam.clear()
    chunk_spawn.clear()
    assert rock_breakup_seam._BREAKUP.fn is None
    assert rock_breakup_seam._GHOST.fn is None
    assert rock_breakup_seam._PLAN.fn is None
    assert chunk_spawn._SPAWN.fn is None
    death, rock, pSet = _big_rock_in_set()
    death.begin(rock)
    assert pSet.GetObject("Seam Rock - Remnant") is not None
    assert death.ghost_entries() != []
    hull_breakup, ship = _rig_split(monkeypatch)
    try:
        (chunk,) = hull_breakup.after_wear(ship, 11, now=10.0)
        assert _h.chunks_live() == [chunk]
    finally:
        from engine.appc import debris_chunk
        debris_chunk.clear(True)
        hull_breakup.reset()
    assert asked == []
