"""#43: WarpSequence.GetDestinationSet, which FollowThroughWarp needs to
pursue a target through warp (QuickBattleAI / QuickBattleFriendlyAI build
BasicAttack with FollowTargetThroughWarp=1).

SDK AI/PlainAI/FollowThroughWarp.py:125 and :151 read it while the target
is IN TRANSIT (containing set "warp"): `if not pSet: return 0`, then the
arrival placement out of that set. Undefined, the name resolved to a truthy
_Stub (it is on BC's generated WarpSequence surface), so the follower took
the stub for the destination set. Test idea from aktrftm's patch on #43."""
import pytest

import App
from engine.appc.warp import WarpSequence


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


def test_returns_the_loaded_destination_set():
    dest = App.SetClass_Create()
    App.g_kSetManager.AddSet(dest, "Starbase12")
    seq = WarpSequence(None, "Systems.Starbase12.Starbase12", 5.0,
                       "Player Start")
    assert seq.GetDestinationSet() is dest


def test_none_while_the_destination_is_not_loaded():
    # A real falsy None, not a truthy _Stub: FollowThroughWarp tests
    # `if not pSet: return 0` and retries on its next update.
    seq = WarpSequence(None, "Systems.Vesuvi.Vesuvi4", 5.0, "Player Start")
    assert seq.GetDestinationSet() is None


def test_none_without_a_destination():
    assert WarpSequence(None, None, 5.0, None).GetDestinationSet() is None
    assert WarpSequence(None, "", 5.0, None).GetDestinationSet() is None


def test_is_a_real_method_not_the_generated_stub():
    from engine.core import app_surface
    attr = WarpSequence.__dict__.get("GetDestinationSet")
    assert attr is not None and not app_surface.is_stub(attr)
