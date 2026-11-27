"""Subsystems are native (C runtime phase 2 Task 9; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§5.1, §5.2, §10; native/src/host/subsystems_native.h).

Pins: every App method of the moved subsystem classes is a C method
descriptor and no descriptor or instance attribute holds a moved member;
the record is the Subsystem row while there is one; THE PARKED RECORD keeps
a subsystem's record (and its references, re-derived from their keeps)
across a lost row; a record write off the main thread is refused, first,
every time, with nothing written; a native reader calls the C function,
never a patch (GetConditionPercentage's GetMaxCondition, SetProperty's
property getters, ShipClass.IsCloaked); the condition-setter fallbacks are
gone and a nested condition write still lands natively; the BC bag names
are typed record members that read back their value and type.
"""
import threading

import pytest

import App
import _dauntless_host as _h
from tests.helpers import sub_members as _sm

from engine.appc import native_combat, subsystems
from engine.appc.properties import HullProperty, PhaserProperty, PowerProperty
from engine.appc.subsystems import (CloakingSubsystem, HullSubsystem,
                                    ImpulseEngineSubsystem, PowerSubsystem,
                                    PoweredSubsystem, RepairSubsystem,
                                    SensorSubsystem, ShieldSubsystem,
                                    ShipSubsystem)

FAMILY = (ShipSubsystem, PoweredSubsystem, HullSubsystem, SensorSubsystem,
          ImpulseEngineSubsystem, ShieldSubsystem, PowerSubsystem,
          RepairSubsystem, CloakingSubsystem)

#: Python that stays in the class bodies: the constructors, the power
#: consumers' `_wants_power` and Task 11's strip geometry (the sensor's
#: methods are all C since T19b part B slice S2). Task 10's delivery bodies, the repair queue and
#: the cloak's effects are C (tests/unit/test_subsystem_deliveries_native.py).
PYTHON_STAYS = {
    ShipSubsystem: {"__init__", "_emitter_world_position",
                    "_strip_emit_position"},
    PoweredSubsystem: {"__init__", "_wants_power"},
    HullSubsystem: {"__init__"},
    SensorSubsystem: {"__init__"},
    ImpulseEngineSubsystem: {"__init__"},
    ShieldSubsystem: {"__init__"},
    PowerSubsystem: {"__init__"},
    RepairSubsystem: {"__init__"},
    CloakingSubsystem: {"__init__", "_wants_power"},
}


_KID = None


def _members():
    return set(_h.subsystem_member_names())


@pytest.mark.parametrize("cls", FAMILY, ids=lambda c: c.__name__)
def test_every_method_is_c(cls):
    from engine.core import app_surface
    for name, attr in vars(cls).items():
        if app_surface.is_stub(attr):
            continue        # BC surface not implemented: a marked stub
        if callable(attr) and type(attr).__name__ == "function":
            assert name in PYTHON_STAYS[cls], "%s.%s is Python" % (
                cls.__name__, name)


#: The power class defaults (T20 slice 20-NC, Ruling T20-1 D8): a plain
#: class constant named as the record member init writes from it.
CLASS_CONSTANTS = {"POWER_MODE", "DRAWS_DIRECT_FROM_MAIN",
                   "CLOAK_RESERVE_DRAIN_PER_SECOND"}


@pytest.mark.parametrize("cls", FAMILY, ids=lambda c: c.__name__)
def test_no_moved_member_is_a_python_attribute(cls):
    members = _members()
    for klass in cls.__mro__:
        for name in members:
            if name in CLASS_CONSTANTS and name in vars(klass):
                assert type(vars(klass)[name]) in (int, bool, float), \
                    "%s.%s" % (klass.__name__, name)
                continue
            assert name not in vars(klass), "%s.%s" % (klass.__name__, name)
    sub = cls("Probe")
    for name in members:
        assert name not in sub.__dict__, name


def test_the_record_is_the_row_while_the_subsystem_has_one():
    sub = ShieldSubsystem("Shields")
    h = _h.handle_of(sub)
    assert h is not None
    sub.SetRadius(1.5)
    sub.SetMaxShields(2, 40.0)
    sub.TurnOff()
    row = _h.combat_dump(h)
    assert row["_radius"] == 1.5
    assert row["_max_shields"][2] == 40.0 and row["_current_shields"][2] == 40.0
    assert row["has_shields"] == 1 and row["_is_on"] == 0
    assert sub.GetMaxShields(2) == 40.0 and sub.IsOn() == 0


def test_the_parked_record_keeps_the_record_and_its_references():
    hull = HullSubsystem("Hull")
    bay = RepairSubsystem("Bay")
    prop = HullProperty()
    hull.SetProperty(prop)
    hull.SetMaxCondition(80.0)
    hull.SetCondition(30.0)
    hull.AddChildSubsystem(bay)
    hull.SetRadius(2.0)
    # A test's per-test reset: every row forgotten, the mirror cleared.
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    assert _h.handle_of(hull) is None
    assert (hull.GetCondition(), hull.GetMaxCondition(), hull.GetRadius(),
            hull.IsCritical()) == (30.0, 80.0, 2.0, 1)
    assert hull.GetProperty() is prop
    assert hull.GetChildSubsystem(0) is bay
    assert bay.GetParentSubsystem() is hull
    hull.SetRadius(3.0)         # a parked write
    assert hull.GetRadius() == 3.0
    # A fresh registration moves it into a row, the references re-derived
    # from their keeps (the child's row first: a referent with no row yet
    # reads -2, its keep answering, as the deleted OwnedRefList's push).
    native_combat.register(bay, "Subsystem")
    native_combat.register(hull, "Subsystem")
    h = _h.handle_of(hull)
    assert h is not None
    row = _h.combat_dump(h)
    assert (row["_condition"], row["_radius"]) == (30.0, 3.0)
    assert row["_children"] == [_h.handle_of(bay)]
    assert row["_property"] == _h.handle_of(prop)
    assert hull.GetChildSubsystem(0) is bay and hull.GetProperty() is prop


def test_a_deferred_subsystem_moves_its_parked_record_into_its_row():
    native_combat._unconfigure()
    try:
        sub = PowerSubsystem("Plant")
        assert _h.handle_of(sub) is None
        sub.SetMainBatteryPower(250.0)
        native_combat.configure()
        h = _h.handle_of(sub)
        assert h is not None
        assert _h.combat_dump(h)["_main_battery_power"] == 250.0
        assert sub.GetMainBatteryPower() == 250.0
    finally:
        native_combat.configure()


def test_a_deferred_subsystems_references_resolve_once_every_row_exists():
    native_combat._unconfigure()
    try:
        system = ShieldSubsystem("System")
        kid = ShieldSubsystem("Kid")
        system.AddChildSubsystem(kid)
        assert _h.handle_of(system) is None
        native_combat.configure()
        assert _h.combat_dump(_h.handle_of(system))["_children"] == [
            _h.handle_of(kid)]
        assert _h.combat_dump(_h.handle_of(kid))["_parent_subsystem"] == \
            _h.handle_of(system)
    finally:
        native_combat.configure()


@pytest.mark.parametrize("call", [
    lambda s: s.SetRadius(9.0),
    lambda s: s.SetCritical(1),
    lambda s: s.SetDamaged(1),
    lambda s: s.TurnOn(),
    lambda s: s.SetPowerPercentageWanted(0.5),
    lambda s: s.SetMaxShields(0, 5.0),
    lambda s: s.SetCurrentShields(0, 5.0),
    lambda s: s.SetProperty(None),
    lambda s: s.AddChildSubsystem(_KID),
], ids=["SetRadius", "SetCritical", "SetDamaged", "TurnOn",
        "SetPowerPercentageWanted", "SetMaxShields", "SetCurrentShields",
        "SetProperty", "AddChildSubsystem"])
def test_an_off_main_record_write_is_refused_every_time(call, request):
    global _KID
    _KID = ShieldSubsystem("Kid")       # built on the main thread
    sub = ShieldSubsystem("Shields")
    before = _h.subsystem_members(sub)
    errors = []

    def off():
        for _ in range(3):
            try:
                call(sub)
            except RuntimeError as e:
                errors.append(str(e))
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 3, errors
    # The refusal is THIS entry's own (its name leads the message), not
    # some other RuntimeError met off the main thread.
    door = "ShieldSubsystem.%s:" % request.node.callspec.id
    assert all(e.startswith(door) for e in errors), errors
    assert _h.subsystem_members(sub) == before


class _BadTruth:
    def __bool__(self):
        raise ValueError("no truth")


def _bad_point():
    from engine.appc.math import TGPoint3

    class _BadX(TGPoint3):
        @property
        def x(self):
            raise ValueError("no x")

        @x.setter
        def x(self, _v):
            pass
    return _BadX()


@pytest.mark.parametrize("make, call", [
    (ShieldSubsystem, lambda s: s.SetRadius("x")),                 # set_f
    (ShieldSubsystem, lambda s: s.SetTargetable("x")),             # set_i
    (ShieldSubsystem, lambda s: s.SetDamaged(_BadTruth())),        # set_b
    (ShieldSubsystem, lambda s: s.SetDirection(_bad_point())),     # point_set
    (ShieldSubsystem, lambda s: s.SetCritical("x")),
    (ShieldSubsystem, lambda s: s.SetRepairComplexity("x")),
    (PowerSubsystem, lambda s: s.AddPower("x")),
    (PowerSubsystem, lambda s: s.DeductPower("x")),
    (PowerSubsystem, lambda s: s.StealPower("x")),
    (SensorSubsystem, lambda s: s.AddProbe("x")),
], ids=["SetRadius", "SetTargetable", "SetDamaged", "SetDirection",
        "SetCritical", "SetRepairComplexity", "AddPower", "DeductPower",
        "StealPower", "AddProbe"])
def test_an_off_main_write_of_a_bad_value_is_refused_before_the_conversion(
        make, call, request):
    """R-t9-2 (OD-R4): THE MAIN-THREAD RULE is checked FIRST, before the
    value is converted: off the main thread a value float() / int() /
    bool() / the point read would refuse raises RuntimeError, not that
    conversion's error, and nothing is written."""
    sub = make("Sub")
    with pytest.raises(Exception) as on_main:
        call(sub)
    assert not isinstance(on_main.value, RuntimeError)   # the bad value's own error
    before = _h.subsystem_members(sub)
    errors = []

    def off():
        try:
            call(sub)
        except Exception as e:
            errors.append(e)
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    # The entry's own thread refusal: its name leads the message.
    door = "%s.%s:" % (make.__name__, request.node.callspec.id)
    assert str(errors[0]).startswith(door), errors[0]
    assert _h.subsystem_members(sub) == before


def test_the_same_write_on_the_main_thread_lands():
    sub = ShieldSubsystem("Shields")
    sub.SetRadius(9.0)
    sub.SetMaxShields(0, 5.0)
    assert (sub.GetRadius(), sub.GetMaxShields(0)) == (9.0, 5.0)


def test_a_patch_reaches_python_callers_only(monkeypatch):
    """Programme spec §3.2: GetConditionPercentage (C) reads the record's
    max through GetMaxCondition's C function, never a patch."""
    sub = HullSubsystem("Hull")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(50.0)
    monkeypatch.setattr(ShipSubsystem, "GetMaxCondition", lambda self: 1.0)
    assert sub.GetMaxCondition() == 1.0             # a Python caller
    assert sub.GetConditionPercentage() == 0.5      # native: the C function
    assert sub.GetDamage() == 50.0
    assert sub.GetCombinedConditionPercentage() == 0.5


def test_set_property_calls_the_propertys_c_methods(monkeypatch):
    prop = PhaserProperty("Bank")
    prop.SetMaxDamage(12.0)
    prop.SetPhaserWidth(0.7)
    monkeypatch.setattr(PhaserProperty, "GetMaxDamage", lambda self: 99.0)
    from engine.appc.weapon_subsystems import PhaserBank
    bank = PhaserBank("Bank")
    bank.SetProperty(prop)
    assert bank.GetMaxDamage() == 12.0              # the C method, not 99
    assert bank.GetPhaserWidth() == 0.7


# ── A patch of the DECLARING class (review I2) ──────────────────────────────
# Native code resolves the C function from the method table by the class
# object the table installed it on (method_table::resolve_fixed), so a patch
# of the very class that declares the C method -- not only a subclass's
# override -- reaches Python callers only.

def test_set_property_ignores_a_patch_of_the_declaring_class(monkeypatch):
    from engine.appc.properties import EnergyWeaponProperty
    from engine.appc.weapon_subsystems import PhaserBank
    prop = PhaserProperty("Bank")
    prop.SetMaxDamage(12.0)
    monkeypatch.setattr(EnergyWeaponProperty, "GetMaxDamage",
                        lambda self: 99.0)
    assert prop.GetMaxDamage() == 99.0              # a Python caller
    bank = PhaserBank("Bank")
    bank.SetProperty(prop)
    assert bank.GetMaxDamage() == 12.0              # native: the C function


def test_the_power_plant_ignores_a_patch_of_the_declaring_class(monkeypatch):
    prop = PowerProperty("Warp Core")
    prop.SetMainBatteryLimit(500.0)
    plant = subsystems.PowerSubsystem("Warp Core")
    plant.SetProperty(prop)
    monkeypatch.setattr(PowerProperty, "GetMainBatteryLimit",
                        lambda self, *a: 7.0)
    assert prop.GetMainBatteryLimit() == 7.0        # a Python caller
    assert plant.GetMainBatteryLimit() == 500.0     # native


def test_the_weapon_aggregates_ignore_a_patch_of_ship_subsystem(monkeypatch):
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    system = PhaserSystem("Phasers")
    bank = PhaserBank("Bank 1")
    bank.SetMaxCondition(100.0)
    bank.SetCondition(100.0)
    system.AddChildSubsystem(bank)
    # A bank is a WeaponSystem: its predicates are WeaponSystem's C methods,
    # which ShipSubsystem's declare too. Both declaring classes are patched,
    # so no C method is left in the MRO's dicts at all.
    from engine.appc.weapon_subsystems import WeaponSystem
    for name in ("IsDisabled", "IsDestroyed", "IsDamaged"):
        monkeypatch.setattr(WeaponSystem, name, lambda self: 1)
        monkeypatch.setattr(ShipSubsystem, name, lambda self: 1)
        assert getattr(bank, name)() == 1           # a Python caller
        # The system's C aggregate (called as native code calls it) asks
        # each child through the C function, never the patch.
        mid = dict(_h.method_table("WeaponSystem"))[name]
        assert _h.method_table_call(mid, system) == 0


def test_get_child_subsystem_by_name_ignores_a_patch_of_get_name(
        monkeypatch):
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    system = PhaserSystem("Phasers")
    bank = PhaserBank("Bank 1")
    system.AddChildSubsystem(bank)
    monkeypatch.setattr(ShipSubsystem, "GetName", lambda self: "Patched")
    assert bank.GetName() == "Patched"              # a Python caller
    assert system.GetChildSubsystem("Bank 1") is bank   # native
    assert system.GetChildSubsystem("Patched") is None


def test_ship_is_cloaked_asks_the_cloaks_c_function(monkeypatch):
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create("Cloaker")
    cloak = CloakingSubsystem("Cloak")
    ship.SetCloakingSubsystem(cloak)
    cloak.InstantCloak()
    monkeypatch.setattr(CloakingSubsystem, "IsCloaked", lambda self: 0)
    assert cloak.IsCloaked() == 0                   # a Python caller
    assert ship.IsCloaked() == 1                    # native: the C function


def test_the_condition_setter_fallbacks_are_gone():
    for name in ("_set_condition_py", "_damage_system_py"):
        assert not hasattr(native_combat, name), name
    assert "reentrant" not in native_combat.damage_python_calls()
    for name in ("_set_condition", "_condition_changed",
                 "_threshold_state_now"):
        assert not hasattr(ShipSubsystem, name), name


def test_a_nested_condition_write_lands_natively():
    """The fast entry's reused context in use (an enclosing native call's)
    takes a fresh one: the write is the native chain's, nothing Python."""
    sub = HullSubsystem("Hull")
    sub.SetMaxCondition(100.0)
    prev = _h.combat_applier_install(native_combat._dmg_context())
    try:
        sub.SetCondition(25.0)
    finally:
        _h.combat_applier_install(prev)
    assert sub.GetCondition() == 25.0
    assert _h.combat_dump(_h.handle_of(sub))["_condition"] == 25.0


def test_a_bad_condition_value_raises_floats_error():
    sub = HullSubsystem("Hull")
    with pytest.raises(ValueError):
        sub.SetCondition("not a number")
    with pytest.raises(TypeError):
        sub.SetMaxCondition(object())
    assert sub.GetCondition() == 1.0


class _RefusedOnce:
    """float() refuses it once (the native chain's float, which then hands
    the write back), then answers `value` (the refused path's float)."""
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def __float__(self):
        self.calls += 1
        if self.calls == 1:
            raise ValueError("refused once")
        return self.value


@pytest.mark.parametrize("value", [-5.0, float("nan"), -0.0])
def test_the_refused_condition_write_floors_at_zero(value):
    """The chain's refused write (R-t9-1) is the deleted Python body's
    `max(0.0, float(value))` (subsystems.py before 4510b63e0): a negative,
    NaN or negative-zero condition reads 0.0, as on the native path."""
    sub = HullSubsystem("Hull")
    sub.SetMaxCondition(100.0)
    refused = native_combat.damage_python_calls().get("unrepresentable", 0)
    v = _RefusedOnce(value)
    sub.SetCondition(v)
    assert v.calls == 2           # the chain's float refused, the body's taken
    assert native_combat.damage_python_calls()["unrepresentable"] == refused + 1
    got = sub.GetCondition()
    assert got == 0.0 and str(got) == "0.0", got
    assert str(_h.combat_dump(_h.handle_of(sub))["_condition"]) == "0.0"


def test_the_refused_condition_write_keeps_a_positive_value():
    sub = HullSubsystem("Hull")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(_RefusedOnce(42.5))
    assert sub.GetCondition() == 42.5


# ── A bad write raises and leaves the row (checkpoint A sweep A4, m20) ─────
# The members test_stage3e_setter_validation's descriptor cases covered
# before Task 9 moved them onto the record: the C member writer (the test
# bridge, sub_members.put) and the App setters refuse what the row cannot
# hold with float() / int() / the point read's error, and the combat row
# is byte-for-byte the same after.

def _good_point():
    from engine.appc.math import TGPoint3
    return TGPoint3(0.0, 1.0, 0.0)


_MEMBER_REFUSALS = [
    ("radius-str", ShipSubsystem, "_radius", 1.5, "abc", ValueError),
    ("radius-object", ShipSubsystem, "_radius", 1.5, object(), TypeError),
    ("direction-int", ShipSubsystem, "_direction", _good_point, 5,
     AttributeError),
    ("direction-short", ShipSubsystem, "_direction", _good_point, (1.0, 2.0),
     AttributeError),
    ("children-int", ShipSubsystem, "_children", [], 5, TypeError),
    # A float list of strs: the deleted OwnedFloatList's counted TypeError
    # (Ruling CPA-81, T20 slice 20-G5a; was float()'s ValueError).
    ("charge-per-second-str", ShieldSubsystem, "_charge_per_second",
     [1.0] * 6, ["x"] * 6, TypeError),
    ("max-shields-str", ShieldSubsystem, "_max_shields", [1.0] * 6,
     ["x"] * 6, TypeError),
    ("current-shields-str", ShieldSubsystem, "_current_shields", [1.0] * 6,
     ["x"] * 6, TypeError),
    ("current-shields-scalar", ShieldSubsystem, "_current_shields",
     [1.0] * 6, 5, TypeError),
    ("ramp-str", ShieldSubsystem, "_ramp_fraction", [0.5] * 6, ["x"] * 6,
     ValueError),
    ("charge-accum-str", ShieldSubsystem, "_charge_accum", 1.0, "x",
     ValueError),
]


@pytest.mark.parametrize("cls, name, good, bad, err",
                         [c[1:] for c in _MEMBER_REFUSALS],
                         ids=[c[0] for c in _MEMBER_REFUSALS])
def test_a_bad_member_write_raises_and_leaves_the_row(cls, name, good, bad,
                                                      err):
    sub = cls("V")
    _sm.put(sub, **{name: good() if callable(good) else good})
    h = _h.handle_of(sub)
    row, was = repr(_h.combat_dump(h)), repr(_sm.get(sub, name))
    with pytest.raises(err):
        _sm.put(sub, **{name: bad})
    assert repr(_h.combat_dump(h)) == row
    assert repr(_sm.get(sub, name)) == was


_SETTER_REFUSALS = [
    ("SetRadius-str", ShipSubsystem, "SetRadius", ("x",), ValueError),
    ("SetRadius-object", ShipSubsystem, "SetRadius", (object(),), TypeError),
    ("AddChildSubsystem-int", ShipSubsystem, "AddChildSubsystem", (5,),
     AttributeError),
    ("SetMaxShields-str", ShieldSubsystem, "SetMaxShields", (0, "x"),
     ValueError),
    ("SetMaxShields-face", ShieldSubsystem, "SetMaxShields", (9, 1.0),
     IndexError),
    ("SetCurrentShields-str", ShieldSubsystem, "SetCurrentShields",
     (0, "x"), ValueError),
    ("SetCurrentShields-face", ShieldSubsystem, "SetCurrentShields",
     ("a", 1.0), ValueError),
    ("SetShieldChargePerSecond-str", ShieldSubsystem,
     "SetShieldChargePerSecond", (0, "x"), ValueError),
    ("SetShieldChargePerSecond-face", ShieldSubsystem,
     "SetShieldChargePerSecond", (9, 1.0), IndexError),
]


@pytest.mark.parametrize("cls, method, args, err",
                         [c[1:] for c in _SETTER_REFUSALS],
                         ids=[c[0] for c in _SETTER_REFUSALS])
def test_a_bad_setter_call_raises_and_leaves_the_row(cls, method, args, err):
    sub = cls("V")
    h = _h.handle_of(sub)
    row = repr(_h.combat_dump(h))
    with pytest.raises(err):
        getattr(sub, method)(*args)
    assert repr(_h.combat_dump(h)) == row


def test_set_direction_ignores_what_is_not_a_point():
    """SetDirection's documented rule: anything but a TGPoint3 is ignored
    (no raise), the row unchanged."""
    sub = ShipSubsystem("V")
    sub.SetDirection(_good_point())
    h = _h.handle_of(sub)
    row = repr(_h.combat_dump(h))
    sub.SetDirection(5)
    sub.SetDirection((1.0, 2.0, 3.0))
    assert repr(_h.combat_dump(h)) == row


@pytest.mark.parametrize("value", [300, 2.5, "label", None, True,
                                   2 ** 70, type("S", (str,), {})("sub")],
                         ids=["int", "float", "str", "None", "bool", "wide",
                              "str-subclass"])
def test_a_bc_bag_name_is_a_typed_member(value):
    prop = PowerProperty("Plant")
    prop.SetMaxCondition(value)
    got = prop.GetMaxCondition()
    assert got == value and type(got) is type(value)
    bag = vars(prop).get("_bag", {})
    kept = ("MaxCondition", ()) in bag
    typed = type(value) in (int, float, str, bool, type(None)) and \
        value != 2 ** 70
    assert kept is (not typed), (value, bag)
    # The catch-all's own Set<field> of the same name is the same member.
    prop.__getattr__("SetMaxCondition")(7.0)
    assert prop.GetMaxCondition() == 7.0
    assert ("MaxCondition", ()) not in vars(prop).get("_bag", {})


def test_the_power_plant_reads_its_property_through_the_record():
    prop = PowerProperty("Plant")
    prop.SetMainBatteryLimit(500)
    prop.SetBackupBatteryLimit(200.0)
    prop.SetPowerOutput(30)
    plant = PowerSubsystem("Plant")
    plant.SetProperty(prop)
    assert (plant.GetMainBatteryPower(), plant.GetBackupBatteryPower()) == (
        500.0, 200.0)
    assert plant.GetMainBatteryLimit() == 500.0
    assert plant.GetPowerOutput() == 30.0


def test_shield_faces_follow_list_index_semantics():
    sub = ShieldSubsystem("Shields")
    sub.SetMaxShields(-1, 10.0)
    assert sub.GetMaxShields(5) == 10.0
    with pytest.raises(IndexError):
        sub.GetMaxShields(6)
    with pytest.raises(IndexError):
        sub.SetShieldChargePerSecond(7, 1.0)
    assert sub.GetSingleShieldPercentage(6) == sub.GetShieldPercentage()


def test_subsystems_module_keeps_no_python_copy_of_the_bodies():
    import inspect
    src = inspect.getsource(subsystems)
    for gone in ("def SetCondition(", "def GetMaxShields(",
                 "def StealPower(", "def StartCloaking(",
                 "def SetProperty(", "def _climb_to_ship(",
                 "register_child_bodies"):
        assert gone not in src, gone


# ── The per-kind records (review I1, ruling T9-2) ───────────────────────────
# subsystem_members.h: a row holds the state every subsystem has, plus ONE
# kind record (none for a hull or a plain subsystem) and a powered
# consumer's record on a powered row only.

_KINDS = (
    (HullSubsystem, "no kind", False),
    (ShipSubsystem, "no kind", False),
    (PoweredSubsystem, "no kind", True),
    (PowerSubsystem, "power plant", False),
    (ShieldSubsystem, "shields", True),
    (SensorSubsystem, "sensors", True),
    (ImpulseEngineSubsystem, "impulse engine", True),
    (subsystems.WarpEngineSubsystem, "warp engine", True),
    (RepairSubsystem, "repair", True),
    (CloakingSubsystem, "cloak", True),
)


@pytest.mark.parametrize("cls, kind, powered", _KINDS,
                         ids=[k[0].__name__ for k in _KINDS])
def test_each_class_holds_its_own_kind_record_only(cls, kind, powered):
    sub = cls("Kind")
    assert _h.subsystem_record_kind(sub) == (kind, powered)


def test_a_row_is_one_kind():
    """A sensor row holds no shield faces: it reads the shield defaults,
    and a write of a shield member is refused (TypeError raw), nothing
    written. (Its ValueError on the mirror's generic surface went with that
    surface, T20 slice 20-G5b.)"""
    native_combat.configure({})
    sensor = SensorSubsystem("Sensors")
    assert _sm.get(sensor, "_max_shields") == ()
    with pytest.raises(TypeError):
        _sm.put(sensor, _max_shields=[1.0] * 6)
    assert _h.subsystem_record_kind(sensor) == ("sensors", True)
    assert _h.handle_of(sensor) is not None
    assert _sm.get(sensor, "_max_shields") == ()


def test_the_parked_record_keeps_the_kind_record():
    """A row taken back parks its kind record whole and brings it back."""
    native_combat.configure({})
    shields = ShieldSubsystem("Shields")
    shields.SetMaxShields(2, 40.0)
    shields.SetCurrentShields(2, 30.0)
    native_combat._take_back_rows([_h.handle_of(shields)])
    native_combat.drain()
    assert _h.handle_of(shields) is None
    assert _h.subsystem_record_kind(shields) == ("shields", True)
    assert shields.GetMaxShields(2) == 40.0
    assert shields.GetCurrentShields(2) == 30.0
    native_combat.register(shields, "Subsystem")
    assert _h.handle_of(shields) is not None
    assert _h.subsystem_record_kind(shields) == ("shields", True)
    assert shields.GetCurrentShields(2) == 30.0


# ── A6-2 (9f-L2, OD-R8): the warp engine's `_placement`. The parked record
# carries the row's handle raw (copy_family's kind record), and a reset
# gives that number to another object; nothing reads it there. The value
# that answers is the kind record's `_placement_keep` (the referent, kept
# with the parked record), from which the next registration's unpark
# re-derives the handle (subsystems_native.cc; T20 slice 20-WE).

def _warp_with_a_placement():
    from engine.appc.subsystems import WarpEngineSubsystem
    native_combat.configure({})
    pads = [App.ObjectClass() for _ in range(3)]    # low handles, taken
    place = App.PlacementObject_Create("Arrive", "", None)
    warp = WarpEngineSubsystem("Warp")
    warp.SetPlacement(place)
    assert _h.combat_dump(_h.handle_of(warp))["_placement"] \
        == _h.handle_of(place)
    return pads, place, warp


def test_a_parked_warp_engine_reads_its_placement_and_unparks_to_it():
    pads, place, warp = _warp_with_a_placement()
    old = _h.handle_of(place)
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    assert _h.handle_of(warp) is None and _h.handle_of(place) is None
    assert warp.GetPlacement() is place             # parked
    # After the reset the placement's old handle is not the placement's:
    # other objects take the low rows first.
    others = [App.ObjectClass() for _ in range(5)]
    for o in others:
        native_combat.register(o, "Object")
    native_combat.register(place, "Object")
    native_combat.register(warp, "Subsystem")
    assert _h.handle_of(place) != old
    assert _h.combat_dump(_h.handle_of(warp))["_placement"] \
        == _h.handle_of(place)
    assert warp.GetPlacement() is place


def test_a_warp_engine_unparked_before_its_placement_still_reads_it():
    pads, place, warp = _warp_with_a_placement()
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    native_combat.register(warp, "Subsystem")       # the placement row-less
    assert _h.combat_dump(_h.handle_of(warp))["_placement"] == -2
    assert warp.GetPlacement() is place             # its keep answers
    native_combat.register(place, "Object")
    assert warp.GetPlacement() is place


def test_a_row_taken_back_keeps_the_warp_engines_placement():
    pads, place, warp = _warp_with_a_placement()
    native_combat._take_back_rows([_h.handle_of(warp)])
    native_combat.drain()
    assert _h.handle_of(warp) is None
    assert warp.GetPlacement() is place
    native_combat.register(warp, "Subsystem")
    assert _h.combat_dump(_h.handle_of(warp))["_placement"] \
        == _h.handle_of(place)
    assert warp.GetPlacement() is place


def test_a_parked_warp_engines_placement_write_wins_at_the_unpark():
    pads, place, warp = _warp_with_a_placement()
    other = App.PlacementObject_Create("Elsewhere", "", None)
    native_combat.forget_rows()
    _h.combat_clear()
    native_combat.configure()
    warp.SetPlacement(other)                        # a parked write
    assert warp.GetPlacement() is other
    warp.SetPlacement(None)
    assert warp.GetPlacement() is None
    native_combat.register(warp, "Subsystem")
    assert _h.combat_dump(_h.handle_of(warp))["_placement"] == -1
    assert warp.GetPlacement() is None


# ── A6-1 fix round 1 (I2): the references' re-derivation (rederive_refs)
# stores and deletes side entries; dropping an entry's last reference runs
# its dealloc (Python), which here grows the subsystem table until the row
# moves. Every read and write after it lands on the moved row.

from tests.helpers import row_growth


class _DyingHook:
    def __init__(self, hook):
        self.hook = hook

    def __del__(self):
        self.hook()


def _grows(sub):
    return row_growth.Mover(0, _h.handle_of(sub),
                            lambda: subsystems.ShipSubsystem("Grow"))


def test_rederive_reads_the_moved_row_after_the_target_side_list():
    from engine.appc.ships import ShipClass
    from engine.appc.weapon_subsystems import PhaserSystem
    ship = ShipClass()
    ps = PhaserSystem("Phasers")
    h = _h.handle_of(ps)
    mover = _grows(ps)

    # The raw writes as the deleted generic combat_set_ref / _ids made
    # them (T20 slice 20-G5b): the record's member write of a referent with
    # no row reads -2; the keeps and side lists are then set by hand.
    def hook():
        mover._move()
        _sm.put(ps, _parent_ship=object())
        ps.__dict__["_parent_ship_keep"] = ship
        assert _h.combat_dump(h)["_parent_ship"] == -2
    _sm.put(ps, _target_list=[object()])
    assert _h.combat_dump(h)["_target_list"] == [-2]
    ps.__dict__["_parent_ship_keep"] = ship
    ps.__dict__["_target_list_unnamed"] = [object(), _DyingHook(hook)]
    _h.subsystem_refresh_refs(ps)
    assert mover.moved
    assert _h.combat_dump(h)["_parent_ship"] == _h.handle_of(ship)


def _torps_with_two_slots():
    from engine.appc.weapon_subsystems import TorpedoAmmoType, TorpedoSystem
    torps = TorpedoSystem("Torps")
    a1 = TorpedoAmmoType("Quantum", launch_speed=1.0, power_cost=30.0,
                         max_torpedoes=5)
    h = _h.handle_of(torps)
    # Two slots whose ammo has no row (-2), as the deleted generic
    # combat_set_ids wrote them (T20 slice 20-G5b: the member write).
    _sm.put(torps, _ammo_by_slot={0: object(), 1: object()})
    assert _h.combat_dump(h)["_ammo_by_slot"] == [0, -2, 1, -2]
    return torps, h, a1, TorpedoAmmoType


def test_rederive_reads_the_moved_row_after_the_target_list_for_the_ammo():
    torps, h, a1, _ammo = _torps_with_two_slots()
    a0 = _ammo("Photon", launch_speed=1.0, power_cost=30.0, max_torpedoes=5)
    mover = _grows(torps)
    _sm.put(torps, _target_list=[object()])
    torps.__dict__["_target_list_unnamed"] = [object(),
                                              _DyingHook(mover._move)]
    torps.__dict__["_ammo_by_slot_unnamed"] = {0: a0, 1: a1}
    _h.subsystem_refresh_refs(torps)
    assert mover.moved
    assert _h.combat_dump(h)["_ammo_by_slot"] == [
        0, _h.handle_of(a0), 1, _h.handle_of(a1)]


def test_rederive_reads_the_moved_row_after_an_ammo_entry_drop():
    torps, h, a1, ammo_cls = _torps_with_two_slots()
    mover = _grows(torps)

    class _DyingAmmo(ammo_cls):
        def __del__(self):
            mover._move()
    torps.__dict__["_ammo_by_slot_unnamed"] = {
        0: _DyingAmmo("Photon", launch_speed=1.0, power_cost=30.0,
                      max_torpedoes=5), 1: a1}
    _h.subsystem_refresh_refs(torps)
    assert mover.moved
    assert _h.combat_dump(h)["_ammo_by_slot"][2:] == [1, _h.handle_of(a1)]
