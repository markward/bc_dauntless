"""Activation smoke for AI.PlainAI.RunAction.

SDK requires SetAction(pAction) — a TGAction object. The script stores
its object ID and looks it up in Update() via TGObject_GetTGObjectPtr.
A TGNullAction is a side-effect-free, immediately-completing action,
perfect for proving Update returns a US_* status."""
import pytest

import App
from engine.appc.ai import PlainAI_Create, ArtificialIntelligence
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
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


def test_run_action_update_returns_valid_status():
    pSet = App.SetClass_Create(); pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ours = ShipClass(); ship_members.put(ours, _hull=HullSubsystem("H"))
    ours.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(ours, "Ours")

    plain = PlainAI_Create(ours, "TestAI")
    plain.SetScriptModule("RunAction")
    inst = plain.GetScriptInstance()
    inst.SetAction(App.TGAction_CreateNull())
    result = inst.Update()
    assert isinstance(result, int)
    assert result in _VALID_STATUS
