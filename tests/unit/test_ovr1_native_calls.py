"""Ruling OVR-1 slice 2 (C runtime phase 2; Mark's option A, 2026-11-22):
native code calls the C function of an App method, never a patch, a
subclass override or an instance attribute of it; a Python caller still
sees the override (programme spec §3.2).

Covered here:
  * AUD-4: ShipClass.SetAI / ClearAI end the in-system warp through the C
    end (ships_native.cc -> travel_native.h end_in_system_warp), never the
    ``_dauntless_host.warp_end_in_system_warp`` binding looked up by name.
  * HandleRepairPriorityEvent (subsystems_native.cc): the chain goes on
    through TGEventHandlerObject's C CallNextHandler.
  * articulation.leaf_for (articulation_native.cc): the script name is
    ObjectClass's C GetScript.
(The alert drain's C SetAlertLevel is pinned by test_tick_queue_differential
and test_tick_queue_vectors; the warp-state step's parent hold by
test_stage4d_warp_state_step; FireScript.WeaponTooDangerous by
test_native_fire_script.)
"""
import sys
import types

import pytest

import App
import _dauntless_host as _h
from engine.appc import articulation
from engine.appc import override_routing
from engine.appc.ai import PlainAI_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import RepairSubsystem


@pytest.fixture(autouse=True)
def _clean_sets():
    App.g_kSetManager._sets.clear()
    yield
    App.g_kSetManager._sets.clear()


# ── AUD-4: SetAI / ClearAI end the flight through the C end ──────────────

def _warping_ship(name):
    ship = ShipClass()
    ship.SetName(name)
    target = ShipClass()
    target.SetName(name + "T")
    target.SetTranslateXYZ(0.0, 1000.0, 0.0)
    assert ship.InSystemWarp(target, 100.0) == 1
    return ship, target


@pytest.fixture
def warp_posts(monkeypatch):
    """The ET_IN_SYSTEM_WARP posts (destination, bool), seen by a Python
    spy on AddEvent (the C end posts through the attribute)."""
    posts = []
    real = App.g_kEventManager.AddEvent

    def add_event(evt):
        if evt.GetEventType() == App.ET_IN_SYSTEM_WARP:
            posts.append((evt.GetDestination(), int(evt.GetBool())))
        return real(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)
    return posts


@pytest.mark.parametrize("how", ["SetAI", "ClearAI"])
def test_set_or_clear_ai_ends_the_flight_through_the_c_end(
        how, monkeypatch, warp_posts):
    """The flight ends (ET_IN_SYSTEM_WARP False, the flight record gone)
    while the binding a Python caller would look up is replaced: SetAI /
    ClearAI never call it."""
    called = []
    monkeypatch.setattr(_h, "warp_end_in_system_warp",
                        lambda ship, reason="aborted": called.append(ship))
    ship, _target = _warping_ship("W")
    flight = _h.warp_flight_of(ship)
    assert flight is not None and flight.ended_reason is None
    if how == "SetAI":
        ship.SetAI(PlainAI_Create(ship, "New"))
    else:
        ship.ClearAI()
    assert called == []
    assert flight.ended_reason == "aborted"
    assert _h.warp_flight_of(ship) is None
    assert warp_posts == [(ship, 1), (ship, 0)]
    # A Python caller still reaches the replaced binding.
    _h.warp_end_in_system_warp(ship)
    assert called == [ship]


def test_set_ai_without_a_flight_posts_nothing(warp_posts, monkeypatch):
    called = []
    monkeypatch.setattr(_h, "warp_end_in_system_warp",
                        lambda ship, reason="aborted": called.append(ship))
    ship = ShipClass()
    ship.SetAI(PlainAI_Create(ship, "New"))
    ship.ClearAI()
    assert called == [] and warp_posts == []


# ── HandleRepairPriorityEvent's CallNextHandler ───────────────────────────

def _priority_event(bay):
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_REPAIR_INCREASE_PRIORITY)
    evt.SetDestination(bay)
    return evt


@pytest.mark.parametrize("where", ["class", "instance"])
def test_the_repair_priority_handler_calls_the_c_call_next_handler(
        where, monkeypatch):
    """The bay's own handler (the newest) passes the chain to the older
    one through the C CallNextHandler: a patch of the method on the class
    or the instance is not called by it, and a Python caller still
    reaches the patch."""
    seen = []
    mod = types.ModuleType("_ovr1_older_handler")
    mod.older = lambda obj, evt: seen.append((obj, evt))
    monkeypatch.setitem(sys.modules, "_ovr1_older_handler", mod)
    bay = RepairSubsystem("Repair")
    bay.AddOldestPythonFuncHandlerForInstance(
        App.ET_REPAIR_INCREASE_PRIORITY, "_ovr1_older_handler.older")
    patched = []

    def spy(self_or_evt=None, evt=None):
        patched.append(1)
    if where == "class":
        monkeypatch.setattr(App.TGEventHandlerObject, "CallNextHandler", spy)
    else:
        bay.CallNextHandler = types.MethodType(spy, bay)
    evt = _priority_event(bay)
    bay.ProcessEvent(evt)
    assert seen == [(bay, evt)]
    assert patched == []
    bay.CallNextHandler(evt)
    assert patched == [1]


# ── articulation.leaf_for's GetScript ────────────────────────────────────

class _ScriptOverride(ShipClass):
    def GetScript(self):
        return "_ovr1_other_ship"


def _ship_script(monkeypatch, name, leaf):
    mod = types.ModuleType(name)
    mod.GetShipStats = lambda: {"HardpointFile": leaf}
    monkeypatch.setitem(sys.modules, name, mod)


def test_leaf_for_reads_the_c_get_script(monkeypatch):
    """The ship's leaf comes from the script SetScript stored (ObjectClass's
    C GetScript), not from a subclass's GetScript override; the SPV's
    Python caller (override_routing.hardpoint_leaf_for_ship) still sees
    the override."""
    _ship_script(monkeypatch, "_ovr1_own_ship", "OwnLeaf")
    _ship_script(monkeypatch, "_ovr1_other_ship", "OtherLeaf")
    ship = _ScriptOverride()
    ship.SetScript("_ovr1_own_ship")
    assert articulation.leaf_for(ship) == "ownleaf"
    assert override_routing.hardpoint_leaf_for_ship(ship) == "OtherLeaf"


def test_leaf_for_ignores_a_patched_get_script(monkeypatch):
    _ship_script(monkeypatch, "_ovr1_own_ship", "OwnLeaf")
    calls = []

    def get_script(self):
        calls.append(self)
        return "_ovr1_other_ship"
    monkeypatch.setattr(ShipClass, "GetScript", get_script)
    ship = ShipClass()
    ship.SetScript("_ovr1_own_ship")
    assert articulation.leaf_for(ship) == "ownleaf"
    assert calls == []


def test_override_routing_resolves_a_script_name_and_asks_a_double(
        monkeypatch):
    """hardpoint_leaf_for_script (what leaf_for hands the C GetScript's
    name) and hardpoint_leaf_for_ship (what it asks of an object no App
    class declares GetScript on, a test double, by attribute)."""
    _ship_script(monkeypatch, "_ovr1_double_ship", "DoubleLeaf")

    class _Double:
        def GetScript(self):
            return "_ovr1_double_ship"
    assert override_routing.hardpoint_leaf_for_script(
        "_ovr1_double_ship") == "DoubleLeaf"
    assert override_routing.hardpoint_leaf_for_script("") is None
    assert override_routing.hardpoint_leaf_for_ship(_Double()) == "DoubleLeaf"
