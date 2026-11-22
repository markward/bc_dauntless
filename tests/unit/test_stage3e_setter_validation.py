"""Native App layer Stage 3e Task 1 (spec 2026-11-14 §2.1; our design):
every mirrored descriptor validates at its setter. A value its row cannot
hold raises TypeError before any write, with or without a row, and changes
nothing: the object keeps its row (the handle), the old value reads back and
the row's dump is byte-identical. Before 3e the same write dropped the
object's row (native_combat._drop, deleted in Stage 3e Task 5)."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import inspect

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
from engine.appc import objects, ships, subsystems  # noqa: E402
from engine.appc import weapon_subsystems  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    PoweredSubsystem, RepairSubsystem, SensorSubsystem, ShieldSubsystem,
    ShipSubsystem)
from engine.appc.weapon_subsystems import (  # noqa: E402
    PhaserSystem, TorpedoAmmoType, TorpedoSystem, TractorBeamSystem, Weapon,
    WeaponSystem)


class _NoTruth:
    """A value with no truth value (as a numpy array has none)."""

    def __bool__(self):
        raise ValueError("no truth value")


def _ship():
    return App.ShipClass_Create("V")


def _nebula():
    return App.MetaNebula_Create()


# (id, factory, attribute, a value the row holds, a value it cannot hold)
CASES = [
    # Scalar NativeFields. (A subsystem's own -- `_radius`, the mount axes,
    # `_children`, the shield faces and ramp, the cadence carry -- are its
    # native record's since C runtime phase 2 Task 9: no descriptor; their
    # setters convert, test_subsystems_native. The ship's `_alert_level`,
    # `_use_target_offset`, `_stationary` and `_target` are its native
    # record's since C runtime phase 2 Task 13: their App setters' refusals
    # are SDK_CASES below.)
    ("opt-int", lambda: TorpedoSystem("V"), "_selected_slot", 1, "x"),
    # Stage 7c Task 2: the speed setpoint and the turn goal are owned and
    # refuse what the row cannot hold (before, total encoders: [0]*6 / [0]).
    ("speed-setpoint", _ship, "_speed_setpoint",
     (1.0, TGPoint3(0.0, 1.0, 0.0), 0), "x"),
    ("turn-goal", _ship, "_turn_goal",
     [("loc", TGPoint3(1.0, 2.0, 3.0)), None], "x"),
    # Encoded NativeFields.
    ("index", lambda: PhaserSystem("V"), "_power_level", 1, 1.5),
    ("index-int64", lambda: PhaserSystem("V"), "_power_level", 1, 2 ** 63),
    ("class-default-index", lambda: PoweredSubsystem("V"), "POWER_MODE", 1,
     "x"),
    ("spheres", _nebula, "_spheres", [(0.0, 0.0, 0.0, 1.0)], [(1.0, 2.0)]),
    ("ids-list", lambda: SensorSubsystem("V"), "_probe_ids", [1, 2], ["a"]),
    ("ids-set", lambda: SensorSubsystem("V"), "_known_objects", set(),
     {object()}),
    ("ids-int64", lambda: SensorSubsystem("V"), "_probe_ids", [1], [2 ** 63]),
    # Ref lists and the slot map.
    ("slot-map-not-dict", lambda: TorpedoSystem("V"), "_ammo_by_slot", {},
     [1, 2]),
    ("slot-map-bad-slot", lambda: TorpedoSystem("V"), "_ammo_by_slot", {},
     {"x": None}),
    # Each _OwnedAggregate subclass.
    ("owned-ref-list", lambda: WeaponSystem("V"), "_target_list", [], 5),
    ("engage-state", lambda: TractorBeamSystem("V"), "_engage_state", None,
     {"x": 1}),
    ("owned-point", _ship, "_current_angular_velocity",
     TGPoint3(0.0, 0.0, 0.0), "x"),
    ("owned-opt-tuple", _ship, "_motion_vel", None, "x"),
    # owned-pose-map is gone (C runtime phase 2 Task 16): the ship's pose
    # state is its record's member; a bad whole-value write's refusal is
    # tests/unit/test_articulation_native.py's.
    # The 37 former OwnedFields, one of each kind.
    ("owned-scalar-bool", lambda: Weapon("V"), "_firing", True, _NoTruth()),
    ("owned-scalar-int", lambda: TorpedoAmmoType("V"), "_available", 3, 2.5),
]
IDS = [c[0] for c in CASES]


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _maybe_forget(row):
    """Every object registers; "no row" is one whose row was forgotten
    (forget_rows, as test isolation does): a plain __dict__ attribute."""
    if not row:
        nc.forget_rows()


def _snap(v):
    """A comparable picture of a read: containers by content."""
    if hasattr(v, "items"):
        return ("map", sorted((repr(k), _snap(x)) for k, x in v.items()))
    if isinstance(v, (set, frozenset)):
        return ("set", sorted(repr(x) for x in v))
    if isinstance(v, (list, tuple)):
        return ("seq", [_snap(x) for x in v])
    if isinstance(v, TGPoint3):
        return ("pt", repr((v.x, v.y, v.z)))
    return ("v", repr(v))


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_bad_write_raises_and_changes_nothing(case, row):
    _id, factory, name, good, bad = case
    obj = factory()
    setattr(obj, name, good)
    _maybe_forget(row)
    h = handle_of(obj)
    assert (h is not None) == row
    before = _snap(getattr(obj, name))
    dump = repr(_h.combat_dump(h)) if row else None
    with pytest.raises(TypeError):
        setattr(obj, name, bad)
    assert handle_of(obj) == h
    assert _snap(getattr(obj, name)) == before
    if row:
        assert repr(_h.combat_dump(h)) == dump


# The ship's row-backed state is its native record (C runtime phase 2 Task
# 13): no descriptor, its App setters are C. Each refuses what the deleted
# Python body plus its owned descriptor refused, with the same error, and
# changes nothing (7506c057a engine/appc/ships.py, native_combat.py):
#   SetAlertLevel / SetStationary: int(v) first (int()'s own error), then
#     the OwnedScalar(int)'s int64 check (TypeError, counted);
#   UseTargetOffsetTG: bool(int(v)) (int()'s own error);
#   SetTarget: the OwnedTargetRef's truth test (TypeError, counted).
# (id, setter, getter, a value it takes, a value it refuses, the error,
#  the setter_refusals() name it counts under or None)
SDK_CASES = [
    ("alert-str", "SetAlertLevel", "GetAlertLevel", 1, "x", ValueError,
     None),
    ("alert-int64", "SetAlertLevel", "GetAlertLevel", 1, 2 ** 63, TypeError,
     "_alert_level"),
    ("alert-int64-neg", "SetAlertLevel", "GetAlertLevel", 1, -2 ** 63 - 1,
     TypeError, "_alert_level"),
    ("stationary-int64", "SetStationary", "IsStationary", 1, 2 ** 63,
     TypeError, "_stationary"),
    ("use-offset-no-int", "UseTargetOffsetTG", "is_using_target_offset", 1,
     _NoTruth(), TypeError, None),
    ("target-no-truth", "SetTarget", "GetTarget", None, _NoTruth(),
     TypeError, "_target"),
]
SDK_IDS = [c[0] for c in SDK_CASES]


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("case", SDK_CASES, ids=SDK_IDS)
def test_a_ship_setter_refuses_and_changes_nothing(case, row):
    _id, setter, getter, good, bad, err, counted = case
    ship = _ship()
    if setter == "UseTargetOffsetTG":
        # An offset in use: a refused write must not drop it.
        ship.set_manual_target_offset(TGPoint3(1.0, 2.0, 3.0))
    getattr(ship, setter)(good)
    _maybe_forget(row)
    h = handle_of(ship)
    assert (h is not None) == row
    before = _snap(getattr(ship, getter)())
    dump = repr(_h.combat_dump(h)) if row else None
    refusals = nc.setter_refusals()
    with pytest.raises(err) as info:
        getattr(ship, setter)(bad)
    assert type(info.value) is err
    assert handle_of(ship) == h
    assert _snap(getattr(ship, getter)()) == before
    if row:
        assert repr(_h.combat_dump(h)) == dump
    want = dict(refusals)
    if counted is not None:
        want[counted] = want.get(counted, 0) + 1
        assert counted in str(info.value)
    assert nc.setter_refusals() == want


class _BadPoint(TGPoint3):
    """A TGPoint3 whose x float() refuses (a component written raw)."""

    def __getattribute__(self, name):
        if name == "x":
            return object()
        return super().__getattribute__(name)


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("factory,name,good,bad", [
    (lambda: WeaponSystem("V"), "_target_offset", TGPoint3(1.0, 2.0, 3.0),
     _BadPoint()),
], ids=["offset-bad-component"])
def test_a_total_encoding_validates_before_any_write(factory, name, good,
                                                      bad, row):
    """Final fix wave (Task 1 minor): RGBA and OFFSET map a value of the
    wrong shape to unset, but a value of the right shape their encoding
    still cannot take (an int past float's range in a colour, a TGPoint3
    whose component float() refuses) raises TypeError at the setter before
    anything is written, as every other field's (never after the dict
    write, never at a later register)."""
    obj = factory()
    setattr(obj, name, good)
    _maybe_forget(row)
    before = _snap(getattr(obj, name))
    with pytest.raises(TypeError):
        setattr(obj, name, bad)
    assert _snap(getattr(obj, name)) == before
    assert (handle_of(obj) is not None) is row


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("factory,name,value", [
    (lambda: WeaponSystem("V"), "_target", 5),
    (lambda: WeaponSystem("V"), "_target_offset", "x"),
    (_ship, "_target_subsystem", 5),
], ids=["owned-ref", "owned-offset", "ref"])
def test_total_encoders_accept_every_value(factory, name, value, row):
    """Descriptors whose encoding is total (an unnameable referent is -2, a
    non-point offset is unset) have no bad value: the write keeps the row
    (our design: their readers already handle every value). The hull box
    left this list in Stage 7b Task 3: it is owned and refuses a malformed
    box, counted (spec 2026-11-18 §5.2; test_stage7b_ship_object_fields).
    The speed setpoint and the turn goal left it in Stage 7c (owned: they
    refuse, CASES)."""
    obj = factory()
    _maybe_forget(row)
    h = handle_of(obj)
    setattr(obj, name, value)
    assert handle_of(obj) == h


# The 37 OwnedField declarations of Stages 3a and 3b, now OwnedScalar (20
# left: the subsystems' 17 are native since C runtime phase 2 Task 9).
FORMER_OWNED_FIELDS = {
    weapon_subsystems._EnergyWeaponFireMixin: {
        "_charge_level": float, "_firing": bool, "_depleted": bool,
        "_beam_on_countdown": float, "_dwell": float},
    weapon_subsystems.Weapon: {"_firing": bool, "_fire_timer": float},
    weapon_subsystems.WeaponSystem: {
        "_fire_timer": float, "_fire_held": bool, "_force_update": bool,
        "_last_weapon_idx": int, "_last_group_fired": int,
        "_group_fire_mode": int},
    weapon_subsystems.TorpedoAmmoType: {"_available": int},
    weapon_subsystems.TorpedoSystem: {"_last_system_fire_time": float},
    weapon_subsystems.TractorBeamSystem: {
        "_was_firing": bool, "_next_emitter_index": int},
    weapon_subsystems.PulseWeapon: {"_cooldown_remaining": float},
    weapon_subsystems.TorpedoTube: {
        "_num_ready": int, "_last_fire_time": float},
    # The subsystems' (PoweredSubsystem 4, ShieldSubsystem 1,
    # PowerSubsystem 9, CloakingSubsystem 3) are their native record's since
    # C runtime phase 2 Task 9: no descriptor.
}


def test_every_former_owned_field_is_an_owned_scalar():
    n = 0
    for cls, names in FORMER_OWNED_FIELDS.items():
        for name, kind in names.items():
            f = cls.__dict__[name]
            assert type(f) is nc.OwnedScalar, (cls.__name__, name)
            assert f._type is kind, (cls.__name__, name)
            n += 1
    assert n == 20


def test_no_engine_class_declares_a_plain_owned_field():
    """No mirrored class keeps an unvalidated OwnedField."""
    for mod in (objects, ships, subsystems, weapon_subsystems):
        for _n, cls in inspect.getmembers(mod, inspect.isclass):
            for name, f in vars(cls).items():
                assert type(f) is not nc.OwnedField, (cls.__name__, name)


def test_ramp_field_is_gone():
    assert not hasattr(nc, "RampField")


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
def test_sdk_setters_normalise_before_validation(row):
    """The SDK-facing setters normalise before the descriptor sees the
    value, so 3e's validation never meets what a setter accepted. Recorded
    on the base commit 4edec5634 (with a row and with none): SetMaxCondition("5") reads
    5.0 max and condition (with a row; row-less it is a refusal since Stage
    3e Task 6), SetRadius("2") 2.0 (subsystem and ship), a
    phaser system's SetPowerLevel(1.0) 1 (row 1), a ship's SetStationary(1.5)
    the int 1 (the deleted body's int(v); C runtime phase 2 Task 13); every
    row kept."""
    sub = ShipSubsystem("S")
    ship = _ship()
    phasers = PhaserSystem("P")
    _maybe_forget(row)
    sub.SetMaxCondition("5")
    if row:
        assert sub.GetMaxCondition() == 5.0
        assert sub.GetCondition() == 5.0
    else:
        # Stage 3e Task 6: a row-less subsystem's SetMaxCondition is a
        # refusal (damage_refusals no_row): nothing changes.
        assert sub.GetMaxCondition() == 1.0
        assert nc.damage_refusals() == {"no_row": 1}
    sub.SetRadius("2")
    assert sub.GetRadius() == 2.0
    ship.SetRadius("2")
    assert ship.GetRadius() == 2.0
    phasers.SetPowerLevel(1.0)
    assert phasers.GetPowerLevel() == 1
    ship.SetStationary(1.5)                 # int(v), as the deleted body
    assert ship.IsStationary() == 1 and type(ship.IsStationary()) is int
    assert type(phasers.GetPowerLevel()) is int
    for obj in (sub, ship, phasers):
        assert (handle_of(obj) is not None) == row
    if row:
        assert _h.combat_dump(handle_of(phasers))["_power_level"] == 1
