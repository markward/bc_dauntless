"""Activation smoke for AI.PlainAI.FollowThroughWarp (the PlainAI
body, not the Compound of the same name).

SDK requires SetFollowObjectName(s). The script follows a target
through warp transitions."""
import pytest

import App
from engine.appc.ai import PlainAI_Create, ArtificialIntelligence
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem, ImpulseEngineSubsystem
from tests.helpers import ship_members


_VALID_STATUS = (
    ArtificialIntelligence.US_ACTIVE,
    ArtificialIntelligence.US_DONE,
    ArtificialIntelligence.US_DORMANT,
    ArtificialIntelligence.US_INVALID,
)


def _reset_app_state():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


@pytest.fixture(autouse=True)
def _isolate():
    _reset_app_state()
    yield
    _reset_app_state()


def test_follow_through_warp_plainai_update_returns_valid_status():
    pSet = App.SetClass_Create(); pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ours = ShipClass(); ship_members.put(ours, _hull=HullSubsystem("H"))
    ours.GetHull().SetMaxCondition(1000.0)
    ship_members.put(ours, _impulse_engine_subsystem=ImpulseEngineSubsystem("IES"))
    ours.GetImpulseEngineSubsystem().SetMaxSpeed(120.0)
    pSet.AddObjectToSet(ours, "Ours")
    target = ShipClass(); target.SetTranslateXYZ(0, 200, 0)
    ship_members.put(target, _hull=HullSubsystem("H")); target.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(target, "Target")

    plain = PlainAI_Create(ours, "TestAI")
    plain.SetScriptModule("FollowThroughWarp")
    inst = plain.GetScriptInstance()
    inst.SetFollowObjectName("Target")
    result = inst.Update()
    assert isinstance(result, int)
    assert result in _VALID_STATUS
