"""Changing mission in transit, carrying the player over (spec §2).

A warp that names a mission or episode other than the current one runs
change() at its after-during point. The old mission's (and, on an episode
change, the old episode's) Terminate runs; the world is cleared except for the
Game, the bridge set(s) and BC's "warp" set (and so the player, when it is
in transit there); the next episode or mission loads through the raw loaders.
What is kept and what is reset is spec §2's keep/reset table -- the shared
resets live in engine.host_loop beside reset_sdk_globals (the dev swap, which
keeps nothing), so the two lists cannot drift.
"""
from __future__ import annotations

import re
import sys
import traceback

_in_progress = False
_on_changed = None

_MISSION_MODULE = re.compile(r"^([^.]+)\.(Episode\d+)\.([^.]+)\.\3$")


def configure(on_changed=None) -> None:
    """Host hook: on_changed() runs, with no args, after each successful
    change (never after a refused or failed one)."""
    global _on_changed
    _on_changed = on_changed


def in_progress() -> bool:
    return _in_progress


def is_running_mission(game) -> bool:
    """Whether Game.LoadEpisode / Episode.LoadMission on `game` is a change
    (spec §2 "One mission-change path"): a named mission is current and no
    change is in progress. Otherwise -- boot, or the next episode's Initialize
    inside a change -- they load raw."""
    if _in_progress or game is None:
        return False
    ep = game.GetCurrentEpisode()
    cur = ep.GetCurrentMission() if ep is not None else None
    return cur is not None and bool(cur._module_name)


def episode_module_for(mission_module: str) -> "str | None":
    """"Maelstrom.Episode7.E7M1.E7M1" -> "Maelstrom.Episode7.Episode7";
    None for any name not shaped <Family>.<EpisodeN>.<M>.<M>."""
    m = _MISSION_MODULE.match(mission_module or "")
    if m is None:
        return None
    return "%s.%s.%s" % (m.group(1), m.group(2), m.group(2))


def change(*, mission=None, episode=None) -> bool:
    """End the current mission, clear the world down to what carries over, and
    load the next episode (whose Initialize picks its mission) or mission.
    True iff a change ran. Refused (False) while a change is in progress or
    when neither name differs from the current one. A clear or load that
    raises is printed and returns False, leaving the player where it is."""
    global _in_progress
    if _in_progress:
        return False
    from engine.core.game import Game_GetCurrentGame
    game = Game_GetCurrentGame()
    cur_ep = game.GetCurrentEpisode() if game is not None else None
    if cur_ep is None:
        return False
    cur_mis = cur_ep.GetCurrentMission()
    ep_changes = bool(episode) and episode != cur_ep._module_name
    mis_changes = bool(mission) and (
        cur_mis is None or mission != cur_mis._module_name)
    if not (ep_changes or mis_changes):
        return False

    _in_progress = True
    # Thaw BEFORE the old mission is torn down (engine/core/gc_freeze.py).
    from engine.core import gc_freeze
    gc_freeze.thaw()
    try:
        _terminate(cur_mis)
        if ep_changes:
            _terminate(cur_ep)
        try:
            _clear_for_next_mission(
                game, cur_mis, cur_ep if ep_changes else None)
        except Exception as e:
            # Raising out of here would stall the warp that called us with
            # the player in the tunnel; fail like a bad load instead.
            print("[mission_change] clearing for %r failed: %s: %s"
                  % (episode if ep_changes else mission, type(e).__name__, e),
                  flush=True)
            traceback.print_exc()
            return False
        try:
            if ep_changes:
                _ensure_campaign_music(game, episode)
                game._load_episode_raw(episode)
            else:
                import App
                from engine.appc.events import TGEvent
                start_evt = TGEvent()
                start_evt.SetEventType(App.ET_MISSION_START)
                start_evt.SetDestination(cur_ep)
                cur_ep._load_mission_raw(mission, start_evt)
        except Exception as e:
            print("[mission_change] loading %r failed: %s: %s"
                  % (episode if ep_changes else mission, type(e).__name__, e),
                  flush=True)
            traceback.print_exc()
            return False
    finally:
        _in_progress = False

    gc_freeze.request()
    if _on_changed is not None:
        try:
            _on_changed()
        except Exception:
            traceback.print_exc()
    return True


def _ensure_campaign_music(game, episode_module) -> None:
    """Start the campaign's DynamicMusic if nothing has. Every Maelstrom
    Episode*.Initialize calls DynamicMusic.ChangeMusic, which reads the
    globals DynamicMusic.Initialize sets; that runs from the campaign's
    SetupMusic (Maelstrom.py:109), called by the campaign Initialize at boot.
    The dev loader never runs the campaign Initialize, so the first episode
    change out of a dev-loaded mission raised NameError: pStateMachine. BC
    always booted through the campaign, so music was always started by here
    (inferred)."""
    import importlib
    import DynamicMusic
    if DynamicMusic.g_bInitialized:
        return
    family = str(episode_module).split(".")[0]
    try:
        campaign = importlib.import_module("%s.%s" % (family, family))
    except ImportError:
        return
    setup = getattr(campaign, "SetupMusic", None)
    if callable(setup):
        setup(game)


def _terminate(obj) -> None:
    """The SDK module's Terminate(obj), if loaded and defined. A raise is
    printed and the change goes on."""
    if obj is None or not obj._module_name:
        return
    fn = getattr(sys.modules.get(obj._module_name), "Terminate", None)
    if not callable(fn):
        return
    try:
        fn(obj)
    except Exception:
        print("[mission_change] %s.Terminate raised -- continuing"
              % obj._module_name, flush=True)
        traceback.print_exc()


def _clear_for_next_mission(game, old_mission, old_episode) -> None:
    """Delete every set but the carried ones, then apply the reset column of
    spec §2's keep/reset table. `old_episode` is None when the episode stays."""
    import App
    from engine import host_loop
    from engine import dev_tutorial_flag
    from engine.appc import contact_index, warp
    from engine.appc.bridge_set import BridgeSet

    # Only the bridge set(s) and "warp" are kept. BC's native unload deletes
    # every set but the bridge (SDK Maelstrom.py:258-262); that the warp set's
    # occupant alone survives is inferred. On a warp the player is in "warp"
    # and carries over; on a direct load (E2M6's StartEpisode3) its region --
    # and the player in it -- goes, and the next CreatePlayerShip builds anew.
    player = game.GetPlayer()
    player_set = player.GetContainingSet() if player is not None else None
    keep_names = {warp._WARP_TRANSIT_SET_NAME, "bridge"}
    kept_sets, doomed = [], []
    for name, pSet in list(App.g_kSetManager._sets.items()):
        if name in keep_names or isinstance(pSet, BridgeSet):
            kept_sets.append(pSet)
        else:
            doomed.append((name, pSet))
    player_kept = any(player_set is s for s in kept_sets)

    survivors = _survivor_ids(player) | _executing_ids()
    # Handlers owned by what is going away. The Mission (and a replaced
    # Episode) is dropped by the loaders; a deleted set's objects go with it.
    gone = {id(old_mission)}
    if old_episode is not None:
        gone.add(id(old_episode))
    for _name, pSet in doomed:
        gone.add(id(pSet))
        gone.update(id(o) for o in pSet._objects.values())
    # NPCs a blind warp parked in the kept warp set go with the old mission
    # (warp._parked_blind: a chosen behaviour, BC's is unknown). Their
    # handlers are dropped with the mission's; the ships themselves are
    # deleted below, once no old-mission handler can hear it.
    warp_set = App.g_kSetManager.GetSet(warp._WARP_TRANSIT_SET_NAME)
    parked = warp.parked_blind_warpers(warp_set)
    gone.update(id(o) for o in parked)

    # MissionLib first, as reset_sdk_globals does (CallWaiting sees the bridge).
    host_loop._reset_missionlib_state()
    for name, pSet in doomed:
        if warp._teardown_hook is not None:
            try:
                warp._teardown_hook(pSet)
            except Exception:
                traceback.print_exc()
    # Deleting a set releases every object in it -- ships, their AI, ids,
    # torpedoes in flight -- as DeleteObjectFromSet would, without events
    # (objects.forget_deleted_with_sets), in one batch. Nothing is spared as
    # in transit: the change stops every warp but the player's (timers
    # below), and the player's ship is in the kept "warp" set. One in a
    # kept set is untouched.
    App.g_kSetManager.delete_sets([name for name, _s in doomed],
                                  spare_in_transit=False)
    for _name, pSet in doomed:
        contact_index.forget_set(pSet)
    if player is not None and not player_kept:
        game.SetPlayer(None)

    # Rock deaths in flight: a dying rock would be retired (by name, from a
    # set that is gone) in the next mission, and its queued chunk / VFX
    # specs spawned there. Same reset the dev swap does (_drain_pending_swap).
    from engine.rocks import death as rock_death
    rock_death.reset()
    # Effects held for the tick boundary -- a condition write's or a hit's,
    # the death check among them -- name the old mission's ships
    # (engine/appc/effect_queue.py): dropped like the dev swap drops them.
    # The survivors (the player parked in "warp", the bridge set) lose
    # theirs too, unfiltered. No hit lands on a ship in transit, but its
    # repair bay may still raise a subsystem since the last boundary, and
    # that write's watcher crossing or ET_SUBSYSTEM_OPERATIONAL is dropped
    # here (unverified whether it matters to any script; native damage
    # task review M2). Filter the survivors' entries out of this reset if
    # it does.
    from engine.appc import effect_queue
    effect_queue.reset()
    # That reset drops any queued LOOP_STOP and the doomed sets' ships went
    # without StopFiring: no weapon loop may play on into the next mission.
    from engine.audio import tg_sound
    tg_sound.stop_sfx_loops()
    # The native mirror's pending frees and off-main pushes land before the
    # next mission builds a row (spec 2026-11-03 ruling R2).
    from engine.appc import native_combat
    native_combat.drain()

    host_loop._reset_timers(keep=survivors)
    host_loop._reset_action_registry(keep=survivors)
    _drop_event_handlers(gone)
    for ship in parked:
        try:
            warp_set.DeleteObjectFromSet(ship.GetName())
        except Exception:
            traceback.print_exc()
        warp.forget_parked_blind(ship)
    host_loop._reset_session_scratch()
    host_loop._reset_system_loader_state()
    _drop_waypoints_outside(kept_sets)
    host_loop._reset_sensor_state()
    dev_tutorial_flag.apply_played_tutorial_flag()


def _survivor_ids(player) -> set:
    """ids of the player's playing WarpSequence(s) and every action they
    schedule, recursively through nested sequences (a during-warp cutscene):
    the warp must finish across the change."""
    if player is None:
        return set()
    from engine.core import ids
    from engine.appc.warp import WarpSequence
    return _subtree_ids([o for o in ids.registered_objects()
                         if isinstance(o, WarpSequence) and o.IsPlaying()
                         and o.GetShip() is player])


def _executing_ids() -> set:
    """ids of the actions running the change and the whole tree of every
    sequence holding one, up to its root: a DIRECT load from a script action
    inside a sequence (SDK E2M6 StartEpisode3, E5M4 LoadNext) runs the
    change from inside that sequence, whose later steps and completion carry
    on into the next mission, as they did before swaps stopped the old
    mission's actions (host_loop._stop_orphaned_actions; our design)."""
    from engine.appc import actions
    from engine.core import ids
    running = actions.executing_actions()
    if not running:
        return set()
    parent = {}
    for o in ids.registered_objects():
        if isinstance(o, actions.TGSequence):
            for step in o._steps:
                parent.setdefault(id(step.action), o)
    roots = []
    for action in running:
        top = action
        while id(top) in parent:
            top = parent[id(top)]
        roots.append(top)
    return _subtree_ids(roots)


def _subtree_ids(roots) -> set:
    """ids of `roots` and every action they schedule, recursively."""
    from engine.appc.actions import TGSequence
    stack = list(roots)
    keep = set()
    while stack:
        action = stack.pop()
        if action is None or id(action) in keep:
            continue
        keep.add(id(action))
        if isinstance(action, TGSequence):
            for step in action._steps:
                stack.append(step.action)
                stack.append(step.dependency)
    return keep


# Method (wrapper) handlers are registered by SDK Conditions and AI objects --
# the old mission's and its ships' -- and by DynamicMusic, which Maelstrom.py
# initializes once per Game. The first two go; the rest stay.
_MISSION_SCOPED_PACKAGES = ("Conditions", "AI")


def _drop_event_handlers(gone: set) -> None:
    """Drop broadcast handlers owned by what the change discards; keep the
    rest. The kept bridge's menus registered theirs once, when the bridge set
    was created (LoadBridge.CreateAndPopulateBridgeSet), and will not again."""
    import App
    App.g_kEventManager.RemoveBroadcastHandlersIf(
        funcs=lambda dest, _name: dest is not None and id(dest) in gone,
        methods=lambda wrapper, _method: _mission_scoped(wrapper))


def _mission_scoped(wrapper) -> bool:
    from engine.appc.events import TGPythonInstanceWrapper
    if issubclass(type(wrapper), TGPythonInstanceWrapper):
        # The stock GetPyWrapper body inline, by REAL type, as the bus and
        # the C teardown filter read it (ai_teardown_native.cc; T20 slice
        # 20-Xa, 20-L review X m5): a subclass's override is never asked.
        ref = wrapper._py_ref
        py = ref() if ref is not None else wrapper._py_wrapper
    else:
        get = getattr(type(wrapper), "GetPyWrapper", None)
        py = get(wrapper) if get is not None else None
    if py is None:
        return True
    package = (type(py).__module__ or "").split(".")[0]
    return package in _MISSION_SCOPED_PACKAGES


def _drop_waypoints_outside(kept_sets) -> None:
    """Placement names repeat across sets; keep only the kept sets' ones."""
    from engine.appc.placement import _waypoint_registry
    kept = {id(s) for s in kept_sets}
    for name, wp in list(_waypoint_registry.items()):
        get = getattr(type(wp), "GetContainingSet", None)
        pSet = get(wp) if get is not None else None
        if pSet is None or id(pSet) not in kept:
            del _waypoint_registry[name]
