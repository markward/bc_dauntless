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
# phase 2 Task 9: no descriptor; tests/unit/test_subsystems_native.py;
# `_radiation_out` since Task 19: tests/unit/test_sensor_known_native.py.)
FIELDS = [
    (ShipSubsystem, "_in_repair_queue", bool, True),
    (ShipClass, "_hurtable", bool, False),
    (ShipClass, "_invincible", bool, True),
]
IDS = ["%s.%s" % (c.__name__, n) for c, n, _k, _v in FIELDS]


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
    test `is True`, so a truthy non-bool such as 1 reads as not out. Since
    C runtime phase 2 Task 19 the flag is the record's (radiation_step.cc
    writes 0/1); the raw member write keeps the encoding."""
    from engine.appc import subsystems
    sub = ShipSubsystem("Rad")
    _sm.put(sub, _radiation_out=value)
    assert (_sm.get(sub, "_radiation_out") is True) is out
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
    every owned value back into the __dict__."""
    sub = ShipSubsystem("Drop")
    ship = App.ShipClass_Create("DropShip")
    for obj, cls in ((sub, ShipSubsystem), (ship, ShipClass)):
        for c, name, _k, value in FIELDS:
            if c is cls:
                setattr(obj, name, value)
        forget_row(obj)
        for c, name, _k, value in FIELDS:
            if c is cls:
                assert obj.__dict__[name] == value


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
    _slot, cf, vf = nc._COND_WATCH_SLOTS[which]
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
    from engine.appc import effect_queue as eq
    from engine.appc.float_range_watcher import FloatRangeWatcher
    which = (eq.WATCH_CONDITION if slot == "_condition_watcher"
             else eq.WATCH_COMBINED)
    sub = ShipSubsystem("Watched")
    w = FloatRangeWatcher(0.75)
    setattr(sub, slot, w)
    assert w._cond_owner is sub and w._cond_which == which
    assert "_value" not in w.__dict__           # the row holds it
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


def test_foreign_watcher_raises_and_the_native_chain_keeps_the_subsystem():
    """Stage 3e spec §2.7: a watcher that is not a plain FloatRangeWatcher
    is refused at its assignment (TypeError, nothing changed), so the
    subsystem's writes stay native. Before it, the row read
    COND_WATCH_FOREIGN and the Python body committed the write."""
    from engine.appc import effect_queue as eq
    from engine.appc.float_range_watcher import FloatRangeWatcher

    class Foreign(FloatRangeWatcher):
        pass

    eq.reset()
    try:
        _ship, sensor = _sensor_on_ship("ForeignWatch")
        w = Foreign(1.0)
        with pytest.raises(TypeError):
            sensor._condition_watcher = w
        assert w._cond_owner is None
        assert sensor.__dict__["_condition_watcher"] is None
        assert _watch_row(sensor, eq.WATCH_CONDITION)[0] \
            == nc.COND_WATCH_NONE
        assert nc.set_condition(sensor, 5.0) is True
        assert sensor.GetCondition() == 5.0
    finally:
        eq.reset()


def test_hand_back_restores_watcher_value():
    """At forget_rows the row's watcher value goes back into the watcher's own
    dict; a replaced watcher takes its value back as it is released."""
    from engine.appc.float_range_watcher import FloatRangeWatcher
    sub = ShipSubsystem("HandBack")
    w = FloatRangeWatcher(0.5)
    sub._condition_watcher = w
    w._value = 0.125
    assert "_value" not in w.__dict__
    forget_row(sub)
    assert w.__dict__["_value"] == 0.125
    assert w._value == 0.125
    other = ShipSubsystem("Replaced")
    old, new = FloatRangeWatcher(0.5), FloatRangeWatcher(0.25)
    other._combined_watcher = old
    old._value = 0.375
    other._combined_watcher = new
    assert old.__dict__["_value"] == 0.375
    assert old._cond_owner is None
    assert new._value == 0.25 and "_value" not in new.__dict__


def test_preconfigure_watcher_value_moves_into_row():
    """A watcher adopted before the mirror is live keeps its value in its
    dict; configure() registering the subsystem moves it into the row."""
    from engine.appc import effect_queue as eq
    from engine.appc.float_range_watcher import FloatRangeWatcher
    nc._unconfigure()
    sub = ShipSubsystem("EarlyWatch")
    w = FloatRangeWatcher(0.625)
    sub._condition_watcher = w
    assert w.__dict__["_value"] == 0.625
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
