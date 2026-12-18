"""A replaced or cleared ship AI tree is released at once, as BC deletes it.

BC's ``SetAI`` deletes the old tree and ``ClearAI(bDelete=1)`` deletes the
cleared one (decompile, unreviewed): the C++ ConditionScript owns its Python
instance and drops it in its destructor, so each SDK condition's ``__del__``
(ConditionInRange's proximity check, ConditionTimer's timer,
ConditionIncomingTorps' shared Internal) runs at that moment. Ours used to
only deactivate the old tree, which left it as cyclic garbage (instance <->
pCodeCondition / pCodeAI) until a gen-2 pass, and left every
ConditionIncomingTorps condition rooted for the whole session by the SDK's
module global ``g_dInternalInstances`` (spec 2026-11-17 §2).

SDK-forced exception: ``ClearAI(0, pOldAI)`` "tells the game not to delete
the old AI" (Bridge/HelmMenuHandlers.py:2323-2325, the fleet override
grafts it into a new tree), so that call releases nothing.

Our design: the tree builder is ``tests/helpers/sdk_ai_world.py``, which
boots no mission.
"""
import _dauntless_host as _h
import gc
import sys
import weakref

import pytest

import App
from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields

TORPS_KEY = ("Ours", "Target")


@pytest.fixture(autouse=True)
def _game_and_sets():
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


@pytest.fixture
def unraisable():
    """Every exception an SDK ``__del__`` raised (they are swallowed by
    CPython and reported to sys.unraisablehook)."""
    seen = []
    old = sys.unraisablehook
    sys.unraisablehook = lambda u: seen.append(
        "%s: %s (%r)" % (type(u.exc_value).__name__, u.exc_value, u.object))
    try:
        yield seen
    finally:
        sys.unraisablehook = old


def _torps_entries():
    mod = sys.modules.get("Conditions.ConditionIncomingTorps")
    if mod is None:
        return {}
    return {k: v[0] for k, v in mod.g_dInternalInstances.items()}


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


def _snapshot():
    return {id(o) for o in gc.get_objects()}


def _tracked(before):
    """Weak references to every AI node and condition made since the
    `before` snapshot, and to their script / preprocessing / condition
    instances, labelled (label, weakref). Conditions a condition script
    makes for itself (ConditionCriticalSystemBelow's ConditionSystemBelow
    children) are in it too: no tree walk reaches them."""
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
                getattr(o, "_preprocessing_instance", None))   # owned (7c)
        elif isinstance(o, ai.ConditionScript):
            add("condition %s" % o.GetClassName(), o)
            add("instance %s" % o.GetClassName(), o._instance)
    return out


def _alive(tracked):
    return sorted(label for label, ref in tracked if ref() is not None)


def _release_walk_state():
    import _dauntless_host
    _dauntless_host.aitree_release_walk_state()


# What survives a replaced FedAttack tree with the cyclic GC off, after the
# release (measured, every arm): nothing tracked here. The ConditionSystemBelow
# child ConditionCriticalSystemBelow makes for the ship's one critical
# subsystem (SDK Conditions/ConditionCriticalSystemBelow.py:76), which no tree
# node handles, goes with its parent's ConditionEventCreator (our design;
# tests/unit/test_ai_event_creator_children_release.py, which also names the
# inert SDK SubsystemInfo self-cycles this census does not track).
SURVIVORS = []


@pytest.mark.parametrize("how", ["SetAI", "SetAI(None)", "ClearAI()",
                                 "ClearAI(1)"])
def test_a_replaced_fedattack_tree_dies_by_refcount(how, unraisable):
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    before = _snapshot()
    tree = _fedattack(ship, target)
    assert _torps_entries() == {TORPS_KEY: 2}
    tracked = _tracked(before)
    assert len(tracked) > 200
    gc.collect()
    gc.disable()
    try:
        del tree
        if how == "SetAI":
            ship.SetAI(_stay(ship))
        elif how == "SetAI(None)":
            ship.SetAI(None)
        elif how == "ClearAI()":
            ship.ClearAI()
        else:
            ship.ClearAI(1)
        # The SDK module global's entry goes with the last condition on it.
        assert _torps_entries() == {}
        _release_walk_state()
        assert _alive(tracked) == SURVIVORS
    finally:
        gc.enable()
    assert unraisable == []


def test_clear_ai_0_keeps_the_old_tree_whole_and_reinstallable(unraisable):
    """HelmMenuHandlers.OverrideAIInternal: ``ClearAI(0, pOldAI)`` keeps the
    old tree (SDK-forced); it can be installed again and runs."""
    from engine.appc import ai_driver
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    before = _snapshot()
    tree = _fedattack(ship, target)
    tracked = _tracked(before)
    gc.collect()
    gc.disable()
    try:
        ship.ClearAI(0, tree)
        _release_walk_state()
        assert ship.GetAI() is None
        assert [l for l, r in tracked if r() is None] == []
        assert _torps_entries() == {TORPS_KEY: 2}
        for node in tree.GetAllAIsInTree():
            for cond in getattr(node, "_conditions", ()):    # owned (7c)
                assert cond._instance is not None, cond.GetClassName()
    finally:
        gc.enable()
    ship.SetAI(tree)
    for i in range(30):
        ai_driver.tick_all_ai(1.0 + (i + 1) / 60.0)
    assert ship.GetAI() is tree
    assert any(n.HasFocus() for n in tree.GetAllAIsInTree())
    assert _torps_entries() == {TORPS_KEY: 2}
    assert unraisable == []


def test_set_ai_to_the_current_tree_releases_nothing():
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    before = _snapshot()
    tree = _fedattack(ship, target)
    tracked = _tracked(before)
    ship.SetAI(tree)
    assert ship.GetAI() is tree
    assert [l for l, r in tracked if r() is None] == []
    assert _torps_entries() == {TORPS_KEY: 2}
    for node in tree.GetAllAIsInTree():
        for cond in getattr(node, "_conditions", ()):        # owned (7c)
            assert cond._instance is not None, cond.GetClassName()


class _Leaf:
    def __init__(self, node):
        self.node = node
        self.lost = []

    def Update(self):
        return 0

    def GotFocus(self):
        pass

    def LostFocus(self):
        # The script is still the node's own when LostFocus runs.
        self.lost.append(self.node._script_instance is self)


@pytest.mark.parametrize("how", ["SetAI", "ClearAI()"])
def test_lost_focus_runs_with_scripts_attached_and_ai_done_posts(how):
    from engine.appc.ai import PlainAI_Create
    from engine.appc.ai_driver import tick_ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    plain = PlainAI_Create(ship, "Leaf")
    leaf = _Leaf(plain)
    ai_fields.set(plain, "_script_instance", leaf)
    ship.SetAI(plain)
    tick_ai(plain, 0.0)                       # gains focus
    done = []

    class _Rec:
        def Done(self, evt):
            done.append(evt.GetInt())
    w = App.TGPythonInstanceWrapper()
    rec = _Rec()
    w.SetPyWrapper(rec)
    App.g_kEventManager.AddBroadcastPythonMethodHandler(
        App.ET_AI_DONE, w, "Done", ship)

    if how == "SetAI":
        ship.SetAI(_stay(ship))
    else:
        ship.ClearAI()

    assert leaf.lost == [True]
    assert done == [plain.GetID()]
    # ... and then the tree is released.
    assert plain._script_instance is None


def test_the_memo_keeps_are_released_on_replace_and_on_death():
    """The native memo keeps (_preprocess_arity_cache_keep,
    _evalfn_cache_keep) hold a preprocessing instance / EvalFunc whose
    pCodeAI holds the node: left in place they keep the tree in a loop."""
    from engine.appc import ship_death
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    keeps = ("_preprocess_arity_cache_keep", "_evalfn_cache_keep")

    def kept(root):
        return [(n.GetName(), k) for n in root.GetAllAIsInTree()
                for k in keeps if k in n.__dict__]

    old = _fedattack(ship, target)
    assert kept(old) != []
    ship.SetAI(_stay(ship))
    assert kept(old) == []

    ship_death.reset()
    dying = _fedattack(ship, target, t0=1.0)
    assert kept(dying) != []
    _h.death_mark_dead(ship)
    assert kept(dying) == []


def test_a_condition_shared_by_two_ships_trees_lives_until_both_go():
    """E2M0:2142-2150 hands one condition to two trees. BC deletes a
    condition when its last handler goes (TGConditionHandler::
    RemoveCondition): replacing one tree keeps it, replacing both frees it."""
    from engine.appc.ai import ConditionalAI_Create, ConditionScript_Create
    ships, target = sdk_ai_world.world(n_ships=2)
    a, b = ships
    cond = ConditionScript_Create("Conditions.ConditionTimer",
                                  "ConditionTimer", 15.0)
    timer_id = cond._instance.pTimer.GetObjID()
    node_a = ConditionalAI_Create(a, "A")
    node_a.AddCondition(cond)
    a.SetAI(node_a)
    node_b = ConditionalAI_Create(b, "B")
    node_b.AddCondition(cond)
    b.SetAI(node_b)
    gc.collect()
    gc.disable()
    try:
        a.SetAI(_stay(a))
        assert cond._instance is not None
        assert ai_fields.live_handlers(cond) == [node_b]
        assert timer_id in App.g_kTimerManager._timers
        b.ClearAI()
        assert cond._instance is None
        assert timer_id not in App.g_kTimerManager._timers
    finally:
        gc.enable()


def test_a_reused_ship_name_gets_a_fresh_incoming_torps_internal(unraisable):
    """With the old tree leaked, a later ship of the same name reused its
    Internal, whose ids were the dead ship's (never refreshed:
    ConditionIncomingTorps.py:246-253)."""
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    _fedattack(ship, target)
    ship.SetAI(_stay(ship))
    pSet = App.g_kSetManager.GetSet("S")
    pSet.DeleteObjectFromSet("Ours")
    again = sdk_ai_world._equipped_ship(0.0, 0.0)
    pSet.AddObjectToSet(again, "Ours")
    _fedattack(again, target, t0=1.0)
    mod = sys.modules["Conditions.ConditionIncomingTorps"]
    count, internal = mod.g_dInternalInstances[TORPS_KEY]
    assert count == 2
    assert internal.iTargetID == again.GetObjID()
    assert unraisable == []


def test_a_death_after_a_swap_releases_each_tree_once(unraisable):
    from engine.appc import ship_death
    ship_death.reset()
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    _fedattack(ship, target)
    _fedattack(ship, target, t0=1.0)          # SetAI over the first
    assert _torps_entries() == {TORPS_KEY: 2}
    _h.death_mark_dead(ship)
    assert _torps_entries() == {}
    assert unraisable == []


def test_the_fleet_override_idiom_then_death_releases_the_graft_once(
        unraisable):
    """OverrideAIInternal: graft the old tree at priority 2, ClearAI(0, old),
    SetAI(override). The old tree is now the override's child and goes with
    it."""
    from engine.appc import ai, ai_driver, ship_death
    ship_death.reset()
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    old = _fedattack(ship, target)
    override = ai.PriorityListAI_Create(ship, "Override")
    override.AddAI(_stay(ship), 1)
    override.AddAI(old, 2)
    ship.ClearAI(0, old)
    ship.SetAI(override)
    for i in range(10):
        ai_driver.tick_all_ai(1.0 + (i + 1) / 60.0)
    assert _torps_entries() == {TORPS_KEY: 2}
    _h.death_mark_dead(ship)
    assert _torps_entries() == {}
    assert unraisable == []


def test_a_finished_root_is_released_by_the_walks_clear_ai(unraisable):
    """The walk calls ship.ClearAI() on a root that reports US_DONE
    (aitree.cc root_done): the tree is released mid-walk without error."""
    from engine.appc.ai import ArtificialIntelligence, PlainAI_Create
    from engine.appc import ai_driver
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    plain = PlainAI_Create(ship, "OneShot")
    inst = plain.GetScriptInstance()
    inst.Update = lambda: ArtificialIntelligence.US_DONE
    ship.SetAI(plain)
    ai_driver.tick_all_ai(0.0)
    ai_driver.tick_all_ai(1.0 / 60.0)
    assert ship.GetAI() is None
    assert plain._script_instance is None
    assert unraisable == []


class _Counter:
    def __init__(self):
        self.updates = 0

    def Update(self):
        self.updates += 1
        return 0

    def GotFocus(self):
        pass

    def LostFocus(self):
        pass


def test_a_script_replacing_its_own_ships_ai_mid_walk(unraisable):
    """The SDK's RunScript pattern (E3M2 BasicWarbirdAI -> TerrikFleeDialog,
    E4M4 HybridAI -> HybridWarpOut, E3M4 FerengiAI -> FerengiDialog): a leaf's
    Update, inside the walk, sets its own ship's AI. The tree the walk is
    standing in is released there and then; the walk must finish cleanly,
    the old tree must die by refcount, and the new tree runs next tick."""
    from engine.appc import ai, ai_driver
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    nxt = ai.PlainAI_Create(ship, "Next")       # made before the snapshot:
    counter = _Counter()                        # it is meant to live
    ai_fields.set(nxt, "_script_instance", counter)
    before = _snapshot()
    tree = _fedattack(ship, target)
    leaves = [n for n in tree.GetAllAIsInTree()
              if isinstance(n, ai.PlainAI) and n.HasFocus()]
    assert leaves
    leaf = leaves[0]
    inst = leaf._script_instance
    stock_update = type(inst).Update
    inst_ref = weakref.ref(inst)
    swapped = []

    def Update():
        # No strong reference to the instance: the patch must not keep the
        # old tree alive itself.
        if not swapped:
            swapped.append(1)
            ship.SetAI(nxt)
        return stock_update(inst_ref())
    inst.Update = Update
    ai_fields.set(leaf, "_next_update_time", 0.0)
    tracked = _tracked(before)
    del leaf, leaves, inst
    gc.collect()
    gc.disable()
    try:
        del tree
        ai_driver.tick_all_ai(1.0)
        assert swapped == [1], "the patched leaf never ran"
        assert ship.GetAI() is nxt
        assert _torps_entries() == {}
        _release_walk_state()
        assert _alive(tracked) == SURVIVORS
        # The new tree runs once the ship's walk is due again: a tree may
        # sleep up to 4 ticks (docs/reference/engine/
        # perf-cadences-and-latency.md), measured here as the 4th.
        for i in range(4):
            ai_driver.tick_all_ai(1.0 + (i + 1) / 60.0)
        assert counter.updates >= 1
        assert nxt.HasFocus()
    finally:
        gc.enable()
    assert unraisable == []


# ── a graft into the new tree is never released ──────────────────────────────
#
# SetAI(new) where `new` reaches part or all of the old tree without a
# ClearAI(0, old) first (DauntlessWings.WrapTree(pShip, pShip.GetAI()), a
# mod's graft): what `new` reaches stays whole and runs; only the rest of the
# old tree is released (our design).

def _reachable_objects(root):
    """Every node under `root`, each condition its ConditionalAIs hold, and
    the script / preprocessing / condition instances, labelled."""
    out = []
    for node in root.GetAllAIsInTree():
        out.append(("node " + node.GetName(), weakref.ref(node)))
        # `_preprocessing_instance` and `_conditions` are owned since Stage
        # 7c Task 3, `_script_instance` since Stage 9+10 Task A2: their
        # attributes.
        for key, inst in (("_script_instance",
                           getattr(node, "_script_instance", None)),
                          ("_preprocessing_instance",
                           getattr(node, "_preprocessing_instance", None))):
            if inst is not None:
                out.append((key + " of " + node.GetName(),
                            weakref.ref(inst)))
        for cond in getattr(node, "_conditions", ()):
            out.append(("condition " + cond.GetClassName(),
                        weakref.ref(cond)))
            if cond._instance is not None:
                out.append(("instance " + cond.GetClassName(),
                            weakref.ref(cond._instance)))
    return out


def test_set_ai_to_a_wrapper_around_the_old_tree_keeps_it_running(
        unraisable):
    from engine.appc import ai, ai_driver
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    tree = _fedattack(ship, target)
    kept = _reachable_objects(tree)
    wrapper = ai.PriorityListAI_Create(ship, "Wrap")
    wrapper.AddAI(tree, 10)
    gc.collect()
    gc.disable()
    try:
        ship.SetAI(wrapper)
        del tree
        _release_walk_state()
        assert [l for l, r in kept if r() is None] == []
        assert _torps_entries() == {TORPS_KEY: 2}
    finally:
        gc.enable()
    for i in range(30):
        ai_driver.tick_all_ai(1.0 + (i + 1) / 60.0)
    # The walk goes through the wrapper into the old tree, which has focus.
    inner = [n for n in wrapper.GetAllAIsInTree() if n is not wrapper]
    assert any(n.HasFocus() for n in inner)
    assert _torps_entries() == {TORPS_KEY: 2}
    assert unraisable == []


def _torps_conditions(root):
    return [c for n in root.GetAllAIsInTree()
            for c in ai_fields.attr(n, "_conditions", ())
            if c.GetClassName() == "ConditionIncomingTorps"]


def test_a_partial_graft_keeps_that_subtree_and_releases_the_rest(
        unraisable):
    from engine.appc import ai, ai_driver
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    tree = _fedattack(ship, target)
    # The smallest node holding an IncomingTorps condition: reused in new.
    holders = [n for n in tree.GetAllAIsInTree()
               if n is not tree and _torps_conditions(n)]
    sub = min(holders, key=lambda n: len(n.GetAllAIsInTree()))
    n_kept_torps = len(_torps_conditions(sub))
    assert 0 < n_kept_torps < len(_torps_conditions(tree))
    kept = _reachable_objects(sub)
    kept_ids = {id(r()) for _l, r in kept}
    dropped = [(l, r) for l, r in _reachable_objects(tree)
               if id(r()) not in kept_ids]
    assert dropped
    new = ai.PriorityListAI_Create(ship, "Partial")
    new.AddAI(sub, 1)
    after = ai.PlainAI_Create(ship, "After")
    counter = _Counter()
    ai_fields.set(after, "_script_instance", counter)
    new.AddAI(after, 2)
    gc.collect()
    gc.disable()
    try:
        ship.SetAI(new)
        del tree, holders
        _release_walk_state()
        assert [l for l, r in kept if r() is None] == []
        assert _torps_entries() == {TORPS_KEY: n_kept_torps}
        # The rest goes by refcount.
        assert [l for l, r in dropped if r() is not None] == []
    finally:
        gc.enable()
    for i in range(30):
        ai_driver.tick_all_ai(1.0 + (i + 1) / 60.0)
    # The new tree runs, and the kept subtree is still whole in it: its
    # scripts are the SDK's (not a released node's no-op data-bag) and its
    # conditions keep their instances.
    from engine.appc.ai import _AIScriptInstance
    assert counter.updates > 0
    for node in sub.GetAllAIsInTree():
        inst = getattr(node, "_script_instance", None)
        assert not isinstance(inst, _AIScriptInstance), node.GetName()
    assert all(c._instance is not None for c in _torps_conditions(sub))
    assert _torps_entries() == {TORPS_KEY: n_kept_torps}
    assert unraisable == []


class _SharedPreprocessor:
    """A preprocessing instance two nodes share (one SDK object handed to
    two PreprocessingAIs), with an event wrapper as the SDK's have."""

    def __init__(self):
        self.pEventHandler = App.TGPythonInstanceWrapper()
        self.pEventHandler.SetPyWrapper(self)

    def Update(self, dEndTime):
        return 0


def test_an_instance_a_kept_node_shares_with_a_released_one_is_spared():
    """Old tree [A, B], both PreprocessingAIs over one instance; the new tree
    reuses only B. Releasing A must not silence B's instance."""
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    shared = _SharedPreprocessor()
    old = ai.PriorityListAI_Create(ship, "Old")
    pre_a = ai.PreprocessingAI_Create(ship, "A")
    pre_a.SetPreprocessingMethod(shared, "Update")
    pre_a.SetContainedAI(_stay(ship))
    pre_b = ai.PreprocessingAI_Create(ship, "B")
    pre_b.SetPreprocessingMethod(shared, "Update")
    pre_b.SetContainedAI(_stay(ship))
    old.AddAI(pre_a, 1)
    old.AddAI(pre_b, 2)
    ship.SetAI(old)
    new = ai.PriorityListAI_Create(ship, "New")
    new.AddAI(pre_b, 1)
    ship.SetAI(new)
    assert pre_b.GetPreprocessingInstance() is shared
    assert shared.pEventHandler.GetPyWrapper() is shared
