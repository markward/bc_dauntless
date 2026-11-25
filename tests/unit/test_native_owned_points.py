"""OwnedPoint / OwnedOptTuple (engine/appc/native_combat.py, native App layer
Stage 3c Task 4): the row owns a TGPoint3-or-None and an optional n-tuple of
floats. Tested on a test-only Object-kind class holding the existing motion
field ids (`_drift_velocity`, `_current_angular_velocity`, `_motion_vel`,
`_acceleration`); Task 5 applies them to the ship."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

from tests.helpers.art_ship import RowlessObject

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402


class _Pts(RowlessObject):
    drift = nc.OwnedPoint(key="_drift_velocity", optional=True)
    ang = nc.OwnedPoint(key="_current_angular_velocity")
    opt = nc.OwnedPoint(key="_target_angular_velocity_setpoint",
                        optional=True)
    mv = nc.OwnedOptTuple(4, key="_motion_vel")
    acc = nc.OwnedOptTuple(3, key="_acceleration")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _obj():
    o = _Pts()
    nc.register(o, "Object")
    return o


def _row(o):
    return handle_of(o)


def _xyz(p):
    return (p.x, p.y, p.z)


def test_point_round_trip_fresh_copies_and_no_dict_copy():
    o = _obj()
    o.ang = TGPoint3(1.0, 2.0, 3.0)
    a, b = o.ang, o.ang
    assert isinstance(a, TGPoint3) and _xyz(a) == (1.0, 2.0, 3.0)
    assert a is not b
    a.x = 99.0                              # editing a copy changes nothing
    assert o.ang.x == 1.0
    assert "ang" not in o.__dict__
    assert _h.combat_get_offset(_row(o), nc._fid("_current_angular_velocity")) \
        == (1.0, 2.0, 3.0)


def test_optional_point_none_round_trip():
    o = _obj()
    assert o.opt is None
    o.opt = TGPoint3(4.0, 5.0, 6.0)
    assert _xyz(o.opt) == (4.0, 5.0, 6.0)
    o.opt = None
    assert o.opt is None


def test_bad_point_write_raises_type_error_and_keeps_value():
    o = _obj()
    o.ang = TGPoint3(1.0, 2.0, 3.0)
    numeric_string = TGPoint3(1.0, 2.0, 3.0)
    numeric_string.y = "2.0"                # float() would take it: refused
    for bad in ((1.0, 2.0, 3.0), "x", 5, None, numeric_string):
        with pytest.raises(TypeError):
            o.ang = bad                     # non-optional: None is bad too
    assert handle_of(o) is not None
    assert _xyz(o.ang) == (1.0, 2.0, 3.0)
    with pytest.raises(TypeError):
        o.opt = (1.0, 2.0, 3.0)


def test_optional_point_never_written_reads_none():
    o = _obj()
    assert o.drift is None
    assert getattr(o, "drift", "dflt") is None
    o.drift = TGPoint3(1.0, 0.0, 0.0)
    assert _xyz(o.drift) == (1.0, 0.0, 0.0)
    _h.combat_set_fv(_row(o), nc._fid("_drift_velocity"), [])   # a C++ clear
    assert o.drift is None
    _h.combat_set_fv(_row(o), nc._fid("_drift_velocity"), [4.0, 5.0, 6.0])
    assert _xyz(o.drift) == (4.0, 5.0, 6.0)         # a C++ set, no marker
    assert "drift" not in o.__dict__
    assert [k for k in o.__dict__ if "written" in k] == []


def test_non_optional_point_never_written_raises_attribute_error():
    o = _obj()
    with pytest.raises(AttributeError):
        o.ang


def test_tuple_round_trip():
    o = _obj()
    assert o.mv is None and o.acc is None
    o.mv = (1, 2.5, 3.0, 4.0)               # ints accepted, read as floats
    assert o.mv == (1.0, 2.5, 3.0, 4.0)
    assert all(type(x) is float for x in o.mv)
    assert type(o.mv) is tuple
    assert "mv" not in o.__dict__
    o.acc = [0.5, 0.25, 0.125]
    assert o.acc == (0.5, 0.25, 0.125)
    o.mv = None
    assert o.mv is None
    assert _h.combat_get_floats(_row(o), nc._fid("_motion_vel")) == ()


def test_bad_tuple_write_raises_type_error():
    o = _obj()
    o.mv = (1.0, 2.0, 3.0, 4.0)
    for bad in ((1.0, 2.0, 3.0), (1.0, 2.0, 3.0, 4.0, 5.0), "abcd",
                (1.0, 2.0, 3.0, "x"), 7, TGPoint3(1.0, 2.0, 3.0)):
        with pytest.raises(TypeError):
            o.mv = bad
    assert handle_of(o) is not None
    assert o.mv == (1.0, 2.0, 3.0, 4.0)


def test_forget_rows_hands_values_back():
    o = _obj()
    o.ang = TGPoint3(1.0, 2.0, 3.0)
    o.opt = None
    o.drift = TGPoint3(7.0, 8.0, 9.0)
    o.mv = (1.0, 2.0, 3.0, 4.0)
    o.acc = None
    nc.forget_rows()
    d = o.__dict__
    assert handle_of(o) is None
    assert isinstance(d["ang"], TGPoint3) and _xyz(d["ang"]) == (1.0, 2.0, 3.0)
    assert d["opt"] is None
    assert _xyz(d["drift"]) == (7.0, 8.0, 9.0)
    assert d["mv"] == (1.0, 2.0, 3.0, 4.0)
    assert d["acc"] is None
    assert o.mv == (1.0, 2.0, 3.0, 4.0)


def test_value_set_before_registration_moves_into_the_row():
    o = _Pts()
    o.ang = TGPoint3(1.0, 2.0, 3.0)
    o.drift = TGPoint3(7.0, 8.0, 9.0)
    o.mv = (1.0, 2.0, 3.0, 4.0)
    assert "ang" in o.__dict__
    nc.register(o, "Object")
    assert "ang" not in o.__dict__ and "mv" not in o.__dict__
    assert _xyz(o.ang) == (1.0, 2.0, 3.0)
    assert _xyz(o.drift) == (7.0, 8.0, 9.0)
    assert o.mv == (1.0, 2.0, 3.0, 4.0)
    assert _h.combat_get_floats(_row(o), nc._fid("_motion_vel")) \
        == (1.0, 2.0, 3.0, 4.0)


def test_row_less_storage_is_a_plain_attribute():
    o = _Pts()
    with pytest.raises(AttributeError):
        o.ang
    # An optional point never written reads None with no row too, as it does
    # with one (one behaviour for every reader; Stage 3c Task 5).
    assert o.drift is None
    assert "drift" not in o.__dict__
    o.ang = TGPoint3(1.0, 2.0, 3.0)
    o.mv = (1.0, 2.0, 3.0, 4.0)
    assert _xyz(o.ang) == (1.0, 2.0, 3.0)
    assert o.mv == (1.0, 2.0, 3.0, 4.0)
    assert "ang" in o.__dict__ and "mv" in o.__dict__
    with pytest.raises(TypeError):          # validated with no row too
        o.ang = "x"
    with pytest.raises(TypeError):
        o.mv = (1.0,)


def test_before_configure_is_a_plain_attribute():
    """An object registered before the first configure() has no row yet
    (Stage 7a D1): the field is a plain attribute."""
    nc._unconfigure()
    o = _obj()
    assert handle_of(o) is None
    o.ang = TGPoint3(6.0, 6.0, 6.0)
    assert o.__dict__["ang"].x == 6.0
    assert o.ang.x == 6.0


def test_cpp_write_is_what_python_reads():
    o = _obj()
    _h.combat_set_fv(_row(o), nc._fid("_current_angular_velocity"),
                     [3.0, 2.0, 1.0])
    assert _xyz(o.ang) == (3.0, 2.0, 1.0)
    _h.combat_set_floats(_row(o), nc._fid("_acceleration"), [1.0, 2.0, 3.0])
    assert o.acc == (1.0, 2.0, 3.0)


def test_off_main_write_queues_until_the_drain(monkeypatch):
    o = _obj()
    o.ang = TGPoint3(1.0, 1.0, 1.0)
    o.mv = (1.0, 1.0, 1.0, 1.0)
    monkeypatch.setattr(nc, "_get_ident", lambda: -1)
    o.ang = TGPoint3(5.0, 6.0, 7.0)
    o.mv = (5.0, 6.0, 7.0, 8.0)
    o.drift = TGPoint3(2.0, 2.0, 2.0)
    monkeypatch.undo()
    assert _xyz(o.ang) == (1.0, 1.0, 1.0)   # not yet pushed
    assert o.mv == (1.0, 1.0, 1.0, 1.0)
    nc.drain()
    assert _xyz(o.ang) == (5.0, 6.0, 7.0)
    assert o.mv == (5.0, 6.0, 7.0, 8.0)
    assert _xyz(o.drift) == (2.0, 2.0, 2.0)
    assert "ang" not in o.__dict__


def test_a_state_2_row_reads_a_clear_type_error():
    """A point-or-none in state 2 (unrepresentable: the setter never writes
    one, only a direct native write can) reads TypeError naming it, never a
    stale handle's fall back to the dict, and never None; forget_rows hands
    back nothing for it."""
    o = _obj()
    o.ang = TGPoint3(1.0, 2.0, 3.0)
    _h.combat_set_fv(_row(o), nc._fid("_current_angular_velocity"),
                     [0.0, 0.0, 0.0, 0.0])
    with pytest.raises(TypeError, match="unrepresentable"):
        o.ang
    nc.forget_rows()
    assert handle_of(o) is None and "ang" not in o.__dict__


class _BadBool:
    def __bool__(self):
        raise ValueError("no truth value")


class _BadFloat:
    def __float__(self):
        raise ValueError("no float value")


@pytest.mark.parametrize("name, good, bads", [
    ("_current_speed", 2.5, ("fast", b"1", "1.5", object(), _BadFloat(),
                             10 ** 400)),
    ("_ai_next_walk_due", 3.0, ("soon", "1.5", None, object(), _BadFloat())),
    ("_turn_goal_owns_setpoint", True, (_BadBool(),)),
])
def test_owned_motion_scalar_bad_write_raises_and_keeps_the_row(
        name, good, bads):
    """Final fix wave (review M-4; spec sections 4.1 and 8.2): the owned
    motion scalars raise TypeError at the setter for a value the row cannot
    hold, as OwnedPoint and OwnedOptTuple do, with or without a row:
    never the 3a/3b OwnedField's row drop, which would stop the ship."""
    from engine.appc.ships import ShipClass
    from tests.helpers import ship_members
    # `_current_speed` and `_turn_goal_owns_setpoint` are the native
    # record's since T20 slice 20-M1, `_ai_next_walk_due` since 20-M2 (no
    # descriptor): the same rule at the record's test-only raw write
    # (ship_members), row or parked.
    ship = ShipClass()
    assert handle_of(ship) is not None
    ship_members.put(ship, **{name: good})
    for bad in bads:
        with pytest.raises(TypeError):
            ship_members.put(ship, **{name: bad})
        assert handle_of(ship) is not None, bad      # the row is kept
        assert ship_members.get(ship, name) == good, bad    # and its value
    nc.forget_rows()                               # row-less: raises too
    assert handle_of(ship) is None
    for bad in bads:
        with pytest.raises(TypeError):
            ship_members.put(ship, **{name: bad})
        assert ship_members.get(ship, name) == good, bad
