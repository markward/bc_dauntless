"""Visible-damage volumes are emitted under a per-frame time budget.

A dying ship's SDK cascade can land 2-6 AddDamage volumes in one frame. When
each was a voxel carve (a whole reach-box brush pass, ~5.7 ms in Debug for a
Sovereign) that was 34 ms in one frame (perf-register P-4, SIG-044); each is
now an Internal record plus a mesh probe, but the budget still bounds the
frame. advance() emits queued volumes in order until the budget is spent --
always at least one, so the queue drains -- and leaves the rest for the next
frames. Only the visible hole waits: the gameplay half of AddDamage is
applied when it is called.

The queue is native (Stage 9+10 Task C3) and the budget wall clock
(steady_clock, spec 2026-11-19 §14 Q1); here `clock` is injected and each
record "costs" `cost["ms"]` (the clock reads the records laid so far). The
`>=` boundary itself is R7's (tests/unit/test_damage_queue_vectors.py
"visible_damage_budget") and gtest DamageQueues'.
"""
import pytest

from engine.appc import visible_damage
from tests.helpers.damage_queue_rig import rig as _rig


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        cost = {"ms": 5.0}

        def clock():
            return len(r.named("hull_damage_add")) * cost["ms"] / 1000.0
        r.clock, r.cost = clock, cost
        yield r


def _queue(ship, n):
    # Far outside the hull: the probes miss, the record keeps the point.
    for i in range(n):
        visible_damage.queue_body_volume(ship, 20.0 + i, 0.0, 0.0, 1.0)


def _xs(rig):
    return [round(a[1][0]) for a in rig.named("hull_damage_add")]


def test_slow_carves_drain_one_per_frame_in_order(rig):
    ship = rig.ship()
    rig.realise(ship)
    _queue(ship, 3)
    counts = []
    for _ in range(3):
        visible_damage.advance(0.016, rig.instances, budget_ms=3.0,
                               clock=rig.clock)
        counts.append(len(rig.named("hull_damage_add")))
    assert counts == [1, 2, 3], "at least one per frame, never more past the budget"
    assert _xs(rig) == [20, 21, 22], "queue order kept"


def test_cheap_carves_all_fit_in_one_frame(rig):
    rig.cost["ms"] = 0.5
    ship = rig.ship()
    rig.realise(ship)
    _queue(ship, 4)
    visible_damage.advance(0.016, rig.instances, budget_ms=3.0, clock=rig.clock)
    assert len(rig.named("hull_damage_add")) == 4


def test_a_carve_held_back_by_the_budget_does_not_age(rig):
    """Ageing is for ships not yet realised; a realised ship's carve waiting
    on the budget must never time out."""
    ship = rig.ship()
    rig.realise(ship)
    _queue(ship, 2)
    visible_damage.advance(10.0, rig.instances, budget_ms=3.0, clock=rig.clock)
    assert [e["age"] for e in visible_damage.entries()] == [0.0]
    visible_damage.advance(10.0, rig.instances, budget_ms=3.0, clock=rig.clock)
    assert len(rig.named("hull_damage_add")) == 2


def test_unrealised_ships_still_age_and_wait(rig):
    early, late = rig.ship(), rig.ship(30.0, 0.0)
    _queue(late, 1)
    _queue(early, 1)
    rig.realise(early)
    visible_damage.advance(0.016, rig.instances, budget_ms=3.0, clock=rig.clock)
    assert len(rig.named("hull_damage_add")) == 1, \
        "the realised ship's carve goes; the other waits"
    assert [e["age"] for e in visible_damage.entries()] == [0.016]
    rig.realise(late)
    visible_damage.advance(0.016, rig.instances, budget_ms=3.0, clock=rig.clock)
    assert len(rig.named("hull_damage_add")) == 2


def test_the_default_budget_is_wall_clock_and_drains(rig):
    """No `clock`: the native steady_clock (Q1). At least one volume a call,
    so the queue drains (a first trace may build the mesh's BVH and spend
    the budget on its own)."""
    ship = rig.ship()
    rig.realise(ship)
    _queue(ship, 2)
    visible_damage.advance(0.016, rig.instances)
    assert len(rig.named("hull_damage_add")) >= 1
    visible_damage.advance(0.016, rig.instances)
    assert visible_damage.entries() == []
    assert _xs(rig) == [20, 21]
