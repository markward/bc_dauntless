"""The part check's TEST-ONLY observers (checkpoint A sweep A2;
native/src/host/breakup_native.h THE PART-CHECK OBSERVERS).

``hull_breakup.after_wear`` and ``part_severance.record_hit`` are C. Their C
callers ask an observer first: ``breakup_set_after_wear_observer`` at the
damage queues' three part checks (the warp-core wound's last record, a
visible-damage hole, an internal blast) and HIT_PRESENT's hull wear;
``severance_set_record_hit_observer`` at HIT_PRESENT's severance. With one
set, the call is ``observer(args, body)`` INSTEAD: ``args`` the positional
tuple the C caller passes, ``body`` the binding. Pinned here, per site: one
call with the exact arguments, the module attribute not consulted, the body
running the real part check when the observer calls it, and nothing of it
when the observer does not.
"""
import contextlib

import pytest

import App

import _dauntless_host as _h
from engine.appc import (damage_geometry, hit_feedback, hull_breakup,  # noqa: F401
                         internal_blast, part_severance, visible_damage,
                         warp_core_breach)
from engine.appc import effect_queue as eq
from engine.appc.math import TGPoint3
from tests.helpers import game_clock
from tests.helpers import hit_present_corpus as corpus
from tests.helpers import part_check
from tests.helpers.damage_queue_rig import rig as _rig


@contextlib.contextmanager
def _hp_world(mp):
    """The R9 corpus' World (tests/unit/test_hit_present_native.py's):
    real ships and hulls, E and P eligible, the clock pinned at 0."""
    from engine.core.game import Game, _set_current_game
    from tests.helpers.headless_models import Models
    corpus._reset()
    App.g_kSetManager._sets.clear()
    try:
        with Models(mp) as models:
            w = corpus.World(mp, models)
            w.raise_after_wear = False
            game = Game()
            game.SetPlayer(w.ships["P"])
            _set_current_game(game)
            corpus.set_eligible(
                w, [lb for lb, v in corpus.SHIPS.items() if v[2]])
            game_clock.pin(mp, 0.0)
            yield w
    finally:
        corpus._reset()
        _set_current_game(None)
        App.g_kSetManager._sets.clear()


def _deliver(w, label, shape, weapon):
    inputs = corpus.inputs_of(w, corpus._hit(label, shape, weapon))
    eq.emit(eq.HIT_PRESENT, *eq.hit_present_operands(**inputs))
    eq.boundary()


def _module_patches(mp):
    """Module patches that must NOT be called while an observer stands in."""
    patched = []
    mp.setattr(hull_breakup, "after_wear",
               lambda *a, **k: patched.append(("after_wear", a)))
    mp.setattr(part_severance, "record_hit",
               lambda *a, **k: patched.append(("record_hit", a)))
    return patched


def _asked(mp):
    """The real part check's first by-name ask (breakup_native.cc
    after_wear: damage_geometry.breakables_allowed_for), refused so the
    check goes no further."""
    asked = []
    mp.setattr(damage_geometry, "breakables_allowed_for",
               lambda ship: asked.append(ship) or False)
    return asked


def _observer(seen, body_of, call_through):
    def observer(args, body):
        seen.append(args)
        assert body is body_of
        if call_through:
            body(*args)
    return observer


@pytest.mark.parametrize("call_through", [True, False])
@pytest.mark.parametrize("site", ["breach", "visible", "blast", "hit"])
def test_the_after_wear_observer_stands_in_at_each_c_call(
        monkeypatch, site, call_through):
    seen = []
    if site == "hit":
        with _hp_world(monkeypatch) as w:
            patched = _module_patches(monkeypatch)
            asked = _asked(monkeypatch)
            part_check.install_after_wear(
                monkeypatch,
                _observer(seen, _h.breakup_after_wear, call_through))
            game_clock.set_time(2.0)
            _deliver(w, "E", "hull_big", "torpedo")
            ship = w.ships["E"]
            mine = w.instances[ship]
        [(s, iid)] = seen
        assert s is ship
        assert type(iid) is _h.InstanceId and iid == mine
    else:
        with _rig(monkeypatch) as rig:
            ship = rig.ship()
            iid = rig.realise(ship)
            si = rig.instances
            patched = _module_patches(monkeypatch)
            asked = _asked(monkeypatch)
            part_check.install_after_wear(
                monkeypatch,
                _observer(seen, _h.breakup_after_wear, call_through))
            if site == "breach":
                warp_core_breach.arm(ship)
                for dt in (0.0, 0.5, 0.5, 0.5):
                    warp_core_breach.advance(dt, si)
                want = (ship, iid, si)
            elif site == "visible":
                visible_damage.queue_world_hole(
                    ship, TGPoint3(0.0, 30.0, 0.0), 0.5, 300.0)
                visible_damage.advance(0.0, si, clock=lambda: 0.0)
                want = (ship, iid, si)
            else:
                ship.GetSensorSubsystem().SetRadius(2.0)
                internal_blast.queue(ship.GetSensorSubsystem())
                internal_blast.advance(0.0, ship_instances=si)
                want = (ship, iid)
        assert len(seen) == 1, seen
        assert len(seen[0]) == len(want)
        assert all(a is b for a, b in zip(seen[0], want)), seen
    assert [p for p in patched if p[0] == "after_wear"] == []
    assert asked == ([ship] if call_through else [])


@pytest.mark.parametrize("call_through", [True, False])
def test_the_record_hit_observer_stands_in_for_severance(
        monkeypatch, call_through):
    seen, results = [], []

    def observer(args, body):
        seen.append(args)
        assert body is _h.severance_record_hit
        if call_through:
            results.append(body(*args))
    with _hp_world(monkeypatch) as w:
        patched = _module_patches(monkeypatch)
        part_check.install_record_hit(monkeypatch, observer)
        game_clock.set_time(2.0)
        _deliver(w, "E", "hull_big", "torpedo")
        ship = w.ships["E"]
        mine = w.instances[ship]
    [(s, iid, point, absorbed)] = seen
    assert s is ship
    assert type(iid) is _h.InstanceId and iid == mine
    assert type(point) is tuple and len(point) == 3
    assert all(type(c) is float for c in point)
    assert type(absorbed) is float and absorbed == 120.0
    # E is a stock Galaxy (no detachable parts): the real severance answers
    # None, and the module patch is never consulted.
    assert results == ([None] if call_through else [])
    assert [p for p in patched if p[0] == "record_hit"] == []


def test_the_seams_clear_with_no_argument():
    for setter in (_h.breakup_set_after_wear_observer,
                   _h.severance_set_record_hit_observer):
        setter(lambda args, body: None)
        setter()
        setter(None)


def test_the_helper_stands_in_for_c_and_python_callers(monkeypatch):
    """part_check.after_wear / record_hit install the seam AND the module
    patch: a Python caller of the name meets ``fn`` too."""
    seen = []
    part_check.after_wear(monkeypatch, lambda *a: seen.append(("wear", a)))
    part_check.record_hit(monkeypatch, lambda *a: seen.append(("sever", a)))
    hull_breakup.after_wear("ship", None)
    part_severance.record_hit("ship", None, (0.0, 0.0, 0.0), 1.0)
    assert seen == [("wear", ("ship", None)),
                    ("sever", ("ship", None, (0.0, 0.0, 0.0), 1.0))]
    assert part_check._AFTER_WEAR.fn is not None
    assert part_check._RECORD_HIT.fn is not None
    monkeypatch.undo()
    assert hull_breakup.after_wear is _h.breakup_after_wear
    assert part_severance.record_hit is _h.severance_record_hit
    assert part_check._AFTER_WEAR.fn is None
    assert part_check._RECORD_HIT.fn is None
