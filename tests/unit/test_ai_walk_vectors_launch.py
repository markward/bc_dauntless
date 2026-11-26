"""The AI walk vectors of the two launch cases (native App layer Stage 7c,
spec docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10.3 step 3): the k1 game-loop fight's real AI trees, and the SDK dumb-fire
trees. LAUNCH-TIER: each boots the k1 fight headless, so this file runs only
where a launch is consented (it is on the launch list).

Recorded by the controller (``tools/record_ai_walk_vectors.py --write
--launch``); checked here natively against
``tests/fixtures/ai_walk_vectors/test_ai_walk_vectors_launch/``. Stored as
PER-TICK DIGESTS (Mark 2026-11-18; ``ai_walk_vectors.DIGEST_GROUPS``): one
sha256 per tick of the canonical record a full vector holds, so a mismatch
names the first differing tick and shows the run's record of it in full.
Each tick's log is hashed with the fixed R1 filter applied first
(``ai_walk_vectors.tick_digest`` / ``FILTERED_NAMES``; Stage 9+10
controller ruling, 2026-11-19): the same filter ``check`` applies to the
full vectors, in the recorder and here alike. Both scenes agreed with the walker oracle (the live differential, before
the oracle was retired at 7c's close) on the run the controller made under
the standing consent.
"""
import gc
import sys

import pytest

from tests.helpers import ai_walk_vectors as awv
from tests.unit.test_ai_walk_vectors import _condition_edges
from tests.helpers import ai_fields

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# A stale or missing build fails the collection loudly.
assert _h is not None and hasattr(_h, "aitree_roster_count") and hasattr(
    _h, "combat_k1_next"), "stale build: rebuild build/ (cmake --build build -j)"


def _release_inherited_incoming_torps():
    """Release every ConditionIncomingTorpsInternal an earlier test left in
    the SDK's module-level ``g_dInternalInstances``, the way BC deleting
    their ConditionScripts would: each code condition drops its SDK
    wrapper, whose own ``__del__`` (RemoveReference) takes its key out of
    the table. Raises if a key survives (a wrapper held somewhere else).

    WHY. The vectors were recorded with this file alone in a fresh process
    (tools/record_ai_walk_vectors.py --launch), where the table starts
    empty. A key the table already holds when the k1 fight builds is reused
    instead of built (SDK-forced: ConditionIncomingTorps.GetInternalInstance),
    so the run allocates fewer object ids and its condition offsets shift
    from tick 0 (not a base the canonicaliser can offset: the shift is in
    the middle of the run). A key normally goes when its fight's world is
    deleted (the next load's world delete tears the AI trees down,
    engine.appc.ai_teardown), so a lone earlier fight leaves nothing. It
    survives when a test drops that world without deleting it
    (``App.g_kSetManager._sets.clear()``; e.g. tests/integration/
    test_science_scan_unknown_labels.py's fixture after
    test_presentation_rng_falsifier.py's fight): the ships are gone from
    every set, no delete ever tears their trees down, and the table roots
    the Internal -> code condition -> SDK wrapper cycle for the rest of the
    process."""
    mod = sys.modules.get("Conditions.ConditionIncomingTorps")
    table = getattr(mod, "g_dInternalInstances", None)
    if not table:
        return
    _drop_wrappers(table)       # its locals (the wrappers) die at return
    gc.collect()
    assert not table, ("ConditionIncomingTorps internals an earlier test "
                       "left could not be released: %r" % sorted(table, key=repr))


def _drop_wrappers(table):
    from engine.appc import ai_teardown
    owners = []
    for _refs, internal in list(table.values()):
        owners.append(internal)
        for cond in list(internal.lCodeConditions):
            # `_instance` is owned (Stage 9+10 Task A2): the attribute.
            inst = getattr(cond, "_instance", None)
            if inst is not None:
                owners.append(inst)
                ai_fields.set(cond, "_instance", None)
    # Their event handlers and processes stop first (as release_tree's).
    ai_teardown.silence(owners)


@pytest.fixture(scope="module", autouse=True)
def _no_inherited_incoming_torps():
    """The file starts from the table its vectors were recorded with (an
    empty one; see _release_inherited_incoming_torps). Module scope: the
    dumb-fire case's vector was recorded after the k1 case in the same
    process, so what the k1 case leaves is kept."""
    _release_inherited_incoming_torps()
    yield


def _k1_scene(dumb_fire=False):
    def build(mp):
        from engine import host_loop
        from engine.appc import sensor_contacts
        from engine.appc.ship_iter import iter_ships
        from engine.core.loop import TICK_DELTA
        from tests.helpers import k1_fight as k1d
        import App
        if dumb_fire:
            from engine.dev_missions import combat_stress
            mp.setattr(combat_stress, "_AI_DIFFICULTY", 0.0)
        gc.collect()
        scene, loop = k1d._loop_setup(mp, k1d.ON)

        def step(i):
            loop.tick()
            ships = list(iter_ships())
            with host_loop._combat_effect_scope():
                host_loop._advance_weapons(ships, TICK_DELTA)
                host_loop._advance_combat(ships, TICK_DELTA,
                                          player=scene.player,
                                          push_render_data=False)
            host_loop._combat_tick_boundary()
            sensor_contacts.tick(scene.player,
                                 App.g_kUtopiaModule.GetGameTime())
        return awv.Scene(lambda: list(iter_ships()), step)
    return build



# The dumb-fire vector was recorded after this case in the same process,
# reading the world it leaves (tests/conftest.py THE SETS A TEST MADE).
@pytest.mark.leaves_sets
def test_k1_gameloop_ai_trees():
    # The warm-up runs the whole fight (as test_ai_sdk_scripts_vectors
    # does): each run's load deletes the world before it (tests/helpers/
    # fresh_world.py), but the SDK's module-level Conditions/
    # ConditionIncomingTorps g_dInternalInstances keeps the entries of AI
    # trees a ship lost without a teardown (ShipClass.ClearAI / SetAI
    # deactivate the old tree, they do not tear it down; Friend-3 and
    # Enemy-3 are cleared in every run of this fight), so a run starts with
    # the keys every earlier full fight left. After a 2-tick warm-up a run
    # built an internal instance (one more object id) where a run after a
    # full fight reuses the one it left.
    rec = awv.walk_case(_k1_scene(), 600, warm_ticks=600)
    calls = rec.calls()
    assert calls["script.Update"] > 100, calls
    # Condition reads and node activation edges are native (Stage 5a Task
    # 6c): held by effect, the EvalFunc arguments and the node states. The
    # conditions' own SetActive (made by their ConditionalAI's
    # _on_activated) is native too since Stage 9+10 Task B1, so its lines
    # are filtered (awv.FILTERED_NAMES); the edges are read from the
    # per-tick snapshots instead, as test_ai_walk_vectors.py does.
    assert calls["eval"] > 0, calls
    assert _condition_edges(rec)["on"] > 0, _condition_edges(rec)
    assert calls["script.GotFocus"] > 0
    assert rec.entries["activation_skips"] > 1000, rec.entries
    assert calls["_sync_fire_script_target_subsystem"] > 0
    assert calls["_ensure_select_target_initialized"] > 0


def test_sdk_dumb_fire_trees():
    rec = awv.walk_case(_k1_scene(dumb_fire=True), 300, warm_ticks=2)
    assert rec.calls()["script.Update"] > 100


