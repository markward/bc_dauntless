"""The power class defaults are plain class constants; each instance's value
is its native record's member, written at init from its class's constant
(T20 slice 20-NC, Ruling T20-1 D8 / T20-2 NC-1; native/src/host/
subsystems_native.cc init_kind).

PoweredSubsystem.POWER_MODE / DRAWS_DIRECT_FROM_MAIN, CloakingSubsystem's
POWER_MODE and CLOAK_RESERVE_DRAIN_PER_SECOND and TractorBeamSystem's
DRAWS_DIRECT_FROM_MAIN were OwnedClassDefault descriptors: a class read gave
the constant, registration pushed it into the row. They are plain constants
now (SDK and class reads unchanged), and the record's members (SubsystemPowered
POWER_MODE / DRAWS_DIRECT_FROM_MAIN, SubsystemCloak
CLOAK_RESERVE_DRAIN_PER_SECOND), which the native power pump reads, are
written from `type(self)`'s constant (the MRO: a subclass's own wins) when
the class's __init__ level runs. No instance override is read (NC-5): a
test writes the record through tests/helpers/sub_members.py."""
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import subsystems as ss
from engine.appc import weapon_subsystems as ws
from engine.appc.subsystems import (
    CloakingSubsystem, PoweredSubsystem, PSM_BACKUP_FIRST, PSM_BACKUP_ONLY,
    PSM_MAIN_FIRST, SensorSubsystem)
from tests.helpers import sub_members as _sm
from tests.helpers.rowless import forget_row

NAMES = ("POWER_MODE", "DRAWS_DIRECT_FROM_MAIN",
         "CLOAK_RESERVE_DRAIN_PER_SECOND")

#: (class, name, the class's constant, its type)
DECLARED = [
    (PoweredSubsystem, "POWER_MODE", PSM_MAIN_FIRST, int),
    (PoweredSubsystem, "DRAWS_DIRECT_FROM_MAIN", False, bool),
    (CloakingSubsystem, "POWER_MODE", PSM_BACKUP_ONLY, int),
    (CloakingSubsystem, "CLOAK_RESERVE_DRAIN_PER_SECOND", 1000.0, float),
    (ws.TractorBeamSystem, "DRAWS_DIRECT_FROM_MAIN", True, bool),
]

#: (class, name, the record's value at init)
INIT = [
    (SensorSubsystem, "POWER_MODE", PSM_MAIN_FIRST),
    (SensorSubsystem, "DRAWS_DIRECT_FROM_MAIN", False),
    (ss.ShieldSubsystem, "POWER_MODE", PSM_MAIN_FIRST),
    (CloakingSubsystem, "POWER_MODE", PSM_BACKUP_ONLY),
    (CloakingSubsystem, "DRAWS_DIRECT_FROM_MAIN", False),
    (CloakingSubsystem, "CLOAK_RESERVE_DRAIN_PER_SECOND", 1000.0),
    (ws.TractorBeamSystem, "DRAWS_DIRECT_FROM_MAIN", True),
    (ws.TractorBeamSystem, "POWER_MODE", PSM_MAIN_FIRST),
    (ws.PhaserSystem, "DRAWS_DIRECT_FROM_MAIN", False),
]


def _off_main(fn):
    errors = []

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - returned to the test
            errors.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return errors


@pytest.mark.parametrize("cls, name, value, typ", DECLARED,
                         ids=lambda v: getattr(v, "__name__", str(v)))
def test_each_class_default_is_a_plain_constant(cls, name, value, typ):
    d = vars(cls)[name]
    assert type(d) is typ and d == value


@pytest.mark.parametrize("cls, name, value", INIT,
                         ids=lambda v: getattr(v, "__name__", str(v)))
def test_the_record_holds_the_class_constant_from_init(cls, name, value):
    sub = cls("X")
    got = _sm.get(sub, name)
    assert type(got) is type(value) and got == value
    assert _h.combat_dump(_h.handle_of(sub))[name] == value
    assert name not in sub.__dict__


def test_a_subclass_constant_wins():
    class Mod(SensorSubsystem):
        POWER_MODE = PSM_BACKUP_FIRST
        DRAWS_DIRECT_FROM_MAIN = 1

    class ModCloak(CloakingSubsystem):
        CLOAK_RESERVE_DRAIN_PER_SECOND = 7

    m, c = Mod("M"), ModCloak("C")
    assert _sm.get(m, "POWER_MODE") == PSM_BACKUP_FIRST
    assert _sm.get(m, "DRAWS_DIRECT_FROM_MAIN") is True
    got = _sm.get(c, "CLOAK_RESERVE_DRAIN_PER_SECOND")
    assert type(got) is float and got == 7.0
    assert _sm.get(c, "POWER_MODE") == PSM_BACKUP_ONLY


def test_an_instance_attribute_after_init_is_not_read():
    """NC-5: the constant is read ONCE, at init; an instance attribute a
    mod writes later shadows nothing the pump reads (the deleted descriptor
    took it as an override)."""
    s = SensorSubsystem("S")
    s.POWER_MODE = PSM_BACKUP_ONLY
    assert _sm.get(s, "POWER_MODE") == PSM_MAIN_FIRST
    assert _h.combat_dump(_h.handle_of(s))["POWER_MODE"] == PSM_MAIN_FIRST


def test_a_class_constant_the_record_cannot_hold_is_refused_at_init():
    class Bad(SensorSubsystem):
        POWER_MODE = 2.5

    class BadDrain(CloakingSubsystem):
        CLOAK_RESERVE_DRAIN_PER_SECOND = "fast"
    n = nc.setter_refusals()
    with pytest.raises(TypeError,
                       match="POWER_MODE cannot hold 'float': not integral"):
        Bad("B")
    with pytest.raises(TypeError, match="CLOAK_RESERVE_DRAIN_PER_SECOND "
                                        "cannot hold 'str': not a number"):
        BadDrain("B")
    got = nc.setter_refusals()
    assert got.get("POWER_MODE", 0) == n.get("POWER_MODE", 0) + 1
    assert got.get("CLOAK_RESERVE_DRAIN_PER_SECOND", 0) == \
        n.get("CLOAK_RESERVE_DRAIN_PER_SECOND", 0) + 1


def test_a_subsystem_made_before_configure_takes_its_record_to_its_row():
    nc._unconfigure()
    try:
        c = CloakingSubsystem("Early")
        assert _h.handle_of(c) is None
        assert _sm.get(c, "POWER_MODE") == PSM_BACKUP_ONLY
    finally:
        nc.configure({})
    row = _h.combat_dump(_h.handle_of(c))
    assert row["POWER_MODE"] == PSM_BACKUP_ONLY
    assert row["CLOAK_RESERVE_DRAIN_PER_SECOND"] == 1000.0


def test_a_rowless_subsystem_keeps_a_written_value_and_its_row_takes_it():
    t = ws.TractorBeamSystem("T")
    _sm.put(t, POWER_MODE=PSM_BACKUP_FIRST, DRAWS_DIRECT_FROM_MAIN=False)
    forget_row(t)
    assert _h.handle_of(t) is None
    assert _sm.get(t, "POWER_MODE") == PSM_BACKUP_FIRST
    assert _sm.get(t, "DRAWS_DIRECT_FROM_MAIN") is False
    nc.register(t, "Subsystem")
    row = _h.combat_dump(_h.handle_of(t))
    assert row["POWER_MODE"] == PSM_BACKUP_FIRST
    assert row["DRAWS_DIRECT_FROM_MAIN"] == 0


# ── The test-only raw write (sub_members) ───────────────────────────────────

def test_the_raw_write_converts_as_the_deleted_descriptor():
    c = CloakingSubsystem("C")
    _sm.put(c, POWER_MODE=1.0, DRAWS_DIRECT_FROM_MAIN=[1],
            CLOAK_RESERVE_DRAIN_PER_SECOND=3)
    assert _sm.get(c, "POWER_MODE") == 1
    assert _sm.get(c, "DRAWS_DIRECT_FROM_MAIN") is True
    got = _sm.get(c, "CLOAK_RESERVE_DRAIN_PER_SECOND")
    assert type(got) is float and got == 3.0
    _sm.put(c, POWER_MODE=True)
    assert _sm.get(c, "POWER_MODE") == 1


class _NoTruth:
    def __bool__(self):
        raise ValueError("no truth value")


@pytest.mark.parametrize("name, bad, why", [
    ("POWER_MODE", "x", "not an int: 'str'"),
    ("POWER_MODE", 2.5, "not integral: 2.5"),
    ("POWER_MODE", float("nan"), "not integral: nan"),
    ("POWER_MODE", 1 << 70, "does not fit the int64 row"),
    ("DRAWS_DIRECT_FROM_MAIN", _NoTruth(), "no truth value"),
    ("CLOAK_RESERVE_DRAIN_PER_SECOND", "1.5", "not a number: 'str'"),
    ("CLOAK_RESERVE_DRAIN_PER_SECOND", None, "must be a string or a real"),
])
def test_a_refused_raw_write_raises_is_counted_and_writes_nothing(
        name, bad, why):
    c = CloakingSubsystem("C")
    before = repr(_h.combat_dump(_h.handle_of(c)))
    n = nc.setter_refusals().get(name, 0)
    with pytest.raises(TypeError) as e:
        _sm.put(c, **{name: bad})
    assert str(e.value).startswith("%s cannot hold '%s': "
                                   % (name, type(bad).__name__))
    assert why in str(e.value)
    assert nc.setter_refusals().get(name, 0) == n + 1
    assert repr(_h.combat_dump(_h.handle_of(c))) == before


def test_an_off_main_raw_write_is_refused_first():
    c = CloakingSubsystem("C")
    errs = _off_main(lambda: _sm.put(c, POWER_MODE="bad"))
    assert [type(e) for e in errs] == [RuntimeError]
    assert "main thread" in str(errs[0])
    assert nc.pending_pushes() == []


def test_only_a_powered_record_answers_the_power_members():
    hull = ss.HullSubsystem("H")
    with pytest.raises(AttributeError):
        _sm.get(hull, "POWER_MODE")
    with pytest.raises(KeyError):
        _h.subsystem_member(hull, "POWER_MODE")
    sensors = SensorSubsystem("S")
    with pytest.raises(KeyError):
        _h.subsystem_member(sensors, "CLOAK_RESERVE_DRAIN_PER_SECOND")


@pytest.mark.parametrize("cls, name, value", [
    (ss.HullSubsystem, "POWER_MODE", 1),
    (ss.HullSubsystem, "DRAWS_DIRECT_FROM_MAIN", True),
    (ss.HullSubsystem, "CLOAK_RESERVE_DRAIN_PER_SECOND", 5.0),
    (ss.PoweredSubsystem, "CLOAK_RESERVE_DRAIN_PER_SECOND", 5.0),
])
def test_a_raw_write_never_types_a_row_its_record_does_not_hold(
        cls, name, value):
    """The raw write refuses a member the row's record does not hold, as
    the read does: a hull gets no Powered piece, a kind-less row no Cloak
    record (T20 slice 20-Xa; 20-NC review X m5)."""
    sub = cls("NoSuchPart")
    kind = _h.subsystem_record_kind(sub)
    before = repr(_h.combat_dump(_h.handle_of(sub)))
    with pytest.raises(AttributeError, match=name):
        _sm.put(sub, **{name: value})
    assert _h.subsystem_record_kind(sub) == kind
    assert repr(_h.combat_dump(_h.handle_of(sub))) == before
    with pytest.raises(AttributeError):
        _sm.get(sub, name)
