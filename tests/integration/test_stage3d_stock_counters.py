"""Stage 3d, Task 6 (spec 2026-11-14-native-app-stage3d-conditions): the stock
scenes take no Python damage path and refuse nothing.

Reuses the 3c test's counter assertion and scenes."""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import native_combat as nc
from engine.appc import native_motion
from tests.helpers import golden_fight
from tests.integration.test_stage3c_stock_counters import (  # noqa: F401
    _hermetic, assert_stock_counters)

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native K1 bindings not built")

SCENES = ("motion_branches", "k1_ops_tpf1", "posed_fight")


@pytest.mark.parametrize("scene", SCENES)
def test_stock_scenes_take_no_python_damage_path(scene):
    golden_fight.run_scene(scene, "native")
    calls = nc.damage_python_calls()
    # Stage 3e Task 6: no_row is a refusal now (damage_refusals, pinned in
    # assert_stock_counters), not a Python body. `by_design` (a hit on a
    # Torpedo or a DebrisChunk, Stage 3e final review I1) reads 0 here only
    # because no scene severs a part (no chunk); in real play it does not.
    # (`reentrant` left with C runtime phase 2 Task 9: a condition write
    # made inside a native hit has no Python body to fall back to.)
    assert set(calls) == {"class", "unrepresentable", "off_main",
                          "by_design"}
    assert not any(calls.values()), calls
    assert_stock_counters(native_motion.counts(), nc.counts())
