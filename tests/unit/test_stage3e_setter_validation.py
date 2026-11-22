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
    PhaserSystem, TorpedoAmmoType)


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
    # setters convert, test_subsystems_native.)
    ("int", _ship, "_alert_level", 1, "x"),
    ("int64", _ship, "_alert_level", 1, 2 ** 63),
    ("bool", _ship, "_use_target_offset", True, _NoTruth()),
    ("int-stationary", _ship, "_stationary", 1, 1.5),
    ("truth", _ship, "_target", None, _NoTruth()),
    # Stage 7c Task 2: the speed setpoint and the turn goal are owned and
    # refuse what the row cannot hold (before, total encoders: [0]*6 / [0]).
    ("speed-setpoint", _ship, "_speed_setpoint",
     (1.0, TGPoint3(0.0, 1.0, 0.0), 0), "x"),
    ("turn-goal", _ship, "_turn_goal",
     [("loc", TGPoint3(1.0, 2.0, 3.0)), None], "x"),
    # Encoded NativeFields. (A weapon's own -- `_selected_slot`,
    # `_power_level`, `_ammo_by_slot`, `_target_list`, `_engage_state`,
    # `_firing`, `_target`, `_target_offset` -- are its native record's since
    # C runtime phase 2 Task 11: no descriptor, and their App setters convert
    # as the deleted Python bodies did, `int(level)`; test_weapons_native.)
    ("class-default-index", lambda: PoweredSubsystem("V"), "POWER_MODE", 1,
     "x"),
    ("spheres", _nebula, "_spheres", [(0.0, 0.0, 0.0, 1.0)], [(1.0, 2.0)]),
    ("ids-list", lambda: SensorSubsystem("V"), "_probe_ids", [1, 2], ["a"]),
    ("ids-set", lambda: SensorSubsystem("V"), "_known_objects", set(),
     {object()}),
    ("ids-int64", lambda: SensorSubsystem("V"), "_probe_ids", [1], [2 ** 63]),
    # Each _OwnedAggregate subclass left on a descriptor.
    ("owned-point", _ship, "_current_angular_velocity",
     TGPoint3(0.0, 0.0, 0.0), "x"),
    ("owned-opt-tuple", _ship, "_motion_vel", None, "x"),
    ("owned-pose-map", _ship, "_articulation_poses", {}, 5),
    # The 37 former OwnedFields, one of each kind left on a descriptor.
    ("owned-scalar-bool", lambda: TorpedoAmmoType("V"), "_unlimited", True,
     _NoTruth()),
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
    setattr(obj, name, value)
    assert handle_of(obj) == h


# The 37 OwnedField declarations of Stages 3a and 3b, now OwnedScalar (3
# left: the subsystems' 17 are native since C runtime phase 2 Task 9, and
# the weapons' 14 but SetupProperties' `_charge_level` / `_num_ready` and
# the ammo's `_available` since Task 11).
FORMER_OWNED_FIELDS = {
    weapon_subsystems._EnergyWeaponFireMixin: {"_charge_level": float},
    weapon_subsystems.TorpedoAmmoType: {"_available": int},
    weapon_subsystems.TorpedoTube: {"_num_ready": int},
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
    assert n == 3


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
    phaser system's SetPowerLevel(1.0) 1 (row 1); every row kept."""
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
    assert type(phasers.GetPowerLevel()) is int
    for obj in (sub, ship, phasers):
        assert (handle_of(obj) is not None) == row
    if row:
        assert _h.combat_dump(handle_of(phasers))["_power_level"] == 1
