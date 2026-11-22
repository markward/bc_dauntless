"""The native combat mirror, written through from Python
(engine/appc/native_combat.py).

Every field the native sensor query reads is a descriptor that pushes each
write into the C++ mirror row of its object, so the mirror can never lag the
Python. These tests write each field through its PUBLIC API and read the row
back with combat_dump. Floats are compared by float.hex(): no tolerance.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import importlib
import math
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
from tests.helpers.subsystem_stage import tick_subsystem
from tests.helpers.rowless import forget_row  # noqa: E402



@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _load_hardpoint(ship, name, reload=True):
    mod_name = "ships.Hardpoints." + name
    if reload:
        App.g_kModelPropertyManager.ClearLocalTemplates()
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])
        else:
            importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _warbird(name="Warbird", reload=True):
    """A Warbird through the real hardpoint path: sensors AND a cloak."""
    ship = App.ShipClass_Create(name)
    _load_hardpoint(ship, "warbird", reload=reload)
    return ship


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


def _expected(value):
    """What the mirror holds for a Python value."""
    if value is None:
        return -1
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return value.hex()
    if isinstance(value, int):
        return value
    if isinstance(value, (set, frozenset)):     # an owned set: frozenset
        return sorted(value)
    if isinstance(value, (list, tuple)):        # an owned list: tuple
        return list(value)
    # A referenced object: its handle, or -2 when the mirror cannot name it.
    h = handle_of(value)
    return -2 if h is None else h


def _assert_mirrored(obj, field):
    # A field the row owns (Stage 3a, native_combat.OwnedField) has no
    # __dict__ entry: its attribute read is the row's value (so the check is
    # that the write reached the row and reads back).
    d = obj.__dict__
    from tests.helpers import obj_members
    from engine.appc.objects import ObjectClass
    if field == "_containing_set" and isinstance(obj, ObjectClass):
        value = obj.GetContainingSet()   # the native record's (Task 8)
    elif field in d:
        value = d[field]
    else:
        value = obj_members.get(obj, field)
    got = _dump(obj)[field]
    if isinstance(value, float):
        got = float(got).hex()
    assert got == _expected(value), (
        f"{type(obj).__name__}.{field}: mirror {got!r} != python {value!r}")


def test_every_sensor_field_writes_through():
    nc.configure({})
    assert nc._enabled
    ship = _warbird()
    other = _warbird("Other", reload=False)
    sensors = ship.GetSensorSubsystem()
    cloak = ship.GetCloakingSubsystem()
    assert sensors is not None and cloak is not None

    # The class facts (isinstance, Stage 3e).
    row = _dump(ship)
    assert row["is_ship_class"] == 1 and row["is_damageable"] == 1
    assert row["is_rock"] == 0 and row["is_meta_nebula"] == 0
    assert row["obj_id"] == ship.GetObjID()
    assert _dump(sensors)["power_kind"] == 0      # a PoweredSubsystem

    # Object references and the property row (registered lazily).
    for field in ("_sensor_subsystem", "_cloaking_subsystem", "_hull"):
        _assert_mirrored(ship, field)
        assert _dump(ship)[field] != -1
    for field in ("_parent_ship", "_property"):
        _assert_mirrored(sensors, field)
        assert _dump(sensors)[field] != -1
    prop = sensors.GetProperty()
    assert _h.combat_dump(_slot(prop))["MaxCondition"] == float(
        prop.GetMaxCondition())
    assert _h.combat_dump(_slot(prop))["MaxCondition_set"] == 1

    phasers = ship.GetPhaserSystem()
    child = phasers.GetChildSubsystem(0)
    _assert_mirrored(child, "_parent_subsystem")
    assert _dump(child)["_parent_subsystem"] == _slot(phasers)

    # Object fields.
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "native_mirror_set")
    try:
        pSet.AddObjectToSet(ship, "Warbird")
        _assert_mirrored(ship, "_containing_set")
        ship.SetRadius(3.25)
        _assert_mirrored(ship, "_radius")
        ship.SetScale(1.5)
        _assert_mirrored(ship, "_scale")
        ship.SetLifeTime(12.5)
        _assert_mirrored(ship, "_life_time")
        ship.SetDying(1)
        _assert_mirrored(ship, "_dying")
    finally:
        App.g_kSetManager.DeleteSet("native_mirror_set")

    # Damage, repair, max condition, disable threshold, destroyed.
    sensors.SetCondition(sensors.GetMaxCondition() * 0.375)
    _assert_mirrored(sensors, "_condition")
    sensors.SetMaxCondition(_sm.get(sensors, '_max_condition') * 2.0)
    _assert_mirrored(sensors, "_max_condition")
    _assert_mirrored(sensors, "_condition")
    sensors.Repair(10.0)
    _assert_mirrored(sensors, "_condition")
    sensors.SetDisabledPercentage(0.6)
    _assert_mirrored(sensors, "_disabled_percentage")
    sensors.SetRadius(0.75)
    _assert_mirrored(sensors, "_radius")

    # Radiation outage: start, then end.
    from engine.appc.radiation import RadiationDriver

    class _Rng:
        def random(self):
            return 0.0

        def choice(self, pool):
            return sensors if sensors in pool else pool[0]

        def uniform(self, a, b):
            return a

    drv = RadiationDriver(sample_for=lambda s: None, rng=_Rng())
    drv._maybe_start_outage(ship, 1.0e9, 1.0)
    assert sensors._radiation_out is True
    _assert_mirrored(sensors, "_radiation_out")
    drv.reset()
    assert sensors._radiation_out is False
    _assert_mirrored(sensors, "_radiation_out")

    # A power-plant draw rewrites _power_factor.
    from engine.core.loop import TICK_DELTA
    sensors.SetPowerPercentageWanted(0.5)
    plant = ship.GetPowerSubsystem()
    for _ in range(3):
        tick_subsystem(plant, TICK_DELTA)
    _assert_mirrored(sensors, "_power_factor")

    # Base range (SetupProperties and the nebula runtime both use the setter).
    sensors.SetBaseSensorRange(1234.5)
    _assert_mirrored(sensors, "_base_sensor_range")

    # Known objects: add, remove, and the player-left-the-set clear.
    sensors.AddKnownObject(other)
    _assert_mirrored(sensors, "_known_objects")
    assert _dump(sensors)["_known_objects"] == [other.GetObjID()]
    sensors.RemoveKnownObject(other)
    _assert_mirrored(sensors, "_known_objects")
    assert _dump(sensors)["_known_objects"] == []

    # Probes: appended in place, then pruned (rebound) on read.
    sensors.AddProbe(other.GetObjID())
    sensors.AddProbe(987654321)                # resolves to nothing
    _assert_mirrored(sensors, "_probe_ids")
    assert _dump(sensors)["_probe_ids"] == [other.GetObjID(), 987654321]
    sensors.probes()
    _assert_mirrored(sensors, "_probe_ids")
    assert _dump(sensors)["_probe_ids"] == [other.GetObjID()]

    # Cloak, driven to cloaked.
    cloak.StartCloaking()
    _assert_mirrored(cloak, "_cloak_state")
    for _ in range(int(_sm.get(cloak, '_transition_duration') / TICK_DELTA) + 2):
        tick_subsystem(cloak, TICK_DELTA)
    assert cloak.IsCloaked()
    _assert_mirrored(cloak, "_cloak_state")

    # Destroyed last: it fires the destroyed machinery.
    sensors.SetDestroyed(1)
    _assert_mirrored(sensors, "_destroyed")


def test_known_objects_clear_when_player_leaves_set(monkeypatch):
    nc.configure({})
    from engine.appc import sensor_contacts
    ship = _warbird()
    other = _warbird("Other", reload=False)
    sensors = ship.GetSensorSubsystem()
    sensors.AddKnownObject(other)
    assert _dump(sensors)["_known_objects"] == [other.GetObjID()]
    monkeypatch.setattr(sensor_contacts, "current_player", lambda: ship)
    sensor_contacts.on_exited_set(None, ship)
    assert sensors._known_objects == frozenset()     # owned: a frozenset
    assert _dump(sensors)["_known_objects"] == []


def test_property_max_condition_shared_template():
    nc.configure({})
    from engine.appc.properties import SensorProperty
    from engine.appc.subsystems import SensorSubsystem
    prop = SensorProperty("Sensor Array")
    a, b = SensorSubsystem("A"), SensorSubsystem("B")
    a.SetProperty(prop)
    b.SetProperty(prop)
    assert _dump(a)["_property"] == _dump(b)["_property"] == _slot(prop)
    a.GetProperty().SetMaxCondition(300)
    for sub in (a, b):
        row = _h.combat_dump(_dump(sub)["_property"])
        assert row["MaxCondition"] == 300.0
        assert row["MaxCondition_set"] == 1
        assert sub.GetMaxCondition() == 300.0


def test_rock_reclassify_pushes():
    nc.configure({})
    from engine.rocks.rock import maybe_become_rock, RockClass_Create
    ship = App.ShipClass_Create("Rock 1")
    assert _dump(ship)["is_rock"] == 0
    ship.SetGenus(App.GENUS_ASTEROID)
    assert maybe_become_rock(ship)
    assert _dump(ship)["is_rock"] == 1
    rock = RockClass_Create(2.0, name="Rock 2")
    assert _dump(rock)["is_rock"] == 1


def test_finalize_unregisters():
    from engine.appc.subsystems import SensorSubsystem
    from engine.appc.objects import ObjectClass
    from engine.core import ids
    sub = SensorSubsystem("Gone")
    obj = ObjectClass()
    handles = [_slot(sub), _slot(obj)]
    for o in (sub, obj):
        ids.unregister(o.GetObjID())
    del sub, obj, o
    gc.collect()
    # Recorded by the finalizers, freed at the next drain point (spec
    # 2026-11-03-kernels-off-the-lock, ruling R2).
    nc.drain()
    for h in handles:
        with pytest.raises(ValueError):
            _h.combat_dump(h)


def test_stale_handle_after_clear_unregisters_silently():
    """R2: after a test's combat_clear() every handle is stale. The
    finalizer's unregister fails quietly (at the drain); a push RAISES the
    binding's ValueError and keeps the handle (Stage 3e Task 4: a stale
    handle is the test's bug, never a reason to drop the row), so a test
    calls forget_rows first, as the conftest does."""
    nc.configure({})
    from engine.appc.subsystems import SensorSubsystem
    from engine.core import ids
    sub = SensorSubsystem("Stale")
    # The owned condition scalars (Stage 3d) live only in the row: a clear
    # without forget_rows would lose them, so the stale-push half of this
    # test is the object forget_rows released (its contract, our design).
    nc.forget_rows()
    _h.combat_clear()
    sub.SetCondition(0.5)                       # must not raise
    assert handle_of(sub) is None
    sub.SetBaseSensorRange(10.0)                # no slot: no push at all
    other = SensorSubsystem("Stale 2")
    h = handle_of(other)
    _h.combat_clear()
    with pytest.raises(ValueError):
        other.SetBaseSensorRange(10.0)
    assert handle_of(other) == h        # no drop
    ids.unregister(other.GetObjID())
    del other
    gc.collect()                                # finalizer records it
    nc.drain()                                  # the drain swallows it


def test_configure_audit_values():
    """configure() makes the mirror live and reads only the audit (there
    is no switch since Stage 3b: tests/unit/test_switch_deleted.py)."""
    nc.configure({})
    assert nc._enabled and not nc.audit_enabled()
    nc.configure({"DAUNTLESS_NATIVE_AUDIT": "1"})
    assert nc._enabled and nc.audit_enabled()
    nc.configure({})
    assert nc._enabled and not nc.audit_enabled()


def test_game_loop_makes_the_mirror_live():
    from engine.core.loop import GameLoop
    nc._unconfigure()
    assert not nc._enabled
    GameLoop()
    assert nc._enabled
    nc._require_live()


def test_self_check_passes_on_this_interpreter():
    assert nc._self_check() is None


def test_self_check_names_the_mismatch(monkeypatch):
    real = math.dist
    monkeypatch.setattr(math, "dist",
                        lambda a, b: math.nextafter(real(a, b), math.inf))
    nc._unconfigure()
    with pytest.raises(RuntimeError, match="dist3"):
        nc.configure({})
    assert not nc._enabled
    reason = nc._self_check()
    assert reason is not None and "dist3" in reason


def test_failed_self_check_leaves_the_audit_off(monkeypatch):
    """DAUNTLESS_NATIVE_AUDIT=1 on an interpreter whose math.dist differs:
    configure raises and the audit stays off -- else GameLoop.tick audits
    never-pushed rows every tick and records every field as a failure."""
    real = math.dist
    monkeypatch.setattr(math, "dist",
                        lambda a, b: math.nextafter(real(a, b), math.inf))
    nc._unconfigure()
    with pytest.raises(RuntimeError, match="self-check"):
        nc.configure({"DAUNTLESS_NATIVE_AUDIT": "1"})
    assert not nc._enabled
    assert not nc.audit_enabled()


def test_audit_mirror_flags_a_bypassed_write():
    """A MIRRORED field (Python's dict copy pushed to the row) written
    behind its descriptor. Since Stage 7b Task 4 a sensor's range is owned
    (no dict copy to bypass), since 7c Task 2 a ship's `_stationary` and
    since 7d Task 5 an object's `_containing_set` and since C runtime phase
    2 Task 16 a ship's articulation leaf (its record member), so a ship's
    severed parts (part_severance's `_parts_detached`, pushed into the row)
    stand in, audited as `art_detached`."""
    nc.configure({})
    ship = App.ShipClass_Create()
    nc.audit_mirror()
    assert nc.audit_failures() == []
    ship.__dict__["_parts_detached"] = {"bypassed part"}
    nc.audit_mirror()
    assert ("ShipClass", "art_detached") in nc.audit_failures()


def test_game_loop_tick_audits_the_mirror_under_the_audit(monkeypatch):
    """Under DAUNTLESS_NATIVE_AUDIT=1 every GameLoop.tick ends with
    audit_mirror(); without the audit, it does not."""
    from engine.core.loop import GameLoop
    ship = App.ShipClass_Create()      # a pushed field: as the test above
    monkeypatch.delenv("DAUNTLESS_NATIVE_AUDIT", raising=False)
    loop = GameLoop()
    ship.__dict__["_parts_detached"] = {"bypassed part"}
    loop.tick()
    assert nc.audit_failures() == []
    monkeypatch.setenv("DAUNTLESS_NATIVE_AUDIT", "1")
    loop = GameLoop()
    loop.tick()
    assert ("ShipClass", "art_detached") in nc.audit_failures()


def test_unencodable_value_raises_and_keeps_the_row():
    """A value the mirror cannot hold raises TypeError at the setter and
    changes nothing: the row keeps the previous value and the object its
    row (Stage 3e; before it the object was unregistered)."""
    nc.configure({})
    from engine.appc.subsystems import SensorSubsystem
    sub = SensorSubsystem("Unencodable")
    h = _slot(sub)
    # (C runtime phase 2 Task 9: the record's setter converts with float(),
    # whose ValueError the deleted descriptor re-raised as TypeError.)
    sub.SetBaseSensorRange(0.25)
    with pytest.raises(ValueError):
        sub.SetBaseSensorRange("not a float")
    assert _slot(sub) == h
    assert sub.GetBaseSensorRange() == 0.25
    assert _dump(sub)["_base_sensor_range"] == 0.25
    sub.SetBaseSensorRange(0.5)
    assert _dump(sub)["_base_sensor_range"] == 0.5


def test_unencodable_property_max_condition_keeps_the_row_not_ok():
    """Stage 3e spec §2.4: the row is kept, the value stored neutral with
    MaxCondition_ok 0 (its readers refuse: test_stage3e_property_ok.py)."""
    nc.configure({})
    from engine.appc.properties import SensorProperty
    from engine.appc.subsystems import SensorSubsystem
    prop = SensorProperty("Sensor Array")
    sub = SensorSubsystem("S")
    sub.SetProperty(prop)
    h = _slot(prop)
    prop.SetMaxCondition("not a float")
    assert handle_of(prop) == h
    row = _h.combat_dump(h)
    assert (row["MaxCondition_ok"], row["MaxCondition_set"],
            row["MaxCondition"]) == (0, 0, 0.0)


class _FakeSensors:
    """Not a ShipSubsystem: never registered."""


def test_unregistered_referent_is_unrepresentable_not_none():
    """R6: a non-None referent the mirror cannot name pushes -2, never -1
    (None): a ship whose sensors are a fake must not read as sensorless."""
    nc.configure({})
    ship = App.ShipClass_Create("Faked")
    ship._sensor_subsystem = _FakeSensors()
    assert _dump(ship)["_sensor_subsystem"] == -2
    ship._sensor_subsystem = object()           # no __dict__ at all
    assert _dump(ship)["_sensor_subsystem"] == -2
    ship._sensor_subsystem = None
    assert _dump(ship)["_sensor_subsystem"] == -1
    ship._cloaking_subsystem = _FakeSensors()
    nc.audit_mirror()
    assert nc.audit_failures() == []


def test_containing_set_is_the_set_or_unrepresentable():
    """Sets register at SetClass init (Task 4), so an object in a set names
    its row; a set with no row (row-less via forget_rows) reads -2 on its
    members."""
    nc.configure({})
    ship = App.ShipClass_Create("InSet")
    assert _dump(ship)["_containing_set"] == -1
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "native_mirror_set_2")
    try:
        pSet.AddObjectToSet(ship, "InSet")
        assert _dump(ship)["_containing_set"] == _slot(pSet)
        forget_row(pSet)
        assert _dump(ship)["_containing_set"] == -2
    finally:
        App.g_kSetManager.DeleteSet("native_mirror_set_2")


def test_wrong_kind_referent_is_unrepresentable():
    nc.configure({})
    ship = App.ShipClass_Create("WrongKind")
    other = App.ShipClass_Create("AnObject")
    ship._sensor_subsystem = other              # an Object, not a Subsystem
    assert _dump(ship)["_sensor_subsystem"] == -2


# ── A mirrored field hidden by a subclass (final review, Important 2) ────────
#
# A subclass that redefines a mirrored attribute (Torpedo's _containing_set
# and _radius are properties) hides the Native descriptor: its writes never
# reach the row. The mirror must then never read as a valid value natively.

def _registered_bases():
    import pkgutil

    import engine.appc
    import engine.rocks
    for pkg in (engine.appc, engine.rocks):
        for info in pkgutil.iter_modules(pkg.__path__):
            try:
                importlib.import_module(pkg.__name__ + "." + info.name)
            except Exception:  # noqa: BLE001 - "currently importable" only
                pass
    from engine.appc.objects import ObjectClass
    from engine.appc.properties import TGModelProperty
    from engine.appc.sets import SetClass
    from engine.appc.subsystems import ShipSubsystem
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    return (ObjectClass, ShipSubsystem, SetClass, TGModelProperty,
            TorpedoAmmoType)


def _all_subclasses(base):
    out, todo = {base}, [base]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in out:
                out.add(sub)
                todo.append(sub)
    return out


def _is_native(attr):
    return isinstance(attr, nc.NativeField)


def _hidden_by_lookup(cls):
    """Mirrored names (a Native descriptor somewhere in the MRO) that
    attribute lookup on `cls` resolves to something else -- computed with
    inspect.getattr_static, independently of native_combat's own walk."""
    import inspect
    names = {name for klass in cls.__mro__
             for name, attr in vars(klass).items() if _is_native(attr)}
    return {name for name in names
            if not _is_native(inspect.getattr_static(cls, name))}


def test_every_hidden_mirrored_field_is_caught():
    """Guard: every class of every registered kind that hides a mirrored
    field is one the mechanism catches (its plan names the field). A new
    override the mechanism would miss fails here."""
    seen_torpedo = False
    for base in _registered_bases():
        for cls in _all_subclasses(base):
            hidden = _hidden_by_lookup(cls)
            refs, scalars = nc._hidden_fields(cls)
            caught = {name for name, _ in refs} | set(scalars)
            assert hidden == caught, (
                f"{cls.__module__}.{cls.__qualname__} hides {sorted(hidden)}"
                f" but the mirror catches {sorted(caught)}")
            if cls.__name__ == "Torpedo":
                seen_torpedo = True
                # Its `_containing_set` / `_radius` properties hide nothing
                # since C runtime phase 2 Task 8 (the ObjectClass family's
                # members are its native record's, no descriptor).
                assert caught == set()
    assert seen_torpedo        # the walk reached the real projectile class


def _ref_hider():
    from engine.appc.subsystems import WarpEngineSubsystem

    class RefHider(WarpEngineSubsystem):
        """Hides ONLY a ref field, one still mirrored by an owned descriptor
        (WarpEngineSubsystem._placement, an OwnedRef). The ObjectClass
        family's refs are native record members since C runtime phase 2
        Task 8, ShipClass's (`_target_subsystem`, ...) since Task 13: a class
        defining one of those names hides nothing the mirror reads (its App
        methods are C over the record), so it is no hider."""
        @property
        def _placement(self):
            return self.__dict__.get("_cs")

        @_placement.setter
        def _placement(self, value):
            self.__dict__["_cs"] = value
    return RefHider


def test_hidden_ref_field_raises_at_registration():
    """Stage 3e spec §3: a class other than Torpedo hiding a mirrored field
    raises at registration (before it, a hidden ref read -2 on a row)."""
    nc.configure({})
    with pytest.raises(TypeError, match="_placement"):
        _ref_hider()("Warp")


def test_hidden_ref_field_raises_while_unconfigured_too():
    nc._unconfigure()
    with pytest.raises(TypeError, match="_placement"):
        _ref_hider()("Warp")                   # deferred: raises all the same


def test_hidden_scalar_field_takes_no_row_for_a_torpedo_only():
    """Torpedo is row-less by design (its own table mirrors it)."""
    from engine.appc.projectiles import Torpedo
    for env in ({}, {"DAUNTLESS_NATIVE_AUDIT": "1"}):
        nc.configure(env)
        torp = Torpedo()
        assert handle_of(torp) is None
        assert nc.slot(torp) is None
        nc.reset()


def test_forget_rows_drops_every_stale_handle_at_once():
    """A combat_clear() makes every handle stale: forget_rows(), called just
    before it (so an owned field's value is read back from its live row
    first), strips them all, so the next switch-on's resync pushes no stale
    row (one stale push at a time was a quadratic drop/re-push cascade: the
    gate hung on it)."""
    ships = [_warbird("Stale %d" % i, reload=(i == 0)) for i in range(3)]
    assert all(handle_of(s) is not None for s in ships)
    nc.forget_rows()
    _h.combat_clear()
    assert not any(handle_of(s) is not None for s in ships)
    # A property template's (C runtime phase 2 Task 7) and an AI node's or
    # condition's (Task 17) record is a native object, no mirror row: it
    # outlives the wipe while its object lives, by design. Those alone are
    # left, each still bound to its object. (A LIVE one here from an
    # earlier test is that test's leak: Task 17 fix round 1 found the
    # placement waypoint registry pinning a whole AI world, now cleared
    # per test; test_conftest_leak_resets g8/h8.)
    native = {nc._kind(k) for k in ("Property", "AiNode", "Condition")}
    left = nc.row_objects()
    assert all((h >> nc._KIND_SHIFT) in native and handle_of(o) == h
               for h, o in left)
    nc.configure({})
    assert nc._enabled


def test_self_check_runs_once_per_set_of_compared_objects(monkeypatch):
    """The verdict is cached for the exact objects it compared: a repeat
    configure from the unconfigured state skips it, and swapping one of
    them (math.dist here) runs it again."""
    nc.configure({})                      # passes, and caches the verdict
    ran = []
    real_check = nc._self_check
    monkeypatch.setattr(nc, "_self_check",
                        lambda: ran.append(1) or real_check())
    nc._unconfigure()
    nc.configure({})
    assert ran == []
    real = math.dist
    monkeypatch.setattr(math, "dist", lambda a, b: real(a, b))
    nc._unconfigure()
    nc.configure({})
    assert ran == [1]
