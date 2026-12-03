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
    # (T20 slice 20-Xb X-7: the alias `ships._resolve_torpedo_ammo` is gone;
    # its four behaviour tests call the C function,
    # tests/unit/test_setup_properties_torpedo_tubes.py.)
    assert not hasattr(ships, "_resolve_torpedo_ammo")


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
    assert "off the main thread" in errors[0] and "nothing was written" in \
        errors[0]
    assert repr((sorted(_h.combat_dump(h).items()), ship.__dict__)) == before


def test_the_row_backed_state_parks_with_the_record():
    """Task 13 fix round 1: a ship whose row is lost (a test reset,
    forget_row) keeps its row-backed state in THE PARKED RECORD, its
    references as their keeps (never an attribute: ruling T14-1); a write
    while parked lands there; a new row takes it all, each handle re-derived
    from its keep."""
    from engine.appc import native_combat
    from engine.appc.ai import PlainAI
    from tests.helpers.rowless import forget_row
    ship = ShipClass_Create("Parked")
    prey = ShipClass_Create("Prey")
    hull = ShipSubsystem("Hull")
    ship.SetHull(hull)
    ship.SetTarget(prey)
    ai = PlainAI(ship)
    ship.SetAI(ai)
    ship.SetHurtable(0)
    ship.SetAlertLevel(1)
    consumers = _h.ship_powered_consumers(ship)
    forget_row(ship)
    assert _h.handle_of(ship) is None
    assert ship.GetHull() is hull and ship.GetTarget() is prey
    assert ship.GetAI() is ai
    assert (ship.IsHurtable(), ship.GetAlertLevel()) == (0, 1)
    assert _h.ship_powered_consumers(ship) == consumers
    ship.SetInvincible(1)                   # a parked write
    native_combat.register(ship, "Object")
    row = _h.combat_dump(_h.handle_of(ship))
    assert row["_hull"] == _h.handle_of(hull)
    assert row["ship_target"] == _h.handle_of(prey) and row["has_target"] == 1
    assert row["ai_root"] == _h.handle_of(ai) and row["has_ai"] == 1
    assert (row["_hurtable"], row["_invincible"], row["alert_level"]) == (0, 1, 1)
    assert row["_powered_consumers"] == [_h.handle_of(c) for c in consumers]
    ship.ClearAI(0)


SLOT_GETTERS = (
    "GetSensorSubsystem", "GetImpulseEngineSubsystem",
    "GetWarpEngineSubsystem", "GetTorpedoSystem", "GetPhaserSystem",
    "GetPulseWeaponSystem", "GetTractorBeamSystem", "GetShieldSubsystem",
    "GetPowerSubsystem", "GetRepairSubsystem", "GetCloakingSubsystem",
    "GetHull")


def test_the_hull_slot_constant_names_get_hulls_slot():
    """ship_set_slot's index is GetSubsystems' order; SHIP_SLOT_HULL is the
    one index engine Python uses (a rock's hull), exported by C so no caller
    spells the number. It writes the slot GetHull reads and no other, and
    it is the last of the twelve."""
    ship = ShipClass_Create("Slots")
    hull = ShipSubsystem("Hull")
    _h.ship_set_slot(ship, _h.SHIP_SLOT_HULL, hull)
    assert [g for g in SLOT_GETTERS if getattr(ship, g)() is hull] \
        == ["GetHull"]
    assert SLOT_GETTERS.index("GetHull") == _h.SHIP_SLOT_HULL
    assert list(ship.GetSubsystems())[-1] is hull
    with pytest.raises(IndexError):
        _h.ship_set_slot(ship, _h.SHIP_SLOT_HULL + 1, hull)


def test_each_slot_index_writes_its_getters_slot_in_order():
    ship = ShipClass_Create("Slots")
    subs = [ShipSubsystem("S%d" % i) for i in range(len(SLOT_GETTERS))]
    for i, sub in enumerate(subs):
        _h.ship_set_slot(ship, i, sub)
    assert [getattr(ship, g)() for g in SLOT_GETTERS] == subs
    assert list(ship.GetSubsystems()) == subs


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
        # The set index was told BEFORE the event (review M3).
        seen.append((ship.GetTarget(), _h.set_index_targeted_by(
            pSet, set_index.target_id(prey))))
        obj.CallNextHandler(evt)

    ship.AddPythonFuncHandlerForInstance(App.ET_TARGET_WAS_CHANGED,
                                         __name__ + "._t13_handler")
    globals()["_t13_handler"] = handler
    try:
        ship.SetTarget("Prey")
        ship.SetTarget("Prey")          # the same resolved target: no event
        assert seen == [(prey, 1)]
        ship.set_manual_target_offset(App.TGPoint3(1.0, 0.0, 0.0))
        assert ship.is_using_target_offset()
        ship.SetTarget(None)            # a change drops the manual offset
        assert not ship.is_using_target_offset()
        assert seen == [(prey, 1), (None, 0)]
    finally:
        globals().pop("_t13_handler", None)
        App.g_kSetManager.DeleteSet("T13Set")


def test_the_cloak_transition_is_written_natively():
    table = {(c, n) for c in ("CloakingSubsystem",)
             for n, _ in _h.method_table(c)}
    assert ("CloakingSubsystem", "_set_transition_duration") not in table


def _retarget_scene(name):
    """A hunter and two prey in one set, each prey with a phaser bank under
    its phaser system (a lock two levels below the ship)."""
    from engine.appc.subsystems import PhaserBank, WeaponSystem
    from tests.helpers import sub_members as _sm
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, name)
    ships_ = {}
    for n in ("Hunter", "A", "B"):
        s = ShipClass_Create(n)
        pSet.AddObjectToSet(s, n)
        ships_[n] = s
    for n in ("A", "B"):
        system = WeaponSystem(n + " Phasers")
        ships_[n].SetPhaserSystem(system)
        bank = PhaserBank(n + " Bank")
        system.AddChildSubsystem(bank)
        ships_[n].shields = ShieldSubsystem(n + " Shields")
        ships_[n].SetShieldSubsystem(ships_[n].shields)
        # A mount off the origin, so GetTargetOffsetTG tells it from none.
        _sm.put(ships_[n].shields, _position=App.TGPoint3(5.0, 6.0, 7.0))
        ships_[n].bank = bank
    return ships_


def test_a_change_of_target_ship_drops_a_lock_on_the_old_ship():
    """SetTarget by NAME (the SDK keyboard handlers' CycleTarget /
    TargetNearest / TargetNextEnemy, and missions) to a DIFFERENT ship drops
    a subsystem lock that is not on the new ship: the lock never survives
    onto B. Cleared before ET_TARGET_WAS_CHANGED, so a handler sees it."""
    s = _retarget_scene("RetargetSet")
    hunter, a, b = s["Hunter"], s["A"], s["B"]
    seen = []

    def handler(obj, evt):
        seen.append(hunter.GetTargetSubsystem())
        obj.CallNextHandler(evt)

    globals()["_retarget_handler"] = handler
    hunter.AddPythonFuncHandlerForInstance(App.ET_TARGET_WAS_CHANGED,
                                           __name__ + "._retarget_handler")
    try:
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(a.shields)
        off = hunter.GetTargetOffsetTG()
        assert (off.x, off.y, off.z) == (5.0, 6.0, 7.0)
        hunter.SetTarget("B")
        assert hunter.GetTarget() is b
        assert hunter.GetTargetSubsystem() is None
        assert seen[-1] is None
        off = hunter.GetTargetOffsetTG()
        assert (off.x, off.y, off.z) == (0.0, 0.0, 0.0)
        # The reticle draws no sub-target marker (A's mount on B).
        from engine.ui.target_reticle import build_target_reticle
        reticle = build_target_reticle(hunter)
        assert reticle.visible and reticle.subtarget_pos is None
        # A child lock (a bank under A's phaser system) is dropped too.
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(a.bank)
        hunter.SetTarget(b)
        assert hunter.GetTargetSubsystem() is None
        # Through no target (SetTarget(None) leaves the lock to the player's
        # reconcile): the next ship that is not the lock's drops it.
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(a.shields)
        hunter.SetTarget(None)
        hunter.SetTarget("B")
        assert hunter.GetTargetSubsystem() is None
    finally:
        globals().pop("_retarget_handler", None)
        App.g_kSetManager.DeleteSet("RetargetSet")


def test_a_lock_on_the_same_or_the_new_target_is_kept():
    """The same target again keeps the lock; a lock already on the NEW
    target (the persistent restore's order is SetTarget then the lock, but
    a script may lock first) is kept, a child subsystem included."""
    s = _retarget_scene("RetargetKeepSet")
    hunter, a, b = s["Hunter"], s["A"], s["B"]
    try:
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(a.shields)
        hunter.SetTarget("A")
        assert hunter.GetTargetSubsystem() is a.shields
        hunter.SetTargetSubsystem(b.shields)
        hunter.SetTarget("B")
        assert hunter.GetTargetSubsystem() is b.shields
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(b.bank)
        hunter.SetTarget("B")
        assert hunter.GetTargetSubsystem() is b.bank
    finally:
        App.g_kSetManager.DeleteSet("RetargetKeepSet")


def test_a_lock_that_is_no_subsystem_is_dropped_by_any_ship_target():
    """5M m-3: a lock that is no ShipSubsystem (held unrepresentable) has no
    ship to be kept on (ships_native.cc drop_foreign_lock asks no owner), so
    a change of target to any ship, the same one included, drops it.
    SetTarget(None) keeps it, as it keeps a subsystem lock."""
    s = _retarget_scene("RetargetForeignSet")
    hunter, a = s["Hunter"], s["A"]
    lock = object()
    try:
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(lock)
        assert hunter.GetTargetSubsystem() is lock
        hunter.SetTarget(None)
        assert hunter.GetTargetSubsystem() is lock
        hunter.SetTarget("A")
        assert hunter.GetTarget() is a
        assert hunter.GetTargetSubsystem() is None
    finally:
        App.g_kSetManager.DeleteSet("RetargetForeignSet")


def test_a_lock_on_a_parentless_subsystem_in_the_new_targets_slot_is_kept():
    """Mark 2026-12-03 ("parent first"): a subsystem with no parent ship
    belongs to the ship whose slot holds it (a RockClass_Create rock's
    hull: ship_set_slot, no attach). SetTarget to that ship keeps the lock;
    a ship that does not hold it still drops it."""
    from engine.appc.subsystems import HullSubsystem
    from engine.rocks.rock import RockClass_Create
    s = _retarget_scene("RetargetSlotSet")
    hunter, a = s["Hunter"], s["A"]
    hull = HullSubsystem("Loose Hull")
    _h.ship_set_slot(a, _h.SHIP_SLOT_HULL, hull)
    rock = RockClass_Create(2.0, name="Slot Rock")
    App.g_kSetManager.GetSet("RetargetSlotSet").AddObjectToSet(rock,
                                                               "Slot Rock")
    try:
        assert hull.GetParentShip() is None and a.GetHull() is hull
        hunter.SetTarget("B")
        hunter.SetTargetSubsystem(hull)
        hunter.SetTarget("A")
        assert hunter.GetTargetSubsystem() is hull
        hunter.SetTarget("B")
        assert hunter.GetTargetSubsystem() is None
        rock_hull = rock.GetHull()
        assert rock_hull.GetParentShip() is None
        hunter.SetTargetSubsystem(rock_hull)
        hunter.SetTarget(rock)
        assert hunter.GetTargetSubsystem() is rock_hull
    finally:
        App.g_kSetManager.DeleteSet("RetargetSlotSet")


def test_a_parentless_lock_asks_no_other_target_for_its_subsystems():
    """A target that is no ShipClass (a planet) is never asked
    GetSubsystems() by SetTarget: a parentless lock is dropped, as before
    the shared rule."""
    from engine.appc.planet import Planet_Create
    from engine.appc.subsystems import HullSubsystem
    s = _retarget_scene("RetargetPlanetSet")
    hunter, a = s["Hunter"], s["A"]
    hull = HullSubsystem("Loose Hull")
    _h.ship_set_slot(a, _h.SHIP_SLOT_HULL, hull)
    planet = Planet_Create(170.0, "")
    App.g_kSetManager.GetSet("RetargetPlanetSet").AddObjectToSet(planet,
                                                                 "Planet")
    asked = []
    planet.GetSubsystems = lambda: asked.append(1) or [hull]
    try:
        hunter.SetTarget("A")
        hunter.SetTargetSubsystem(hull)
        hunter.SetTarget(planet)
        assert hunter.GetTarget() is planet
        assert hunter.GetTargetSubsystem() is None
        assert asked == []
    finally:
        App.g_kSetManager.DeleteSet("RetargetPlanetSet")
