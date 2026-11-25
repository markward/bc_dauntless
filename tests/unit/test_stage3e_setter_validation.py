"""Native App layer Stage 3e Task 1 (spec 2026-11-14 §2.1; our design):
every mirrored descriptor validates at its setter. A value its row cannot
hold raises TypeError before any write, with or without a row, and changes
nothing: the object keeps its row (the handle), the old value reads back and
the row's dump is byte-identical. Before 3e the same write dropped the
object's row (native_combat._drop, deleted in Stage 3e Task 5)."""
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
    PoweredSubsystem, RepairSubsystem, ShieldSubsystem,
    ShipSubsystem, WarpEngineSubsystem)
from engine.appc.weapon_subsystems import (  # noqa: E402
    PhaserSystem, TorpedoAmmoType)
from tests.helpers import obj_members, ship_members  # noqa: E402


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
    # Stage 7c Task 2: the speed setpoint and the turn goal are owned and
    # refuse what the row cannot hold (before, total encoders: [0]*6 / [0]).
    # Since T20 slice 20-M1 they, and the turn flag below, are the ship's
    # native record's (no descriptor): the same refusal at the record's
    # test-only raw write (tests/helpers/ship_members.py), which the cases
    # below go through for a ship (another object's is its setattr: _write).
    ("speed-setpoint", _ship, "_speed_setpoint",
     (1.0, TGPoint3(0.0, 1.0, 0.0), 0), "x"),
    ("turn-goal", _ship, "_turn_goal",
     [("loc", TGPoint3(1.0, 2.0, 3.0)), None], "x"),
    # Encoded NativeFields. (A weapon's own -- `_selected_slot`,
    # `_power_level`, `_ammo_by_slot`, `_target_list`, `_engage_state`,
    # `_firing`, `_target`, `_target_offset` -- are its native record's since
    # C runtime phase 2 Task 11: no descriptor, and their App setters convert
    # as the deleted Python bodies did, `int(level)`; test_weapons_native.)
    # The power class default: the subsystem record's member since T20
    # slice 20-NC (the deleted OwnedClassDefault's int refusal at the
    # record's test-only raw write, through sub_members).
    ("class-default-index", lambda: PoweredSubsystem("V"), "POWER_MODE", 1,
     "x"),
    # A MetaNebula's spheres: its Object record's since T20 slice 20-NC (the
    # deleted OwnedSpheres' refusal at the record's test-only raw write).
    ("spheres", _nebula, "_spheres", [(0.0, 0.0, 0.0, 1.0)], [(1.0, 2.0)]),
    # (The sensors' id lists left with C runtime phase 2 Task 19: the
    # known set and probe list are the sensors' record, written only by
    # their C methods, tests/unit/test_sensor_known_native.py.)
    # The ship's body rate and the law's vector: record members since T20
    # slice 20-M2 (the deleted OwnedPoint's and OwnedOptTuple's refusal, at
    # the C member write, through ship_members).
    ("ship-record-point", _ship, "_current_angular_velocity",
     TGPoint3(0.0, 0.0, 0.0), "x"),
    ("ship-record-opt-tuple", _ship, "_motion_vel", None, "x"),
    # owned-pose-map is gone (C runtime phase 2 Task 16): the ship's pose
    # state is its record's member; a bad whole-value write's refusal is
    # tests/unit/test_articulation_native.py's.
    # The 37 former OwnedFields, one of each kind left on a descriptor (C
    # runtime phase 2 Task 11c: the ammo type's, the last of them, are its
    # native record's). The ship's turn flag is its record's member since
    # T20 slice 20-M1 (the C member write's refusal, through ship_members;
    # OwnedScalar's bool kind has no production user left: 20-G1 deletes
    # it). The warp engine's state is its kind record's member since T20
    # slice 20-WE (the deleted OwnedScalar(int)'s refusal at the record's
    # test-only raw write, through sub_members).
    ("ship-record-flag", _ship, "_turn_goal_owns_setpoint", True,
     _NoTruth()),
    ("warp-record-int", lambda: WarpEngineSubsystem("V"), "_warp_state", 3,
     2.5),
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


def _write(obj, name, value):
    """A record member through its family's test-only raw write
    (obj_members.put hands a ship's to ship_members and a subsystem's to
    sub_members; a MetaNebula's spheres are its Object record's since T20
    slice 20-NC); another object's descriptor through its setattr."""
    obj_members.put(obj, **{name: value})


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_bad_write_raises_and_changes_nothing(case, row):
    _id, factory, name, good, bad = case
    obj = factory()
    _write(obj, name, good)
    _maybe_forget(row)
    h = handle_of(obj)
    assert (h is not None) == row
    before = _snap(obj_members.get(obj, name))
    dump = repr(_h.combat_dump(h)) if row else None
    with pytest.raises(TypeError):
        _write(obj, name, bad)
    assert handle_of(obj) == h
    assert _snap(obj_members.get(obj, name)) == before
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


# (test_a_total_encoding_validates_before_any_write left with C runtime
# phase 2 Task 11: its one case, a weapon system's `_target_offset`, is the
# weapon record's member, no descriptor.)


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("factory,name,value", [
    (_ship, "_target_subsystem", 5),
    (_ship, "_manual_target_offset", "x"),
], ids=["ref", "owned-offset"])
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
    ship_members.put(obj, **{name: value})
    assert handle_of(obj) == h


# The 37 OwnedField declarations of Stages 3a and 3b, later OwnedScalar:
# none is left on a descriptor. The subsystems' 17 are their native record's
# since C runtime phase 2 Task 9, the weapons' 14 but SetupProperties'
# `_charge_level` / `_num_ready` and the ammo's `_available` since Task 11,
# and those three since Task 11c (the weapon record, written from C, and the
# ammo type's record).
LAST_FORMER_OWNED_FIELDS = {
    weapon_subsystems._EnergyWeaponFireMixin: ("_charge_level",),
    weapon_subsystems.TorpedoTube: ("_num_ready",),
    weapon_subsystems.TorpedoAmmoType: ("_available",),
}


def test_no_former_owned_field_is_left_on_a_descriptor():
    for cls, names in LAST_FORMER_OWNED_FIELDS.items():
        for name in names:
            for klass in cls.__mro__:
                assert name not in vars(klass), (klass.__name__, name)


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
