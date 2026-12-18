"""Every SDK AI script that has a smoke test, walked natively and held to
its recorded vector (phase 6 AI part 4, Task 6; native App layer Stage 7c,
spec docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10).

Each case builds the script's tree on a ship in a small scene (the ship
carries the subsystems the smoke tests give it: hull, impulse engine, sensors,
shields, phasers, torpedoes, warp engine; a second ship and a waypoint are the
targets; ``tests.helpers.sdk_ai_world``) and runs
``tests.helpers.ai_walk_vectors.walk_case`` for 120 ticks: the call log into
Python and the state of every node must equal, tick for tick, the vector
recorded while the frozen Python walker (the walker oracle, retired at 7c's
close) agreed with the native walk
(``tests/fixtures/ai_walk_vectors/test_ai_sdk_scripts_vectors/``). The step
also advances the ships' motion, as the smokes that run several ticks do, so
the scripts see a changing scene.

PlainAI scripts are the root node of the ship (a PlainAI is walkable on its
own); compound scripts are built through their own ``CreateAI``. Covered
scripts are the ones with a smoke file under ``tests/integration``. Not
covered, on purpose: ``test_m3gameflow_combat_smoke`` (a whole tutorial
mission; the golden fights run real trees), ``test_bindings_smoke`` /
``test_embedded_sdk_smoke`` / the hull-hit smokes (no AI tree), and
``ai_intercept`` / ``ai_stay`` / ``ai_goforward`` / ``ai_turn_to_orientation``
(run through ``GameLoop`` rather than a walker scene; their scripts Intercept,
Stay, GoForward and TurnToOrientation are cases here).
"""
import pytest

import App

from tests.helpers import ai_walk_vectors as awv
from tests.helpers import sdk_ai_world
# The 33 cases live in the helper since Stage 5c Task 9 (the exit pin,
# tests/unit/test_ai_walk_nothing_due_no_python.py, walks them too).
from tests.helpers.sdk_ai_world import CASES, compound as _compound
from tests.helpers import ai_fields

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# A stale or missing build fails the collection loudly: a module-level skip
# would silently turn the whole SDK walk check off.
assert _h is not None and hasattr(_h, "aitree_roster_count"), (
    "stale build: rebuild build/ (cmake --build build -j)")

TICKS = 120
#: Awake scenes run longer: scripts poll every 0.5-5 s, and the change under
#: test lands midway.
AWAKE_TICKS = 360


@pytest.fixture(autouse=True)
def _game_and_sets():
    from engine.core.game import Game, Episode, Mission, _set_current_game
    mission = Mission()
    # RECORDED: CallDamageAI's tree stores this name (sMissionModuleName),
    # so it is in that case's vector. The literal is this file's name before
    # Stage 7c Task 4 renamed it: keep it, or the vector moves (Stage 7c
    # Task 1 review m4). Mission.SetScript only stores the name.
    mission.SetScript("tests.unit.test_ai_sdk_scripts_differential")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    App.g_kSetManager._sets.clear()
    yield
    # The last side's world is finalised here, while the conditions' shared
    # instances are still registered (and before the per-test reset).
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


def _scene(build_tree, target_y=400.0, torpedo=False, actions=None,
           timed=False):
    """`actions[i](ours)` runs before tick i's walk. `timed`: the AI time-slice
    scheduler also runs each tick (conditions that poll on a
    PythonMethodProcess, e.g. incoming torpedoes) and the combat tick
    boundary delivers held effects (subsystem watcher events)."""
    actions = actions or {}

    def scene(mp):
        from tests.helpers.motion_stage import step_motion
        sdk_ai_world.retire_previous_side()
        from engine.appc.time_slice import g_kAIManager
        g_kAIManager.clear()
        (ours,), target = sdk_ai_world.world(target_y, torpedo)
        ours.SetAI(build_tree(ours, target))
        ships = [ours, target]

        def step(i):
            from engine.appc import ai_driver
            if i in actions:
                actions[i](ours)
            if timed:
                from engine.appc.planet import evaluate_proximity_checks
                evaluate_proximity_checks()
                g_kAIManager.tick((i + 1) / 60.0, (i + 1) / 60.0)
            ai_driver.tick_all_ai((i + 1) / 60.0)
            for s in ships:
                step_motion(s, 1.0 / 60.0)
            if timed:
                # Held effects (subsystem watcher events) land at the tick
                # boundary.
                from engine import host_loop
                host_loop._combat_tick_boundary()
        return awv.synthetic_scene(mp, [ours], step)
    return scene


@pytest.mark.parametrize("name", sorted(CASES))
def test_sdk_script_walks_identically(name):
    rec = awv.walk_case(_scene(CASES[name]), TICKS, warm_ticks=TICKS)
    # The scene must have walked something: the root was visited natively.
    assert rec.calls(), "%s: no Python call was ever logged" % name


# -- awake scenes: the trees actually working ---------------------------------

def _blind(ours):
    ours.GetSensorSubsystem().SetCondition(10.0)


def _repair_sensors(ours):
    ours.GetSensorSubsystem().SetCondition(100.0)


def _cripple(ours):
    ours.GetHull().SetCondition(50.0)


def _repair_hull(ours):
    ours.GetHull().SetCondition(1000.0)


def _move_target(y):
    def act(ours):
        App.ObjectClass_GetObject(None, "Target").SetTranslateXYZ(0, y, 0)
    return act


def _torp_out(ours):
    """The inbound torpedo is gone."""
    from engine.appc import projectiles
    projectiles.expire(projectiles._active[0])      # posts the exit event


def _torp_in(ours):
    """... and another one comes in."""
    sdk_ai_world.launch_torpedo(ours.GetContainingSet(), announce=True)


def _set_flag(node_name, value):
    """Set the status of the first condition of the ConditionalAI `node_name`
    in Ours' tree (the SDK's flag conditions are plain statuses)."""
    def act(ours):
        from engine.appc.ai import ArtificialIntelligence
        todo = [ours.GetAI()]
        while todo:
            n = todo.pop()
            if n.GetName() == node_name:
                ai_fields.attr(n, "_conditions")[0].SetStatus(value)
                return
            todo.extend(ai_fields.attr(n, "_ais", []) and [
                c[1] if isinstance(c, tuple) else c for c in ai_fields.attr(n, "_ais")])
            if ai_fields.attr(n, "_contained_ai", None) is not None:
                todo.append(ai_fields.attr(n, "_contained_ai"))
        raise AssertionError("no node " + node_name)
    return act


def _both(*acts):
    def act(ours):
        for a in acts:
            a(ours)
    return act


#: name -> (builder, scene kwargs). Each scene changes something at tick 120,
#: 200 and 280 so the tree switches on and then off again.
def _awake_cases():
    return {
        "FedAttack": (CASES["compound/FedAttack"], dict(
            target_y=30.0, torpedo=True, timed=True,
            actions={120: _both(_move_target(900.0), _torp_out),
                     200: _both(_move_target(30.0), _torp_in),
                     280: _move_target(900.0)})),
        "NonFedAttack": (CASES["compound/NonFedAttack"], dict(
            target_y=30.0, torpedo=True, timed=True,
            actions={120: _both(_move_target(900.0), _torp_out),
                     200: _both(_move_target(30.0), _torp_in),
                     280: _move_target(900.0)})),
        "SweepPhasers": (CASES["parts/SweepPhasers"], dict(
            target_y=30.0, timed=True,
            actions={120: _set_flag("UseSideArcs", 1),
                     200: _set_flag("UseSideArcs", 0),
                     280: _set_flag("UseSideArcs", 1)})),
        "EvadeTorps": (_compound("AI.Compound.Parts.EvadeTorps", None,
                                 {"AvoidTorps": 1}), dict(
            target_y=30.0, torpedo=True, timed=True,
            actions={120: _torp_out, 200: _torp_in, 280: _torp_out})),
        "WarpBeforeDeath": (_compound("AI.Compound.Parts.WarpBeforeDeath",
                                      {"WarpOutBeforeDying": 1}), dict(
            timed=True, actions={120: _cripple, 200: _repair_hull,
                                 280: _cripple})),
        "NoSensorsEvasive": (CASES["parts/NoSensorsEvasive"], dict(
            timed=True, actions={120: _blind, 200: _repair_sensors,
                                 280: _blind})),
    }


def _tree_movement(rec):
    """What the recorded run shows the tree doing, from the call log and the
    per-tick node state:

    * ``updates``: script Updates;
    * ``edges`` / ``deactivations``: real changes of a node's
      ``_is_active_in_tree`` after tick 0 (the first walk's activation), False
      to True and True to False respectively (SetActive / SetInactive are also
      called on every walk, so call counts say nothing);
    * ``verdicts``: distinct EvalFunc results;
    * ``switched``: nodes whose picked child changed: ``_current_child`` (a
      RandomAI's pick; priority lists have none) or ``_current_index`` (a
      SequenceAI's step) took two or more values over the run, None and a
      node counted as different values (the snapshot does record the field:
      a measure that skipped None saw a RandomAI's pick-and-finish as one
      value and so read as dead);
    * ``focus_moves``: ticks where the set of focused nodes changed."""
    updates = sum(1 for log, _s in rec.ticks for e in log
                  if e[0] == "call" and e[1] == "script.Update")
    verdicts = {e[3] for e in rec.log() if e[0] == "ret" and e[1] == "eval"}
    edges = deactivations = focus_moves = 0
    children = {}
    prev_active = {}
    prev_focus = None
    for t, (_log, snap) in enumerate(rec.ticks):
        focus = set()
        for sname, ship in snap["ships"].items():
            for nid, st in ship["nodes"].items():
                key = (sname, nid)
                act = st["_is_active_in_tree"]
                if t >= 1 and key in prev_active and prev_active[key] != act:
                    edges += 1
                    deactivations += not act
                prev_active[key] = act
                for field in ("_current_child", "_current_index"):
                    if st[field] != awv._ABSENT:
                        children.setdefault((key, field), set()).add(
                            st[field])
                if st["_has_focus"] is True or st["_has_focus"] == 1:
                    focus.add(key)
        if t >= 1 and prev_focus is not None and focus != prev_focus:
            focus_moves += 1
        prev_focus = focus
    return {"updates": updates, "edges": edges,
            "deactivations": deactivations, "verdicts": len(verdicts),
            "switched": sorted(n for n, c in children.items() if len(c) >= 2),
            "focus_moves": focus_moves}


@pytest.mark.parametrize("name", sorted(_awake_cases()))
def test_awake_scene_walks_identically(name):
    build, kw = _awake_cases()[name]
    rec = awv.walk_case(_scene(build, **kw), AWAKE_TICKS,
                        warm_ticks=AWAKE_TICKS)
    awake = _tree_movement(rec)
    # The same tree in the static scene (400 GU target, nothing happening),
    # for the same number of ticks (a plain native run, no vector; it ran on
    # the oracle until the oracle was retired, Stage 7c Task 4).
    static = _tree_movement(awv.run_scene(_scene(build), AWAKE_TICKS))
    detail = (name, awake, static)
    if name == "SweepPhasers":
        # PhaserSweep polls every 0.3 s whenever it has focus, in the static
        # scene too, so its Update count cannot rise; the switch between the
        # side-arc and plain sweep is what this scene adds.
        assert awake["updates"] >= static["updates"], detail
    else:
        assert awake["updates"] >= max(2 * static["updates"],
                                       static["updates"] + 3), detail
    assert awake["edges"] >= 1, detail
    assert awake["deactivations"] >= 1, detail
    assert awake["verdicts"] >= 2 or awake["switched"], detail
    assert awake["focus_moves"] >= 2, detail      # focus moved between nodes


# -- guard: every AI module a smoke test touches has a case ------------------

#: Smoke-file modules with no case, and why.
EXCLUDED_MODULES = {
    "AI.Compound.BasicAttack": "dispatcher; routes to FedAttack/NonFedAttack",
}


def test_every_smoked_ai_module_has_a_case():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    smoked = set()
    for d in ("integration", "host", "unit"):
        for f in (root / d).glob("*smoke*.py"):
            txt = f.read_text()
            smoked.update(re.findall(
                r"import (AI\.(?:PlainAI|Compound)[\w.]*)", txt))
            smoked.update("AI.PlainAI." + m for m in re.findall(
                r'(?:plain|pai)\.SetScriptModule\("(\w+)"\)', txt))
    assert len(smoked) >= 25, sorted(smoked)      # the scan found the smokes
    covered = set()
    for key, build in CASES.items():
        kind, mod = key.split("/")
        covered.add({"plain": "AI.PlainAI.", "compound": "AI.Compound.",
                     "parts": "AI.Compound.Parts."}[kind] + mod)
    missing = {m for m in smoked if m not in covered
               and m not in EXCLUDED_MODULES}
    assert not missing, "smoked AI modules without a CASES entry: %s" % sorted(
        missing)
