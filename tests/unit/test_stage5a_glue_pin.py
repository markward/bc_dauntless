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
``tick_all_ai``'s own code was entered DIRECTLY by native code under the
walk (the walk is C, so the nearest Python frame of its calls is the
roster's forwarder). Of those, the engine's (module ``engine.*`` or ``App``)
must be in :data:`ALLOWED`; the SDK's (scripts, EvalFuncs, conditions) are
the tree's own work and are the walk's to call (SDK-forced).

Since Stage 5b a stock FireScript's Update is a C callable
(``fire::update``) and the target-subsystem sync is C, so the walk enters
no Python frame for either. ``fire::update`` stands in for the SDK's
FireScript body: the App / engine calls it makes on the SDK's behalf (the
weapon-system casts, ``CallExternalFunction``, ``ShouldBeAimed``,
``TGPoint3``, ...) are entered under the native context "stand-in"
(``_dauntless_host.native_context()``, 5b spec B11) and are attributed to
the SDK, as the Stage 4 exit test's ``_origin`` does; a frame entered under
"engine" (our bodies below it) or outside every native body stays judged.
"""
import collections
import sys

import pytest

import App
import _dauntless_host

from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields

TICKS = 240
#: From this tick the trees are settled (the first walk's activation, the
#: builders, the first target pick are behind them).
SETTLED = 120
#: Target distance: inside weapon range, so the FireScripts fire.
TARGET_Y = 30.0

#: Engine Python the native walk may call DIRECTLY after 5a and 5b, keyed
#: (f_globals["__name__"], co_qualname), each with its reason: our glue still
#: called by name behind its C gate, SDK-forced edge hooks on engine classes,
#: and what the C FireScript Update resolves once.
# ALLOWED is the named SUPERSET (every callee the walk may enter once); the
# real pin is PER_SHIP below, the exact per-ship counts.
ALLOWED = {
    # C runtime phase 2 Task 17: the SelectTarget init's body is C
    # (ai_native_objects.h ensure_select_target_initialized, called by the
    # walk through its ai_driver name, a C function the profiler does not
    # enter); what it calls, once per SelectTarget on its first visit, is
    # the App surface the native CodeAISet used: the instance wrapper, the
    # broadcast registrations' event-type check and the initial SetTarget
    # (the target group's SetEventFlag is a C method since Task 8).
    ("engine.appc.events", "TGPythonInstanceWrapper.__init__"): "SelectTarget init, first visit",
    ("engine.appc.events", "TGPythonInstanceWrapper.SetPyWrapper"): "SelectTarget init, first visit",
    ("engine.appc.events", "_validate_event_type"): "SelectTarget init, first visit",
    # ShipClass.SetTarget is C since C runtime phase 2 Task 13
    # (ships_native.cc): its callouts -- the set index, then the
    # ET_TARGET_WAS_CHANGED event's App calls -- are entered in its place.
    ("engine.appc.set_index", "on_target_changed"): "SelectTarget init, first visit",
    ("engine.appc.events", "TGEvent_Create"): "SelectTarget init, first visit",
    ("engine.appc.events", "TGEvent.SetEventType"): "SelectTarget init, first visit",
    ("engine.appc.events", "TGEvent.SetSource"): "SelectTarget init, first visit",
    ("engine.appc.events", "TGEvent.SetDestination"): "SelectTarget init, first visit",
    ("engine.appc.ai_driver", "_report_script_error"): "a script raised",
    # Stage 9+10 Task B5: the BuilderAI activation is C (ai_mutators.cc),
    # run by the walk directly; the one engine Python it calls by name is
    # the refreeze note, once per tree it builds.
    ("engine.core.gc_freeze", "note_growth"): "once per BuilderAI built",
    ("engine.appc.ai_driver", "fire_ai_done"): "root done",
    # ShipClass.ClearAI is C since Task 13: its own callouts in its place.
    ("engine.appc.ships", "ShipClass._end_in_system_warp"): "root done",
    # (ai_teardown.release_tree left: C since Ruling OVR-1 slice 4e-ii,
    # ai_teardown_native.h; no Python frame to enter.)
    ("engine.appc.ai", "PlainAI.GetScriptInstance"): "_script_instance is None",
    # Stage 9+10 Task B7: the four activation-edge hooks
    # (ArtificialIntelligence's and ConditionalAI's `_on_activated` /
    # `_on_deactivated`) left ALLOWED. Since Task B1 (spec §5.2 B-E1/E3) a
    # stock node's edge is the walk's `activation()` in C: ArtificialIntel-
    # ligence's empty hooks are not called, ConditionalAI's condition loop
    # runs in C, and the hook op (Python's own method lookup) runs only for
    # a class or instance with a hook of its own. This scene's stock trees
    # have none, so the walk enters none of the four.
    # Not in the plan's list: the native death check (Task 1) reads the
    # ship's `_dying` / `_life_time` / `_dead` row fields, and the C getters
    # resolve each field's id ONCE per process through the descriptor's own
    # `native_combat._fid` (getters_owned.cc resolve_field; our design). A
    # test that runs first in its process sees those three calls on tick 0.
    ("engine.appc.native_combat", "_fid"): "once per process per row field",
    # Stage 7c Task 3: the AI node fields the walk's C reads go through
    # (`_ship`'s OwnedRef behind GetShip, `_interruptable`'s OwnedScalar
    # behind IsInterruptable, ...) are owned descriptors whose C read
    # (owned_descr.cc) arms itself at its first instance read, ONCE per
    # descriptor per process (OwnedField._arm, Stage 7b Task 1).
    ("engine.appc.native_combat", "OwnedField._arm"):
        "once per process per owned descriptor",
    # The C FireScript Update (5b Task 5, host_bindings.cc fireupd): the
    # stock rule and the module surface are memoised on type version tags
    # (3.11, the stockmemo / surfacememo), so each is asked once per process
    # and FireScript class; the first callable resolves the module surface.
    ("engine.appc.ai_native", "preprocessor_is_stock"): "memo fill, once",
    ("engine.appc.ai_native", "is_stock_sdk_function"): "memo fill, once",
    ("engine.appc.ai_optimized", "_fire_surface_globals"): "memo fill, once",
}

_SELECT = ("engine.appc.events", "TGPythonInstanceWrapper.SetPyWrapper")
_GROWTH = ("engine.core.gc_freeze", "note_growth")
_FID = ("engine.appc.native_combat", "_fid")
_ARM = ("engine.appc.native_combat", "OwnedField._arm")
_MEMO_FILLS = frozenset({
    ("engine.appc.ai_native", "preprocessor_is_stock"),
    ("engine.appc.ai_native", "is_stock_sdk_function"),
    ("engine.appc.ai_optimized", "_fire_surface_globals"),
})
#: Whether the stock-rule memos are live (CPython 3.11 and their self-test
#: passed). Without them the C Update asks the stock rule and the surface on
#: every call by design (5b Task 5, Review Focus 2; the 5b pin's PF8), so
#: there the memo fills are left out of what this test counts, with that
#: reason.
_MEMOS_LIVE = bool(_dauntless_host.ai_memo_status()["enabled"])
#: Asked at most once per process (the memo fills; see ALLOWED), so not in
#: the exact per-ship counts: a test that runs first in its process sees
#: them on its first FireScript step.
_ONCE = frozenset({_FID, _ARM}) | _MEMO_FILLS
#: The SDK's FireScript steps in this scene, per ship: the one in range
#: steps every 0.2 s (12 ticks), over the whole run and from SETTLED.
FIRE_STEPS = 20
FIRE_STEPS_LATE = 10

#: One ship's direct engine callees over the whole run (measured on this
#: scene, 2026-11-16; 5b's chain left it 2026-11-17): the first walk's
#: activation edges, one builder, one SelectTarget init. The FireScript's Update and its sync are C (Stage 5b)
#: and enter no engine Python. Stage 9+10 Task B1 made the activation edges
#: native (spec 2026-11-19-native-app-stage9-10 §5.2 B-E1/E3): a stock node's
#: `_on_activated` (ArtificialIntelligence's empty one: 10 a ship) and a
#: ConditionalAI's condition loop (2 a ship) are no longer entered; ALLOWED
#: keeps them for a class with hooks of its own. Task B3 made the EvalFunc
#: memo verdict C (§5.2 B-memo): `_memoisable_evalfunc` (9 a ship, once per
#: (node, EvalFunc)) is a forwarder the walk never enters, so it left
#: ALLOWED and PER_SHIP. Task B5 made the BuilderAI activation C
#: (`_activate_builder` is a forwarder the walk never enters): its own
#: `gc_freeze.note_growth()` call, made by name from C, is now the walk's
#: direct callee in its place (1 a ship, as `_activate_builder` was).
PER_SHIP = {
    _SELECT: 1,
    _GROWTH: 1,
    # The C SelectTarget init's App calls (Task 17): its wrapper, four
    # broadcast registrations' event-type checks, the initial SetTarget (the
    # target group's SetEventFlag is a C method since Task 8: not entered).
    ("engine.appc.events", "TGPythonInstanceWrapper.__init__"): 1,
    ("engine.appc.events", "_validate_event_type"): 4,
    ("engine.appc.set_index", "on_target_changed"): 1,
    ("engine.appc.events", "TGEvent_Create"): 1,
    ("engine.appc.events", "TGEvent.SetEventType"): 1,
    ("engine.appc.events", "TGEvent.SetSource"): 1,
    ("engine.appc.events", "TGEvent.SetDestination"): 1,
}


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
    Returns (ships, calls, stand_in, fire_steps): calls = [(tick, key,
    first argument)] for every direct engine callee of the native walk
    judged as ours, in order; stand_in = {key: calls} for the direct engine
    callees entered under the native context "stand-in" (the SDK body's own
    calls, 5b B11); fire_steps = (all, from SETTLED), the FireScript Updates
    the C body ran natively (``ai_native.stats()["fire"]["native"]``).
    """
    from engine.appc import ai_driver, ai_native
    from engine.appc.time_slice import g_kAIManager
    from tests.helpers.motion_stage import step_motion
    import AI.Compound.FedAttack as fed
    g_kAIManager.clear()
    ai_native.reset_stats()
    ships, target = sdk_ai_world.world(target_y=TARGET_Y, n_ships=n_ships)
    for ship in ships:
        ship.SetAI(fed.CreateAI(ship, "Target"))
    # The roster's forwarder as defined at import (a patch that calls the
    # original still runs this code).
    roster = ai_driver.__dict__["tick_all_ai"].__code__
    native_context = _dauntless_host.native_context
    calls = []
    stand_in = collections.Counter()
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
        if native_context() == "stand-in":
            stand_in[(name, code.co_qualname)] += 1
            return
        first = (frame.f_locals.get(code.co_varnames[0])
                 if code.co_argcount else None)
        calls.append((tick[0], (name, code.co_qualname), first))

    everyone = ships + [target]
    settled = 0
    sys.setprofile(profile)
    try:
        for i in range(TICKS):
            tick[0] = i
            if i == SETTLED:
                settled = ai_native.stats()["fire"]["native"]
            ai_driver.tick_all_ai((i + 1) / 60.0)
            for ship in everyone:
                step_motion(ship, 1.0 / 60.0)
    finally:
        sys.setprofile(None)
    fire = ai_native.stats()["fire"]
    assert fire["python"] == 0, fire
    return ships, calls, stand_in, (fire["native"], fire["native"] - settled)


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
        # Attribute reads: the AI node fields are owned since Stage 7c Task 3
        # (only the classes that declare them answer, as the dict did).
        inst = getattr(node, "_preprocessing_instance", None)
        if inst is not None:
            instances.append(inst)
        stack.append(ai_fields.attr(node, "_contained_ai", None))
        for child in ai_fields.attr(node, "_ais", ()):
            stack.append(child[1] if isinstance(child, tuple) else child)
    return nodes, instances


def _ids(objs):
    return sorted(id(o) for o in objs)


@pytest.mark.parametrize("n_ships", [4, 8])
def test_a_stock_attack_walk_calls_only_allowed_engine_python(n_ships):
    from engine.appc.ai import BuilderAI
    import AI.Preprocessors
    ships, calls, stand_in, fire_steps = _walk(n_ships)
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
    # The scene determines these exactly: one stock FedAttack per ship.
    assert len(selects) == n_ships and len(builders) == n_ships

    # The SelectTarget init runs once per SelectTarget node, on its first
    # visit (its C gate reads the done flag the body sets): one wrapper each,
    # wrapping its instance.
    n_select_target_nodes = len(selects)
    assert direct[_SELECT] == n_select_target_nodes
    assert _ids(w.GetPyWrapper() for w in args[_SELECT]) == _ids(selects)
    assert all(getattr(i, "_dauntless_codeaiset_done", False) for i in selects)
    # Each builder activates once: built, and one refreeze note each (the
    # note takes no argument naming its tree).
    assert all(ai_fields.attr(b, "_activated") and b.GetContainedAI() is not None
               for b in builders)
    assert direct[_GROWTH] == len(builders)
    # Each row field id is resolved at most once (once per process: 0 calls
    # when an earlier test resolved them, so no exact count here); each memo
    # fill of the C FireScript Update likewise.
    fids = args[_FID]
    assert len(fids) == len(set(fids)) <= 3
    if _MEMOS_LIVE:
        for key in _MEMO_FILLS:
            assert direct[key] <= 1, (key, direct[key])

    # 5b's chain is C: the FireScript in range steps every 0.2 s through the
    # C Update (counted native; none ran the SDK's Python), with no engine
    # Python frame of its own or of its sync. What it enters is the SDK
    # body's own App / engine calls, under "stand-in": seen (the attribution
    # is not vacuous) and none of it our AI glue, which "stand-in" must
    # never hide.
    assert fire_steps == (FIRE_STEPS * n_ships, FIRE_STEPS_LATE * n_ships)
    assert stand_in, "the C FireScript Update entered no SDK-side call"
    glue = {"engine.appc.ai_driver", "engine.appc.ai_native",
            "engine.appc.ai_optimized"}
    assert not {key for key in stand_in if key[0] in glue}, stand_in

    # Exact, per ship: the scene is deterministic and every ship sees the
    # same one (the same distance to the Target), so N and 2N ships make
    # exactly N and 2N times one ship's calls: nothing in the walk's engine
    # Python grows with the roster.
    expected = collections.Counter(
        {key: count * n_ships for key, count in PER_SHIP.items()})
    observed = collections.Counter(direct)
    for key in _ONCE:
        del observed[key]
    assert observed == expected

    # The trees are settled: the walk enters no engine Python at all, though
    # every FireScript still steps (asserted above).
    late = collections.Counter(key for t, key, _a in calls if t >= SETTLED)
    if not _MEMOS_LIVE:
        for key in _MEMO_FILLS:
            del late[key]
    assert late == collections.Counter(), late
