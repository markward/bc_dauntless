"""Stage 5a's exit pin, without a launch (native App layer Stage 5a Task 7,
spec 2026-11-16-native-app-stage5a-walk-glue-design.md §2 item 7).

Stage 5a moved the AI walk's glue into C: the death check, the node getters,
the SelectTarget / FireScript call-site gates, the script-step wrapper, our
avoidance and ManagePower wrappers, the walk state and the GetStatus /
activation gates. ``tests/unit/test_stage4_exit_no_python_ship_pass.py`` pins
the per-tick Python on a launched mission; this test pins the walk's part of
it on a synthetic scene instead (our design): ``n_ships`` and ``2 n_ships``
stock FedAttack trees (``AI.Compound.FedAttack.CreateAI(ship, "Target")``)
on the ships of ``tests.helpers.sdk_ai_world``, walked by the native roster
(``ai_driver.tick_all_ai`` -> ``aitree_tick_all``) for 240 ticks, each tick
followed by every ship's motion step (kernel M).

``sys.setprofile`` sees every Python frame. A frame whose caller is
``tick_all_ai``'s own code was entered DIRECTLY by the native walk (the walk
is C, so the nearest Python frame of its calls is the roster's forwarder).
Of those, the engine's (module ``engine.*`` or ``App``) must be in
:data:`ALLOWED`; the SDK's (scripts, EvalFuncs, conditions) are the tree's
own work and are the walk's to call (SDK-forced).
"""
import collections
import sys

import pytest

import App

from tests.helpers import sdk_ai_world

TICKS = 240
#: From this tick the trees are settled (the first walk's activation, the
#: builders, the first target pick are behind them).
SETTLED = 120
#: Target distance: inside weapon range, so the FireScripts fire.
TARGET_Y = 30.0

#: Engine Python the native walk may call DIRECTLY after 5a, keyed
#: (f_globals["__name__"], co_qualname), each with its reason: our glue still
#: called by name behind its C gate, SDK-forced edge hooks on engine classes,
#: and 5b's chain.
# ALLOWED is the named SUPERSET (every callee the walk may enter once); the
# real pin is PER_SHIP below, the exact per-ship counts.
ALLOWED = {
    ("engine.appc.ai_driver", "_ensure_select_target_initialized"): "gated: first visit",
    ("engine.appc.ai_driver", "_sync_fire_script_target_subsystem"): "gated: FireScript; body 5b",
    ("engine.appc.ai_driver", "_report_script_error"): "a script raised",
    ("engine.appc.ai_driver", "_activate_builder"): "once per BuilderAI",
    ("engine.appc.ai_driver", "_memoisable_evalfunc"): "once per (node, EvalFunc)",
    ("engine.appc.ai_driver", "fire_ai_done"): "root done",
    ("engine.appc.ships", "ShipClass.ClearAI"): "root done",
    ("engine.appc.ai", "PlainAI.GetScriptInstance"): "_script_instance is None",
    ("engine.appc.ai", "ArtificialIntelligence._on_activated"): "edge",
    ("engine.appc.ai", "ArtificialIntelligence._on_deactivated"): "edge",
    ("engine.appc.ai", "ConditionalAI._on_activated"): "edge",
    ("engine.appc.ai", "ConditionalAI._on_deactivated"): "edge",
    ("engine.appc.ai_optimized", "_non_lethal_class.<locals>.Update"): "FireScript, 5b",
    # Not in the plan's list: the native death check (Task 1) reads the
    # ship's `_dying` / `_life_time` / `_dead` row fields, and the C getters
    # resolve each field's id ONCE per process through the descriptor's own
    # `native_combat._fid` (getters_owned.cc resolve_field; our design). A
    # test that runs first in its process sees those three calls on tick 0.
    ("engine.appc.native_combat", "_fid"): "once per process per row field",
}
LATE_ALLOWED = {("engine.appc.ai_optimized", "_non_lethal_class.<locals>.Update"),
                ("engine.appc.ai_driver", "_sync_fire_script_target_subsystem")}

_SELECT = ("engine.appc.ai_driver", "_ensure_select_target_initialized")
_SYNC = ("engine.appc.ai_driver", "_sync_fire_script_target_subsystem")
_FIRE_UPDATE = ("engine.appc.ai_optimized",
                "_non_lethal_class.<locals>.Update")
_BUILDER = ("engine.appc.ai_driver", "_activate_builder")
_MEMO = ("engine.appc.ai_driver", "_memoisable_evalfunc")
_FID = ("engine.appc.native_combat", "_fid")
_ACTIVATED = ("engine.appc.ai", "ArtificialIntelligence._on_activated")
_COND_ACTIVATED = ("engine.appc.ai", "ConditionalAI._on_activated")

#: One ship's direct engine callees over the whole run (measured on this
#: scene, 2026-11-16): the first walk's activation edges, one builder, one
#: SelectTarget init, one memo check per EvalFunc reached, and the FireScript
#: in range stepping every 0.2 s with its sync.
PER_SHIP = {
    _SELECT: 1,
    _BUILDER: 1,
    _MEMO: 9,
    _ACTIVATED: 10,
    _COND_ACTIVATED: 2,
    _FIRE_UPDATE: 20,
    _SYNC: 20,
}
#: ... and over ticks SETTLED.. : 5b's chain only.
PER_SHIP_LATE = {_FIRE_UPDATE: 10, _SYNC: 10}


@pytest.fixture(autouse=True)
def _game_and_sets():
    from engine.core.game import Game, Episode, Mission, _set_current_game
    mission = Mission()
    mission.SetScript("tests.unit.test_stage5a_glue_pin")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    sdk_ai_world.retire_previous_side()
    yield
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


def _is_engine(module_name):
    return module_name.startswith("engine.") or module_name == "App"


def _walk(n_ships):
    """Build the scene and walk it for TICKS ticks under the profiler.
    Returns (ships, calls): calls = [(tick, key, first argument)] for every
    direct engine callee of the native walk, in order."""
    from engine.appc import ai_driver
    from engine.appc.time_slice import g_kAIManager
    from tests.helpers.motion_stage import step_motion
    import AI.Compound.FedAttack as fed
    g_kAIManager.clear()
    ships, target = sdk_ai_world.world(target_y=TARGET_Y, n_ships=n_ships)
    for ship in ships:
        ship.SetAI(fed.CreateAI(ship, "Target"))
    # The roster's forwarder as defined at import (a patch that calls the
    # original still runs this code).
    roster = ai_driver.__dict__["tick_all_ai"].__code__
    calls = []
    tick = [0]

    def profile(frame, event, arg):
        if event != "call":
            return
        back = frame.f_back
        if back is None or back.f_code is not roster:
            return
        name = frame.f_globals.get("__name__", "")
        if not _is_engine(name):
            return
        code = frame.f_code
        first = (frame.f_locals.get(code.co_varnames[0])
                 if code.co_argcount else None)
        calls.append((tick[0], (name, code.co_qualname), first))

    everyone = ships + [target]
    sys.setprofile(profile)
    try:
        for i in range(TICKS):
            tick[0] = i
            ai_driver.tick_all_ai((i + 1) / 60.0)
            for ship in everyone:
                step_motion(ship, 1.0 / 60.0)
    finally:
        sys.setprofile(None)
    return ships, calls


def _tree(root):
    """Every node of a tree (contained AIs and list children) and every
    preprocessing instance, depth first."""
    nodes, instances = [], []
    stack = [root]
    while stack:
        node = stack.pop()
        if node is None:
            continue
        nodes.append(node)
        inst = node.__dict__.get("_preprocessing_instance")
        if inst is not None:
            instances.append(inst)
        stack.append(node.__dict__.get("_contained_ai"))
        for child in node.__dict__.get("_ais", ()):
            stack.append(child[1] if isinstance(child, tuple) else child)
    return nodes, instances


def _firescript_shaped(inst):
    """The C gate's shape (aitree.cc: `hasattr(inst, "lWeapons")` and
    `"idTargetedSubsystem" in inst.__dict__`), on an SDK FireScript."""
    import AI.Preprocessors
    return (isinstance(inst, AI.Preprocessors.FireScript)
            and hasattr(inst, "lWeapons")
            and "idTargetedSubsystem" in vars(inst))


def _ids(objs):
    return sorted(id(o) for o in objs)


@pytest.mark.parametrize("n_ships", [4, 8])
def test_a_stock_attack_walk_calls_only_allowed_engine_python(n_ships):
    from engine.appc.ai import BuilderAI
    import AI.Preprocessors
    ships, calls = _walk(n_ships)
    direct = collections.Counter(key for _t, key, _a in calls)
    args = collections.defaultdict(list)
    for _t, key, first in calls:
        args[key].append(first)

    assert set(direct) <= set(ALLOWED), sorted(set(direct) - set(ALLOWED))

    nodes, instances = [], []
    for ship in ships:
        n, i = _tree(ship.GetAI())
        nodes += n
        instances += i
    selects = [i for i in instances
               if isinstance(i, AI.Preprocessors.SelectTarget)]
    builders = [n for n in nodes if isinstance(n, BuilderAI)]
    fire_scripts = [i for i in instances
                    if isinstance(i, AI.Preprocessors.FireScript)]
    # The scene determines these exactly: one stock FedAttack per ship.
    assert len(selects) == n_ships and len(builders) == n_ships

    # The SelectTarget init runs once per SelectTarget node, on its first
    # visit (its C gate reads the done flag the body sets).
    n_select_target_nodes = len(selects)
    assert direct[_SELECT] == n_select_target_nodes
    assert _ids(args[_SELECT]) == _ids(selects)
    # Each builder activates once.
    assert _ids(args[_BUILDER]) == _ids(builders)
    # The EvalFunc memo check runs once per (node, EvalFunc): never twice for
    # one function.
    memo_fns = [id(fn) for fn in args[_MEMO]]
    assert len(memo_fns) == len(set(memo_fns))
    # Each row field id is resolved at most once (once per process: 0 calls
    # when an earlier test resolved them, so no exact count here).
    fids = args[_FID]
    assert len(fids) == len(set(fids)) <= 3

    # 5b's chain: every FireScript step is followed by its target-subsystem
    # sync, both only for FireScript instances of the tree; one FireScript
    # per ship fires in this scene.
    sync_args = args[_SYNC]
    assert all(_firescript_shaped(a) for a in sync_args)
    assert _ids(set(sync_args)) == _ids(set(args[_FIRE_UPDATE]))
    assert set(_ids(set(sync_args))) <= set(_ids(fire_scripts))
    assert len(set(map(id, sync_args))) == n_ships

    # Exact, per ship: the scene is deterministic and every ship sees the
    # same one (the same distance to the Target), so N and 2N ships make
    # exactly N and 2N times one ship's calls: nothing in the walk's engine
    # Python grows with the roster.
    expected = collections.Counter(
        {key: count * n_ships for key, count in PER_SHIP.items()})
    observed = collections.Counter(direct)
    del observed[_FID]
    assert observed == expected

    # The trees are settled: only 5b's chain remains, at every FireScript
    # step.
    late = collections.Counter(key for t, key, _a in calls if t >= SETTLED)
    assert set(late) <= LATE_ALLOWED, late
    assert late == collections.Counter(
        {key: count * n_ships for key, count in PER_SHIP_LATE.items()})
