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
    # assert_stock_counters), not a Python body. (`reentrant` left with C
    # runtime phase 2 Task 9; `class` and `by_design` with Task 12, which
    # deleted combat._apply_hit: every hit target is native.)
    assert set(calls) == {"unrepresentable", "off_main"}
    assert not any(calls.values()), calls
    assert_stock_counters(native_motion.counts(), nc.counts())
