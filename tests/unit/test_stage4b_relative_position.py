"""Stage 4b Task 6: ShipClass.GetRelativePositionInfo is a C method descriptor.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 (the Computed row) and §3. The getter is a fixed METH_O
C function (native/src/host/methods/ship.def, ``c_getters.install``);
its Python body is deleted, and the frozen body's outcomes
(tests/helpers/oracle_app_getters.py, deleted by hygiene slice 2.11) are
recorded in tests/fixtures/getter_vectors.json.gz
(tests/helpers/answer_stream.py).

The differential compares every element of the returned tuple by type, and
floats (a point's slots included) by ``float.hex`` AND bit pattern, against
the frozen body's recorded outcome: random poses and targets (fixed seed:
4242, 400 poses a mode, each with three targets), the edge values, the
``distance < 1e-9`` branch, the acos clamp at both ends, non-point targets
(the body's exception), and every Python-level thing the body would follow:
a patched TGPoint3 / TGMatrix3 slot descriptor or attribute hook (the
layout), a rebound or deleted ``TGPoint3`` global, numbers with their own
operators (the order of every operation is compared, not only the result).
A patched TGPoint3 / TGMatrix3 METHOD (``__init__``, ``Length``,
``GetCol``) is NOT followed (Ruling OVR-1 option A; OVR-19, fix round 2
F4h): the getter answers as before the patch, the body follows it. On engine objects the call runs no Python.
Since C runtime phase 2 Task 13 a subclass or instance override, or a class
patch, of GetWorldLocation / GetWorldRotation is never called (native code
calls the store getters' C functions): those cases compare with the body run
on the stock getters (_assert_same_stock).
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math
import operator
import random
import struct
import sys

import pytest

import _dauntless_host as _h

from engine.appc import c_getters, ships
from engine.appc import native_combat as nc
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.transform_store import StaleHandleError
from tests.helpers import answer_stream as ans
from tests.helpers.rowless import forget_row
from tests.unit.test_stage4a_getter_differential import (
    _definer, _engine_classes, _import_engine, _recorded_classes)

_NAME = "GetRelativePositionInfo"
_ID = "ShipClass.GetRelativePositionInfo"
_NAN = float("nan")
_MODES = ("configured", "preconfigure", "rowless", "deferred")
_EDGES = (0.0, -0.0, _NAN, -_NAN, math.inf, -math.inf, 5e-324, -5e-324,
          2.2250738585072014e-308, 1.7976931348623157e308, 1e-9, -1e-9,
          5e-10, 1e300, -1e6)


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen body's recorded outcomes, one stream per test."""
    yield from ans.stream(request, "getter", "getter")


def _bits(v):
    return struct.pack("<d", v)


class Spy:
    """A number that logs every operation the body applies to it, so the
    ORDER of the operations is compared, not only the result."""
    log = []

    def __init__(self, v):
        self.v = float(v)

    @staticmethod
    def _key(o):
        v = o.v if isinstance(o, Spy) else o
        return float.hex(v) if type(v) is float else repr(v)

    def _rec(self, op, other=None):
        Spy.log.append((op, Spy._key(self), Spy._key(other)))

    def _bin(op, f):  # noqa: N805 - a class-body helper
        def m(self, o):
            self._rec(op, o)
            return Spy(f(self.v, o.v if isinstance(o, Spy) else o))
        return m

    __sub__ = _bin("sub", lambda a, b: a - b)
    __rsub__ = _bin("rsub", lambda a, b: b - a)
    __mul__ = _bin("mul", lambda a, b: a * b)
    __rmul__ = _bin("rmul", lambda a, b: b * a)
    __add__ = _bin("add", lambda a, b: a + b)
    __radd__ = _bin("radd", lambda a, b: b + a)
    __truediv__ = _bin("div", lambda a, b: a / b)
    __rtruediv__ = _bin("rdiv", lambda a, b: b / a)

    def __gt__(self, o):
        self._rec("gt", o)
        return self.v > (o.v if isinstance(o, Spy) else o)

    def __lt__(self, o):
        self._rec("lt", o)
        return self.v < (o.v if isinstance(o, Spy) else o)

    def __float__(self):
        self._rec("float")
        return self.v

    def __bool__(self):
        self._rec("bool")
        return bool(self.v)


def _value(v):
    if isinstance(v, TGPoint3):
        return ("point", type(v)) + tuple(_value(getattr(v, s, "<unset>"))
                                          for s in ("x", "y", "z"))
    if type(v) is float:
        return ("float", float.hex(v), _bits(v))
    if type(v) is Spy:
        return ("spy", float.hex(v.v), _bits(v.v))
    if type(v) is tuple:
        return ("tuple",) + tuple(_value(e) for e in v)
    return ("object", type(v), repr(v))


def _outcome(call, *args):
    Spy.log = []
    try:
        r = ("value", _value(call(*args)))
    except Exception as e:  # noqa: BLE001 - compared, not swallowed
        cause = e.__cause__
        r = ("raise", type(e), str(e), type(cause),
             None if cause is None else str(cause), e.__suppress_context__,
             getattr(e, "name", None))
    return r, tuple(Spy.log)


def _subst(obj):
    """A stale handle's message names the handle (process history): the
    object's own `_xform` reads as ``<own>``."""
    try:
        i, g = (int(v) for v in vars(obj)["_xform"])
    except Exception:  # noqa: BLE001 - no handle of two ints: nothing named
        return ()
    return (("transform handle (%d, %d)" % (i, g),
             "transform handle (<own>)"),)


def _held(ship, target, where, reset):
    """The C getter (called four ways) is the body's recorded outcome;
    `reset()` runs before each call (for state a call itself changes).
    Returns the method call's live outcome."""
    sub = _subst(ship)
    reset()
    py = ans.want(_NAME, subst=sub)
    got = None
    for how, call in (("method", lambda s, t: s.GetRelativePositionInfo(t)),
                      ("bound", lambda s, t: getattr(s, _NAME)(t)),
                      ("unbound", lambda s, t: getattr(type(s), _NAME)(s, t)),
                      ("caller", operator.methodcaller(_NAME, target))):
        args = (ship,) if how == "caller" else (ship, target)
        reset()
        c = _outcome(call, *args)
        assert ans.canon(c, subst=sub) == py, (where, how, c, py)
        if got is None:
            got = c
    return got[0]


def _assert_same(ship, target, where, reset=lambda: None):
    """The C getter (called four ways) is the body's recorded outcome."""
    return _held(ship, target, where, reset)


# C runtime phase 2 Task 13: the getter reads the store getters' C functions,
# never an override, an instance attribute or a patch of GetWorldLocation /
# GetWorldRotation (method_table.h THE RULE). The body's outcome it is held
# to was recorded with the body run on the stock getters (held at import,
# before any patch), whatever the ship's class or instance said.
def _assert_same_stock(ship, target, where, reset=lambda: None):
    """As _assert_same, the body having run on the stock getters."""
    return _held(ship, target, where, reset)


def _pose(ship, pos, rot=None):
    i, g = ship._xform
    _h.transform_set_position(i, g, *pos)
    if rot is not None:
        _h.transform_set_rotation(i, g, list(rot))


def _build(mode, monkeypatch, make):
    if mode in ("preconfigure", "deferred"):
        nc._unconfigure()           # the autouse reset configures again
        objs = make()
        for o in objs:
            assert handle_of(o) is None     # deferred (Stage 7a D1)
        if mode == "deferred":
            nc.configure({})
        return objs
    objs = make()
    if mode == "rowless":
        forget_row(*objs)
        for o in objs:
            assert handle_of(o) is None
    return objs


def _python_calls(fn):
    """The Python functions `fn()` called, `fn` itself left out."""
    seen = []

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code is not fn.__code__:
            seen.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return seen


# ── the table ───────────────────────────────────────────────────────────────

def test_the_fixed_table_lists_it():
    rows = [r for r in c_getters.table() if r[1] == _NAME]
    assert len(rows) == 1
    qual, meth, reads, doc = rows[0]
    assert (qual, meth, reads) == ("ShipClass", _NAME, "fixed:" + _ID)
    assert "diff_vec" in doc and "angle_off_forward" in doc


def test_it_is_a_fixed_meth_o_descriptor_and_its_body_is_gone():
    d = ShipClass.__dict__[_NAME]
    assert type(d).__name__ == "method_descriptor", d
    assert _h.method_getter_target(d) == (ShipClass, _NAME, "fixed:" + _ID)
    assert (ShipClass, _NAME, "fixed:" + _ID) in c_getters.INSTALLED
    s = ShipClass()
    with pytest.raises(TypeError):
        s.GetRelativePositionInfo()
    with pytest.raises(TypeError):
        s.GetRelativePositionInfo(TGPoint3(), TGPoint3())


def test_every_engine_class_inherits_the_descriptor():
    _import_engine()
    installed = ShipClass.__dict__[_NAME]
    classes = _engine_classes(ShipClass)
    # ShipClass alone today: RockClass went with C runtime phase 2 Task 12
    # (rock-ness is a flag); a new engine subclass is checked below.
    assert ShipClass in classes
    for cls in classes:
        assert _definer(cls, _NAME) is ShipClass, cls
        assert getattr(cls, _NAME) is installed


# ── the differential ────────────────────────────────────────────────────────

def _rand(rng, scale):
    return (rng.choice(_EDGES) if rng.random() < 0.15
            else rng.uniform(-scale, scale))


@pytest.mark.parametrize("mode", _MODES)
def test_random_poses_and_targets_agree_with_the_body(mode, monkeypatch):
    rng = random.Random(4242)
    (ship,) = _build(mode, monkeypatch, lambda: [ShipClass()])
    for k in range(400):
        rot = [_rand(rng, 1.0) for _ in range(9)]
        pos = [_rand(rng, 1e4) for _ in range(3)]
        _pose(ship, pos, rot)
        tgt = TGPoint3(*[_rand(rng, 1e4) for _ in range(3)])
        _assert_same(ship, tgt, (mode, k))
        # The target AT the ship, and a hair off it (the < 1e-9 branch).
        _assert_same(ship, TGPoint3(*pos), (mode, k, "at"))
        near = TGPoint3(pos[0] + 3e-10, pos[1], pos[2])
        _assert_same(ship, near, (mode, k, "near"))


def test_every_inheriting_class_agrees_on_a_bare_instance_with_a_slot():
    _import_engine()
    rng = random.Random(7)
    for cls in _recorded_classes(ShipClass):
        o = cls.__new__(cls)
        xform = _h.transform_alloc()
        o.__dict__["_xform"] = xform
        try:
            for _ in range(5):
                _pose(o, [_rand(rng, 100.0) for _ in range(3)],
                      [_rand(rng, 1.0) for _ in range(9)])
                tgt = TGPoint3(*[_rand(rng, 100.0) for _ in range(3)])
                _assert_same(o, tgt, cls.__qualname__)
        finally:
            _h.transform_free(*xform)
        # A stale slot: the body's StaleHandleError, from GetWorldLocation.
        out = _assert_same(o, TGPoint3(1.0, 2.0, 3.0), cls.__qualname__)
        assert out[:2] == ("raise", StaleHandleError), out
        # No `_xform` at all: what the body raised.
        del o.__dict__["_xform"]
        _assert_same(o, TGPoint3(1.0, 2.0, 3.0), cls.__qualname__)


_IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def _col1(f):
    """A row-major rotation whose column 1 (forward) is `f`."""
    return (1.0, f[0], 0.0, 0.0, f[1], 0.0, 0.0, f[2], 1.0)


@pytest.mark.parametrize("pos,rot,target,branch", [
    # At the ship: (diff, 0.0, TGPoint3(0.0, 0.0, 0.0), 0.0).
    ((5.0, 5.0, 5.0), _IDENTITY, (5.0, 5.0, 5.0), "zero"),
    ((-0.0, 0.0, -0.0), _IDENTITY, (0.0, -0.0, 0.0), "zero"),
    ((1.0, 2.0, 3.0), _IDENTITY, (1.0 + 2 ** -40, 2.0, 3.0), "zero"),
    ((0.0, 0.0, 0.0), _IDENTITY, (5e-324, 0.0, 0.0), "zero"),
    ((0.0, 0.0, 0.0), _IDENTITY, (0.0, 0.0, 9.99e-10), "zero"),
    ((0.0, 0.0, 0.0), _IDENTITY, (0.0, 0.0, 1e-9), "angle"),
    # Straight ahead and behind; the clamp at both ends.
    ((0.0, 0.0, 0.0), _IDENTITY, (0.0, 100.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _IDENTITY, (0.0, -100.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _col1((0.0, 2.0, 0.0)), (0.0, 7.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _col1((0.0, -2.0, 0.0)), (0.0, 7.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _col1((0.0, 1.0 + 2 ** -52, 0.0)), (0.0, 3.0, 0.0),
     "angle"),
    ((0.0, 0.0, 0.0), _col1((0.0, -1.0 - 2 ** -52, 0.0)), (0.0, 3.0, 0.0),
     "angle"),
    # Non-finite.
    ((0.0, 0.0, 0.0), _IDENTITY, (_NAN, 1.0, 1.0), "angle"),
    ((0.0, 0.0, 0.0), _IDENTITY, (-_NAN, 1.0, 1.0), "angle"),
    ((0.0, 0.0, 0.0), _IDENTITY, (math.inf, 0.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _IDENTITY, (1e300, 1e300, 0.0), "angle"),
    ((math.inf, 0.0, 0.0), _IDENTITY, (math.inf, 0.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _col1((_NAN, 0.0, 0.0)), (0.0, 1.0, 0.0), "angle"),
    ((0.0, 0.0, 0.0), _col1((math.inf, 0.0, 0.0)), (0.0, 1.0, 0.0),
     "angle"),
])
def test_the_edges_agree_with_the_body(pos, rot, target, branch):
    ship = ShipClass()
    _pose(ship, pos, rot)
    out = _assert_same(ship, TGPoint3(*target), (pos, rot, target))
    assert out[0] == "value"
    diff, dist, unit, angle = out[1][1:]
    assert diff[0] == unit[0] == "point"
    if branch == "zero":
        assert dist == angle == ("float", "0x0.0p+0", _bits(0.0))
        assert unit[2:] == (("float", "0x0.0p+0", _bits(0.0)),) * 3


def test_fp_drift_past_one_is_clamped_as_the_body_clamps():
    """Find a target whose raw dot with a unit forward drifts above 1.0
    (and below -1.0), so the clamp itself is exercised."""
    ship = ShipClass()
    rng = random.Random(99)
    hits = {1: 0, -1: 0}
    for _ in range(4000):
        v = [rng.uniform(-10, 10) for _ in range(3)]
        n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
        f = [c / n for c in v]
        sign = rng.choice((1, -1))
        _pose(ship, (0.0, 0.0, 0.0), _col1([sign * c for c in f]))
        k = rng.uniform(0.5, 50.0)
        tgt = TGPoint3(*[c * k for c in v])
        d = TGPoint3(tgt.x, tgt.y, tgt.z)
        L = d.Length()
        u = (d.x / L, d.y / L, d.z / L)
        g = [sign * c for c in f]
        raw = u[0] * g[0] + u[1] * g[1] + u[2] * g[2]
        if raw > 1.0 or raw < -1.0:
            hits[1 if raw > 1.0 else -1] += 1
            out = _assert_same(ship, tgt, (v, sign, k))
            assert out[1][4][1] in (float.hex(0.0), float.hex(math.pi))
    assert hits[1] > 0 and hits[-1] > 0, hits


# ── targets that are not points ─────────────────────────────────────────────

class _XYZ:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _SubPoint(TGPoint3):
    __slots__ = ()


class _PropPoint(TGPoint3):
    __slots__ = ()

    @property
    def y(self):
        return 2.5


def _prop_point():
    p = _PropPoint.__new__(_PropPoint)
    TGPoint3.x.__set__(p, 1.0)
    TGPoint3.z.__set__(p, 2.0)
    return p


def _int_slot_point():
    p = TGPoint3(1.0, 2.0, 3.0)
    p.y = 7
    return p


def _raising_x():
    class R:
        @property
        def x(self):
            raise ZeroDivisionError("x")
    return R()


@pytest.mark.parametrize("make", [
    lambda: None, lambda: 3, lambda: "abc", lambda: (1.0, 2.0, 3.0),
    lambda: _XYZ(1.0, 2.0, 3.0), lambda: _XYZ(1, 2, 3),
    lambda: _XYZ(1.0, 2.0, None), lambda: _XYZ(True, 2 ** 70, 1.5),
    lambda: _XYZ(Spy(4.0), 2.0, Spy(-1.0)), lambda: _XYZ(Spy(0.0), 0.0, 0.0),
    lambda: _SubPoint(1.0, 5.0, 2.0), _prop_point,
    _int_slot_point, lambda: TGPoint3.__new__(TGPoint3), _raising_x,
    lambda: _XYZ(1.0, 2.0, "3"),
], ids=["None", "int", "str", "tuple", "xyz", "xyz_int", "xyz_none",
        "xyz_mixed", "xyz_spy", "xyz_spy_zero", "subpoint", "proppoint",
        "int_slot", "unset_slots", "raising_x", "xyz_str"])
@pytest.mark.parametrize("mode", _MODES)
def test_a_target_that_is_not_a_plain_point_is_the_bodys(make, mode,
                                                         monkeypatch):
    (ship,) = _build(mode, monkeypatch, lambda: [ShipClass()])
    _pose(ship, (1.0, -2.0, 0.5), _col1((0.0, 0.8, 0.6)))
    out = _assert_same(ship, make(), mode)
    if make() is None:
        assert out[:2] == ("raise", AttributeError)


# ── the body's Python-level operations are followed ─────────────────────────

class _Rot:
    def __init__(self, fwd):
        self.fwd = fwd

    def GetCol(self, i):
        return _XYZ(*self.fwd) if i == 1 else None


class _LocShip(ShipClass):
    def GetWorldLocation(self):
        return _XYZ(Spy(1.0), 2.0, Spy(-3.0))


class _RotShip(ShipClass):
    def GetWorldRotation(self):
        return _Rot((Spy(0.0), Spy(0.6), 0.8))


class _BothShip(ShipClass):
    def GetWorldLocation(self):
        return TGPoint3(1.0, 2.0, 3.0)

    def GetWorldRotation(self):
        m = TGMatrix3()
        m.m11 = 3      # an int slot: GetCol's float() makes it 3.0
        return m


class _RaisingRotShip(ShipClass):
    def GetWorldRotation(self):
        raise KeyError("rot")


@pytest.mark.parametrize("cls", [_LocShip, _RotShip, _BothShip,
                                 _RaisingRotShip])
@pytest.mark.parametrize("target", [(4.0, 5.0, 6.0), (1.0, 2.0, -3.0),
                                    (_NAN, 0.0, 0.0)])
def test_subclass_overrides_are_ignored(cls, target):
    s = cls()
    _assert_same_stock(s, TGPoint3(*target), cls.__name__)
    _assert_same_stock(s, _XYZ(*target), cls.__name__)


def test_an_instance_attribute_is_ignored():
    s = ShipClass()
    _pose(s, (1.0, 1.0, 1.0), _IDENTITY)
    s.GetWorldLocation = lambda: TGPoint3(10.0, 0.0, 0.0)
    _assert_same_stock(s, TGPoint3(0.0, 3.0, 4.0), "loc")
    s.GetWorldRotation = lambda: _Rot((0.0, Spy(-1.0), 0.0))
    _assert_same_stock(s, TGPoint3(0.0, 3.0, 4.0), "rot")
    del s.GetWorldLocation, s.GetWorldRotation
    _assert_same_stock(s, TGPoint3(0.0, 3.0, 4.0), "undone")


def test_a_class_patch_of_the_getters_is_ignored(monkeypatch):
    s = ShipClass()
    _pose(s, (1.0, 1.0, 1.0), _IDENTITY)
    monkeypatch.setattr(ShipClass, "GetWorldLocation",
                        lambda self: _XYZ(Spy(2.0), 0.0, 0.0))
    _assert_same_stock(s, TGPoint3(0.0, 3.0, 4.0), "loc")
    monkeypatch.setattr(ShipClass, "GetWorldRotation",
                        lambda self: _Rot((Spy(0.0), 1.0, 0.0)))
    _assert_same_stock(s, TGPoint3(0.0, 3.0, 4.0), "rot")
    monkeypatch.undo()
    _assert_same_stock(s, TGPoint3(0.0, 3.0, 4.0), "undone")


def _wrap(orig, f):
    def patched(*a, **k):
        return f(orig(*a, **k))
    return patched


def _patch_method(patch, monkeypatch):
    if patch == "Length_spy":
        monkeypatch.setattr(TGPoint3, "Length",
                            _wrap(TGPoint3.Length, Spy))
    elif patch == "Length_tiny":
        monkeypatch.setattr(TGPoint3, "Length", lambda self: 5e-10)
    elif patch == "Length_int":
        monkeypatch.setattr(TGPoint3, "Length", lambda self: 3)
    elif patch == "init_scaled":
        orig = TGPoint3.__init__

        def init(self, x=0.0, y=0.0, z=0.0):
            orig(self, 2 * x, y, z)
        monkeypatch.setattr(TGPoint3, "__init__", init)
    elif patch == "GetCol_scaled":
        orig = TGMatrix3.GetCol
        monkeypatch.setattr(TGMatrix3, "GetCol", lambda self, i: TGPoint3(
            *[c * 0.5 for c in (lambda p: (p.x, p.y, p.z))(orig(self, i))]))


def _python_probe():
    """What a Python caller gets from the methods _patch_method patches,
    live: a point's Length (its type and value), a fresh point's x, and a
    matrix column. Each patch changes one of them."""
    n = TGPoint3(3.0, 4.0, 0.0).Length()
    length = (type(n).__name__, float(n.v if type(n) is Spy else n).hex())
    col = TGMatrix3().MakeIdentity().GetCol(1)
    return (length, float(TGPoint3(1.0, 0.0, 0.0).x).hex(),
            tuple(float(c).hex() for c in (col.x, col.y, col.z)))


@pytest.mark.parametrize("patch", [
    "Length_spy", "Length_tiny", "Length_int", "init_scaled",
    "GetCol_scaled"])
def test_a_patched_point_or_matrix_method_is_not_followed(patch, monkeypatch):
    """Option A (Ruling OVR-1; OVR-19, fix round 2 F4h): a patch of
    TGPoint3's ``__init__`` / ``Length`` or TGMatrix3's ``GetCol`` -- a
    METHOD -- is not followed by the C getter: it answers exactly as before
    the patch, running no Python, while the body (a Python caller) follows
    the patch. (A patched slot descriptor or tp_getattro / tp_setattro
    changes where the values live: the layout, still followed below.)"""
    s = ShipClass()
    _pose(s, (1.0, -2.0, 0.25), _col1((0.36, 0.48, 0.8)))
    tgt = TGPoint3(4.0, 3.0, -1.0)
    stock = _assert_same(s, tgt, "before")
    unpatched = _python_probe()
    _patch_method(patch, monkeypatch)
    # The patch takes effect for a Python caller (live, against the live
    # answer before it), so the C answering as before is the C not
    # following it.
    assert _python_probe() != unpatched, \
        "the patch must change a Python caller's result"
    # The body (a Python caller) followed it when recorded: the C under the
    # patch is not the body's patched answer.
    body = ans.want("body, patched")
    for how, call in (("method", lambda: s.GetRelativePositionInfo(tgt)),
                      ("bound", lambda: getattr(s, _NAME)(tgt)),
                      ("unbound", lambda: getattr(type(s), _NAME)(s, tgt))):
        native = _outcome(lambda: call())[0]
        assert native == stock, (patch, how)
        assert ans.canon(native) != body, (patch, how)
        assert _python_calls(call) == [], (patch, how)
    monkeypatch.undo()
    assert _assert_same(s, tgt, ("undone", patch)) == stock


@pytest.mark.parametrize("patch", [
    "x_property", "y_property", "m11_property", "setattr_override",
    "getattribute_override"])
def test_a_patched_point_or_matrix_method_is_followed(patch, monkeypatch):
    """The LAYOUT part of the fast path's class check (Ruling OVR-19): a
    slot descriptor replaced (the coordinates no longer live in the slot C
    reads) or a tp_getattro / tp_setattro override sends the getter to the
    generic path, which reads the values as Python does."""
    s = ShipClass()
    _pose(s, (1.0, -2.0, 0.25), _col1((0.36, 0.48, 0.8)))
    tgt = TGPoint3(4.0, 3.0, -1.0)
    _assert_same(s, tgt, "before")
    if patch in ("x_property", "y_property"):
        slot = patch[0]
        member = TGPoint3.__dict__[slot]
        monkeypatch.setattr(TGPoint3, slot, property(
            lambda self: member.__get__(self) * 3,
            lambda self, v: member.__set__(self, v)))
    elif patch == "m11_property":
        member = TGMatrix3.__dict__["m11"]
        monkeypatch.setattr(TGMatrix3, "m11", property(
            lambda self: -member.__get__(self),
            lambda self, v: member.__set__(self, v)))
    elif patch == "setattr_override":
        def setattr_(self, name, v):
            object.__setattr__(self, name, -v if name == "x" else v)
        monkeypatch.setattr(TGPoint3, "__setattr__", setattr_)
    elif patch == "getattribute_override":
        def getattribute(self, name):
            v = object.__getattribute__(self, name)
            return v + 1.0 if name == "z" else v
        monkeypatch.setattr(TGPoint3, "__getattribute__", getattribute)
    patched = _assert_same(s, tgt, ("patched", patch))
    _assert_same(s, TGPoint3(1.0, -2.0, 0.25), ("patched at", patch))
    monkeypatch.undo()
    restored = _assert_same(s, tgt, ("undone", patch))
    assert patched != restored, "the patch must change the result"
    # And the C getter is C again: no Python on the call.
    assert _python_calls(lambda: s.GetRelativePositionInfo(tgt)) == []


def test_a_rebound_tgpoint3_global_is_followed(monkeypatch):
    s = ShipClass()
    s2 = _RaisingRotShip()
    _pose(s, (1.0, -2.0, 0.25), _IDENTITY)
    monkeypatch.setattr(ships, "TGPoint3", _SubPoint)
    out = _assert_same(s, TGPoint3(4.0, 3.0, -1.0), "subclass")
    assert out[1][1][1] is _SubPoint and out[1][3][1] is _SubPoint
    out = _assert_same(s, TGPoint3(1.0, -2.0, 0.25), "subclass at")
    assert out[1][3][1] is _SubPoint
    monkeypatch.setattr(ships, "TGPoint3", lambda x, y, z: _XYZ(x, y, z))
    _assert_same(s, TGPoint3(4.0, 3.0, -1.0), "function")
    monkeypatch.delattr(ships, "TGPoint3")
    out = _assert_same(s, TGPoint3(4.0, 3.0, -1.0), "deleted")
    assert out[:2] == ("raise", NameError), out
    # An instance GetWorldLocation is never called (Task 13): the deleted
    # global is what raises.
    s2.GetWorldLocation = lambda: 1 / 0
    out = _assert_same_stock(s2, TGPoint3(), "loc first")
    assert out[:2] == ("raise", NameError), out


def test_an_override_moving_the_unit_is_never_called(monkeypatch):
    """Review fix (Task 6 round 1): a factory `TGPoint3` that keeps the
    stock points it returns, and a GetWorldRotation that moves the last one
    (the unit): the body reads unit.x / .y / .z AFTER the call, so the
    angle sees the move."""
    saved = []

    def factory(x, y, z):
        p = TGPoint3(x, y, z)
        saved.append(p)
        return p

    class S(ShipClass):
        def GetWorldRotation(self):
            saved[-1].y = 0.25
            return ShipClass.GetWorldRotation(self)
    s = S()
    _pose(s, (0.0, 0.0, 0.0), _IDENTITY)
    monkeypatch.setattr(ships, "TGPoint3", factory)
    out = _assert_same_stock(s, TGPoint3(3.0, 4.0, 0.0), "probe", saved.clear)
    assert out[1][4][1] == float.hex(math.acos(0.8)), out


class _CollidingName(str):
    """A ships-globals key that LOAD_GLOBAL compares with "TGPoint3" (same
    hash): its __eq__ runs Python inside the global lookup."""
    hook = None

    def __hash__(self):
        return hash("TGPoint3")

    def __eq__(self, other):
        if other == "TGPoint3" and _CollidingName.hook is not None:
            _CollidingName.hook()
        return str.__eq__("TGPoint3", other)


def test_an_overriding_loc_is_never_read(monkeypatch):
    """The body reads loc.x / .y / .z after LOAD_GLOBAL TGPoint3, which can
    run Python (a colliding key's __eq__): a loc moved there is read moved."""
    loc = TGPoint3(1.0, 2.0, 3.0)

    class S(ShipClass):
        def GetWorldLocation(self):
            return loc
    s = S()
    _pose(s, (0.0, 0.0, 0.0), _IDENTITY)

    def move():
        loc.x = -7.5
    monkeypatch.setattr(_CollidingName, "hook", move)
    def reset():
        loc.x = 1.0
    try:
        monkeypatch.delattr(ships, "TGPoint3")
        vars(ships)[_CollidingName("TGPoint3 (colliding)")] = TGPoint3
        out = _assert_same_stock(s, TGPoint3(4.0, 3.0, -1.0), "probe", reset)
        assert out[1][1][2][1] == float.hex(4.0), out
    finally:
        for k in [k for k in vars(ships) if type(k) is _CollidingName]:
            del vars(ships)[k]


# ── the fast path ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
def test_the_fast_path_runs_no_python(mode, monkeypatch):
    (s,) = _build(mode, monkeypatch, lambda: [ShipClass()])
    _pose(s, (1.0, -2.0, 0.25), _col1((0.36, 0.48, 0.8)))
    tgts = [TGPoint3(4.0, 3.0, -1.0), TGPoint3(1.0, -2.0, 0.25),
            TGPoint3(1.0, 98.0, 0.25), TGPoint3(1.0, -98.0, 0.25)]

    def calls():
        for t in tgts:
            s.GetRelativePositionInfo(t)
    calls()
    assert _python_calls(calls) == []


def test_each_call_returns_fresh_points():
    s = ShipClass()
    _pose(s, (1.0, 2.0, 3.0), _IDENTITY)
    t = TGPoint3(4.0, 6.0, 3.0)
    a, b = s.GetRelativePositionInfo(t), s.GetRelativePositionInfo(t)
    assert a[0] is not b[0] and a[2] is not b[2]
    assert a[0] is not t
    assert type(a) is tuple and len(a) == 4
    z = s.GetRelativePositionInfo(TGPoint3(1.0, 2.0, 3.0))
    assert type(z[2]) is TGPoint3 and (z[2].x, z[2].y, z[2].z) == (0, 0, 0)


# ── the order of every read ─────────────────────────────────────────────────

class _LogXYZ:
    """A point whose every coordinate read is logged (with Spy.log)."""

    def __init__(self, tag, x, y, z):
        self._tag, self._v = tag, {"x": x, "y": y, "z": z}

    def __getattr__(self, name):
        if name in ("x", "y", "z"):
            Spy.log.append(("get", self._tag, name))
            return self._v[name]
        raise AttributeError(name)


class _LogShip(ShipClass):
    def GetWorldLocation(self):
        Spy.log.append(("call", "GetWorldLocation"))
        return _LogXYZ("loc", 1.0, Spy(2.0), 3.0)

    def GetWorldRotation(self):
        Spy.log.append(("call", "GetWorldRotation"))
        return _LogRot()


class _LogRot:
    def GetCol(self, i):
        Spy.log.append(("call", "GetCol", i))
        return _LogXYZ("fwd", Spy(0.0), 0.6, Spy(0.8))


@pytest.mark.parametrize("target", [(4.0, 5.0, 6.0), (1.0, 2.0, 3.0),
                                    (Spy(7.0), -1.0, 0.5)])
def test_every_read_and_call_is_in_the_bodys_order(target):
    s = _LogShip()
    out = _assert_same_stock(s, _LogXYZ("tgt", *target), "logged")
    assert out[0] == "value"


def test_a_length_that_rebinds_the_global_is_not_called_natively(
        monkeypatch):
    """A Length patched to rebind `TGPoint3` mid-call (this was
    test_the_global_is_looked_up_at_each_use). Under option A (Ruling
    OVR-1; OVR-19, fix round 2 F4h) the C getter never calls a patched
    Length, so nothing rebinds during it: it answers exactly as before the
    patch, plain TGPoint3 points. The body (a Python caller) still calls
    the patch: its unit, looked up after it, is the new class, its diff
    the old. A rebind of the global itself is followed by the getter
    (test_a_rebound_tgpoint3_global_is_followed)."""
    s = ShipClass()
    _pose(s, (1.0, -2.0, 0.25), _IDENTITY)
    stock = {t: _assert_same(s, TGPoint3(*t), ("before", t))
             for t in ((4.0, 3.0, -1.0), (1.0, -2.0, 0.25))}
    orig = TGPoint3.Length

    def length(self):
        ships.TGPoint3 = _SubPoint
        return orig(self)
    monkeypatch.setattr(TGPoint3, "Length", length)
    monkeypatch.setattr(ships, "TGPoint3", TGPoint3)

    def reset():
        ships.TGPoint3 = TGPoint3
    # The patch takes effect for a Python caller (live): its Length call
    # rebinds the global, so the final check below sees a getter that
    # called no patched Length, not a patch that rebinds nothing.
    reset()
    TGPoint3(3.0, 4.0, 0.0).Length()
    assert ships.TGPoint3 is _SubPoint, "the patched Length rebinds"
    for t in stock:
        reset()
        body = ans.want("body, rebinding Length")
        reset()
        native = _outcome(lambda: s.GetRelativePositionInfo(TGPoint3(*t)))[0]
        assert native == stock[t], (t, native)
        assert native[1][3][1] is TGPoint3, native
        assert ans.canon(native) != body, (t, native)
    assert ships.TGPoint3 is TGPoint3, "the getter called no patched Length"
