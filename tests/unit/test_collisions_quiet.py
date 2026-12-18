"""An impact enters only the SDK event callouts (native App layer Stage
11+12 Task C4; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-
design.md §6.2 C4, rulings 4 and 27).

The collision walk's stops are C (``_h.collisions_run``, native/src/host/
collision_stops.h): per IMPACT the three ``collisions._emit_*`` posts are
called back BY NAME (SDK-forced: ``AddEvent`` dispatches its handlers
synchronously and later pairs read what they changed), then each movable
side's hull trace and damage entry run natively. ``combat._apply_hit`` is
entered only on a native refusal; a pair the geometry cannot decide is a
counted refusal inside the walk (T20 slice 20-J: the ASK path is deleted).

THE PIN. Two ships ramming head on (Object rows, a ship -> instance map with
no instance for them, no refusal): while ``collisions_run`` runs, the only
Python frames it enters (frames whose caller is the driver,
``native_collisions.tick``) are the three event callouts, in order -- no
``apply_hit``, no hull trace, no step-memo forget, no gameplay check, no
player or cheat read. ``sys.setprofile`` sees the rest as C.
"""
from __future__ import annotations

import sys

import _dauntless_host as _h
import pytest

import App

from engine.appc import collisions, debris_chunk, native_collisions
from engine.appc import native_combat as nc
from engine.core.game import _set_current_game
from tests.helpers import collision_diff as cd
from tests.helpers import fake_instances

DT = 1.0 / 60.0
_KEEP = []


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    debris_chunk.clear(False)
    nc.reset()
    native_collisions.reset_counts()
    yield
    _h.combat_coll_end()
    debris_chunk.clear(False)
    App.g_kSetManager._sets.clear()
    nc.reset()
    native_collisions.reset_counts()
    _set_current_game(None)
    del _KEEP[:]


def test_impact_enters_only_the_event_callouts():
    s = cd._v_set("Quiet")
    a = cd._v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0))
    b = cd._v_ship(s, "B", (3.0, 0.0, 0.0), (-3.0, 0.0, 0.0))
    _KEEP.extend([s, a, b])
    instances = fake_instances.make()
    tick_code = native_collisions.tick.__code__
    run = nc._h.collisions_run
    inside = [False]
    entered = []

    def profile(frame, event, arg):
        if event == "c_call" and arg is run:
            inside[0] = True
        elif event in ("c_return", "c_exception") and arg is run:
            inside[0] = False
        elif (event == "call" and inside[0] and frame.f_back is not None
              and frame.f_back.f_code is tick_code):
            entered.append(frame.f_code.co_name)

    hull_a = a.GetHull().GetCondition()
    sys.setprofile(profile)
    try:
        hits = collisions.tick_collisions(DT, ship_instances=instances)
    finally:
        sys.setprofile(None)
    assert native_collisions.counts()["impacts"] == 1
    assert [(h[0], h[1]) for h in hits] == [(a, b)]
    assert entered == list(cd.EMITS), entered
    # The damage landed natively (no refusal: no _apply_hit frame above).
    assert nc.damage_counts()["hits"] == 2
    assert nc.damage_counts()["fallbacks"] == 0
    from engine.appc import effect_queue
    effect_queue.boundary()
    assert a.GetHull().GetCondition() < hull_a
