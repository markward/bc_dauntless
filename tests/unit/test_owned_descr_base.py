"""The Q5 prototype: a C descriptor base for owned fields (native App layer
Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§3.1 option A, §3.2; our design).

`_dauntless_host.OwnedDescr` is a descriptor base type whose `tp_descr_get`
is C (native/src/host/owned_descr.cc). It serves only the ROW path of a
scalar, a point or a ref (a built, str-keyed instance dict, an exact-int
`_nslot`, a row read that succeeds) and hands every other case to the
class's Python body, `_get_slow`. The §3.2 microbenchmark chose option B
(per-getter C replicas, getters_owned.cc), so NO engine descriptor takes
the base: these tests pin that, and keep the prototype the benchmark
measures (tests/helpers/owned_descr_proto.py) exact -- per kind and per
state, the C answer IS the slow body's, and the row path runs no Python --
together with the CPython behaviour option A rests on (platform): a heap
subclass that defines no `__get__` inherits the base's C slot
(update_one_slot keeps the C function when the resolved `__get__` is the
base's slot wrapper), one that assigns the base's slot wrapper gets it back,
and one with a Python `__get__` keeps that.

Tested on a test-only ShipSubsystem subclass made without __init__ (only a
ShipSubsystem gets a Subsystem row) holding existing Subsystem field ids.
Boots nothing."""
import sys

import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.math import TGPoint3
from engine.appc.subsystems import ShipSubsystem
from tests.helpers.owned_descr_proto import CPoint, CRef, CScalar


class _Ship:
    """A test-only Object referent: an Object row needs only GetObjID."""

    def GetObjID(self):
        return 1


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _Fields(ShipSubsystem):
    f = CScalar(float, key="_max_damage")
    i = CScalar(int, key="_num_sides")
    b = CScalar(bool, key="_is_on")
    p = CPoint(key="_target_offset")                    # unset reads absent
    q = CPoint(key="_held_offset", optional=True)
    t = CRef("Object", key="_target")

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
    return o.__dict__["_nslot"]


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


# ── Option B: no engine descriptor takes the base ─────────────────────────

def test_no_engine_descriptor_takes_the_c_base():
    assert isinstance(_h.OwnedDescr, type)
    assert not issubclass(nc.NativeField, _h.OwnedDescr)
    assert not issubclass(nc.OwnedField, _h.OwnedDescr)
    # The mirrored fields keep tp_descr_get == NULL (C++ fast paths read
    # their instance dicts: getters_owned.cc kDict, fast_radius).
    assert not hasattr(nc.NativeField, "__get__")
    for cls in (nc.NativeField, nc.OwnedField, nc.OwnedScalar, nc.OwnedPoint,
                nc.OwnedRef, nc.OwnedRefList):
        assert not _h._descr_get_is_c(cls), cls.__name__


def test_the_engine_read_is_the_slow_body():
    """`_get_slow` is the reference body each C replica is checked
    against; `__get__` is it."""
    assert nc.OwnedField.__get__ is nc.OwnedField._get_slow
    assert nc.OwnedRef.__get__ is nc.OwnedRef._get_slow
    assert nc.OwnedPoint.__get__ is nc._OwnedAggregate._get_slow


# ── The slot (platform pins) ──────────────────────────────────────────────

def test_the_prototype_kinds_have_the_c_slot():
    for cls in (CScalar, CPoint, CRef):
        assert _h._descr_get_is_c(cls), cls.__name__


def test_platform_heap_subclass_without_get_inherits_the_c_slot():
    """The CPython behaviour option A relies on (platform): a Python
    subclass that defines no `__get__` gets the base's C tp_descr_get; one
    that assigns the base's slot wrapper gets it back; one with a Python
    `__get__` keeps that."""

    class Plain(CScalar):
        pass

    class Rewrapped(nc.OwnedFloatList, _h.OwnedDescr):
        __get__ = _h.OwnedDescr.__get__

    class Own(CScalar):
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
