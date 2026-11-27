"""Activation smoke for AI.PlainAI.MoveToObjectSide.

SDK requires SetObjectSide(v: TGPoint3) + SetObjectName(s)."""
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


def test_move_to_object_side_update_returns_valid_status():
    pSet = App.SetClass_Create(); pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ours = ShipClass(); ship_members.put(ours, _hull=HullSubsystem("H"))
    ours.GetHull().SetMaxCondition(1000.0)
    ship_members.put(ours, _impulse_engine_subsystem=ImpulseEngineSubsystem("IES"))
    ours.GetImpulseEngineSubsystem().SetMaxSpeed(120.0)
    pSet.AddObjectToSet(ours, "Ours")
    obj = ShipClass(); obj.SetTranslateXYZ(0, 100, 0)
    ship_members.put(obj, _hull=HullSubsystem("H")); obj.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(obj, "Object")

    plain = PlainAI_Create(ours, "TestAI")
    plain.SetScriptModule("MoveToObjectSide")
    inst = plain.GetScriptInstance()
    side = App.TGPoint3(); side.SetXYZ(1.0, 0.0, 0.0)
    inst.SetObjectSide(side)
    inst.SetObjectName("Object")
    result = inst.Update()
    assert isinstance(result, int)
    assert result in _VALID_STATUS
