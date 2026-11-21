"""The ObjectClass family is native (C runtime phase 2 Task 8; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§5.1, §5.2, §10; native/src/host/objects_native.h).

Pins: every App method of ObjectClass, PhysicsObjectClass, DamageableObject,
ObjectGroup and ObjectGroupWithInfo is a C method descriptor; no descriptor
or instance attribute holds a family member; THE PARKED RECORD keeps an
object's members across a row's loss (a test's forget_rows) and moves them
into its next row; a native reader reads the record, never a patched or
overridden method; THE GROUP REGISTRY delivers in creation order; a stale
reference to a deleted object still answers.
"""
import gc

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat, objects
from engine.appc.objects import (DamageableObject, ObjectClass, ObjectGroup,
                                 ObjectGroupWithInfo, PhysicsObjectClass)

FAMILY = (ObjectClass, PhysicsObjectClass, DamageableObject, ObjectGroup,
          ObjectGroupWithInfo)

#: Python that stays in the class bodies: the constructors (they chain the
#: SDK-visible __init__ order and call object_init), DamageableObject's
#: damage track (Task 12) and WithInfo's FixApp-assignable dunders.
PYTHON_STAYS = {
    ObjectClass: {"__init__"},
    PhysicsObjectClass: {"__init__"},
    DamageableObject: {"__init__", "AddDamage", "DamageSystem",
                       "DestroySystem"},
    ObjectGroup: {"__init__"},
    ObjectGroupWithInfo: {"__init__", "__getitem__", "__setitem__",
                          "__delitem__"},
}

#: The deleted descriptors and attributes (r1 §1.8): none may come back.
MEMBERS = ("_radius", "_scale", "_hidden", "_containing_set", "_velocity",
           "_mass", "_angular_velocity", "_angular_space", "_static",
           "_dying", "_dead", "_life_time", "_splash_damage",
           "_splash_damage_radius", "_delete_me", "_hailable", "_scannable",
           "_targetable", "_rotational_inertia", "_use_physics",
           "_vis_dmg_radius_mod", "_vis_dmg_strength_mod", "_deleted")


@pytest.mark.parametrize("cls", FAMILY, ids=lambda c: c.__name__)
def test_every_method_is_c(cls):
    from engine.core import app_surface
    for name, attr in vars(cls).items():
        if app_surface.is_stub(attr):
            continue        # BC surface not implemented: a marked stub
        if callable(attr) and type(attr).__name__ == "function":
            assert name in PYTHON_STAYS[cls], "%s.%s is Python" % (
                cls.__name__, name)


@pytest.mark.parametrize("cls", (ObjectClass, PhysicsObjectClass,
                                 DamageableObject), ids=lambda c: c.__name__)
def test_no_family_member_is_a_python_attribute(cls):
    for klass in cls.__mro__:
        for name in MEMBERS:
            assert name not in vars(klass), "%s.%s" % (klass.__name__, name)
    o = DamageableObject()
    o.SetRadius(2.0)
    o.SetScale(3.0)
    o.SetHidden(1)
    o.SetVelocity(App.TGPoint3(1.0, 2.0, 3.0))
    o.SetMass(5.0)
    o.SetLifeTime(4.0)
    o.SetSplashDamage(7.0, 8.0)
    o.SetDeleteMe(1)
    o.SetTargetable(0)
    for name in MEMBERS:
        assert name not in o.__dict__, name
    assert (o.GetBaseRadius(), o.GetScale(), o.GetRadius()) == (2.0, 3.0,
                                                                 6.0)
    assert o.IsHidden() is True
    assert (o.GetMass(), o.GetLifeTime(), o.IsDying()) == (5.0, 4.0, 1)
    assert (o.GetSplashDamage(), o.GetSplashDamageRadius()) == (7.0, 8.0)
    assert (o.IsDeleteMe(), o.IsTargetable()) == (1, 0)
    v = o.GetVelocityTG()
    assert (v.x, v.y, v.z) == (1.0, 2.0, 3.0)


def test_the_record_is_the_row_while_the_object_has_one():
    o = DamageableObject()
    h = _h.handle_of(o)
    assert h is not None
    o.SetRadius(4.5)
    o.SetDead(1)
    row = _h.combat_dump(h)
    assert (row["_radius"], row["_dead"]) == (4.5, 1)
    assert _h.object_members(o)["row"] is True


def test_the_parked_record_keeps_the_members_across_a_lost_row():
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "ParkSet")
    o = DamageableObject()
    o.SetName("Parked")
    o.SetRadius(3.0)
    o.SetScale(2.0)
    o.SetHailable(1)
    o.SetLifeTime(9.0)
    pset.AddObjectToSet(o, "Parked")
    # A test's per-test reset: every row forgotten, the mirror cleared.
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    assert _h.handle_of(o) is None
    assert _h.object_members(o)["row"] is False
    assert (o.GetName(), o.GetRadius(), o.IsHailable(), o.GetLifeTime()) == (
        "Parked", 6.0, 1, 9.0)
    assert o.GetContainingSet() is pset
    o.SetRadius(5.0)        # a parked write
    assert o.GetBaseRadius() == 5.0
    App.g_kSetManager.DeleteSet("ParkSet")


def test_a_deferred_object_moves_its_parked_record_into_its_row():
    native_combat._unconfigure()
    try:
        o = DamageableObject()
        assert _h.handle_of(o) is None
        o.SetRadius(2.5)
        o.SetDying(1)
        native_combat.configure()
        h = _h.handle_of(o)
        assert h is not None
        assert _h.combat_dump(h)["_radius"] == 2.5
        assert _h.combat_dump(h)["_dying"] == 1
        assert o.IsDying() == 1
    finally:
        native_combat.configure()


def test_a_second_init_resets_the_members_and_keeps_the_slot_and_row():
    o = DamageableObject()
    xf, h = _h.native_xform_of(o), _h.handle_of(o)
    o.SetName("A")
    o.SetRadius(7.0)
    o.SetDead(1)
    DamageableObject.__init__(o)
    assert (_h.native_xform_of(o), _h.handle_of(o)) == (xf, h)
    assert (o.GetName(), o.GetBaseRadius(), o.IsDead()) == ("", 0.0, 0)


def test_a_patch_reaches_python_callers_only(monkeypatch):
    """Programme spec §3.2: the collidables roster's radius filter
    (getters_rosters.cc) reads the record, never the patched method."""
    from engine.appc.ships import ShipClass, ShipClass_Create
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "PatchSet")
    ship = ShipClass_Create("Sized")
    ship.SetRadius(2.0)
    pset.AddObjectToSet(ship, "Sized")
    monkeypatch.setattr(ShipClass, "GetRadius", lambda self: -1.0)
    assert ship.GetRadius() == -1.0                 # a Python caller
    assert ship in _h.combat_collidables()[0]  # native: the record
    App.g_kSetManager.DeleteSet("PatchSet")


def test_a_stale_reference_to_a_deleted_object_still_answers():
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "StaleSet")
    o = DamageableObject()
    pset.AddObjectToSet(o, "Gone")
    o.SetDead(1)
    pset.DeleteObjectFromSet("Gone")
    gc.collect()
    assert (o.GetName(), o.IsDead(), o.GetContainingSet()) == ("Gone", 1,
                                                                None)
    assert _h.object_is_deleted(o) is True
    App.g_kSetManager.DeleteSet("StaleSet")


def test_groups_are_delivered_in_creation_order_and_relisted_by_a_flag():
    grps = [ObjectGroup() for _ in range(4)]
    listed = [g for g in _h.object_groups_listed() if g in grps]
    assert listed == grps
    _h.object_groups_unlist()
    assert not any(_h.object_group_is_listed(g) for g in grps)
    grps[2].SetEventFlag(ObjectGroup.ENTERED_SET)
    grps[0].SetEventFlag(ObjectGroup.ENTERED_SET)
    assert [g for g in _h.object_groups_listed() if g in grps] == [
        grps[0], grps[2]]


def test_a_with_info_group_keeps_its_info_and_dict_syntax():
    g = ObjectGroupWithInfo()
    g.AddNameAndInfo("Bart", {"Priority": 3})
    g["Lisa"] = 5
    assert g.GetNameTuple() == ("Bart", "Lisa")
    assert (g.GetInfo("Bart"), g["Lisa"], g["Absent"]) == ({"Priority": 3},
                                                         5, {})
    del g["Bart"]
    assert (g.GetNameTuple(), g.GetInfo("Bart")) == (("Lisa",), None)


def test_the_rock_frame_default_and_angular_space():
    o = PhysicsObjectClass()
    assert _h.object_angular_space(o) is None
    o.SetAngularVelocity(App.TGPoint3(0.0, 0.0, 1.0),
                         PhysicsObjectClass.DIRECTION_MODEL_SPACE)
    assert _h.object_angular_space(o) == 0
    w = o.GetAngularVelocityTG()
    assert (w.x, w.y, w.z) == (0.0, 0.0, 1.0)


def test_objects_module_keeps_no_python_copy_of_the_bodies():
    for gone in ("_GAME_STREAM", "_is_type_of", "_unindex_name"):
        assert not hasattr(objects, gone), gone
    assert not hasattr(ObjectGroup, "_live")
    assert not hasattr(ObjectGroup, "_by_name")
