"""The GC refreeze and the AI trees it was made for (spec 2026-11-17
native-app-stage6b-gc §3).

An AI tree built at engagement is the growth a refreeze is for:
the BuilderAI activation (``aitree_activate_builder``) notes it. A refreeze must not pin a tree
that is later replaced: the SDK lifetime fixes release a replaced tree by
refcount (tests/unit/test_ai_tree_release_on_replace.py), and a frozen
object still dies by refcount. Only what a released tree leaves as a cycle
waits for the next teardown's thaw, as for load-time objects.

No mission boots: the trees come from ``tests/helpers/sdk_ai_world.py``.
"""
import gc
import sys
import types
import weakref

import pytest

import App
from engine.core import gc_freeze
from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields

# What a replaced FedAttack tree may leave for the cyclic GC (spec §1): the
# ConditionSystemBelow child a ConditionCriticalSystemBelow builds (spec §2,
# fix 1, releases it too). Nothing else may survive the replace.
CYCLIC_LEFTOVERS = {"condition ConditionSystemBelow",
                    "instance ConditionSystemBelow"}


@pytest.fixture
def armed():
    gc_freeze.arm()
    try:
        yield
    finally:
        gc_freeze.thaw()
        gc_freeze.disarm()
        gc.unfreeze()


@pytest.fixture
def no_auto_gc():
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()


@pytest.fixture
def world():
    from engine.appc import native_combat
    from engine.appc.time_slice import g_kAIManager
    from engine.core.game import Game, Episode, Mission, _set_current_game
    mission = Mission()
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    sdk_ai_world.retire_previous_side()
    native_combat.drain()
    g_kAIManager.clear()
    yield
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


def _freeze_now():
    gc_freeze.request()
    assert gc_freeze.service() is False
    assert gc_freeze.service() is True


def _builder(ship, fn):
    from engine.appc.ai import BuilderAI_Create
    name = "_test_gc_refreeze_builder_%d" % id(fn)
    mod = types.ModuleType(name)
    mod.BuilderCreate1 = fn
    sys.modules[name] = mod
    builder = BuilderAI_Create(ship, "Root", name)
    builder.AddAIBlock("A", "BuilderCreate1")
    return builder, name


def test_a_builder_activation_notes_growth(armed, no_auto_gc):
    from engine.appc.ai import PlainAI_Create
    from engine.appc.ai_driver import tick_ai
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    builder, name = _builder(ship, lambda pShip: PlainAI_Create(pShip, "A"))
    try:
        _freeze_now()
        gc.collect()                          # a pass with no build: none
        assert gc_freeze.service() is False
        tick_ai(builder, game_time=0.01)
        assert ai_fields.attr(builder, "_activated") is True
        gc.collect()                          # the automatic full pass
        assert gc_freeze.service() is True
    finally:
        sys.modules.pop(name, None)


def test_a_failed_builder_activation_notes_nothing(armed, no_auto_gc):
    from engine.appc.ai_driver import tick_ai
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    builder, name = _builder(ship, lambda pShip: None)
    try:
        _freeze_now()
        tick_ai(builder, game_time=0.01)
        assert ai_fields.attr(builder, "_activation_failed") is True
        gc.collect()
        assert gc_freeze.service() is False
    finally:
        sys.modules.pop(name, None)


def _fedattack(ship, target, ticks=30, t0=0.0):
    from engine.appc import ai_driver
    tree = sdk_ai_world.CASES["compound/FedAttack"](ship, target)
    ship.SetAI(tree)
    for i in range(ticks):
        ai_driver.tick_all_ai(t0 + (i + 1) / 60.0)
    return tree


def _stay(ship):
    from engine.appc import ai
    fresh = ai.PlainAI_Create(ship, "Fresh")
    fresh.SetScriptModule("Stay")
    return fresh


def _tracked(before):
    """Weak references to every AI node and condition made since `before`,
    and to their script / preprocessing / condition instances."""
    from engine.appc import ai
    out = []
    seen = set()

    def add(label, obj):
        if obj is None or id(obj) in seen:
            return
        seen.add(id(obj))
        out.append((label, weakref.ref(obj)))

    for o in gc.get_objects():
        if id(o) in before:
            continue
        if isinstance(o, ai.ArtificialIntelligence):
            add("node %s %s" % (type(o).__name__, o.GetName()), o)
            add("script of %s" % o.GetName(),
                getattr(o, "_script_instance", None))   # owned (9+10 A2)
            add("preprocessor of %s" % o.GetName(),
                getattr(o, "_preprocessing_instance", None))  # owned (7c)
        elif isinstance(o, ai.ConditionScript):
            add("condition %s" % o.GetClassName(), o)
            add("instance %s" % o.GetClassName(), o._instance)
    return out


def _alive(tracked):
    return {label for label, ref in tracked if ref() is not None}


def test_a_refreeze_does_not_pin_a_replaced_fedattack_tree(
        world, armed, no_auto_gc):
    """Build a stock FedAttack tree after the load freeze; an automatic
    full pass + service() refreezes it alive; SetAI replaces it. It still
    dies by refcount, and its cyclic leftovers go at the teardown thaw."""
    import _dauntless_host
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    _freeze_now()                             # the load freeze
    before = {id(o) for o in gc.get_objects()}
    tree = _fedattack(ship, target)           # BuilderAI: notes growth
    tracked = _tracked(before)
    assert len(tracked) > 200
    frozen = gc.get_freeze_count()
    gc.collect()                              # the automatic full pass
    assert gc_freeze.service() is True        # the refreeze
    assert gc.get_freeze_count() >= frozen + len(tracked)

    del tree
    ship.SetAI(_stay(ship))
    _dauntless_host.aitree_release_walk_state()
    alive = _alive(tracked)
    # Fix 1 releases the event-creator children too: nothing is left for
    # the cycle collector (the SubsystemInfo self-cycles are not tracked
    # among this tree's objects).
    assert alive == set(), sorted(alive)

    gc.collect()                              # frozen: nothing more goes
    assert _alive(tracked) == alive
    gc_freeze.thaw()                          # the teardown
    gc.collect()
    assert _alive(tracked) == set()
