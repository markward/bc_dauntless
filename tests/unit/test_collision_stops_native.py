"""The collision walk's stops in C, the SDK event posts as callouts (native
App layer Stage 11+12 Task C4; spec docs/superpowers/specs/2026-11-20-
native-app-stage11-12-design.md §6.2 C4 and §6.3, ruling 4).

``native_collisions.tick`` is the setup (the roster, the refusals, begin)
and ONE ``_h.collisions_run(dt, ship_instances, objects)``, which walks the
stops natively (native/src/host/collision_stops.h):

* IMPACT: ``collisions._emit_planet_collision(a, b)``; then, unless either
  party is a debris chunk, ``_emit_cloaked_collision(a, b)`` and
  ``_emit_object_collision(a, b, contact, |j|, b_offset)`` -- each looked up
  by name at its call; then per movable side, A before B, the hull trace and
  the damage entry. All the posts come before any damage (E1M2's Haven
  counts because ET_PLANET_COLLISION posts before the impact damage).
* A handler runs synchronously inside its post, and the walk re-reads live
  state after every stop: a handler's change is seen by every later pair.

The damage entries are observed through ``native_collisions.
_damage_observer`` (TEST ONLY: called with each entry's ``(args, kwargs)``
exactly as ``combat.apply_hit`` was called before C4). The contract replay
is tests/unit/test_collision_vectors.py (R2). Nothing here boots a mission.
"""
from __future__ import annotations

import _dauntless_host as _h
import pytest

import App

from engine.appc import collisions, debris_chunk, native_collisions
from engine.appc import native_combat as nc
from engine.core.game import _set_current_game
from tests.helpers import collision_diff as cd

DT = 1.0 / 60.0
_KEEP = []
_FLAG = {}


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
    debris_chunk.clear(False)
    nc.reset()
    native_collisions.reset_counts()
    _FLAG.clear()
    yield
    _h.combat_coll_end()
    App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
    debris_chunk.clear(False)
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()
    _set_current_game(None)
    _FLAG.clear()
    del _KEEP[:]


def _stream(monkeypatch):
    """The stage's SDK-observable stream: each emit call by name, each
    AddEvent post (type, destination), each damage entry (its ship)."""
    out = []
    for name in cd.EMITS:
        real = getattr(collisions, name)

        def emit(*a, _real=real, _name=name, **k):
            out.append(("emit", _name))
            return _real(*a, **k)
        monkeypatch.setattr(collisions, name, emit)
    real_add = App.g_kEventManager.AddEvent

    def add_event(evt):
        out.append(("event", evt.GetEventType(), evt.GetDestination()))
        return real_add(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)
    monkeypatch.setattr(native_collisions, "_damage_observer",
                        lambda args, kw: out.append(("hit", args[0], kw)))
    return out


def _run_until_hit(objs, stream, frames=30, beat=None):
    """Frames of the stage until one has a damage entry: that frame's
    stream."""
    drive = cd._v_drive(objs)
    for f in range(frames):
        del stream[:]
        drive(f)
        if beat is not None:
            beat(f)
        collisions.tick_collisions(DT)
        if any(e[0] == "hit" for e in stream):
            return list(stream)
    raise AssertionError("no impact in %d frames" % frames)


def test_impact_callout_order(monkeypatch):
    """Ship-ship: planet, cloaked, object (A then B), then A's hit, then
    B's. Planet-ship: ET_PLANET_COLLISION posts first, before the object
    events and the (ship's) damage. Chunk-ship: only the planet call (it
    posts nothing), no cloaked or object call, no event; then the damage."""
    stream = _stream(monkeypatch)
    s = cd._v_set("Order")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.0, 0.0, 0.0), (-3.0, 0.0, 0.0))
    _KEEP.extend([s, a, b])
    got = _run_until_hit([a, b], stream)
    assert got == [
        ("emit", "_emit_planet_collision"),
        ("emit", "_emit_cloaked_collision"),
        ("emit", "_emit_object_collision"),
        ("event", App.ET_OBJECT_COLLISION, a),
        ("event", App.ET_OBJECT_COLLISION, b),
        ("hit", a, got[5][2]),
        ("hit", b, got[6][2]),
    ], got
    assert got[5][2]["single_impact"] is True
    assert got[5][2]["source"] is b and got[6][2]["source"] is a

    App.g_kSetManager._sets.clear()
    p = cd._v_planet(cd._v_set("Planet"), "Haven", (0.0, 0.0, 0.0), 50.0)
    r = cd._v_ship(p.GetContainingSet(), "Rammer", (0.0, 41.0, 0.0),
                   (0.0, -6.0, 0.0))
    _KEEP.extend([p, r])
    got = _run_until_hit([r], stream)
    assert got == [
        ("emit", "_emit_planet_collision"),
        ("event", App.ET_PLANET_COLLISION, r),
        ("emit", "_emit_cloaked_collision"),
        ("emit", "_emit_object_collision"),
        ("event", App.ET_OBJECT_COLLISION, p),
        ("event", App.ET_OBJECT_COLLISION, r),
        ("hit", r, got[6][2]),
    ], got

    App.g_kSetManager._sets.clear()
    s3 = cd._v_set("Chunk")
    parent = cd._v_ship(s3, "Parent", (-50.0, 0.0, 0.0))
    target = cd._v_ship(s3, "Target", (0.0, 0.0, 0.0), radius=2.0)
    chunk = cd._v_chunk(parent, s3, "c0", (4.0, 0.2, 0.0), (-3.0, 0.0, 0.0),
                        (0.1, 0.3, -0.2), 0)
    _KEEP.extend([s3, parent, target, chunk])
    got = _run_until_hit([parent, target], stream, frames=60,
                         beat=lambda f: cd._v_chunk_tick())
    assert got == [
        ("emit", "_emit_planet_collision"),
        ("hit", target, got[1][2]),
        ("hit", chunk, got[2][2]),
    ], got


def _shields_down(_dest, evt):
    """ET_PLANET_COLLISION handler: the first one lowers the shielded
    ship's shields (GREEN alert), before its own pair later in the walk."""
    ship = _FLAG.get("shielded")
    if ship is not None and not _FLAG.get("done"):
        _FLAG["done"] = True
        from engine.appc.ships import ShipClass
        ship.SetAlertLevel(ShipClass.GREEN_ALERT)


def _handler_scene(monkeypatch, with_handler):
    stream = _stream(monkeypatch)
    s = cd._v_set("Handler")
    planet = cd._v_planet(s, "Haven", (0.0, 0.0, 0.0), 50.0)
    rammer = cd._v_ship(s, "Rammer", (0.0, 41.0, 0.0), (0.0, -6.0, 0.0))
    ship = cd._v_ship(s, "Shielded", (0.0, 400.0, 0.0), shields_up=True,
                      half=(1.0, 3.0, 0.5), radius=2.0)
    # At 402.2 the rock meets the bubble in frame 0: a shielded hit on the
    # ship (bypass_shields False) when no handler lowers the shields.
    rock = cd._v_rock(s, "Rock", (0.0, 402.2, 0.0), (0.0, -4.0, 0.0))
    _KEEP.extend([s, planet, rammer, ship, rock])
    if with_handler:
        _FLAG["shielded"] = ship
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_PLANET_COLLISION, None,
            __name__ + "._shields_down")
    del stream[:]           # the scene's own posts (set entries)
    collisions.tick_collisions(DT)
    return stream, rammer, ship, rock


def _frame_hits(stream, who):
    return [e[2] for e in stream if e[0] == "hit" and e[1] is who]


def test_handler_change_seen_by_next_pair(monkeypatch):
    """A planet-collision handler (the first pair's, posted before any
    damage) lowers a later pair's ship's shields: that pair, later in the
    SAME walk, reads them down. Without the handler the same frame gives
    the ship a shielded hit."""
    stream, rammer, ship, rock = _handler_scene(monkeypatch, False)
    assert ("event", App.ET_PLANET_COLLISION, rammer) in stream
    control = _frame_hits(stream, ship)
    assert [kw["bypass_shields"] for kw in control] == [False], control
    monkeypatch.undo()
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()

    stream, rammer, ship, rock = _handler_scene(monkeypatch, True)
    events = [e for e in stream if e[0] == "event"]
    assert events[0] == ("event", App.ET_PLANET_COLLISION, rammer)
    assert _FLAG.get("done") is True
    assert _frame_hits(stream, rock), stream
    assert not [kw for kw in _frame_hits(stream, ship)
                if kw["bypass_shields"] is False], stream


def test_the_walk_units_look_modules_up_in_sys_modules():
    """Track C fix round 1, C-m4: the per-tick native walks of Track C (the
    stops, the rock ghost pairs, the debris chunks) find a callout's module
    in sys.modules (native/src/host/sys_module.h), never through
    py::module_::import (builtins.__import__ on every lookup)."""
    from pathlib import Path
    host = Path(__file__).resolve().parents[2] / "native" / "src" / "host"
    for name in ("collision_stops.cc", "rock_ghosts.cc", "debris_chunks.cc"):
        text = (host / name).read_text()
        assert "module_::import" not in text, name
        assert "sys_module(" in text, name
