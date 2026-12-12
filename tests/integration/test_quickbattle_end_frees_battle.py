"""Headless: a Quick Battle's End frees the battle.

Before release 0.3.2 nothing a battle built was ever freed: the strong id
registry, never-released events, condition handler lists that held their AIs,
proximity checks left in the region set's manager, menu rows and an SDK
module-level dict (ConditionIncomingTorps.g_dInternalInstances) between them
kept every ship, AI tree, condition and event handler alive for the session.
Each later battle ran with all earlier ones still attached, which is what made
the second Quick Battle of a session slower.
"""
from tests.helpers import sub_members as _sm
from tests.helpers import obj_ids  # noqa: E402
import collections
import gc
import weakref

import pytest

pytest.importorskip("_dauntless_host")

from tests.integration.test_quickbattle_setup_e2e import (  # noqa: E402
    _do, _go, world,  # noqa: F401  (world is the fixture)
)


def _battle_ships(QB):
    import App
    return [s for s in QB.g_pSet.GetClassObjectList(App.CT_DAMAGEABLE_OBJECT)
            if s.GetName() != "Player"]


def _fight(seconds: float) -> None:
    from engine.core.loop import GameLoop
    loop = GameLoop()
    for _ in range(int(seconds * 60)):
        loop.tick()


def _end(hl, QB) -> None:
    import _dauntless_host
    QB.EndSimulation()
    hl._process_object_deletions()
    _dauntless_host.aitree_release_walk_state()
    gc.collect()


def _registered_proximity_checks() -> int:
    import App
    n = 0
    for s in list(App.g_kSetManager._sets.values()):
        pm = s.__dict__.get("_proximity_manager")
        if pm is not None:
            n += len(pm._proximity_checks)
    return n


def test_end_combat_frees_every_ship_the_battle_spawned(world):
    hl, _c, panel, QB = world
    _do(panel, "add:Warbird", "add:BirdOfPrey", "add:Galor")
    _go(hl, panel)
    ships = _battle_ships(QB)
    assert len(ships) >= 3
    refs = [weakref.ref(s) for s in ships]
    del ships
    _fight(5.0)                         # AI builds its conditions and checks
    _end(hl, QB)
    alive = [r().GetName() for r in refs if r() is not None]
    assert alive == []


def test_a_second_battle_starts_from_what_the_first_left(world):
    """The id registry, proximity checks and native rows after the second
    End are no larger than after the first: nothing accumulates per battle."""
    hl, _c, panel, QB = world
    from engine.appc import native_combat
    from engine.core import ids
    _do(panel, "add:Warbird", "add:BirdOfPrey")

    def battle():
        _go(hl, panel)
        _fight(3.0)
        _end(hl, QB)
        return (obj_ids.strong_count(), _registered_proximity_checks(),
                len(native_combat.row_objects()))

    first = battle()
    second = battle()
    # Allow a little slack for bridge-crew reaction objects that are
    # still in flight when a battle ends.
    assert second[0] <= first[0] + 50, (first, second)
    assert second[1] <= first[1], (first, second)
    assert second[2] <= first[2] + 10, (first, second)


class _Hit:
    """The three things HitReactionHandler.on_weapon_hit reads off a
    WeaponHitEvent."""

    def __init__(self, target, damage):
        _sm.put(self, _target=target)
        self._damage = damage

    def GetTarget(self):
        return _sm.get(self, '_target')

    def GetHitPoint(self):
        return None

    def GetDamage(self):
        return self._damage


class _AlwaysBig:
    """An rng that always rolls the big reaction."""

    def random(self):
        return 0.0

    def uniform(self, a, b):
        return a


def test_crew_hit_reactions_and_fired_timers_do_not_pile_up(world):
    """The player taking hits makes every visible officer react: each
    reaction calls an SDK builder (CommonAnimations.HitStanding, ...) that
    we walk for clip names and never play. Those sequences, their actions
    and the battle's fired timers used to stay in the id registry, ~1,100
    objects per 90 s Quick Battle. A second battle must start from what the
    first left."""
    import App
    from engine import host_loop as hl_mod
    from engine.bridge_hit_reactions import HitReactionHandler
    from engine.core import ids
    hl, _c, panel, QB = world
    _do(panel, "add:Warbird", "add:BirdOfPrey")

    def officers():
        bridge = App.g_kSetManager.GetSet("bridge")
        found = list(hl_mod._iter_set_characters(bridge)) if bridge else []
        for ch in found:
            ch._render_instance = 1          # as _place_one_character does
        return found

    def battle():
        _go(hl, panel)
        assert officers(), "Quick Battle has no bridge officers to react"
        handler = HitReactionHandler(
            None, get_player=lambda: App.Game_GetCurrentGame().GetPlayer(),
            get_characters=officers, anim_mgr=App.g_kAnimationManager,
            big_chance={"React": 1, "Hit": 1, "HitHard": 1, "Fly": 1},
            rng=_AlwaysBig())
        player = App.Game_GetCurrentGame().GetPlayer()
        from engine.core.loop import GameLoop
        loop = GameLoop()
        for tick in range(180):
            loop.tick()
            if tick % 6 == 0:                 # 30 hits, every reaction kind
                handler.on_weapon_hit(_Hit(player, (5.0, 30.0, 80.0)[tick % 3]))
        del handler, player
        _end(hl, QB)
        kinds = collections.Counter(
            type(v).__name__ for v in obj_ids.strong_objects())
        return obj_ids.strong_count(), {k: kinds[k] for k in _LEAKED_KINDS}

    first = battle()
    second = battle()
    third = battle()
    # Measured 2026-11-13: without the fix each battle left ~600 more
    # entries (30 hits x every officer x ~4 objects, plus fired timers);
    # with it, +9 a battle, none of them these kinds. The slack covers the
    # members of completed script sequences, which stay registered on
    # purpose (SDK scripts look actions up by id).
    assert third[1] == first[1], (first, second, third)
    assert second[0] <= first[0] + 50, (first, second, third)
    assert third[0] <= second[0] + 50, (first, second, third)


# Never played (our builder walks), fired and dropped (timers) or played to
# completion (QuickBattle.StartSimulation's standalone CharacterAction and its
# one-TGScriptAction sequence): none of these may pile up across battles in
# the strong registry.
_LEAKED_KINDS = ("TGTimer", "TGSequence", "TGAnimAction", "CharacterAction",
                 "TGScriptAction")


def test_engineering_power_bars_do_not_pile_up(world):
    """Bridge/PowerDisplay.AdjustPower asks the engineering power control
    for a bar per player subsystem. The control kept one per subsystem it
    had ever seen, so every End/Restart (RecreatePlayer builds a new player
    ship) added the new ship's bars and kept the old ones, each holding its
    subsystem, and through it the old ship, alive (~+6 STNumericBar a
    battle). Only the current player's bars may survive a battle."""
    import App
    import Bridge.PowerDisplay as PD
    from engine.appc.tg_ui import eng_power
    from engine.core import ids
    hl, _c, panel, QB = world
    _do(panel, "add:Warbird")
    eng_power.set_engineering_open_check(lambda: True)   # Engineering open
    adjusted = []
    real_adjust = PD.AdjustPower

    def counting_adjust(systems):
        adjusted.append(len(systems))
        return real_adjust(systems)

    PD.AdjustPower = counting_adjust
    old_players = []
    try:
        def battle():
            _go(hl, panel)
            player = App.Game_GetCurrentPlayer()
            old_players.append(weakref.ref(player))
            del player
            before = len(adjusted)
            PD.Update(1)                     # the refresh timer's call
            assert len(adjusted) > before, "AdjustPower never ran"
            ctrl = App.EngPowerCtrl_GetPowerCtrl()
            assert ctrl._bars, "AdjustPower asked for no bars"
            _fight(1.0)
            _end(hl, QB)
            PD.Update(1)                     # the home ship's display
            bars = sum(1 for v in obj_ids.strong_objects()
                       if type(v).__name__ == "STNumericBar")
            return bars, len(App.EngPowerCtrl_GetPowerCtrl()._bars)

        first = battle()
        second = battle()
        third = battle()
    finally:
        PD.AdjustPower = real_adjust
    # Measured 2026-11-14 on release/0.4 before the fix: +6 registered
    # STNumericBar per battle.
    assert second == first, (first, second, third)
    assert third == first, (first, second, third)
    gc.collect()
    alive = [r for r in old_players if r() is not None
             and r() is not App.Game_GetCurrentPlayer()]
    assert alive == [], "an earlier battle's player ship is still alive"


def test_freed_condition_wrappers_do_not_pile_up(world):
    """A freed condition's broadcast handlers go with it. Each battle frees
    the previous battle's DynamicMusic and helm-orbit conditions, whose
    handlers sit under event types that rarely fire (StartedOrbit,
    Entered/ExitedSet, Entered/ExitedNebula, GroupChanged, ObjectDeleted).
    Dropped only when that type was next posted, their wrappers stayed
    alive: +8 a battle (measured 2026-11-14). Now the next event posted
    prunes them."""
    import App
    from engine.appc.events import TGPythonInstanceWrapper
    from engine.core import ids
    hl, _c, panel, QB = world
    _do(panel, "add:Warbird", "add:BirdOfPrey")
    # Only this test's wrappers: one an earlier test left (an SDK mission
    # module's global still holding its world: E2M0's character -> ... ->
    # a ship whose hull watcher keeps a condition's wrapper after the
    # condition was freed -- task-4 report) must not fail this one. Held in
    # a list, so no id() of theirs is reused.
    gc.collect()
    earlier = [w for w in obj_ids.weak_objects()
               if isinstance(w, TGPythonInstanceWrapper)]
    earlier_ids = {id(w) for w in earlier}

    def battle():
        _go(hl, panel)
        _fight(3.0)
        _end(hl, QB)
        evt = App.TGEvent_Create()          # the game always posts more
        evt.SetEventType(App.ET_AI_TIMER)
        App.g_kEventManager.AddEvent(evt)
        del evt
        gc.collect()
        wrappers = [w for w in obj_ids.weak_objects()
                    if isinstance(w, TGPythonInstanceWrapper)
                    and id(w) not in earlier_ids]
        counts = (len(wrappers), sum(1 for w in wrappers if w._owner_gone()))
        del wrappers
        return counts

    first = battle()
    second = battle()
    third = battle()
    assert first[1] == second[1] == third[1] == 0, (first, second, third)
    assert second[0] == first[0] and third[0] == first[0], (first, second, third)
