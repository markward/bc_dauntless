"""Native App layer Stage 3e Task 2 (spec 2026-11-14-native-app-stage3e-close
§2.3, §2.7, §3; our design, Appc contract): the per-class row flags are
isinstance facts computed at registration, `has_shields` is derived in C++
from the row's `_max_shields`, and a foreign condition watcher or a class
(other than Torpedo) hiding a mirrored field raises instead of silently
making a row the native chain cannot stand in for.

The facts must reproduce, for every stock class, what the deleted
`implements()` flags answered (recon §2's class scan): the scan below
re-computes the old formulas independently and compares."""
from tests.helpers import watcher_members
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402

#: The flags Stage 3e deleted: no row may carry them any more.
DELETED_FLAGS = ("has_sensor_getter", "has_cloak_getter",
                 "has_real_get_shields", "has_real_is_dead",
                 "has_parent_ship_getter", "dmg_ship")


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _dump(obj):
    return _h.combat_dump(handle_of(obj))


def _mro_defines(cls, name):
    """The deleted flags' own test: implements(), re-typed here."""
    return any(name in k.__dict__ for k in cls.__mro__)


def _old_object_flags(cls):
    """What _flags answered for an Object row before Stage 3e."""
    return {
        "has_sensor_getter": int(_mro_defines(cls, "GetSensorSubsystem")),
        "has_cloak_getter": int(
            getattr(cls, "GetCloakingSubsystem", None) is not None),
        "has_real_is_dead": int(_mro_defines(cls, "IsDead")),
        "has_real_get_shields": int(_mro_defines(cls, "GetShields")),
    }


def _ship(name, hardpoint):
    ship = App.ShipClass_Create(name)
    mod_name = "ships.Hardpoints." + hardpoint
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    return ship


def _stock_objects():
    from engine.appc.ai import ProximityCheck_Create
    from engine.appc.nebula import MetaNebula_Create
    from engine.appc.objects import DamageableObject
    from engine.appc.placement import Waypoint_Create
    from engine.appc.planet import Planet_Create, Sun_Create
    from engine.rocks.rock import RockClass_Create
    return {
        "ShipClass": (App.ShipClass_Create("Facts Ship"), 1, 1, 0),
        "rock": (RockClass_Create(2.0, seed="facts", name="Facts Rock"),
                 1, 1, 1),
        "DamageableObject": (DamageableObject(), 0, 1, 0),
        "Planet": (Planet_Create(100.0, ""), 0, 0, 0),
        "Sun": (Sun_Create(500.0, 50.0, 10.0), 0, 0, 0),
        "MetaNebula": (MetaNebula_Create(), 0, 0, 0),
        "Waypoint": (Waypoint_Create("Facts Waypoint", "nowhere"), 0, 0, 0),
        "ProximityCheck": (ProximityCheck_Create(), 0, 0, 0),
    }


def test_object_rows_carry_the_isinstance_facts():
    for name, (obj, ship, damageable, rock) in _stock_objects().items():
        assert type(obj).__name__ == ("ShipClass" if name == "rock"
                                      else name)
        row = _dump(obj)
        assert row["is_ship_class"] == ship, name
        assert row["is_damageable"] == damageable, name
        assert row["is_rock"] == rock, name
        for flag in DELETED_FLAGS:
            assert flag not in row, (name, flag)


def test_the_facts_equal_the_old_flags_for_every_stock_object_class():
    """recon §2: in stock, has_sensor_getter / has_cloak_getter /
    has_real_get_shields (and dmg_ship) are exactly is_ship_class, and
    has_real_is_dead is exactly isinstance(DamageableObject). Over every
    engine ObjectClass, so a new class breaking the collapse fails here."""
    from tests.unit.test_native_combat_mirror import (_all_subclasses,
                                                      _registered_bases)
    from engine.appc.objects import DamageableObject, ObjectClass
    from engine.appc.ships import ShipClass
    _registered_bases()                     # imports every engine module
    seen = 0
    for cls in _all_subclasses(ObjectClass):
        if not cls.__module__.startswith("engine."):
            continue
        old = _old_object_flags(cls)
        ship = int(issubclass(cls, ShipClass))
        assert old["has_sensor_getter"] == ship, cls
        assert old["has_cloak_getter"] == ship, cls
        assert old["has_real_get_shields"] == ship, cls
        assert old["has_real_is_dead"] == int(
            issubclass(cls, DamageableObject)), cls
        seen += 1
    assert seen > 20


def test_subsystem_rows_have_no_parent_ship_flag_and_a_leaf_or_aggregate():
    from engine.appc.subsystems import iter_subsystems
    from engine.appc.weapon_subsystems import WeaponSystem
    kinds = set()
    for name, hp in (("Facts Galaxy", "galaxy"), ("Facts Vorcha", "vorcha"),
                     ("Facts Warbird", "warbird")):
        ship = _ship(name, hp)
        for sub in iter_subsystems(ship):
            row = _dump(sub)
            for flag in DELETED_FLAGS:
                assert flag not in row, (type(sub).__name__, flag)
            assert row["dmg_class"] == int(isinstance(sub, WeaponSystem))
            kinds.add(type(sub).__name__)
    assert {"PhaserSystem", "PhaserBank", "TorpedoSystem", "TorpedoTube",
            "TractorBeamSystem", "PulseWeaponSystem", "ShieldSubsystem",
            "SensorSubsystem", "CloakingSubsystem", "HullSubsystem",
            "PowerSubsystem", "ImpulseEngineSubsystem"} <= kinds, kinds


def test_register_refuses_a_subsystem_row_for_a_non_ship_subsystem():
    class NotASubsystem:
        pass
    with pytest.raises(TypeError):
        nc.register(NotASubsystem(), "Subsystem")


def test_dmg_python_and_the_python_flag_pushers_are_gone():
    for name in ("DMG_PYTHON", "COND_WATCH_FOREIGN", "push_has_shields",
                 "_has_shields_flag", "_dmg_ship"):
        assert not hasattr(nc, name), name


# ── has_shields: derived in C++ from _max_shields (spec §2.3) ───────────────

def _shields():
    from engine.appc.subsystems import ShieldSubsystem
    return ShieldSubsystem("Facts Shields")


def test_has_shields_follows_max_shields_writes():
    s = _shields()
    assert _dump(s)["has_shields"] == s.HasShields() == 0
    s.SetMaxShields(3, 40.0)
    assert _dump(s)["has_shields"] == s.HasShields() == 1
    for face in range(s.NUM_SHIELDS):
        s.SetMaxShields(face, 0.0)
    assert _dump(s)["has_shields"] == s.HasShields() == 0
    _sm.put(s, _max_shields=[0.0, 0.0, 0.0, 0.0, 0.0, 2.5])
    assert _dump(s)["has_shields"] == s.HasShields() == 1
    _sm.put(s, _max_shields=[0.0] * s.NUM_SHIELDS)
    assert _dump(s)["has_shields"] == s.HasShields() == 0
    # sum > 0, not any > 0: a negative face cancels.
    _sm.put(s, _max_shields=[5.0, -5.0, 0.0, 0.0, 0.0, 0.0])
    assert _dump(s)["has_shields"] == s.HasShields() == 0
    _sm.put(s, _max_shields=[5.0, -4.0, 0.0, 0.0, 0.0, 0.0])
    assert _dump(s)["has_shields"] == s.HasShields() == 1
    # A plain left-to-right float sum, never a compensated one (math.fsum
    # answers 1.0 here): 1e16 + 1.0 rounds back to 1e16.
    _sm.put(s, _max_shields=[1e16, 1.0, -1e16, 0.0, 0.0, 0.0])
    assert _dump(s)["has_shields"] == s.HasShields() == 0


def test_has_shields_at_resync_is_derived_too():
    nc.reset()
    s = _shields()
    s.SetMaxShields(0, 7.0)                 # before the mirror is live
    nc.configure({})
    assert _dump(s)["has_shields"] == 1


def test_a_patched_has_shields_does_not_move_the_row(monkeypatch):
    """Appc contract: the flag is the class's fact, not the instance's or
    a patched method's answer."""
    from engine.appc.subsystems import ShieldSubsystem
    s = _shields()
    s.HasShields = lambda: 1
    s.SetMaxShields(0, 0.0)
    assert _dump(s)["has_shields"] == 0
    monkeypatch.setattr(ShieldSubsystem, "HasShields", lambda self: 0)
    s.SetMaxShields(0, 9.0)
    assert _dump(s)["has_shields"] == 1


def test_has_shields_is_not_writable_from_python():
    """No Python writer names the fact: it is no record member (the raw
    member write cannot reach it) and no generic row writer is left (T20
    slice 20-G5b; tests/unit/test_p2_exit.py clause 2). Only the shield
    setters write it."""
    s = _shields()
    assert "has_shields" not in _h.subsystem_member_names()
    assert not [n for n in dir(_h)
                if n.startswith(("combat_set_", "combat_get_"))]
    assert _dump(s)["has_shields"] == 0


def test_a_bad_max_shields_write_still_raises_and_changes_nothing():
    s = _shields()
    s.SetMaxShields(1, 3.0)
    with pytest.raises(ValueError):     # float("x"), before any write
        s.SetMaxShields(2, "x")
    assert _dump(s)["has_shields"] == 1
    assert _sm.get(s, '_max_shields')[1] == 3.0
    assert _sm.get(s, '_max_shields')[2] == 0.0


# ── Condition watchers: plain FloatRangeWatcher or None (spec §2.7) ─────────

def _sensor():
    from engine.appc.subsystems import SensorSubsystem
    s = SensorSubsystem("Facts Sensors")
    s.SetMaxCondition(100.0)
    return s


def test_plain_watchers_and_none_are_accepted():
    """A fresh subsystem's condition watcher slot is None (the record's
    -2); the one GetConditionWatcher makes is adopted, its check count the
    record's (C runtime phase 2 Task 10 fix round 1)."""
    import _dauntless_host as _hh
    s = _sensor()
    assert s.__dict__["_condition_watcher"] is None
    assert _hh.combat_dump(_hh.handle_of(s))["cond_watch_checks"] == -2
    w = s.GetConditionWatcher()
    assert watcher_members.get(w)["cond_owner"] is s
    assert _hh.combat_dump(_hh.handle_of(s))["cond_watch_checks"] == 0

# ── A refused registration (spec §3, §2.5) ──────────────────────────────────
# Registration once refused a class HIDING a mirrored field behind its own
# attribute (`_hidden_fields`): that refusal went with the descriptors in
# T20 slice 20-G1 (decision G1-5) -- no descriptor is left to hide, and a
# subclass attribute of a record member's name is simply never read (the
# tests below; Ruling OVR-1). What registration still refuses before the row
# is a construction off the main thread, and it must leak nothing.

def _off_main_register(monkeypatch):
    """Registration sees another thread: THE main-thread test (C) is told
    no thread is the main one for exactly the constructor's register call
    (the C init before it runs as on the main thread, so the object gets
    as far as its transform slot; the constructor's clean-up after it runs
    on the main thread again)."""
    from tests.helpers import main_thread
    real = nc.register

    def register(obj, kind):
        main_thread.set_ident(-1)
        try:
            return real(obj, kind)
        finally:
            main_thread.restore()
    monkeypatch.setattr(nc, "register", register)


def test_a_refused_register_frees_the_transform_slot(monkeypatch):
    """Final fix wave (Task 2 minor): ObjectClass allocates its transform
    slot before register; a register that raises frees the slot again (at
    the next drain, as every slot free), instead of leaking it with no
    finalizer to release it. Simulated: the patched register alone sees
    another thread (a real off-main construction refuses earlier, before
    the slot)."""
    import gc
    from engine.appc.nebula import MetaNebula
    from engine.appc.objects import get_store
    store = get_store()
    gc.collect()
    nc.drain()
    before = store.live_count()
    _off_main_register(monkeypatch)
    for _ in range(3):
        # The refusal is register's own (the C init ran: the slot exists).
        with pytest.raises(RuntimeError,
                           match=r"native_combat\.register\(.*off the main thread"):
            MetaNebula()
    monkeypatch.undo()
    gc.collect()
    nc.drain()
    assert store.live_count() == before


# (The ref-hiding case -- a WarpEngineSubsystem subclass with a `_placement`
# property refused at register -- left with T20 slice 20-WE: no engine
# OwnedRef is left to hide; the placement is the warp engine's kind record's
# member and a subclass's property of that name is never read (tests/unit/
# test_warp_engine_native.py test_a_subclass_placement_property_is_never_
# called).)


def test_a_ship_class_defining_a_record_field_name_registers():
    """C runtime phase 2 Task 13: ShipClass's `_target_subsystem` is its
    native record's, no descriptor. A subclass defining that name hides
    nothing: it registers, and the App methods (C over the record) never
    read its attribute (Ruling OVR-1: native code ignores Python
    overrides)."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShipSubsystem

    class Defines(ShipClass):
        @property
        def _target_subsystem(self):
            return "the subclass's"

        @_target_subsystem.setter
        def _target_subsystem(self, value):
            raise AssertionError("never written")
    ship = Defines()
    assert handle_of(ship) is not None
    lock = ShipSubsystem("Lock")
    ship.SetTargetSubsystem(lock)
    assert ship.GetTargetSubsystem() is lock
    assert ship._target_subsystem == "the subclass's"


def test_torpedo_still_registers_row_less():
    from engine.appc.projectiles import Torpedo
    torp = Torpedo()
    assert handle_of(torp) is None
    assert nc._h.handle_of(torp) is None


# ── Stage 4b Task 7: the guard that replaces the reader contracts ───────────
#
# The native readers no longer check, per call, that an object's class
# resolves the App methods they reproduce to the engine bodies they mirror
# (spec 2026-11-15 §2.5; the Appc contract). For ENGINE classes that check
# is this test: every engine subclass of each reader's base inherits the
# body the native code reproduces, or is named in _COVERED with the reason
# the native value is still the Python one. A new engine override of one of
# these methods fails here.

def _reader_bodies():
    """{name: owner} per base: the base whose engine subclasses are scanned,
    and for each App method a native reader reproduces (the avoid scan, the
    near query, the target rating, FireScript, StartFiring) the engine class
    whose body it reads."""
    from engine.appc.ai import ArtificialIntelligence
    from engine.appc.objects import ObjectClass, PhysicsObjectClass
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import PoweredSubsystem, ShipSubsystem
    from engine.appc.weapon_subsystems import WeaponSystem
    from engine.core.ids import TGObject
    return {
        ObjectClass: {
            "GetRadius": ObjectClass, "GetWorldLocation": ObjectClass,
            "GetWorldRotation": ObjectClass, "GetWorldForwardTG": ObjectClass,
            "IsTypeOf": ObjectClass, "GetObjID": TGObject,
            "GetVelocityTG": PhysicsObjectClass,
            "GetAccelerationTG": PhysicsObjectClass,
            "GetPredictedPosition": ShipClass, "GetTarget": ShipClass},
        # FireScript's subsystem reads (position_tg, direction, obj_id,
        # subsystem_is_type_of) and StartFiring's own surface.
        ShipSubsystem: {
            "GetPositionTG": ShipSubsystem, "GetDirection": ShipSubsystem,
            "IsTypeOf": ShipSubsystem, "GetObjID": TGObject,
            "IsOn": PoweredSubsystem, "_add_target": WeaponSystem,
            "SetForceUpdate": WeaponSystem},
        # FireScript's PredictTargetLocation reads ahead of pCodeAI.GetShip().
        ArtificialIntelligence: {"GetShip": ArtificialIntelligence},
        # The rating's popularity stands in for GetClassObjectList(CT_SHIP).
        SetClass: {"GetClassObjectList": SetClass},
    }


#: (class, name) -> why the native value is still the Python one.
_COVERED = {
    # Its GetRadius is the trigger radius, not `_radius * _scale`; but
    # GetNearObjects never yields a ProximityCheck (planet._build_cand and
    # _near_objects_python skip them: test_native_near_objects.py::
    # test_get_near_objects_never_yields_a_proximity_check), so no native
    # reader meets one.
    ("ProximityCheck", "GetRadius"): "never a GetNearObjects result",
    # Row-less by design: its own GetVelocityTG returns a copy of
    # `_velocity`, the value the native read takes through the attribute.
    ("Torpedo", "GetVelocityTG"): "same value (a copy of _velocity)",
    # Explicit BC stubs (Stage 4d stubs: BC's Torpedo is a physics object;
    # ours derives from ObjectClass, so these were catch-all answers before
    # and are now stubs in Torpedo's own dict). No native reader reproduces
    # either for a Torpedo: PhysicsObjectClass_Cast(torpedo) is None, so
    # FireScript's forecast never reads them; GetPredictedPosition is native
    # for a ShipClass only (ship_forecast) and called otherwise; a Torpedo
    # has no `_acceleration`, so read_acceleration falls back to calling the
    # Python getter (the stub).
    ("Torpedo", "GetPredictedPosition"): "a BC stub; never native for a torpedo",
    ("Torpedo", "GetAccelerationTG"): "a BC stub; the native read calls it",
}


def test_a_torpedos_bc_stub_readers_are_never_read_natively():
    """The two Torpedo entries of _COVERED: FireScript's forecast never
    reaches a torpedo (the physics cast is None), and the native
    acceleration read declines for one, so the Python getter (the BC stub)
    answers, as it did through the catch-all."""
    from engine.appc.projectiles import Torpedo
    from engine.core import app_surface
    torp = Torpedo()
    assert App.PhysicsObjectClass_Cast(torp) is None
    assert app_surface.is_stub(Torpedo.__dict__["GetPredictedPosition"])
    assert app_surface.is_stub(Torpedo.__dict__["GetAccelerationTG"])
    assert _h.combat_ai_fire_read_acceleration(torp) is None


def test_every_engine_override_of_a_native_reader_is_covered():
    from tests.unit.test_native_combat_mirror import (_all_subclasses,
                                                      _registered_bases)
    _registered_bases()
    found = {}
    scanned = 0
    for base, bodies in _reader_bodies().items():
        for cls in _all_subclasses(base):
            if not cls.__module__.startswith("engine."):
                continue
            scanned += 1
            for name, owner in bodies.items():
                for klass in cls.__mro__:
                    if name in klass.__dict__:
                        # The owner's body, or one it inherits from above.
                        if klass is not owner and not issubclass(owner, klass):
                            found[(klass.__name__, name)] = klass
                        break
    assert scanned > 50, scanned
    assert set(found) == set(_COVERED), sorted(found)


def test_the_guard_catches_a_new_engine_override():
    """The scan above fails for an engine subclass overriding a reader."""
    from engine.appc.subsystems import ShipSubsystem

    class _PartMount(ShipSubsystem):
        def GetPositionTG(self):
            return None
    _PartMount.__module__ = "engine.appc.test_probe"
    try:
        with pytest.raises(AssertionError):
            test_every_engine_override_of_a_native_reader_is_covered()
    finally:
        del _PartMount
        import gc
        gc.collect()
