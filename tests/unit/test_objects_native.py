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
import sys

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


@pytest.mark.parametrize("kind", ["damageable", "ship"])
def test_a_bare_new_object_is_not_dying(kind):
    """A subclass whose __init__ never reached ObjectClass's gets its record
    lazily: that record carries the family default life time (LIFETIME_UNSET,
    as object_init writes), so it reads alive, not dying."""
    from engine.appc.ships import ShipClass
    cls = DamageableObject if kind == "damageable" else ShipClass
    o = cls.__new__(cls)
    assert o.IsDying() == 0
    assert o.GetLifeTime() == objects.LIFETIME_UNSET


_SHIP_FIELDS = ("ship_target", "has_target", "_target_subsystem", "ai_root",
                "has_ai", "_powered_consumers")


def test_a_non_ship_parks_and_unparks_without_the_ship_references():
    """R-t13rr-4: the ship's parked references (ships_native park_refs /
    unpark_refs) are a ShipClass's: a non-ship Object row neither writes
    ship keeps into its dict when its row goes, nor reads names that look
    like them back into ship fields when a row comes."""
    from engine.appc.ships import ShipClass_Create
    native_combat._unconfigure()
    try:
        ship = ShipClass_Create("ParkTarget")
        o = DamageableObject()
        o.__dict__["_target_keep"] = ship
        o.__dict__["_ai_keep"] = object()
        native_combat.configure()
        d = _h.combat_dump(_h.handle_of(o))
        assert {k: d[k] for k in _SHIP_FIELDS} == {
            "ship_target": -1, "has_target": 0, "_target_subsystem": -1,
            "ai_root": -1, "has_ai": 0, "_powered_consumers": []}
        # Its row released (native_release parks first): no keep. (Its half
        # with a ship reference poked into the non-ship row went with the
        # generic combat_set_ref, T20 slice 20-G5b: the ship references are
        # a ShipClass's record members, which no writer sets on another
        # object's row.)
        del o.__dict__["_target_keep"]
        _h.native_release(o)
        assert _h.handle_of(o) is None
        assert "_target_keep" not in vars(o)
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


# ── Off the main thread: refused, deterministically (Task 8 fix round 1) ────
# The deleted owned descriptors queued an off-main write (@_main_or_queue).
# An object's record is read by the kernels (a released compute may run on
# another thread), so a write to it -- and the record's making in
# object_init -- is refused off the main thread with a RuntimeError naming
# the class and method, the thread checked FIRST: nothing is written (the
# A2-1 / AB-2 rule, as Task 7's templates). Not dependent on a compute.

def _in_thread(fn):
    import threading
    out = []

    def run():
        try:
            out.append(("ok", fn()))
        except BaseException as e:  # noqa: BLE001  the failure IS the answer
            out.append(("raise", e))
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return out[0]


def _ship():
    return App.ShipClass_Create("Threaded")


def _m(name):
    return lambda o: _h.object_members(o)[name]


#: (method, args, readback): every family setter that writes the record.
_WRITES = (
    ("SetRadius", (3.5,), lambda o: o.GetRadius()),
    ("SetScale", (2.0,), lambda o: o.GetScale()),
    ("SetHidden", (1,), lambda o: o.IsHidden()),
    ("SetHailable", (0,), _m("hailable")),
    ("SetScannable", (0,), _m("scannable")),
    ("SetTargetable", (0,), _m("targetable")),
    ("SetDeleteMe", (1,), _m("delete_me")),
    ("SetVelocity", (App.TGPoint3(1.0, 2.0, 3.0),), _m("_velocity")),
    ("SetAngularVelocity", (App.TGPoint3(0.1, 0.2, 0.3), 1),
     _m("_angular_velocity")),
    ("SetMass", (42.0,), lambda o: o.GetMass()),
    ("SetRotationalInertia", (7.0,), _m("rotational_inertia")),
    ("SetStatic", (1,), lambda o: o.IsStatic()),
    ("SetUsePhysics", (1,), _m("use_physics")),
    ("SetLifeTime", (9.0,), lambda o: o.GetLifeTime()),
    ("SetDying", (1,), lambda o: o.IsDying()),
    ("SetDead", (), lambda o: o.IsDead()),
    ("SetSplashDamage", (5.0, 6.0), lambda o: (o.GetSplashDamage(),
                                               o.GetSplashDamageRadius())),
    ("SetVisibleDamageRadiusModifier", (2.0,), _m("vis_dmg_radius_mod")),
    ("SetVisibleDamageStrengthModifier", (3.0,),
     _m("vis_dmg_strength_mod")),
)


@pytest.mark.parametrize("meth,args,read", _WRITES,
                         ids=[w[0] for w in _WRITES])
def test_an_off_main_record_write_is_refused_every_time(meth, args, read):
    o = _ship()
    before = read(o)
    for _ in range(3):
        how, err = _in_thread(lambda: getattr(o, meth)(*args))
        assert how == "raise" and isinstance(err, RuntimeError), (how, err)
        assert "ShipClass.%s" % meth in str(err), err
        assert "main thread" in str(err), err
        assert read(o) == before


@pytest.mark.parametrize("meth,args,read", _WRITES,
                         ids=[w[0] for w in _WRITES])
def test_the_same_write_on_the_main_thread_lands(meth, args, read):
    o = _ship()
    before = read(o)
    getattr(o, meth)(*args)
    assert read(o) != before


#: (The hygiene phase's slice 1.3, Ruling H-3) the two ObjectClass methods
#: that draw the C game stream (game_rng.h) outside a presentation scope:
#: (method, the readback beside the stream's state).
_DRAWS = (
    ("GetRandomPointOnModel", lambda o: None),
    ("RandomOrientation", lambda o: (_h.transform_offmain_pending(),
                                     o.GetWorldRotation().GetCol(1).y)),
)


@pytest.mark.parametrize("meth,read", _DRAWS, ids=[d[0] for d in _DRAWS])
def test_an_off_main_draw_is_refused_and_the_stream_never_moves(meth, read):
    """CPA-53 (Ruling H-3): off the main thread each refuses FIRST, naming
    the class and method: the game stream is not drawn (rng_state) and
    nothing is queued or written; the main thread still draws."""
    o = _ship()
    o.SetRadius(10.0)
    saved = _h.rng_state()
    try:
        _h.rng_seed(31)
        before, state = read(o), _h.rng_state()
        for _ in range(3):
            how, err = _in_thread(lambda: getattr(o, meth)())
            assert how == "raise" and isinstance(err, RuntimeError), (how, err)
            assert "ShipClass.%s" % meth in str(err), err
            assert "main thread" in str(err), err
            assert _h.rng_state() == state
            assert read(o) == before
        getattr(o, meth)()                      # the main-thread control
        assert _h.rng_state() != state
    finally:
        _h.rng_setstate(saved)


def test_the_raw_record_writers_are_refused_off_main():
    """object_set_containing_set, object_set_members, object_mark_deleted
    and object_refresh_containing_set write the record too."""
    o = _ship()
    s = App.SetClass_Create()
    before = _h.object_members(o)
    for fn in (lambda: _h.object_set_containing_set(o, s),
               lambda: _h.object_set_members(o, _radius=9.0),
               lambda: _h.object_mark_deleted(o),
               lambda: _h.object_refresh_containing_set(o)):
        for _ in range(3):
            how, err = _in_thread(fn)
            assert how == "raise" and isinstance(err, RuntimeError), (how, err)
            assert "main thread" in str(err), err
    assert _h.object_members(o) == before
    assert _h.object_containing_set(o) is None
    assert not _h.object_is_deleted(o)
    _h.object_set_members(o, _radius=9.0)       # the main-thread control
    assert _h.object_members(o)["_radius"] == 9.0


def test_an_off_main_construction_is_refused_every_time():
    """Construction checks the main thread first (ObjectClass.__init__,
    before the id entry and the transform slot); object_init, the record's
    making, is refused off main too (a re-init writes nothing)."""
    for cls in (ObjectClass, PhysicsObjectClass, DamageableObject):
        for _ in range(3):
            how, err = _in_thread(lambda: cls())
            assert how == "raise" and isinstance(err, RuntimeError), (how, err)
            assert "main thread" in str(err), err
    o = _ship()
    o.SetRadius(4.0)
    for _ in range(3):
        how, err = _in_thread(lambda: _h.object_init(o, "ship"))
        assert how == "raise" and isinstance(err, RuntimeError), (how, err)
        assert "ShipClass.object_init" in str(err), err
    assert o.GetRadius() == 4.0                 # no re-init happened
    assert isinstance(DamageableObject(), DamageableObject)  # main: fine


@pytest.mark.parametrize("create", ("ShipClass_Create", "SetClass_Create"))
def test_an_off_main_create_leaves_no_id_entry(create):
    """The main-thread check is the constructor's FIRST step, before the id
    registry's strong entry (hygiene 5.1, the off-main Create leak): 20
    refused creates leave the strong table as it was. Only the message
    leaves the thread, so no traceback keeps a half-built object alive."""
    fn = getattr(App, create)

    def message():
        out = []

        def run():
            try:
                fn()
                out.append("made")
            except RuntimeError as e:
                out.append(str(e))
        import threading
        t = threading.Thread(target=run)
        t.start()
        t.join()
        return out[0]

    gc.collect()
    before = _h.ids_strong_count()
    for _ in range(20):
        assert "off the main thread" in message()
    gc.collect()
    assert _h.ids_strong_count() == before


# ── (The generic mirror writers' off-main refusals, fix round 1 I3) ─────────
# test_a_generic_family_write_off_main_is_refused and
# test_a_generic_write_of_another_field_is_unchanged retired with the
# generic combat_get_* / combat_set_* / combat_push_scalar bindings (T20
# slice 20-G5b; tests/unit/test_p2_exit.py clause 2): no Python writer takes
# a field id any more. The family's own writers' off-main refusals are
# test_an_off_main_record_write_is_refused_every_time and
# test_the_raw_record_writers_are_refused_off_main above.


# ── ids, casts and deletion bookkeeping are C (fix round 1 I2) ──────────────

def test_the_casts_and_lookups_are_c_and_answer_the_same_object():
    from engine.core import ids
    for name in ("ObjectClass_Cast", "PhysicsObjectClass_Cast",
                 "DamageableObject_Cast", "ObjectGroupWithInfo_Cast",
                 "ObjectClass_GetObject", "PhysicsObjectClass_GetObject",
                 "ObjectClass_GetObjectByID",
                 "DamageableObject_GetObjectByID"):
        assert type(getattr(objects, name)).__name__ == \
            "builtin_function_or_method", name
    ship = App.ShipClass_Create("Cast")
    plain = ObjectClass()
    group = ObjectGroupWithInfo()
    assert objects.ObjectClass_Cast(ship) is ship
    assert objects.PhysicsObjectClass_Cast(ship) is ship
    assert objects.DamageableObject_Cast(ship) is ship
    assert objects.PhysicsObjectClass_Cast(plain) is None
    assert objects.DamageableObject_Cast(plain) is None
    assert objects.ObjectClass_Cast(3) is None
    assert objects.ObjectGroupWithInfo_Cast(group) is group
    assert objects.ObjectGroupWithInfo_Cast(ObjectGroup()) is None
    s = App.SetClass_Create()
    s.AddObjectToSet(ship, "Cast")
    assert objects.ObjectClass_GetObject(s, "Cast") is ship
    assert objects.PhysicsObjectClass_GetObject(s, "Cast") is ship
    assert objects.PhysicsObjectClass_GetObject(None, "Cast") is None
    assert objects.ObjectClass_GetObject(object(), "Cast") is None
    assert objects.ObjectClass_GetObjectByID(None, ship.GetObjID()) is ship
    assert objects.ObjectClass_GetObjectByID(None, float(ship.GetObjID())) \
        is ship                                   # int(obj_id)
    assert objects.DamageableObject_GetObjectByID(None, ship.GetObjID()) \
        is ship
    assert objects.ObjectClass_GetObjectByID(None, None) is None
    assert objects.DamageableObject_GetObjectByID(
        None, plain.GetObjID()) is None
    assert ids.get_object_by_id(plain.GetObjID()) is plain


def test_the_id_registry_is_c():
    from engine.core import ids
    from engine.core.ids import TGObject
    from tests.helpers import obj_ids
    assert type(vars(TGObject)["__init__"]).__name__ == "method_descriptor"
    for name in ("get_object_by_id", "unregister", "register", "clear_weak",
                 "hold_weakly", "hold_tree_weakly", "allocate_id"):
        assert type(getattr(ids, name)).__name__ == \
            "builtin_function_or_method", name
    assert not hasattr(ids, "_registry") and not hasattr(ids, "_counter")
    first = obj_ids.COUNTER.next
    a, b = TGObject(), TGObject()
    assert (a.GetObjID(), b.GetObjID()) == (first, first + 1)
    assert obj_ids.strong(a.GetObjID()) is a
    # Held weakly: found while alive, its entry gone with it.
    ids.hold_weakly(b)
    bid = b.GetObjID()
    assert not obj_ids.is_strong(bid) and obj_ids.is_weak(bid)
    assert ids.get_object_by_id(bid) is b
    del b
    gc.collect()
    assert not obj_ids.is_weak(bid)
    assert ids.get_object_by_id(bid) is None
    # unregister, then register again.
    ids.unregister(a.GetObjID())
    assert ids.get_object_by_id(a.GetObjID()) is None
    ids.register(a)
    assert ids.get_object_by_id(a.GetObjID()) is a


def test_deletion_is_marked_noticed_then_forgotten_in_order():
    """broadcast_object_deleted: the object is marked gone BEFORE its
    ET_DELETE_OBJECT_PUBLIC handlers run, still registered DURING them, and
    released after; a handler's Exception is logged and the forget runs."""
    from engine.core import ids
    for name in ("broadcast_object_deleted", "forget_deleted",
                 "forget_deleted_all", "forget_deleted_with_sets",
                 "release_ids", "_mark_deleted"):
        assert type(getattr(objects, name)).__name__ == \
            "builtin_function_or_method", name
    ship = App.ShipClass_Create("Gone")
    seen = []

    def handler(obj, evt):
        seen.append((_h.object_is_deleted(ship),
                     ids.get_object_by_id(ship.GetObjID()) is ship))
        raise ValueError("an SDK handler raises")

    ship.AddPythonFuncHandlerForInstance(App.ET_DELETE_OBJECT_PUBLIC,
                                         __name__ + "._deleted_handler")
    globals()["_deleted_handler"] = handler
    try:
        objects.broadcast_object_deleted(ship)
    finally:
        globals().pop("_deleted_handler", None)
    assert seen == [(True, True)]
    assert ids.get_object_by_id(ship.GetObjID()) is None


# ── A row held across Python: fetched again (OD-R7, checkpoint A sweep
# A6-1 R-t8-2). The mirror's rows live in a std::vector that MOVES when a
# new row grows it; each write below runs Python mid-call (a __float__, an
# __index__, a __setattr__) that makes rows until the object's own row has
# moved, and the write must land on the moved row (no use-after-free).

from tests.helpers import row_growth
from tests.helpers import ship_members


def _row_unpushed(obj, kind="Object"):
    """`obj`'s row made and bound (its unpark runs) with nothing pushed
    after it: registration (C, native/src/host/row_register.h) ends with
    THE PUSH (C since T20 slice 20-Z), stood down here by its TEST-ONLY
    observer raising before the push's first statement (the row stays
    bound: a raise in the push frees nothing)."""
    class _StandDown(Exception):
        pass

    def stand_down(o, h):
        if o is obj:
            raise _StandDown()
    _h.register_set_push_observer(stand_down)
    try:
        native_combat.register(obj, kind)
    except _StandDown:
        pass
    finally:
        _h.register_set_push_observer(None)


def _moving(value, o):
    return row_growth.Mover(value, _h.handle_of(o), DamageableObject)


def test_set_splash_damage_writes_the_radius_to_the_moved_row():
    o = DamageableObject()
    radius = _moving(8.0, o)
    o.SetSplashDamage(7.0, radius)
    assert radius.moved
    assert (o.GetSplashDamage(), o.GetSplashDamageRadius()) == (7.0, 8.0)


def test_set_angular_velocity_writes_the_frame_to_the_moved_row():
    o = PhysicsObjectClass()
    space = _moving(PhysicsObjectClass.DIRECTION_MODEL_SPACE, o)
    o.SetAngularVelocity(App.TGPoint3(0.0, 0.0, 1.0), space)
    assert space.moved
    assert _h.object_angular_space(o) == 0
    w = o.GetAngularVelocityTG()
    assert (w.x, w.y, w.z) == (0.0, 0.0, 1.0)


def test_object_set_members_writes_each_member_to_the_moved_row():
    o = DamageableObject()
    radius, dead = _moving(9.0, o), _moving(True, o)
    _h.object_set_members(o, _radius=radius, _scale=2.0, _dead=dead)
    assert radius.moved and dead.moved
    m = _h.object_members(o)
    assert (m["_radius"], m["_scale"], m["_dead"]) == (9.0, 2.0, True)


class _GrowsOnName(ObjectClass):
    """object_init's `_name` store runs this __setattr__ (Python), which
    moves the object's row before the record defaults are written."""
    mover = None

    def __setattr__(self, key, value):
        m = type(self).mover
        if key == "_name" and m is not None:
            m._move()
        super().__setattr__(key, value)


def test_object_init_writes_the_defaults_to_the_moved_row():
    o = _GrowsOnName()
    o.SetScale(3.0)
    o.SetRadius(5.0)
    _GrowsOnName.mover = row_growth.Mover(0, _h.handle_of(o),
                                          DamageableObject)
    try:
        _h.object_init(o, "object")
    finally:
        mover, _GrowsOnName.mover = _GrowsOnName.mover, None
    assert mover.moved
    assert (o.GetScale(), o.GetBaseRadius()) == (1.0, 0.0)


def test_a_broadcast_failure_logs_the_handlers_traceback(capsys):
    """The broadcast-failure log runs with the handler's exception as the
    one being handled, so traceback.print_exc prints ITS traceback, not
    `NoneType: None` (checkpoint A sweep A6-1, 8f-1)."""
    ship = App.ShipClass_Create("Gone")

    def handler(obj, evt):
        raise ValueError("an SDK handler raises 8f-1")

    ship.AddPythonFuncHandlerForInstance(App.ET_DELETE_OBJECT_PUBLIC,
                                         __name__ + "._deleted_handler_8f1")
    globals()["_deleted_handler_8f1"] = handler
    try:
        objects.broadcast_object_deleted(ship)
    finally:
        globals().pop("_deleted_handler_8f1", None)
    err = capsys.readouterr().err
    assert "ET_DELETE_OBJECT_PUBLIC -> Gone" in err
    assert "ValueError: an SDK handler raises 8f-1" in err
    assert "in handler" in err
    assert "NoneType: None" not in err


def test_the_name_index_prunes_dead_groups_when_one_is_added():
    """index_add drops the dead weakrefs its scan meets, so a name whose
    groups come and go holds only live entries (checkpoint A sweep A6-1,
    R-t8-1)."""
    name = "R-t8-1 index name"
    for _ in range(3):
        g = ObjectGroup()
        g.AddName(name)
        del g
        gc.collect()
    live = ObjectGroup()
    live.AddName(name)
    assert _h.object_groups_index_entries(name) == 1
    assert _h.object_groups_holding(name) == [live]


# ── A6-1 fix round 1 (I2): set_containing_set writes the row after the
# keep's drop, which may dealloc the old set and run its Python.

def test_set_containing_set_writes_the_row_after_the_old_sets_dealloc():
    """The old keep is the only reference to its referent (a plain object
    here: a SetClass is held by the id registry), whose __del__ grows the
    object table; the row write after the drop lands on the moved row."""
    obj = DamageableObject()
    h = _h.handle_of(obj)

    class _Dying:
        def __init__(self):
            self.mover = row_growth.Mover(0, h, DamageableObject)

        def __del__(self):
            self.mover._move()      # the object table grows: obj's row moves

    from engine.appc.sets import SetClass
    real = SetClass()
    assert _h.handle_of(real) is not None          # a Set row: its handle
    for new, want in ((real, _h.handle_of(real)), (None, -1)):
        old = _Dying()
        mover = old.mover
        _h.object_set_containing_set(obj, old)
        assert _h.combat_dump(h)["_containing_set"] == -2
        del old
        _h.object_set_containing_set(obj, new)       # the drop: __del__ runs
        assert mover.moved
        assert _h.object_containing_set(obj) is new
        assert _h.combat_dump(h)["_containing_set"] == want


class _DyingHook:
    """A plain object whose dealloc runs `hook()` (a dict entry's last
    reference: dropping it runs Python)."""

    def __init__(self, hook):
        self.hook = hook

    def __del__(self):
        self.hook()


def test_park_reads_the_moved_row_after_a_keep_store():
    """ships park_refs: storing the target's keep drops the old keep's last
    reference; its dealloc moves the ship's row and names a target
    subsystem on the moved row, which the park keeps."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    ship, target, sub = ShipClass(), ShipClass(), ShipSubsystem("Aimed")
    h = _h.handle_of(ship)
    mover = row_growth.Mover(0, h, DamageableObject)

    def hook():
        mover._move()
        # The moved row names the subsystem; its keep is dropped, so only
        # the park's own read of the row can keep it (T20 slice 20-G5b: the
        # family put, not the deleted generic combat_set_ref, writes it).
        ship_members.put(ship, _target_subsystem=sub)
        ship.__dict__.pop("_target_subsystem_keep", None)
    # The row names the target (the family put keeps it); then the keep is
    # the hook, whose drop the park's own keep store makes.
    ship_members.put(ship, _target=target)
    ship.__dict__["_target_keep"] = _DyingHook(hook)
    native_combat._take_back_rows([h])
    native_combat.drain()
    assert mover.moved and _h.handle_of(ship) is None
    assert ship.__dict__["_target_keep"] is target
    assert ship.__dict__.get("_target_subsystem_keep") is sub


def test_park_keeps_its_stores_in_the_dict_it_read_when_a_keep_drop_replaces_it():
    """ships park_refs: storing the target's keep drops the old keep's last
    reference, and its dealloc REPLACES the ship's instance dict (the old
    one's last owner gone). The park holds the dict it read, so its later
    reads and stores (the target subsystem's keep, the consumers' keep and
    side list) meet a live dict: no crash, the keeps copied before the
    replacement read as before, and the unpark puts every reference and
    consumer back on the row (20-M M3, FN-1). (Where the later stores land
    after the replacement is the next test's.)

    NOT mutation-provable: without the hold those reads and stores meet a
    freed dict, undefined behaviour that may or may not crash here (like
    20-Xa's launches_stale, 89c731e99). The test pins the shape the hold
    makes safe, not the hold."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import SensorSubsystem, ShipSubsystem
    ship, target = ShipClass(), ShipClass()
    aimed, consumer = ShipSubsystem("Aimed"), SensorSubsystem("Consumer")
    h = _h.handle_of(ship)
    state = {}

    def hook():
        state["old"] = id(ship.__dict__)
        ship.__dict__ = dict(ship.__dict__)
    ship_members.put(ship, _target=target, _target_subsystem=aimed,
                     _powered_consumers=(consumer,))
    ship.__dict__["_target_keep"] = _DyingHook(hook)
    native_combat._take_back_rows([h])
    native_combat.drain()
    assert _h.handle_of(ship) is None
    assert "old" in state and id(ship.__dict__) != state["old"]
    assert ship.__dict__["_target_keep"] is target
    assert ship.__dict__["_target_subsystem_keep"] is aimed
    assert ship.GetTarget() is target
    _row_unpushed(ship)
    row = _h.combat_dump(_h.handle_of(ship))
    assert row["ship_target"] == _h.handle_of(target)
    assert row["_target_subsystem"] == _h.handle_of(aimed)
    assert row["_powered_consumers"] == [_h.handle_of(consumer)]


def test_park_stores_after_a_dict_replacement_land_in_the_new_dict():
    """ships park_refs: the target keep's store drops the old keep, whose
    dealloc REPLACES the ship's instance dict. The park reads the dict
    again after that store (as unpark does), so its later stores land in
    the dict the ship now has: the target subsystem's keep (the row named
    it, its keep had gone: a kernel write's shape) and the consumers' side
    list, which the PARKED reads answer from (hygiene 5.1, 20-M m-3)."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import SensorSubsystem, ShipSubsystem
    ship, target = ShipClass(), ShipClass()
    aimed, consumer = ShipSubsystem("Aimed"), SensorSubsystem("Consumer")
    h = _h.handle_of(ship)
    state = {}

    def hook():
        state["old"] = ship.__dict__
        ship.__dict__ = dict(ship.__dict__)
    ship_members.put(ship, _target=target, _target_subsystem=aimed,
                     _powered_consumers=(consumer,))
    ship.__dict__.pop("_target_subsystem_keep")
    ship.__dict__.pop("_powered_consumers_unnamed", None)
    ship.__dict__["_target_keep"] = _DyingHook(hook)
    native_combat._take_back_rows([h])
    native_combat.drain()
    assert _h.handle_of(ship) is None
    assert ship.__dict__ is not state["old"]
    assert ship.__dict__.get("_target_subsystem_keep") is aimed
    assert ship.__dict__.get("_powered_consumers_unnamed") == [consumer]
    assert ship_members.get(ship, "_target_subsystem") is aimed
    assert ship_members.get(ship, "_powered_consumers") == (consumer,)


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
@pytest.mark.parametrize("entry", ["keep", "side"])
def test_park_holds_the_consumers_entries_across_its_list_allocation(entry):
    """ships park_refs: the consumers' keep and side list are held before
    the park allocates its members list. A collection run by that
    allocation finalises garbage that drops the entry the park reads from
    the ship's dict (its last reference): the keep (a named consumer,
    taken whole), or the side list (an unnamed one, its keep gone first).
    The park still builds the members from it and stores both back, and
    the parked and unparked reads answer the consumer (hygiene 5.1, 20-M
    m-3; CPA-66)."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import SensorSubsystem
    ship, target = ShipClass(), ShipClass()
    consumer = SensorSubsystem("Consumer") if entry == "keep" else object()
    name = {"keep": "_powered_consumers_keep",
            "side": "_powered_consumers_unnamed"}[entry]
    h = _h.handle_of(ship)
    state = {}

    class _DropsTheEntry:
        def __init__(self):
            self.me = self      # a cycle: only a collection finalises it

        def __del__(self):
            # The entry's holders as it is dropped: the dict, `v`, the
            # call's argument, and the park's `side` / `kept` hold once
            # the park has read it. Without that last one the collection
            # ran before the read, and the keep case would pass anyway
            # (its members rebuilt from the consumer's row).
            v = ship.__dict__.get(name)
            state["refs"] = sys.getrefcount(v) if v is not None else 0
            state["dropped"] = ship.__dict__.pop(name, None) is not None

    def hook():
        # Run during the target keep's store, before the consumers: the
        # garbage made, then the next allocation (the members list) collects.
        _DropsTheEntry()
        gc.set_threshold(1)
        gc.enable()
    ship_members.put(ship, _target=target, _powered_consumers=(consumer,))
    if entry == "side":
        assert ship.__dict__[name] == [consumer]
        del ship.__dict__["_powered_consumers_keep"]
    ship.__dict__["_target_keep"] = _DyingHook(hook)
    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.collect()
    gc.disable()
    try:
        native_combat._take_back_rows([h])
        native_combat.drain()
    finally:
        gc.disable()
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
    assert state.get("dropped") is True
    assert state.get("refs") == 4, "dropped before the park held it"
    assert _h.handle_of(ship) is None
    assert ship.__dict__.get("_powered_consumers_keep") == (consumer,)
    assert ship.__dict__.get("_powered_consumers_unnamed") == [consumer]
    assert ship_members.get(ship, "_powered_consumers") == (consumer,)
    _row_unpushed(ship)
    assert ship_members.get(ship, "_powered_consumers") == (consumer,)


def test_unpark_reads_the_moved_row_after_the_ship_references():
    """objects unpark: unpark_refs' side-list store drops an old entry's
    last reference; its dealloc moves the row and writes its set handle,
    which unpark then re-derives on the moved row."""
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    ship, sub, pset = ShipClass(), ShipSubsystem("P"), SetClass()
    _h.object_set_containing_set(ship, pset)
    ship_members.put(ship, _powered_consumers=(sub,))
    native_combat._take_back_rows([_h.handle_of(ship)])
    native_combat.drain()
    # The Mover is made BEFORE the native call (A9d fix round 1 re-review):
    # made inside the callout, its prepare() would shrink the table after
    # unpark took its row pointer, and the block unpark holds would not be
    # among the addresses the growth must leave. The parked ship has no row
    # yet, so the Mover watches a peer row of the same table: one vector,
    # so the ship's row moves when the peer's does.
    peer = DamageableObject()
    mover = row_growth.Mover(0, _h.handle_of(peer), DamageableObject)
    state = {}

    def hook():
        h = _h.handle_of(ship)
        state["held"] = _h.combat_row_address(h)
        mover._move()
        state["now"] = _h.combat_row_address(h)
        # The moved row's set handle -2 (a set with no row: the set doors'
        # own write), the keep left pset: unpark re-derives from the keep
        # (T20 slice 20-G5b: the generic combat_set_ref is gone).
        from engine.appc.sets import SetClass as _Set
        _h.object_set_containing_set(ship, _Set.__new__(_Set))
        ship.__dict__["_containing_set_keep"] = pset
        assert _h.combat_dump(h)["_containing_set"] == -2
    side = ship.__dict__["_powered_consumers_unnamed"]
    ship.__dict__["_powered_consumers_unnamed"] = [object(), _DyingHook(hook)]
    del side
    # The row made and bound (unpark runs) with nothing pushed after it:
    # registration's push would re-derive the set handle on its own.
    _row_unpushed(ship)
    assert mover.moved and state["now"] != state["held"]
    assert _h.combat_dump(_h.handle_of(ship))["_containing_set"] == \
        _h.handle_of(pset)


def test_unpark_writes_the_moved_row_after_the_targets_truth_test():
    """ships unpark_refs: the kept target's truth test runs its __bool__,
    which moves the ship's row; the references and `has_target` are
    written to the moved row (checkpoint A sweep A9a item 2)."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem
    state = {}

    class Target(ShipClass):
        def __bool__(self):
            if state.get("armed"):
                state["armed"] = False
                h = _h.handle_of(ship)
                state["held"] = _h.combat_row_address(h)
                state["mover"]._move()
                state["now"] = _h.combat_row_address(h)
            return False

    ship, target, sub = ShipClass(), Target(), ShipSubsystem("Aimed")
    h = _h.handle_of(ship)
    ship_members.put(ship, _target=target)    # ship_target, has_target 1
    native_combat._take_back_rows([h])
    native_combat.drain()
    assert ship.__dict__["_target_keep"] is target
    # Named while parked: only the unpark's own write puts it on the row.
    ship.__dict__["_target_subsystem_keep"] = sub
    # Made BEFORE the native call, on a peer row of the ship's table (the
    # parked ship has none yet): see the unpark test above.
    peer = DamageableObject()
    state["mover"] = row_growth.Mover(0, _h.handle_of(peer), DamageableObject)
    state["armed"] = True
    _row_unpushed(ship)
    assert state["mover"].moved and state["now"] != state["held"]
    row = _h.combat_dump(_h.handle_of(ship))
    assert row["has_target"] == 0
    assert row["ship_target"] == _h.handle_of(target)
    assert row["_target_subsystem"] == _h.handle_of(sub)


def _parked_ship_with_target(target_cls_body):
    """A parked ShipClass whose kept target is an instance of a ShipClass
    subclass with `target_cls_body` as its `__bool__`."""
    from engine.appc.ships import ShipClass

    class Target(ShipClass):
        __bool__ = target_cls_body

    ship, target = ShipClass(), Target()
    h = _h.handle_of(ship)
    ship_members.put(ship, _target=target)    # ship_target, has_target 1
    native_combat._take_back_rows([h])
    native_combat.drain()
    assert ship.__dict__["_target_keep"] is target
    return ship, target


def test_unpark_reads_the_dict_the_ship_has_after_the_targets_truth_test():
    """ships unpark_refs: the kept target's `__bool__` REPLACES the ship's
    instance dict (the old one may be freed). The references are read from
    the dict the ship has after the test, never the one fetched before it
    (checkpoint A sweep A9a fix round 1, M1)."""
    from engine.appc.subsystems import ShipSubsystem
    state = {}

    def _bool(self):
        if state.get("armed"):
            state["armed"] = False
            old = ship.__dict__
            state["old"] = old           # kept alive: the stale read is a
            new = dict(old)              # wrong answer here, not a crash
            del new["_target_keep"]
            new["_target_subsystem_keep"] = sub
            ship.__dict__ = new
        return True

    ship, target = _parked_ship_with_target(_bool)
    sub = ShipSubsystem("Aimed")
    state["armed"] = True
    _row_unpushed(ship)
    assert "old" in state and ship.__dict__ is not state["old"]
    row = _h.combat_dump(_h.handle_of(ship))
    assert row["ship_target"] == -1 and row["has_target"] == 0
    assert row["_target_subsystem"] == _h.handle_of(sub)


def test_a_failed_truth_test_leaves_no_error_and_reads_no_target():
    """A raising `__bool__` reads "no target"; its error is cleared at once
    (nothing after it runs with an error set) and never reaches the caller."""
    state = {}

    def _bool(self):
        if state.get("armed"):
            state["armed"] = False
            raise ZeroDivisionError("truth")
        return True

    ship, target = _parked_ship_with_target(_bool)
    state["armed"] = True
    _row_unpushed(ship)
    row = _h.combat_dump(_h.handle_of(ship))
    assert row["has_target"] == 0
    assert row["ship_target"] == _h.handle_of(target)


def test_a_park_inside_the_unparks_truth_test_keeps_its_record():
    """objects unpark: the kept target's `__bool__` takes the new row back
    (the ship is parked AGAIN, inside its own unpark). That park's record
    is the ship's only copy of its members: unpark must not delete it when
    it returns (checkpoint A sweep A9c)."""
    state = {}

    def _bool(self):
        if state.get("armed"):
            state["armed"] = False
            state["h"] = h = _h.handle_of(ship)
            native_combat._take_back_rows([h])
        return True

    ship, target = _parked_ship_with_target(_bool)
    ship.SetScale(3.5)
    ship.SetHidden(1)
    assert _h.handle_of(ship) is None
    state["armed"] = True
    try:
        _row_unpushed(ship)
    except (ValueError, RuntimeError, KeyError):
        pass          # the registration's own later steps met the lost row
    assert state["h"] is not None and _h.handle_of(ship) is None
    native_combat.drain()
    assert ship.GetScale() == 3.5
    assert ship.IsHidden() == 1
    assert ship.__dict__["_target_keep"] is target


def test_the_dying_edge_reads_the_moved_row_after_the_thresholds_float(monkeypatch):
    """SetDying's "was it dying" read: the threshold's float() runs Python
    that moves the row and shortens the object's life; the life is read
    from the moved row, so the object was dying already and SetDying(0)
    (still dying by its life) marks no edge (checkpoint A sweep A9a item 2)."""
    from engine.appc import contact_refresh
    from engine.appc import objects as objects_mod
    o = DamageableObject()
    h = _h.handle_of(o)
    mover = row_growth.Mover(objects_mod.DYING_THRESHOLD, h, DamageableObject)

    class Threshold:
        def __float__(self):
            first = not mover.moved
            value = float(mover)
            if first:
                _h.object_set_members(o, _life_time=1.0)
            return value

    marks = []
    monkeypatch.setattr(contact_refresh, "mark_dirty", marks.append)
    monkeypatch.setattr(objects_mod, "DYING_THRESHOLD", Threshold())
    o.SetDying(0)
    assert mover.moved
    assert marks == []


def test_object_init_drops_the_keep_after_the_scalars_then_reads_the_moved_row():
    """M1 (A6-1 fix round 1): the deleted body's order -- the scalars
    (`_containing_set = -1` among them) written before the keep's drop, so
    a dealloc that drop runs reads a row naming no set; the members after
    it land on the row that dealloc moved."""
    o = DamageableObject()
    h = _h.handle_of(o)
    o.SetTargetable(0)
    mover = row_growth.Mover(0, h, DamageableObject)
    seen = []

    def hook():
        seen.append((_h.combat_dump(h)["_containing_set"],
                     _h.combat_dump(h)["_radius"]))
        mover._move()
    o.SetRadius(4.0)
    _h.object_set_containing_set(o, _DyingHook(hook))
    _h.object_init(o, "object")
    assert seen == [(-1, 0.0)]
    assert mover.moved
    assert o.IsTargetable() == 1
