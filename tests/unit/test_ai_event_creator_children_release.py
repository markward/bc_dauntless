"""A released AI tree also releases the conditions its conditions made.

SDK condition scripts build child conditions of their own and watch them
through a ``ConditionEventCreator``: ConditionCriticalSystemBelow (one
ConditionSystemBelow per critical subsystem, SDK
Conditions/ConditionCriticalSystemBelow.py:72-79), ConditionShipDisabled
(Conditions/ConditionShipDisabled.py:42-59) and ChainFollowThroughWarp's
ChooseFollowTarget (AI/Compound/ChainFollowThroughWarp.py:30-61). No tree
node handles those children, so ``ai_teardown.release_tree`` used to leave
each one as a cycle (ConditionScript <-> its instance's pCodeCondition)
until a gen-2 pass, and ConditionSystemBelow's ``__del__``
(``RemoveWatchers``, the subsystem range checks) ran only then.

Our design: a child whose only live handlers are event creators of
released instances (or released nodes) is released with them, so its
``__del__`` runs at the release like every other condition's. BC's handling
of these children is unknown (no evidence either way). A child something
else still watches (a mission's creator, another ship's tree) is kept, the
same rule as a condition two trees share; and whatever ``SetAI``'s new tree
reaches (the graft guard) is kept, children included.

The trees come from ``tests/helpers/sdk_ai_world.py``; no mission boots.
"""
import _dauntless_host as _h
import gc
import sys
import weakref

import pytest

import App
from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields
from tests.helpers import watcher_members

# The only SDK objects a released stock tree may leave to the cyclic GC
# (measured with gc off): ConditionSystemDisabled's SubsystemInfo, which puts
# itself in its own dInfoMap (SDK-forced self-cycle,
# Conditions/ConditionSystemDisabled.py:176). Inert: no __del__, no
# finalizer, no handler.
SUBSYSTEM_INFO = "Conditions.ConditionSystemDisabled.SubsystemInfo"
ALLOWED = {
    "compound/FedAttack": [SUBSYSTEM_INFO] * 2,
    "compound/NonFedAttack": [SUBSYSTEM_INFO] * 2,
    "parts/NoSensorsEvasive": [SUBSYSTEM_INFO],
}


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
    seen = []
    old = sys.unraisablehook
    sys.unraisablehook = lambda u: seen.append(
        "%s: %s (%r)" % (type(u.exc_value).__name__, u.exc_value, u.object))
    try:
        yield seen
    finally:
        sys.unraisablehook = old


def _build(case, ship, target, ticks=30, t0=0.0):
    from engine.appc import ai_driver
    tree = sdk_ai_world.CASES[case](ship, target)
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


def _census(before):
    """Weak references to every AI node, condition and SDK AI / condition
    object made since `before`, labelled by type."""
    from engine.appc import ai
    out = []
    for o in gc.get_objects():
        if id(o) in before:
            continue
        t = type(o)
        mod = getattr(t, "__module__", "") or ""
        if isinstance(o, (ai.ArtificialIntelligence, ai.TGCondition)) or \
                mod.startswith(("Conditions.", "AI.", "Preprocessors")):
            try:
                out.append(("%s.%s" % (mod, t.__qualname__), weakref.ref(o)))
            except TypeError:
                pass
    return out


def _alive(census):
    return sorted(label for label, ref in census if ref() is not None)


def _release_walk_state():
    import _dauntless_host
    _dauntless_host.aitree_release_walk_state()


def _checks_of(w):
    """`w`'s check ids (its native struct's since T20 slice 20-W)."""
    return watcher_members.get(w)["checks"]


def _system_below_checks(census):
    """(watcher, range-check id) of every range check a live
    ConditionSystemBelow added (SDK ConditionSystemBelow.dWatchInfo)."""
    from engine.core import ids
    out = []
    for label, ref in census:
        inst = ref()
        if label != "Conditions.ConditionSystemBelow.ConditionSystemBelow" \
                or inst is None:
            continue
        for obj_id, rid in inst.dWatchInfo.items():
            out.append((ids.get_object_by_id(obj_id).GetConditionWatcher(), rid))
        del inst
    return out


def _release(ship, how):
    from engine.appc import ship_death
    if how == "SetAI":
        ship.SetAI(_stay(ship))
    elif how == "ClearAI()":
        ship.ClearAI()
    else:
        ship_death.reset()
        _h.death_mark_dead(ship)


@pytest.mark.parametrize("how", ["SetAI", "ClearAI()", "death"])
@pytest.mark.parametrize("case", sorted(ALLOWED))
def test_a_released_tree_leaves_only_inert_subsystem_infos(
        case, how, unraisable):
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    before = _snapshot()
    tree = _build(case, ship, target)
    census = _census(before)
    assert len(census) > 2
    checks = _system_below_checks(census)
    if case != "parts/NoSensorsEvasive":
        # The hull is the ship's one critical subsystem: one child.
        assert len(checks) == 1
        assert all(rid in _checks_of(w) for w, rid in checks)
    gc.collect()
    gc.disable()
    try:
        del tree
        _release(ship, how)
        _release_walk_state()
        assert _alive(census) == ALLOWED[case]
        # ConditionSystemBelow.__del__ (RemoveWatchers) has run.
        assert [rid for w, rid in checks if rid in _checks_of(w)] == []
    finally:
        gc.enable()
    assert unraisable == []


# ── a child something else also watches is kept ──────────────────────────────

def _ccsb_tree(ship, name):
    """ConditionalAI(ConditionCriticalSystemBelow(`name`, 0.5)) over Stay."""
    from engine.appc import ai
    cond = ai.ConditionScript_Create(
        "Conditions.ConditionCriticalSystemBelow",
        "ConditionCriticalSystemBelow", name, 0.5)
    node = ai.ConditionalAI_Create(ship, "Critical")
    node.AddCondition(cond)
    node.SetContainedAI(_stay(ship))
    return node, cond


def _child_of(cond):
    (child,) = cond._instance.lConditions
    return child


def _drive_hull(ship, fraction):
    """Set the hull's condition and deliver the watcher crossing (queued
    for the tick boundary, engine/appc/effect_queue.py)."""
    from engine.appc import effect_queue
    ship.GetHull().SetCondition(ship.GetHull().GetMaxCondition() * fraction)
    effect_queue.boundary()


@pytest.mark.parametrize("outside", ["mission creator", "other ship's tree"])
def test_a_child_also_watched_from_outside_is_kept_and_still_works(
        outside, unraisable):
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=2)
    a, b = ships
    node, cond = _ccsb_tree(a, "Ours0")
    a.SetAI(node)
    child = _child_of(cond)
    if outside == "mission creator":
        holder = App.ConditionEventCreator()
        holder.AddCondition(child)
    else:
        holder = ai.ConditionalAI_Create(b, "Watcher")
        holder.AddCondition(child)
        holder.SetContainedAI(_stay(b))
        b.SetAI(holder)
    inst = child._instance
    assert inst is not None
    checks = [(a.GetHull().GetConditionWatcher(), rid)
              for rid in inst.dWatchInfo.values()]
    assert checks
    del inst
    parent_inst = weakref.ref(cond._instance)
    del node, cond
    gc.collect()
    gc.disable()
    try:
        a.ClearAI()
        _release_walk_state()
        assert parent_inst() is None          # the parent went
        assert child._instance is not None    # the shared child did not
        assert [rid for w, rid in checks if rid not in _checks_of(w)] == []
    finally:
        gc.enable()
    # ... and still works: the hull drops below the fraction, it turns true.
    assert child.GetStatus() == 0
    _drive_hull(a, 0.25)
    assert child.GetStatus() == 1
    assert unraisable == []


# ── the graft guard keeps what the new tree reaches, children included ──────

def test_set_ai_to_a_wrapper_around_the_old_tree_keeps_its_children(
        unraisable):
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    before = _snapshot()
    tree = _build("compound/FedAttack", ship, target)
    census = _census(before)
    checks = _system_below_checks(census)
    assert len(checks) == 1
    wrapper = ai.PriorityListAI_Create(ship, "Wrap")
    wrapper.AddAI(tree, 10)
    gc.collect()
    gc.disable()
    try:
        ship.SetAI(wrapper)
        del tree
        _release_walk_state()
        assert [l for l, r in census if r() is None] == []
        assert [rid for w, rid in checks if rid not in _checks_of(w)] == []
    finally:
        gc.enable()
    assert unraisable == []


def test_a_partial_graft_keeps_a_kept_nodes_children_and_releases_the_rest(
        unraisable):
    """Old tree [Critical(CCSB) A, Critical(CCSB) B]; the new tree reuses
    only B. A's child goes at the release, B's stays and works."""
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    node_a, cond_a = _ccsb_tree(ship, "Ours")
    node_b, cond_b = _ccsb_tree(ship, "Ours")
    old = ai.PriorityListAI_Create(ship, "Old")
    old.AddAI(node_a, 1)
    old.AddAI(node_b, 2)
    ship.SetAI(old)
    child_a = weakref.ref(_child_of(cond_a))
    child_b = _child_of(cond_b)
    watcher = ship.GetHull().GetConditionWatcher()
    (rid_a,) = child_a()._instance.dWatchInfo.values()
    (rid_b,) = child_b._instance.dWatchInfo.values()
    new = ai.PriorityListAI_Create(ship, "New")
    new.AddAI(node_b, 1)
    del cond_a, node_a
    gc.collect()
    gc.disable()
    try:
        ship.SetAI(new)
        del old
        _release_walk_state()
        assert child_a() is None
        assert rid_a not in _checks_of(watcher)
        assert child_b._instance is not None
        assert rid_b in _checks_of(watcher)
    finally:
        gc.enable()
    assert child_b.GetStatus() == 0
    _drive_hull(ship, 0.25)
    assert child_b.GetStatus() == 1
    assert unraisable == []


def test_condition_ship_disabled_releases_its_four_children(unraisable):
    """ConditionShipDisabled holds its four ConditionSystemDisabled children
    through a ConditionEventCreator named pConditionHandler (SDK
    Conditions/ConditionShipDisabled.py:42-59): they go with it."""
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    before = _snapshot()
    cond = ai.ConditionScript_Create("Conditions.ConditionShipDisabled",
                                     "ConditionShipDisabled", "Ours")
    node = ai.ConditionalAI_Create(ship, "Disabled")
    node.AddCondition(cond)
    node.SetContainedAI(_stay(ship))
    ship.SetAI(node)
    census = _census(before)
    children = [r for l, r in census
                if l == "Conditions.ConditionSystemDisabled."
                        "ConditionSystemDisabled"]
    assert len(children) == 4
    del cond, node
    gc.collect()
    gc.disable()
    try:
        ship.ClearAI()
        _release_walk_state()
        assert [l for l in _alive(census) if l != SUBSYSTEM_INFO] == []
    finally:
        gc.enable()
    assert unraisable == []


# ── ChainFollowThroughWarp: creators held in a list ──────────────────────────

def test_chain_follow_through_warp_releases_its_listed_creators_children(
        unraisable):
    """ChooseFollowTarget (the PreprocessingAI's instance) keeps one
    ConditionEventCreator per ship ahead of it in a LIST,
    lConditionEventCreators, each over a ConditionExists and a
    ConditionSystemDisabled (SDK AI/Compound/ChainFollowThroughWarp.py:30-61;
    E8M1's Friendly*AI use it). They go with the tree."""
    import AI.Compound.ChainFollowThroughWarp as chain
    ships, target = sdk_ai_world.world(n_ships=2)
    a, b = ships
    before = _snapshot()
    tree = chain.CreateAI(b, [a.GetName(), b.GetName()])
    b.SetAI(tree)
    census = _census(before)
    (chooser,) = [r() for l, r in census if l ==
                  "AI.Compound.ChainFollowThroughWarp.ChooseFollowTarget"]
    (creator,) = chooser.lConditionEventCreators
    children = sorted((c.GetClassName(), weakref.ref(c._instance))
                      for c in creator.GetConditions())
    assert [n for n, _r in children] == ["ConditionExists",
                                         "ConditionSystemDisabled"]
    del chooser, creator
    gc.collect()
    gc.disable()
    try:
        del tree
        b.ClearAI()
        _release_walk_state()
        assert [n for n, r in children if r() is not None] == []
        assert _alive(census) == [SUBSYSTEM_INFO]
    finally:
        gc.enable()
    assert unraisable == []


# ── synthetic conditions: the recursion and the no-handler-list case ────────

class _Made:
    """A condition script instance that makes a child condition of its own
    and watches it through a ConditionEventCreator, as CCSB does."""

    def __init__(self, code, child=None):
        self.pCodeCondition = code
        self.pCreator = App.ConditionEventCreator()
        if child is not None:
            self.pCreator.AddCondition(child)


def _script(child=None):
    from engine.appc import ai
    cond = ai.ConditionScript_Create("", "")
    ai_fields.set(cond, "_instance", _Made(cond, child))
    return cond


def test_a_childs_own_creators_are_released_too(unraisable):
    """top -> its creator -> child -> the child's creator -> grandchild: the
    grandchild goes as well (no stock tree is this deep)."""
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    grand = _script()
    grand_inst = weakref.ref(grand._instance)
    child = _script(grand)
    top = _script(child)
    node = ai.ConditionalAI_Create(ship, "Nested")
    node.AddCondition(top)
    node.SetContainedAI(_stay(ship))
    ship.SetAI(node)
    del node, top, child
    gc.collect()
    gc.disable()
    try:
        ship.ClearAI()
        _release_walk_state()
        assert grand._instance is None
        assert grand_inst() is None
    finally:
        gc.enable()
    assert unraisable == []


class _Untracked:
    """A condition with an instance but no handler list (condition_live_
    handlers answers None): release_tree cannot tell who watches it."""

    def __init__(self):
        ai_fields.set(self, "_instance", _Made(self))

    def AddHandler(self, handler):
        pass

    def RemoveHandler(self, handler):
        pass

    def SetActive(self, *args):
        pass

    def GetStatus(self):
        return 0


@pytest.mark.parametrize("where", ["a node's condition", "a child"])
def test_a_condition_with_no_handler_list_is_kept(where, unraisable):
    """Both rules keep a condition whose watchers they cannot see: keeping
    only defers it to the cyclic GC, releasing could silence a live one."""
    from engine.appc import ai
    ships, target = sdk_ai_world.world(n_ships=1)
    ship = ships[0]
    odd = _Untracked()
    node = ai.ConditionalAI_Create(ship, "Odd")
    if where == "a node's condition":
        node.AddCondition(odd)
    else:
        top = _script(odd)
        node.AddCondition(top)
        del top
    node.SetContainedAI(_stay(ship))
    ship.SetAI(node)
    del node
    gc.collect()
    gc.disable()
    try:
        ship.ClearAI()
        _release_walk_state()
        assert odd._instance is not None
    finally:
        gc.enable()
    assert unraisable == []
