"""Stage 3e, Task 9 (spec 2026-11-14-native-app-stage3e-close §9): every
3e refusal counter reads 0 on the stock scenes.

Reuses the 3c/3d scenes and their counter assertion (motion, articulation,
AI roster, collision frames and refusals, damage refusals, render-feed
refusals) and adds the keys 3e introduced that those do not name:
collision_state keyless writes, the K0/K2/K4 row-less reasons, the step scan's
row-less exclusions and the owned-ref mismatch counter.

The render feed's own stock pin is the 64-ship lockstep in
tests/integration/test_native_render_feed_differential.py (no golden scene
reaches the feed).
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import collision_state, native_combat as nc
from engine.appc import native_motion
from tests.helpers import golden_fight
from tests.integration.test_stage3c_stock_counters import (  # noqa: F401
    _hermetic, assert_stock_counters)

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native K1 bindings not built")

SCENES = ("motion_branches", "k1_ops_tpf1", "posed_fight",
          "host_frames_tpf1")


@pytest.mark.parametrize("scene", SCENES)
def test_stock_scene_refuses_nothing(scene):
    golden_fight.run_scene(scene, "native")
    assert_stock_counters(native_motion.counts(), nc.counts())
    assert collision_state.refusals() == {"keyless": 0}
    c = nc.counts()
    # Whole tables: nothing is refused or handed back on a stock scene.
    for table in ("k0_refusals", "k4_refusals", "k1_no_fire"):
        assert not any(c[table].values()), (table, c[table])
    # K2's row/handle reasons (its other keys count legitimate stops).
    for key in ("unslotted_ship", "not_ship_class", "part_stale",
                "stale_row", "stub_or_unplaced", "can_detect",
                "blocker", "resolve_hit"):
        assert c["k2_refusals"][key] == 0, c["k2_refusals"]
    for key in ("no_row", "stale", "not_ship", "duplicate"):
        assert c["scan_excluded"][key] == 0, c["scan_excluded"]
    assert c["owned_refs"]["ref_list_mismatch"] == 0, c["owned_refs"]
    # ROW-LESS BY DESIGN (final review I1): a hit on a Torpedo or a
    # DebrisChunk runs its Python body, counted `by_design`. 0 on these
    # scenes because none of them severs a part, so no DebrisChunk exists
    # (probed: debris_chunk.spawn is never called in any of SCENES); a stock
    # fight that severs one counts its chunk collisions here.
    assert nc.damage_python_calls()["by_design"] == 0
    # A hand-off lost to a collected object (final fix wave): none.
    assert native_motion.counts()["collected_skips"] == 0
