"""A combat_stress scene leaves no AI alive once the test that ran it is
over and the next mission loads (native App layer Stage 4c fixes, spec
docs/superpowers/specs/2026-11-15-native-app-stage4c-fixes-design.md §3).

The one-process regression for the 4a order failure:
test_stage4a_getter_differential's motion_branches scene found a live
engine.appc.ai node whenever test_native_motion_driver (this scene: its
test_audit_clean_with_native_motion) or test_native_k3_differential ran
first in the same process. Two things held the old QuickBattleRegion set,
and through it its ships and their AI trees:

- placement._waypoint_registry ("Player Start"): test-only. The per-test
  reset leaves it; the next mission load clears it (reset_sdk_globals, run
  by the 4a scene's own combat_stress load and by every mission swap).
- projectiles._groups, the incoming-torpedo scan's set table: the scene's
  last torpedoes left while the scan was dirty, and only an incoming-
  torpedo query rebuilt it -- none came (the motion scene has no AI), so it
  kept the set for good. A game holder: it outlived a mission swap too
  (tests/unit/test_torpedoes_dropped_on_mission_swap.py).
"""
import gc
import random
import weakref

import pytest

import App

from engine import host_loop
from engine.appc import ai
from engine.appc import native_combat as nc
from engine.core.game import _set_current_game
from tests import conftest


def _live_ai():
    return [weakref.ref(o) for o in gc.get_objects()
            if isinstance(o, ai.ArtificialIntelligence)]


def _combat_stress(tmp_path):
    """test_native_motion_driver.test_audit_clean_with_native_motion's
    scene (tests/unit/test_native_motion_driver.py:680, copied: keep in
    step): 120 GameLoop ticks of an 8-ship combat_stress, then that test's
    own teardown (its `_clean` fixture and its monkeypatch's undo)."""
    from tests.helpers import headless_mission
    from engine.core import step_memo
    from engine.core.loop import GameLoop
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
        mp.setenv("DAUNTLESS_NATIVE_AUDIT", "1")
        mp.setenv("DAUNTLESS_COMBAT_SHIPS", "8")
        nc.reset()
        App.g_kTimerManager._time = 0.0
        random.seed(0)
        headless_mission.load("engine.dev_missions.combat_stress")
        host_loop._reset_sensor_state()
        step_memo.forget()
        loop = GameLoop()
        for _ in range(120):
            loop.tick()
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


def test_a_combat_stress_scene_leaves_no_ai_for_the_next_test(tmp_path):
    from tests.helpers import bc_assets
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    gc.collect()
    # Held, not just their id()s: one that died could hand its id to a
    # leaked scene AI and hide it.
    earlier = [r() for r in _live_ai() if r() is not None]
    before = {id(o) for o in earlier}
    _combat_stress(tmp_path)
    assert len(_live_ai()) > len(before)
    # Between the two tests: the per-test reset at this test's teardown
    # and the next one's setup (tests/conftest.py), the 4a fixture's
    # nc.reset(), golden_fight.run_scene's collection, then the next
    # mission load's reset_sdk_globals (motion_branches loads combat_stress).
    conftest._reset_leakable_engine_globals()
    conftest._reset_leakable_engine_globals()
    nc.reset()
    gc.collect()
    host_loop.reset_sdk_globals()
    gc.collect()
    left = [r() for r in _live_ai()
            if r() is not None and id(r()) not in before]
    assert left == [], (len(left), sorted({type(o).__qualname__ for o in left}))
