"""A test's AI trees die in its own teardown (tests/conftest.py,
_reset_leakable_engine_globals; native App layer Stage 3e Task 11 review).

An AI tree is cyclic, so only the cyclic GC frees it. Freed inside a LATER
test, an SDK condition's __del__ looks its ship up BY NAME across every set
(ConditionSingleShieldBelow.RemoveShieldWatcher, SDK-forced) and acts on
that test's ship of the same name: a raise if it has no shields, or a
silent RemoveRangeCheck of a colliding range-check id if it has them (the
ids are a per-watcher counter, float_range_watcher.py). So the reset
collects when it unpinned a tree -- the AI driver's root scratch held one,
or a registered ship had an AI -- and only then (a collection per test
costs the whole suite).
"""
import gc

import pytest

import App
from engine.appc import ai_driver
from engine.appc.ships import ShipClass
from tests import conftest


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


def test_release_root_scratch_reports_what_it_dropped():
    assert ai_driver.release_root_scratch() is False
    ai_driver._reached_this_tick_all.append(object())
    assert ai_driver.release_root_scratch() is True
    assert ai_driver._reached_this_tick_all == []
    ai_driver._ooa_cache[0] = object()
    assert ai_driver.release_root_scratch() is True
    assert ai_driver._ooa_cache[0] is None
    assert ai_driver.release_root_scratch() is False


def test_a_leaked_focus_depth_does_not_keep_the_scratch(monkeypatch):
    """release_root_scratch is a no-op inside a walk (_focus_depth != 0).
    The native walk restores the depth in a finally (aitree.cc), so only a
    test writing it directly can leave it set; the reset clears it first,
    so the scratch is still dropped."""
    ai_driver._focus_depth = 3
    ai_driver._reached_this_tick.append(object())
    assert ai_driver.release_root_scratch() is False      # the guard
    conftest._reset_leakable_engine_globals()
    assert ai_driver._focus_depth == 0
    assert ai_driver._reached_this_tick == []


def test_the_reset_collects_a_tree_of_a_ship_with_an_ai(collects):
    log = []
    ship = ShipClass()
    ship._ai = None
    holder = _Finalised(log)
    ship.__dict__["_tree"] = holder
    holder.ship = ship
    ship._ai = holder
    del ship, holder
    gc.disable()
    try:
        conftest._reset_leakable_engine_globals()
        assert log == ["freed"]
        assert collects
    finally:
        gc.enable()


def test_the_reset_collects_a_tree_the_scratch_held(collects):
    log = []
    holder = _Finalised(log)
    ai_driver._reached_this_tick_all.append(holder)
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
