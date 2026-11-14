"""Native App layer Stage 3d Task 1 (our design): the condition scalars
Python alone writes are OWNED by the C++ mirror row, through 3c's validating
OwnedScalar, plus the int kind OwnedScalar gained for it."""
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

# (class, attribute, kind, a representable value)
FIELDS = [
    (ShipSubsystem, "_max_condition", float, 750.0),
    (ShipSubsystem, "_disabled_percentage", float, 0.25),
    (ShipSubsystem, "_repair_complexity", float, 3.0),
    (ShipSubsystem, "_destroyed", bool, True),
    (ShipSubsystem, "_invincible", bool, True),
    (ShipSubsystem, "_critical", bool, True),
    (ShipSubsystem, "_in_repair_queue", bool, True),
    (ShipSubsystem, "_radiation_out", bool, True),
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
    return _h.combat_get_scalar(obj.__dict__["_nslot"], nc._fid(field._key),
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


@pytest.mark.parametrize("cls,name,kind,value", FIELDS, ids=IDS)
def test_condition_scalars_are_owned(cls, name, kind, value):
    assert isinstance(cls.__dict__[name], nc.OwnedScalar)
    obj = _make(cls)
    assert "_nslot" in obj.__dict__
    setattr(obj, name, value)
    assert name not in obj.__dict__     # owned-guard: dynamic name
    assert _row_value(obj, cls, name, kind) == value
    assert getattr(obj, name) == value


@pytest.mark.parametrize("cls,name,kind,value", FIELDS, ids=IDS)
def test_bad_write_raises_and_keeps_row(cls, name, kind, value):
    obj = _make(cls)
    setattr(obj, name, value)
    slot = obj.__dict__["_nslot"]
    bad = "x" if kind is float else object()
    if kind is bool:
        class NoTruth:
            def __bool__(self):
                raise ValueError("no truth")
        bad = NoTruth()
    with pytest.raises(TypeError):
        setattr(obj, name, bad)
    assert obj.__dict__["_nslot"] == slot
    assert getattr(obj, name) == value


def test_preconfigure_value_moves_into_row():
    nc.reset()
    sub = ShipSubsystem("Early")
    sub._max_condition = 750.0
    assert sub.__dict__["_max_condition"] == 750.0  # owned-guard: no row
    nc.configure({})
    nc.register(sub, "Subsystem")
    assert "_max_condition" not in sub.__dict__     # owned-guard: dynamic
    assert _row_value(sub, ShipSubsystem, "_max_condition", float) == 750.0


def test_hand_back_at_drop():
    sub = ShipSubsystem("Drop")
    ship = App.ShipClass_Create("DropShip")
    for obj, cls in ((sub, ShipSubsystem), (ship, ShipClass)):
        for c, name, _k, value in FIELDS:
            if c is cls:
                setattr(obj, name, value)
        nc._drop(obj)
        for c, name, _k, value in FIELDS:
            if c is cls:
                assert obj.__dict__[name] == value
