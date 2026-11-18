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
Both scenes agreed with the walker oracle (the live differential, before
the oracle was retired at 7c's close) on the run the controller made under
the standing consent.
"""
import gc

from tests.helpers import ai_walk_vectors as awv

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

# A stale or missing build fails the collection loudly.
assert _h is not None and hasattr(_h, "aitree_roster_count") and hasattr(
    _h, "combat_k1_next"), "stale build: rebuild build/ (cmake --build build -j)"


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
    # 6c): held by effect, the EvalFunc arguments, the conditions' own
    # SetActive (made by their ConditionalAI's _on_activated) and the node
    # states.
    assert calls["eval"] > 0 and calls["cond.SetActive"] > 0, calls
    assert calls["script.GotFocus"] > 0
    assert rec.entries["activation_skips"] > 1000, rec.entries
    assert calls["_sync_fire_script_target_subsystem"] > 0
    assert calls["_ensure_select_target_initialized"] > 0


def test_sdk_dumb_fire_trees():
    rec = awv.walk_case(_k1_scene(dumb_fire=True), 300, warm_ticks=2)
    assert rec.calls()["script.Update"] > 100


