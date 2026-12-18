"""Stage 3c, Task 1 (spec 2026-11-14-native-app-stage3c-motion): pin today's
stock counters, so the later tasks (native motion/torpedo/AI-due/articulation
ownership) cannot regress them.

`assert_stock_counters` is the one place that names today's counters; later
tasks rename keys inside it as they add counters (motion_refusals,
articulation_refusals, ai_roster_refusals; Stage 3e Task 6 deleted
motion_python_rows and articulation_python_ticks, whose row-less cases are
refusals now, and added the collision, damage and render-feed refusals).
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import native_combat as nc
from engine.appc import native_motion, native_subsystems
from tests.helpers import bc_assets, golden_fight

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native K1 bindings not built")


def assert_stock_counters(motion: dict, combat: dict) -> None:
    """A stock scene hands nothing to Python and refuses nothing."""
    stage = native_subsystems.counts()
    assert "articulation_python_ticks" not in stage, stage
    assert native_subsystems.articulation_refusals() == {
        "rig": 0, "state": 0, "math": 0, "no_row": 0}
    assert "motion_python_rows" not in motion, motion
    assert motion["motion_refusals"]["no_row"] == 0, motion
    assert motion["motion_refusals"]["dropped_ref"] == 0, motion
    assert not any(motion["motion_refusals"].values()), motion
    from engine.appc import ai_driver
    assert ai_driver.roster_refusals() == {"no_row": 0}, \
        ai_driver.roster_refusals()
    k3 = {k: n for k, n in (combat["k3_refusals"] or {}).items() if n}
    assert not k3, combat["k3_refusals"]
    # Stage 3e Task 6 (pinned before its deletions): no collision frame in
    # Python, no render-feed ship on the Python path.
    from engine.appc import native_collisions, native_render_feed
    assert native_collisions.counts()["python_frames"] == 0, \
        native_collisions.counts()
    feed = native_render_feed.counts()
    assert not any(c["python_ships"] for c in feed.values()), feed
    # Stage 3e Task 6's refusals, every key at 0.
    assert native_collisions.refusals() == {"no_row": 0}
    assert nc.damage_refusals() == {"no_row": 0}
    assert native_render_feed.refusals() == {
        item: {"no_row": 0, "dropped_ref": 0}
        for item in ("cloak", "running_lights", "ships", "glow",
                     "emitters")}   # render_roster.cc kItemNames


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()


def test_motion_fight_hands_nothing_to_python():
    golden_fight.run_scene("motion_branches", "native")
    motion = native_motion.counts()
    assert motion["native_calls"] > 0, motion
    assert_stock_counters(motion, nc.counts())


def test_k3_fight_refuses_nothing():
    golden_fight.run_scene("k1_ops_tpf1", "native")
    combat = nc.counts()
    assert combat["k3_runs"] > 0, combat
    assert_stock_counters(native_motion.counts(), combat)


def test_posed_fight_counts():
    golden_fight.run_scene("posed_fight", "native")
    assert_stock_counters(native_motion.counts(), nc.counts())
    # Since Task 12 "articulation" counts the ships the NATIVE step ran for
    # (a rigged ship, each stage): both Birds of Prey every tick of the
    # fight. Before, it counted Python tick_ship calls: 1328 = those 1320
    # plus each rigless ship's first tick (8), which no longer exists.
    assert native_subsystems.counts()["articulation"] == 1320, \
        native_subsystems.counts()


def test_host_frames_collide_natively():
    """Stage 3e Task 6's pin: real host frames run the collision stage
    every frame (the scenes above never reach it), all natively. (The
    render feed's 64-ship lockstep pin was retired with its oracle at
    native App layer Stage 11+12 Task D1; its contract is R1,
    tests/unit/test_render_half_vectors.py.)"""
    from engine.appc import native_collisions
    golden_fight.run_scene("host_frames_tpf1", "native")
    assert native_collisions.counts()["native_frames"] > 0, \
        native_collisions.counts()
    assert_stock_counters(native_motion.counts(), nc.counts())
