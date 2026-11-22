"""Native App layer Stage 3d Task 1 (our design): the condition scalars
Python alone writes are OWNED by the C++ mirror row, through 3c's validating
OwnedScalar, plus the int kind OwnedScalar gained for it."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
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
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import ShipSubsystem  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

# (class, attribute, kind, a representable value)
# (The subsystem's condition family -- `_max_condition`, `_condition`,
# `_disabled_percentage`, `_repair_complexity`, `_destroyed`, `_invincible`,
# `_critical`, `_threshold_state` -- is its native record's since C runtime
# phase 2 Task 9: no descriptor; tests/unit/test_subsystems_native.py.)
# (ShipClass's `_hurtable` and `_invincible` are its native record's since C
# runtime phase 2 Task 13, no descriptor: their App setters are C, SHIP_FLAGS
# below.)
FIELDS = [
    (ShipSubsystem, "_radiation_out", bool, True),
]
IDS = ["%s.%s" % (c.__name__, n) for c, n, _k, _v in FIELDS]

# (setter, getter, the record's dump key, a value the setter takes, what
# the getter and the record then read)
SHIP_FLAGS = [
    ("SetHurtable", "IsHurtable", "_hurtable", False, 0),
    ("SetInvincible", "IsInvincible", "_invincible", True, 1),
]
SHIP_IDS = [f[0] for f in SHIP_FLAGS]


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _make(cls):
    return (App.ShipClass_Create("Own") if cls is ShipClass
            else ShipSubsystem("Own"))


def _row_value(obj, cls, name, kind):
    field = cls.__dict__[name]
    code = nc._push_code("PUSH_FLOAT" if kind is float else "PUSH_BOOL")
    return _h.combat_get_scalar(handle_of(obj), nc._fid(field._key),
                                code)


def test_owned_int_accepts_bool_and_integral_float():
    class C:
        x = nc.OwnedScalar(int, key="_threshold_state")
    c = C()
    c.x = True
    assert c.x == 1 and type(c.x) is int
    c.x = 2.0
    assert c.x == 2
    for bad in (2.5, "1", None):
        with pytest.raises(TypeError, match="x"):
            c.x = bad
        assert c.x == 2


@pytest.mark.parametrize("value,out", [(True, True), (1, False),
                                       (1.0, False), (False, False)])
def test_radiation_out_is_out_only_when_it_is_true(value, out):
    """`_radiation_out` is IS_TRUE (Stage 3d Task 1 ruling): its readers
    test `is True`, so a truthy non-bool such as 1 reads as not out."""
    from engine.appc import subsystems
    sub = ShipSubsystem("Rad")
    sub._radiation_out = value
    assert (sub._radiation_out is True) is out
    assert bool(subsystems._is_offline(sub)) is out


@pytest.mark.parametrize("cls,name,kind,value", FIELDS, ids=IDS)
def test_condition_scalars_are_owned(cls, name, kind, value):
    assert isinstance(cls.__dict__[name], nc.OwnedScalar)
    obj = _make(cls)
    assert handle_of(obj) is not None
    setattr(obj, name, value)
    assert name not in obj.__dict__     # owned-guard: dynamic name
    assert _row_value(obj, cls, name, kind) == value
    assert getattr(obj, name) == value


@pytest.mark.parametrize("setter,getter,key,value,want", SHIP_FLAGS,
                         ids=SHIP_IDS)
def test_ship_condition_flags_are_the_native_records(setter, getter, key,
                                                     value, want):
    """C runtime phase 2 Task 13: the App setter writes the ship's native
    record, nothing in the instance dict; the getter reads it (0 / 1)."""
    ship = App.ShipClass_Create("Own")
    assert handle_of(ship) is not None
    getattr(ship, setter)(value)
    assert key not in ship.__dict__     # owned-guard: the record's
    assert _h.combat_dump(handle_of(ship))[key] == want
    got = getattr(ship, getter)()
    assert got == want and type(got) is int


@pytest.mark.parametrize("setter,getter,key,value,want", SHIP_FLAGS,
                         ids=SHIP_IDS)
def test_ship_condition_flag_bad_write_raises_and_keeps_row(
        setter, getter, key, value, want):
    """A value with no truth value: the App setter raises bool()'s own
    error, ValueError here (the deleted body was `self._hurtable =
    bool(v)`, 7506c057a ships.py: its bool() raised before the owned
    descriptor saw a value), and nothing changes."""
    class NoTruth:
        def __bool__(self):
            raise ValueError("no truth")
    ship = App.ShipClass_Create("Own")
    getattr(ship, setter)(value)
    slot = handle_of(ship)
    dump = repr(_h.combat_dump(slot))
    with pytest.raises(ValueError, match="no truth"):
        getattr(ship, setter)(NoTruth())
    assert handle_of(ship) == slot
    assert getattr(ship, getter)() == want
    assert repr(_h.combat_dump(slot)) == dump


@pytest.mark.parametrize("cls,name,kind,value", FIELDS, ids=IDS)
def test_bad_write_raises_and_keeps_row(cls, name, kind, value):
    obj = _make(cls)
    setattr(obj, name, value)
    slot = handle_of(obj)
    bad = "x" if kind is float else object()
    if kind is bool:
        class NoTruth:
            def __bool__(self):
                raise ValueError("no truth")
        bad = NoTruth()
    with pytest.raises(TypeError):
        setattr(obj, name, bad)
    assert handle_of(obj) == slot
    assert getattr(obj, name) == value


@pytest.mark.parametrize("configured", [True, False])
def test_get_critical_reads_an_int_as_before_3d(configured):
    """GetCritical() answers 0 / 1 ints, as it did before the field was an
    owned bool (stock hardpoints only ever SetCritical(0) / (1)); a value
    above 1 reads 1 (the owned field holds a bool)."""
    if not configured:
        nc._unconfigure()
    sub = ShipSubsystem("Crit")
    assert nc._enabled is configured
    for v, want in ((0, 0), (1, 1), (True, 1), (2, 1), (0.0, 0)):
        sub.SetCritical(v)
        got = sub.GetCritical()
        assert got == want and type(got) is int, (v, got)


def test_preconfigure_value_moves_into_row():
    """A subsystem built before the first configure() has no row (Stage
    7a D1): its values sit in its parked record (C runtime phase 2 Task 9)
    until configure() gives it the row and moves them in."""
    nc._unconfigure()
    sub = ShipSubsystem("Early")
    _sm.put(sub, _max_condition=750.0, _condition=75.0, _threshold_state=1)
    for name in ("_max_condition", "_condition", "_threshold_state"):
        assert name not in sub.__dict__     # owned-guard: the record's
    nc.configure({})
    row = _h.combat_dump(handle_of(sub))
    assert (row["_max_condition"], row["_condition"],
            row["_threshold_state"]) == (750.0, 75.0, 1)


def test_hand_back_at_drop():
    """forget_rows (a test's mirror wipe; _drop went in Stage 3e) hands
    every owned value back into the __dict__. A ship's condition flags are
    its native record's (C runtime phase 2 Task 13): the record parks with
    them, nothing is handed back, and the getters still answer."""
    sub = ShipSubsystem("Drop")
    for _c, name, _k, value in FIELDS:
        setattr(sub, name, value)
    forget_row(sub)
    for _c, name, _k, value in FIELDS:
        assert sub.__dict__[name] == value
    ship = App.ShipClass_Create("DropShip")
    for setter, _g, _key, value, _w in SHIP_FLAGS:
        getattr(ship, setter)(value)
    forget_row(ship)
    assert handle_of(ship) is None
    for _s, getter, key, _v, want in SHIP_FLAGS:
        assert key not in ship.__dict__     # owned-guard: the record's
        assert getattr(ship, getter)() == want


def test_native_damage_writes_no_condition_into_dict():
    """A native condition write lands in the row only: no copy-back of
    `_condition` / `_threshold_state` into the subsystem's __dict__, and
    the crossing still emits its SUBSYS_EVENT entry."""
    from engine.appc import effect_queue as eq
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem
    eq.reset()
    try:
        ship = ShipClass_Create("NoCopyBack")
        sensor = SensorSubsystem("Sensors")
        sensor.SetMaxCondition(100.0)
        ship.SetSensorSubsystem(sensor)
        _h.combat_effect_take()             # anything setup queued
        assert nc.set_condition(sensor, 10.0, None, ship) is True
        assert "_condition" not in sensor.__dict__   # owned-guard: no copy
        assert "_threshold_state" not in sensor.__dict__  # owned-guard: same
        assert sensor.GetCondition() == 10.0
        assert _sm.get(sensor, '_threshold_state') == 1               # disabled
        taken = [(eq.KIND_NAMES[k], ops[:2])
                 for k, _native, ops in _h.combat_effect_take()]
        assert ("SUBSYS_EVENT", (sensor, eq.SUBSYS_DISABLED)) in taken
    finally:
        eq.reset()



# ── Task 3: condition watcher values owned by the subsystem's row ───────────

def _watch_row(sub, which):
    """The row's (checks, value) for `sub`'s condition watcher `which`."""
    cf, vf = (("cond_watch_checks", "cond_watch_value") if which == 0
              else ("comb_watch_checks", "comb_watch_value"))
    h = handle_of(sub)
    return (_h.combat_get_scalar(h, nc._fid(cf), nc._push_code("PUSH_INT")),
            _h.combat_get_scalar(h, nc._fid(vf), nc._push_code("PUSH_FLOAT")))


def _sensor_on_ship(name):
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem
    ship = ShipClass_Create(name)
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(200.0)
    ship.SetSensorSubsystem(sensor)
    return ship, sensor


@pytest.mark.parametrize("slot", ["_condition_watcher", "_combined_watcher"])
def test_adopted_condition_watcher_value_is_row_owned(slot):
    """C runtime phase 2 Task 10 fix round 1: the subsystem makes and adopts
    its condition watchers (GetConditionWatcher /
    GetCombinedPercentageWatcher), and the record owns the value."""
    from engine.appc import effect_queue as eq
    which = (eq.WATCH_CONDITION if slot == "_condition_watcher"
             else eq.WATCH_COMBINED)
    sub = ShipSubsystem("Watched")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(75.0)
    w = (sub.GetConditionWatcher() if which == eq.WATCH_CONDITION
         else sub.GetCombinedPercentageWatcher())
    assert sub.__dict__[slot] is w
    assert w._cond_owner is sub and w._cond_which == which
    assert "_value" not in w.__dict__           # the record holds it
    assert _watch_row(sub, which) == (0, 0.75)
    assert w._value == 0.75
    assert w.GetWatchedVariable() == 0.75
    w._value = 0.25
    assert "_value" not in w.__dict__
    assert _watch_row(sub, which)[1] == 0.25
    assert w._value == 0.25

def test_condition_watcher_reads_row_after_native_damage(monkeypatch):
    """A native condition write commits the watcher's value in the row
    only; the watcher reads it there, equal (float.hex) to what the Python
    body commits on a twin."""
    from engine.appc import effect_queue as eq
    eq.reset()
    try:
        _ship, sensor = _sensor_on_ship("RowWatch")
        w = sensor.GetConditionWatcher()
        assert "_value" not in w.__dict__
        assert nc.set_condition(sensor, 5.0) is True
        assert "_value" not in w.__dict__       # nothing copied back
        # (The Python body this was compared with is deleted, C runtime
        # phase 2 Task 9: the native chain is the one condition write.)
        assert w._value == 5.0 / 200.0
    finally:
        eq.reset()


def test_forget_row_keeps_the_watcher_value_in_the_record():
    """At forget_row the record is parked and keeps the watcher's value (C
    runtime phase 2 Task 10 fix round 1: nothing is handed back into the
    watcher's dict)."""
    sub = ShipSubsystem("HandBack")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(50.0)
    w = sub.GetConditionWatcher()
    w._value = 0.125
    assert "_value" not in w.__dict__
    from engine.appc import effect_queue
    effect_queue.boundary()     # the writes' own entries, before the wipe
    forget_row(sub)
    assert "_value" not in w.__dict__
    assert w._value == 0.125

def test_preconfigure_watcher_value_moves_into_row():
    """A watcher made before the mirror is live keeps its value in the
    parked record; configure() registering the subsystem moves it into the
    row."""
    from engine.appc import effect_queue as eq
    nc._unconfigure()
    sub = ShipSubsystem("EarlyWatch")
    w = sub.GetConditionWatcher()
    w._value = 0.625                # a parked record write
    assert "_value" not in w.__dict__ and w._value == 0.625
    nc.configure({})
    assert "_value" not in w.__dict__
    assert _watch_row(sub, eq.WATCH_CONDITION) == (0, 0.625)
    assert w._value == 0.625

def test_write_applier_writes_no_python_object():
    """combat_write_apply.cc resolves handles only (Stage 3d): no store
    into an object's attributes or __dict__ is left. Its one mutation is
    the pin of a resolved object in the walk's own pins dict."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "native" / "src" / "host"
           / "combat_write_apply.cc").read_text()
    code = re.sub(r"//[^\n]*", "", src)
    for banned in ("PyObject_SetAttr", "PyObject_SetItem",
                   "PyObject_GenericSetAttr", '"_value"', '"_condition"',
                   '"_threshold_state"'):
        assert banned not in code, banned
    sets = re.findall(r"PyDict_SetItem\w*\(([^,]*),", code)
    assert sets == ["c.pins"], sets
