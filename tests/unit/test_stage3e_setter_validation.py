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
    # Scalar NativeFields.
    ("float", lambda: ShipSubsystem("V"), "_radius", 1.5, "abc"),
    ("float-object", lambda: ShipSubsystem("V"), "_radius", 1.5, object()),
    ("int", _ship, "_alert_level", 1, "x"),
    ("int64", _ship, "_alert_level", 1, 2 ** 63),
    ("bool", _ship, "_use_target_offset", True, _NoTruth()),
    ("int-stationary", _ship, "_stationary", 1, 1.5),
    ("opt-int", lambda: TorpedoSystem("V"), "_selected_slot", 1, "x"),
    ("truth", _ship, "_target", None, _NoTruth()),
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
    ("vec3", lambda: ShipSubsystem("V"), "_direction",
     TGPoint3(0.0, 1.0, 0.0), 5),
    ("vec3-short", lambda: ShipSubsystem("V"), "_direction",
     TGPoint3(0.0, 1.0, 0.0), (1.0, 2.0)),
    ("spheres", _nebula, "_spheres", [(0.0, 0.0, 0.0, 1.0)], [(1.0, 2.0)]),
    ("ids-list", lambda: SensorSubsystem("V"), "_probe_ids", [1, 2], ["a"]),
    ("ids-set", lambda: SensorSubsystem("V"), "_known_objects", set(),
     {object()}),
    ("ids-int64", lambda: SensorSubsystem("V"), "_probe_ids", [1], [2 ** 63]),
    # Ref lists and the slot map.
    ("ref-list", lambda: ShipSubsystem("V"), "_children", [], 5),
    ("slot-map-not-dict", lambda: TorpedoSystem("V"), "_ammo_by_slot", {},
     [1, 2]),
    ("slot-map-bad-slot", lambda: TorpedoSystem("V"), "_ammo_by_slot", {},
     {"x": None}),
    # Float lists: a list or tuple of numbers (owned since Stage 7b, so a
    # read is a tuple and a tuple writes back; anything else is refused).
    ("float-list-set", lambda: ShieldSubsystem("V"), "_charge_per_second",
     [1.0] * 6, {1.0}),
    ("float-list-str", lambda: ShieldSubsystem("V"), "_charge_per_second",
     [1.0] * 6, ["x"] * 6),
    ("has-shields-set", lambda: ShieldSubsystem("V"), "_max_shields",
     [1.0] * 6, {1.0}),
    # Each _OwnedAggregate subclass.
    ("owned-float-list", lambda: ShieldSubsystem("V"), "_current_shields",
     [1.0] * 6, ["x"] * 6),
    ("owned-float-list-scalar", lambda: ShieldSubsystem("V"),
     "_current_shields", [1.0] * 6, 5),
    ("owned-ramp", lambda: ShieldSubsystem("V"), "_ramp_fraction",
     [None] * 6, ["x"] * 6),
    ("owned-notified-set", lambda: RepairSubsystem("V"),
     "_cannot_complete_notified", set(), 5),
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
    ("owned-scalar-float", lambda: ShieldSubsystem("V"), "_charge_accum",
     1.0, "1.0"),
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


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("field", ["_current_shields", "_ramp_fraction"])
def test_set_at_rejects_a_non_number(field, row):
    """Both `set_at`s convert BEFORE their try: "x" raises TypeError and
    changes nothing (before 3e float("x") inside it dropped the row)."""
    sub = ShieldSubsystem("V")
    setattr(sub, field, [0.5] * 6)
    _maybe_forget(row)
    h = handle_of(sub)
    before = _snap(getattr(sub, field))
    desc = ShieldSubsystem.__dict__[field]
    with pytest.raises(TypeError):
        desc.set_at(sub, 0, "x")
    assert handle_of(sub) == h
    assert _snap(getattr(sub, field)) == before


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
def test_set_at_keeps_accepting_what_float_takes(row):
    """Today's accepted inputs stay accepted: an int, a numeric string (as
    float() takes it), and None for the ramp."""
    sub = ShieldSubsystem("V")
    sub._current_shields = [0.0] * 6
    sub._ramp_fraction = [None] * 6
    _maybe_forget(row)
    ShieldSubsystem._current_shields.set_at(sub, 0, 3)
    ShieldSubsystem._ramp_fraction.set_at(sub, 1, 0.25)
    ShieldSubsystem._ramp_fraction.set_at(sub, 1, None)
    assert float(sub._current_shields[0]) == 3.0
    assert sub._ramp_fraction[1] is None


class _BadPoint(TGPoint3):
    """A TGPoint3 whose x float() refuses (a component written raw)."""

    def __getattribute__(self, name):
        if name == "x":
            return object()
        return super().__getattribute__(name)


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("factory,name,good,bad", [
    (lambda: ShipSubsystem("V"), "_outer_shell_color", (1.0, 0.5, 0.0, 1.0),
     (1.0, 0.5, 0.0, 10 ** 400)),
    (lambda: WeaponSystem("V"), "_target_offset", TGPoint3(1.0, 2.0, 3.0),
     _BadPoint()),
], ids=["rgba-int-past-float", "offset-bad-component"])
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


def test_set_at_without_a_row_stores_what_the_row_would_hold():
    """Final fix wave (Task 1 minor): set_at with no row stores float() of
    the value (what the row would hold), not the raw value, so a numeric
    string it accepted cannot make a later register raise half-way through
    its push."""
    sub = ShieldSubsystem("V")
    sub._current_shields = [0.0] * 6
    sub._ramp_fraction = [None] * 6
    nc.forget_rows()
    ShieldSubsystem._current_shields.set_at(sub, 0, "2.5")
    ShieldSubsystem._ramp_fraction.set_at(sub, 1, "0.25")
    # Row-less, the owned getter reads the stored list itself.
    assert handle_of(sub) is None
    assert sub._current_shields[0] == 2.5
    assert type(sub._current_shields[0]) is float
    assert sub._ramp_fraction[1] == 0.25
    assert type(sub._ramp_fraction[1]) is float
    nc.register(sub, "Subsystem")
    assert handle_of(sub) is not None
    assert sub._current_shields[0] == 2.5
    assert sub._ramp_fraction[1] == 0.25


@pytest.mark.parametrize("row", [True, False], ids=["row", "no-row"])
@pytest.mark.parametrize("factory,name,value", [
    (lambda: WeaponSystem("V"), "_target", 5),
    (lambda: WeaponSystem("V"), "_target_offset", "x"),
    (_ship, "_target_subsystem", 5),
    (lambda: ShipSubsystem("V"), "_parent_ship", 5),
], ids=["owned-ref", "owned-offset", "ref", "parent-ref"])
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


# The 37 OwnedField declarations of Stages 3a and 3b, now OwnedScalar.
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
    subsystems.PoweredSubsystem: {
        "_power_wanted": float, "_power_received": float,
        "_efficiency": float, "_power_factor": float},
    subsystems.ShieldSubsystem: {"_charge_accum": float},
    subsystems.PowerSubsystem: {
        "_available_power": float, "_main_battery_power": float,
        "_backup_battery_power": float, "_main_conduit_current": float,
        "_backup_conduit_current": float, "_interval_elapsed": float,
        "_power_dispensed": float, "_power_wanted_total": float,
        "_breach_fired": bool},
    subsystems.CloakingSubsystem: {
        "_cloak_state": int, "_transition_elapsed": float,
        "_backup_reserve": float},
}


def test_every_former_owned_field_is_an_owned_scalar():
    n = 0
    for cls, names in FORMER_OWNED_FIELDS.items():
        for name, kind in names.items():
            f = cls.__dict__[name]
            assert type(f) is nc.OwnedScalar, (cls.__name__, name)
            assert f._type is kind, (cls.__name__, name)
            n += 1
    assert n == 37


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
