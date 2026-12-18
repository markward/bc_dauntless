"""A test's AI trees die in its own teardown (tests/conftest.py,
_reset_leakable_engine_globals; native App layer Stage 3e Task 11 review).

An AI tree is cyclic, so only the cyclic GC frees it. Freed inside a LATER
test, an SDK condition's __del__ looks its ship up BY NAME across every set
(ConditionSingleShieldBelow.RemoveShieldWatcher, SDK-forced) and acts on
that test's ship of the same name: a raise if it has no shields, or a
silent RemoveRangeCheck of a colliding range-check id if it has them (the
ids are a per-watcher counter, float_range_watcher.py). So the reset
collects when it unpinned a tree -- the AI walk's state held one, or a
registered ship had an AI -- and only then (a collection per test
costs the whole suite).
"""
import gc

import pytest

import _dauntless_host

import App
from engine.appc import ai_driver
from engine.appc.ai import ArtificialIntelligence
from engine.appc.ships import ShipClass
from tests import conftest
from tests.helpers import ship_members


class _Finalised:
    """A cyclic object with a finaliser: freed only by the cyclic GC."""

    def __init__(self, log):
        self.log = log
        self.me = self

    def __del__(self):
        self.log.append("freed")


@pytest.fixture
def collects(monkeypatch):
    calls = []
    real = gc.collect

    def counting(*a, **k):
        calls.append(a)
        return real(*a, **k)
    monkeypatch.setattr(gc, "collect", counting)
    return calls


def _probe_handler(ai, game_time):
    return ai_driver.US_ACTIVE


class _Node(ArtificialIntelligence):
    """A foreign node type (dispatched through _DISPATCH_BY_TYPE): an
    ArtificialIntelligence of no stock kind (Stage 5c P7: every node the walk
    reaches has a row)."""


def test_release_walk_state_reports_what_it_dropped(monkeypatch):
    """Stage 5a Task 6b: the walk state is native. A direct tick_ai root walk
    leaves its state (the roster's return would drop it; a direct walk
    does not), so the release drops something once, then nothing."""
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Node, _probe_handler)
    _dauntless_host.aitree_release_walk_state()
    assert _dauntless_host.aitree_release_walk_state() is False
    ai_driver.tick_ai(_Node(), 0.0)
    assert _dauntless_host.aitree_release_walk_state() is True
    assert _dauntless_host.aitree_release_walk_state() is False


def test_the_reset_collects_a_tree_of_a_ship_with_an_ai(collects):
    log = []
    ship = ShipClass()
    ship_members.put(ship, _ai=None)
    holder = _Finalised(log)
    ship.__dict__["_tree"] = holder
    holder.ship = ship
    ship_members.put(ship, _ai=holder)
    del ship, holder
    gc.disable()
    try:
        conftest._reset_leakable_engine_globals()
        assert log == ["freed"]
        assert collects
    finally:
        gc.enable()


class _FinalisedNode(_Node, _Finalised):
    """A cyclic foreign node with a finaliser."""

    def __init__(self, log):
        _Node.__init__(self)
        _Finalised.__init__(self, log)


def test_the_reset_collects_a_tree_the_scratch_held(collects, monkeypatch):
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _FinalisedNode,
                        _probe_handler)
    log = []
    holder = _FinalisedNode(log)
    ai_driver.tick_ai(holder, 0.0)        # a root walk: its state keeps it
    del holder
    gc.disable()
    try:
        conftest._reset_leakable_engine_globals()
        assert log == ["freed"]
        assert collects
    finally:
        gc.enable()


def test_the_reset_does_not_collect_when_no_tree_was_unpinned(collects):
    ShipClass()                     # a registered ship with no AI
    App.g_kSetManager._sets.clear()
    conftest._reset_leakable_engine_globals()
    assert collects == []
