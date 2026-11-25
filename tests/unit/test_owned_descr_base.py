"""The C read of an owned field (native App layer Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§3.1 option A, taken by the controller's Q5 ruling, §3.2 Outcome; our
design).

`_dauntless_host.OwnedDescr` is a descriptor base type whose `tp_descr_get`
is C (native/src/host/owned_descr.cc). `OwnedField` takes it as its second
base; it serves only the ROW path of a scalar (OwnedScalar and its kin,
OwnedClassDefault), a point (OwnedPoint) or a ref (OwnedRef, OwnedMountRef)
-- a built, str-keyed instance dict, an exact-int the handle, a row read that
succeeds -- and hands every other case to the class's Python body,
`_get_slow`. These tests pin which kinds take it, that per kind and per
state the C answer IS the slow body's and the row path runs no Python, and
the CPython behaviour option A rests on (platform): a heap subclass that
defines no `__get__` inherits the base's C slot (update_one_slot keeps the
C function when the resolved `__get__` is the base's slot wrapper), one
that assigns the base's slot wrapper gets it back, and one with a Python
`__get__` keeps that. `NativeField` (the mirrored fields) has NO
`tp_descr_get`: C++ fast paths read those from the instance dict.

Tested on a test-only ShipSubsystem subclass made without __init__ (only a
ShipSubsystem gets a Subsystem row) holding existing Subsystem field ids.
Boots nothing."""
from _dauntless_host import NativeBase, handle_of  # noqa: E402 (the native base's handle)
from tests.helpers.art_ship import RowlessObject  # noqa: E402
import sys

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.subsystems import ShipSubsystem


class _Ship(RowlessObject):
    """A test-only Object referent: a REAL ObjectClass the test registers
    itself (tests/helpers/art_ship.py RowlessObject: an Object row's
    registration asks the object's native record for its leaf)."""


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _Fields(ShipSubsystem):
    f = nc.OwnedScalar(float, key="_max_damage")
    i = nc.OwnedScalar(int, key="_num_sides")
    b = nc.OwnedScalar(bool, key="_is_on")
    p = nc.OwnedPoint(key="_target_offset")                    # unset reads absent
    q = nc.OwnedPoint(key="_held_offset", optional=True)
    t = nc.OwnedRef("Object", key="_target")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


NAMES = ("f", "i", "b", "p", "q", "t")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _row(o):
    return handle_of(o)


def _registered():
    o = _Fields()
    nc.register(o, "Subsystem")
    return o


def _ship():
    s = _Ship()
    nc.register(s, "Object")
    return s


def _outcome(fn):
    """('ok', value) or ('raise', exception type) of fn()."""
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001 - the outcome is the point
        return ("raise", type(e))


def _same(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "raise":
        return a[1] is b[1]
    x, y = a[1], b[1]
    if isinstance(x, TGPoint3):
        return type(y) is TGPoint3 and (x.x, x.y, x.z) == (y.x, y.y, y.z)
    return type(x) is type(y) and (x is y or x == y)


def _check_all(o):
    """For every field of `o`: the attribute read (the C get) equals the
    slow body's answer, in value, type and identity (a ref), or in the
    exception raised."""
    cls = type(o)
    for name in NAMES:
        descr = cls.__dict__[name]
        c = _outcome(lambda: getattr(o, name))
        slow = _outcome(lambda: descr._get_slow(o, cls))
        assert _same(c, slow), (name, c, slow)


def _slow_calls(fn):
    """How many Python `_get_slow` frames fn() ran."""
    codes = {type(_Fields.__dict__[n])._get_slow.__code__ for n in NAMES}
    seen = []

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code in codes:
            seen.append(frame.f_code)

    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return len(seen)


# ── Which kinds take the base ─────────────────────────────────────────────

#: The engine kinds whose read is the C base's (rule 4 held for each). The
#: AI kinds (PreprocessStatusField, EvalMemoField, ArityCacheField,
#: RootNodeList) left with C runtime phase 2 Task 17: their fields are the
#: native AI record's members.
C_KINDS = (nc.OwnedField, nc.OwnedScalar,
           nc.OwnedClassDefault, nc.OwnedPoint,
           nc.OwnedRef, nc.OwnedMountRef, nc.OwnedTargetRef,
           # The aggregates (Stage 7b Task 6b; their exactness:
           # test_owned_aggregate_c_reads.py). OwnedOptFloat inherits the
           # slot and is never armed (its own `_read`): the slow body reads.
           nc.OwnedFloatList, nc.OwnedRampField,
           nc.OwnedRefList, nc.OwnedOffset, nc.OwnedOptTuple,
           nc.OwnedOptFloat, nc.OwnedVecTuple, nc.OwnedIds, nc.OwnedSlotMap,
           nc.OwnedHullBox, nc.OwnedSpheres)
#: Kinds that keep a Python `__get__` of their own (the C base serves none
#: of their reads). (TurnGoalSetpoint, OwnedSpeedSetpoint and OwnedTurnGoal
#: left with T20 slice 20-M1: their fields are the ship's native record's.)
PY_KINDS = (nc._OwnedAggregate, nc.OwnedOptView,
            nc.EngageStateField)


def test_the_served_kinds_take_the_c_base():
    assert isinstance(_h.OwnedDescr, type)
    assert issubclass(nc.OwnedField, _h.OwnedDescr)
    for cls in C_KINDS:
        assert _h._descr_get_is_c(cls), cls.__name__
    for cls in PY_KINDS:
        assert issubclass(cls, _h.OwnedDescr), cls.__name__
        assert not _h._descr_get_is_c(cls), cls.__name__


def test_native_field_has_no_get():
    """The mirrored fields keep tp_descr_get == NULL (C++ fast paths read
    their instance dicts: getters_owned.cc kDict, fast_radius)."""
    assert not issubclass(nc.NativeField, _h.OwnedDescr)
    assert not hasattr(nc.NativeField, "__get__")
    assert not _h._descr_get_is_c(nc.NativeField)


# ── The slot (platform pins) ──────────────────────────────────────────────


def test_platform_heap_subclass_without_get_inherits_the_c_slot():
    """The CPython behaviour option A relies on (platform): a Python
    subclass that defines no `__get__` gets the base's C tp_descr_get; one
    that assigns the base's slot wrapper gets it back; one with a Python
    `__get__` keeps that."""

    class Plain(nc.OwnedScalar):
        pass

    class Rewrapped(nc.OwnedFloatList):
        __get__ = _h.OwnedDescr.__get__

    class Own(nc.OwnedScalar):
        def __get__(self, obj, owner=None):
            return "own"

    class Holder(ShipSubsystem):
        x = Own(float, key="_max_damage")
        y = Plain(float, key="_length")

        def __init__(self) -> None:
            pass

    assert _h._descr_get_is_c(Plain)
    assert _h._descr_get_is_c(Rewrapped)
    assert not _h._descr_get_is_c(Own)
    h = Holder()
    nc.register(h, "Subsystem")
    h.x, h.y = 2.0, 3.0
    assert h.x == "own"
    assert h.y == 3.0


def test_class_access_returns_the_descriptor():
    for name in NAMES:
        assert getattr(_Fields, name) is _Fields.__dict__[name]


# ── The C answer is the slow body's, in every state ───────────────────────

def test_row_values():
    o, s = _registered(), _ship()
    o.f, o.i, o.b = 2.5, 3, True
    o.p = TGPoint3(1.0, 2.0, 3.0)
    o.q = TGPoint3(4.0, 5.0, 6.0)
    o.t = s
    _check_all(o)
    assert o.f == 2.5 and type(o.f) is float
    assert o.i == 3 and type(o.i) is int
    assert o.b is True
    assert (o.p.x, o.p.y, o.p.z) == (1.0, 2.0, 3.0)
    assert o.p is not o.p                   # a fresh point per read
    assert o.t is s
    # A C++ write is what the C get reads.
    _h.combat_set_ref(_row(o), nc._fid("_target"), -1)
    assert o.t is None
    _check_all(o)


def test_row_path_runs_no_python():
    o, s = _registered(), _ship()
    o.f, o.i, o.b = 1.0, 2, False
    o.p = TGPoint3(1.0, 2.0, 3.0)
    o.q = None
    o.t = s
    for name in NAMES:          # the first read arms the C get
        getattr(o, name)
    assert _slow_calls(lambda: [getattr(o, n) for n in NAMES]) == 0


def test_row_never_set_and_optional_unset():
    o = _registered()
    _check_all(o)
    assert o.f == 0.0 and o.i == 0 and o.b is False   # the row's defaults
    with pytest.raises(AttributeError):
        o.p                                 # non-optional, the row unset
    assert o.q is None                      # optional, the row unset
    assert o.t is None


def test_rowless():
    o = _Fields()                           # never registered: no row
    _check_all(o)                           # every field AttributeError
    s = _Plain()
    o.f, o.i, o.b, o.t = 1.5, 4, 1, s
    o.p = TGPoint3(7.0, 8.0, 9.0)
    _check_all(o)
    assert o.f == 1.5 and o.i == 4 and o.b == 1 and o.t is s
    assert _slow_calls(lambda: o.f) == 1    # the dict path is Python's


def test_unnameable_ref_is_the_slow_body_s():
    o, plain = _registered(), _Plain()
    o.t = plain
    assert _h.combat_get_ref(_row(o), nc._fid("_target")) == -2
    _check_all(o)
    assert o.t is plain
    assert _slow_calls(lambda: o.t) == 1


def test_stale_handle_is_the_slow_body_s():
    o, s = _registered(), _ship()
    o.f, o.t = 2.0, s
    o.p = TGPoint3(1.0, 1.0, 1.0)
    _h.combat_unregister(_row(o))           # a test bug, on purpose
    _check_all(o)
    assert _slow_calls(lambda: _outcome(lambda: o.f)) == 1


def test_non_str_key_is_the_slow_body_s():
    o = _registered()
    o.f = 3.0
    o.__dict__[1] = "a non-str key: the dict is no longer str-keyed"
    try:
        _check_all(o)
        assert _slow_calls(lambda: o.f) == 1
    finally:
        del o.__dict__[1]


def test_bench_getattr_runs_a_c_loop():
    o = _registered()
    o.f = 1.0
    ns = _h._bench_getattr(o, "f", 1000)
    assert isinstance(ns, int) and ns >= 0
    with pytest.raises(AttributeError):
        _h._bench_getattr(_Fields(), "p", 1)


def _owned_subclasses():
    import importlib
    import pkgutil
    import engine.appc as appc
    for m in pkgutil.iter_modules(appc.__path__):
        importlib.import_module("engine.appc." + m.name)
    seen, todo = [], [nc.OwnedField]
    while todo:
        cls = todo.pop()
        if cls in seen:
            continue
        seen.append(cls)
        todo.extend(cls.__subclasses__())
    return [c for c in seen if c.__module__.startswith("engine.")]


def test_every_own_slow_body_is_the_read():
    """Review N1: `__get__ = _get_slow` binds the function at class
    creation, so a class that defines its own `_get_slow` and does not
    re-point `__get__` would silently keep its parent's read. Each such
    class's `__get__` is its own `_get_slow`, or the C slot with a
    `_c_shape` of its own that arms it only for that body."""
    found = 0
    for cls in _owned_subclasses():
        if "_get_slow" not in vars(cls):
            continue
        found += 1
        if _h._descr_get_is_c(cls):
            assert "_c_shape" in vars(cls), cls.__qualname__
        else:
            assert cls.__get__ is cls._get_slow, cls.__qualname__
    assert found >= 5       # OwnedField, the aggregates, OwnedRef, ...
