"""ET_DELETE_OBJECT_PUBLIC — spec #5. Only constants_generated.py:345 and a
docstring mentioned it; 14 SDK files subscribe. ConditionExists never
returned to 0 after its target died."""
import pytest

import App
from engine.appc import ship_death
from engine.appc.ai import ConditionScript_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from tests.helpers import ship_members


def _reset_app_state():
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)
    ship_death.reset()


@pytest.fixture(autouse=True)
def _isolate():
    _reset_app_state()
    yield
    _reset_app_state()


def _scene():
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass(); ship_members.put(ship, _hull=HullSubsystem("H")); ship.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(ship, "Bart")
    cond = ConditionScript_Create("Conditions.ConditionExists", "ConditionExists", "Bart")
    cond.SetActive()
    assert cond.GetStatus() == 1
    return pSet, ship, cond


def test_delete_object_from_set_drops_condition_exists():
    pSet, ship, cond = _scene()
    pSet.DeleteObjectFromSet("Bart")
    assert cond.GetStatus() == 0


def test_end_of_death_linger_drops_condition_exists():
    pSet, ship, cond = _scene()
    ship_death._remove(ship)
    assert cond.GetStatus() == 0


def test_delete_me_sweep_drops_condition_exists():
    from engine import host_loop
    pSet, ship, cond = _scene()
    ship.SetDeleteMe(1)
    host_loop._process_object_deletions()
    assert cond.GetStatus() == 0


def test_a_plain_set_move_is_not_a_delete():
    pSet, ship, cond = _scene()
    other = App.SetClass_Create(); other.SetName("T"); App.g_kSetManager._sets["T"] = other
    pSet.RemoveObjectFromSet("Bart"); other.AddObjectToSet(ship, "Bart")
    assert cond.GetStatus() == 1


def _raising_subscriber(pObject, pEvent):
    raise RuntimeError("boom")


def test_a_throwing_subscriber_does_not_block_removal(capfd):
    """Destination dispatch (events.py TGEventManager.AddEvent) is
    deliberately unguarded, so a handler registered directly on the object
    itself can raise straight out of AddEvent. broadcast_object_deleted
    guards that call itself and reports via events.py's always-on broadcast-
    failure policy, rather than propagating. It also runs AFTER ship_death
    removes the ship from its set (M5 ordering), so a raising subscriber
    cannot leave a permanently stuck corpse in its set either way."""
    pSet, ship, cond = _scene()
    ship.AddPythonFuncHandlerForInstance(
        App.ET_DELETE_OBJECT_PUBLIC, __name__ + "._raising_subscriber")
    ship_death._remove(ship)
    assert pSet.GetObject("Bart") is None

    captured = capfd.readouterr()
    assert "[events] broadcast handler" in captured.err
