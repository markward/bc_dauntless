"""Mirror inputs the native collision step needs: the warp state and the
set-frame table. Each C++ twin must agree with the Python it replaces."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import itertools

import pytest
from tests.helpers import sub_members as _sm

import App
from engine.appc import warp_state
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem
from engine.systems import frames
from tests.helpers.mapped_regions import load_region

import _dauntless_host as _h


def setup_function(_):
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()


def teardown_function(_):
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()


def _handle(obj):
    return handle_of(obj)


def test_is_warping_matches_python():
    ship = ShipClass()
    ship.SetName("w")
    sub = WarpEngineSubsystem("Warp Engines")
    ship.SetWarpEngineSubsystem(sub)
    h = _handle(ship)
    for state in range(8):
        _sm.put(sub, _warp_state=state)
        assert _h.combat_test_coll_is_warping(h) is warp_state.is_ship_warping(ship)
        assert _h.combat_test_coll_is_warping(h) is (state != 0)


def test_is_warping_without_warp_engine_or_for_a_planet():
    ship = ShipClass()
    assert _h.combat_test_coll_is_warping(_handle(ship)) is False
    from engine.appc.planet import Planet
    p = Planet()
    assert warp_state.is_ship_warping(p) is False
    assert _h.combat_test_coll_is_warping(_handle(p)) is False


def test_offset_matches_frames():
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    other = load_region("XiEntrades", "XiEntrades1")
    plain = SetClass_Create()
    App.g_kSetManager.AddSet(plain, "QuickBattle")
    all_sets = [ona1, ona2, other, plain]
    # The step's table comes from the Set rows' frames (Stage 11+12 Task
    # A3): the same answers as frames.offset_between, every pair.
    for a, b in itertools.product(all_sets, repeat=2):
        want = frames.offset_between(a, b)
        got = _h.combat_test_coll_offset(_handle(a), _handle(b))
        assert got == want, (a.GetName(), b.GetName())
    assert _h.combat_test_coll_offset(-1, _handle(ona1)) is None
    assert _h.combat_test_coll_offset(_handle(ona1), -1) is None
