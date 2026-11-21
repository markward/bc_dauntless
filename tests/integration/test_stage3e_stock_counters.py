"""Stage 3e, Task 9 (spec 2026-11-14-native-app-stage3e-close §9): every
3e refusal counter reads 0 on the stock scenes.

Reuses the 3c/3d scenes and their counter assertion (motion, articulation,
AI roster, collision frames and refusals, damage refusals, render-feed
refusals) and adds the keys 3e introduced that those do not name:
collision_state keyless writes, the K0/K2/K4 refusal tables, the step
scan's exclusions, can_detect's skipped members, the K2 drained presents
and K3 view-offset skips, the owned-ref mismatch counter, and the final
fix wave's by_design damage calls and collected-object skips.

The render feed's own stock pin was the 64-ship lockstep of
tests/integration/test_native_render_feed_differential.py (no golden scene
reaches the feed), retired with its oracle at native App layer Stage 11+12
Task D1; its contract is R1 (tests/unit/test_render_half_vectors.py), and its
stock pin is tests/unit/test_render_items_stock_native.py (the native items
run, zero Python bodies, on the stock scenes).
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
    # Whole tables: nothing is refused, excluded, skipped or handed back on
    # a stock scene. Every K2 reason is a refusal (k2_beams.h REFUSALS:
    # the beam step, bank or pulse not run), none a legitimate stop, and
    # every one reads 0 on these scenes (final fix wave: the whole table,
    # gate / other / aim_point / shields_block / bubble included), as do
    # the step scan's exclusions (is_dead and set included) and
    # can_detect's skipped members.
    for table in ("k0_refusals", "k4_refusals", "k1_no_fire",
                  "k2_refusals", "scan_excluded", "sensor_skipped_members"):
        assert c[table] and not any(c[table].values()), (table, c[table])
    # The drained presents skipped as gone and the K3 driver's scan sets
    # with no view offset.
    assert c["k2_present_gone"] == 0, c["k2_present_gone"]
    assert c["k3_view_offset_skips"] == 0, c["k3_view_offset_skips"]
    assert c["owned_refs"]["ref_list_mismatch"] == 0, c["owned_refs"]
    # The fire path's hand-backs to Python (Stage 5b, spec B13: the
    # start-firing prescan, the K1 session's target-list read, TargetVisible
    # and subsystems_hidden): none on a stock scene. (hidden_belt_fill, a
    # cache fill and not a fallback, is in combat_field_counts, not here.)
    assert c["fire_fallbacks"] and not any(c["fire_fallbacks"].values()), \
        c["fire_fallbacks"]
    # ROW-LESS BY DESIGN (final review I1): a hit on a Torpedo or a
    # DebrisChunk runs its Python body, counted `by_design`. 0 on these
    # scenes because none of them severs a part, so no DebrisChunk exists
    # (probed: debris_chunk.spawn is never called in any of SCENES); a stock
    # fight that severs one counts its chunk collisions here.
    assert nc.damage_python_calls()["by_design"] == 0
    # A hand-off lost to a collected object (final fix wave): none.
    assert native_motion.counts()["collected_skips"] == 0
