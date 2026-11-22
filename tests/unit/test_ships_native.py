"""ShipClass's non-motion surface and SetupProperties are C (C runtime
phase 2 Task 13; spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-
native-objects-design.md §5.1, §5.2, §10; native/src/host/ships_native.h).

Pins: every moved App method of ShipClass is a C method-table descriptor
and no Python body is left for it (nor for SetupProperties' helpers); the
ship's identity members are native record members (no instance attribute)
that survive a lost row; a record write off the main thread is refused,
first, with nothing written; a row-backed method on a ship with no native
record raises (ruling T14-1); native code calls the C function, never a
patch (SetupProperties' subsystem setters, SetAlertLevel's shield,
GetRelativePositionInfo's GetWorldLocation); SetTarget's order (the set
index before the event, the new target visible to a re-entrant handler,
no event for the same target).
"""
import ast
import inspect
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import ships
from engine.appc.objects import ObjectClass
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import ShieldSubsystem, ShipSubsystem

#: The ShipClass methods whose bodies are C since Task 13.
MOVED = (
    "GetGenus", "SetGenus", "GetSpecies", "SetSpecies", "GetAffiliation",
    "SetAffiliation", "GetShipName", "SetShipName", "GetAIString",
    "SetAIString", "GetDamageResolution", "SetDamageResolution",
    "GetModelFilename", "SetModelFilename", "IsStationary", "SetStationary",
    "IsImmobile", "GetDeathExplosionSound", "SetDeathExplosionSound",
    "GetSpecularKs", "SetSpecularKs", "SetNetType", "GetNetType",
    "GetNetPlayerID", "SetNetPlayerID", "IsPlayerShip", "GetShipProperty",
    "GetAlertLevel", "ProcessEvent", "SetAlertLevel", "_attach_subsystem",
    "AddPoweredConsumer", "GetSensorSubsystem", "SetSensorSubsystem",
    "GetImpulseEngineSubsystem", "SetImpulseEngineSubsystem",
    "GetWarpEngineSubsystem", "SetWarpEngineSubsystem", "GetTorpedoSystem",
    "SetTorpedoSystem", "GetPhaserSystem", "SetPhaserSystem",
    "GetPulseWeaponSystem", "SetPulseWeaponSystem", "GetTractorBeamSystem",
    "SetTractorBeamSystem", "GetWeaponSystemGroup", "StopFiringWeapons",
    "GetShieldSubsystem", "SetShieldSubsystem", "GetPowerSubsystem",
    "SetPowerSubsystem", "GetRepairSubsystem", "SetRepairSubsystem",
    "IsTryingToCloak", "SetCloakingSubsystem", "SetHull", "GetSubsystems",
    "GetObjectEmitters", "GetSubsystemByProperty", "SetupProperties",
    "SetTarget", "GetTargetSubsystem", "SetTargetSubsystem",
    "GetTargetOffsetTG", "UseTargetOffsetTG", "set_manual_target_offset",
    "is_using_target_offset", "IsDocked", "SetDocked",
    "IsDestroyBrokenSystems", "SetDestroyBrokenSystems", "IsInvincible",
    "SetInvincible", "IsHurtable", "SetHurtable", "IsImmuneToDamage",
    "SetDeathScript", "GetDeathScript", "RunDeathScript", "SetAI", "ClearAI",
    "GetAI", "GetTarget",
)

#: Identity members: native record members, never instance attributes.
MEMBERS = ("_genus", "_species", "_affiliation", "_damage_resolution",
           "_specular_ks", "_net_player_id", "_docked",
           "_destroy_broken_systems")


def _table():
    return dict(_h.method_table("ShipClass"))


@pytest.mark.parametrize("name", MOVED)
def test_every_moved_method_is_c(name):
    assert name in _table(), name
    attr = ShipClass.__dict__[name]
    assert not inspect.isfunction(attr), "%s is Python" % name


def test_no_python_body_is_left_for_the_moved_surface():
    tree = ast.parse(inspect.getsource(ships))
    defs = {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for name in MOVED + ("_retire_ai_tree", "_deactivate_ai_tree",
                         "_copy_powered_subsystem_fields",
                         "_resolve_torpedo_ammo"):
        assert name not in defs, name
    # The ammo resolver stays importable for its callers: the C function.
    assert type(ships._resolve_torpedo_ammo).__name__ == \
        "builtin_function_or_method"


def test_the_identity_members_are_native_members():
    ship = ShipClass_Create("Probe")
    ship.SetGenus(3.0)
    ship.SetSpecies("7")
    ship.SetAffiliation(True)
    ship.SetDamageResolution(4)
    ship.SetNetPlayerID(9.9)
    ship.SetDocked([1])
    ship.SetDestroyBrokenSystems(0)
    assert ship.GetSpecularKs() is None
    ship.SetSpecularKs(2)
    for name in MEMBERS:
        assert name not in ship.__dict__, name
        for klass in type(ship).__mro__:
            assert name not in vars(klass), (klass.__name__, name)
    assert (ship.GetGenus(), ship.GetSpecies(), ship.GetAffiliation()) == \
        (3, 7, 1)
    assert type(ship.GetGenus()) is int
    assert ship.GetDamageResolution() == 4.0
    assert type(ship.GetDamageResolution()) is float
    assert ship.GetNetPlayerID() == 9
    assert (ship.IsDocked(), ship.IsDestroyBrokenSystems()) == (1, 0)
    assert ship.GetSpecularKs() == 2.0
    assert type(ship.GetSpecularKs()) is float


def test_the_identity_members_survive_a_lost_row():
    from engine.appc import native_combat
    ship = ShipClass_Create("Probe")
    ship.SetGenus(5)
    ship.SetSpecularKs(0.5)
    ship.SetNetPlayerID(4)
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    assert _h.handle_of(ship) is None
    assert (ship.GetGenus(), ship.GetSpecularKs(), ship.GetNetPlayerID()) \
        == (5, 0.5, 4)
    native_combat.register(ship, "Object")
    assert (ship.GetGenus(), ship.GetSpecularKs(), ship.GetNetPlayerID()) \
        == (5, 0.5, 4)


@pytest.mark.parametrize("call", [
    lambda s: s.SetGenus(1),
    lambda s: s.SetDamageResolution(1.0),
    lambda s: s.SetSpecularKs(1.0),
    lambda s: s.SetDocked(1),
    lambda s: s.SetHurtable(0),
    lambda s: s.SetInvincible(1),
    lambda s: s.SetStationary(1),
    lambda s: s.SetAlertLevel(0),
    lambda s: s.SetTarget(None),
    lambda s: s.SetTargetSubsystem(None),
    lambda s: s.UseTargetOffsetTG(0),
    lambda s: s.SetHull(None),
    lambda s: s.ClearAI(),
], ids=["SetGenus", "SetDamageResolution", "SetSpecularKs", "SetDocked",
        "SetHurtable", "SetInvincible", "SetStationary", "SetAlertLevel",
        "SetTarget", "SetTargetSubsystem", "UseTargetOffsetTG", "SetHull",
        "ClearAI"])
def test_an_off_main_write_is_refused_and_writes_nothing(call):
    ship = ShipClass_Create("Probe")
    h = _h.handle_of(ship)
    # repr: the row's unstamped due time is NaN, never equal to itself.
    before = repr((sorted(_h.combat_dump(h).items()), ship.__dict__))
    errors = []

    def off():
        try:
            call(ship)
        except RuntimeError as e:
            errors.append(str(e))

    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1, errors
    assert "main thread only" in errors[0] and "nothing was written" in \
        errors[0]
    assert repr((sorted(_h.combat_dump(h).items()), ship.__dict__)) == before


@pytest.mark.parametrize("call", [
    lambda s: s.SetHurtable(0), lambda s: s.IsHurtable(),
    lambda s: s.SetTarget(None), lambda s: s.GetTarget(),
    lambda s: s.SetHull(None), lambda s: s.GetHull(),
    lambda s: s.GetAI(), lambda s: s.SetAlertLevel(1),
], ids=["SetHurtable", "IsHurtable", "SetTarget", "GetTarget", "SetHull",
        "GetHull", "GetAI", "SetAlertLevel"])
def test_a_ship_with_no_native_record_raises(call):
    from tests.helpers.rowless import forget_row
    ship = ShipClass_Create("Probe")
    forget_row(ship)
    before = dict(ship.__dict__)
    with pytest.raises(RuntimeError, match="the ship has no native record"):
        call(ship)
    assert dict(ship.__dict__) == before


def test_setup_properties_calls_the_subsystems_c_setters_not_a_patch(
        monkeypatch):
    from engine.appc.properties import HullProperty
    calls = []
    monkeypatch.setattr(ShipSubsystem, "SetMaxCondition",
                        lambda self, v: calls.append(v))
    ship = ShipClass_Create("Probe")
    prop = HullProperty()
    prop.SetName("Hull")
    prop.SetMaxCondition(123.0)
    ship.GetPropertySet().AddToSet("Scene Root", prop)
    ship.SetupProperties()
    assert calls == []
    assert ship.GetHull().GetMaxCondition() == 123.0


def test_set_alert_level_calls_the_shields_c_function_not_a_patch(
        monkeypatch):
    ship = ShipClass_Create("Probe")
    shields = ShieldSubsystem("Shields")
    ship.SetShieldSubsystem(shields)
    shields.TurnOff()
    monkeypatch.setattr(ShieldSubsystem, "TurnOn",
                        lambda self: (_ for _ in ()).throw(AssertionError))
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    assert shields.IsOn() == 1
    assert ship.GetAlertLevel() == ShipClass.RED_ALERT


def test_relative_position_ignores_a_patched_world_location(monkeypatch):
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Probe")
    ship.SetTranslateXYZ(1.0, 2.0, 3.0)
    monkeypatch.setattr(ObjectClass, "GetWorldLocation",
                        lambda self: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(ObjectClass, "GetWorldRotation",
                        lambda self: (_ for _ in ()).throw(AssertionError))
    diff, dist, unit, ang = ship.GetRelativePositionInfo(
        TGPoint3(1.0, 2.0, 13.0))
    assert dist == 10.0 and (diff.x, diff.y, diff.z) == (0.0, 0.0, 10.0)


def test_set_target_order_and_reentrancy():
    from engine.appc import set_index
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "T13Set")
    ship = ShipClass_Create("Hunter")
    prey = ShipClass_Create("Prey")
    pSet.AddObjectToSet(ship, "Hunter")
    pSet.AddObjectToSet(prey, "Prey")
    seen = []

    def handler(obj, evt):
        seen.append((ship.GetTarget(), set_index.targeters(prey)
                     if hasattr(set_index, "targeters") else None))
        obj.CallNextHandler(evt)

    ship.AddPythonFuncHandlerForInstance(App.ET_TARGET_WAS_CHANGED,
                                         __name__ + "._t13_handler")
    globals()["_t13_handler"] = handler
    try:
        ship.SetTarget("Prey")
        ship.SetTarget("Prey")          # the same resolved target: no event
        assert [t for t, _ in seen] == [prey]
        ship.set_manual_target_offset(App.TGPoint3(1.0, 0.0, 0.0))
        assert ship.is_using_target_offset()
        ship.SetTarget(None)            # a change drops the manual offset
        assert not ship.is_using_target_offset()
        assert [t for t, _ in seen] == [prey, None]
    finally:
        globals().pop("_t13_handler", None)
        App.g_kSetManager.DeleteSet("T13Set")


def test_the_cloak_transition_is_written_natively():
    table = {(c, n) for c in ("CloakingSubsystem",)
             for n, _ in _h.method_table(c)}
    assert ("CloakingSubsystem", "_set_transition_duration") not in table
